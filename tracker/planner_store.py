"""SQLite persistence for Dead Zones, Farmed-Today, Checklists, Patch/Wish Planner, Achievements, and Backup."""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import DB_PATH

SERVER_UTC_OFFSETS = {
    "Asia": 8,
    "TW/HK/MO": 8,
    "Europe": 1,
    "America": -5,
}


def compute_server_resets(server: str = "Asia", now_utc: datetime | None = None) -> dict[str, Any]:
    """Compute seconds remaining until Daily (04:00), Weekly (Mon 04:00), Abyss (16th), Theater (1st)."""
    offset_h = SERVER_UTC_OFFSETS.get(server, 8)
    tz = timezone(timedelta(hours=offset_h))
    now_srv = (now_utc or datetime.now(timezone.utc)).astimezone(tz)

    # Daily reset at 04:00 server time
    daily_next = now_srv.replace(hour=4, minute=0, second=0, microsecond=0)
    if now_srv >= daily_next:
        daily_next += timedelta(days=1)

    # Weekly reset Monday 04:00
    days_ahead = (0 - now_srv.weekday()) % 7
    weekly_next = (now_srv + timedelta(days=days_ahead)).replace(
        hour=4, minute=0, second=0, microsecond=0
    )
    if now_srv >= weekly_next:
        weekly_next += timedelta(days=7)

    # Monthly 1st 04:00 (Imaginarium Theater)
    if now_srv.day == 1 and now_srv.hour < 4:
        theater_next = now_srv.replace(hour=4, minute=0, second=0, microsecond=0)
    else:
        y, m = (now_srv.year + 1, 1) if now_srv.month == 12 else (now_srv.year, now_srv.month + 1)
        theater_next = now_srv.replace(year=y, month=m, day=1, hour=4, minute=0, second=0, microsecond=0)

    # Monthly 16th 04:00 (Spiral Abyss)
    abyss_this = now_srv.replace(day=16, hour=4, minute=0, second=0, microsecond=0)
    if now_srv < abyss_this:
        abyss_next = abyss_this
    else:
        y, m = (now_srv.year + 1, 1) if now_srv.month == 12 else (now_srv.year, now_srv.month + 1)
        abyss_next = now_srv.replace(year=y, month=m, day=16, hour=4, minute=0, second=0, microsecond=0)

    return {
        "server": server,
        "server_time": now_srv.strftime("%Y-%m-%d %H:%M"),
        "daily_key": (daily_next - timedelta(days=1)).strftime("%Y-%m-%d"),
        "weekly_key": (weekly_next - timedelta(days=7)).strftime("%Y-%W"),
        "daily_seconds": int((daily_next - now_srv).total_seconds()),
        "weekly_seconds": int((weekly_next - now_srv).total_seconds()),
        "abyss_seconds": int((abyss_next - now_srv).total_seconds()),
        "theater_seconds": int((theater_next - now_srv).total_seconds()),
    }


def _default_planner_state() -> dict[str, Any]:
    now_ts = time.time()
    return {
        "server": "Asia",
        "daily_key": "",
        "weekly_key": "",
        "daily_tasks": [
            {"id": "comm_1", "name": "Daily Commission #1 / Encounter Pt", "done": False, "primo": 10},
            {"id": "comm_2", "name": "Daily Commission #2 / Encounter Pt", "done": False, "primo": 10},
            {"id": "comm_3", "name": "Daily Commission #3 / Encounter Pt", "done": False, "primo": 10},
            {"id": "comm_4", "name": "Daily Commission #4 / Encounter Pt", "done": False, "primo": 10},
            {"id": "katheryne", "name": "Claim Katheryne Bonus Reward", "done": False, "primo": 20},
            {"id": "hoyolab_checkin", "name": "HoYoLAB Daily Check-In", "done": False, "primo": 0},
        ],
        "weekly_tasks": [
            {"id": "boss_1", "name": "Weekly Boss #1 (30 Resin)", "done": False},
            {"id": "boss_2", "name": "Weekly Boss #2 (30 Resin)", "done": False},
            {"id": "boss_3", "name": "Weekly Boss #3 (30 Resin)", "done": False},
            {"id": "reputation", "name": "Weekly Reputation / Bounties / Requests", "done": False},
            {"id": "parametric", "name": "Parametric Transformer", "done": False},
        ],
        "endgame_tasks": [
            {"id": "abyss", "name": "Spiral Abyss (800 Primogems)", "done": False, "primo": 800},
            {"id": "theater", "name": "Imaginarium Theater (800 Primogems)", "done": False, "primo": 800},
            {"id": "stygian", "name": "Stygian Onslaught (450 Primogems)", "done": False, "primo": 450},
        ],
        "timers": {
            "resin_val": 40,
            "resin_max": 200,
            "resin_updated_ts": now_ts,
            "realm_val": 600,
            "realm_max": 2400,
            "realm_rate_per_hour": 30,
            "realm_updated_ts": now_ts,
        },
        "wish_planner": {
            "current_primogems": 0,
            "intertwined_fates": 0,
            "pity": 0,
            "guaranteed": False,
            "banner_name": "Next Banner End",
            "days_until_banner": 21,
            "welkin_active": False,
            "bp_active": False,
        },
        "patch_checklist": [
            {"id": "p_maint", "name": "Patch Maintenance + Bug Fix Compensation", "primo": 600, "done": False},
            {"id": "p_stream", "name": "Special Program Livestream Codes (3×100)", "primo": 300, "done": False},
            {"id": "p_flagship", "name": "Flagship Patch Event", "primo": 1000, "done": False},
            {"id": "p_event1", "name": "Minor Event #1", "primo": 420, "done": False},
            {"id": "p_event2", "name": "Minor Event #2", "primo": 420, "done": False},
            {"id": "p_event3", "name": "Minor Event #3", "primo": 420, "done": False},
            {"id": "p_trials", "name": "Character Test Runs (2×20 per phase)", "primo": 80, "done": False},
            {"id": "p_abyss", "name": "Spiral Abyss Reset", "primo": 800, "done": False},
            {"id": "p_theater", "name": "Imaginarium Theater Reset", "primo": 800, "done": False},
            {"id": "p_stygian", "name": "Stygian Onslaught Reset", "primo": 450, "done": False},
            {"id": "p_checkin", "name": "HoYoLAB Monthly Check-In", "primo": 60, "done": False},
            {"id": "p_shop", "name": "Paimon Bargains 5 Intertwined Fates (800 equiv)", "primo": 800, "done": False},
            {"id": "p_quests", "name": "Archon / Story / Exploration Quests", "primo": 600, "done": False},
        ],
        "events": [
            {"id": "ev_1", "name": "Current Flagship Event", "end_date": "2026-12-15", "primo": 1000, "done": False},
            {"id": "ev_2", "name": "Character Trial Stages", "end_date": "2026-12-18", "primo": 40, "done": False},
        ],
        "codes": [
            {"code": "GENSHINGIFT", "primo": 50, "redeemed": False, "notes": "Permanent starter code"},
        ],
        "achievements": [
            {
                "id": "ach_1",
                "title": "The Best Sword in the Cemetery",
                "category": "Mondstadt (Easy)",
                "primo": 5,
                "missable": False,
                "easy": True,
                "hint": "Unlock all 3 seals around Dadaupa Gorge.",
                "x": 850.0,
                "y": 540.0,
                "done": False,
            },
            {
                "id": "ach_2",
                "title": "Seeds of Stories, Brought by the Wind",
                "category": "Mondstadt (Hidden Island)",
                "primo": 5,
                "missable": False,
                "easy": True,
                "hint": "Reach the unmarked northeast island past Starsnatch Cliff.",
                "x": 1915.0,
                "y": -620.0,
                "done": False,
            },
            {
                "id": "ach_3",
                "title": "Sky High (Qingyun Peak)",
                "category": "Liyue (Easy)",
                "primo": 5,
                "missable": False,
                "easy": True,
                "hint": "Rotate the 3 bird statues toward Qingyun Peak to unlock the floating pavilion.",
                "x": -1860.0,
                "y": 1445.0,
                "done": False,
            },
            {
                "id": "ach_4",
                "title": "Boared to Death",
                "category": "Wonders of the World (Easy)",
                "primo": 5,
                "missable": False,
                "easy": True,
                "hint": "Let a wild boar defeat a low-HP character.",
                "x": -120.0,
                "y": -110.0,
                "done": False,
            },
            {
                "id": "ach_5",
                "title": "A Dish Beyond Space and Time",
                "category": "Commission (Missable Choice)",
                "primo": 5,
                "missable": True,
                "easy": False,
                "hint": "In 'Food Delivery' / daily commissions, pick hidden/alternate NPC options before completing.",
                "x": -800.0,
                "y": 1900.0,
                "done": False,
            },
            {
                "id": "ach_6",
                "title": "Ooh! Shiny! (Liyue Nine Pillars)",
                "category": "Liyue Exploration",
                "primo": 20,
                "missable": False,
                "easy": False,
                "hint": "Insert 9 Stones of Remembrance at Cuijue Slope after Liyue Statue Lv.10.",
                "x": -1210.0,
                "y": 1820.0,
                "done": False,
            },
            {
                "id": "ach_7",
                "title": "Inazuma: Tatara Tales / Sacred Sakura",
                "category": "Inazuma Exploration",
                "primo": 20,
                "missable": False,
                "easy": False,
                "hint": "Level Sacred Sakura Favor & complete Tatara Tales multi-day quest.",
                "x": 2250.0,
                "y": 5400.0,
                "done": False,
            },
            {
                "id": "ach_8",
                "title": "Fontaine Underwater Local Legends",
                "category": "Fontaine (Easy-Med)",
                "primo": 10,
                "missable": False,
                "easy": True,
                "hint": "Use Xenochromatic Crab/Ray abilities to defeat Fontaine underwater legends.",
                "x": -4300.0,
                "y": -850.0,
                "done": False,
            },
        ],
    }


def calculate_patch_projection(state: dict[str, Any]) -> dict[str, Any]:
    """Compute remaining collectable primogems before next banner end and projected pulls."""
    wp = state.get("wish_planner", {})
    days = max(0, int(wp.get("days_until_banner", 21)))
    daily_primo = days * (60 + (90 if wp.get("welkin_active") else 0))
    bp_primo = 1320 if wp.get("bp_active") else 0  # 680 primos + 4 intertwined fates

    checklist = state.get("patch_checklist", [])
    remaining_checklist = sum(int(item.get("primo", 0)) for item in checklist if not item.get("done"))
    done_checklist = sum(int(item.get("primo", 0)) for item in checklist if item.get("done"))

    unredeemed_codes = sum(
        int(c.get("primo", 0)) for c in state.get("codes", []) if not c.get("redeemed")
    )
    remaining_before_banner = daily_primo + bp_primo + remaining_checklist + unredeemed_codes

    cur_primos = int(wp.get("current_primogems", 0))
    cur_fates = int(wp.get("intertwined_fates", 0))
    total_primo_equiv = cur_primos + (cur_fates * 160) + remaining_before_banner
    return {
        "days_until_banner": days,
        "daily_and_welkin_primos": daily_primo,
        "bp_primos_equiv": bp_primo,
        "checklist_remaining_primos": remaining_checklist,
        "checklist_collected_primos": done_checklist,
        "unredeemed_code_primos": unredeemed_codes,
        "remaining_before_banner": remaining_before_banner,
        "total_primogem_equiv": total_primo_equiv,
        "projected_pulls": total_primo_equiv // 160,
        "current_pulls": (cur_primos + cur_fates * 160) // 160,
    }


class PlannerStore:
    """SQLite persistence for planner, dead zones, and respawning farmed-today tracking."""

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
                CREATE TABLE IF NOT EXISTS dead_zones (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    x REAL NOT NULL,
                    y REAL NOT NULL,
                    radius REAL NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS farmed_today (
                    pin_id INTEGER PRIMARY KEY,
                    farmed_date TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS planner_kv (
                    k TEXT PRIMARY KEY,
                    v TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS trail_points (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    x REAL NOT NULL,
                    y REAL NOT NULL,
                    recorded_at REAL NOT NULL
                )
                """
            )
            conn.commit()

    # --- Dead Zones ---
    def list_dead_zones(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, x, y, radius FROM dead_zones ORDER BY id ASC"
            ).fetchall()
        return [
            {"id": int(r[0]), "name": r[1], "x": float(r[2]), "y": float(r[3]), "radius": float(r[4])}
            for r in rows
        ]

    def add_dead_zone(self, name: str, x: float, y: float, radius: float) -> list[dict[str, Any]]:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO dead_zones (name, x, y, radius) VALUES (?, ?, ?, ?)",
                (name or "Cleared Zone", float(x), float(y), max(20.0, float(radius))),
            )
            conn.commit()
        return self.list_dead_zones()

    def delete_dead_zone(self, zone_id: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            conn.execute("DELETE FROM dead_zones WHERE id = ?", (int(zone_id),))
            conn.commit()
        return self.list_dead_zones()

    # --- Farmed Today (Respawning Pins) ---
    def list_farmed_today(self, day_key: str) -> list[int]:
        with self._connect() as conn:
            conn.execute("DELETE FROM farmed_today WHERE farmed_date != ?", (day_key,))
            rows = conn.execute(
                "SELECT pin_id FROM farmed_today WHERE farmed_date = ?", (day_key,)
            ).fetchall()
            conn.commit()
        return [int(r[0]) for r in rows]

    def set_farmed_today(self, pin_id: int, farmed: bool, day_key: str) -> list[int]:
        with self._connect() as conn:
            if farmed:
                conn.execute(
                    "INSERT OR REPLACE INTO farmed_today (pin_id, farmed_date) VALUES (?, ?)",
                    (int(pin_id), day_key),
                )
            else:
                conn.execute("DELETE FROM farmed_today WHERE pin_id = ?", (int(pin_id),))
            conn.commit()
        return self.list_farmed_today(day_key)

    # --- Planner KV State ---
    def get_planner_state(self) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT v FROM planner_kv WHERE k = 'state'").fetchone()
        state = _default_planner_state()
        if row:
            try:
                saved = json.loads(row[0])
                for k, v in saved.items():
                    if k in state:
                        state[k] = v
            except json.JSONDecodeError:
                pass

        # Auto-reset daily / weekly tasks when server day/week rolls over
        resets = compute_server_resets(state.get("server", "Asia"))
        changed = False
        if state.get("daily_key") and state["daily_key"] != resets["daily_key"]:
            for t in state["daily_tasks"]:
                t["done"] = False
            changed = True
        if state.get("weekly_key") and state["weekly_key"] != resets["weekly_key"]:
            for t in state["weekly_tasks"]:
                t["done"] = False
            changed = True
        if state.get("daily_key") != resets["daily_key"] or state.get("weekly_key") != resets["weekly_key"]:
            state["daily_key"] = resets["daily_key"]
            state["weekly_key"] = resets["weekly_key"]
            changed = True
        if changed or not row:
            self.save_planner_state(state)

        # Compute live resin & realm currency projections
        now_ts = time.time()
        tm = state["timers"]
        r_elapsed = max(0.0, now_ts - float(tm.get("resin_updated_ts", now_ts)))
        resin_now = min(int(tm.get("resin_max", 200)), float(tm.get("resin_val", 0)) + r_elapsed / 480.0)
        resin_cap_sec = int(max(0.0, (int(tm.get("resin_max", 200)) - resin_now) * 480.0))

        rc_elapsed = max(0.0, now_ts - float(tm.get("realm_updated_ts", now_ts)))
        rc_rate = max(1.0, float(tm.get("realm_rate_per_hour", 30))) / 3600.0
        realm_now = min(int(tm.get("realm_max", 2400)), float(tm.get("realm_val", 0)) + rc_elapsed * rc_rate)
        realm_cap_sec = int(max(0.0, (int(tm.get("realm_max", 2400)) - realm_now) / rc_rate))

        return {
            **state,
            "resets": resets,
            "live_timers": {
                "resin_now": int(resin_now),
                "resin_cap_seconds": resin_cap_sec,
                "realm_now": int(realm_now),
                "realm_cap_seconds": realm_cap_sec,
            },
            "projection": calculate_patch_projection(state),
        }

    def save_planner_state(self, state: dict[str, Any]) -> dict[str, Any]:
        # Strip computed transient keys before saving
        clean = {
            k: v
            for k, v in state.items()
            if k not in {"resets", "live_timers", "projection"}
        }
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO planner_kv (k, v) VALUES ('state', ?)",
                (json.dumps(clean),),
            )
            conn.commit()
        return self.get_planner_state()

    # --- Backup Export / Import ---
    def export_backup(self, found_ids: list[int]) -> dict[str, Any]:
        st = self.get_planner_state()
        return {
            "version": 1,
            "exported_at": time.time(),
            "found_ids": found_ids,
            "dead_zones": self.list_dead_zones(),
            "planner": {
                k: v
                for k, v in st.items()
                if k not in {"resets", "live_timers", "projection"}
            },
        }

    def import_backup(self, payload: dict[str, Any]) -> None:
        if "dead_zones" in payload and isinstance(payload["dead_zones"], list):
            with self._connect() as conn:
                conn.execute("DELETE FROM dead_zones")
                for dz in payload["dead_zones"]:
                    conn.execute(
                        "INSERT INTO dead_zones (name, x, y, radius) VALUES (?, ?, ?, ?)",
                        (str(dz.get("name", "Zone")), float(dz["x"]), float(dz["y"]), float(dz["radius"])),
                    )
                conn.commit()
        if "planner" in payload and isinstance(payload["planner"], dict):
            self.save_planner_state(payload["planner"])

    # --- Explored Area Heatmap Trail ---
    def append_trail_point(self, x: float, y: float, min_step: float = 18.0) -> None:
        with self._connect() as conn:
            last = conn.execute(
                "SELECT x, y FROM trail_points ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if last is not None:
                dx = float(x) - float(last[0])
                dy = float(y) - float(last[1])
                if (dx * dx + dy * dy) < (min_step * min_step):
                    return
            conn.execute(
                "INSERT INTO trail_points (x, y, recorded_at) VALUES (?, ?, ?)",
                (round(float(x), 2), round(float(y), 2), time.time()),
            )
            conn.execute(
                "DELETE FROM trail_points WHERE id NOT IN (SELECT id FROM trail_points ORDER BY id DESC LIMIT 4000)"
            )
            conn.commit()

    def list_trail_points(self, limit: int = 3000) -> list[list[float]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT x, y FROM trail_points ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
        rows.reverse()
        return [[float(r[0]), float(r[1])] for r in rows]

    def clear_trail_points(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM trail_points")
            conn.commit()


def parse_external_progress_import(payload: Any) -> tuple[list[int], dict[str, Any]]:
    """Extract found pin IDs from Genshin Sync backups, HoYoLAB maps, or community exports."""
    found: set[int] = set()
    extra: dict[str, Any] = {}

    def _collect_id(val: Any) -> None:
        if isinstance(val, bool):
            return
        if isinstance(val, int) and val > 0:
            found.add(val)
        elif isinstance(val, str) and val.isdigit() and int(val) > 0:
            found.add(int(val))
        elif isinstance(val, dict):
            for k in ("id", "pin_id", "point_id", "markerId"):
                if k in val:
                    _collect_id(val[k])

    if isinstance(payload, list):
        for item in payload:
            _collect_id(item)
        return sorted(found), extra

    if isinstance(payload, dict):
        extra = payload
        for key in ("found_ids", "pin_ids", "markerIds", "checkedIds", "points", "list"):
            if key in payload and isinstance(payload[key], list):
                for item in payload[key]:
                    _collect_id(item)
        # Support flat { "101": true, "102": 1 } maps used by some web checklists
        if not found:
            for k, v in payload.items():
                if v and str(k).isdigit() and int(k) > 10:
                    found.add(int(k))
    return sorted(found), extra
