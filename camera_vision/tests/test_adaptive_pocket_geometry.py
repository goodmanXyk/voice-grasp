"""Standalone validation for depth-derived tray pocket geometry.

This test deliberately does not call the production detector.  It validates
the proposed replacement for fixed 2x3 ratios: enclosed low-depth components
are used as the six pocket regions, while a high-depth foreground patch marks
an occupied pocket.
"""

from __future__ import annotations

import cv2
import numpy as np


def adaptive_cells_from_depth(depth_mm: np.ndarray, tray_quad: np.ndarray) -> list[dict[str, float]]:
    """Prototype: use coarse cells only as seeds, then fit each cavity to low depth."""
    h, w = depth_mm.shape
    target = np.asarray([[0, 0], [300, 0], [300, 200], [0, 200]], dtype=np.float32)
    warped = cv2.warpPerspective(
        depth_mm.astype(np.float32),
        cv2.getPerspectiveTransform(np.asarray(tray_quad, dtype=np.float32), target),
        (300, 200), flags=cv2.INTER_NEAREST,
    )
    result: list[dict[str, float]] = []
    xb, yb = [0.03, 0.34, 0.66, 0.97], [0.06, 0.54, 0.94]
    for row in range(2):
        for col in range(3):
            x0, x1 = int(xb[col] * 300), int(xb[col + 1] * 300)
            y0, y1 = int(yb[row] * 200), int(yb[row + 1] * 200)
            # Leave the divider/rim out of both the cavity fit and occupancy.
            ix0, ix1 = x0 + 8, x1 - 8
            iy0, iy1 = y0 + 8, y1 - 8
            tile = warped[iy0:iy1, ix0:ix1]
            valid = tile > 0
            values = tile[valid]
            if len(values) < 100:
                raise AssertionError("insufficient depth in pocket seed")
            low_cut = float(np.percentile(values, 63.0))
            low = (tile >= low_cut) & valid
            low = cv2.morphologyEx(low.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
            low = cv2.morphologyEx(low, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
            count, labels, stats, centers = cv2.connectedComponentsWithStats(low, 8)
            choices = [(int(stats[i, cv2.CC_STAT_AREA]), i) for i in range(1, count) if stats[i, cv2.CC_STAT_AREA] >= 30]
            if not choices:
                raise AssertionError("no low-depth cavity component")
            _area, idx = max(choices)
            cx, cy = centers[idx]
            # Back-project the fitted low-depth centroid into the original frame.
            inv = cv2.getPerspectiveTransform(target, np.asarray(tray_quad, dtype=np.float32))
            point = cv2.perspectiveTransform(np.asarray([[[ix0 + cx, iy0 + cy]]], np.float32), inv)[0, 0]
            component_values = tile[labels == idx]
            cavity_depth = float(np.median(component_values))
            foreground = (tile <= cavity_depth - 5.0) & valid
            foreground = cv2.morphologyEx(foreground.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
            fcount, flabels, fstats, _ = cv2.connectedComponentsWithStats(foreground, 8)
            farea = max((int(fstats[i, cv2.CC_STAT_AREA]) for i in range(1, fcount)), default=0)
            result.append({"x": float(point[0]), "y": float(point[1]), "cavity_depth": cavity_depth, "foreground_area": float(farea)})
    return result


def low_pointcloud_peaks(depth_mm: np.ndarray, tray_quad: np.ndarray) -> list[tuple[float, float, float]]:
    """Return six deepest local regions after rectification (test-only)."""
    target = np.asarray([[0, 0], [300, 0], [300, 200], [0, 200]], dtype=np.float32)
    warped = cv2.warpPerspective(
        depth_mm.astype(np.float32),
        cv2.getPerspectiveTransform(np.asarray(tray_quad, dtype=np.float32), target),
        (300, 200), flags=cv2.INTER_NEAREST,
    )
    valid = warped > 0
    smooth = cv2.GaussianBlur(np.nan_to_num(warped, nan=0), (9, 9), 0)
    region = np.zeros_like(valid, dtype=np.uint8)
    region[15:185, 15:285] = 1
    threshold = float(np.percentile(smooth[valid & (region > 0)], 65.0))
    local_max = cv2.dilate(smooth, np.ones((25, 25), np.uint8))
    ys, xs = np.where(valid & (region > 0) & (smooth >= local_max - 0.05) & (smooth >= threshold))
    candidates = sorted([(float(smooth[y, x]), float(x), float(y)) for x, y in zip(xs, ys)], reverse=True)
    selected: list[tuple[float, float, float]] = []
    for item in candidates:
        if all((item[1] - old[1]) ** 2 + (item[2] - old[2]) ** 2 >= 28.0 ** 2 for old in selected):
            selected.append(item)
        if len(selected) == 6:
            break
    if len(selected) != 6:
        raise AssertionError(f"expected six low-depth peaks, got {len(selected)}")
    return selected


def adaptive_grid_boundaries(depth_mm: np.ndarray, tray_quad: np.ndarray) -> tuple[list[int], list[int]]:
    """Estimate divider coordinates from depth gradients (test-only)."""
    target = np.asarray([[0, 0], [300, 0], [300, 200], [0, 200]], dtype=np.float32)
    warped = cv2.warpPerspective(
        depth_mm.astype(np.float32),
        cv2.getPerspectiveTransform(np.asarray(tray_quad, dtype=np.float32), target),
        (300, 200), flags=cv2.INTER_NEAREST,
    )
    valid = warped > 0
    fill = warped.copy()
    fill[~valid] = np.nanmedian(warped[valid])
    smooth = cv2.GaussianBlur(fill, (7, 7), 0)
    gx = np.abs(cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3))
    gy = np.abs(cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3))
    px = np.mean(gx[18:182], axis=0)
    py = np.mean(gy[:, 18:282], axis=1)

    def peaks(profile: np.ndarray, seeds: list[float], radius: int) -> list[int]:
        out: list[int] = []
        for seed in seeds:
            center = int(round(seed * len(profile)))
            lo, hi = max(3, center - radius), min(len(profile) - 3, center + radius)
            # Suppress isolated point-cloud speckles before selecting the local
            # divider maximum in this broad neighbourhood.
            window = cv2.GaussianBlur(profile.astype(np.float32).reshape(1, -1), (1, 9), 0).reshape(-1)
            out.append(int(lo + np.argmax(window[lo:hi + 1])))
        return out

    return peaks(px, [0.05, 0.34, 0.66, 0.95], 28), peaks(py, [0.08, 0.54, 0.96], 24)


def depth_bimodality_metrics(values_mm: np.ndarray) -> dict[str, float]:
    """Measure a closer foreground cluster against a cavity-depth cluster."""
    values = np.asarray(values_mm, dtype=np.float32)
    values = values[np.isfinite(values)]
    if len(values) < 20:
        return {"foreground_fraction": 0.0, "cluster_gap_mm": 0.0}
    # Otsu works on the 1-D depth histogram and does not assume a fixed camera
    # distance.  The smaller-depth side is the candidate object cluster.
    scaled = np.clip(values - values.min(), 0, 255).astype(np.uint8)
    threshold, _ = cv2.threshold(scaled.reshape(-1, 1), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    split = float(values.min() + threshold)
    foreground = values <= split
    if not foreground.any() or foreground.all():
        return {"foreground_fraction": 0.0, "cluster_gap_mm": 0.0}
    return {
        "foreground_fraction": float(np.mean(foreground)),
        "cluster_gap_mm": float(np.mean(values[~foreground]) - np.mean(values[foreground])),
    }


def foreground_component_metrics(tile_mm: np.ndarray) -> dict[str, float]:
    """Add connectivity and border-contact checks to the Otsu split."""
    tile = np.asarray(tile_mm, dtype=np.float32)
    valid = np.isfinite(tile) & (tile > 0)
    vals = tile[valid]
    if len(vals) < 20:
        return {"area": 0.0, "fraction": 0.0, "border": 1.0, "gap_mm": 0.0}
    scaled = np.clip(vals - vals.min(), 0, 255).astype(np.uint8)
    threshold, _ = cv2.threshold(scaled.reshape(-1, 1), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    split = float(vals.min() + threshold)
    core = np.zeros_like(valid, dtype=np.uint8)
    core[6:-6, 6:-6] = 1
    mask = (valid & (core > 0) & (tile <= split)).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    if count <= 1:
        return {"area": 0.0, "fraction": 0.0, "border": 1.0, "gap_mm": 0.0}
    idx = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    area = float(stats[idx, cv2.CC_STAT_AREA])
    x, y, w, h = (int(v) for v in stats[idx, :4])
    foreground = labels == idx
    gap = float(np.mean(tile[valid & ~foreground]) - np.mean(tile[foreground])) if np.any(valid & ~foreground) else 0.0
    return {
        "area": area,
        "fraction": area / max(float(np.count_nonzero(valid)), 1.0),
        "border": float(x <= 0 or y <= 0 or x + w >= tile.shape[1] or y + h >= tile.shape[0]),
        "gap_mm": gap,
    }


def scalar_depth_clusters(tile_mm: np.ndarray) -> dict[str, float]:
    """Diagnostic two-mode depth split for one pocket seed."""
    tile = np.asarray(tile_mm, dtype=np.float32)
    values = tile[np.isfinite(tile) & (tile > 0)]
    if len(values) < 30:
        return {"foreground_fraction": 0.0, "gap_mm": 0.0}
    samples = values.reshape(-1, 1).astype(np.float32)
    _compactness, labels, centers = cv2.kmeans(
        samples, 2, None,
        (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 50, 0.05),
        10, cv2.KMEANS_PP_CENTERS,
    )
    order = np.argsort(centers.reshape(-1))
    low_label, high_label = int(order[0]), int(order[1])
    low_fraction = float(np.mean(labels.reshape(-1) == low_label))
    gap = float(centers[high_label, 0] - centers[low_label, 0])
    return {"foreground_fraction": low_fraction, "gap_mm": gap}


def extract_low_pockets(depth_mm: np.ndarray, tray_quad: np.ndarray) -> list[dict[str, float]]:
    """Find enclosed recessed regions inside an intentionally loose tray quad."""
    h, w = depth_mm.shape
    candidate_mask = np.zeros((h, w), dtype=np.uint8)
    cv2.fillConvexPoly(candidate_mask, np.rint(tray_quad).astype(np.int32), 1)

    # First recover the compact tray support from the repeated high surface.
    # This is the important step that removes the table included by a loose
    # outer candidate; no fixed x/y pocket ratios are used.
    inside = depth_mm[candidate_mask.astype(bool)]
    rim_reference = float(np.percentile(inside, 22.0))
    high = (candidate_mask > 0) & (depth_mm <= rim_reference + 3.0)
    contours, _ = cv2.findContours(high.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        raise AssertionError("high tray support was not found")
    support = np.zeros((h, w), dtype=np.uint8)
    cv2.fillConvexPoly(support, cv2.convexHull(max(contours, key=cv2.contourArea)), 1)
    support = cv2.erode(support, np.ones((9, 9), np.uint8), iterations=1)

    low = (support > 0) & (depth_mm >= rim_reference + 7.0)
    low = cv2.morphologyEx(low.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    low = cv2.morphologyEx(low, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))

    count, labels, stats, centers = cv2.connectedComponentsWithStats(low, 8)
    candidates: list[dict[str, float]] = []
    for i in range(1, count):
        x, y, ww, hh, area = (int(v) for v in stats[i])
        # Table/background leakage touches the loose candidate boundary; a
        # true pocket is an enclosed component with a compact footprint.
        if x <= 1 or y <= 1 or x + ww >= w - 1 or y + hh >= h - 1:
            continue
        if area < 500:
            continue
        candidates.append({"x": float(centers[i][0]), "y": float(centers[i][1]), "area": float(area)})
    if len(candidates) != 6:
        raise AssertionError(f"expected six enclosed pockets, got {len(candidates)}")
    origin = np.asarray(tray_quad[0], dtype=np.float64)
    long_axis = np.asarray(tray_quad[1], dtype=np.float64) - origin
    short_axis = np.asarray(tray_quad[3], dtype=np.float64) - origin
    long_axis /= max(float(np.linalg.norm(long_axis)), 1e-9)
    short_axis /= max(float(np.linalg.norm(short_axis)), 1e-9)
    for item in candidates:
        point = np.asarray([item["x"], item["y"]])
        item["u"] = float((point - origin) @ long_axis)
        item["v"] = float((point - origin) @ short_axis)
    candidates.sort(key=lambda p: p["v"])
    top = sorted(candidates[:3], key=lambda p: p["u"])
    bottom = sorted(candidates[3:], key=lambda p: p["u"])
    candidates = top + bottom
    return candidates


def synthetic_rotated_tray(occupied_last: bool = False) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Create a tilted tray with an oversized candidate rectangle."""
    h, w = 520, 760
    depth = np.full((h, w), 700.0, dtype=np.float32)  # table/background
    tray = np.asarray([[245, 150], [575, 95], [625, 350], [295, 405]], dtype=np.float32)
    cv2.fillConvexPoly(depth, np.rint(tray).astype(np.int32), 680.0)  # high tray rim

    # Bilinear 2x3 pocket layout.  These are only scene-generation points;
    # extraction below never uses fixed ratios or expected centres.
    tl, tr, br, bl = tray
    xs, ys = (0.10, 0.37, 0.63, 0.90), (0.16, 0.51, 0.86)
    for row in range(2):
        for col in range(3):
            def bilinear(a: float, b: float) -> np.ndarray:
                top = tl * (1 - a) + tr * a
                bottom = bl * (1 - a) + br * a
                return top * (1 - b) + bottom * b

            poly = np.asarray([
                bilinear(xs[col], ys[row]), bilinear(xs[col + 1], ys[row]),
                bilinear(xs[col + 1], ys[row + 1]), bilinear(xs[col], ys[row + 1]),
            ])
            center = poly.mean(axis=0)
            poly = center + (poly - center) * 0.78
            cv2.fillConvexPoly(depth, np.rint(poly).astype(np.int32), 695.0)
            if occupied_last and row == 1 and col == 2:
                # A battery-like object occupies only part of the sixth pocket.
                center = np.mean(poly, axis=0)
                edge = poly[1] - poly[0]
                normal = poly[3] - poly[0]
                obj = np.asarray([
                    center - edge * 0.22 - normal * 0.10,
                    center + edge * 0.28 - normal * 0.10,
                    center + edge * 0.28 + normal * 0.24,
                    center - edge * 0.22 + normal * 0.24,
                ])
                cv2.fillConvexPoly(depth, np.rint(obj).astype(np.int32), 684.0)

    # Deliberately loose and shifted candidate, modelling the current failure
    # mode where the outer point-cloud component expands beyond the tray lip.
    loose = np.asarray([[220, 125], [610, 65], [660, 375], [270, 430]], dtype=np.float32)
    return depth, tray, loose


def test_low_depth_components_survive_loose_rotated_outer_quad() -> None:
    depth, _tray, loose = synthetic_rotated_tray(False)
    pockets = extract_low_pockets(depth, loose)
    assert len(pockets) == 6
    assert pockets[0]["u"] < pockets[1]["u"] < pockets[2]["u"]
    assert pockets[3]["u"] < pockets[4]["u"] < pockets[5]["u"]
    assert pockets[0]["v"] < pockets[3]["v"]


def test_low_depth_component_remains_when_partial_object_occupies_pocket() -> None:
    depth, _tray, loose = synthetic_rotated_tray(True)
    pockets = extract_low_pockets(depth, loose)
    assert len(pockets) == 6
    # The sixth recessed component remains discoverable even though a battery
    # removes part of its low-depth pixels; occupancy is a second-stage test.
    assert pockets[-1]["x"] > pockets[-2]["x"]
