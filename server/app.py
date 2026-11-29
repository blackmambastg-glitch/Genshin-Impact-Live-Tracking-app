"""FastAPI server, WebSocket position broadcaster, tile proxy, and tracker controller."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import socket
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from fastapi import Body, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from tracker.capture import MinimapCapturer, WindowRect, is_roi_occluded
from tracker.config import BASE_DIR, DATA_DIR, WEB_DIR, TrackerSettings
from tracker.localizer import LocalizationResult, MinimapLocalizer
from tracker.map_data import SUBREALMS, FoundPinsStore, MapDataManager
from tracker.planner_store import PlannerStore, parse_external_progress_import
from tracker.primogems import (
    CHARACTER_FARM_PRESETS,
    compute_region_dashboard,
    get_pin_reward,
    get_respawn_hours,
    is_respawning_label,
)
from tracker.router import compute_shortest_route

USERSCRIPT_PATH = BASE_DIR / "userscript" / "genshin_live_sync.user.js"

# Minimal 1x1 transparent WebP for missing/out-of-bounds tiles
BLANK_WEBP = bytes.fromhex(
    "524946461a000000574542505650384c0d0000002f00000010071011118888fe0700"
)


def get_lan_urls(port: int) -> list[str]:
    """Return local LAN HTTP URLs for phone/tablet access."""
    urls: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                url = f"http://{ip}:{port}"
                if url not in urls:
                    urls.append(url)
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            url = f"http://{ip}:{port}"
            if not ip.startswith("127.") and url not in urls:
                urls.insert(0, url)
    except OSError:
        pass
    return urls


class ConnectionManager:
    """Thread-safe WebSocket connection manager."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    async def broadcast(self, payload: dict[str, Any]) -> None:
        if not self._clients:
            return
        text = json.dumps(payload)
        dead: list[WebSocket] = []
        for ws in list(self._clients):
            try:
                await ws.send_text(text)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.discard(ws)

    def broadcast_from_thread(self, payload: dict[str, Any]) -> None:
        if self._loop is None or self._loop.is_closed():
            return
        asyncio.run_coroutine_threadsafe(self.broadcast(payload), self._loop)


class TrackerController:
    """Runs passive screen capture + CV localization in a background thread."""

    def __init__(
        self,
        settings: TrackerSettings,
        map_mgr: MapDataManager,
        ws_mgr: ConnectionManager,
        on_position_cb: Any = None,
    ) -> None:
        self.settings = settings
        self.map_mgr = map_mgr
        self.ws_mgr = ws_mgr
        self._on_position_cb = on_position_cb

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._force_global_next = False

        self.running = False
        self.ready = False
        self.init_stage = "idle"
        self.init_progress = 0.0
        self.error: str | None = None
        self.fps_actual = 0.0
        self.window_info: dict[str, Any] | None = None
        self.latest_position: dict[str, Any] = {
            "found": False,
            "state": "IDLE",
            "p0_x": 24207.0,
            "p0_y": 16411.0,
            "hoyo_x": 0.0,
            "hoyo_y": 0.0,
            "angle_deg": 0.0,
            "confidence": 0.0,
            "scale": 0.45,
            "inliers": 0,
            "timestamp": time.time(),
        }
        self._latest_preview_jpg: bytes | None = None
        self._latest_bgr: np.ndarray | None = None
        self._localizer: MinimapLocalizer | None = None

    def ensure_initialized(self) -> None:
        """Load map metadata, N2 reference image, SIFT index, and pin catalog."""
        if self.ready and self._localizer is not None:
            return
        with self._lock:
            if self.ready and self._localizer is not None:
                return
            try:
                self.error = None
                self.init_stage = "Fetching map metadata..."
                self.init_progress = 0.05
                self.map_mgr.get_map_meta()

                self.init_stage = "Downloading/loading Teyvat reference tiles..."
                self.init_progress = 0.15

                def on_tile_progress(done: int, total: int) -> None:
                    self.init_progress = 0.15 + 0.55 * (done / max(1, total))
                    self.init_stage = f"Building Teyvat CV map ({done}/{total} tiles)..."

                ref_bgr, cv_meta = self.map_mgr.ensure_cv_reference_map(
                    progress_cb=on_tile_progress
                )

                self.init_stage = "Building/loading SIFT feature index..."
                self.init_progress = 0.75
                self._localizer = MinimapLocalizer(
                    ref_bgr,
                    cv_meta,
                    cache_dir=DATA_DIR,
                    smoothing_alpha=self.settings.smoothing_alpha,
                )

                self.init_stage = "Loading exploration pins catalog..."
                self.init_progress = 0.90
                self.map_mgr.ensure_pins_data()

                # Warm up compact sub-realm SIFT indices (Chasm, Enkanomiya, Sea of Bygone Eras)
                if type(self.map_mgr) is MapDataManager:
                    def _init_subrealms() -> None:
                        loc = self._localizer
                        if loc is None:
                            return
                        for sub_id in SUBREALMS:
                            try:
                                sbgr, smeta = self.map_mgr.ensure_subrealm_reference_map(sub_id)
                                loc.register_subrealm(sub_id, sbgr, smeta)
                            except Exception:
                                pass

                    threading.Thread(target=_init_subrealms, daemon=True).start()

                self.init_stage = "Ready"
                self.init_progress = 1.0
                self.ready = True
            except Exception as exc:
                self.error = str(exc)
                self.init_stage = f"Error: {exc}"
                raise

    def start(self) -> None:
        if self.running and self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self.running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self.running = False
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self.latest_position = {**self.latest_position, "state": "STOPPED", "found": False}
        self.ws_mgr.broadcast_from_thread(self.latest_position)

    def relock(self) -> None:
        if self._localizer is not None:
            self._localizer.reset_lock()
        self._force_global_next = True

    def simulate_position(
        self, hoyo_x: float, hoyo_y: float, angle_deg: float = 0.0
    ) -> dict[str, Any]:
        """Inject a simulated player position for offline testing without game running."""
        meta = self.map_mgr.get_map_meta()
        ox, oy = meta["origin"]
        payload = {
            "found": True,
            "state": "SIMULATED",
            "p0_x": round(ox + hoyo_x, 2),
            "p0_y": round(oy + hoyo_y, 2),
            "hoyo_x": round(hoyo_x, 2),
            "hoyo_y": round(hoyo_y, 2),
            "angle_deg": round(angle_deg, 1),
            "confidence": 1.0,
            "scale": 0.45,
            "inliers": 99,
            "map_id": 2,
            "realm_name": "Teyvat",
            "timestamp": time.time(),
        }
        self.latest_position = payload
        if self._on_position_cb is not None:
            try:
                self._on_position_cb(payload)
            except Exception:
                pass
        self.ws_mgr.broadcast_from_thread(payload)
        return payload

    def update_preview_bytes(self, minimap_bgr: np.ndarray) -> None:
        vis = minimap_bgr.copy()
        h, w = vis.shape[:2]
        cx, cy = w // 2, h // 2
        cv2.circle(vis, (cx, cy), int(w * 0.42), (0, 220, 180), 1)
        cv2.circle(vis, (cx, cy), int(w * 0.14), (255, 200, 60), 1)
        ok, buf = cv2.imencode(".jpg", vis, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        if ok:
            self._latest_preview_jpg = buf.tobytes()

    def get_preview_jpg(self) -> bytes | None:
        if self._latest_bgr is not None:
            self.update_preview_bytes(self._latest_bgr)
            return self._latest_preview_jpg
        if self._latest_preview_jpg is None:
            # Capture a single preview frame on demand for calibration
            cap = MinimapCapturer(self.settings)
            try:
                bgr, _roi, win = cap.capture()
                self._update_window_info(win)
                if bgr is not None:
                    self.update_preview_bytes(bgr)
                else:
                    placeholder = np.zeros((200, 200, 3), dtype=np.uint8)
                    placeholder[:, :] = (28, 20, 14)
                    cv2.putText(
                        placeholder,
                        "Capture Paused",
                        (26, 98),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.55,
                        (135, 198, 229),
                        1,
                        cv2.LINE_AA,
                    )
                    self.update_preview_bytes(placeholder)
            finally:
                cap.close()
        return self._latest_preview_jpg

    def _update_window_info(self, win: WindowRect | None) -> None:
        if win is None:
            self.window_info = None
        else:
            self.window_info = {
                "title": win.title,
                "left": win.left,
                "top": win.top,
                "width": win.width,
                "height": win.height,
                "is_foreground": win.is_foreground,
            }

    def _run_loop(self) -> None:
        capturer = MinimapCapturer(self.settings)
        try:
            self.ensure_initialized()
            assert self._localizer is not None
            while not self._stop_event.is_set():
                t0 = time.perf_counter()
                self._localizer.smoothing_alpha = self.settings.smoothing_alpha

                if self.settings.auto_window_detect:
                    _roi, win = capturer.compute_roi()
                    self._update_window_info(win)
                    if win is None:
                        waiting = {
                            **self.latest_position,
                            "state": "WAITING_FOR_GAME",
                            "timestamp": time.time(),
                        }
                        self.latest_position = waiting
                        self.ws_mgr.broadcast_from_thread(waiting)
                        self._stop_event.wait(0.75)
                        continue
                    if not win.is_foreground and is_roi_occluded(_roi, win.hwnd):
                        # Preserve last locked coordinates only when another window actually covers the minimap
                        bg = {
                            **self.latest_position,
                            "state": "GAME_IN_BG",
                            "timestamp": time.time(),
                        }
                        self.latest_position = bg
                        self.ws_mgr.broadcast_from_thread(bg)
                        self._stop_event.wait(0.35)
                        continue

                bgr, _roi, win = capturer.capture()
                self._update_window_info(win)
                if bgr is None:
                    paused = {
                        **self.latest_position,
                        "found": False,
                        "state": "CAPTURE_PAUSED",
                        "timestamp": time.time(),
                    }
                    self.latest_position = paused
                    self.ws_mgr.broadcast_from_thread(paused)
                    self._stop_event.wait(0.75)
                    continue
                self._latest_bgr = bgr

                force_global = self._force_global_next
                self._force_global_next = False
                res: LocalizationResult = self._localizer.locate(
                    bgr, force_global=force_global
                )

                payload = {
                    "found": bool(res.found),
                    "state": str(res.state),
                    "p0_x": float(res.p0_x),
                    "p0_y": float(res.p0_y),
                    "hoyo_x": float(res.hoyo_x),
                    "hoyo_y": float(res.hoyo_y),
                    "angle_deg": float(res.angle_deg),
                    "confidence": float(res.confidence),
                    "scale": float(res.scale),
                    "inliers": int(res.inliers),
                    "map_id": int(getattr(res, "map_id", 2)),
                    "realm_name": str(getattr(res, "realm_name", "Teyvat")),
                    "timestamp": float(time.time()),
                }
                self.latest_position = payload
                if res.found and self._on_position_cb is not None:
                    try:
                        self._on_position_cb(payload)
                    except Exception:
                        pass
                self.ws_mgr.broadcast_from_thread(payload)

                elapsed = time.perf_counter() - t0
                target_period = 1.0 / max(0.5, min(20.0, self.settings.target_fps))
                sleep_time = max(0.01, target_period - elapsed)
                self.fps_actual = round(1.0 / max(1e-3, elapsed + sleep_time), 2)
                self._stop_event.wait(sleep_time)
        except Exception as exc:
            self.error = str(exc)
            self.init_stage = f"Tracker stopped: {exc}"
        finally:
            self.running = False
            capturer.close()


class CalibrationUpdate(BaseModel):
    minimap_x: int | None = None
    minimap_y: int | None = None
    minimap_size: int | None = None
    target_fps: float | None = None
    smoothing_alpha: float | None = None
    auto_window_detect: bool | None = None


class FoundPinRequest(BaseModel):
    pin_id: int
    found: bool = True


class SimulateRequest(BaseModel):
    hoyo_x: float
    hoyo_y: float
    angle_deg: float = 0.0


class RouteComputeRequest(BaseModel):
    labels: list[int] | None = None
    preset: str | None = None  # "chests", "oculi", "waypoints", or CHARACTER_FARM_PRESETS key
    max_stops: int = 25
    max_radius: float | None = None
    start_x: float | None = None
    start_y: float | None = None
    include_found: bool = False
    mode: str = "distance"  # "distance" or "value_per_min"
    skip_farmed_today: bool = True
    use_teleports: bool = True
    group_layers: bool = True


class DeadZoneRequest(BaseModel):
    name: str = "Cleared Zone"
    x: float
    y: float
    radius: float = 200.0


class FarmedTodayRequest(BaseModel):
    pin_id: int
    farmed: bool = True


class HoYoSyncRequest(BaseModel):
    found_ids: list[int]
    replace: bool = False


def create_app(
    settings: TrackerSettings | None = None,
    map_mgr: MapDataManager | None = None,
    found_store: FoundPinsStore | None = None,
    planner_store: PlannerStore | None = None,
    auto_init_in_background: bool = True,
) -> FastAPI:
    settings = settings or TrackerSettings.load()
    map_mgr = map_mgr or MapDataManager()
    found_store = found_store or FoundPinsStore()
    planner_store = planner_store or PlannerStore(found_store.db_path)
    def _record_trail_pos(pos: dict[str, Any]) -> None:
        if pos.get("found") and int(pos.get("map_id", 2)) == 2:
            planner_store.append_trail_point(pos.get("hoyo_x", 0.0), pos.get("hoyo_y", 0.0))

    ws_mgr = ConnectionManager()
    controller = TrackerController(settings, map_mgr, ws_mgr, on_position_cb=_record_trail_pos)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        ws_mgr.set_loop(asyncio.get_running_loop())
        if auto_init_in_background:
            threading.Thread(
                target=controller.ensure_initialized, daemon=True
            ).start()
        yield
        controller.stop()

    app = FastAPI(title="Genshin Sync Map", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.settings = settings
    app.state.map_mgr = map_mgr
    app.state.found_store = found_store
    app.state.planner_store = planner_store
    app.state.ws_mgr = ws_mgr
    app.state.controller = controller
    app.state.last_route_req = RouteComputeRequest(preset="chests", mode="value_per_min")
    ov_state_file = DATA_DIR / "overlay_state.json"
    init_ov_cfg = {
        "alpha": 1.0,
        "zoom_radius_cv": 110,
        "heading_up": False,
        "click_through": False,
        "visible": True,
    }
    if ov_state_file.exists():
        try:
            saved_ov = json.loads(ov_state_file.read_text(encoding="utf-8"))
            for k in ("alpha", "zoom_radius_cv", "heading_up"):
                if k in saved_ov:
                    init_ov_cfg[k] = saved_ov[k]
        except Exception:
            pass
    app.state.overlay_config = init_ov_cfg
    app.state.session_stats = {
        "start_ts": time.time(),
        "pins_collected": 0,
        "primogems_earned": 0.0,
    }
    app.state.active_route = {
        "start": {"x": 0.0, "y": 0.0},
        "mode": "distance",
        "stops": [],
        "total_distance": 0.0,
        "estimated_primogems": 0.0,
        "estimated_minutes": 0.0,
        "primogems_per_min": 0.0,
        "teleport_count": 0,
        "count": 0,
    }

    def _session_payload() -> dict[str, Any]:
        s = app.state.session_stats
        elapsed_sec = max(1.0, time.time() - s["start_ts"])
        elapsed_hr = elapsed_sec / 3600.0
        return {
            "pins_collected": s["pins_collected"],
            "primogems_earned": round(s["primogems_earned"], 1),
            "elapsed_minutes": round(elapsed_sec / 60.0, 1),
            "primogems_per_hour": round(s["primogems_earned"] / max(1 / 60.0, elapsed_hr), 1),
        }

    def _resolve_preset_labels(preset: str) -> set[int]:
        p_low = preset.lower()
        if p_low in CHARACTER_FARM_PRESETS:
            return {int(x) for x in CHARACTER_FARM_PRESETS[p_low]["labels"]}
        pins_data = map_mgr.ensure_pins_data()
        ids: set[int] = set()
        if p_low == "waypoints":
            return {2, 3, 154}
        for grp in pins_data["tree"]:
            gname = grp.get("name", "").lower()
            for ch in grp.get("children", []):
                cname = ch.get("name", "").lower()
                if p_low == "chests" and (
                    gname == "chests"
                    or ("chest" in cname and "mora" not in cname)
                ):
                    ids.add(int(ch["id"]))
                elif p_low == "oculi" and "culus" in cname:
                    ids.add(int(ch["id"]))
                elif p_low == "specialties" and "local specialties" in gname:
                    ids.add(int(ch["id"]))
        return ids

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/radar")
    def radar_page() -> FileResponse:
        return FileResponse(WEB_DIR / "radar.html")

    @app.get("/userscript/genshin_live_sync.user.js")
    def get_userscript() -> Response:
        if not USERSCRIPT_PATH.exists():
            raise HTTPException(status_code=404, detail="Userscript not found")
        return Response(
            content=USERSCRIPT_PATH.read_text(encoding="utf-8"),
            media_type="application/javascript; charset=utf-8",
        )

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        return {
            "running": controller.running,
            "ready": controller.ready,
            "init_stage": controller.init_stage,
            "init_progress": round(controller.init_progress, 3),
            "error": controller.error,
            "fps_actual": controller.fps_actual,
            "window": controller.window_info,
            "position": controller.latest_position,
            "lan_urls": get_lan_urls(settings.server_port),
            "local_url": f"http://localhost:{settings.server_port}",
        }

    @app.get("/api/map_meta")
    def map_meta() -> dict[str, Any]:
        return map_mgr.get_map_meta()

    @app.get("/api/tile/{z}/{x}/{y}.webp")
    def tile(z: int, x: int, y: int) -> Response:
        data = map_mgr.get_tile_bytes(z, x, y)
        if not data:
            return Response(
                content=BLANK_WEBP,
                media_type="image/webp",
                headers={"Cache-Control": "public, max-age=86400"},
            )
        return Response(
            content=data,
            media_type="image/webp",
            headers={"Cache-Control": "public, max-age=604800"},
        )

    @app.get("/api/label_tree")
    def label_tree() -> JSONResponse:
        pins_data = map_mgr.ensure_pins_data()
        return JSONResponse(
            {
                "tree": pins_data["tree"],
                "labels": pins_data["points"]["labels"],
            }
        )

    @app.get("/api/pins")
    def pins(labels: str = Query(..., description="Comma-separated label IDs")) -> dict[str, Any]:
        try:
            wanted = {int(x.strip()) for x in labels.split(",") if x.strip()}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid label IDs") from exc

        pins_data = map_mgr.ensure_pins_data()
        filtered = [p for p in pins_data["points"]["points"] if p["l"] in wanted]
        return {"count": len(filtered), "points": filtered}

    @app.get("/api/found_pins")
    def get_found_pins() -> dict[str, Any]:
        return {"found_ids": found_store.list_found()}

    def _get_teleport_anchors(pins_data: dict[str, Any], found_records: dict[int, float]) -> list[dict[str, Any]]:
        labels_map = pins_data["points"]["labels"]
        all_wps: list[dict[str, Any]] = []
        unlocked_wps: list[dict[str, Any]] = []
        for p in pins_data["points"]["points"]:
            if int(p["l"]) in {2, 3}:
                lbl = labels_map.get(str(p["l"])) or labels_map.get(p["l"]) or {}
                item = {
                    "id": p["id"],
                    "l": p["l"],
                    "x": p["x"],
                    "y": p["y"],
                    "z": p.get("z", 0),
                    "name": lbl.get("name", "Teleport Waypoint"),
                    "icon": lbl.get("icon", ""),
                }
                all_wps.append(item)
                if int(p["id"]) in found_records:
                    unlocked_wps.append(item)
        return unlocked_wps if len(unlocked_wps) >= 3 else all_wps

    @app.post("/api/found_pins")
    def set_found_pin(body: FoundPinRequest) -> dict[str, Any]:
        # Synthetic teleport leg dismissal (pin_id < 0) without writing to found_pins table
        if body.pin_id < 0:
            if app.state.active_route["stops"]:
                app.state.active_route["stops"] = [
                    s for s in app.state.active_route["stops"] if int(s["id"]) != body.pin_id
                ]
                ws_mgr.broadcast_from_thread({"type": "route", "route": app.state.active_route})
            return {
                "found_ids": found_store.list_found(),
                "route": app.state.active_route,
                "session": _session_payload(),
            }

        prev_set = set(found_store.list_found())
        updated = found_store.set_found(body.pin_id, body.found, collected_at=time.time())
        if body.found and body.pin_id not in prev_set:
            pins_data = map_mgr.ensure_pins_data()
            labels_map = pins_data["points"]["labels"]
            pt_match = next((p for p in pins_data["points"]["points"] if p["id"] == body.pin_id), None)
            val = 0.0
            if pt_match is not None:
                lbl = labels_map.get(str(pt_match["l"])) or labels_map.get(pt_match["l"]) or {}
                val, _sec = get_pin_reward(lbl.get("name", ""))
            app.state.session_stats["pins_collected"] += 1
            app.state.session_stats["primogems_earned"] += val
            if pt_match is not None:
                lbl = labels_map.get(str(pt_match["l"])) or labels_map.get(pt_match["l"]) or {}
                if is_respawning_label(lbl.get("name", "")):
                    day_key = planner_store.get_planner_state()["resets"]["daily_key"]
                    planner_store.set_farmed_today(body.pin_id, True, day_key)

        if body.found and app.state.active_route["stops"]:
            found_set = set(updated)
            remaining = [
                s
                for s in app.state.active_route["stops"]
                if not s.get("teleport") and s["id"] not in found_set and s["id"] != body.pin_id
            ]
            old_real = [s for s in app.state.active_route["stops"] if not s.get("teleport")]
            if len(remaining) != len(old_real):
                sx = float(controller.latest_position.get("hoyo_x", 0.0))
                sy = float(controller.latest_position.get("hoyo_y", 0.0))
                pins_data = map_mgr.ensure_pins_data()
                labels_map = pins_data["points"]["labels"]
                req_prev = app.state.last_route_req
                tp_anchors = (
                    _get_teleport_anchors(pins_data, found_store.list_found_records())
                    if req_prev.use_teleports
                    else None
                )
                rebuilt = compute_shortest_route(
                    sx,
                    sy,
                    remaining,
                    max_stops=len(remaining),
                    mode=app.state.active_route.get("mode", "distance"),
                    labels_by_id=labels_map,
                    dead_zones=planner_store.list_dead_zones(),
                    waypoints=tp_anchors,
                    use_teleports=req_prev.use_teleports,
                    group_layers=req_prev.group_layers,
                )
                for stop in rebuilt["stops"]:
                    if stop.get("teleport"):
                        continue
                    lbl = labels_map.get(str(stop["l"])) or labels_map.get(stop["l"]) or {}
                    stop["label_name"] = lbl.get("name", stop.get("label_name", "Pin"))
                    stop["icon"] = lbl.get("icon", stop.get("icon", ""))
                app.state.active_route = rebuilt
                ws_mgr.broadcast_from_thread({"type": "route", "route": rebuilt})
        return {
            "found_ids": updated,
            "route": app.state.active_route,
            "session": _session_payload(),
        }

    @app.get("/api/route")
    def get_route() -> dict[str, Any]:
        return app.state.active_route

    @app.post("/api/route/compute")
    def compute_route(body: RouteComputeRequest) -> dict[str, Any]:
        app.state.last_route_req = body
        pins_data = map_mgr.ensure_pins_data()
        wanted: set[int] = set(body.labels or [])
        if body.preset:
            wanted |= _resolve_preset_labels(body.preset)
        if not wanted:
            raise HTTPException(
                status_code=400, detail="Provide labels or preset to build a path"
            )

        labels_map = pins_data["points"]["labels"]
        found_records = {} if body.include_found else found_store.list_found_records()
        farmed_set: set[int] = set()
        if body.skip_farmed_today:
            day_key = planner_store.get_planner_state()["resets"]["daily_key"]
            farmed_set = set(planner_store.list_farmed_today(day_key))

        # Respawn TTL map per label_id: 48h specialties/ores, 24h dailies, None permanent
        respawn_hours_by_lbl: dict[int, float | None] = {}
        for lid, lbl in labels_map.items():
            respawn_hours_by_lbl[int(lid)] = get_respawn_hours(
                lbl.get("name", ""), lbl.get("parent_id")
            )

        now_ts = time.time()
        candidates = []
        for p in pins_data["points"]["points"]:
            pid = int(p["id"])
            lid = int(p["l"])
            if lid not in wanted:
                continue
            if pid in farmed_set:
                continue
            if pid in found_records:
                ttl_h = respawn_hours_by_lbl.get(lid)
                if ttl_h is None:
                    continue
                collected_ts = found_records[pid]
                # Keep hidden only if collected within the 48h / 24h respawn cooldown
                if collected_ts > 0.0 and (now_ts - collected_ts) < ttl_h * 3600.0:
                    continue
            candidates.append(p)

        sx = (
            float(body.start_x)
            if body.start_x is not None
            else float(controller.latest_position.get("hoyo_x", 0.0))
        )
        sy = (
            float(body.start_y)
            if body.start_y is not None
            else float(controller.latest_position.get("hoyo_y", 0.0))
        )
        tp_anchors = _get_teleport_anchors(pins_data, found_records) if body.use_teleports else None
        route = compute_shortest_route(
            sx,
            sy,
            candidates,
            max_stops=max(1, min(150, body.max_stops)),
            max_radius=body.max_radius,
            mode=body.mode,
            labels_by_id=labels_map,
            dead_zones=planner_store.list_dead_zones(),
            waypoints=tp_anchors,
            use_teleports=body.use_teleports,
            group_layers=body.group_layers,
        )
        for stop in route["stops"]:
            if stop.get("teleport"):
                continue
            lbl = labels_map.get(str(stop["l"])) or labels_map.get(stop["l"]) or {}
            stop["label_name"] = lbl.get("name", "Pin")
            stop["icon"] = lbl.get("icon", "")

        app.state.active_route = route
        ws_mgr.broadcast_from_thread({"type": "route", "route": route})
        return route

    @app.post("/api/route/reroute")
    def reroute_from_current() -> dict[str, Any]:
        """Re-compute the last route (used by F9 global hotkey) starting at current position."""
        prev = app.state.last_route_req
        req = RouteComputeRequest(
            labels=prev.labels,
            preset=prev.preset or "chests",
            max_stops=prev.max_stops,
            max_radius=prev.max_radius,
            start_x=None,
            start_y=None,
            include_found=prev.include_found,
            mode=prev.mode,
            skip_farmed_today=prev.skip_farmed_today,
            use_teleports=prev.use_teleports,
            group_layers=prev.group_layers,
        )
        return compute_route(req)

    @app.get("/api/presets")
    def list_presets() -> dict[str, Any]:
        return {"presets": CHARACTER_FARM_PRESETS}

    @app.get("/api/overlay/config")
    def get_overlay_config() -> dict[str, Any]:
        return app.state.overlay_config

    @app.post("/api/overlay/config")
    def update_overlay_config(body: dict[str, Any]) -> dict[str, Any]:
        cfg = dict(app.state.overlay_config)
        if "alpha" in body:
            cfg["alpha"] = max(0.25, min(1.0, float(body["alpha"])))
        if "zoom_radius_cv" in body:
            cfg["zoom_radius_cv"] = max(40, min(360, int(body["zoom_radius_cv"])))
        if "heading_up" in body:
            cfg["heading_up"] = bool(body["heading_up"])
        if "click_through" in body:
            cfg["click_through"] = bool(body["click_through"])
        if "visible" in body:
            cfg["visible"] = bool(body["visible"])
        app.state.overlay_config = cfg
        ws_mgr.broadcast_from_thread({"type": "overlay_config", "config": cfg})
        return cfg

    @app.get("/api/pin/{pin_id}/guide")
    def get_pin_guide(pin_id: int) -> dict[str, Any]:
        if pin_id < 0:
            return {
                "pin_id": pin_id,
                "hint": "Fast-travel using the Teleport Waypoint or Statue of the Seven to reach the next target faster.",
                "img": "",
                "z_level": 0,
                "label_name": "Fast Travel Leg",
            }
        guide = map_mgr.fetch_pin_guide(pin_id)
        pins_data = map_mgr.ensure_pins_data()
        labels_map = pins_data["points"]["labels"]
        pt = next((p for p in pins_data["points"]["points"] if int(p["id"]) == pin_id), None)
        lbl_name = "Pin"
        if pt is not None:
            lbl = labels_map.get(str(pt["l"])) or labels_map.get(pt["l"]) or {}
            lbl_name = lbl.get("name", "Pin")
        return {**guide, "label_name": lbl_name}

    @app.get("/api/trail")
    def get_trail() -> dict[str, Any]:
        return {"points": planner_store.list_trail_points()}

    @app.post("/api/trail")
    def add_trail_point(body: dict[str, Any]) -> dict[str, Any]:
        planner_store.append_trail_point(float(body["x"]), float(body["y"]))
        return {"count": len(planner_store.list_trail_points())}

    @app.delete("/api/trail")
    def clear_trail() -> dict[str, Any]:
        planner_store.clear_trail_points()
        return {"points": []}

    @app.post("/api/route/clear")
    def clear_route() -> dict[str, Any]:
        empty = {
            "start": {"x": 0.0, "y": 0.0},
            "mode": "distance",
            "stops": [],
            "total_distance": 0.0,
            "estimated_primogems": 0.0,
            "estimated_minutes": 0.0,
            "primogems_per_min": 0.0,
            "count": 0,
        }
        app.state.active_route = empty
        ws_mgr.broadcast_from_thread({"type": "route", "route": empty})
        return empty

    @app.get("/api/regions/dashboard")
    def region_dashboard() -> dict[str, Any]:
        pins_data = map_mgr.ensure_pins_data()
        found_set = set(found_store.list_found())
        rows = compute_region_dashboard(
            pins_data["points"]["points"],
            pins_data["points"]["labels"],
            found_set,
        )
        return {
            "regions": rows,
            "total_primogems_remaining": sum(r["primogems_remaining"] for r in rows),
        }

    @app.get("/api/planner")
    def get_planner() -> dict[str, Any]:
        return planner_store.get_planner_state()

    @app.post("/api/planner")
    def save_planner(body: dict[str, Any]) -> dict[str, Any]:
        return planner_store.save_planner_state(body)

    @app.get("/api/dead_zones")
    def get_dead_zones() -> dict[str, Any]:
        return {"dead_zones": planner_store.list_dead_zones()}

    @app.post("/api/dead_zones")
    def create_dead_zone(body: DeadZoneRequest) -> dict[str, Any]:
        zones = planner_store.add_dead_zone(body.name, body.x, body.y, body.radius)
        return {"dead_zones": zones}

    @app.delete("/api/dead_zones/{zone_id}")
    def remove_dead_zone(zone_id: int) -> dict[str, Any]:
        zones = planner_store.delete_dead_zone(zone_id)
        return {"dead_zones": zones}

    @app.get("/api/farmed_today")
    def get_farmed_today() -> dict[str, Any]:
        day_key = planner_store.get_planner_state()["resets"]["daily_key"]
        return {"day_key": day_key, "farmed_ids": planner_store.list_farmed_today(day_key)}

    @app.post("/api/farmed_today")
    def set_farmed_today(body: FarmedTodayRequest) -> dict[str, Any]:
        day_key = planner_store.get_planner_state()["resets"]["daily_key"]
        ids = planner_store.set_farmed_today(body.pin_id, body.farmed, day_key)
        return {"day_key": day_key, "farmed_ids": ids}

    @app.get("/api/session")
    def get_session_stats() -> dict[str, Any]:
        return _session_payload()

    @app.post("/api/session/reset")
    def reset_session_stats() -> dict[str, Any]:
        app.state.session_stats = {
            "start_ts": time.time(),
            "pins_collected": 0,
            "primogems_earned": 0.0,
        }
        return _session_payload()

    @app.get("/api/backup/export")
    def export_backup() -> JSONResponse:
        return JSONResponse(planner_store.export_backup(found_store.list_found()))

    @app.post("/api/backup/import")
    def import_backup(body: Any = Body(...)) -> dict[str, Any]:
        pin_ids, extra = parse_external_progress_import(body)
        if pin_ids:
            found_store.bulk_add_found(
                pin_ids,
                replace=bool(extra.get("replace_found", False)),
            )
        if extra:
            planner_store.import_backup(extra)
        return {
            "imported": True,
            "imported_pins": len(pin_ids),
            "found_count": len(found_store.list_found()),
            "planner": planner_store.get_planner_state(),
        }

    @app.post("/api/sync/hoyolab")
    def sync_from_hoyolab(body: Any = Body(...)) -> dict[str, Any]:
        pin_ids, extra = parse_external_progress_import(body)
        updated = found_store.bulk_add_found(pin_ids, replace=bool(extra.get("replace", False)))
        return {"synced_count": len(pin_ids), "total_found": len(updated)}

    @app.post("/api/shutdown")
    def shutdown_server() -> dict[str, Any]:
        controller.stop()
        threading.Timer(0.15, lambda: os.kill(os.getpid(), signal.SIGTERM)).start()
        return {"shutting_down": True}

    @app.get("/api/calibration")
    def get_calibration() -> dict[str, Any]:
        return {
            "minimap_x": settings.minimap_x,
            "minimap_y": settings.minimap_y,
            "minimap_size": settings.minimap_size,
            "target_fps": settings.target_fps,
            "smoothing_alpha": settings.smoothing_alpha,
            "auto_window_detect": settings.auto_window_detect,
            "reference_width": settings.reference_width,
            "reference_height": settings.reference_height,
        }

    @app.post("/api/calibration")
    def update_calibration(body: CalibrationUpdate) -> dict[str, Any]:
        if body.minimap_x is not None:
            settings.minimap_x = max(0, body.minimap_x)
        if body.minimap_y is not None:
            settings.minimap_y = max(0, body.minimap_y)
        if body.minimap_size is not None:
            settings.minimap_size = max(64, min(600, body.minimap_size))
        if body.target_fps is not None:
            settings.target_fps = max(0.5, min(20.0, body.target_fps))
        if body.smoothing_alpha is not None:
            settings.smoothing_alpha = max(0.1, min(1.0, body.smoothing_alpha))
        if body.auto_window_detect is not None:
            settings.auto_window_detect = body.auto_window_detect
        settings.save()
        # Refresh preview immediately
        controller._latest_preview_jpg = None
        return get_calibration()

    @app.post("/api/calibration/auto_roi")
    def auto_detect_calibration_roi() -> dict[str, Any]:
        """Run one-shot Hough circle detection on top-left crop for ultrawide / 16:10 displays."""
        cap = MinimapCapturer(settings)
        try:
            _roi, win = cap.compute_roi()
            hit = cap.auto_detect_minimap_roi(win)
            if hit is None:
                return {"detected": False, **get_calibration()}
            hx, hy, hsize = hit
            if win is not None and win.height > 0:
                scale = float(settings.reference_height) / float(win.height)
                settings.minimap_x = max(0, int(round(hx * scale)))
                settings.minimap_y = max(0, int(round(hy * scale)))
                settings.minimap_size = max(64, min(600, int(round(hsize * scale))))
            else:
                settings.minimap_x = hx
                settings.minimap_y = hy
                settings.minimap_size = hsize
            settings.save()
            controller._latest_preview_jpg = None
            return {"detected": True, **get_calibration()}
        finally:
            cap.close()

    @app.get("/api/minimap_preview.jpg")
    def minimap_preview() -> Response:
        jpg = controller.get_preview_jpg()
        if not jpg:
            raise HTTPException(status_code=503, detail="Preview unavailable")
        return Response(
            content=jpg,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/tracker/start")
    def start_tracker() -> dict[str, Any]:
        controller.start()
        return {"running": True}

    @app.post("/api/tracker/stop")
    def stop_tracker() -> dict[str, Any]:
        controller.stop()
        return {"running": False}

    @app.post("/api/tracker/relock")
    def relock_tracker() -> dict[str, Any]:
        controller.relock()
        return {"relock_queued": True}

    @app.post("/api/tracker/simulate")
    def simulate_tracker(body: SimulateRequest) -> dict[str, Any]:
        return controller.simulate_position(
            body.hoyo_x, body.hoyo_y, body.angle_deg
        )

    @app.websocket("/ws/position")
    async def ws_position(ws: WebSocket) -> None:
        await ws_mgr.connect(ws)
        try:
            await ws.send_text(json.dumps(controller.latest_position))
            while True:
                # Keep socket alive; ignore pings or client messages
                await ws.receive_text()
        except WebSocketDisconnect:
            ws_mgr.disconnect(ws)
        except Exception:
            ws_mgr.disconnect(ws)

    if WEB_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    return app
