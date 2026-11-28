from __future__ import annotations

from collections import defaultdict, deque
import math
import time
import numpy as np
from scipy.spatial import Voronoi

from .noise import fbm_2d
from .schemas import (
    ForestCluster,
    MapEdge,
    MapGraph,
    MountainPeak,
    Nation,
    Province,
    TerrainType,
)

# Neutral classical naming pools (no real-world spoiler IDs; pure fictional regional flavor)
NATION_PRESETS = [
    {"short": "景", "name": "景朝", "archetype": "中原农商大国", "tier": "strong", "color": "#d8b468"},
    {"short": "渊", "name": "大渊", "archetype": "北境陆权强国", "tier": "strong", "color": "#9ca89e"},
    {"short": "岐", "name": "西岐", "archetype": "山地军国", "tier": "medium", "color": "#c98b6b"},
    {"short": "泽", "name": "南泽", "archetype": "水乡林泽之国", "tier": "medium", "color": "#8fad7f"},
    {"short": "澜", "name": "东澜", "archetype": "沿海商贸半岛", "tier": "medium", "color": "#7ea8a2"},
    {"short": "蓬", "name": "蓬国", "archetype": "东海海权岛国", "tier": "medium", "color": "#d69a88"},
    {"short": "岚", "name": "岚国", "archetype": "夹缝缓冲小国", "tier": "weak", "color": "#b2a4be"},
    {"short": "朔", "name": "朔国", "archetype": "边陲游牧小邦", "tier": "weak", "color": "#bfa982"},
]

SEA_NAMES = ["沧澜海", "珊瑚海", "碧溟海", "东渊海", "望涛海"]

PROVINCE_PREFIXES = [
    "玄铁", "断龙", "天京", "洛津", "西岐", "铁门", "云梦", "南溟",
    "沧海", "听涛", "蓬莱", "逐浪", "岚关", "望海", "青丘", "寒湖",
    "松涛", "观澜", "丹松", "闻雪", "揽霞", "眠鹤", "凌星", "紫石",
    "雁回", "霜原", "长风", "白沙", "赤壁", "碧湾", "飞羽", "霜林",
    "玉门", "龙首", "鹤鸣", "秋水", "落霞", "风陵", "古渡", "青岩",
    "苍梧", "临川", "明月", "清江", "北望", "东临", "云台", "星港",
]

SEA_ZONE_NAMES = [
    "北渊海域", "沧澜海峡", "望海航道", "东岸浅海", "南溟外海",
    "珊瑚海湾", "逐浪海峡", "外海深洋", "半岛近海", "南岸航道",
    "岛链水道", "北湾近海", "东溟海域", "迷雾浅滩",
]


def _clip_polygon_bbox(poly: list[tuple[float, float]], w: float, h: float) -> list[tuple[float, float]]:
    """Sutherland-Hodgman clip of a 2D polygon against [0, w] x [0, h]."""
    def clip_edge(pts: list[tuple[float, float]], inside, intersect):
        if not pts:
            return []
        out: list[tuple[float, float]] = []
        prev = pts[-1]
        prev_in = inside(prev)
        for curr in pts:
            curr_in = inside(curr)
            if curr_in:
                if not prev_in:
                    out.append(intersect(prev, curr))
                out.append(curr)
            elif prev_in:
                out.append(intersect(prev, curr))
            prev, prev_in = curr, curr_in
        return out

    def lerp_x(a, b, x_val):
        dx = b[0] - a[0]
        t = (x_val - a[0]) / dx if abs(dx) > 1e-9 else 0.0
        return (x_val, a[1] + t * (b[1] - a[1]))

    def lerp_y(a, b, y_val):
        dy = b[1] - a[1]
        t = (y_val - a[1]) / dy if abs(dy) > 1e-9 else 0.0
        return (a[0] + t * (b[0] - a[0]), y_val)

    pts = poly
    pts = clip_edge(pts, lambda p: p[0] >= 0.0, lambda a, b: lerp_x(a, b, 0.0))
    pts = clip_edge(pts, lambda p: p[0] <= w, lambda a, b: lerp_x(a, b, w))
    pts = clip_edge(pts, lambda p: p[1] >= 0.0, lambda a, b: lerp_y(a, b, 0.0))
    pts = clip_edge(pts, lambda p: p[1] <= h, lambda a, b: lerp_y(a, b, h))
    return pts


def _bounded_voronoi(points: np.ndarray, w: float, h: float) -> tuple[list[list[tuple[float, float]]], list[set[int]]]:
    """Compute bounded Voronoi polygons and cell adjacency using mirrored ghost points."""
    n = len(points)
    # Mirror points across all 4 boundaries so every original point has a finite closed Voronoi cell
    left = np.column_stack([-points[:, 0], points[:, 1]])
    right = np.column_stack([2.0 * w - points[:, 0], points[:, 1]])
    top = np.column_stack([points[:, 0], -points[:, 1]])
    bottom = np.column_stack([points[:, 0], 2.0 * h - points[:, 1]])
    all_pts = np.vstack([points, left, right, top, bottom])

    vor = Voronoi(all_pts)
    polygons: list[list[tuple[float, float]]] = []
    for i in range(n):
        reg_idx = vor.point_region[i]
        verts = vor.regions[reg_idx]
        raw_poly = [(float(vor.vertices[v][0]), float(vor.vertices[v][1])) for v in verts if v >= 0]
        clipped = _clip_polygon_bbox(raw_poly, w, h)
        # Ensure consistent counter-clockwise winding
        area2 = 0.0
        for j in range(len(clipped)):
            x1, y1 = clipped[j]
            x2, y2 = clipped[(j + 1) % len(clipped)]
            area2 += x1 * y2 - x2 * y1
        if area2 < 0:
            clipped.reverse()
        polygons.append(clipped)

    adj: list[set[int]] = [set() for _ in range(n)]
    for p1, p2 in vor.ridge_points:
        if p1 < n and p2 < n:
            adj[p1].add(int(p2))
            adj[p2].add(int(p1))

    return polygons, adj


def _poly_centroid(poly: list[tuple[float, float]]) -> tuple[float, float]:
    if not poly:
        return (0.0, 0.0)
    xs = sum(p[0] for p in poly) / len(poly)
    ys = sum(p[1] for p in poly) / len(poly)
    return (xs, ys)


def _extract_merged_rings(cell_indices: list[int], polygons: list[list[tuple[float, float]]]) -> list[list[list[float]]]:
    """Union a cluster of Voronoi cells into clean outer boundary polygon rings."""
    def qpt(p: tuple[float, float]) -> tuple[int, int]:
        return (int(round(p[0] * 2.0)), int(round(p[1] * 2.0)))

    directed_counts: dict[tuple[tuple[int, int], tuple[int, int]], int] = defaultdict(int)
    for cid in cell_indices:
        poly = polygons[cid]
        m = len(poly)
        if m < 3:
            continue
        for i in range(m):
            a = qpt(poly[i])
            b = qpt(poly[(i + 1) % m])
            if a == b:
                continue
            if directed_counts.get((b, a), 0) > 0:
                directed_counts[(b, a)] -= 1
                if directed_counts[(b, a)] == 0:
                    del directed_counts[(b, a)]
            else:
                directed_counts[(a, b)] += 1

    # Build adjacency of boundary edges
    out_edges: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    for (a, b), cnt in directed_counts.items():
        for _ in range(cnt):
            out_edges[a].append(b)

    rings: list[list[list[float]]] = []
    visited_edges: set[tuple[tuple[int, int], tuple[int, int]]] = set()

    for start_a, targets in list(out_edges.items()):
        for next_b in targets:
            if (start_a, next_b) in visited_edges:
                continue
            ring_pts: list[tuple[int, int]] = [start_a]
            curr_a, curr_b = start_a, next_b
            guard = 0
            while guard < 10000:
                guard += 1
                visited_edges.add((curr_a, curr_b))
                ring_pts.append(curr_b)
                if curr_b == start_a:
                    break
                candidates = [nb for nb in out_edges.get(curr_b, []) if (curr_b, nb) not in visited_edges]
                if not candidates:
                    break
                curr_a, curr_b = curr_b, candidates[0]

            if len(ring_pts) >= 4:
                rings.append([[round(p[0] / 2.0, 1), round(p[1] / 2.0, 1)] for p in ring_pts[:-1]])

    # Sort rings largest first
    rings.sort(key=len, reverse=True)
    return rings


def _build_elevation_field(
    cx: np.ndarray,
    cy: np.ndarray,
    w: float,
    h: float,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    """Guided 2D elevation & moisture fields guaranteeing mainland + sea + main island + stepping stones."""
    nx = cx / w
    ny = cy / h

    noise = fbm_2d(nx, ny, rng, octaves=4, base_freq=4, persistence=0.52)
    detail = fbm_2d(nx, ny, rng, octaves=3, base_freq=9, persistence=0.45)

    # 1. Mainland envelope on left ~60% with organic coastline
    peninsula_y = float(rng.uniform(0.32, 0.56))
    mainland = np.clip((0.58 - nx) * 2.1, -0.9, 0.68)
    # Eastern peninsula jutting toward the strait
    peninsula = 0.48 * np.exp(-(((nx - 0.56) / 0.12) ** 2 + ((ny - peninsula_y) / 0.14) ** 2))
    # Southern cape
    south_cape = 0.36 * np.exp(-(((nx - 0.50) / 0.16) ** 2 + ((ny - 0.78) / 0.14) ** 2))
    # Carve southern sea margin
    south_sea = -0.55 * np.clip((ny - 0.85) / 0.15, 0.0, 1.0) * np.clip((nx - 0.12) / 0.25, 0.0, 1.0)
    # Carve northern sea bay on upper-middle coast
    north_bay = -0.45 * np.exp(-(((nx - 0.58) / 0.12) ** 2 + ((ny - 0.16) / 0.14) ** 2))

    # 2. Marginal sea strait channel around x ~ 0.68
    strait_carve = -0.72 * np.exp(-(((nx - 0.70) / 0.095) ** 2))

    # 3. Stepping-stone strategic islands in the strait (guaranteed above sea_level)
    step_y = float(rng.uniform(0.42, 0.68))
    step_x = float(rng.uniform(0.65, 0.72))
    stepping_island = 1.06 * np.exp(-(((nx - step_x) / 0.046) ** 2 + ((ny - step_y) / 0.068) ** 2))

    # 4. Eastern Main Island (maritime power) + satellite island
    island_y = float(rng.uniform(0.38, 0.58))
    island_x = float(rng.uniform(0.84, 0.88))
    main_island = 1.05 * np.exp(-(((nx - island_x) / 0.092) ** 2 + ((ny - island_y) / 0.22) ** 2))
    sat_y = island_y + (0.26 if island_y < 0.5 else -0.26)
    sat_island = 0.78 * np.exp(-(((nx - (island_x + 0.03)) / 0.042) ** 2 + ((ny - sat_y) / 0.065) ** 2))

    # 5. Strategic mountain ridges (northwest highland & southwest mountain ring)
    nw_ridge = 0.42 * np.exp(-(((nx - 0.20) / 0.16) ** 2 + ((ny - 0.18) / 0.12) ** 2))
    sw_ridge = 0.46 * np.exp(-(((nx - 0.16) / 0.14) ** 2 + ((ny - 0.66) / 0.13) ** 2))
    island_ridge = 0.26 * np.exp(-(((nx - island_x) / 0.04) ** 2 + ((ny - island_y) / 0.08) ** 2))

    # Edge ocean fade on far right & bottom
    far_right_ocean = -0.65 * np.clip((nx - 0.93) / 0.07, 0.0, 1.0)

    land_base = np.maximum.reduce([
        mainland + peninsula + south_cape + south_sea + north_bay + strait_carve,
        stepping_island - 0.36,
        main_island - 0.42,
        sat_island - 0.40,
    ])
    elevation = land_base + 0.34 * noise + 0.10 * detail + nw_ridge + sw_ridge + island_ridge + far_right_ocean

    moisture = 0.5 + 0.42 * fbm_2d(nx, ny, rng, octaves=3, base_freq=3, persistence=0.55)
    # South is generally lusher/wetter
    moisture = np.clip(moisture + 0.18 * (ny - 0.4), 0.0, 1.0)
    return elevation, moisture


def _cluster_cells(
    target_cells: list[int],
    num_clusters: int,
    coords: np.ndarray,
    adj: list[set[int]],
    elevations: np.ndarray,
    rng: np.random.Generator,
) -> dict[int, list[int]]:
    """Farthest-point seeding + terrain-aware flood fill to create balanced organic provinces."""
    if not target_cells:
        return {}
    num_clusters = max(1, min(num_clusters, len(target_cells)))
    target_set = set(target_cells)

    # Farthest-point sampling for even spacing
    seeds = [int(rng.choice(target_cells))]
    seed_coords = [coords[seeds[0]]]
    for _ in range(1, num_clusters):
        best_c = None
        best_dist = -1.0
        for cid in target_cells:
            if cid in seeds:
                continue
            p = coords[cid]
            d = min(float((p[0] - s[0]) ** 2 + (p[1] - s[1]) ** 2) for s in seed_coords)
            if d > best_dist:
                best_dist = d
                best_c = cid
        if best_c is None:
            break
        seeds.append(best_c)
        seed_coords.append(coords[best_c])

    owner: dict[int, int] = {}
    # Multi-source priority queue (simple sorted bucket via heapq)
    import heapq
    pq: list[tuple[float, int, int]] = []
    for idx, s in enumerate(seeds):
        owner[s] = idx
        heapq.heappush(pq, (0.0, idx, s))

    while pq:
        dist, cluster_id, curr = heapq.heappop(pq)
        for nb in adj[curr]:
            if nb not in target_set or nb in owner:
                continue
            step = float(math.hypot(coords[nb][0] - coords[curr][0], coords[nb][1] - coords[curr][1]))
            # Discourage crossing sharp elevation jumps so borders follow ridges
            elev_pen = abs(float(elevations[nb] - elevations[curr])) * 45.0
            owner[nb] = cluster_id
            heapq.heappush(pq, (dist + step + elev_pen, cluster_id, nb))

    # Catch any disconnected islands inside target_cells
    for cid in target_cells:
        if cid not in owner:
            p = coords[cid]
            nearest = min(range(len(seeds)), key=lambda i: float((p[0] - seed_coords[i][0]) ** 2 + (p[1] - seed_coords[i][1]) ** 2))
            owner[cid] = nearest

    clusters: dict[int, list[int]] = defaultdict(list)
    for cid, cl in owner.items():
        clusters[cl].append(cid)
    return dict(clusters)


def _trace_rivers(
    land_cells: list[int],
    is_land: np.ndarray,
    elevations: np.ndarray,
    coords: np.ndarray,
    adj: list[set[int]],
    w: float,
    rng: np.random.Generator,
    count: int = 4,
) -> tuple[list[list[list[float]]], set[int]]:
    """Trace realistic downhill rivers from high inland cells to the sea."""
    high_candidates = [c for c in land_cells if elevations[c] > 0.42 and coords[c][0] < w * 0.52]
    high_candidates.sort(key=lambda c: float(elevations[c]), reverse=True)

    rivers: list[list[list[float]]] = []
    river_cells: set[int] = set()
    chosen_starts: list[int] = []

    for cand in high_candidates:
        if len(rivers) >= count:
            break
        if any(math.hypot(coords[cand][0] - coords[s][0], coords[cand][1] - coords[s][1]) < 190.0 for s in chosen_starts):
            continue
        path = [cand]
        visited = {cand}
        curr = cand
        reached_water = False
        for _ in range(40):
            nbs = [nb for nb in adj[curr] if nb not in visited]
            if not nbs:
                break
            water_nbs = [nb for nb in nbs if not is_land[nb]]
            if water_nbs:
                path.append(water_nbs[0])
                reached_water = True
                break
            # Prefer lower elevation and slight eastward flow toward the sea
            next_c = min(nbs, key=lambda nb: float(elevations[nb]) - 0.04 * (coords[nb][0] - coords[curr][0]) / 100.0)
            if elevations[next_c] > elevations[curr] + 0.08:
                break
            path.append(next_c)
            visited.add(next_c)
            curr = next_c

        if reached_water and len(path) >= 5:
            chosen_starts.append(cand)
            rivers.append([[round(float(coords[c][0]), 1), round(float(coords[c][1]), 1)] for c in path])
            for c in path:
                if is_land[c]:
                    river_cells.add(c)
    return rivers, river_cells


def generate_map(seed: int | None = None, nation_count: int = 7, width: int = 1600, height: int = 960) -> MapGraph:
    """Generate a guided procedural 2D regional strategy map (continent + sea + islands) with connectivity check."""
    t0 = time.perf_counter()
    base_seed = int(seed) if seed is not None else int(np.random.default_rng().integers(10000, 999999))

    for attempt in range(5):
        actual_seed = base_seed + attempt * 7919
        result = _generate_single_attempt(actual_seed, nation_count, width, height)
        if result is not None:
            result.generation_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            return result

    # Fallback (should virtually never hit)
    result = _generate_single_attempt(base_seed, nation_count, width, height, strict=False)
    assert result is not None
    result.generation_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    return result


def _generate_single_attempt(
    seed: int,
    nation_count: int,
    width: int,
    height: int,
    strict: bool = True,
) -> MapGraph | None:
    rng = np.random.default_rng(seed)

    # 1. Stratified jittered grid (~780 cells) + 2 Lloyd relaxations for organic Voronoi mesh
    cols, rows = 32, 20
    xs = (np.arange(cols) + 0.5) * (width / cols)
    ys = (np.arange(rows) + 0.5) * (height / rows)
    gx, gy = np.meshgrid(xs, ys)
    pts = np.column_stack([gx.ravel(), gy.ravel()])
    pts[:, 0] += rng.uniform(-width / cols * 0.38, width / cols * 0.38, size=len(pts))
    pts[:, 1] += rng.uniform(-height / rows * 0.38, height / rows * 0.38, size=len(pts))
    pts[:, 0] = np.clip(pts[:, 0], 10.0, width - 10.0)
    pts[:, 1] = np.clip(pts[:, 1], 10.0, height - 10.0)

    polygons, adj = _bounded_voronoi(pts, float(width), float(height))
    for _ in range(2):
        new_pts = np.array([_poly_centroid(p) for p in polygons], dtype=np.float64)
        new_pts[:, 0] = np.clip(new_pts[:, 0], 8.0, width - 8.0)
        new_pts[:, 1] = np.clip(new_pts[:, 1], 8.0, height - 8.0)
        polygons, adj = _bounded_voronoi(new_pts, float(width), float(height))
        pts = new_pts

    # 2. Guided elevation & moisture fields
    elevations, moistures = _build_elevation_field(pts[:, 0], pts[:, 1], float(width), float(height), rng)
    sea_level = 0.04
    is_land = elevations >= sea_level

    # 3. Connected land components (Mainland, Main Island, Stepping-stone Islands)
    land_components: list[list[int]] = []
    seen: set[int] = set()
    for cid in range(len(pts)):
        if not is_land[cid] or cid in seen:
            continue
        comp: list[int] = []
        q = deque([cid])
        seen.add(cid)
        while q:
            u = q.popleft()
            comp.append(u)
            for nb in adj[u]:
                if is_land[nb] and nb not in seen:
                    seen.add(nb)
                    q.append(nb)
        land_components.append(comp)

    # Remove 1-2 cell noise islets
    filtered_comps: list[list[int]] = []
    for comp in land_components:
        if len(comp) < 3:
            for c in comp:
                is_land[c] = False
        else:
            filtered_comps.append(comp)

    filtered_comps.sort(key=len, reverse=True)
    if strict and len(filtered_comps) < 3:
        return None  # Must have Mainland + Main Island + at least 1 Stepping-stone Island

    mainland_comp = filtered_comps[0]
    island_comps = filtered_comps[1:]
    # Identify main eastern island (largest non-mainland component)
    main_island_comp = island_comps[0] if island_comps else []
    minor_island_comps = island_comps[1:]

    if strict and (len(mainland_comp) < 120 or len(main_island_comp) < 12):
        return None

    # 4. Trace rivers on mainland
    all_land_cells = [i for i in range(len(pts)) if is_land[i]]
    all_water_cells = [i for i in range(len(pts)) if not is_land[i]]
    rivers, river_cells = _trace_rivers(all_land_cells, is_land, elevations, pts, adj, float(width), rng, count=4)

    # 5. Extract global coastline loops for ink border & water ripple rendering
    coastline_loops = _extract_merged_rings(all_land_cells, polygons)

    # 6. Cluster land & sea into playable Provinces and Sea Zones
    raw_land_clusters: list[tuple[list[int], str]] = []
    # Mainland -> ~29 provinces
    ml_clusters = _cluster_cells(mainland_comp, 29, pts, adj, elevations, rng)
    for cl_cells in ml_clusters.values():
        raw_land_clusters.append((cl_cells, "mainland"))

    # Main Island -> 4 to 5 provinces
    mi_count = max(3, min(5, len(main_island_comp) // 6))
    mi_clusters = _cluster_cells(main_island_comp, mi_count, pts, adj, elevations, rng)
    for cl_cells in mi_clusters.values():
        raw_land_clusters.append((cl_cells, "main_island"))

    # Minor / stepping-stone islands -> 1 province each
    for comp in minor_island_comps:
        raw_land_clusters.append((comp, "minor_island"))

    # Sea -> 10 navigable sea zones
    sea_clusters = _cluster_cells(all_water_cells, 10, pts, adj, elevations, rng)

    # Build cell -> province_id lookup
    cell_to_prov: dict[int, str] = {}
    provinces: list[Province] = []
    prov_meta_region: dict[str, str] = {}

    name_pool = list(PROVINCE_PREFIXES)
    rng.shuffle(name_pool)

    mountain_peaks: list[MountainPeak] = []
    forest_clusters: list[ForestCluster] = []

    # Create Land Provinces
    for idx, (cl_cells, region_tag) in enumerate(raw_land_clusters):
        pid = f"prov_{idx + 1}"
        for c in cl_cells:
            cell_to_prov[c] = pid
        prov_meta_region[pid] = region_tag

        cx = float(np.mean([pts[c][0] for c in cl_cells]))
        cy = float(np.mean([pts[c][1] for c in cl_cells]))
        avg_elev = float(np.mean([elevations[c] for c in cl_cells]))
        avg_moist = float(np.mean([moistures[c] for c in cl_cells]))
        has_river = any(c in river_cells for c in cl_cells)

        if region_tag in ("main_island", "minor_island") and avg_elev < 0.44:
            terrain: TerrainType = "island"
        elif avg_elev >= 0.46:
            terrain = "mountain"
        elif avg_elev >= 0.34:
            terrain = "hills"
        elif avg_moist >= 0.63 and cy > height * 0.52:
            terrain = "marsh" if has_river else "forest"
        elif avg_moist >= 0.56:
            terrain = "forest"
        else:
            terrain = "plains"

        # Decorative hand-drawn mountain peaks & forest clusters
        if terrain in ("mountain", "hills"):
            peak_cnt = 3 if terrain == "mountain" else 2
            chosen = rng.choice(cl_cells, size=min(peak_cnt, len(cl_cells)), replace=False)
            for c in chosen:
                mountain_peaks.append(MountainPeak(
                    x=round(float(pts[c][0]), 1),
                    y=round(float(pts[c][1]), 1),
                    size=round(float(14.0 + elevations[c] * 14.0), 1),
                ))
        elif terrain in ("forest", "marsh"):
            f_cnt = min(4, max(2, len(cl_cells) // 2))
            chosen = rng.choice(cl_cells, size=min(f_cnt, len(cl_cells)), replace=False)
            for c in chosen:
                forest_clusters.append(ForestCluster(
                    x=round(float(pts[c][0]), 1),
                    y=round(float(pts[c][1]), 1),
                    radius=round(float(rng.uniform(10.0, 17.0)), 1),
                ))

        base_name = name_pool[idx % len(name_pool)]
        suffix = "屿" if region_tag == "minor_island" else ("关" if terrain == "mountain" else ("泽" if terrain == "marsh" else "郡"))
        prov_name = base_name if len(base_name) >= 3 else f"{base_name}{suffix}"

        # Economic yields by terrain
        yield_table = {
            "plains": (14, 12, 62),
            "hills": (10, 11, 52),
            "mountain": (7, 9, 44),
            "forest": (11, 10, 50),
            "marsh": (13, 9, 48),
            "island": (10, 14, 56),
        }
        food_y, gold_y, dev = yield_table[terrain]
        if has_river:
            food_y += 3
            dev += 6

        rings = _extract_merged_rings(cl_cells, polygons)
        provinces.append(Province(
            id=pid,
            name=prov_name,
            kind="land",
            terrain=terrain,
            center=[round(cx, 1), round(cy, 1)],
            rings=rings,
            elevation=round(avg_elev, 3),
            development=int(np.clip(dev + int(rng.integers(-8, 10)), 25, 95)),
            control=int(rng.integers(55, 88)),
            unrest=int(rng.integers(6, 26)),
            garrison=int(rng.integers(800, 1800)),
            food_yield=food_y,
            gold_yield=gold_y,
        ))

    # Create Sea Zones
    for idx, cl_cells in enumerate(sea_clusters.values()):
        sid = f"sea_{idx + 1}"
        for c in cl_cells:
            cell_to_prov[c] = sid
        cx = float(np.mean([pts[c][0] for c in cl_cells]))
        cy = float(np.mean([pts[c][1] for c in cl_cells]))
        rings = _extract_merged_rings(cl_cells, polygons)
        provinces.append(Province(
            id=sid,
            name=SEA_ZONE_NAMES[idx % len(SEA_ZONE_NAMES)],
            kind="sea",
            terrain="sea",
            center=[round(cx, 1), round(cy, 1)],
            rings=rings,
            elevation=-0.3,
        ))

    prov_by_id = {p.id: p for p in provinces}

    # 7. Extract province adjacency & strategic edges
    edge_set: set[tuple[str, str]] = set()
    edges: list[MapEdge] = []

    for c1 in range(len(pts)):
        p1_id = cell_to_prov.get(c1)
        if not p1_id:
            continue
        for c2 in adj[c1]:
            p2_id = cell_to_prov.get(c2)
            if not p2_id or p1_id == p2_id:
                continue
            pair = (p1_id, p2_id) if p1_id < p2_id else (p2_id, p1_id)
            if pair in edge_set:
                continue
            edge_set.add(pair)

            pa, pb = prov_by_id[pair[0]], prov_by_id[pair[1]]
            if pa.kind == "land" and pb.kind == "land":
                pa.neighbors.append(pb.id)
                pb.neighbors.append(pa.id)
                if pa.terrain == "mountain" or pb.terrain == "mountain":
                    kind = "mountain_pass"
                    pa.is_chokepoint = pa.is_chokepoint or (pa.terrain == "mountain")
                    pb.is_chokepoint = pb.is_chokepoint or (pb.terrain == "mountain")
                else:
                    kind = "land"
                edges.append(MapEdge(source=pa.id, target=pb.id, kind=kind))
            elif pa.kind == "sea" and pb.kind == "sea":
                pa.sea_neighbors.append(pb.id)
                pb.sea_neighbors.append(pa.id)
                edges.append(MapEdge(source=pa.id, target=pb.id, kind="sea"))
            else:
                land_p = pa if pa.kind == "land" else pb
                sea_p = pb if pa.kind == "land" else pa
                land_p.is_port = True
                if sea_p.id not in land_p.sea_neighbors:
                    land_p.sea_neighbors.append(sea_p.id)
                if land_p.id not in sea_p.neighbors:
                    sea_p.neighbors.append(land_p.id)
                edges.append(MapEdge(source=land_p.id, target=sea_p.id, kind="port"))

    # 8. Verify full land+sea connectivity
    land_provs = [p for p in provinces if p.kind == "land"]
    visited_p: set[str] = set()
    q_conn = deque([land_provs[0].id])
    visited_p.add(land_provs[0].id)
    while q_conn:
        u = q_conn.popleft()
        pu = prov_by_id[u]
        for nb in pu.neighbors + pu.sea_neighbors:
            if nb not in visited_p:
                visited_p.add(nb)
                q_conn.append(nb)

    if strict and any(p.id not in visited_p for p in land_provs):
        return None

    # 9. Asymmetric Nation Placement (7-nation geopolitical blueprint)
    mainland_provs = [p for p in land_provs if prov_meta_region[p.id] == "mainland"]
    main_island_provs = [p for p in land_provs if prov_meta_region[p.id] == "main_island"]

    # Ideal normalized anchor positions for each geopolitical role
    role_anchors = [
        (0.36, 0.50, "mainland", 5),    # 景: Central fertile river basin (Strong)
        (0.18, 0.24, "mainland", 5),    # 渊: Northwest highland (Strong)
        (0.17, 0.68, "mainland", 4),    # 岐: Southwest mountains (Medium)
        (0.38, 0.78, "mainland", 4),    # 泽: Southern river delta/coast (Medium)
        (0.55, 0.44, "mainland", 3),    # 澜: Eastern trade peninsula (Medium)
        (0.85, 0.50, "main_island", 4), # 蓬: Eastern maritime island (Medium)
        (0.36, 0.22, "mainland", 2),    # 岚: Northern squeezed buffer state (Weak)
        (0.12, 0.46, "mainland", 2),    # 朔: Western fringe buffer (Weak)
    ]

    selected_presets = NATION_PRESETS[:nation_count]
    used_provs: set[str] = set()
    nations: list[Nation] = []

    for idx, preset in enumerate(selected_presets):
        ax, ay, reg_pref, target_size = role_anchors[idx]
        pool = main_island_provs if (reg_pref == "main_island" and main_island_provs) else mainland_provs
        avail = [p for p in pool if p.id not in used_provs]
        if not avail:
            avail = [p for p in land_provs if p.id not in used_provs]
        if not avail:
            break

        # Pick capital closest to geopolitical anchor
        cap = min(avail, key=lambda p: (p.center[0] / width - ax) ** 2 + (p.center[1] / height - ay) ** 2)
        nid = f"nation_{idx + 1}"

        # BFS expand to target_size within same landmass
        owned: list[Province] = [cap]
        used_provs.add(cap.id)
        frontier = deque([cap])
        while len(owned) < target_size and frontier:
            curr_p = frontier.popleft()
            cand_nbs = [
                prov_by_id[nb]
                for nb in curr_p.neighbors
                if nb not in used_provs and prov_meta_region.get(nb) == prov_meta_region.get(cap.id)
            ]
            cand_nbs.sort(key=lambda p: math.hypot(p.center[0] - cap.center[0], p.center[1] - cap.center[1]))
            for nb_p in cand_nbs:
                if len(owned) >= target_size:
                    break
                owned.append(nb_p)
                used_provs.add(nb_p.id)
                frontier.append(nb_p)

        cap.is_capital = True
        cap.development = min(95, cap.development + 15)
        cap.garrison += 1500

        for p in owned:
            p.owner_id = nid

        # Compute nation label position (centroid of owned provinces)
        lx = round(sum(p.center[0] for p in owned) / len(owned), 1)
        ly = round(sum(p.center[1] for p in owned) / len(owned), 1)

        total_gold = sum(p.gold_yield for p in owned)
        total_food = sum(p.food_yield for p in owned)
        tier = preset["tier"]
        base_treasury = 1200 if tier == "strong" else (850 if tier == "medium" else 520)
        base_manpower = sum(p.garrison for p in owned) + (4000 if tier == "strong" else (2500 if tier == "medium" else 1200))

        nations.append(Nation(
            id=nid,
            name=preset["name"],
            short_name=preset["short"],
            archetype=preset["archetype"],
            tier=tier,
            color=preset["color"],
            capital_province_id=cap.id,
            treasury=base_treasury + total_gold * 12,
            food=1000 + total_food * 20,
            manpower=base_manpower,
            control=int(np.mean([p.control for p in owned])),
            unrest=int(np.mean([p.unrest for p in owned])),
            province_count=len(owned),
            label_pos=[lx, ly],
        ))

    # Mark minor stepping-stone islands as chokepoints
    for p in land_provs:
        if prov_meta_region[p.id] == "minor_island":
            p.is_chokepoint = True

    sea_name = SEA_NAMES[seed % len(SEA_NAMES)]
    return MapGraph(
        seed=seed,
        width=width,
        height=height,
        generation_ms=0.0,
        sea_name=sea_name,
        coastline_loops=coastline_loops,
        rivers=rivers,
        mountain_peaks=mountain_peaks,
        forest_clusters=forest_clusters,
        provinces=provinces,
        nations=nations,
        edges=edges,
    )
