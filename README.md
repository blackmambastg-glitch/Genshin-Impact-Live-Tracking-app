# Genshin Sync Map — Live Tracking & Exploration Toolkit

> **Status: Work in Progress (WIP)** — Core CV tracking, overlays, routing, and planner features are functional and actively being refined. Expect breaking changes, rough edges, and ongoing improvements.

Safe, non-intrusive live location tracking for **Genshin Impact** using passive Windows screen capture (`mss`) and OpenCV SIFT feature matching on the top-left minimap. **Zero memory reading, zero DLL injection, zero input automation.**

---

## Features

### Tracking & Map Intelligence
- **Passive CV Minimap Localizer**: Hybrid global FLANN SIFT + fast local SIFT/template tracking with velocity-adaptive smoothing and movement-fused facing direction.
- **Loading & Teleport Guards**: Pauses cleanly on both dark transition screens (`DARK_SCREEN`) and bright white/beige daytime teleport or domain screens (`LOADING_SCREEN`).
- **Sub-Realm Auto-Switching**: Caches compact `.npz` SIFT indices for standalone realms (*Enkanomiya*, *The Chasm: Underground Mines*, *Sea of Bygone Eras*, *Ancient Sacred Mountain*) and falls back automatically when surface matches drop.
- **Auto-ROI for Ultrawide & 16:10**: One-shot Hough circle detection on the top-left client crop (`Auto-Detect (UW / 16:10)`).

### Views & Hands-Free Overlays
- **Pure Map-Only Desktop Overlay** (`Launch_Overlay.vbs` / `--overlay`): Borderless, curvy-cornered always-on-top radar showing only the live map, arrow/FOV cone, GPS line, and `#1` target distance pill. Drag anywhere to move, drag the bottom-right corner to resize, scroll to zoom.
- **Standalone Control Deck App** (`Launch_Controls.vbs` / `--controls`): Separate curvy companion window for transparency slider (`25%–100%`), Ghost click-through (`WS_EX_TRANSPARENT`), zoom, North-Up/Heading-Up, route buttons, 48h farming presets, and the live **Stop #1 Guide Card** (community hint + thumbnail).
- **Global Win32 Hotkeys**: `F7` Mark Stop #1 collected • `F8` Show/Hide overlay • `F9` Re-route from current spot • `F10` Toggle click-through (`Ghost`) • Subtle proximity audio cue near target.
- **GTA 6 Style Radar** (`/radar`, `Launch_Radar.vbs`): Mobile & laptop LAN radar with 3D tilt, Heading-Up rotation, proximity beep/voice cues, collapsible Stop #1 guide, and 1-tap `Mark Collected`.
- **Full Web Map & Planner Hub** (`http://localhost:8765`, `Launch_FullMap.vbs`):
  - **Map Tab**: 90,360+ HoYoLAB pins, explored-area movement heatmap, dead zones, session stats, and JSON backup import/export.
  - **Regions Tab**: Remaining chests, oculi, waypoints, shrines, and estimated primogems per Teyvat region.
  - **Checklist Tab**: Server reset countdowns (`Asia`, `America`, `Europe`, `TW/HK/MO`), live Resin & Realm Currency cap timers, Daily/Weekly/Endgame checklists.
  - **Planner Tab**: Next-banner wish & patch primogem calculator (`pulls = total // 160`), events/redeem codes, and location-linked achievement tracker.
- **Windows System Tray Controller**: Silent background status (`LOCKED` + FPS), quick view launchers, LAN URL clipboard copy, and clean shutdown when launched via `pythonw.exe`.
- **Official HoYoLAB Map Companion**: Tampermonkey userscript (`userscript/genshin_live_sync.user.js`) with live marker sync and **Sync Marks** import.

### Smarter Routing & Farming
- **Both Routing Modes Included**: Switch freely between **`All Chests`** (`distance` shortest path) and **`Primogem Route`** (`value_per_min` primogems/minute optimization).
- **Teleport-Aware & Layer-Grouped**: Inserts `"Teleport to ..."` fast-travel legs when jumping beats walking and groups surface pins before cave/underground layers.
- **48-Hour Respawn Timers & Character Farm Presets**: Tracks `collected_at` timestamps in SQLite (`progress.db`) to auto-expire 48h Local Specialties/Ores and 24h daily materials, with one-click character presets (Furina, Neuvillette, Arlecchino, Mavuika, Xilonen, Nahida, Cyno, Kazuha).

---

## Setup & Quick Start (Windows)

1. **Create virtual environment & install dependencies**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. **Recommended In-Game Settings**
   - Borderless or Windowed mode (16:9 `1920x1080` default; use **Calibrate -> Auto-Detect** for 21:9/16:10).
   - **Minimap Rotation**: `Lock Direction` (North-Up).
3. **Launch Silently (no CMD console)**
   - Double-click **`Launch_Overlay.vbs`** for the curvy map-only overlay.
   - Double-click **`Launch_Controls.vbs`** for the separate Control Deck toggles & transparency meter.
   - Double-click **`Launch_Radar.vbs`** for the `/radar` HUD, or **`Launch_FullMap.vbs`** for the full web map & planner.
   - *(On first run, map tiles, SIFT index, and pins cache automatically into `data/`.)*

## Running Tests
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
