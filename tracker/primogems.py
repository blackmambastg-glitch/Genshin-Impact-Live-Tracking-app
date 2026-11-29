"""Primogem reward weights, Teyvat region classifier, and remaining-primogem analytics."""

from __future__ import annotations

from typing import Any

# Approximate average primogem values per exploration pin category
DEFAULT_REWARD_BY_NAME: list[tuple[str, float, float]] = [
    # (lowercase substring, primogem_value, pickup_seconds)
    ("shrine of depths", 40.0, 12.0),
    ("shrines of depths", 40.0, 12.0),
    ("luxurious", 15.0, 14.0),
    ("precious", 10.0, 12.0),
    ("remarkable", 5.0, 10.0),
    ("exquisite", 5.0, 10.0),
    ("common chest", 2.0, 8.0),
    ("buried chest", 5.0, 12.0),
    ("sealed chest", 5.0, 14.0),
    ("light-revealed chest", 5.0, 10.0),
    ("statue of the seven", 10.0, 6.0),
    ("teleport waypoint", 5.0, 4.0),
    ("domain", 5.0, 6.0),
    # Oculi include Statue upgrade rewards + unlocked Shrine keys amortized per oculus
    ("culus", 12.0, 10.0),
    ("seelie", 5.0, 22.0),
    ("time trial", 5.0, 28.0),
    ("local legend", 20.0, 60.0),
]

RESPAWNING_KEYWORDS = (
    "artifact",
    "crystal",
    "chunk",
    "ore",
    "iron",
    "white iron",
    "amethyst",
    "condessence",
    "fish",
    "crab",
    "meat",
    "fowl",
    "egg",
    "flower",
    "lily",
    "lotus",
    "berry",
    "mushroom",
    "mint",
    "apple",
    "sunset",
    "hilichurl",
    "mage",
    "guard",
    "agent",
    "fatui",
    "slime",
    "whopperflower",
    "mitachurl",
    "lawachurl",
    "ruin",
    "samurai",
    "eremite",
    "mek",
    "wood",
)

REGIONS_ORDER = [
    "Mondstadt",
    "Liyue",
    "Inazuma",
    "Sumeru",
    "Fontaine",
    "Natlan",
    "Nod-Krai",
    "Snezhnaya",
]


def classify_region(x: float, y: float) -> str:
    """Classify a HoYoLAB (x_pos, y_pos) coordinate into its Teyvat nation."""
    if y >= 3900.0 and x >= -1500.0:
        return "Inazuma"
    if y <= -4400.0 and x >= -10500.0:
        return "Snezhnaya"
    if x <= -8100.0 and y <= 450.0:
        return "Nod-Krai"
    if x <= -8100.0:
        return "Natlan"
    if x <= -2740.0 and y <= 1188.0:
        return "Fontaine"
    if x <= -2740.0 and y > 1188.0:
        return "Sumeru"
    if y >= 120.0 and x >= -2740.0 and x <= 900.0:
        # Dragonspine sits around x in [-600..900], y in [900..1800] (Mondstadt)
        if x >= -450.0 and y <= 1850.0 and x <= 900.0 and y >= 880.0:
            return "Mondstadt"
        return "Liyue"
    return "Mondstadt"


def get_pin_reward(label_name: str) -> tuple[float, float]:
    """Return (primogem_value, estimated_pickup_seconds) for a pin label name."""
    low = label_name.lower().replace("\xa0", " ").strip()
    for substr, val, sec in DEFAULT_REWARD_BY_NAME:
        if substr in low:
            return val, sec
    if "chest" in low and "mora" not in low:
        return 5.0, 12.0
    if "puzzle" in low or "challenge" in low:
        return 5.0, 22.0
    return 1.0, 8.0


SPECIALTY_48H_KEYWORDS = (
    "lily",
    "scarab",
    "lumitoile",
    "valberry",
    "qingxin",
    "naku weed",
    "sakura bloom",
    "onikabuto",
    "padisarah",
    "kalpalata",
    "subdetection",
    "rainbow rose",
    "purpurbloom",
    "chrysanthemum",
    "cor lapis",
    "noctilucous",
    "starconch",
    "dandelion",
    "philanemo",
    "violetgrass",
    "jueyun",
    "cecilia",
    "wolfhook",
    "lamp grass",
    "dendrobium",
    "sango pearl",
    "amakumo",
    "fluorescent fungus",
    "nilotpala",
    "rukkhashava",
    "henna berry",
    "sand grease",
    "trishiraite",
    "mourning flower",
    "beryl conch",
    "romaritime",
    "lumidouce",
    "dewdrop",
    "clearwater",
    "sprayfeather",
    "saurian claw",
    "quenepa",
    "hornshroom",
    "dracolite",
    "frostlamp",
    "moonfall",
    "windwheel",
    "sea ganoderma",
    "silk flower",
    "crystal marrow",
    "portable bearing",
    "pine amber",
    "crystal chunk",
    "condessence",
    "amethyst",
    "starsilver",
)

CHARACTER_FARM_PRESETS: dict[str, dict[str, Any]] = {
    "farm_furina": {
        "title": "Furina — Lakelight Lily (48h)",
        "labels": [548],
        "respawn_hours": 48,
    },
    "farm_neuvillette": {
        "title": "Neuvillette — Lumitoile (48h)",
        "labels": [545],
        "respawn_hours": 48,
    },
    "farm_arlecchino": {
        "title": "Arlecchino — Rainbow Rose (48h)",
        "labels": [503],
        "respawn_hours": 48,
    },
    "farm_mavuika": {
        "title": "Mavuika — Withering Purpurbloom (48h)",
        "labels": [655],
        "respawn_hours": 48,
    },
    "farm_xilonen": {
        "title": "Xilonen — Brilliant Chrysanthemum (48h)",
        "labels": [615],
        "respawn_hours": 48,
    },
    "farm_nahida": {
        "title": "Nahida — Kalpalata Lotus (48h)",
        "labels": [401],
        "respawn_hours": 48,
    },
    "farm_cyno": {
        "title": "Cyno — Scarab (48h)",
        "labels": [430],
        "respawn_hours": 48,
    },
    "farm_kazuha": {
        "title": "Kazuha — Sea Ganoderma (48h)",
        "labels": [185],
        "respawn_hours": 48,
    },
    "farm_ores": {
        "title": "Weapon Crystal Ores (48h)",
        "labels": [16, 202, 507, 702],
        "respawn_hours": 48,
    },
    "farm_investigation": {
        "title": "Artifacts / Investigation (24h)",
        "labels": [256, 438],
        "respawn_hours": 24,
    },
}


def get_respawn_hours(label_name: str, parent_id: int | None = None) -> float | None:
    """Return auto-expiry respawn hours (48h specialties/ores, 24h dailies, None permanent)."""
    low = label_name.lower().replace("\xa0", " ").strip()
    if any(k in low for k in ("chest", "culus", "waypoint", "statue", "domain", "shrine", "seelie")):
        return None
    if parent_id == 10 or any(k in low for k in SPECIALTY_48H_KEYWORDS):
        return 48.0
    if parent_id in (11, 50, 60, 113, 173, 273) or is_respawning_label(label_name):
        return 24.0
    return None


def is_respawning_label(label_name: str) -> bool:
    """Return True for respawning materials/enemies/artifacts vs one-time exploration pins."""
    low = label_name.lower().replace("\xa0", " ").strip()
    if any(k in low for k in ("chest", "culus", "waypoint", "statue", "domain", "shrine", "seelie")):
        return False
    return any(k in low for k in RESPAWNING_KEYWORDS) or any(
        k in low for k in SPECIALTY_48H_KEYWORDS
    )


def compute_region_dashboard(
    points: list[dict[str, Any]],
    labels_by_id: dict[str, Any],
    found_ids: set[int],
) -> list[dict[str, Any]]:
    """Aggregate remaining chests, oculi, waypoints, and estimated primogems per region."""
    buckets: dict[str, dict[str, Any]] = {
        r: {
            "region": r,
            "chests_remaining": 0,
            "chests_total": 0,
            "oculi_remaining": 0,
            "oculi_total": 0,
            "waypoints_remaining": 0,
            "shrines_remaining": 0,
            "primogems_remaining": 0.0,
        }
        for r in REGIONS_ORDER
    }

    reward_cache: dict[int, tuple[float, float, str]] = {}
    for pt in points:
        lid = int(pt["l"])
        if lid not in reward_cache:
            lbl = labels_by_id.get(str(lid)) or labels_by_id.get(lid) or {}
            name = lbl.get("name", "")
            val, sec = get_pin_reward(name)
            reward_cache[lid] = (val, sec, name.lower().replace("\xa0", " "))
        val, _sec, lname = reward_cache[lid]

        is_chest = "chest" in lname and "mora" not in lname
        is_oculus = "culus" in lname
        is_wp = lid in {2, 3, 154}
        is_shrine = "shrine of depth" in lname or "shrines of depth" in lname
        if not (is_chest or is_oculus or is_wp or is_shrine):
            continue

        reg = classify_region(float(pt["x"]), float(pt["y"]))
        b = buckets[reg]
        collected = int(pt["id"]) in found_ids

        if is_chest:
            b["chests_total"] += 1
            if not collected:
                b["chests_remaining"] += 1
                b["primogems_remaining"] += val
        elif is_oculus:
            b["oculi_total"] += 1
            if not collected:
                b["oculi_remaining"] += 1
                b["primogems_remaining"] += val
        elif is_wp and not collected:
            b["waypoints_remaining"] += 1
            b["primogems_remaining"] += val
        elif is_shrine and not collected:
            b["shrines_remaining"] += 1
            b["primogems_remaining"] += val

    result = []
    for r in REGIONS_ORDER:
        row = buckets[r]
        row["primogems_remaining"] = int(round(row["primogems_remaining"]))
        result.append(row)
    result.sort(key=lambda x: x["primogems_remaining"], reverse=True)
    return result
