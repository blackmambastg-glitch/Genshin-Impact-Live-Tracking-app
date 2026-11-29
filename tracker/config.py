"""Configuration defaults and persistent settings for Genshin Sync Map."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
TILES_DIR = DATA_DIR / "tiles"
WEB_DIR = BASE_DIR / "web"
SETTINGS_PATH = DATA_DIR / "settings.json"
DB_PATH = DATA_DIR / "progress.db"

HOYOLAB_INFO_URL = (
    "https://sg-public-api.hoyolab.com/common/map_user/ys_obc/v1/map/info"
    "?map_id=2&app_sn=ys_obc&lang=en-us"
)
HOYOLAB_TREE_URL = (
    "https://sg-public-api.hoyolab.com/common/map_user/ys_obc/v2/map/label/tree"
    "?map_id=2&app_sn=ys_obc&lang=en-us"
)
HOYOLAB_POINTS_URL = (
    "https://sg-public-api.hoyolab.com/common/map_user/ys_obc/v2/map/point/list"
    "?map_id=2&app_sn=ys_obc&lang=en-us"
)
HOYOLAB_TILE_BASE = "https://act-webstatic.hoyoverse.com/map_manage/map/2"

ZOOM_TO_RES = {
    0: "P0",
    -1: "N1",
    -2: "N2",
    -3: "N3",
    -4: "N4",
}


@dataclass
class TrackerSettings:
    """User-configurable tracker and capture parameters (1920x1080 defaults)."""

    # Top-left circular minimap region on a 1920x1080 client area.
    # Can be adjusted live in the web UI Calibration drawer.
    minimap_x: int = 62
    minimap_y: int = 19
    minimap_size: int = 210
    # Reference resolution used when computing minimap ROI scaling for non-1080p windows.
    reference_width: int = 1920
    reference_height: int = 1080
    # Tracking cadence and smoothing
    target_fps: float = 15.0
    smoothing_alpha: float = 0.82
    auto_window_detect: bool = True
    window_title_hint: str = "Genshin Impact"
    server_host: str = "0.0.0.0"
    server_port: int = 8765

    def save(self, path: Path = SETTINGS_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path = SETTINGS_PATH) -> "TrackerSettings":
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                valid_fields = {f for f in cls.__dataclass_fields__}
                filtered = {k: v for k, v in raw.items() if k in valid_fields}
                return cls(**filtered)
            except (OSError, json.JSONDecodeError, TypeError):
                pass
        settings = cls()
        settings.save(path)
        return settings
