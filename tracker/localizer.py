"""Computer-vision minimap localizer using SIFT + RANSAC + local refinement."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .capture import classify_loading_frame


@dataclass
class LocalizationResult:
    """Estimated player location in both P0 map pixels and HoYoLAB coordinates."""

    found: bool
    state: str  # "LOCKED", "TRACKING", "SEARCHING", "DARK_SCREEN", "LOADING_SCREEN", "SUBREALM"
    p0_x: float
    p0_y: float
    hoyo_x: float
    hoyo_y: float
    angle_deg: float
    confidence: float
    scale: float
    inliers: int
    map_id: int = 2
    realm_name: str = "Teyvat"


@lru_cache(maxsize=8)
def make_minimap_mask(size: int) -> np.ndarray:
    """Mask out the outer ring (HUD icons/border) and inner center (player arrow)."""
    mask = np.zeros((size, size), dtype=np.uint8)
    c = size / 2.0
    yy, xx = np.ogrid[:size, :size]
    dist = np.sqrt((xx - c) ** 2 + (yy - c) ** 2)
    inner_r = size * 0.14  # ~29 px on 210 px minimap
    outer_r = size * 0.42  # ~88 px on 210 px minimap (inside circular frame)
    mask[(dist >= inner_r) & (dist <= outer_r)] = 255
    return mask


@lru_cache(maxsize=8)
def _polar_grid(h: int, w: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Precompute radial masks and angular bin indices once per minimap crop size."""
    cx, cy = w / 2.0, h / 2.0
    yy, xx = np.mgrid[:h, :w]
    dx = xx - cx
    dy = yy - cy
    r = np.sqrt(dx * dx + dy * dy)
    min_dim = min(h, w)
    arrow_zone = (r >= min_dim * 0.02) & (r <= min_dim * 0.075)
    cone_zone = (r >= min_dim * 0.08) & (r <= min_dim * 0.28)
    diff_zone = (r >= min_dim * 0.025) & (r <= min_dim * 0.31)
    angles_deg = (np.degrees(np.arctan2(dx, -dy)) + 360.0) % 360.0
    bins = np.clip((angles_deg // 10.0).astype(np.int32), 0, 35).ravel()
    return arrow_zone, cone_zone, diff_zone, bins, r


def _peak_angle_from_bins(bins: np.ndarray, weights: np.ndarray) -> tuple[float, float]:
    hist = np.bincount(bins, weights=weights.ravel(), minlength=36).astype(np.float32)
    smoothed = 0.25 * np.roll(hist, 1) + 0.5 * hist + 0.25 * np.roll(hist, -1)
    peak = int(np.argmax(smoothed))
    left = float(smoothed[(peak - 1) % 36])
    center = float(smoothed[peak])
    right = float(smoothed[(peak + 1) % 36])
    denom = left - 2.0 * center + right
    offset = 0.0
    if abs(denom) > 1e-5:
        offset = max(-0.5, min(0.5, 0.5 * (left - right) / denom))
    ang = round((((peak + offset) * 10.0 + 5.0) + 360.0) % 360.0, 1)
    med = float(np.median(smoothed))
    conf = float(max(0.0, min(1.0, (center - med) / (center + 1e-5))))
    return ang, conf


def estimate_facing_angle_with_conf(
    minimap_bgr: np.ndarray, ref_patch_bgr: np.ndarray | None = None
) -> tuple[float, float]:
    """Estimate (angle_deg, confidence [0..1]) from player arrow and camera cone."""
    h, w = minimap_bgr.shape[:2]
    arrow_zone, cone_zone, diff_zone, bins, r = _polar_grid(h, w)

    if ref_patch_bgr is not None and ref_patch_bgr.shape == minimap_bgr.shape:
        diff = cv2.subtract(minimap_bgr, ref_patch_bgr).astype(np.float32)
        score = diff[:, :, 0] * 0.45 + diff[:, :, 1] * 0.40 + diff[:, :, 2] * 0.15
        baseline = float(np.median(score[diff_zone]))
        score = np.maximum(0.0, score - baseline - 10.0)
        weights = np.where(diff_zone, score, 0.0)
        hsv = cv2.cvtColor(minimap_bgr, cv2.COLOR_BGR2HSV)
        arrow_mask = arrow_zone & (hsv[:, :, 2] >= 225) & (hsv[:, :, 1] <= 80)
        if np.any(arrow_mask):
            weights[arrow_mask] += (r[arrow_mask].astype(np.float32) ** 1.5) * 3.0
        if float(weights.sum()) >= 5.0:
            return _peak_angle_from_bins(bins, weights)

    # Fallback without reference patch: tight r^2-weighted arrow tip + pure cyan cone
    hsv = cv2.cvtColor(minimap_bgr, cv2.COLOR_BGR2HSV)
    hue = hsv[:, :, 0]
    sat = hsv[:, :, 1]
    val = hsv[:, :, 2]
    b_ch = minimap_bgr[:, :, 0].astype(np.int16)
    r_ch = minimap_bgr[:, :, 2].astype(np.int16)

    arrow_mask = arrow_zone & (val >= 225) & (sat <= 80)
    cone_mask = (
        cone_zone
        & (hue >= 84)
        & (hue <= 105)
        & (sat >= 55)
        & (val >= 145)
        & ((b_ch - r_ch) >= 25)
    )

    weights = np.zeros((h, w), dtype=np.float32)
    if np.any(cone_mask):
        weights[cone_mask] = (val[cone_mask].astype(np.float32) - 130.0) * (
            sat[cone_mask].astype(np.float32) / 128.0
        )
    if np.any(arrow_mask):
        weights[arrow_mask] += (r[arrow_mask].astype(np.float32) ** 2) * 0.8

    if float(weights.sum()) < 1e-3:
        return 0.0, 0.0

    return _peak_angle_from_bins(bins, weights)


def estimate_facing_angle(
    minimap_bgr: np.ndarray, ref_patch_bgr: np.ndarray | None = None
) -> float:
    """Estimate camera/facing angle in degrees (0=North, 90=East, 180=South, 270=West)."""
    ang, _conf = estimate_facing_angle_with_conf(minimap_bgr, ref_patch_bgr)
    return ang


def is_dark_or_loading_frame(minimap_bgr: np.ndarray) -> bool:
    """Detect black or bright white/beige loading screens where minimap terrain is absent."""
    return classify_loading_frame(minimap_bgr) is not None


class MinimapLocalizer:
    """Hybrid global SIFT + local SIFT/template tracker against the N2 Teyvat reference map."""

    def __init__(
        self,
        ref_map_bgr: np.ndarray,
        cv_meta: dict[str, Any],
        cache_dir: Path,
        smoothing_alpha: float = 0.55,
    ) -> None:
        self.ref_bgr = ref_map_bgr
        self.ref_gray = cv2.cvtColor(ref_map_bgr, cv2.COLOR_BGR2GRAY)
        self.cv_meta = cv_meta
        self.cache_dir = cache_dir
        self.smoothing_alpha = smoothing_alpha

        self.p0_per_cv = float(cv_meta["p0_per_cv_px"])
        self.scale_mul = 4.0 / max(1.0, self.p0_per_cv)  # 2.0 for N1, 1.0 for N2
        self.p0_off_x = float(cv_meta["p0_offset_x"])
        self.p0_off_y = float(cv_meta["p0_offset_y"])
        self.origin_x = float(cv_meta["origin"][0])
        self.origin_y = float(cv_meta["origin"][1])

        self._sift_global = cv2.SIFT_create(nfeatures=0, contrastThreshold=0.02, edgeThreshold=12)
        self._sift_query = cv2.SIFT_create(nfeatures=360, contrastThreshold=0.02, edgeThreshold=12)
        self._clahe = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(4, 4))
        self._bf = cv2.BFMatcher(cv2.NORM_L2)
        self._flann = cv2.FlannBasedMatcher(
            dict(algorithm=1, trees=4), dict(checks=48)
        )
        self._use_flann = False

        self._ref_kp_xy: np.ndarray
        self._ref_des: np.ndarray
        self._load_or_build_global_index()
        if len(self._ref_des) >= 16:
            self._flann.add([self._ref_des])
            self._flann.train()
            self._use_flann = True

        # Tracking state in CV pixel coordinates
        self._last_cv_x: float | None = None
        self._last_cv_y: float | None = None
        self._last_scale: float = 0.55 if self.p0_per_cv <= 2.0 else 0.45
        self._missed_frames: int = 0
        self._surface_miss_since: float | None = None
        self._active_map_id: int = 2
        self._active_realm: str = "Teyvat"
        self._subrealms: dict[int, dict[str, Any]] = {}
        self._last_angle: float = 0.0
        self._has_angle: bool = False
        self._vel_x: float = 0.0
        self._vel_y: float = 0.0

    def register_subrealm(
        self, map_id: int, ref_bgr: np.ndarray, cv_meta: dict[str, Any]
    ) -> None:
        """Register and cache a compact SIFT index (.npz) for a standalone realm/underground map."""
        ver = cv_meta.get("map_version", "unknown")
        zoom = cv_meta.get("zoom", -1)
        idx_path = self.cache_dir / "subrealms" / f"subrealm_{map_id}_z{zoom}_sift_{ver}.npz"
        ref_gray = cv2.cvtColor(ref_bgr, cv2.COLOR_BGR2GRAY)
        if idx_path.exists():
            data = np.load(str(idx_path))
            kp_xy, des = data["kp_xy"], data["des"]
        else:
            kps, d = self._sift_global.detectAndCompute(ref_gray, None)
            if d is not None and len(kps) > 0:
                if len(kps) > 3500:
                    order = sorted(range(len(kps)), key=lambda i: kps[i].response, reverse=True)[:3500]
                else:
                    order = list(range(len(kps)))
                kp_xy = np.array([[kps[i].pt[0], kps[i].pt[1]] for i in order], dtype=np.float32)
                des = d[order].astype(np.float32)
            else:
                kp_xy = np.zeros((0, 2), dtype=np.float32)
                des = np.zeros((0, 128), dtype=np.float32)
            idx_path.parent.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(str(idx_path), kp_xy=kp_xy, des=des)

        self._subrealms[int(map_id)] = {
            "map_id": int(map_id),
            "realm_name": cv_meta.get("realm_name", f"Realm {map_id}"),
            "ref_bgr": ref_bgr,
            "ref_gray": ref_gray,
            "cv_meta": cv_meta,
            "kp_xy": kp_xy,
            "des": des,
        }

    def _match_subrealm(
        self, minimap_gray: np.ndarray, mask: np.ndarray
    ) -> tuple[int, str, dict[str, Any], np.ndarray, float, float, float, int, float] | None:
        """Scan registered sub-realms (Enkanomiya, Chasm, Sea of Bygone Eras) on surface miss."""
        if not self._subrealms:
            return None
        # Prefer the currently active sub-realm first
        ordered_ids = sorted(
            self._subrealms.keys(),
            key=lambda mid: 0 if mid == self._active_map_id else 1,
        )
        for mid in ordered_ids:
            sub = self._subrealms[mid]
            des_ref = sub["des"]
            if len(des_ref) < 8:
                continue
            ref_gray = sub["ref_gray"]
            h_ref, w_ref = ref_gray.shape
            for fx in (0.55, 0.78):
                sq = cv2.resize(minimap_gray, None, fx=fx, fy=fx, interpolation=cv2.INTER_AREA)
                sm = cv2.resize(mask, (sq.shape[1], sq.shape[0]), interpolation=cv2.INTER_NEAREST)
                kp_q, des_q = self._sift_query.detectAndCompute(sq, sm)
                if des_q is None or len(kp_q) < 6:
                    continue
                matches = self._bf.knnMatch(des_q, des_ref, k=2)
                good = [
                    m for pair in matches if len(pair) == 2 for m, n in [pair] if m.distance < 0.78 * n.distance
                ]
                if len(good) < 5:
                    continue
                src_pts = np.float32([kp_q[m.queryIdx].pt for m in good])
                dst_pts = np.float32([sub["kp_xy"][m.trainIdx] for m in good])
                sh, sw = sq.shape
                M, inlier_mask = cv2.estimateAffinePartial2D(
                    src_pts, dst_pts, method=cv2.RANSAC, ransacReprojThreshold=4.5, maxIters=2000
                )
                if M is None or inlier_mask is None:
                    continue
                inliers = int(inlier_mask.sum())
                if inliers < 5:
                    continue
                a, b, tx = float(M[0, 0]), float(M[0, 1]), float(M[0, 2])
                scale = math.hypot(a, b)
                if not (0.18 <= scale <= 1.35):
                    continue
                cx, cy = sw / 2.0, sh / 2.0
                mx = a * cx + b * cy + tx
                my = float(M[1, 0]) * cx + float(M[1, 1]) * cy + float(M[1, 2])
                if not (0 <= mx < w_ref and 0 <= my < h_ref):
                    continue
                conf = min(1.0, inliers / 16.0)
                return (
                    mid,
                    sub["realm_name"],
                    sub["cv_meta"],
                    sub["ref_bgr"],
                    mx,
                    my,
                    scale * fx,
                    inliers,
                    conf,
                )
        return None

    def _index_cache_path(self) -> Path:
        ver = self.cv_meta.get("map_version", "unknown")
        zoom = self.cv_meta.get("zoom", -2)
        return self.cache_dir / f"teyvat_z{zoom}_sift_{ver}.npz"

    def _load_or_build_global_index(self) -> None:
        """Precompute spatial-grid capped SIFT keypoints on the N2 map and cache on disk."""
        cache_path = self._index_cache_path()
        if cache_path.exists():
            data = np.load(str(cache_path))
            self._ref_kp_xy = data["kp_xy"]
            self._ref_des = data["des"]
            return

        h, w = self.ref_gray.shape
        step = 448
        margin = 32
        all_xy: list[np.ndarray] = []
        all_des: list[np.ndarray] = []
        max_kps = 1200 if self.p0_per_cv <= 2.0 else 550

        for cy0 in range(0, h, step):
            cy1 = min(h, cy0 + step)
            py0 = max(0, cy0 - margin)
            py1 = min(h, cy1 + margin)
            for cx0 in range(0, w, step):
                cx1 = min(w, cx0 + step)
                px0 = max(0, cx0 - margin)
                px1 = min(w, cx1 + margin)
                patch = self.ref_gray[py0:py1, px0:px1]
                # Skip uniform/blank ocean or padding regions
                if float(patch.std()) < 8.0:
                    continue
                kps, des = self._sift_global.detectAndCompute(patch, None)
                if des is None or len(kps) == 0:
                    continue
                # Keep ONLY keypoints inside the non-overlapping core cell [cx0,cx1) x [cy0,cy1)
                kept_idx = [
                    i
                    for i, kp in enumerate(kps)
                    if (cx0 <= kp.pt[0] + px0 < cx1) and (cy0 <= kp.pt[1] + py0 < cy1)
                ]
                if not kept_idx:
                    continue
                if len(kept_idx) > max_kps:
                    kept_idx.sort(key=lambda i: kps[i].response, reverse=True)
                    kept_idx = kept_idx[:max_kps]
                pts = np.array(
                    [[kps[i].pt[0] + px0, kps[i].pt[1] + py0] for i in kept_idx],
                    dtype=np.float32,
                )
                all_xy.append(pts)
                all_des.append(des[kept_idx].astype(np.float32))

        if all_xy:
            self._ref_kp_xy = np.vstack(all_xy)
            self._ref_des = np.vstack(all_des)
        else:
            self._ref_kp_xy = np.zeros((0, 2), dtype=np.float32)
            self._ref_des = np.zeros((0, 128), dtype=np.float32)

        cache_path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(str(cache_path), kp_xy=self._ref_kp_xy, des=self._ref_des)

    def reset_lock(self) -> None:
        self._last_cv_x = None
        self._last_cv_y = None
        self._missed_frames = 0
        self._vel_x = 0.0
        self._vel_y = 0.0

    def cv_to_p0_and_hoyo(self, cv_x: float, cv_y: float) -> tuple[float, float, float, float]:
        p0_x = self.p0_off_x + cv_x * self.p0_per_cv
        p0_y = self.p0_off_y + cv_y * self.p0_per_cv
        hoyo_x = p0_x - self.origin_x
        hoyo_y = p0_y - self.origin_y
        return p0_x, p0_y, hoyo_x, hoyo_y

    def _fit_similarity(
        self,
        src_pts: np.ndarray,
        dst_pts: np.ndarray,
        center_xy: tuple[float, float],
        max_rot_deg: float = 180.0,
    ) -> tuple[float, float, float, int, float] | None:
        """Fit similarity transform (scale + rotation + translation) and validate geometry."""
        if len(src_pts) < 4:
            return None
        M, inlier_mask = cv2.estimateAffinePartial2D(
            src_pts,
            dst_pts,
            method=cv2.RANSAC,
            ransacReprojThreshold=4.5,
            maxIters=2500,
            confidence=0.99,
        )
        if M is None or inlier_mask is None:
            return None
        inliers = int(inlier_mask.sum())
        if inliers < 5:
            return None

        a, b, tx = float(M[0, 0]), float(M[0, 1]), float(M[0, 2])
        scale = math.hypot(a, b)
        rot_deg = abs(math.degrees(math.atan2(b, a)))
        # Minimap-to-N2 scale is typically ~0.25..0.95 depending on zoom & minimap size
        if not (0.18 <= scale <= 1.35):
            return None
        if rot_deg > max_rot_deg and (360.0 - rot_deg) > max_rot_deg:
            return None

        cx, cy = center_xy
        mapped_x = a * cx + b * cy + tx
        mapped_y = float(M[1, 0]) * cx + float(M[1, 1]) * cy + float(M[1, 2])

        h_ref, w_ref = self.ref_gray.shape
        if not (0 <= mapped_x < w_ref and 0 <= mapped_y < h_ref):
            return None

        conf = min(1.0, inliers / 18.0)
        return mapped_x, mapped_y, scale, inliers, conf

    def _match_local_window(
        self, minimap_gray: np.ndarray, mask: np.ndarray, cx_guess: float, cy_guess: float
    ) -> tuple[float, float, float, int, float] | None:
        """Fast precomputed local SIFT slice (~8ms), with strict raw template fallback."""
        h_ref, w_ref = self.ref_gray.shape
        mh, mw = minimap_gray.shape

        # 1. Precomputed local SIFT slice (zero detectAndCompute on reference map)
        if len(self._ref_des) > 0:
            radius = 140.0 * self.scale_mul
            in_box = (np.abs(self._ref_kp_xy[:, 0] - cx_guess) <= radius) & (
                np.abs(self._ref_kp_xy[:, 1] - cy_guess) <= radius
            )
            loc_xy = self._ref_kp_xy[in_box]
            loc_des = self._ref_des[in_box]
            if len(loc_des) >= 8:
                for fx in (0.55, 0.78):
                    sq = cv2.resize(
                        minimap_gray, None, fx=fx, fy=fx, interpolation=cv2.INTER_AREA
                    )
                    sm = cv2.resize(
                        mask, (sq.shape[1], sq.shape[0]), interpolation=cv2.INTER_NEAREST
                    )
                    kp_q, des_q = self._sift_query.detectAndCompute(sq, sm)
                    if des_q is None or len(kp_q) < 6:
                        continue
                    matches = self._bf.knnMatch(des_q, loc_des, k=2)
                    good = [
                        m
                        for pair in matches
                        if len(pair) == 2
                        for m, n in [pair]
                        if m.distance < 0.78 * n.distance
                    ]
                    if len(good) < 5:
                        continue
                    src_pts = np.float32([kp_q[m.queryIdx].pt for m in good])
                    dst_pts = np.float32([loc_xy[m.trainIdx] for m in good])
                    sh, sw = sq.shape
                    fit = self._fit_similarity(
                        src_pts, dst_pts, (sw / 2.0, sh / 2.0), max_rot_deg=180.0
                    )
                    if fit is not None:
                        mx, my, rel_scale, inliers, conf = fit
                        return mx, my, rel_scale * fx, inliers, conf

        # 2. Strict template-match fallback for sparse terrain (open water/desert)
        t_rad = int(75 * self.scale_mul)
        tx0 = max(0, int(cx_guess) - t_rad)
        ty0 = max(0, int(cy_guess) - t_rad)
        tx1 = min(w_ref, int(cx_guess) + t_rad)
        ty1 = min(h_ref, int(cy_guess) + t_rad)
        in_x0, in_x1 = int(mw * 0.20), int(mw * 0.80)
        in_y0, in_y1 = int(mh * 0.20), int(mh * 0.80)
        inner_crop = minimap_gray[in_y0:in_y1, in_x0:in_x1]
        tpl_w = max(20, int(round((in_x1 - in_x0) * self._last_scale)))
        tpl_h = max(20, int(round((in_y1 - in_y0) * self._last_scale)))
        if (tx1 - tx0) > tpl_w + 8 and (ty1 - ty0) > tpl_h + 8:
            t_patch = self.ref_gray[ty0:ty1, tx0:tx1]
            tpl = cv2.resize(inner_crop, (tpl_w, tpl_h), interpolation=cv2.INTER_AREA)
            res = cv2.matchTemplate(t_patch, tpl, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(res)
            if np.isfinite(max_val) and max_val >= 0.72:
                ix, iy = max_loc
                dx_sub, dy_sub = 0.0, 0.0
                rh, rw = res.shape
                if 1 <= ix < rw - 1:
                    r_l, r_c, r_r = float(res[iy, ix - 1]), float(res[iy, ix]), float(res[iy, ix + 1])
                    denom_x = r_l - 2.0 * r_c + r_r
                    if abs(denom_x) > 1e-6:
                        dx_sub = max(-0.5, min(0.5, 0.5 * (r_l - r_r) / denom_x))
                if 1 <= iy < rh - 1:
                    r_u, r_c, r_d = float(res[iy - 1, ix]), float(res[iy, ix]), float(res[iy + 1, ix])
                    denom_y = r_u - 2.0 * r_c + r_d
                    if abs(denom_y) > 1e-6:
                        dy_sub = max(-0.5, min(0.5, 0.5 * (r_u - r_d) / denom_y))
                mx = float(tx0 + ix + dx_sub + tpl_w / 2.0)
                my = float(ty0 + iy + dy_sub + tpl_h / 2.0)
                return mx, my, float(self._last_scale), 8, float(min(1.0, float(max_val)))

        return None

    def _match_global(
        self, minimap_gray: np.ndarray, mask: np.ndarray
    ) -> tuple[float, float, float, int, float] | None:
        """Fast global FLANN SIFT matching across all of Teyvat at multiple query scales."""
        if len(self._ref_des) == 0:
            return None

        for fx in (0.55, 0.78):
            scaled_q = cv2.resize(minimap_gray, None, fx=fx, fy=fx, interpolation=cv2.INTER_AREA)
            scaled_mask = cv2.resize(
                mask, (scaled_q.shape[1], scaled_q.shape[0]), interpolation=cv2.INTER_NEAREST
            )

            kp_q, des_q = self._sift_query.detectAndCompute(scaled_q, scaled_mask)
            if des_q is None or len(kp_q) < 6:
                continue

            if self._use_flann:
                matches = self._flann.knnMatch(des_q.astype(np.float32), k=2)
            else:
                matches = self._bf.knnMatch(des_q, self._ref_des, k=2)
            good = [
                m
                for pair in matches
                if len(pair) == 2
                for m, n in [pair]
                if m.distance < 0.78 * n.distance
            ]
            if len(good) < 6:
                continue

            src_pts = np.float32([kp_q[m.queryIdx].pt for m in good])
            dst_pts = np.float32([self._ref_kp_xy[m.trainIdx] for m in good])
            sh, sw = scaled_q.shape
            fit = self._fit_similarity(src_pts, dst_pts, (sw / 2.0, sh / 2.0), max_rot_deg=180.0)
            if fit is not None:
                mx, my, rel_scale, inliers, conf = fit
                return mx, my, rel_scale * fx, inliers, conf

        return None

    def locate(self, minimap_bgr: np.ndarray, force_global: bool = False) -> LocalizationResult:
        """Estimate player position and facing angle from a single minimap BGR crop."""
        loading_state = classify_loading_frame(minimap_bgr)
        if loading_state is not None:
            p0x, p0y, hx, hy = (
                self.cv_to_p0_and_hoyo(self._last_cv_x, self._last_cv_y)
                if self._last_cv_x is not None and self._last_cv_y is not None
                else (self.origin_x, self.origin_y, 0.0, 0.0)
            )
            return LocalizationResult(
                found=False,
                state=loading_state,
                p0_x=p0x,
                p0_y=p0y,
                hoyo_x=hx,
                hoyo_y=hy,
                angle_deg=self._last_angle,
                confidence=0.0,
                scale=self._last_scale,
                inliers=0,
                map_id=self._active_map_id,
                realm_name=self._active_realm,
            )

        gray = cv2.cvtColor(minimap_bgr, cv2.COLOR_BGR2GRAY)
        mask = make_minimap_mask(minimap_bgr.shape[0])

        match: tuple[float, float, float, int, float] | None = None
        state = "TRACKING"

        if not force_global and self._active_map_id == 2 and self._last_cv_x is not None and self._last_cv_y is not None:
            match = self._match_local_window(gray, mask, self._last_cv_x, self._last_cv_y)

        if match is None:
            match = self._match_global(gray, mask)
            state = "LOCKED"

        if match is None:
            # Low-contrast terrain fallback using mild CLAHE contrast boost
            clahe_gray = self._clahe.apply(gray)
            if not force_global and self._active_map_id == 2 and self._last_cv_x is not None and self._last_cv_y is not None:
                match = self._match_local_window(clahe_gray, mask, self._last_cv_x, self._last_cv_y)
                state = "TRACKING"
            if match is None:
                match = self._match_global(clahe_gray, mask)
                state = "LOCKED"

        # If surface SIFT failed/dropped for >= 1.5s (or we are already inside a sub-realm), scan sub-realms
        now_mono = time.monotonic()
        if match is not None and int(match[3]) >= 5:
            self._surface_miss_since = None
            self._active_map_id = 2
            self._active_realm = "Teyvat"
        else:
            if self._surface_miss_since is None:
                self._surface_miss_since = now_mono
            if self._subrealms and (
                self._active_map_id != 2 or (now_mono - self._surface_miss_since) >= 1.5
            ):
                sub_hit = self._match_subrealm(gray, mask)
                if sub_hit is not None:
                    sub_mid, sub_name, sub_meta, sub_ref_bgr, scx, scy, sscale, sinl, sconf = sub_hit
                    self._active_map_id = sub_mid
                    self._active_realm = sub_name
                    self._missed_frames = 0
                    self._last_scale = sscale
                    angle = estimate_facing_angle(minimap_bgr)
                    self._last_angle = angle
                    sc = float(sub_meta.get("p0_per_cv_px", 2.0))
                    p0x = float(sub_meta.get("p0_offset_x", 0.0)) + scx * sc
                    p0y = float(sub_meta.get("p0_offset_y", 0.0)) + scy * sc
                    ox, oy = sub_meta.get("origin", [0.0, 0.0])
                    return LocalizationResult(
                        found=True,
                        state="SUBREALM",
                        p0_x=round(p0x, 2),
                        p0_y=round(p0y, 2),
                        hoyo_x=round(p0x - float(ox), 2),
                        hoyo_y=round(p0y - float(oy), 2),
                        angle_deg=float(angle),
                        confidence=round(float(sconf), 3),
                        scale=round(float(sscale), 3),
                        inliers=int(sinl),
                        map_id=int(sub_mid),
                        realm_name=str(sub_name),
                    )

        if match is None:
            self._missed_frames += 1
            if self._missed_frames >= 6:
                self.reset_lock()
            angle = estimate_facing_angle(minimap_bgr)
            self._last_angle = angle
            p0x, p0y, hx, hy = (
                self.cv_to_p0_and_hoyo(self._last_cv_x, self._last_cv_y)
                if self._last_cv_x is not None and self._last_cv_y is not None
                else (self.origin_x, self.origin_y, 0.0, 0.0)
            )
            return LocalizationResult(
                found=False,
                state="SEARCHING",
                p0_x=p0x,
                p0_y=p0y,
                hoyo_x=hx,
                hoyo_y=hy,
                angle_deg=angle,
                confidence=0.0,
                scale=self._last_scale,
                inliers=0,
                map_id=self._active_map_id,
                realm_name=self._active_realm,
            )

        cv_x, cv_y, scale, inliers, conf = match
        self._missed_frames = 0
        self._last_scale = scale

        prev_x, prev_y = self._last_cv_x, self._last_cv_y
        if self._last_cv_x is not None and self._last_cv_y is not None:
            jump = math.hypot(cv_x - self._last_cv_x, cv_y - self._last_cv_y)
            if jump > 45.0 * self.scale_mul:
                # Teleport or fast transition: snap immediately
                self._last_cv_x, self._last_cv_y = cv_x, cv_y
                self._vel_x, self._vel_y = 0.0, 0.0
                state = "LOCKED"
            else:
                # Velocity-adaptive smoothing: steady when idle, snappy when sprinting/gliding
                a = self.smoothing_alpha if jump >= (1.5 * self.scale_mul) else min(self.smoothing_alpha, 0.55)
                new_x = a * cv_x + (1.0 - a) * self._last_cv_x
                new_y = a * cv_y + (1.0 - a) * self._last_cv_y
                dx_step = new_x - self._last_cv_x
                dy_step = new_y - self._last_cv_y
                self._vel_x = 0.65 * dx_step + 0.35 * self._vel_x
                self._vel_y = 0.65 * dy_step + 0.35 * self._vel_y
                self._last_cv_x, self._last_cv_y = new_x, new_y
        else:
            self._last_cv_x, self._last_cv_y = cv_x, cv_y

        # Extract reference patch at matched location to cancel static rivers/water/roads
        mh, mw = minimap_bgr.shape[:2]
        half_cv_w = 0.5 * mw * self._last_scale
        half_cv_h = 0.5 * mh * self._last_scale
        h_ref, w_ref = self.ref_bgr.shape[:2]
        rx0 = int(round(self._last_cv_x - half_cv_w))
        ry0 = int(round(self._last_cv_y - half_cv_h))
        rx1 = int(round(self._last_cv_x + half_cv_w))
        ry1 = int(round(self._last_cv_y + half_cv_h))
        ref_patch: np.ndarray | None = None
        if 0 <= rx0 < rx1 <= w_ref and 0 <= ry0 < ry1 <= h_ref and (rx1 - rx0) >= 16:
            ref_patch = cv2.resize(
                self.ref_bgr[ry0:ry1, rx0:rx1], (mw, mh), interpolation=cv2.INTER_LINEAR
            )

        vis_angle, vis_conf = estimate_facing_angle_with_conf(minimap_bgr, ref_patch)
        speed = math.hypot(self._vel_x, self._vel_y) if prev_x is not None else 0.0

        if speed >= 0.45 * self.scale_mul:
            # Movement heading is rock-solid while running/gliding; fuse with visual cone
            move_angle = (math.degrees(math.atan2(self._vel_x, -self._vel_y)) + 360.0) % 360.0
            w_vis = 0.25 * vis_conf
            w_mov = 0.78
            fx = w_mov * math.sin(math.radians(move_angle)) + w_vis * math.sin(math.radians(vis_angle))
            fy = w_mov * math.cos(math.radians(move_angle)) + w_vis * math.cos(math.radians(vis_angle))
            target_angle = (math.degrees(math.atan2(fx, fy)) + 360.0) % 360.0
        elif vis_conf >= 0.35 or not self._has_angle:
            target_angle = vis_angle
        else:
            target_angle = self._last_angle

        if not self._has_angle or force_global:
            angle = round(target_angle, 1)
            self._has_angle = True
        else:
            # Fast circular EMA (0.80) + client 60fps interpolation
            a_ang = 0.80
            sx = a_ang * math.sin(math.radians(target_angle)) + (1.0 - a_ang) * math.sin(
                math.radians(self._last_angle)
            )
            cy = a_ang * math.cos(math.radians(target_angle)) + (1.0 - a_ang) * math.cos(
                math.radians(self._last_angle)
            )
            angle = round((math.degrees(math.atan2(sx, cy)) + 360.0) % 360.0, 1)
        self._last_angle = angle

        p0x, p0y, hx, hy = self.cv_to_p0_and_hoyo(self._last_cv_x, self._last_cv_y)
        return LocalizationResult(
            found=True,
            state=state,
            p0_x=round(float(p0x), 2),
            p0_y=round(float(p0y), 2),
            hoyo_x=round(float(hx), 2),
            hoyo_y=round(float(hy), 2),
            angle_deg=float(angle),
            confidence=round(float(conf), 3),
            scale=round(float(scale), 3),
            inliers=int(inliers),
        )
