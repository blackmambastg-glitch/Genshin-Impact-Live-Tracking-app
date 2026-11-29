"""Fetch, cache, and index HoYoLAB Teyvat map tiles, metadata, and exploration pins."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from html import unescape
from io import BytesIO
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import requests
from PIL import Image

from .config import (
    DATA_DIR,
    DB_PATH,
    HOYOLAB_INFO_URL,
    HOYOLAB_POINTS_URL,
    HOYOLAB_TILE_BASE,
    HOYOLAB_TREE_URL,
    TILES_DIR,
    ZOOM_TO_RES,
)

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
TILE_SIZE = 256

SUBREALMS: dict[int, str] = {
    7: "Enkanomiya",
    9: "The Chasm: Underground Mines",
    34: "Sea of Bygone Eras",
    36: "Ancient Sacred Mountain",
}
_HTML_TAG_RE = re.compile(r"<[^>]+>")


class MapDataManager:
    """Manages HoYoLAB map metadata, stitched CV reference map, tile cache, and pins."""

    def __init__(self, data_dir: Path = DATA_DIR, tiles_dir: Path = TILES_DIR) -> None:
        self.data_dir = data_dir
        self.tiles_dir = tiles_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.tiles_dir.mkdir(parents=True, exist_ok=True)

        self.meta_path = self.data_dir / "map_meta.json"
        self.tree_path = self.data_dir / "label_tree.json"
        self.points_path = self.data_dir / "points_cache.json"
        self.cv_map_path = self.data_dir / "teyvat_n1.png"
        self.cv_meta_path = self.data_dir / "teyvat_n1_meta.json"

        self._session = requests.Session()
        self._session.headers.update({"User-Agent": USER_AGENT})
        self._tile_lock = threading.Lock()
        self._pins_cache: dict[str, Any] | None = None
        self._meta_cache: dict[str, Any] | None = None

    def get_map_meta(self, force_refresh: bool = False) -> dict[str, Any]:
        """Return normalized HoYoLAB detail_v2 metadata, caching on disk."""
        if self._meta_cache is not None and not force_refresh:
            return self._meta_cache

        if self.meta_path.exists() and not force_refresh:
            self._meta_cache = json.loads(self.meta_path.read_text(encoding="utf-8"))
            return self._meta_cache

        resp = self._session.get(HOYOLAB_INFO_URL, timeout=15)
        resp.raise_for_status()
        payload = resp.json()
        info = payload["data"]["info"]
        dv2 = info["detail_v2"]
        meta = {
            "map_id": 2,
            "name": info.get("name", "Teyvat"),
            "map_version": dv2["map_version"],
            "total_size": dv2["total_size"],
            "padding": dv2["padding"],
            "origin": dv2["origin"],
            "original_map_size": dv2["original_map_size"],
            "min_zoom": dv2.get("min_zoom", -4),
            "max_zoom": dv2.get("max_zoom", 0),
            "tile_size": TILE_SIZE,
        }
        self.meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        self._meta_cache = meta
        return meta

    def tile_url(self, map_version: str, z: int, x: int, y: int) -> str:
        res = ZOOM_TO_RES[z]
        return f"{HOYOLAB_TILE_BASE}/{map_version}/{x}_{y}_{res}.webp"

    def get_tile_bytes(self, z: int, x: int, y: int) -> bytes | None:
        """Return cached tile bytes or download from HoYoverse CDN."""
        if z not in ZOOM_TO_RES or x < 0 or y < 0:
            return None
        meta = self.get_map_meta()
        version = meta["map_version"]
        scale = 2 ** (-z)  # z=0 -> 1, z=-1 -> 2, z=-2 -> 4, ...
        max_tx = meta["total_size"][0] // (TILE_SIZE * scale)
        max_ty = meta["total_size"][1] // (TILE_SIZE * scale)
        if x >= max_tx or y >= max_ty:
            return None

        tile_file = self.tiles_dir / version / ZOOM_TO_RES[z] / f"{x}_{y}.webp"
        if tile_file.exists():
            return tile_file.read_bytes()

        url = self.tile_url(version, z, x, y)
        try:
            resp = self._session.get(url, timeout=12)
            if resp.status_code != 200:
                return None
            data = resp.content
            with self._tile_lock:
                tile_file.parent.mkdir(parents=True, exist_ok=True)
                tile_file.write_bytes(data)
            return data
        except requests.RequestException:
            return None

    def ensure_cv_reference_map(
        self, progress_cb: Any = None, force_rebuild: bool = False, zoom: int = -1
    ) -> tuple[np.ndarray, dict[str, Any]]:
        """Download N1 (1/2 P0) or N2 tiles for the non-padding Teyvat area and stitch a CV map."""
        meta = self.get_map_meta()
        version = meta["map_version"]
        cv_map_path = self.data_dir / (f"teyvat_n1.png" if zoom == -1 else f"teyvat_n2.png")
        cv_meta_path = self.data_dir / (f"teyvat_n1_meta.json" if zoom == -1 else f"teyvat_n2_meta.json")
        self.cv_map_path = cv_map_path
        self.cv_meta_path = cv_meta_path

        if (
            not force_rebuild
            and cv_map_path.exists()
            and cv_meta_path.exists()
        ):
            cv_meta = json.loads(cv_meta_path.read_text(encoding="utf-8"))
            if cv_meta.get("map_version") == version and cv_meta.get("zoom") == zoom:
                img = cv2.imread(str(cv_map_path), cv2.IMREAD_COLOR)
                if img is not None:
                    return img, cv_meta

        # zoom=-1 -> N1 (2 P0 px per CV px, 1 tile = 512 P0 px); zoom=-2 -> N2 (4 P0 px)
        cv_scale = 2 ** (-zoom)
        tile_p0_span = TILE_SIZE * cv_scale
        pad_x, pad_y = meta["padding"]
        tot_w, tot_h = meta["total_size"]

        tx_min = max(0, pad_x // tile_p0_span)
        tx_max = min(tot_w // tile_p0_span - 1, (tot_w - pad_x) // tile_p0_span)
        ty_min = max(0, pad_y // tile_p0_span)
        ty_max = min(tot_h // tile_p0_span - 1, (tot_h - pad_y) // tile_p0_span)

        coords = [
            (tx, ty)
            for ty in range(ty_min, ty_max + 1)
            for tx in range(tx_min, tx_max + 1)
        ]
        total = len(coords)
        done = 0

        width_px = (tx_max - tx_min + 1) * TILE_SIZE
        height_px = (ty_max - ty_min + 1) * TILE_SIZE
        canvas = Image.new("RGB", (width_px, height_px), (17, 22, 32))

        def fetch_one(coord: tuple[int, int]) -> tuple[int, int, bytes | None]:
            tx, ty = coord
            return tx, ty, self.get_tile_bytes(zoom, tx, ty)

        with ThreadPoolExecutor(max_workers=24) as pool:
            futures = [pool.submit(fetch_one, c) for c in coords]
            for fut in as_completed(futures):
                tx, ty, raw = fut.result()
                done += 1
                if raw and len(raw) > 100:
                    try:
                        tile_im = Image.open(BytesIO(raw)).convert("RGB")
                        canvas.paste(
                            tile_im,
                            ((tx - tx_min) * TILE_SIZE, (ty - ty_min) * TILE_SIZE),
                        )
                    except OSError:
                        pass
                if progress_cb and (done % 40 == 0 or done == total):
                    progress_cb(done, total)

        bgr = cv2.cvtColor(np.array(canvas), cv2.COLOR_RGB2BGR)
        cv2.imwrite(str(cv_map_path), bgr)

        cv_meta = {
            "map_version": version,
            "zoom": zoom,
            "p0_per_cv_px": cv_scale,
            "p0_offset_x": tx_min * tile_p0_span,
            "p0_offset_y": ty_min * tile_p0_span,
            "origin": meta["origin"],
            "cv_width": width_px,
            "cv_height": height_px,
        }
        cv_meta_path.write_text(json.dumps(cv_meta, indent=2), encoding="utf-8")
        return bgr, cv_meta

    def ensure_pins_data(self, force_refresh: bool = False) -> dict[str, Any]:
        """Download and normalize HoYoLAB label tree and exploration pins."""
        if self._pins_cache is not None and not force_refresh:
            return self._pins_cache

        if (
            not force_refresh
            and self.tree_path.exists()
            and self.points_path.exists()
        ):
            tree_data = json.loads(self.tree_path.read_text(encoding="utf-8"))
            points_data = json.loads(self.points_path.read_text(encoding="utf-8"))
            self._pins_cache = {"tree": tree_data, "points": points_data}
            return self._pins_cache

        tree_resp = self._session.get(HOYOLAB_TREE_URL, timeout=20)
        tree_resp.raise_for_status()
        raw_tree = tree_resp.json()["data"]["tree"]

        compact_tree = []
        for grp in raw_tree:
            children = []
            for ch in grp.get("children", []):
                children.append(
                    {
                        "id": ch["id"],
                        "name": ch["name"],
                        "icon": ch.get("icon", ""),
                        "point_count": ch.get("point_count", 0),
                    }
                )
            compact_tree.append(
                {
                    "id": grp["id"],
                    "name": grp["name"],
                    "icon": grp.get("icon", ""),
                    "children": children,
                }
            )

        pts_resp = self._session.get(HOYOLAB_POINTS_URL, timeout=45)
        pts_resp.raise_for_status()
        raw_pts = pts_resp.json()["data"]

        labels_by_id = {
            lbl["id"]: {
                "id": lbl["id"],
                "name": lbl["name"],
                "icon": lbl.get("icon", ""),
                "parent_id": lbl.get("parent_id", 0),
            }
            for lbl in raw_pts.get("label_list", [])
        }
        compact_points = []
        for p in raw_pts.get("point_list", []):
            item: dict[str, Any] = {
                "id": p["id"],
                "l": p["label_id"],
                "x": round(float(p["x_pos"]), 2),
                "y": round(float(p["y_pos"]), 2),
                "z": int(p.get("z_level", 0) or 0),
            }
            pg = p.get("point_group")
            if isinstance(pg, dict) and pg.get("floor_id") is not None:
                item["g"] = int(pg["floor_id"])
            compact_points.append(item)

        # Update point_count on tree leaves accurately
        counts: dict[int, int] = {}
        for pt in compact_points:
            counts[pt["l"]] = counts.get(pt["l"], 0) + 1
        for grp in compact_tree:
            for ch in grp["children"]:
                ch["point_count"] = counts.get(ch["id"], 0)

        points_payload = {"labels": labels_by_id, "points": compact_points}
        self.tree_path.write_text(json.dumps(compact_tree), encoding="utf-8")
        self.points_path.write_text(json.dumps(points_payload), encoding="utf-8")
        self._pins_cache = {"tree": compact_tree, "points": points_payload}
        return self._pins_cache

    def ensure_subrealm_reference_map(
        self, map_id: int, zoom: int = -1, force_rebuild: bool = False
    ) -> tuple[np.ndarray, dict[str, Any]]:
        """Download and stitch a compact CV map for standalone realms (Chasm, Enkanomiya, Sea of Bygone Eras)."""
        sub_dir = self.data_dir / "subrealms"
        sub_dir.mkdir(parents=True, exist_ok=True)
        img_path = sub_dir / f"map_{map_id}_z{zoom}.png"
        meta_path = sub_dir / f"map_{map_id}_z{zoom}_meta.json"

        info_url = f"https://sg-public-api.hoyolab.com/common/map_user/ys_obc/v1/map/info?map_id={map_id}&app_sn=ys_obc&lang=en-us"
        if not force_rebuild and img_path.exists() and meta_path.exists():
            cv_meta = json.loads(meta_path.read_text(encoding="utf-8"))
            img = cv2.imread(str(img_path), cv2.IMREAD_COLOR)
            if img is not None:
                return img, cv_meta

        resp = self._session.get(info_url, timeout=12)
        resp.raise_for_status()
        info = resp.json()["data"]["info"]
        dv2 = info["detail_v2"]
        version = dv2["map_version"]
        tot_w, tot_h = dv2["total_size"]
        pad_x, pad_y = dv2["padding"]
        cv_scale = 2 ** (-zoom)
        tile_p0_span = TILE_SIZE * cv_scale
        res_str = ZOOM_TO_RES[zoom]

        tx_min = max(0, pad_x // tile_p0_span)
        tx_max = min(tot_w // tile_p0_span - 1, (tot_w - pad_x) // tile_p0_span)
        ty_min = max(0, pad_y // tile_p0_span)
        ty_max = min(tot_h // tile_p0_span - 1, (tot_h - pad_y) // tile_p0_span)

        width_px = (tx_max - tx_min + 1) * TILE_SIZE
        height_px = (ty_max - ty_min + 1) * TILE_SIZE
        canvas = Image.new("RGB", (width_px, height_px), (17, 22, 32))
        coords = [(tx, ty) for ty in range(ty_min, ty_max + 1) for tx in range(tx_min, tx_max + 1)]

        def fetch_sub(c: tuple[int, int]) -> tuple[int, int, bytes | None]:
            tx, ty = c
            tile_file = self.tiles_dir / f"map_{map_id}" / version / res_str / f"{tx}_{ty}.webp"
            if tile_file.exists():
                return tx, ty, tile_file.read_bytes()
            url = f"https://act-webstatic.hoyoverse.com/map_manage/map/{map_id}/{version}/{tx}_{ty}_{res_str}.webp"
            try:
                r = self._session.get(url, timeout=10)
                if r.status_code == 200:
                    with self._tile_lock:
                        tile_file.parent.mkdir(parents=True, exist_ok=True)
                        tile_file.write_bytes(r.content)
                    return tx, ty, r.content
            except requests.RequestException:
                pass
            return tx, ty, None

        with ThreadPoolExecutor(max_workers=12) as pool:
            for tx, ty, raw in pool.map(fetch_sub, coords):
                if raw and len(raw) > 100:
                    try:
                        tile_im = Image.open(BytesIO(raw)).convert("RGB")
                        canvas.paste(tile_im, ((tx - tx_min) * TILE_SIZE, (ty - ty_min) * TILE_SIZE))
                    except OSError:
                        pass

        bgr = cv2.cvtColor(np.array(canvas), cv2.COLOR_RGB2BGR)
        cv2.imwrite(str(img_path), bgr)
        cv_meta = {
            "map_id": map_id,
            "realm_name": info.get("name", SUBREALMS.get(map_id, f"Realm {map_id}")),
            "map_version": version,
            "zoom": zoom,
            "p0_per_cv_px": cv_scale,
            "p0_offset_x": tx_min * tile_p0_span,
            "p0_offset_y": ty_min * tile_p0_span,
            "origin": dv2["origin"],
            "cv_width": width_px,
            "cv_height": height_px,
        }
        meta_path.write_text(json.dumps(cv_meta, indent=2), encoding="utf-8")
        return bgr, cv_meta

    def fetch_pin_guide(self, pin_id: int) -> dict[str, Any]:
        """Fetch & cache HoYoLAB community hint and screenshot for a pin."""
        cache_path = self.data_dir / "pin_guides_cache.json"
        if not hasattr(self, "_guides_cache"):
            if cache_path.exists():
                try:
                    self._guides_cache: dict[str, Any] = json.loads(
                        cache_path.read_text(encoding="utf-8")
                    )
                except (OSError, json.JSONDecodeError):
                    self._guides_cache = {}
            else:
                self._guides_cache = {}

        key = str(int(pin_id))
        if key in self._guides_cache:
            return self._guides_cache[key]

        guide = {
            "pin_id": int(pin_id),
            "hint": "",
            "img": "",
            "z_level": 0,
            "author": "",
        }
        try:
            url = (
                "https://sg-public-api-static.hoyolab.com/common/map_user/ys_obc/v1/map/point/info"
                f"?map_id=2&point_id={int(pin_id)}&app_sn=ys_obc&lang=en-us"
            )
            r = self._session.get(url, timeout=8)
            if r.status_code == 200:
                info = r.json().get("data", {}).get("info") or {}
                raw_content = unescape(str(info.get("content") or ""))
                clean_hint = " ".join(_HTML_TAG_RE.sub(" ", raw_content).split())
                img_url = str(info.get("img") or "")
                if not img_url and isinstance(info.get("url_list"), list) and info["url_list"]:
                    first_u = info["url_list"][0]
                    if isinstance(first_u, dict):
                        img_url = str(first_u.get("url") or "")
                    elif isinstance(first_u, str):
                        img_url = first_u
                guide = {
                    "pin_id": int(pin_id),
                    "hint": clean_hint[:320],
                    "img": img_url,
                    "z_level": int(info.get("z_level", 0) or 0),
                    "author": str(info.get("author_name") or ""),
                }
        except Exception:
            pass

        self._guides_cache[key] = guide
        try:
            if len(self._guides_cache) > 500:
                # Trim oldest entries to keep cache light
                keys = list(self._guides_cache.keys())[-400:]
                self._guides_cache = {k: self._guides_cache[k] for k in keys}
            cache_path.write_text(json.dumps(self._guides_cache), encoding="utf-8")
        except OSError:
            pass
        return guide


class FoundPinsStore:
    """SQLite persistence for locally marked/found exploration pins with respawn timestamps."""

    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self.db_path))

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS found_pins (
                    pin_id INTEGER PRIMARY KEY,
                    marked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    collected_at REAL
                )
                """
            )
            cols = {
                row[1]
                for row in conn.execute("PRAGMA table_info(found_pins)").fetchall()
            }
            if "collected_at" not in cols:
                conn.execute("ALTER TABLE found_pins ADD COLUMN collected_at REAL")
            conn.commit()

    def list_found(self) -> list[int]:
        with self._connect() as conn:
            rows = conn.execute("SELECT pin_id FROM found_pins").fetchall()
        return [int(r[0]) for r in rows]

    def list_found_records(self) -> dict[int, float]:
        """Return mapping of {pin_id: collected_at_epoch} (defaults legacy nulls to 0.0)."""
        with self._connect() as conn:
            rows = conn.execute("SELECT pin_id, collected_at FROM found_pins").fetchall()
        return {int(r[0]): float(r[1]) if r[1] is not None else 0.0 for r in rows}

    def set_found(
        self, pin_id: int, found: bool, collected_at: float | None = None
    ) -> list[int]:
        ts = float(collected_at) if collected_at is not None else time.time()
        with self._connect() as conn:
            if found:
                conn.execute(
                    """
                    INSERT INTO found_pins (pin_id, collected_at) VALUES (?, ?)
                    ON CONFLICT(pin_id) DO UPDATE SET
                        collected_at = excluded.collected_at,
                        marked_at = CURRENT_TIMESTAMP
                    """,
                    (int(pin_id), ts),
                )
            else:
                conn.execute("DELETE FROM found_pins WHERE pin_id = ?", (int(pin_id),))
            conn.commit()
        return self.list_found()

    def bulk_add_found(
        self, pin_ids: list[int], replace: bool = False, collected_at: float | None = None
    ) -> list[int]:
        ts = float(collected_at) if collected_at is not None else time.time()
        with self._connect() as conn:
            if replace:
                conn.execute("DELETE FROM found_pins")
            conn.executemany(
                "INSERT OR IGNORE INTO found_pins (pin_id, collected_at) VALUES (?, ?)",
                [(int(pid), ts) for pid in pin_ids],
            )
            conn.commit()
        return self.list_found()

    def clear_all(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM found_pins")
            conn.commit()
