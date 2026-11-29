"""Shortest-path and Primogem-per-minute route solver with teleport and layer grouping."""

from __future__ import annotations

import math
from typing import Any

from .primogems import get_pin_reward

# Approximate in-map HoYoLAB units per second while sprinting/gliding
DEFAULT_TRAVEL_SPEED = 22.0


def _dist(ax: float, ay: float, bx: float, by: float) -> float:
    return math.hypot(ax - bx, ay - by)


def _inside_dead_zone(x: float, y: float, dead_zones: list[dict[str, Any]]) -> bool:
    for dz in dead_zones:
        if math.hypot(x - float(dz["x"]), y - float(dz["y"])) <= float(dz["radius"]):
            return True
    return False


def _pin_layer_key(pt: dict[str, Any]) -> tuple[int, int]:
    """Return (is_underground, floor_or_z) so surface stops group cleanly before caves."""
    z = int(pt.get("z", 0) or 0)
    g = int(pt.get("g", 0) or 0)
    if z == 0 and g == 0:
        return (0, 0)
    return (1, g if g != 0 else z)


def _nearest_waypoint(
    tx: float, ty: float, waypoints: list[dict[str, Any]]
) -> tuple[dict[str, Any] | None, float]:
    best_wp: dict[str, Any] | None = None
    best_d = float("inf")
    for wp in waypoints:
        d = _dist(tx, ty, float(wp["x"]), float(wp["y"]))
        if d < best_d:
            best_d = d
            best_wp = wp
    return best_wp, best_d


def compute_shortest_route(
    start_x: float,
    start_y: float,
    candidates: list[dict[str, Any]],
    max_stops: int = 25,
    max_radius: float | None = None,
    mode: str = "distance",  # "distance" or "value_per_min"
    labels_by_id: dict[str, Any] | None = None,
    dead_zones: list[dict[str, Any]] | None = None,
    waypoints: list[dict[str, Any]] | None = None,
    use_teleports: bool = True,
    tp_penalty_dist: float = 200.0,
    group_layers: bool = True,
    layer_switch_penalty: float = 420.0,
) -> dict[str, Any]:
    """Compute a fast open-path route starting at (start_x, start_y).

    Modes:
    - 'distance': Nearest-Neighbor + 2-opt shortest path (All Chests / Shortest Path).
    - 'value_per_min': Greedy Primogem/minute heuristic maximizing
      `value / (travel_time + pickup_time)` with 2-opt local smoothing.
    Supports Teleport-aware edges (waypoints + fixed load penalty) and surface-first
    underground layer clustering.
    """
    empty_resp = {
        "start": {"x": start_x, "y": start_y},
        "mode": mode,
        "stops": [],
        "total_distance": 0.0,
        "estimated_primogems": 0.0,
        "estimated_minutes": 0.0,
        "primogems_per_min": 0.0,
        "teleport_count": 0,
        "count": 0,
    }
    if not candidates or max_stops <= 0:
        return empty_resp

    labels_by_id = labels_by_id or {}
    dead_zones = dead_zones or []
    waypoints = waypoints or []
    reward_lookup: dict[int, tuple[float, float]] = {}
    tp_pool = waypoints if (use_teleports and waypoints) else []

    def reward_for(pt: dict[str, Any]) -> tuple[float, float]:
        lid = int(pt["l"])
        if lid not in reward_lookup:
            lbl = labels_by_id.get(str(lid)) or labels_by_id.get(lid) or {}
            reward_lookup[lid] = get_pin_reward(lbl.get("name", ""))
        return reward_lookup[lid]

    def effective_travel_dist(
        ax: float,
        ay: float,
        layer_a: tuple[int, int] | None,
        bx: float,
        by: float,
        layer_b: tuple[int, int],
        wp_b_dist: float | None = None,
    ) -> float:
        direct = _dist(ax, ay, bx, by)
        best = direct
        used_tp = False
        if tp_pool:
            if wp_b_dist is None:
                _wp, wp_b_dist = _nearest_waypoint(bx, by, tp_pool)
            tp_cost = tp_penalty_dist + wp_b_dist
            if tp_cost + 40.0 < best:
                best = tp_cost
                used_tp = True
        if group_layers and layer_a is not None and layer_a != layer_b:
            if not used_tp:
                best += layer_switch_penalty
                if layer_a[0] == 1 and layer_b[0] == 0:
                    best += 240.0
            elif layer_b[0] == 1:
                best += layer_switch_penalty * 0.5
        return best

    scored: list[tuple[float, dict[str, Any], float, float, float]] = []
    for pt in candidates:
        px, py = float(pt["x"]), float(pt["y"])
        if dead_zones and _inside_dead_zone(px, py, dead_zones):
            continue
        direct_d = _dist(start_x, start_y, px, py)
        if max_radius is not None and direct_d > max_radius:
            continue
        wp_d: float | None = None
        if tp_pool:
            _wp, wp_d = _nearest_waypoint(px, py, tp_pool)
        eff_d = effective_travel_dist(start_x, start_y, (0, 0), px, py, _pin_layer_key(pt), wp_d)
        val, pick_sec = reward_for(pt)
        if mode == "value_per_min":
            total_sec = (eff_d / DEFAULT_TRAVEL_SPEED) + pick_sec
            rank_score = -(val / max(1.0, total_sec))
        else:
            rank_score = eff_d
        scored.append((rank_score, pt, val, pick_sec, wp_d if wp_d is not None else float("inf")))

    if not scored:
        return empty_resp

    scored.sort(key=lambda item: item[0])
    pool_limit = min(len(scored), max_stops * 2 if mode == "value_per_min" else max_stops)
    pool = [(item[1], item[2], item[3], item[4]) for item in scored[:pool_limit]]

    # 1. Greedy chain selection starting at (start_x, start_y) with teleport & layer awareness
    remaining = list(pool)
    ordered: list[tuple[dict[str, Any], float, float]] = []
    cx, cy = start_x, start_y
    cur_layer: tuple[int, int] | None = (0, 0)
    while remaining and len(ordered) < max_stops:
        if mode == "value_per_min":
            best_idx = max(
                range(len(remaining)),
                key=lambda i: remaining[i][1]
                / max(
                    1.0,
                    (
                        effective_travel_dist(
                            cx,
                            cy,
                            cur_layer,
                            float(remaining[i][0]["x"]),
                            float(remaining[i][0]["y"]),
                            _pin_layer_key(remaining[i][0]),
                            remaining[i][3] if tp_pool else None,
                        )
                        / DEFAULT_TRAVEL_SPEED
                    )
                    + remaining[i][2],
                ),
            )
        else:
            best_idx = min(
                range(len(remaining)),
                key=lambda i: effective_travel_dist(
                    cx,
                    cy,
                    cur_layer,
                    float(remaining[i][0]["x"]),
                    float(remaining[i][0]["y"]),
                    _pin_layer_key(remaining[i][0]),
                    remaining[i][3] if tp_pool else None,
                ),
            )
        nxt_pt, nxt_val, nxt_pick, _ = remaining.pop(best_idx)
        ordered.append((nxt_pt, nxt_val, nxt_pick))
        cx, cy = float(nxt_pt["x"]), float(nxt_pt["y"])
        cur_layer = _pin_layer_key(nxt_pt)

    # 2. Asymmetric 2-opt refinement keeping start=(start_x, start_y) fixed
    n = len(ordered)
    if n >= 3:
        coords = [(start_x, start_y)] + [(float(p[0]["x"]), float(p[0]["y"])) for p in ordered]
        layers = [(0, 0)] + [_pin_layer_key(p[0]) for p in ordered]
        m_len = len(coords)
        cost_mat = [
            [
                0.0
                if u == v
                else effective_travel_dist(
                    coords[u][0], coords[u][1], layers[u], coords[v][0], coords[v][1], layers[v]
                )
                for v in range(m_len)
            ]
            for u in range(m_len)
        ]

        def subchain_cost(seq: list[int]) -> float:
            total = 0.0
            for k in range(len(seq) - 1):
                total += cost_mat[seq[k]][seq[k + 1]]
            return total

        order_idx = list(range(m_len))
        improved = True
        iters = 0
        while improved and iters < 60:
            improved = False
            iters += 1
            for i in range(1, n):
                for j in range(i + 1, n + 1):
                    hi = min(n, j + 1)
                    old_slice = order_idx[i - 1 : hi + 1]
                    new_slice = (
                        [order_idx[i - 1]]
                        + list(reversed(order_idx[i : j + 1]))
                        + ([order_idx[j + 1]] if j + 1 <= n else [])
                    )
                    if subchain_cost(new_slice) + 1e-6 < subchain_cost(old_slice):
                        order_idx[i : j + 1] = reversed(order_idx[i : j + 1])
                        improved = True

        ordered = [ordered[idx - 1] for idx in order_idx[1:]]

    # 3. Materialize stops and insert explicit "Teleport to X" legs where fast-travel wins
    total_dist = 0.0
    total_primo = 0.0
    total_sec = 0.0
    teleport_count = 0
    px, py = start_x, start_y
    enriched_stops: list[dict[str, Any]] = []
    step_num = 0
    for stop, val, pick_sec in ordered:
        sx, sy = float(stop["x"]), float(stop["y"])
        direct_seg = _dist(px, py, sx, sy)
        layer_info = _pin_layer_key(stop)
        is_ug = layer_info[0] == 1

        inserted_tp = False
        if tp_pool:
            best_wp, wp_walk = _nearest_waypoint(sx, sy, tp_pool)
            if (
                best_wp is not None
                and tp_penalty_dist + wp_walk + 40.0 < direct_seg
                and _dist(px, py, float(best_wp["x"]), float(best_wp["y"])) > 80.0
            ):
                step_num += 1
                teleport_count += 1
                tp_name = best_wp.get("name") or "Teleport Waypoint"
                tp_sec = tp_penalty_dist / DEFAULT_TRAVEL_SPEED
                total_dist += tp_penalty_dist
                total_sec += tp_sec
                enriched_stops.append(
                    {
                        "id": -int(best_wp["id"]),
                        "l": int(best_wp.get("l", 3)),
                        "x": round(float(best_wp["x"]), 2),
                        "y": round(float(best_wp["y"]), 2),
                        "z": int(best_wp.get("z", 0) or 0),
                        "teleport": True,
                        "teleport_wp_id": int(best_wp["id"]),
                        "label_name": f"Teleport to {tp_name}",
                        "icon": best_wp.get("icon", ""),
                        "is_underground": False,
                        "step": step_num,
                        "leg_distance": round(tp_penalty_dist, 1),
                        "cum_distance": round(total_dist, 1),
                        "primo_value": 0.0,
                        "score_per_min": 0.0,
                    }
                )
                px, py = float(best_wp["x"]), float(best_wp["y"])
                direct_seg = _dist(px, py, sx, sy)
                inserted_tp = True

        step_num += 1
        leg_sec = (direct_seg / DEFAULT_TRAVEL_SPEED) + pick_sec
        total_dist += direct_seg
        total_primo += val
        total_sec += leg_sec
        enriched_stops.append(
            {
                **stop,
                "teleport": False,
                "via_teleport": inserted_tp,
                "is_underground": is_ug,
                "layer_label": "Underground" if is_ug else "Surface",
                "step": step_num,
                "leg_distance": round(direct_seg, 1),
                "cum_distance": round(total_dist, 1),
                "primo_value": round(val, 1),
                "score_per_min": round(val / max(1.0, leg_sec) * 60.0, 1),
            }
        )
        px, py = sx, sy

    est_min = round(total_sec / 60.0, 2)
    return {
        "start": {"x": round(start_x, 2), "y": round(start_y, 2)},
        "mode": mode,
        "stops": enriched_stops,
        "total_distance": round(total_dist, 1),
        "estimated_primogems": round(total_primo, 1),
        "estimated_minutes": est_min,
        "primogems_per_min": round(total_primo / max(0.05, est_min), 1),
        "teleport_count": teleport_count,
        "count": len(enriched_stops),
    }
