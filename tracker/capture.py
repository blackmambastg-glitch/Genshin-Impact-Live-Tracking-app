"""Passive Windows screen capture for the Genshin Impact minimap (no memory reading)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass

import cv2
import mss
import numpy as np
from PIL import ImageGrab

from .config import TrackerSettings

# Enable Per-Monitor V2 DPI awareness so Win32 client coordinates match physical pixels.
try:
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


@dataclass
class WindowRect:
    hwnd: int
    left: int
    top: int
    width: int
    height: int
    title: str
    is_foreground: bool


def find_game_window(title_hint: str = "Genshin Impact") -> WindowRect | None:
    """Locate the Genshin Impact client rectangle on screen via passive Win32 APIs."""
    user32 = ctypes.windll.user32
    fg_hwnd = int(user32.GetForegroundWindow())
    found: list[WindowRect] = []
    hint_lower = title_hint.lower()

    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        t_low = title.strip().lower()

        cls_buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls_buf, 128)
        cls_name = cls_buf.value

        is_unity_genshin = cls_name == "UnityWndClass" and (
            hint_lower in t_low or "genshin" in t_low or "原神" in title
        )
        is_exact_game_title = t_low in {hint_lower, "genshin impact", "genshinimpact", "原神"}
        if is_unity_genshin or is_exact_game_title:
            rect = wintypes.RECT()
            if user32.GetClientRect(hwnd, ctypes.byref(rect)):
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                if w >= 640 and h >= 360:
                    pt = wintypes.POINT(0, 0)
                    user32.ClientToScreen(hwnd, ctypes.byref(pt))
                    found.append(
                        WindowRect(
                            hwnd=int(hwnd),
                            left=int(pt.x),
                            top=int(pt.y),
                            width=int(w),
                            height=int(h),
                            title=title,
                            is_foreground=(int(hwnd) == fg_hwnd),
                        )
                    )
                    return False
        return True

    user32.EnumWindows(enum_proc(callback), 0)
    return found[0] if found else None


def is_roi_occluded(roi: dict[str, int], game_hwnd: int) -> bool:
    """Return True if a non-game foreground window covers the minimap ROI."""
    user32 = ctypes.windll.user32
    fg_hwnd = int(user32.GetForegroundWindow())
    if fg_hwnd == 0 or fg_hwnd == game_hwnd:
        return False
    rect = wintypes.RECT()
    if not user32.GetWindowRect(fg_hwnd, ctypes.byref(rect)):
        return False
    rx0 = roi["left"]
    ry0 = roi["top"]
    rx1 = rx0 + roi["width"]
    ry1 = ry0 + roi["height"]
    return (
        rect.left < rx1
        and rect.right > rx0
        and rect.top < ry1
        and rect.bottom > ry0
    )


def classify_loading_frame(minimap_bgr: np.ndarray | None) -> str | None:
    """Detect black screens or bright white/beige daytime teleport & domain loading screens."""
    if minimap_bgr is None or minimap_bgr.size == 0:
        return "DARK_SCREEN"
    gray = cv2.cvtColor(minimap_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    crop = gray[h // 4 : 3 * h // 4, w // 4 : 3 * w // 4]
    if crop.size == 0:
        return "DARK_SCREEN"
    mean = float(crop.mean())
    std = float(crop.std())
    if mean < 14.0:
        return "DARK_SCREEN"
    if (mean >= 208.0 and std < 14.0) or (std < 5.0 and mean >= 120.0):
        return "LOADING_SCREEN"
    if std < 5.0:
        return "DARK_SCREEN"
    return None


def is_loading_or_dark_frame(minimap_bgr: np.ndarray | None) -> bool:
    return classify_loading_frame(minimap_bgr) is not None


def detect_minimap_circle_hough(top_left_bgr: np.ndarray) -> tuple[int, int, int] | None:
    """Locate the circular minimap (x, y, size) inside a top-left client crop."""
    if top_left_bgr is None or top_left_bgr.size == 0:
        return None
    h, w = top_left_bgr.shape[:2]
    if h < 96 or w < 96:
        return None
    gray = cv2.cvtColor(top_left_bgr, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 1.2)
    min_r = max(28, int(min(h, w) * 0.16))
    max_r = max(min_r + 12, int(min(h, w) * 0.45))
    circles = cv2.HoughCircles(
        blur,
        cv2.HOUGH_GRADIENT,
        dp=1.2,
        minDist=max(40, min_r),
        param1=90,
        param2=28,
        minRadius=min_r,
        maxRadius=max_r,
    )
    if circles is None or len(circles) == 0:
        return None
    # Prefer candidates centered in the expected top-left HUD pocket
    best: tuple[float, int, int, int] | None = None
    for c in circles[0]:
        cx, cy, r = float(c[0]), float(c[1]), float(c[2])
        if cx - r * 0.9 < 0 or cy - r * 0.9 < 0:
            continue
        size = int(round(r * 2.15))
        x = max(0, int(round(cx - size / 2.0)))
        y = max(0, int(round(cy - size / 2.0)))
        # Slight preference for classic upper-left position & solid radius
        score = r - 0.15 * abs(cx - w * 0.35) - 0.15 * abs(cy - h * 0.38)
        if best is None or score > best[0]:
            best = (score, x, y, size)
    if best is None:
        return None
    _, x, y, size = best
    return x, y, max(64, size)


class MinimapCapturer:
    """Captures only the minimap ROI from the game window or primary monitor."""

    def __init__(self, settings: TrackerSettings) -> None:
        self.settings = settings
        self._sct: mss.mss | None = None
        self._auto_roi_by_size: dict[tuple[int, int], tuple[int, int, int]] = {}
        self._hough_attempted: set[tuple[int, int]] = set()

    def _get_sct(self) -> mss.mss:
        if self._sct is None:
            self._sct = mss.mss()
        return self._sct

    def _grab_box(self, box: dict[str, int]) -> np.ndarray | None:
        try:
            sct = self._get_sct()
            shot = sct.grab(box)
            bgra = np.array(shot, dtype=np.uint8)
            return bgra[:, :, :3].copy()
        except Exception:
            self.close()
            try:
                bbox = (
                    box["left"],
                    box["top"],
                    box["left"] + box["width"],
                    box["top"] + box["height"],
                )
                im = ImageGrab.grab(bbox=bbox, all_screens=True)
                rgb = np.array(im, dtype=np.uint8)
                return rgb[:, :, ::-1].copy()
            except Exception:
                return None

    def auto_detect_minimap_roi(self, win: WindowRect | None = None) -> tuple[int, int, int] | None:
        """Run one-shot Hough circle detection on the top-left 25% of the client area."""
        if win is None:
            win = (
                find_game_window(self.settings.window_title_hint)
                if self.settings.auto_window_detect
                else None
            )
        if win is None:
            return None
        crop_w = max(180, int(round(win.width * 0.25)))
        crop_h = max(180, int(round(win.height * 0.30)))
        tl_bgr = self._grab_box({"left": win.left, "top": win.top, "width": crop_w, "height": crop_h})
        hit = detect_minimap_circle_hough(tl_bgr) if tl_bgr is not None else None
        if hit is not None:
            self._auto_roi_by_size[(win.width, win.height)] = hit
        self._hough_attempted.add((win.width, win.height))
        return hit

    def compute_roi(self) -> tuple[dict[str, int], WindowRect | None]:
        """Compute physical screen coordinates for the minimap crop."""
        win = (
            find_game_window(self.settings.window_title_hint)
            if self.settings.auto_window_detect
            else None
        )
        if win is not None:
            aspect = win.width / max(1.0, float(win.height))
            key = (win.width, win.height)
            # For ultrawide (21:9+) or 16:10 displays, run a one-shot Hough check on top-left crop
            if (
                key not in self._hough_attempted
                and (aspect > 1.85 or aspect < 1.70)
            ):
                self.auto_detect_minimap_roi(win)

            if key in self._auto_roi_by_size:
                ox, oy, osize = self._auto_roi_by_size[key]
                return {
                    "left": win.left + ox,
                    "top": win.top + oy,
                    "width": osize,
                    "height": osize,
                }, win

            # Genshin HUD scales by client height across standard 16:9 resolutions
            scale = win.height / float(self.settings.reference_height)
            x = win.left + int(round(self.settings.minimap_x * scale))
            y = win.top + int(round(self.settings.minimap_y * scale))
            size = max(64, int(round(self.settings.minimap_size * scale)))
        else:
            x = int(self.settings.minimap_x)
            y = int(self.settings.minimap_y)
            size = max(64, int(self.settings.minimap_size))

        return {"left": x, "top": y, "width": size, "height": size}, win

    def capture(self) -> tuple[np.ndarray | None, dict[str, int], WindowRect | None]:
        """Return BGR minimap crop (or None if desktop capture is blocked), box, and window."""
        roi, win = self.compute_roi()
        bgr = self._grab_box(roi)
        return bgr, roi, win

    def close(self) -> None:
        if self._sct is not None:
            self._sct.close()
            self._sct = None
