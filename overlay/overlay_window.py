"""Minimal curvy map-only desktop overlay HUD for Genshin Sync Map (all controls live in control_panel.py)."""

from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
import json
import math
import threading
import time
import tkinter as tk
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import requests
import websockets
from PIL import Image, ImageDraw, ImageFont, ImageTk

from tracker.config import DATA_DIR

from .widgets import (
    BG_SHELL,
    PM_REMOVE,
    VK_F7,
    VK_F8,
    VK_F9,
    VK_F10,
    WM_HOTKEY,
    apply_rounded_window,
    get_top_hwnd,
    play_soft_chime,
    set_window_click_through,
)

OVERLAY_STATE_PATH = DATA_DIR / "overlay_state.json"


class MiniRadarOverlay:
    """Clean curvy map-only always-on-top radar; synced live with control_panel via WebSocket."""

    CORNER_RADIUS = 22

    def __init__(
        self,
        server_url: str = "http://127.0.0.1:8765",
        width: int = 340,
        height: int = 260,
        alpha: float = 1.0,
        state_path: Path | None = OVERLAY_STATE_PATH,
        enable_hotkeys: bool = True,
    ) -> None:
        self.server_url = server_url.rstrip("/")
        self.ws_url = self.server_url.replace("http://", "ws://").replace("https://", "wss://") + "/ws/position"
        self.map_w = width
        self.map_h = height
        self.alpha = alpha
        self.state_path = state_path
        self.enable_hotkeys = enable_hotkeys
        self.zoom_radius_cv = 110
        self.heading_up = False
        self.click_through = False
        self._overlay_visible = True
        self._running = True
        self._registered_hotkeys: list[int] = []
        self._last_rgn_size: tuple[int, int] = (0, 0)
        self._last_chime_pin_id: int | None = None

        self._session = requests.Session()
        self._cv_map_rgb: np.ndarray | None = None
        self._cv_meta: dict[str, Any] | None = None
        self._pins: list[dict[str, Any]] = []
        self._found_ids: set[int] = set()
        self._route_stops: list[dict[str, Any]] = []
        self._target_pos: dict[str, Any] = {
            "found": False,
            "state": "CONNECTING",
            "p0_x": 24207.0,
            "p0_y": 16411.0,
            "hoyo_x": 0.0,
            "hoyo_y": 0.0,
            "angle_deg": 0.0,
        }
        self._disp_p0_x: float = 24207.0
        self._disp_p0_y: float = 16411.0
        self._disp_angle: float = 0.0
        self._disp_init: bool = False

        self._photo: ImageTk.PhotoImage | None = None
        self._drag_mode: str = "move"
        self._drag_x = 0
        self._drag_y = 0
        self._resize_start_x = 0
        self._resize_start_y = 0
        self._resize_start_w = self.map_w
        self._resize_start_h = self.map_h

        self._load_overlay_state()

        self.root = tk.Tk()
        self.root.title("Genshin Sync Radar Map")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", self.alpha)
        self.root.configure(bg=BG_SHELL)

        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        init_x = max(0, min(screen_w - self.map_w, getattr(self, "_saved_x", screen_w - self.map_w - 24)))
        init_y = max(0, min(screen_h - self.map_h, getattr(self, "_saved_y", 24)))
        self.root.geometry(f"{self.map_w}x{self.map_h}+{init_x}+{init_y}")

        # Pure map-only viewport (zero buttons)
        self.canvas = tk.Canvas(
            self.root,
            width=self.map_w,
            height=self.map_h,
            bg=BG_SHELL,
            bd=0,
            highlightthickness=0,
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)

        # Drag anywhere to move; drag bottom-right 24x24 corner to resize; scroll to zoom
        self.canvas.bind("<Button-1>", self._on_pointer_down)
        self.canvas.bind("<B1-Motion>", self._on_pointer_drag)
        self.canvas.bind("<ButtonRelease-1>", lambda _e: self._save_overlay_state())
        self.canvas.bind("<Motion>", self._on_pointer_hover)
        self.canvas.bind("<MouseWheel>", self._on_mouse_wheel)

        self.root.update_idletasks()
        self._apply_curvy_corners(self.map_w, self.map_h)

        if self.enable_hotkeys:
            self._register_global_hotkeys()
            self.root.after(45, self._poll_hotkeys)

        threading.Thread(target=self._ws_and_sync_worker, daemon=True).start()
        self.root.after(33, self._render_loop)

    def _apply_curvy_corners(self, width: int, height: int) -> None:
        size = (int(width), int(height))
        if size == self._last_rgn_size:
            return
        self._last_rgn_size = size
        apply_rounded_window(get_top_hwnd(self.root), size[0], size[1], radius=self.CORNER_RADIUS)

    def _load_overlay_state(self) -> None:
        if self.state_path is not None and self.state_path.exists():
            try:
                st = json.loads(self.state_path.read_text(encoding="utf-8"))
                self.map_w = max(180, min(960, int(st.get("width", self.map_w))))
                self.map_h = max(150, min(840, int(st.get("height", self.map_h))))
                self.zoom_radius_cv = max(40, min(360, int(st.get("zoom_radius_cv", self.zoom_radius_cv))))
                self.alpha = max(0.25, min(1.0, float(st.get("alpha", self.alpha))))
                self.heading_up = bool(st.get("heading_up", False))
                self._saved_x = int(st.get("x", 24))
                self._saved_y = int(st.get("y", 24))
            except Exception:
                pass

    def _save_overlay_state(self) -> None:
        if self.state_path is None:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps(
                    {
                        "x": self.root.winfo_x(),
                        "y": self.root.winfo_y(),
                        "width": self.map_w,
                        "height": self.map_h,
                        "zoom_radius_cv": self.zoom_radius_cv,
                        "alpha": self.alpha,
                        "heading_up": self.heading_up,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass

    def _in_resize_corner(self, x: int, y: int) -> bool:
        return x >= self.map_w - 26 and y >= self.map_h - 26

    def _on_pointer_hover(self, event: tk.Event) -> None:
        self.canvas.config(cursor="size_nw_se" if self._in_resize_corner(event.x, event.y) else "fleur")

    def _on_pointer_down(self, event: tk.Event) -> None:
        if self._in_resize_corner(event.x, event.y):
            self._drag_mode = "resize"
            self._resize_start_x = event.x_root
            self._resize_start_y = event.y_root
            self._resize_start_w = self.map_w
            self._resize_start_h = self.map_h
        else:
            self._drag_mode = "move"
            self._drag_x = event.x
            self._drag_y = event.y

    def _on_pointer_drag(self, event: tk.Event) -> None:
        if self._drag_mode == "resize":
            dw = event.x_root - self._resize_start_x
            dh = event.y_root - self._resize_start_y
            self.map_w = max(180, min(960, self._resize_start_w + dw))
            self.map_h = max(150, min(840, self._resize_start_h + dh))
            self.canvas.config(width=self.map_w, height=self.map_h)
            self.root.geometry(f"{self.map_w}x{self.map_h}")
            self.root.update_idletasks()
            self._apply_curvy_corners(self.map_w, self.map_h)
        else:
            x = self.root.winfo_x() + (event.x - self._drag_x)
            y = self.root.winfo_y() + (event.y - self._drag_y)
            self.root.geometry(f"+{x}+{y}")

    def _on_mouse_wheel(self, event: tk.Event) -> None:
        factor = 0.85 if event.delta > 0 else 1.18
        self.zoom_radius_cv = int(max(40, min(360, self.zoom_radius_cv * factor)))
        self._save_overlay_state()
        threading.Thread(target=self._push_overlay_config, daemon=True).start()

    def _push_overlay_config(self) -> None:
        try:
            self._session.post(
                f"{self.server_url}/api/overlay/config",
                json={
                    "alpha": self.alpha,
                    "zoom_radius_cv": self.zoom_radius_cv,
                    "heading_up": self.heading_up,
                    "click_through": self.click_through,
                    "visible": self._overlay_visible,
                },
                timeout=1.5,
            )
        except Exception:
            pass

    def apply_remote_config(self, cfg: dict[str, Any]) -> None:
        """Apply transparency, zoom, rotation, ghost, or visibility pushed by Control Panel."""
        if not self._running or not isinstance(cfg, dict):
            return
        if "alpha" in cfg:
            new_a = max(0.25, min(1.0, float(cfg["alpha"])))
            if abs(new_a - self.alpha) > 1e-3:
                self.alpha = new_a
                self.root.attributes("-alpha", self.alpha)
        if "zoom_radius_cv" in cfg:
            self.zoom_radius_cv = max(40, min(360, int(cfg["zoom_radius_cv"])))
        if "heading_up" in cfg:
            self.heading_up = bool(cfg["heading_up"])
        if "click_through" in cfg:
            want_ct = bool(cfg["click_through"])
            if want_ct != self.click_through:
                self.click_through = want_ct
                set_window_click_through(get_top_hwnd(self.root), self.click_through)
        if "visible" in cfg:
            want_vis = bool(cfg["visible"])
            if want_vis != self._overlay_visible:
                self._overlay_visible = want_vis
                if self._overlay_visible:
                    self.root.deiconify()
                    self.root.attributes("-topmost", True)
                    self._apply_curvy_corners(self.map_w, self.map_h)
                else:
                    self.root.withdraw()
        self._save_overlay_state()

    def toggle_click_through(self) -> None:
        """Toggle WS_EX_TRANSPARENT | WS_EX_LAYERED click-through mode (F10 restores clicks)."""
        self.click_through = not self.click_through
        set_window_click_through(get_top_hwnd(self.root), self.click_through)
        threading.Thread(target=self._push_overlay_config, daemon=True).start()

    def _toggle_visibility(self) -> None:
        self._overlay_visible = not self._overlay_visible
        if self._overlay_visible:
            self.root.deiconify()
            self.root.attributes("-topmost", True)
            self._apply_curvy_corners(self.map_w, self.map_h)
        else:
            self.root.withdraw()
        threading.Thread(target=self._push_overlay_config, daemon=True).start()

    def _register_global_hotkeys(self) -> None:
        try:
            user32 = ctypes.windll.user32
            for hk_id, vk in ((1, VK_F7), (2, VK_F8), (3, VK_F9), (4, VK_F10)):
                if user32.RegisterHotKey(None, hk_id, 0, vk):
                    self._registered_hotkeys.append(hk_id)
        except Exception:
            pass

    def _poll_hotkeys(self) -> None:
        if not self._running:
            return
        try:
            user32 = ctypes.windll.user32
            msg = wintypes.MSG()
            while user32.PeekMessageW(ctypes.byref(msg), None, WM_HOTKEY, WM_HOTKEY, PM_REMOVE):
                hk_id = int(msg.wParam)
                if hk_id == 1:
                    self._mark_next_done()
                elif hk_id == 2:
                    self._toggle_visibility()
                elif hk_id == 3:
                    self._reroute_current()
                elif hk_id == 4:
                    self.toggle_click_through()
        except Exception:
            pass
        self.root.after(45, self._poll_hotkeys)

    def _reroute_current(self) -> None:
        def work() -> None:
            try:
                r = self._session.post(f"{self.server_url}/api/route/reroute", timeout=3.0)
                if r.status_code == 200:
                    self._route_stops = r.json().get("stops", [])
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def _mark_next_done(self) -> None:
        if not self._route_stops:
            return
        pin_id = self._route_stops[0]["id"]

        def work() -> None:
            try:
                r = self._session.post(
                    f"{self.server_url}/api/found_pins",
                    json={"pin_id": pin_id, "found": True},
                    timeout=2.0,
                )
                if r.status_code == 200:
                    data = r.json()
                    self._found_ids = set(data.get("found_ids", []))
                    self._route_stops = data.get("route", {}).get("stops", [])
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def _load_local_assets_if_ready(self) -> None:
        if self._cv_map_rgb is None:
            for map_name, meta_name in (
                ("teyvat_n1.png", "teyvat_n1_meta.json"),
                ("teyvat_n2.png", "teyvat_n2_meta.json"),
            ):
                cv_img = DATA_DIR / map_name
                cv_meta = DATA_DIR / meta_name
                if cv_img.exists() and cv_meta.exists():
                    bgr = cv2.imread(str(cv_img), cv2.IMREAD_COLOR)
                    if bgr is not None:
                        self._cv_map_rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                        self._cv_meta = json.loads(cv_meta.read_text(encoding="utf-8"))
                        self.zoom_radius_cv = int(
                            self.zoom_radius_cv * (4.0 / float(self._cv_meta["p0_per_cv_px"]))
                        ) if self._cv_meta.get("zoom") == -1 and self.zoom_radius_cv < 160 else self.zoom_radius_cv
                        break

        if not self._pins:
            pts_file = DATA_DIR / "points_cache.json"
            tree_file = DATA_DIR / "label_tree.json"
            wanted_ids = {2, 3, 5, 6, 17, 44, 45, 46, 154, 194, 269, 403, 508, 626, 694, 833}
            if tree_file.exists():
                try:
                    tree = json.loads(tree_file.read_text(encoding="utf-8"))
                    dyn_ids = {2, 3, 154}
                    for grp in tree:
                        gname = grp.get("name", "").lower()
                        for ch in grp.get("children", []):
                            cname = ch.get("name", "").lower()
                            if gname == "chests" or "culus" in cname or cname in {
                                "buried chest",
                                "sealed chest",
                                "light-revealed chests",
                            }:
                                dyn_ids.add(int(ch["id"]))
                    wanted_ids = dyn_ids
                except Exception:
                    pass
            if pts_file.exists():
                raw = json.loads(pts_file.read_text(encoding="utf-8"))
                self._pins = [
                    p for p in raw.get("points", []) if p.get("l") in wanted_ids
                ]

    def _ws_and_sync_worker(self) -> None:
        """Listen on WebSocket for live position, route, and control-panel config updates."""
        async def run_ws() -> None:
            while self._running:
                self._load_local_assets_if_ready()
                try:
                    rr = self._session.get(f"{self.server_url}/api/route", timeout=2.0)
                    if rr.status_code == 200:
                        self._route_stops = rr.json().get("stops", [])
                    fr = self._session.get(f"{self.server_url}/api/found_pins", timeout=2.0)
                    if fr.status_code == 200:
                        self._found_ids = set(fr.json().get("found_ids", []))
                    cr = self._session.get(f"{self.server_url}/api/overlay/config", timeout=1.5)
                    if cr.status_code == 200:
                        cfg = cr.json()
                        self.root.after(0, lambda c=cfg: self.apply_remote_config(c))
                except Exception:
                    pass

                try:
                    async with websockets.connect(self.ws_url, open_timeout=3.0) as ws:
                        while self._running:
                            raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
                            msg = json.loads(raw)
                            mtype = msg.get("type")
                            if mtype == "route":
                                self._route_stops = msg.get("route", {}).get("stops", [])
                            elif mtype == "overlay_config":
                                cfg = msg.get("config", {})
                                self.root.after(0, lambda c=cfg: self.apply_remote_config(c))
                            else:
                                self._target_pos = msg
                except asyncio.TimeoutError:
                    continue
                except Exception:
                    try:
                        sr = self._session.get(f"{self.server_url}/api/status", timeout=1.5)
                        if sr.status_code == 200:
                            self._target_pos = sr.json().get("position", self._target_pos)
                    except Exception:
                        pass
                    await asyncio.sleep(0.5)

        asyncio.run(run_ws())

    def _render_loop(self) -> None:
        if not self._running:
            return
        pos = self._target_pos
        tx = float(pos.get("p0_x", self._disp_p0_x))
        ty = float(pos.get("p0_y", self._disp_p0_y))
        ta = float(pos.get("angle_deg", 0.0))

        if not self._disp_init or math.hypot(tx - self._disp_p0_x, ty - self._disp_p0_y) > 800.0:
            self._disp_p0_x, self._disp_p0_y, self._disp_angle = tx, ty, ta
            self._disp_init = True
        else:
            k = 0.42
            self._disp_p0_x += (tx - self._disp_p0_x) * k
            self._disp_p0_y += (ty - self._disp_p0_y) * k
            d_ang = ((ta - self._disp_angle + 540.0) % 360.0) - 180.0
            self._disp_angle = (self._disp_angle + d_ang * k) % 360.0

        hx = float(pos.get("hoyo_x", 0.0))
        hy = float(pos.get("hoyo_y", 0.0))
        if self._route_stops and pos.get("found"):
            first = self._route_stops[0]
            dist = math.hypot(float(first["x"]) - hx, float(first["y"]) - hy)
            if dist <= 32.0 and self._last_chime_pin_id != int(first["id"]):
                self._last_chime_pin_id = int(first["id"])
                play_soft_chime()

        img = self._render_radar_frame(self._disp_p0_x, self._disp_p0_y, self._disp_angle)
        self._photo = ImageTk.PhotoImage(img)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor=tk.NW, image=self._photo)

        self.root.after(33, self._render_loop)

    def _apply_rounded_bezel(self, im: Image.Image) -> Image.Image:
        """Clip pure radar map into a curvy viewport with a glowing rim."""
        w, h = im.size
        r = min(self.CORNER_RADIUS, max(10, min(w, h) // 8))
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle((1, 1, w - 2, h - 2), radius=r, fill=255)
        shell_bg = Image.new("RGB", (w, h), (7, 12, 23))
        composed = Image.composite(im.convert("RGB"), shell_bg, mask).convert("RGBA")
        rim = ImageDraw.Draw(composed, "RGBA")
        outline_c = (244, 114, 182, 165) if self.click_through else (56, 189, 248, 135)
        rim.rounded_rectangle((1, 1, w - 2, h - 2), radius=r, outline=outline_c, width=2)
        # Subtle bottom-right resize curve dots
        for dx, dy in ((14, 8), (9, 13), (9, 8)):
            rim.ellipse((w - dx - 2, h - dy - 2, w - dx, h - dy), fill=(56, 189, 248, 120))
        return composed.convert("RGB")

    def _render_radar_frame(self, p0_x: float, p0_y: float, angle_deg: float) -> Image.Image:
        w_out, h_out = self.map_w, self.map_h
        if self._cv_map_rgb is None or self._cv_meta is None:
            im = Image.new("RGB", (w_out, h_out), (10, 16, 32))
            d = ImageDraw.Draw(im)
            d.text((22, h_out // 2 - 10), "Waiting for map data...", fill=(56, 189, 248))
            return self._apply_rounded_bezel(im)

        scale = float(self._cv_meta["p0_per_cv_px"])
        cv_x = (p0_x - float(self._cv_meta["p0_offset_x"])) / scale
        cv_y = (p0_y - float(self._cv_meta["p0_offset_y"])) / scale

        min_dim = max(1, min(w_out, h_out))
        px_per_cv = (min_dim / 2.0) / float(self.zoom_radius_cv)
        rad_x = (w_out / 2.0) / px_per_cv
        rad_y = (h_out / 2.0) / px_per_cv

        pad_mul = 1.45 if self.heading_up else 1.0
        half_crop_w = rad_x * pad_mul
        half_crop_h = rad_y * pad_mul

        h_img, w_img = self._cv_map_rgb.shape[:2]
        x0 = max(0, int(cv_x - half_crop_w))
        y0 = max(0, int(cv_y - half_crop_h))
        x1 = min(w_img, int(cv_x + half_crop_w))
        y1 = min(h_img, int(cv_y + half_crop_h))

        crop = self._cv_map_rgb[y0:y1, x0:x1]
        if crop.size == 0:
            return self._apply_rounded_bezel(Image.new("RGB", (w_out, h_out), (10, 16, 32)))

        render_w = max(1, int(round((x1 - x0) * px_per_cv)))
        render_h = max(1, int(round((y1 - y0) * px_per_cv)))
        im = Image.fromarray(crop).resize((render_w, render_h), Image.Resampling.BICUBIC)
        draw = ImageDraw.Draw(im, "RGBA")

        ox, oy = self._cv_meta["origin"]
        off_x = float(self._cv_meta["p0_offset_x"])
        off_y = float(self._cv_meta["p0_offset_y"])

        for p in self._pins:
            if p["id"] in self._found_ids:
                continue
            px_cv = ((ox + p["x"]) - off_x) / scale
            py_cv = ((oy + p["y"]) - off_y) / scale
            if x0 <= px_cv <= x1 and y0 <= py_cv <= y1:
                rx = (px_cv - x0) * px_per_cv
                ry = (py_cv - y0) * px_per_cv
                draw.ellipse(
                    (rx - 4, ry - 4, rx + 4, ry + 4),
                    fill=(58, 211, 193, 230),
                    outline=(229, 198, 135, 255),
                )

        cx = (cv_x - x0) * px_per_cv
        cy = (cv_y - y0) * px_per_cv

        if self._route_stops:
            poly_pts: list[tuple[float, float]] = [(cx, cy)]
            stop_coords: list[tuple[int, float, float, bool]] = []
            for idx, stop in enumerate(self._route_stops, start=1):
                spx = ((ox + float(stop["x"])) - off_x) / scale
                spy = ((oy + float(stop["y"])) - off_y) / scale
                rx = (spx - x0) * px_per_cv
                ry = (spy - y0) * px_per_cv
                poly_pts.append((rx, ry))
                if 0 <= rx <= render_w and 0 <= ry <= render_h:
                    stop_coords.append((idx, rx, ry, bool(stop.get("teleport"))))
            if len(poly_pts) >= 2:
                draw.line(poly_pts, fill=(0, 119, 255, 135), width=8)
                draw.line(poly_pts, fill=(56, 189, 248, 255), width=3)
            for idx, rx, ry, is_tp in stop_coords:
                r_dot = 7 if idx == 1 else 5
                fill_c = (229, 198, 135, 255) if is_tp else ((56, 189, 248, 255) if idx == 1 else (2, 132, 199, 245))
                draw.ellipse(
                    (rx - r_dot, ry - r_dot, rx + r_dot, ry + r_dot),
                    fill=fill_c,
                    outline=(255, 255, 255, 255),
                    width=2,
                )

        if self.heading_up:
            im = im.rotate(angle_deg, resample=Image.Resampling.BILINEAR, center=(cx, cy))
            left_c = int(round(cx - w_out / 2.0))
            top_c = int(round(cy - h_out / 2.0))
            im = im.crop((left_c, top_c, left_c + w_out, top_c + h_out))
            draw = ImageDraw.Draw(im, "RGBA")
            dcx, dcy = w_out / 2.0, h_out / 2.0
            draw_ang = 0.0
        else:
            left_c = int(round(cx - w_out / 2.0))
            top_c = int(round(cy - h_out / 2.0))
            im = im.crop((left_c, top_c, left_c + w_out, top_c + h_out))
            draw = ImageDraw.Draw(im, "RGBA")
            dcx, dcy = w_out / 2.0, h_out / 2.0
            draw_ang = math.radians(angle_deg)

        # Range ring around player
        ring_r = min(w_out, h_out) * 0.24
        draw.ellipse(
            (dcx - ring_r, dcy - ring_r, dcx + ring_r, dcy + ring_r),
            outline=(56, 189, 248, 45),
            width=1,
        )

        # Orbiting North badge
        n_rad = (min(w_out, h_out) / 2.0) - 16
        n_ang = math.radians(-angle_deg if self.heading_up else 0.0)
        nx = w_out / 2.0 + n_rad * math.sin(n_ang)
        ny = h_out / 2.0 - n_rad * math.cos(n_ang)
        draw.ellipse((nx - 8, ny - 8, nx + 8, ny + 8), fill=(225, 29, 72, 235), outline=(255, 255, 255, 230), width=1)
        draw.text((nx - 3, ny - 6), "N", fill=(255, 255, 255, 255))

        # Player marker + FOV cone
        fov = math.radians(30)
        cone_r = 40
        p1 = (dcx + cone_r * math.sin(draw_ang - fov), dcy - cone_r * math.cos(draw_ang - fov))
        p2 = (dcx + cone_r * math.sin(draw_ang + fov), dcy - cone_r * math.cos(draw_ang + fov))
        draw.polygon([(dcx, dcy), p1, p2], fill=(56, 189, 248, 120))

        tip = (dcx + 11 * math.sin(draw_ang), dcy - 11 * math.cos(draw_ang))
        left = (dcx + 7 * math.sin(draw_ang - 2.3), dcy - 7 * math.cos(draw_ang - 2.3))
        right = (dcx + 7 * math.sin(draw_ang + 2.3), dcy - 7 * math.cos(draw_ang + 2.3))
        draw.ellipse((dcx - 8, dcy - 8, dcx + 8, dcy + 8), fill=(10, 16, 32, 240), outline=(56, 189, 248, 255), width=2)
        draw.polygon([tip, left, right], fill=(255, 255, 255, 255))

        # Subtle floating status dot (top-left) and #1 target distance pill (bottom-left)
        st_name = str(self._target_pos.get("state", "IDLE"))
        dot_rgb = (52, 211, 153, 235) if st_name in ("LOCKED", "TRACKING", "SUBREALM") else ((56, 189, 248, 235) if st_name == "SIMULATED" else (229, 198, 135, 235))
        draw.ellipse((14, 14, 22, 22), fill=dot_rgb, outline=(7, 12, 23, 255), width=1)

        if self._route_stops:
            first_s = self._route_stops[0]
            h_cur = float(self._target_pos.get("hoyo_x", 0.0))
            v_cur = float(self._target_pos.get("hoyo_y", 0.0))
            dist_m = int(round(math.hypot(float(first_s["x"]) - h_cur, float(first_s["y"]) - v_cur)))
            pill_lbl = str(first_s.get("label_name", "Target"))[:20]
            pill_txt = f"#1 {pill_lbl} | {dist_m}m"
            try:
                fnt = ImageFont.truetype("segoeui.ttf", 11)
            except Exception:
                fnt = None
            pw = min(w_out - 36, max(118, len(pill_txt) * 6 + 20))
            py0 = h_out - 30
            draw.rounded_rectangle(
                (12, py0, 12 + pw, h_out - 9),
                radius=10,
                fill=(7, 12, 23, 200),
                outline=(229, 198, 135, 175) if first_s.get("teleport") else (56, 189, 248, 175),
                width=1,
            )
            draw.text((20, py0 + (3 if fnt else 4)), pill_txt, font=fnt, fill=(238, 242, 249, 255))

        return self._apply_rounded_bezel(im)

    def close(self) -> None:
        self._running = False
        for hk_id in getattr(self, "_registered_hotkeys", []):
            try:
                ctypes.windll.user32.UnregisterHotKey(None, hk_id)
            except Exception:
                pass
        self._registered_hotkeys = []
        self._save_overlay_state()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    overlay = MiniRadarOverlay()
    overlay.run()


if __name__ == "__main__":
    main()
