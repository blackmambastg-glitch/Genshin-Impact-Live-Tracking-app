"""Main launcher for Genshin Sync Map (server + optional browser + optional overlay)."""

from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import webbrowser

import requests
import uvicorn

from server.app import create_app, get_lan_urls
from tracker.config import BASE_DIR, DATA_DIR, TrackerSettings
from tracker.tray import start_tray_controller


def _ensure_stdio_for_pythonw() -> bool:
    """Redirect stdout/stderr to data/app.log when launched via pythonw.exe (no console)."""
    headless = sys.stdout is None or sys.stderr is None
    if headless:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        log_file = open(DATA_DIR / "app.log", "w", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_file
        if sys.stderr is None:
            sys.stderr = log_file
    return headless


def _is_port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def _ensure_port_available(host: str, preferred_port: int) -> int:
    if _is_port_free(host, preferred_port):
        return preferred_port
    # Ask any previous Genshin Sync Map instance on this port to shut down cleanly
    try:
        requests.post(f"http://127.0.0.1:{preferred_port}/api/shutdown", timeout=1.5)
        for _ in range(15):
            if _is_port_free(host, preferred_port):
                return preferred_port
            time.sleep(0.2)
    except Exception:
        pass
    # Fallback to next open port if an unrelated app holds preferred_port
    for candidate in range(preferred_port + 1, preferred_port + 20):
        if _is_port_free(host, candidate):
            print(f"[INFO] Port {preferred_port} in use; switched to port {candidate}.")
            return candidate
    return preferred_port


def main() -> None:
    headless = _ensure_stdio_for_pythonw()
    parser = argparse.ArgumentParser(description="Genshin Impact Live Sync Map")
    parser.add_argument("--port", type=int, default=8765, help="Server port (default: 8765)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open browser automatically")
    parser.add_argument("--overlay", action="store_true", help="Launch single-monitor always-on-top mini-radar")
    parser.add_argument("--controls", action="store_true", help="Launch companion Control Deck toggles window")
    parser.add_argument("--radar", action="store_true", help="Open GTA 6 style radar (/radar) in browser")
    parser.add_argument("--autostart", action="store_true", help="Start CV tracker immediately")
    parser.add_argument("--no-tray", action="store_true", help="Disable Windows system tray icon")
    args = parser.parse_args()

    # If --controls is launched while server is already running, attach directly without restarting
    if args.controls:
        existing_url = f"http://127.0.0.1:{args.port}"
        try:
            if requests.get(f"{existing_url}/api/status", timeout=1.0).status_code == 200:
                from overlay.control_panel import OverlayControlPanel

                OverlayControlPanel(server_url=existing_url).run()
                return
        except Exception:
            pass

    settings = TrackerSettings.load()
    active_port = _ensure_port_available(settings.server_host, args.port)
    settings.server_port = active_port
    app = create_app(settings=settings)

    local_url = f"http://127.0.0.1:{active_port}"
    lan_urls = get_lan_urls(active_port)

    print("=" * 60)
    print("  Genshin Sync Map — Passive CV Live Location Tracker")
    print("=" * 60)
    print(f"  Desktop / 2nd Monitor : {local_url}")
    print(f"  GTA 6 Radar (Laptop)  : {local_url}/radar")
    for u in lan_urls:
        print(f"  Phone / Tablet (Wi-Fi): {u}")
        print(f"  GTA 6 Radar (Mobile)  : {u}/radar")
    print(f"  HoYoLAB Userscript    : {local_url}/userscript/genshin_live_sync.user.js")
    print("=" * 60)

    if args.autostart:
        threading.Thread(
            target=lambda: (time.sleep(0.5), app.state.controller.start()),
            daemon=True,
        ).start()

    if not args.no_browser:
        target_url = f"{local_url}/radar" if args.radar else local_url
        threading.Thread(
            target=lambda: (time.sleep(1.0), webbrowser.open(target_url)),
            daemon=True,
        ).start()

    if not args.no_tray:
        start_tray_controller(
            app.state.controller,
            local_url=local_url,
            lan_urls=lan_urls,
            project_root=BASE_DIR,
        )

    uvicorn_kwargs = {"log_config": None} if headless else {}
    if args.overlay or args.controls:
        # Run uvicorn in a background thread so Tkinter owns the main thread
        def run_server() -> None:
            uvicorn.run(
                app,
                host=settings.server_host,
                port=active_port,
                log_level="warning",
                **uvicorn_kwargs,
            )

        threading.Thread(target=run_server, daemon=True).start()
        if args.controls and not args.overlay:
            from overlay.control_panel import OverlayControlPanel

            OverlayControlPanel(server_url=local_url).run()
        else:
            from overlay.overlay_window import MiniRadarOverlay

            MiniRadarOverlay(server_url=local_url).run()
        app.state.controller.stop()
        os._exit(0)
    else:
        uvicorn.run(
            app,
            host=settings.server_host,
            port=active_port,
            log_level="warning" if headless else "info",
            **uvicorn_kwargs,
        )


if __name__ == "__main__":
    main()
