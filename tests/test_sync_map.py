"""Unit and integration tests for Genshin Sync Map."""

from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np
from fastapi.testclient import TestClient

from server.app import create_app
from tracker.config import TrackerSettings
from tracker.localizer import MinimapLocalizer, estimate_facing_angle
from tracker.map_data import FoundPinsStore, MapDataManager
from tracker.router import compute_shortest_route


def _make_synthetic_map(w: int = 800, h: int = 800) -> np.ndarray:
    """Create a rich synthetic terrain-like texture for deterministic CV tests."""
    rng = np.random.default_rng(42)
    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[:, :] = (38, 65, 52)
    for _ in range(350):
        cx, cy = int(rng.integers(30, w - 30)), int(rng.integers(30, h - 30))
        rx, ry = int(rng.integers(8, 36)), int(rng.integers(8, 36))
        color = tuple(int(c) for c in rng.integers(40, 230, size=3))
        cv2.ellipse(img, (cx, cy), (rx, ry), int(rng.integers(0, 180)), 0, 360, color, -1)
    for _ in range(120):
        p1 = (int(rng.integers(0, w)), int(rng.integers(0, h)))
        p2 = (int(rng.integers(0, w)), int(rng.integers(0, h)))
        color = tuple(int(c) for c in rng.integers(80, 240, size=3))
        cv2.line(img, p1, p2, color, int(rng.integers(1, 4)))
    return cv2.GaussianBlur(img, (3, 3), 0.7)


def _simulate_minimap_crop(
    ref_map: np.ndarray,
    true_cx: float,
    true_cy: float,
    patch_half_cv: int = 55,
    out_size: int = 200,
    angle_deg: float = 90.0,
) -> np.ndarray:
    """Simulate a 1920x1080 minimap crop with HUD ring and camera FOV cone."""
    x0 = int(true_cx - patch_half_cv)
    y0 = int(true_cy - patch_half_cv)
    x1 = int(true_cx + patch_half_cv)
    y1 = int(true_cy + patch_half_cv)
    crop = ref_map[y0:y1, x0:x1]
    minimap = cv2.resize(crop, (out_size, out_size), interpolation=cv2.INTER_LINEAR)

    # Draw simulated Genshin cyan FOV cone + bright center arrow at angle_deg
    center = out_size // 2
    overlay = minimap.copy()
    ang = math.radians(angle_deg)
    fov = math.radians(28)
    r_cone = int(out_size * 0.28)
    p1 = (int(center + r_cone * math.sin(ang - fov)), int(center - r_cone * math.cos(ang - fov)))
    p2 = (int(center + r_cone * math.sin(ang + fov)), int(center - r_cone * math.cos(ang + fov)))
    cv2.fillPoly(overlay, [np.array([(center, center), p1, p2])], (255, 210, 45))
    cv2.addWeighted(overlay, 0.55, minimap, 0.45, 0, minimap)
    tip = (int(center + 14 * math.sin(ang)), int(center - 14 * math.cos(ang)))
    cv2.line(minimap, (center, center), tip, (255, 255, 255), 3)

    # Draw outer circular border
    cv2.circle(minimap, (center, center), int(out_size * 0.46), (20, 25, 35), 14)
    return minimap


def test_settings_roundtrip(tmp_path: Path) -> None:
    cfg_path = tmp_path / "settings.json"
    s = TrackerSettings(minimap_x=30, minimap_y=22, minimap_size=196)
    s.save(cfg_path)
    loaded = TrackerSettings.load(cfg_path)
    assert loaded.minimap_x == 30
    assert loaded.minimap_y == 22
    assert loaded.minimap_size == 196


def test_found_pins_store(tmp_path: Path) -> None:
    store = FoundPinsStore(tmp_path / "progress.db")
    assert store.list_found() == []
    assert store.set_found(1001, True) == [1001]
    assert store.set_found(1002, True) == [1001, 1002]
    assert store.set_found(1001, False) == [1002]
    store.clear_all()
    assert store.list_found() == []


def test_localizer_global_and_local_tracking(tmp_path: Path) -> None:
    ref = _make_synthetic_map(800, 800)
    cv_meta = {
        "map_version": "test_v1",
        "p0_per_cv_px": 4,
        "p0_offset_x": 1000,
        "p0_offset_y": 1000,
        "origin": [2000, 2000],
    }
    loc = MinimapLocalizer(ref, cv_meta, cache_dir=tmp_path, smoothing_alpha=1.0)

    true_x, true_y = 420.0, 310.0
    crop1 = _simulate_minimap_crop(ref, true_x, true_y, patch_half_cv=55, out_size=200, angle_deg=90.0)
    res1 = loc.locate(crop1, force_global=True)
    assert res1.found is True
    expected_p0_x = 1000 + true_x * 4
    expected_p0_y = 1000 + true_y * 4
    assert abs(res1.p0_x - expected_p0_x) < 16.0
    assert abs(res1.p0_y - expected_p0_y) < 16.0

    # Facing angle should be close to 90 deg (East)
    ang = estimate_facing_angle(crop1)
    assert abs(ang - 90.0) < 25.0

    # Local tracking step after moving slightly
    true_x2, true_y2 = 432.0, 318.0
    crop2 = _simulate_minimap_crop(ref, true_x2, true_y2, patch_half_cv=55, out_size=200, angle_deg=180.0)
    res2 = loc.locate(crop2, force_global=False)
    assert res2.found is True
    assert res2.state == "TRACKING"
    assert type(res2.p0_x) is float and type(res2.hoyo_x) is float and type(res2.angle_deg) is float
    assert abs(res2.p0_x - (1000 + true_x2 * 4)) < 16.0
    assert abs(res2.p0_y - (1000 + true_y2 * 4)) < 16.0


def test_dark_screen_detection(tmp_path: Path) -> None:
    ref = _make_synthetic_map(400, 400)
    cv_meta = {
        "map_version": "test_dark",
        "p0_per_cv_px": 4,
        "p0_offset_x": 0,
        "p0_offset_y": 0,
        "origin": [0, 0],
    }
    loc = MinimapLocalizer(ref, cv_meta, cache_dir=tmp_path)
    dark = np.zeros((200, 200, 3), dtype=np.uint8)
    res = loc.locate(dark)
    assert res.found is False
    assert res.state == "DARK_SCREEN"


class _StubMapMgr(MapDataManager):
    def get_map_meta(self, force_refresh: bool = False):
        return {
            "map_id": 2,
            "name": "Teyvat",
            "map_version": "stub",
            "total_size": [36864, 32768],
            "padding": [7625, 6881],
            "origin": [24207, 16411],
            "original_map_size": [21613, 19006],
            "min_zoom": -4,
            "max_zoom": 0,
            "tile_size": 256,
        }

    def ensure_pins_data(self, force_refresh: bool = False):
        return {
            "tree": [
                {
                    "id": 1,
                    "name": "Waypoints",
                    "icon": "",
                    "children": [{"id": 2, "name": "Statue", "icon": "", "point_count": 1}],
                },
                {
                    "id": 10,
                    "name": "Treasure Chests",
                    "icon": "",
                    "children": [{"id": 22, "name": "Exquisite Chest", "icon": "", "point_count": 3}],
                },
            ],
            "points": {
                "labels": {
                    "2": {"id": 2, "name": "Statue", "icon": "", "parent_id": 1},
                    "22": {"id": 22, "name": "Exquisite Chest", "icon": "", "parent_id": 10},
                },
                "points": [
                    {"id": 999, "l": 2, "x": 100.0, "y": -50.0, "z": 0},
                    {"id": 101, "l": 22, "x": 300.0, "y": 0.0, "z": 0},
                    {"id": 102, "l": 22, "x": 100.0, "y": 0.0, "z": 0},
                    {"id": 103, "l": 22, "x": 200.0, "y": 0.0, "z": 0},
                ],
            },
        }


def test_shortest_route_solver() -> None:
    pts = [
        {"id": 3, "l": 22, "x": 300.0, "y": 0.0},
        {"id": 1, "l": 22, "x": 100.0, "y": 0.0},
        {"id": 2, "l": 22, "x": 200.0, "y": 0.0},
        {"id": 4, "l": 22, "x": 200.0, "y": 50.0},
    ]
    route = compute_shortest_route(0.0, 0.0, pts, max_stops=10)
    assert route["count"] == 4
    assert [s["id"] for s in route["stops"][:2]] == [1, 2]
    assert abs(route["total_distance"] - 361.8) < 0.2


def test_fastapi_endpoints_and_ws(tmp_path: Path) -> None:
    settings = TrackerSettings()
    mgr = _StubMapMgr(data_dir=tmp_path / "data", tiles_dir=tmp_path / "tiles")
    store = FoundPinsStore(tmp_path / "db.sqlite")
    app = create_app(
        settings=settings,
        map_mgr=mgr,
        found_store=store,
        auto_init_in_background=False,
    )

    with TestClient(app) as client:
        r_html = client.get("/")
        assert r_html.status_code == 200
        assert "Genshin Sync Map" in r_html.text

        r_radar = client.get("/radar")
        assert r_radar.status_code == 200
        assert "GTA 6 Style Radar" in r_radar.text

        r_us = client.get("/userscript/genshin_live_sync.user.js")
        assert r_us.status_code == 200
        assert "Genshin Live Sync Map Companion" in r_us.text

        r_meta = client.get("/api/map_meta")
        assert r_meta.status_code == 200
        assert r_meta.json()["origin"] == [24207, 16411]

        r_pins = client.get("/api/pins?labels=2")
        assert r_pins.status_code == 200
        assert r_pins.json()["count"] == 1

        r_found = client.post("/api/found_pins", json={"pin_id": 999, "found": True})
        assert r_found.status_code == 200
        assert 999 in r_found.json()["found_ids"]

        # Route computation, pruning on collection, and clearing
        r_route = client.post("/api/route/compute", json={"preset": "chests", "start_x": 0.0, "start_y": 0.0})
        assert r_route.status_code == 200
        rdata = r_route.json()
        assert rdata["count"] == 3
        assert [s["id"] for s in rdata["stops"]] == [102, 103, 101]
        assert rdata["stops"][0]["label_name"] == "Exquisite Chest"

        r_prune = client.post("/api/found_pins", json={"pin_id": 102, "found": True})
        assert r_prune.status_code == 200
        assert r_prune.json()["route"]["count"] == 2

        r_clear = client.post("/api/route/clear")
        assert r_clear.status_code == 200
        assert r_clear.json()["count"] == 0

        with client.websocket_connect("/ws/position") as ws:
            initial = ws.receive_json()
            assert initial["state"] == "IDLE"
            sim = client.post(
                "/api/tracker/simulate",
                json={"hoyo_x": -120.5, "hoyo_y": 340.25, "angle_deg": 45.0},
            )
            assert sim.status_code == 200
            msg = ws.receive_json()
            assert msg["state"] == "SIMULATED"
            assert msg["hoyo_x"] == -120.5
            assert msg["angle_deg"] == 45.0


def test_overlay_opaque_and_resizable(tmp_path: Path) -> None:
    from overlay.overlay_window import MiniRadarOverlay

    ov = MiniRadarOverlay(
        server_url="http://127.0.0.1:8765",
        width=360,
        height=280,
        alpha=1.0,
        state_path=tmp_path / "overlay_state.json",
        enable_hotkeys=False,
    )
    try:
        assert not hasattr(ov, "header")
        assert len(ov.root.winfo_children()) == 1
        assert ov.alpha == 1.0
        assert float(ov.root.attributes("-alpha")) == 1.0
        ov.apply_remote_config({"alpha": 0.65, "zoom_radius_cv": 90, "heading_up": True})
        assert abs(ov.alpha - 0.65) < 0.01
        assert ov.zoom_radius_cv == 90
        assert ov.heading_up is True
        ov._cv_map_rgb = _make_synthetic_map(400, 400)
        ov._cv_meta = {
            "p0_per_cv_px": 4,
            "p0_offset_x": 0,
            "p0_offset_y": 0,
            "origin": [800, 800],
        }
        ov._route_stops = [{"id": 1, "x": 40.0, "y": -20.0, "label_name": "Chest"}]
        ov.map_w, ov.map_h = 420, 300
        img_nup = ov._render_radar_frame(800.0, 800.0, 90.0)
        assert img_nup.size == (420, 300)

        ov.heading_up = False
        img_hup = ov._render_radar_frame(800.0, 800.0, 90.0)
        assert img_hup.size == (420, 300)
    finally:
        ov.close()


def test_control_panel_standalone_and_config_api(tmp_path: Path) -> None:
    from overlay.control_panel import OverlayControlPanel

    panel = OverlayControlPanel(
        server_url="http://127.0.0.1:8765",
        state_path=tmp_path / "control_state.json",
    )
    try:
        panel.root.update()
        assert panel.opacity_slider.get() == 100
        assert panel.root.winfo_reqwidth() <= panel.panel_w + 12
        assert panel.root.winfo_reqheight() <= panel.panel_h + 12
    finally:
        panel.close()


def test_primogem_weights_and_region_dashboard() -> None:
    from tracker.primogems import (
        classify_region,
        compute_region_dashboard,
        get_pin_reward,
        is_respawning_label,
    )

    assert classify_region(500.0, 100.0) == "Mondstadt"
    assert classify_region(-1200.0, 1800.0) == "Liyue"
    assert classify_region(2100.0, 5200.0) == "Inazuma"
    assert classify_region(-4500.0, 3000.0) == "Sumeru"
    assert classify_region(-4500.0, -500.0) == "Fontaine"
    assert classify_region(-11000.0, 2200.0) == "Natlan"

    lux_val, _ = get_pin_reward("Luxurious Chest")
    com_val, _ = get_pin_reward("Common Chest")
    assert lux_val > com_val

    assert is_respawning_label("Investigate Artifact") is True
    assert is_respawning_label("Crystal Chunk") is True
    assert is_respawning_label("Exquisite Chest") is False

    labels = {
        "22": {"id": 22, "name": "Exquisite Chest"},
        "44": {"id": 44, "name": "Luxurious Chest"},
        "5": {"id": 5, "name": "Anemoculus"},
    }
    pts = [
        {"id": 1, "l": 22, "x": 400.0, "y": 50.0},
        {"id": 2, "l": 44, "x": 450.0, "y": 60.0},
        {"id": 3, "l": 5, "x": 500.0, "y": 70.0},
    ]
    rows = compute_region_dashboard(pts, labels, found_ids={1})
    mond = next(r for r in rows if r["region"] == "Mondstadt")
    assert mond["chests_total"] == 2
    assert mond["chests_remaining"] == 1
    assert mond["oculi_remaining"] == 1
    assert mond["primogems_remaining"] == 27  # 15 (Luxurious) + 12 (Anemoculus)


def test_value_per_min_routing_and_dead_zones() -> None:
    labels = {
        "17": {"id": 17, "name": "Common Chest"},
        "44": {"id": 44, "name": "Luxurious Chest"},
    }
    pts = [
        {"id": 1, "l": 17, "x": 90.0, "y": 0.0},   # 2 primos
        {"id": 2, "l": 44, "x": 110.0, "y": 0.0},  # 15 primos -> much higher primo/min
        {"id": 3, "l": 44, "x": 1000.0, "y": 1000.0},  # inside dead zone
    ]
    route = compute_shortest_route(
        0.0,
        0.0,
        pts,
        max_stops=10,
        mode="value_per_min",
        labels_by_id=labels,
        dead_zones=[{"id": 1, "name": "Cleared", "x": 1000.0, "y": 1000.0, "radius": 80.0}],
    )
    assert route["mode"] == "value_per_min"
    assert [s["id"] for s in route["stops"]] == [2, 1]
    assert route["estimated_primogems"] == 17.0
    assert route["primogems_per_min"] > 0.0


def test_planner_store_and_patch_projection(tmp_path: Path) -> None:
    from tracker.planner_store import (
        PlannerStore,
        calculate_patch_projection,
        compute_server_resets,
    )

    resets = compute_server_resets("Asia")
    assert resets["daily_seconds"] > 0
    assert resets["weekly_seconds"] > 0

    store = PlannerStore(tmp_path / "planner.sqlite")
    state = store.get_planner_state()
    state["wish_planner"]["days_until_banner"] = 10
    state["wish_planner"]["welkin_active"] = True
    state["wish_planner"]["current_primogems"] = 1600
    proj = calculate_patch_projection(state)
    assert proj["daily_and_welkin_primos"] == 1500
    assert proj["projected_pulls"] > proj["current_pulls"]

    zones = store.add_dead_zone("Cleared Gorge", 850.0, 540.0, 120.0)
    assert len(zones) == 1
    assert store.delete_dead_zone(zones[0]["id"]) == []

    assert store.set_farmed_today(55, True, "2026-11-29") == [55]
    assert store.list_farmed_today("2026-11-29") == [55]
    assert store.list_farmed_today("2026-11-30") == []


def test_hub_api_endpoints(tmp_path: Path) -> None:
    from tracker.planner_store import PlannerStore

    db_file = tmp_path / "db.sqlite"
    mgr = _StubMapMgr(data_dir=tmp_path / "data", tiles_dir=tmp_path / "tiles")
    store = FoundPinsStore(db_file)
    pstore = PlannerStore(db_file)
    app = create_app(
        settings=TrackerSettings(),
        map_mgr=mgr,
        found_store=store,
        planner_store=pstore,
        auto_init_in_background=False,
    )

    with TestClient(app) as client:
        r_index = client.get("/")
        assert r_index.status_code == 200
        assert "/static/hub.js" in r_index.text
        assert "Regions" in r_index.text

        r_reg = client.get("/api/regions/dashboard")
        assert r_reg.status_code == 200
        assert any(r["region"] == "Mondstadt" for r in r_reg.json()["regions"])

        r_plan = client.get("/api/planner")
        assert r_plan.status_code == 200
        assert "projection" in r_plan.json()
        assert "resets" in r_plan.json()

        r_upd = client.post(
            "/api/planner",
            json={
                "wish_planner": {"days_until_banner": 14, "current_primogems": 3200, "welkin_active": True},
                "toggle_daily_id": "comm_1",
            },
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["projection"]["daily_and_welkin_primos"] == 14 * 150

        r_dz = client.post("/api/dead_zones", json={"name": "Done", "x": 100.0, "y": 0.0, "radius": 20.0})
        assert r_dz.status_code == 200
        assert len(r_dz.json()["dead_zones"]) == 1
        dz_id = r_dz.json()["dead_zones"][0]["id"]

        r_route = client.post(
            "/api/route/compute",
            json={"preset": "chests", "mode": "value_per_min", "start_x": 0.0, "start_y": 0.0},
        )
        assert r_route.status_code == 200
        # Pin 102 at (100, 0) is inside the dead zone so it should be skipped
        assert [s["id"] for s in r_route.json()["stops"]] == [103, 101]
        assert r_route.json()["estimated_primogems"] == 10.0

        r_dz_del = client.delete(f"/api/dead_zones/{dz_id}")
        assert r_dz_del.status_code == 200
        assert r_dz_del.json()["dead_zones"] == []

        r_sync = client.post("/api/sync/hoyolab", json={"found_ids": [101, 102], "replace": False})
        assert r_sync.status_code == 200
        assert r_sync.json()["synced_count"] == 2

        r_sess = client.get("/api/session")
        assert r_sess.status_code == 200
        assert r_sess.json()["pins_collected"] >= 0

        r_exp = client.get("/api/backup/export")
        assert r_exp.status_code == 200
        exported = r_exp.json()
        assert set([101, 102]).issubset(set(exported["found_ids"]))

        r_imp = client.post("/api/backup/import", json={"found_ids": [103], "replace_found": False})
        assert r_imp.status_code == 200
        assert r_imp.json()["imported"] is True
        assert r_imp.json()["found_count"] == 3


def test_white_loading_hough_roi_and_subrealm(tmp_path: Path) -> None:
    from tracker.capture import classify_loading_frame, detect_minimap_circle_hough

    white = np.full((200, 200, 3), 240, dtype=np.uint8)
    assert classify_loading_frame(white) == "LOADING_SCREEN"
    dark = np.zeros((200, 200, 3), dtype=np.uint8)
    assert classify_loading_frame(dark) == "DARK_SCREEN"

    # Synthetic ultrawide top-left crop with a circular minimap ring
    tl = np.full((360, 640, 3), 50, dtype=np.uint8)
    cv2.circle(tl, (210, 115), 92, (210, 220, 230), 6)
    cv2.circle(tl, (210, 115), 84, (90, 140, 110), -1)
    hit = detect_minimap_circle_hough(tl)
    assert hit is not None
    hx, hy, hsize = hit
    assert abs((hx + hsize / 2.0) - 210) < 25
    assert abs((hy + hsize / 2.0) - 115) < 25

    # Sub-realm fallback match after > 1.5s surface miss
    surface = np.zeros((320, 320, 3), dtype=np.uint8)
    cv_meta = {
        "map_version": "surf",
        "p0_per_cv_px": 4,
        "p0_offset_x": 0,
        "p0_offset_y": 0,
        "origin": [0, 0],
    }
    loc = MinimapLocalizer(surface, cv_meta, cache_dir=tmp_path)
    sub_map = _make_synthetic_map(600, 600)
    loc.register_subrealm(
        9,
        sub_map,
        {
            "map_id": 9,
            "realm_name": "The Chasm: Underground Mines",
            "map_version": "sub1",
            "zoom": -1,
            "p0_per_cv_px": 2,
            "p0_offset_x": 0,
            "p0_offset_y": 0,
            "origin": [500, 500],
        },
    )
    # Simulate surface miss elapsed >= 1.5s
    loc._surface_miss_since = 0.0
    crop = _simulate_minimap_crop(sub_map, 300.0, 300.0, patch_half_cv=55, out_size=200)
    res_sub = loc.locate(crop, force_global=True)
    assert res_sub.found is True
    assert res_sub.state == "SUBREALM"
    assert res_sub.map_id == 9
    assert res_sub.realm_name == "The Chasm: Underground Mines"


def test_teleport_layer_grouping_and_48h_farm(tmp_path: Path) -> None:
    from tracker.planner_store import PlannerStore

    labels = {
        "3": {"id": 3, "name": "Teleport Waypoint", "parent_id": 1},
        "22": {"id": 22, "name": "Exquisite Chest", "parent_id": 13},
        "548": {"id": 548, "name": "Lakelight Lily", "parent_id": 10},
    }
    wps = [{"id": 9001, "l": 3, "x": 1000.0, "y": 1000.0, "name": "Teleport Waypoint"}]
    pts = [
        {"id": 1, "l": 22, "x": 60.0, "y": 0.0, "z": 1},        # cave
        {"id": 2, "l": 22, "x": 90.0, "y": 0.0, "z": 0},        # surface (should come first!)
        {"id": 3, "l": 22, "x": 1020.0, "y": 1010.0, "z": 0},   # far away -> should insert TP
    ]
    route = compute_shortest_route(
        0.0,
        0.0,
        pts,
        max_stops=10,
        mode="distance",
        labels_by_id=labels,
        waypoints=wps,
        use_teleports=True,
        group_layers=True,
    )
    assert route["teleport_count"] >= 1
    assert any(s.get("teleport") is True for s in route["stops"])
    real_stops = [s for s in route["stops"] if not s.get("teleport")]
    # Surface stops (z=0) grouped together before cave (z=1) or TP cleanly inserted
    assert real_stops[0]["id"] == 2

    # 48-hour respawn expiration + Pin guide + Heatmap trail + Community import + Tray
    class _GuideStubMgr(_StubMapMgr):
        def ensure_pins_data(self, force_refresh: bool = False):
            base = super().ensure_pins_data(force_refresh)
            base["points"]["labels"]["548"] = {"id": 548, "name": "Lakelight Lily", "icon": "", "parent_id": 10}
            base["points"]["points"].extend([
                {"id": 7001, "l": 548, "x": 40.0, "y": 40.0, "z": 0},   # recently picked
                {"id": 7002, "l": 548, "x": 80.0, "y": 40.0, "z": 0},   # picked 50h ago -> respawned!
            ])
            return base

        def fetch_pin_guide(self, pin_id: int):
            return {"pin_id": pin_id, "hint": "Behind waterfall", "img": "", "z_level": 0, "author": "Tester"}

    import time
    db_file = tmp_path / "farm.sqlite"
    store = FoundPinsStore(db_file)
    now = time.time()
    store.set_found(7001, True, collected_at=now - 3600)          # 1h ago -> active cooldown
    store.set_found(7002, True, collected_at=now - 50 * 3600)     # 50h ago -> expired 48h cooldown!

    app = create_app(
        settings=TrackerSettings(),
        map_mgr=_GuideStubMgr(data_dir=tmp_path / "d", tiles_dir=tmp_path / "t"),
        found_store=store,
        planner_store=PlannerStore(db_file),
        auto_init_in_background=False,
    )
    with TestClient(app) as client:
        r_farm = client.post(
            "/api/route/compute",
            json={"preset": "farm_furina", "start_x": 0.0, "start_y": 0.0},
        )
        assert r_farm.status_code == 200
        stop_ids = [s["id"] for s in r_farm.json()["stops"] if not s.get("teleport")]
        assert 7001 not in stop_ids
        assert 7002 in stop_ids

        r_guide = client.get("/api/pin/7002/guide")
        assert r_guide.status_code == 200
        assert r_guide.json()["hint"] == "Behind waterfall"

        client.post("/api/trail", json={"x": 15.0, "y": 25.0})
        assert client.get("/api/trail").json()["points"] == [[15.0, 25.0]]

        r_reroute = client.post("/api/route/reroute")
        assert r_reroute.status_code == 200

        r_comm = client.post("/api/backup/import", json={"markerIds": [101, 102]})
        assert r_comm.status_code == 200
        assert r_comm.json()["imported_pins"] == 2

        r_cfg = client.post(
            "/api/overlay/config",
            json={"alpha": 0.7, "heading_up": True, "click_through": True},
        )
        assert r_cfg.status_code == 200
        assert r_cfg.json()["alpha"] == 0.7
        assert r_cfg.json()["click_through"] is True
        assert client.get("/api/overlay/config").json()["heading_up"] is True

    from tracker.tray import create_tray_icon_image
    tray_im = create_tray_icon_image()
    assert tray_im.size == (64, 64)

