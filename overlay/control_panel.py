"""Standalone curvy Control Deck app for Overlay transparency, routes, guides, and toggles."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from io import BytesIO
from pathlib import Path
from typing import Any

import requests
import websockets
from PIL import Image, ImageDraw, ImageTk

from tracker.config import BASE_DIR, DATA_DIR

from .widgets import (
    ACCENT_CYAN,
    ACCENT_GOLD,
    ACCENT_GREEN,
    ACCENT_PINK,
    ACCENT_TEAL,
    BG_CARD,
    BG_PILL,
    BG_SHELL,
    BORDER_SUBTLE,
    TEXT_LIGHT,
    TEXT_MUTED,
    CurvyOpacitySlider,
    PillButton,
    apply_rounded_window,
    get_top_hwnd,
)

CONTROL_STATE_PATH = DATA_DIR / "control_panel_state.json"

FARM_OPTIONS: list[tuple[str, str]] = [
    ("Furina — Lakelight Lily (48h)", "farm_furina"),
    ("Neuvillette — Lumitoile (48h)", "farm_neuvillette"),
    ("Arlecchino — Rainbow Rose (48h)", "farm_arlecchino"),
    ("Mavuika — Withering Purpurbloom (48h)", "farm_mavuika"),
    ("Xilonen — Brilliant Chrysanthemum (48h)", "farm_xilonen"),
    ("Nahida — Kalpalata Lotus (48h)", "farm_nahida"),
    ("Cyno — Scarab (48h)", "farm_cyno"),
    ("Kazuha — Sea Ganoderma (48h)", "farm_kazuha"),
    ("Weapon Crystal Ores (48h)", "farm_ores"),
    ("Artifacts / Investigation (24h)", "farm_investigation"),
]


class OverlayControlPanel:
    """Separate curvy companion app holding all toggles, transparency meter, and routes."""

    CORNER_RADIUS = 20

    def __init__(
        self,
        server_url: str = "http://127.0.0.1:8765",
        width: int = 356,
        height: int = 442,
        state_path: Path | None = CONTROL_STATE_PATH,
    ) -> None:
        self.server_url = server_url.rstrip("/")
        self.ws_url = self.server_url.replace("http://", "ws://").replace("https://", "wss://") + "/ws/position"
        self.panel_w = width
        self.panel_h = height
        self.state_path = state_path
        self._running = True
        self._session = requests.Session()

        self._ov_cfg: dict[str, Any] = {
            "alpha": 1.0,
            "zoom_radius_cv": 110,
            "heading_up": False,
            "click_through": False,
            "visible": True,
        }
        self._use_teleports = True
        self._group_layers = True
        self._skip_daily = True
        self._route_stops: list[dict[str, Any]] = []
        self._route_meta: dict[str, Any] = {}
        self._guide_pin_id: int | None = None
        self._guide_thumb_tk: ImageTk.PhotoImage | None = None
        self._tracker_running = False
        self._latest_pos: dict[str, Any] = {"state": "IDLE", "hoyo_x": 0.0, "hoyo_y": 0.0}
        self._drag_x = 0
        self._drag_y = 0

        self._load_pos()

        self.root = tk.Tk()
        self.root.title("Genshin Sync Controls")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=BG_SHELL)

        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        init_x = max(0, min(screen_w - self.panel_w, getattr(self, "_saved_x", 24)))
        init_y = max(0, min(screen_h - self.panel_h, getattr(self, "_saved_y", 24)))
        self.root.geometry(f"{self.panel_w}x{self.panel_h}+{init_x}+{init_y}")

        self.shell = tk.Frame(self.root, bg=BG_SHELL)
        self.shell.pack(fill=tk.BOTH, expand=True, padx=10, pady=8)

        # 1. Header Bar
        self.header = tk.Frame(self.shell, bg=BG_SHELL)
        self.header.pack(fill=tk.X, pady=(0, 6))

        self.status_dot = tk.Label(self.header, text="●", fg=ACCENT_CYAN, bg=BG_SHELL, font=("Segoe UI", 10))
        self.status_dot.pack(side=tk.LEFT, padx=(2, 4))

        self.title_lbl = tk.Label(
            self.header,
            text="Control Deck • IDLE",
            fg=TEXT_LIGHT,
            bg=BG_SHELL,
            font=("Segoe UI", 9, "bold"),
        )
        self.title_lbl.pack(side=tk.LEFT)

        PillButton(
            self.header,
            text="×",
            command=self.close,
            fg="#fca5a5",
            fill="#2b1420",
            hover_fill="#7f1d1d",
            border="#7f1d1d",
            width=26,
            height=22,
            radius=11,
            font_size=10,
        ).pack(side=tk.RIGHT)

        PillButton(
            self.header,
            text="Full Map",
            command=lambda: webbrowser.open(self.server_url),
            fg=ACCENT_CYAN,
            width=62,
            height=22,
            radius=11,
            font_size=7,
        ).pack(side=tk.RIGHT, padx=(0, 4))

        # 2. Live Tracker & Map Window Row
        card_trk = tk.Frame(self.shell, bg=BG_CARD, padx=8, pady=7)
        card_trk.pack(fill=tk.X, pady=(0, 6))

        trk_hdr = tk.Frame(card_trk, bg=BG_CARD)
        trk_hdr.pack(fill=tk.X, pady=(0, 5))
        tk.Label(trk_hdr, text="TRACKER & OVERLAY", fg=ACCENT_GOLD, bg=BG_CARD, font=("Segoe UI", 7, "bold")).pack(
            side=tk.LEFT
        )
        self.coords_lbl = tk.Label(trk_hdr, text="0, 0", fg=TEXT_MUTED, bg=BG_CARD, font=("Segoe UI", 8))
        self.coords_lbl.pack(side=tk.RIGHT)

        trk_row = tk.Frame(card_trk, bg=BG_CARD)
        trk_row.pack(fill=tk.X)

        self.track_btn = PillButton(
            trk_row,
            text="Start",
            command=self._toggle_tracker,
            fg=ACCENT_GREEN,
            bg_shell=BG_CARD,
            fill="#0d2b22",
            border="#17694b",
            width=66,
            height=25,
            radius=12,
        )
        self.track_btn.pack(side=tk.LEFT, padx=(0, 4))

        PillButton(
            trk_row,
            text="Re-Lock",
            command=lambda: self._post_bg("/api/tracker/relock", {}),
            fg=TEXT_LIGHT,
            bg_shell=BG_CARD,
            width=64,
            height=25,
            radius=12,
        ).pack(side=tk.LEFT, padx=(0, 4))

        self.vis_btn = PillButton(
            trk_row,
            text="Map: Shown",
            command=self._toggle_overlay_visible,
            fg=ACCENT_CYAN,
            bg_shell=BG_CARD,
            fill="#0f2744",
            border="#1d4f80",
            width=82,
            height=25,
            radius=12,
        )
        self.vis_btn.pack(side=tk.LEFT, padx=(0, 4))

        PillButton(
            trk_row,
            text="Open Map",
            command=self._launch_map_overlay,
            fg=TEXT_MUTED,
            bg_shell=BG_CARD,
            width=74,
            height=25,
            radius=12,
        ).pack(side=tk.RIGHT)

        # 3. Transparency Meter & Map Toggles
        card_disp = tk.Frame(self.shell, bg=BG_CARD, padx=8, pady=7)
        card_disp.pack(fill=tk.X, pady=(0, 6))

        tk.Label(card_disp, text="TRANSPARENCY & MAP DISPLAY", fg=ACCENT_GOLD, bg=BG_CARD, font=("Segoe UI", 7, "bold")).pack(
            anchor="w", pady=(0, 4)
        )

        op_row = tk.Frame(card_disp, bg=BG_CARD)
        op_row.pack(fill=tk.X, pady=(0, 6))
        tk.Label(op_row, text="Transparency", fg=TEXT_MUTED, bg=BG_CARD, font=("Segoe UI", 8)).pack(side=tk.LEFT)
        self.alpha_pct_lbl = tk.Label(op_row, text="100%", fg=ACCENT_GOLD, bg=BG_CARD, font=("Segoe UI", 8, "bold"), width=5)
        self.alpha_pct_lbl.pack(side=tk.RIGHT)
        self.opacity_slider = CurvyOpacitySlider(
            op_row,
            initial_pct=100,
            on_change=self._on_alpha_change,
            width=168,
            height=20,
            bg=BG_CARD,
        )
        self.opacity_slider.pack(side=tk.RIGHT, padx=4)

        disp_btns = tk.Frame(card_disp, bg=BG_CARD)
        disp_btns.pack(fill=tk.X)
        PillButton(
            disp_btns,
            text="Zoom −",
            command=lambda: self._adjust_zoom(1.22),
            fg=ACCENT_TEAL,
            bg_shell=BG_CARD,
            width=64,
            height=24,
            radius=12,
        ).pack(side=tk.LEFT, padx=(0, 4))

        PillButton(
            disp_btns,
            text="Zoom +",
            command=lambda: self._adjust_zoom(0.82),
            fg=ACCENT_TEAL,
            bg_shell=BG_CARD,
            width=64,
            height=24,
            radius=12,
        ).pack(side=tk.LEFT, padx=(0, 4))

        self.heading_btn = PillButton(
            disp_btns,
            text="North-Up",
            command=self._toggle_heading_up,
            fg=TEXT_MUTED,
            bg_shell=BG_CARD,
            width=76,
            height=24,
            radius=12,
        )
        self.heading_btn.pack(side=tk.LEFT, padx=(0, 4))

        self.ghost_btn = PillButton(
            disp_btns,
            text="Ghost F10",
            command=self._toggle_click_through,
            fg=TEXT_MUTED,
            bg_shell=BG_CARD,
            width=80,
            height=24,
            radius=12,
        )
        self.ghost_btn.pack(side=tk.RIGHT)

        # 4. Path Finder (Both All Chests & Primogem Routes + Farm Presets)
        card_route = tk.Frame(self.shell, bg=BG_CARD, padx=8, pady=7)
        card_route.pack(fill=tk.X, pady=(0, 6))

        rt_hdr = tk.Frame(card_route, bg=BG_CARD)
        rt_hdr.pack(fill=tk.X, pady=(0, 5))
        tk.Label(rt_hdr, text="BLUE PATH FINDER", fg=ACCENT_GOLD, bg=BG_CARD, font=("Segoe UI", 7, "bold")).pack(
            side=tk.LEFT
        )
        self.route_stats_lbl = tk.Label(rt_hdr, text="No active path", fg=TEXT_MUTED, bg=BG_CARD, font=("Segoe UI", 7))
        self.route_stats_lbl.pack(side=tk.RIGHT)

        rt_row1 = tk.Frame(card_route, bg=BG_CARD)
        rt_row1.pack(fill=tk.X, pady=(0, 5))
        PillButton(
            rt_row1,
            text="All Chests",
            command=lambda: self._compute_route("chests", "distance"),
            fg="#bae6fd",
            bg_shell=BG_CARD,
            fill="#0f2744",
            border="#1d4f80",
            width=84,
            height=26,
            radius=13,
        ).pack(side=tk.LEFT, padx=(0, 4))

        PillButton(
            rt_row1,
            text="Primos / Min",
            command=lambda: self._compute_route("chests", "value_per_min"),
            fg=ACCENT_GOLD,
            bg_shell=BG_CARD,
            fill="#262015",
            border="#6e5528",
            width=92,
            height=26,
            radius=13,
        ).pack(side=tk.LEFT, padx=(0, 4))

        PillButton(
            rt_row1,
            text="Oculi",
            command=lambda: self._compute_route("oculi", "distance"),
            fg=ACCENT_TEAL,
            bg_shell=BG_CARD,
            fill="#0e292d",
            border="#1f5a5f",
            width=58,
            height=26,
            radius=13,
        ).pack(side=tk.LEFT, padx=(0, 4))

        PillButton(
            rt_row1,
            text="Waypts",
            command=lambda: self._compute_route("waypoints", "distance"),
            fg=TEXT_LIGHT,
            bg_shell=BG_CARD,
            width=56,
            height=26,
            radius=13,
        ).pack(side=tk.RIGHT)

        rt_row2 = tk.Frame(card_route, bg=BG_CARD)
        rt_row2.pack(fill=tk.X, pady=(0, 5))
        PillButton(
            rt_row2,
            text="✓ Done #1 (F7)",
            command=self._mark_next_done,
            fg=ACCENT_GREEN,
            bg_shell=BG_CARD,
            fill="#0d2b22",
            border="#17694b",
            width=112,
            height=25,
            radius=12,
        ).pack(side=tk.LEFT, padx=(0, 4))

        PillButton(
            rt_row2,
            text="Re-Route (F9)",
            command=lambda: self._post_bg("/api/route/reroute", {}),
            fg=ACCENT_CYAN,
            bg_shell=BG_CARD,
            width=102,
            height=25,
            radius=12,
        ).pack(side=tk.LEFT, padx=(0, 4))

        PillButton(
            rt_row2,
            text="Clear",
            command=self._clear_route,
            fg=TEXT_MUTED,
            bg_shell=BG_CARD,
            width=76,
            height=25,
            radius=12,
        ).pack(side=tk.RIGHT)

        # Smart routing toggles
        tog_row = tk.Frame(card_route, bg=BG_CARD)
        tog_row.pack(fill=tk.X, pady=(0, 5))
        self.tp_btn = PillButton(
            tog_row,
            text="Teleports: ON",
            command=self._toggle_tp,
            fg=ACCENT_CYAN,
            bg_shell=BG_CARD,
            fill="#0f2744",
            border="#1d4f80",
            width=98,
            height=22,
            radius=11,
            font_size=7,
        )
        self.tp_btn.pack(side=tk.LEFT, padx=(0, 4))

        self.cave_btn = PillButton(
            tog_row,
            text="Group Caves: ON",
            command=self._toggle_caves,
            fg=ACCENT_CYAN,
            bg_shell=BG_CARD,
            fill="#0f2744",
            border="#1d4f80",
            width=108,
            height=22,
            radius=11,
            font_size=7,
        )
        self.cave_btn.pack(side=tk.LEFT, padx=(0, 4))

        self.daily_btn = PillButton(
            tog_row,
            text="48h Filter: ON",
            command=self._toggle_daily,
            fg=ACCENT_GREEN,
            bg_shell=BG_CARD,
            fill="#0d2b22",
            border="#17694b",
            width=92,
            height=22,
            radius=11,
            font_size=7,
        )
        self.daily_btn.pack(side=tk.RIGHT)

        # 48h Resource / Character Farm selector
        farm_row = tk.Frame(card_route, bg=BG_CARD)
        farm_row.pack(fill=tk.X)
        self._farm_var = tk.StringVar(value=FARM_OPTIONS[0][0])
        self._farm_map = dict(FARM_OPTIONS)
        farm_menu = tk.OptionMenu(farm_row, self._farm_var, *[x[0] for x in FARM_OPTIONS])
        farm_menu.config(
            bg=BG_PILL,
            fg=TEXT_LIGHT,
            activebackground="#1d3158",
            activeforeground=TEXT_LIGHT,
            highlightthickness=1,
            highlightbackground=BORDER_SUBTLE,
            bd=0,
            font=("Segoe UI", 8),
        )
        farm_menu["menu"].config(bg=BG_CARD, fg=TEXT_LIGHT, activebackground="#1d3158")
        farm_menu.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))

        PillButton(
            farm_row,
            text="Farm",
            command=lambda: self._compute_route(self._farm_map.get(self._farm_var.get(), "farm_furina"), "distance"),
            fg=ACCENT_GOLD,
            bg_shell=BG_CARD,
            fill="#262015",
            border="#6e5528",
            width=58,
            height=24,
            radius=12,
        ).pack(side=tk.RIGHT)

        # 5. Stop #1 Guide Card
        card_guide = tk.Frame(self.shell, bg=BG_CARD, padx=8, pady=7)
        card_guide.pack(fill=tk.BOTH, expand=True)
        self.guide_thumb_lbl = tk.Label(card_guide, bg=BG_CARD)
        self.guide_thumb_lbl.pack(side=tk.LEFT, padx=(0, 6))
        self.guide_lbl = tk.Label(
            card_guide,
            text="Stop #1 Guide: Pick All Chests or Primos / Min above.",
            fg="#cdd9ec",
            bg=BG_CARD,
            font=("Segoe UI", 8),
            anchor="nw",
            justify=tk.LEFT,
            wraplength=245,
        )
        self.guide_lbl.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # Drag-to-move bindings on shell & headers
        for w in (self.shell, self.header, self.title_lbl, self.status_dot):
            w.bind("<Button-1>", self._start_drag)
            w.bind("<B1-Motion>", self._on_drag)
            w.bind("<ButtonRelease-1>", lambda _e: self._save_pos())

        self.root.update_idletasks()
        apply_rounded_window(get_top_hwnd(self.root), self.panel_w, self.panel_h, radius=self.CORNER_RADIUS)

        threading.Thread(target=self._sync_worker, daemon=True).start()
        self.root.after(180, self._ui_tick)

    def _load_pos(self) -> None:
        if self.state_path is not None and self.state_path.exists():
            try:
                st = json.loads(self.state_path.read_text(encoding="utf-8"))
                self._saved_x = int(st.get("x", 24))
                self._saved_y = int(st.get("y", 24))
            except Exception:
                pass

    def _save_pos(self) -> None:
        if self.state_path is None:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps({"x": self.root.winfo_x(), "y": self.root.winfo_y()}, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_x = event.x
        self._drag_y = event.y

    def _on_drag(self, event: tk.Event) -> None:
        x = self.root.winfo_x() + (event.x - self._drag_x)
        y = self.root.winfo_y() + (event.y - self._drag_y)
        self.root.geometry(f"+{x}+{y}")

    def _post_bg(self, path: str, body: dict[str, Any]) -> None:
        def work() -> None:
            try:
                r = self._session.post(f"{self.server_url}{path}", json=body, timeout=3.0)
                if r.status_code == 200 and path.startswith("/api/route"):
                    data = r.json()
                    self._route_stops = data.get("stops", [])
                    self._route_meta = data
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def _push_ov_cfg(self) -> None:
        self._post_bg("/api/overlay/config", self._ov_cfg)

    def _on_alpha_change(self, pct: int) -> None:
        self.alpha_pct_lbl.config(text=f"{pct}%")
        self._ov_cfg["alpha"] = round(pct / 100.0, 2)
        self._push_ov_cfg()

    def _adjust_zoom(self, factor: float) -> None:
        cur = int(self._ov_cfg.get("zoom_radius_cv", 110))
        self._ov_cfg["zoom_radius_cv"] = int(max(40, min(360, round(cur * factor))))
        self._push_ov_cfg()

    def _toggle_heading_up(self) -> None:
        self._ov_cfg["heading_up"] = not bool(self._ov_cfg.get("heading_up", False))
        self._sync_cfg_buttons()
        self._push_ov_cfg()

    def _toggle_click_through(self) -> None:
        self._ov_cfg["click_through"] = not bool(self._ov_cfg.get("click_through", False))
        self._sync_cfg_buttons()
        self._push_ov_cfg()

    def _toggle_overlay_visible(self) -> None:
        self._ov_cfg["visible"] = not bool(self._ov_cfg.get("visible", True))
        self._sync_cfg_buttons()
        self._push_ov_cfg()

    def _launch_map_overlay(self) -> None:
        py_exe = Path(sys.executable)
        if py_exe.name.lower() == "python.exe":
            pw = py_exe.with_name("pythonw.exe")
            if pw.exists():
                py_exe = pw
        subprocess.Popen(
            [str(py_exe), "-m", "overlay.overlay_window"],
            cwd=str(BASE_DIR),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def _toggle_tracker(self) -> None:
        endpoint = "/api/tracker/stop" if self._tracker_running else "/api/tracker/start"
        self._tracker_running = not self._tracker_running
        self._post_bg(endpoint, {})

    def _toggle_tp(self) -> None:
        self._use_teleports = not self._use_teleports
        self.tp_btn.set_style(
            text="Teleports: ON" if self._use_teleports else "Teleports: OFF",
            fg=ACCENT_CYAN if self._use_teleports else TEXT_MUTED,
            fill="#0f2744" if self._use_teleports else BG_PILL,
            border="#1d4f80" if self._use_teleports else BORDER_SUBTLE,
        )

    def _toggle_caves(self) -> None:
        self._group_layers = not self._group_layers
        self.cave_btn.set_style(
            text="Group Caves: ON" if self._group_layers else "Group Caves: OFF",
            fg=ACCENT_CYAN if self._group_layers else TEXT_MUTED,
            fill="#0f2744" if self._group_layers else BG_PILL,
            border="#1d4f80" if self._group_layers else BORDER_SUBTLE,
        )

    def _toggle_daily(self) -> None:
        self._skip_daily = not self._skip_daily
        self.daily_btn.set_style(
            text="48h Filter: ON" if self._skip_daily else "48h Filter: OFF",
            fg=ACCENT_GREEN if self._skip_daily else TEXT_MUTED,
            fill="#0d2b22" if self._skip_daily else BG_PILL,
            border="#17694b" if self._skip_daily else BORDER_SUBTLE,
        )

    def _compute_route(self, preset: str, mode: str) -> None:
        self._post_bg(
            "/api/route/compute",
            {
                "preset": preset,
                "mode": mode,
                "max_stops": 25,
                "use_teleports": self._use_teleports,
                "group_layers": self._group_layers,
                "skip_farmed_today": self._skip_daily,
            },
        )

    def _clear_route(self) -> None:
        def work() -> None:
            try:
                self._session.post(f"{self.server_url}/api/route/clear", timeout=2.0)
                self._route_stops = []
                self._route_meta = {}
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
                    rt = data.get("route", {})
                    self._route_stops = rt.get("stops", [])
                    self._route_meta = rt
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def _sync_cfg_buttons(self) -> None:
        pct = int(round(float(self._ov_cfg.get("alpha", 1.0)) * 100))
        self.opacity_slider.set(pct)
        self.alpha_pct_lbl.config(text=f"{pct}%")

        hup = bool(self._ov_cfg.get("heading_up", False))
        self.heading_btn.set_style(
            text="Heading-Up" if hup else "North-Up",
            fg=ACCENT_CYAN if hup else TEXT_MUTED,
            fill="#0f2744" if hup else BG_PILL,
            border=ACCENT_CYAN if hup else BORDER_SUBTLE,
        )

        ct = bool(self._ov_cfg.get("click_through", False))
        self.ghost_btn.set_style(
            text="Ghost: ON" if ct else "Ghost F10",
            fg=ACCENT_PINK if ct else TEXT_MUTED,
            fill="#38142b" if ct else BG_PILL,
            border=ACCENT_PINK if ct else BORDER_SUBTLE,
        )

        vis = bool(self._ov_cfg.get("visible", True))
        self.vis_btn.set_style(
            text="Map: Shown" if vis else "Map: Hidden",
            fg=ACCENT_CYAN if vis else ACCENT_GOLD,
            fill="#0f2744" if vis else "#262015",
            border="#1d4f80" if vis else "#6e5528",
        )

    def _refresh_guide(self, stop: dict[str, Any] | None) -> None:
        if stop is None:
            if self._guide_pin_id is not None:
                self._guide_pin_id = None
                self._guide_thumb_tk = None
                self.guide_lbl.config(text="Stop #1 Guide: Pick All Chests or Primos / Min above.")
                self.guide_thumb_lbl.config(image="")
            return
        pid = int(stop["id"])
        if pid == self._guide_pin_id:
            return
        self._guide_pin_id = pid
        if stop.get("teleport"):
            self.guide_lbl.config(text=f"Fast travel -> {stop.get('label_name', 'Waypoint')}")
            self._guide_thumb_tk = None
            self.guide_thumb_lbl.config(image="")
            return

        def fetch() -> None:
            try:
                r = self._session.get(f"{self.server_url}/api/pin/{pid}/guide", timeout=3.0)
                if r.status_code != 200 or self._guide_pin_id != pid or not self._running:
                    return
                g = r.json()
                ug = "[Underground] " if stop.get("is_underground") else ""
                hint = g.get("hint") or f"#1 {stop.get('label_name', g.get('label_name', 'Target'))}"
                txt = f"{ug}{hint}"[:190]
                thumb_tk = None
                if g.get("img"):
                    try:
                        ir = self._session.get(g["img"], timeout=3.0)
                        if ir.status_code == 200:
                            im = Image.open(BytesIO(ir.content)).convert("RGBA")
                            im = im.resize((46, 46), Image.Resampling.LANCZOS)
                            mask = Image.new("L", (46, 46), 0)
                            ImageDraw.Draw(mask).rounded_rectangle((0, 0, 45, 45), radius=8, fill=255)
                            im.putalpha(mask)
                            thumb_tk = ImageTk.PhotoImage(im)
                    except Exception:
                        pass

                def apply() -> None:
                    if not self._running or self._guide_pin_id != pid:
                        return
                    self.guide_lbl.config(text=txt)
                    if thumb_tk is not None:
                        self._guide_thumb_tk = thumb_tk
                        self.guide_thumb_lbl.config(image=thumb_tk)
                    else:
                        self._guide_thumb_tk = None
                        self.guide_thumb_lbl.config(image="")

                self.root.after(0, apply)
            except Exception:
                pass

        threading.Thread(target=fetch, daemon=True).start()

    def _sync_worker(self) -> None:
        async def run_ws() -> None:
            while self._running:
                try:
                    sr = self._session.get(f"{self.server_url}/api/status", timeout=1.5)
                    if sr.status_code == 200:
                        st = sr.json()
                        self._tracker_running = bool(st.get("running", False))
                        if st.get("position"):
                            self._latest_pos = st["position"]
                    rr = self._session.get(f"{self.server_url}/api/route", timeout=1.5)
                    if rr.status_code == 200:
                        rt = rr.json()
                        self._route_stops = rt.get("stops", [])
                        self._route_meta = rt
                    cr = self._session.get(f"{self.server_url}/api/overlay/config", timeout=1.5)
                    if cr.status_code == 200:
                        self._ov_cfg = cr.json()
                        self.root.after(0, self._sync_cfg_buttons)
                except Exception:
                    pass

                try:
                    async with websockets.connect(self.ws_url, open_timeout=3.0) as ws:
                        while self._running:
                            raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
                            msg = json.loads(raw)
                            mtype = msg.get("type")
                            if mtype == "route":
                                rt = msg.get("route", {})
                                self._route_stops = rt.get("stops", [])
                                self._route_meta = rt
                            elif mtype == "overlay_config":
                                self._ov_cfg = msg.get("config", {})
                                self.root.after(0, self._sync_cfg_buttons)
                            else:
                                self._latest_pos = msg
                except Exception:
                    await asyncio.sleep(0.8)

        asyncio.run(run_ws())

    def _ui_tick(self) -> None:
        if not self._running:
            return
        st = str(self._latest_pos.get("state", "IDLE"))
        realm = str(self._latest_pos.get("realm_name", "Teyvat"))
        hx = int(round(float(self._latest_pos.get("hoyo_x", 0.0))))
        hy = int(round(float(self._latest_pos.get("hoyo_y", 0.0))))
        self.title_lbl.config(text=f"Control Deck • {st} ({realm})")
        self.coords_lbl.config(text=f"{hx}, {hy}")
        self.status_dot.config(
            fg=ACCENT_GREEN if st in ("LOCKED", "TRACKING", "SUBREALM") else (ACCENT_CYAN if st == "SIMULATED" else ACCENT_GOLD)
        )
        self.track_btn.set_style(
            text="Pause" if self._tracker_running else "Start",
            fg=ACCENT_GOLD if self._tracker_running else ACCENT_GREEN,
            fill="#262015" if self._tracker_running else "#0d2b22",
            border="#6e5528" if self._tracker_running else "#17694b",
        )
        if self._route_stops:
            primos = self._route_meta.get("estimated_primogems", 0)
            p_str = f" • ~{int(round(primos))}✦" if primos else ""
            self.route_stats_lbl.config(text=f"{len(self._route_stops)} stops{p_str}")
        else:
            self.route_stats_lbl.config(text="No active path")
        self._refresh_guide(self._route_stops[0] if self._route_stops else None)
        self.root.after(180, self._ui_tick)

    def close(self) -> None:
        self._running = False
        self._save_pos()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    panel = OverlayControlPanel()
    panel.run()


if __name__ == "__main__":
    main()
