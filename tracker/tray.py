"""Windows System Tray controller for silent pythonw.exe background operation."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw


def create_tray_icon_image() -> Image.Image:
    """Render a crisp Teyvat compass star emblem for the notification tray."""
    im = Image.new("RGBA", (64, 64), (10, 16, 32, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((4, 4, 60, 60), fill=(10, 16, 32, 255), outline=(56, 189, 248, 255), width=3)
    # 4-point compass star
    pts = [
        (32, 10),
        (37, 27),
        (54, 32),
        (37, 37),
        (32, 54),
        (27, 37),
        (10, 32),
        (27, 27),
    ]
    d.polygon(pts, fill=(229, 198, 135, 255))
    d.ellipse((27, 27, 37, 37), fill=(56, 189, 248, 255))
    return im


def _copy_text_clipboard(text: str) -> None:
    try:
        subprocess.run(
            ["clip"],
            input=text.encode("utf-8"),
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        pass


def start_tray_controller(
    controller: Any,
    local_url: str,
    lan_urls: list[str],
    project_root: Path,
    on_quit: Any = None,
) -> Any | None:
    """Start a pystray icon in a background daemon thread; returns the tray Icon or None."""
    try:
        import pystray
        from pystray import MenuItem as Item
    except ImportError:
        return None

    lan_radar_url = f"{lan_urls[0]}/radar" if lan_urls else f"{local_url}/radar"

    def status_label(_item: Any) -> str:
        st = controller.latest_position.get("state", "IDLE")
        fps = getattr(controller, "fps_actual", 0.0)
        realm = controller.latest_position.get("realm_name", "Teyvat")
        return f"Status: {st} ({realm}) • {fps:.1f} FPS"

    def toggle_tracking(_icon: Any, _item: Any) -> None:
        if controller.running:
            controller.stop()
        else:
            controller.start()

    def _spawn_module(module_name: str) -> None:
        py_exe = Path(sys.executable)
        if py_exe.name.lower() == "python.exe":
            pw = py_exe.with_name("pythonw.exe")
            if pw.exists():
                py_exe = pw
        subprocess.Popen(
            [str(py_exe), "-m", module_name],
            cwd=str(project_root),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def launch_overlay(_icon: Any, _item: Any) -> None:
        _spawn_module("overlay.overlay_window")

    def launch_controls(_icon: Any, _item: Any) -> None:
        _spawn_module("overlay.control_panel")

    def quit_app(icon: Any, _item: Any) -> None:
        controller.stop()
        try:
            icon.stop()
        except Exception:
            pass
        if on_quit is not None:
            on_quit()
        else:
            os._exit(0)

    menu = pystray.Menu(
        Item(status_label, None, enabled=False),
        pystray.Menu.SEPARATOR,
        Item(
            lambda _i: "Pause Tracker" if controller.running else "Start Tracker",
            toggle_tracking,
        ),
        Item("Re-Lock Position", lambda _i, _m: controller.relock()),
        pystray.Menu.SEPARATOR,
        Item("Open Full Web Map", lambda _i, _m: webbrowser.open(local_url)),
        Item("Open GTA 6 Radar", lambda _i, _m: webbrowser.open(f"{local_url}/radar")),
        Item("Open Map Overlay", launch_overlay),
        Item("Open Control Deck", launch_controls),
        Item("Copy Phone / LAN URL", lambda _i, _m: _copy_text_clipboard(lan_radar_url)),
        pystray.Menu.SEPARATOR,
        Item("Quit Genshin Sync Map", quit_app),
    )

    icon = pystray.Icon(
        "genshin_sync_map",
        create_tray_icon_image(),
        "Genshin Sync Map",
        menu=menu,
    )
    threading.Thread(target=icon.run, daemon=True).start()
    return icon
