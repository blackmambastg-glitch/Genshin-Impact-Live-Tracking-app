"""Shared Win32 rounded-window helpers and curvy pill widgets for desktop overlays."""

from __future__ import annotations

import ctypes
import threading
import tkinter as tk
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageTk

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WM_HOTKEY = 0x0312
PM_REMOVE = 0x0001
VK_F7 = 0x76
VK_F8 = 0x77
VK_F9 = 0x78
VK_F10 = 0x79

BG_SHELL = "#070c17"
BG_CARD = "#0c1426"
BG_PILL = "#13203b"
BG_PILL_HOVER = "#1d3158"
BORDER_SUBTLE = "#233759"
ACCENT_CYAN = "#38bdf8"
ACCENT_TEAL = "#3ad3c1"
ACCENT_GOLD = "#e5c687"
ACCENT_GREEN = "#34d399"
ACCENT_PINK = "#f472b6"
TEXT_MUTED = "#8fa2c0"
TEXT_LIGHT = "#eef2f9"


def set_window_click_through(hwnd: int, enabled: bool) -> bool:
    """Toggle WS_EX_TRANSPARENT | WS_EX_LAYERED on a Win32 window handle."""
    if not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        ex_style = int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
        if enabled:
            new_style = ex_style | WS_EX_LAYERED | WS_EX_TRANSPARENT
        else:
            new_style = (ex_style | WS_EX_LAYERED) & (~WS_EX_TRANSPARENT)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
        return True
    except Exception:
        return False


def apply_rounded_window(hwnd: int, width: int, height: int, radius: int = 20) -> bool:
    """Apply rounded Win11 DWM corners + curvy Win32 HRGN mask."""
    if not hwnd or width <= 0 or height <= 0:
        return False
    applied = False
    try:
        val = ctypes.c_int(2)  # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(val), ctypes.sizeof(val))
        border_bgr = ctypes.c_int(0x00593723)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 34, ctypes.byref(border_bgr), ctypes.sizeof(border_bgr)
        )
    except Exception:
        pass
    try:
        d = max(4, int(radius) * 2)
        hrgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, int(width) + 1, int(height) + 1, d, d)
        if hrgn:
            res = ctypes.windll.user32.SetWindowRgn(hwnd, hrgn, True)
            if res == 0:
                ctypes.windll.gdi32.DeleteObject(hrgn)
            else:
                applied = True
    except Exception:
        pass
    return applied


def get_top_hwnd(root: tk.Misc) -> int:
    try:
        user32 = ctypes.windll.user32
        return int(user32.GetParent(root.winfo_id())) or int(root.winfo_id())
    except Exception:
        return 0


def play_soft_chime() -> None:
    def _beep() -> None:
        try:
            import winsound

            winsound.Beep(740, 85)
        except Exception:
            pass

    threading.Thread(target=_beep, daemon=True).start()


def hex_to_rgba(hex_c: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = hex_c.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha


class PillButton(tk.Label):
    """Anti-aliased curvy pill button rendered via supersampled Pillow art."""

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Callable[[], Any],
        fg: str = TEXT_LIGHT,
        bg_shell: str = BG_SHELL,
        fill: str = BG_PILL,
        hover_fill: str = BG_PILL_HOVER,
        border: str = BORDER_SUBTLE,
        width: int = 72,
        height: int = 26,
        radius: int = 13,
        font_size: int = 8,
    ) -> None:
        self._cmd = command
        self._text = text
        self._fg = fg
        self._bg_shell = bg_shell
        self._fill = fill
        self._hover_fill = hover_fill
        self._border = border
        self._pill_w = width
        self._pill_h = height
        self._radius = radius
        self._hovered = False
        self._img_norm: ImageTk.PhotoImage | None = None
        self._img_hover: ImageTk.PhotoImage | None = None

        super().__init__(
            parent,
            text=text,
            fg=fg,
            bg=bg_shell,
            bd=0,
            highlightthickness=0,
            compound=tk.CENTER,
            font=("Segoe UI", font_size, "bold"),
            cursor="hand2",
        )
        self._rebuild_art()
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", lambda _e: self._cmd())

    def _render_pill(self, fill_hex: str, border_hex: str) -> ImageTk.PhotoImage:
        ss = 3
        w, h = self._pill_w * ss, self._pill_h * ss
        im = Image.new("RGBA", (w, h), hex_to_rgba(self._bg_shell, 255))
        d = ImageDraw.Draw(im)
        r = min(h // 2, self._radius * ss)
        d.rounded_rectangle(
            (ss, ss, w - ss - 1, h - ss - 1),
            radius=r,
            fill=hex_to_rgba(fill_hex, 255),
            outline=hex_to_rgba(border_hex, 220),
            width=ss,
        )
        im = im.resize((self._pill_w, self._pill_h), Image.Resampling.LANCZOS)
        return ImageTk.PhotoImage(im)

    def _rebuild_art(self) -> None:
        self._img_norm = self._render_pill(self._fill, self._border)
        self._img_hover = self._render_pill(self._hover_fill, self._border)
        super().config(image=self._img_hover if self._hovered else self._img_norm)

    def set_style(
        self,
        text: str | None = None,
        fg: str | None = None,
        fill: str | None = None,
        border: str | None = None,
    ) -> None:
        if text is not None:
            self._text = text
            super().config(text=text)
        if fg is not None:
            self._fg = fg
            super().config(fg=fg)
        changed_art = False
        if fill is not None and fill != self._fill:
            self._fill = fill
            changed_art = True
        if border is not None and border != self._border:
            self._border = border
            changed_art = True
        if changed_art:
            self._rebuild_art()

    def _on_enter(self, _e: tk.Event) -> None:
        self._hovered = True
        if self._img_hover is not None:
            super().config(image=self._img_hover)

    def _on_leave(self, _e: tk.Event) -> None:
        self._hovered = False
        if self._img_norm is not None:
            super().config(image=self._img_norm)


class CurvyOpacitySlider(tk.Canvas):
    """Sleek pill-shaped transparency slider with cyan progress fill & gold thumb."""

    def __init__(
        self,
        parent: tk.Misc,
        initial_pct: int,
        on_change: Callable[[int], None],
        width: int = 160,
        height: int = 20,
        bg: str = BG_CARD,
    ) -> None:
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=bg,
            bd=0,
            highlightthickness=0,
            cursor="hand2",
        )
        self._sl_w = width
        self._sl_h = height
        self._val = max(25, min(100, int(initial_pct)))
        self._on_change = on_change
        self.bind("<Button-1>", self._handle_pointer)
        self.bind("<B1-Motion>", self._handle_pointer)
        self._redraw()

    def get(self) -> int:
        return self._val

    def set(self, val: int | float) -> None:
        self._val = max(25, min(100, int(round(float(val)))))
        self._redraw()

    def _handle_pointer(self, event: tk.Event) -> None:
        pad = 8
        span = max(1, self._sl_w - 2 * pad)
        frac = max(0.0, min(1.0, (event.x - pad) / span))
        new_val = int(round((25 + frac * 75) / 5.0) * 5)
        if new_val != self._val:
            self._val = max(25, min(100, new_val))
            self._redraw()
            self._on_change(self._val)

    def _redraw(self) -> None:
        self.delete("all")
        pad = 8
        cy = self._sl_h // 2
        frac = (self._val - 25) / 75.0
        tx = int(round(pad + frac * (self._sl_w - 2 * pad)))
        self.create_line(pad, cy, self._sl_w - pad, cy, width=7, capstyle=tk.ROUND, fill="#16223d")
        if tx > pad:
            self.create_line(pad, cy, tx, cy, width=7, capstyle=tk.ROUND, fill=ACCENT_CYAN)
        self.create_oval(tx - 6, cy - 6, tx + 6, cy + 6, fill=ACCENT_GOLD, outline="#070c17", width=1.5)
