from __future__ import annotations

from collections import defaultdict, deque
import heapq
import math
import time
import numpy as np
from scipy.spatial import Voronoi

from .noise import fbm_2d
from .schemas import (
    ForestCluster,
    LandmarkKind,
    MapEdge,
    MapGraph,
    MountainPeak,
    Nation,
    Province,
    ResourceKind,
    TerrainType,
)

# Neutral classical naming pools (pure fictional regional flavor over East-Asian grand geography)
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

SEA_NAMES = ["沧澜海", "东渊海", "碧溟海", "望涛海", "珊瑚海"]

# Strictly geographically anchored East-Asian place names: (name, norm_x, norm_y)
# Matched globally by nearest distance with a strict max_dist radius (never teleported across regions!)
GEO_NAMED_ANCHORS: list[tuple[str, float, float]] = [
    # Western Regions (Xinjiang / Hexi)
    ("疏勒郡", 0.06, 0.36),
    ("于阗郡", 0.09, 0.44),
    ("伊犁郡", 0.09, 0.23),
    ("龟兹郡", 0.13, 0.32),
    ("高昌郡", 0.17, 0.26),
    ("敦煌郡", 0.21, 0.35),
    ("酒泉郡", 0.26, 0.34),
    ("凉州郡", 0.31, 0.38),
    # Northern Mongolia Steppe
    ("瀚海原", 0.24, 0.16),
    ("燕然原", 0.34, 0.13),
    ("和林原", 0.42, 0.12),
    ("阴山原", 0.44, 0.23),
    ("狼居原", 0.53, 0.12),
    ("云中郡", 0.49, 0.27),
    ("朔方郡", 0.39, 0.29),
    ("斡难原", 0.63, 0.11),
    # Manchuria & Korean Peninsula
    ("肃慎林", 0.75, 0.12),
    ("扶余郡", 0.70, 0.18),
    ("辽西郡", 0.64, 0.23),
    ("辽东郡", 0.71, 0.25),
    ("乐浪郡", 0.73, 0.31),
    ("汉城郡", 0.75, 0.38),
    ("釜津港", 0.75, 0.43),
    # Tibetan Plateau (fictional/regional highland names, never Sichuan/Guangdong!)
    ("昆仑郡", 0.11, 0.53),
    ("雪域郡", 0.15, 0.61),
    ("圣湖原", 0.21, 0.58),
    ("青海原", 0.24, 0.47),
    ("羌中郡", 0.28, 0.50),
    # Guanzhong / Sichuan / Yunnan
    ("关中郡", 0.40, 0.45),
    ("汉中郡", 0.38, 0.52),
    ("成都郡", 0.35, 0.60),
    ("巴郡", 0.40, 0.60),
    ("南中郡", 0.31, 0.70),
    ("滇池郡", 0.36, 0.72),
    # North China & Central Plains
    ("并州郡", 0.48, 0.34),
    ("幽州郡", 0.58, 0.26),
    ("冀州郡", 0.56, 0.34),
    ("邺城郡", 0.52, 0.39),
    ("洛阳郡", 0.48, 0.45),
    ("青州郡", 0.63, 0.39),
    ("许昌郡", 0.52, 0.49),
    ("宛城郡", 0.46, 0.52),
    ("徐州郡", 0.59, 0.47),
    ("淮南郡", 0.57, 0.53),
    # Jiangnan / Lingnan / Pearl River Delta / Vietnam Peninsula
    ("江陵郡", 0.48, 0.58),
    ("建业郡", 0.62, 0.54),
    ("吴郡", 0.64, 0.58),
    ("会稽郡", 0.63, 0.62),
    ("豫章郡", 0.55, 0.62),
    ("长沙郡", 0.48, 0.64),
    ("闽越郡", 0.60, 0.67),
    ("桂林郡", 0.45, 0.71),
    ("番禺郡", 0.54, 0.73),
    ("交趾郡", 0.45, 0.79),
    ("升龙郡", 0.46, 0.85),
    ("日南郡", 0.44, 0.91),
    # Four Island Groups (Taiwan, Ryukyu, Hainan, Japan)
    ("夷洲岛", 0.68, 0.67),
    ("东宁岛", 0.69, 0.73),
    ("琉球屿", 0.78, 0.59),
    ("琼崖岛", 0.53, 0.84),
    ("筑紫岛", 0.84, 0.49),
    ("难波岛", 0.87, 0.42),
    ("骏河岛", 0.90, 0.36),
    ("关东岛", 0.93, 0.30),
    ("陆奥岛", 0.94, 0.23),
]

# Region-specific fictional fallback pools when no historical anchor lies within strict radius
REGIONAL_FICTIONAL_POOLS: dict[str, list[str]] = {
    "west": ["玉沙郡", "流沙郡", "星宿郡", "赤沙郡", "轮台郡", "白龙郡"],
    "tibet": ["雪岭郡", "藏原郡", "霜峰郡", "云巅郡", "天池郡", "冰河郡"],
    "steppe": ["苍狼原", "长风原", "白草原", "金帐原", "寒风原", "大漠原"],
    "northeast": ["白山林", "黑水郡", "松花郡", "海东郡", "青丘郡", "东川郡"],
    "central": ["清河郡", "临川郡", "云台郡", "风陵郡", "古渡郡", "丹阳郡"],
    "south": ["苍梧郡", "云梦泽", "南溟郡", "星港郡", "碧湾郡", "听涛郡"],
    "japan": ["蓬莱岛", "扶桑岛", "樱津岛", "鸣门岛", "霞浦岛", "苍海岛"],
    "islet": ["碧波屿", "珊瑚屿", "望涛屿", "青螺屿", "逐浪屿"],
}

# Strictly 5 iconic strategic passes (稀缺而关键的天下五大名关)
STRATEGIC_PASS_ANCHORS: list[tuple[str, float, float, LandmarkKind | None]] = [
    ("嘉峪关", 0.23, 0.35, None),          # Hexi Corridor choke between Western Regions & Central China
    ("剑门关", 0.35, 0.56, "fortress"),    # Sichuan mountain gateway (also serves as ★剑门天险)
    ("函谷关", 0.43, 0.45, None),          # Guanzhong-Central Plains choke
    ("居庸关", 0.55, 0.29, None),          # Northern Steppe to North China Plain choke
    ("山海关", 0.66, 0.27, None),          # Liaoxi Corridor choke between Manchuria/Korea & North China
]

SEA_ZONE_NAMES = [
    "渤海湾", "黄海航道", "东海深洋", "沧澜海峡", "朝鲜海峡",
    "琉球水道", "东瀛外海", "南海航道", "琼州海峡", "交趾海湾",
    "北渊海域", "逐浪海峡", "望海航道", "岛链水道", "碧溟外洋",
]

LANDMARK_META: dict[LandmarkKind, tuple[str, str]] = {
    "fortress": ("剑门天险", "天险雄关：守城战力+35%"),
    "granary": ("天府粮仓", "天下粮仓：本郡粮产翻倍"),
    "gold_port": ("万舶金港", "黄金商港：本郡钱产翻倍"),
    "imperial_seat": ("九州王庭", "正统王庭：占领国每季信誉+2、全国控制+2"),
}

RESOURCE_META: dict[ResourceKind, tuple[str, str]] = {
    "horses": ("战马牧场", "陆战进攻+10%"),
    "iron": ("玄铁矿脉", "守城战力+8%"),
    "salt": ("官盐重镇", "本郡钱产+60%"),
    "timber": ("良木船材", "渡海进攻+12%"),
}

# East-Asian Grand Geography Polygons in normalized [0, 1] x [0, 1] coordinates:
# West=Xinjiang/Western Regions, North=Mongolia/Manchuria, East=Korea/Japan/Ryukyu/Taiwan, South=Vietnam/Hainan
_EAST_ASIA_MAINLAND_POLY: list[tuple[float, float]] = [
    # Western Regions (Xinjiang / Tarim / Tianshan)
    (0.03, 0.27),
    (0.08, 0.16),
    (0.18, 0.11),
    # Northern Mongolia Steppe & Manchuria (Rooster's Back & Crest)
    (0.32, 0.07),
    (0.49, 0.06),
    (0.64, 0.07),
    (0.75, 0.06),
    (0.80, 0.14),
    (0.76, 0.24),
    # Liaodong & Bohai Bay indentation
    (0.70, 0.25),
    (0.66, 0.30),
    (0.61, 0.33),
    # Shandong Peninsula jutting east
    (0.66, 0.37),
    (0.68, 0.41),
    (0.63, 0.44),
    # Yangtze Delta & Southeast Coast (Rooster's Belly)
    (0.67, 0.51),
    (0.66, 0.60),
    (0.60, 0.69),
    (0.51, 0.76),
    # Gulf of Tonkin & Vietnam / Indochina Peninsula extending south
    (0.48, 0.80),
    (0.50, 0.90),
    (0.45, 0.95),
    (0.39, 0.92),
    (0.37, 0.82),
    # Southwest Yunnan-Guizhou & Tibetan Plateau rim
    (0.32, 0.76),
    (0.20, 0.71),
    (0.09, 0.62),
    (0.03, 0.48),
]

_KOREA_PENINSULA_POLY: list[tuple[float, float]] = [
    (0.70, 0.23),
    (0.76, 0.24),
    (0.79, 0.35),
    (0.77, 0.45),
    (0.72, 0.44),
    (0.70, 0.34),
]

_JAPAN_ARCHIPELAGO_POLY: list[tuple[float, float]] = [
    (0.93, 0.18),
    (0.97, 0.24),
    (0.95, 0.37),
    (0.90, 0.48),
    (0.84, 0.53),
    (0.81, 0.48),
    (0.85, 0.39),
    (0.89, 0.28),
]

_TAIWAN_ISLAND_POLY: list[tuple[float, float]] = [
    (0.68, 0.62),
    (0.72, 0.67),
    (0.70, 0.76),
    (0.65, 0.71),
]

_RYUKYU_ISLAND_POLY: list[tuple[float, float]] = [
    (0.76, 0.54),
    (0.82, 0.56),
    (0.80, 0.63),
    (0.74, 0.61),
]

_HAINAN_ISLAND_POLY: list[tuple[float, float]] = [
    (0.51, 0.80),
    (0.57, 0.81),
    (0.56, 0.88),
    (0.50, 0.87),
]


def _points_in_poly_mask(nx: np.ndarray, ny: np.ndarray, poly: list[tuple[float, float]]) -> np.ndarray:
    """Vectorized ray-casting point-in-polygon check."""
    inside = np.zeros(nx.shape, dtype=bool)
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        cond = (y1 > ny) != (y2 > ny)
        x_intersect = (x2 - x1) * (ny - y1) / ((y2 - y1) + 1e-12) + x1
        inside ^= cond & (nx < x_intersect)
    return inside


def _dist_to_poly_edges(nx: np.ndarray, ny: np.ndarray, poly: list[tuple[float, float]]) -> np.ndarray:
    """Vectorized minimum Euclidean distance from each point to polygon boundary segments."""
    min_d2 = np.full(nx.shape, 1e9, dtype=np.float64)
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        dx = x2 - x1
        dy = y2 - y1
        len2 = dx * dx + dy * dy + 1e-12
        t = np.clip(((nx - x1) * dx + (ny - y1) * dy) / len2, 0.0, 1.0)
        px = x1 + t * dx
        py = y1 + t * dy
        d2 = (nx - px) ** 2 + (ny - py) ** 2
        min_d2 = np.minimum(min_d2, d2)
    return np.sqrt(min_d2)


def _signed_poly_field(nx: np.ndarray, ny: np.ndarray, poly: list[tuple[float, float]], scale: float = 5.5) -> np.ndarray:
    """Positive inside polygon, negative outside, smooth near shoreline."""
    inside = _points_in_poly_mask(nx, ny, poly)
    dist = _dist_to_poly_edges(nx, ny, poly)
    signed = np.where(inside, dist, -dist)
    return np.clip(signed * scale, -0.85, 0.72)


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
            while guard < 15000:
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

    rings.sort(key=len, reverse=True)
    return rings


def _build_east_asia_fields(
    cx: np.ndarray,
    cy: np.ndarray,
    w: float,
    h: float,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Build East-Asian grand geography elevation, moisture, and strict landmass mask:
    China rooster mainland + Western Regions (Xinjiang) + Mongolia + Korea + Vietnam +
    Japan archipelago + Taiwan + Ryukyu + Hainan, with subtle seed-based shoreline variation.
    """
    nx = cx / w
    ny = cy / h

    noise = fbm_2d(nx, ny, rng, octaves=4, base_freq=5, persistence=0.50)
    detail = fbm_2d(nx, ny, rng, octaves=3, base_freq=10, persistence=0.44)

    # Organic shoreline fields for mainland & each island group
    main_f = np.maximum(
        _signed_poly_field(nx, ny, _EAST_ASIA_MAINLAND_POLY, scale=6.2),
        _signed_poly_field(nx, ny, _KOREA_PENINSULA_POLY, scale=7.5),
    )
    japan_f = _signed_poly_field(nx, ny, _JAPAN_ARCHIPELAGO_POLY, scale=8.5)
    taiwan_f = _signed_poly_field(nx, ny, _TAIWAN_ISLAND_POLY, scale=11.0)
    ryukyu_f = _signed_poly_field(nx, ny, _RYUKYU_ISLAND_POLY, scale=12.0)
    hainan_f = _signed_poly_field(nx, ny, _HAINAN_ISLAND_POLY, scale=11.5)

    # Keep clear navigable straits between mainland, Korea, Japan, Taiwan, Ryukyu, Hainan
    korea_strait = -0.35 * np.exp(-(((nx - 0.815) / 0.025) ** 2 + ((ny - 0.42) / 0.14) ** 2))
    taiwan_strait = -0.32 * np.exp(-(((nx - 0.635) / 0.022) ** 2 + ((ny - 0.68) / 0.08) ** 2))

    # Subtle shoreline wobble so every seed feels fresh while preserving recognizable silhouette
    wobble = 0.085 * noise + 0.03 * detail
    land_base = np.maximum.reduce([
        main_f + wobble,
        japan_f + 0.055 * noise,
        taiwan_f + 0.03 * noise,
        ryukyu_f + 0.03 * noise,
        hainan_f + 0.03 * noise,
    ]) + korea_strait + taiwan_strait

    is_land = land_base >= 0.0

    # Realistic topographic relief:
    # Tibetan/Southwest plateau & Tianshan/Qinling/Changbai ridges vs fertile Central Plains
    tibet_sw = 0.56 * np.exp(-(((nx - 0.16) / 0.15) ** 2 + ((ny - 0.58) / 0.16) ** 2))
    tianshan = 0.34 * np.exp(-(((nx - 0.12) / 0.11) ** 2 + ((ny - 0.24) / 0.07) ** 2))
    qinling = 0.24 * np.exp(-(((nx - 0.38) / 0.10) ** 2 + ((ny - 0.50) / 0.045) ** 2))
    changbai = 0.28 * np.exp(-(((nx - 0.74) / 0.06) ** 2 + ((ny - 0.22) / 0.08) ** 2))
    japan_spine = 0.24 * np.exp(-(((nx - 0.90) / 0.04) ** 2 + ((ny - 0.36) / 0.12) ** 2))
    central_plain_dip = -0.18 * np.exp(-(((nx - 0.54) / 0.13) ** 2 + ((ny - 0.44) / 0.13) ** 2))

    elevation = np.where(
        is_land,
        np.clip(0.24 + 0.16 * noise + 0.06 * detail + tibet_sw + tianshan + qinling + changbai + japan_spine + central_plain_dip, 0.06, 0.95),
        -0.30 + 0.08 * noise,
    )

    # Moisture gradient: dry Northwest (Xinjiang/Mongolia), lush Southeast & South (Jiangnan/Vietnam)
    moisture = 0.36 + 0.42 * ny + 0.22 * np.clip((nx - 0.28) / 0.5, 0.0, 1.0) + 0.22 * fbm_2d(nx, ny, rng, octaves=3, base_freq=3, persistence=0.52)
    moisture = np.clip(moisture, 0.05, 0.98)
    return elevation, moisture, is_land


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
            elev_pen = abs(float(elevations[nb] - elevations[curr])) * 40.0
            owner[nb] = cluster_id
            heapq.heappush(pq, (dist + step + elev_pen, cluster_id, nb))

    for cid in target_cells:
        if cid not in owner:
            p = coords[cid]
            nearest = min(range(len(seeds)), key=lambda i: float((p[0] - seed_coords[i][0]) ** 2 + (p[1] - seed_coords[i][1]) ** 2))
            owner[cid] = nearest

    clusters: dict[int, list[int]] = defaultdict(list)
    for cid, cl in owner.items():
        clusters[cl].append(cid)
    return dict(clusters)


def _trace_east_asia_rivers(
    land_cells: list[int],
    is_land: np.ndarray,
    elevations: np.ndarray,
    coords: np.ndarray,
    adj: list[set[int]],
    w: float,
    h: float,
) -> tuple[list[list[list[float]]], set[int]]:
    """Trace major eastward rivers inspired by Yellow River, Yangtze River, Pearl River, and Amur."""
    # Ideal highland sources (nx, ny) flowing generally eastward to the coast
    source_targets = [
        (0.24, 0.44),  # Yellow River (north-central)
        (0.22, 0.56),  # Yangtze River (central-south)
        (0.35, 0.70),  # Pearl / West River (south)
        (0.56, 0.14),  # Northern Amur / Songhua river
    ]
    rivers: list[list[list[float]]] = []
    river_cells: set[int] = set()

    for sx, sy in source_targets:
        tx, ty = sx * w, sy * h
        start = min(land_cells, key=lambda c: (coords[c][0] - tx) ** 2 + (coords[c][1] - ty) ** 2)
        path = [start]
        visited = {start}
        curr = start
        reached_water = False
        for _ in range(55):
            nbs = [nb for nb in adj[curr] if nb not in visited]
            if not nbs:
                break
            water_nbs = [nb for nb in nbs if not is_land[nb]]
            if water_nbs:
                path.append(water_nbs[0])
                reached_water = True
                break
            # Guide smoothly eastward + gently downhill
            next_c = min(
                nbs,
                key=lambda nb: float(elevations[nb]) * 0.65 - (coords[nb][0] - coords[curr][0]) / 75.0,
            )
            path.append(next_c)
            visited.add(next_c)
            curr = next_c

        if reached_water and len(path) >= 6:
            rivers.append([[round(float(coords[c][0]), 1), round(float(coords[c][1]), 1)] for c in path])
            for c in path:
                if is_land[c]:
                    river_cells.add(c)
    return rivers, river_cells


def generate_map(seed: int | None = None, nation_count: int = 7, width: int = 2200, height: int = 1320) -> MapGraph:
    """Generate an East-Asian grand strategy map (rooster mainland + surrounding peninsulas & islands)."""
    t0 = time.perf_counter()
    base_seed = int(seed) if seed is not None else int(np.random.default_rng().integers(10000, 999999))

    for attempt in range(5):
        actual_seed = base_seed + attempt * 7919
        result = _generate_single_attempt(actual_seed, nation_count, width, height)
        if result is not None:
            result.generation_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            return result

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

    # 1. Stratified jittered grid (44 x 28 = 1232 cells) + 2 Lloyd relaxations for rich organic coastlines
    cols, rows = 44, 28
    xs = (np.arange(cols) + 0.5) * (width / cols)
    ys = (np.arange(rows) + 0.5) * (height / rows)
    gx, gy = np.meshgrid(xs, ys)
    pts = np.column_stack([gx.ravel(), gy.ravel()])
    pts[:, 0] += rng.uniform(-width / cols * 0.36, width / cols * 0.36, size=len(pts))
    pts[:, 1] += rng.uniform(-height / rows * 0.36, height / rows * 0.36, size=len(pts))
    pts[:, 0] = np.clip(pts[:, 0], 10.0, width - 10.0)
    pts[:, 1] = np.clip(pts[:, 1], 10.0, height - 10.0)

    polygons, adj = _bounded_voronoi(pts, float(width), float(height))
    for _ in range(2):
        new_pts = np.array([_poly_centroid(p) for p in polygons], dtype=np.float64)
        new_pts[:, 0] = np.clip(new_pts[:, 0], 8.0, width - 8.0)
        new_pts[:, 1] = np.clip(new_pts[:, 1], 8.0, height - 8.0)
        polygons, adj = _bounded_voronoi(new_pts, float(width), float(height))
        pts = new_pts

    # 2. East-Asian guided elevation, moisture, and landmass mask
    elevations, moistures, is_land = _build_east_asia_fields(pts[:, 0], pts[:, 1], float(width), float(height), rng)

    # 3. Connected land components (Mainland + Japan + Taiwan + Ryukyu + Hainan)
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

    filtered_comps: list[list[int]] = []
    for comp in land_components:
        if len(comp) < 3:
            for c in comp:
                is_land[c] = False
        else:
            filtered_comps.append(comp)

    filtered_comps.sort(key=len, reverse=True)
    if strict and len(filtered_comps) < 4:
        return None

    mainland_comp = filtered_comps[0]
    island_comps = filtered_comps[1:]
    main_island_comp = island_comps[0] if island_comps else []
    minor_island_comps = island_comps[1:]

    if strict and (len(mainland_comp) < 350 or len(main_island_comp) < 15):
        return None

    # 4. Trace East-Asian major rivers
    all_land_cells = [i for i in range(len(pts)) if is_land[i]]
    all_water_cells = [i for i in range(len(pts)) if not is_land[i]]
    rivers, river_cells = _trace_east_asia_rivers(all_land_cells, is_land, elevations, pts, adj, float(width), float(height))

    # 5. Global coastline loops
    coastline_loops = _extract_merged_rings(all_land_cells, polygons)

    # 6. Cluster land & sea into ~62-66 playable Provinces and 14 Sea Zones
    raw_land_clusters: list[tuple[list[int], str]] = []
    # Mainland (China + Western Regions + Mongolia + Korea + Vietnam) -> 52 provinces
    ml_clusters = _cluster_cells(mainland_comp, 52, pts, adj, elevations, rng)
    for cl_cells in ml_clusters.values():
        raw_land_clusters.append((cl_cells, "mainland"))

    # Japan main archipelago -> 5 provinces
    mi_count = max(4, min(6, len(main_island_comp) // 8))
    mi_clusters = _cluster_cells(main_island_comp, mi_count, pts, adj, elevations, rng)
    for cl_cells in mi_clusters.values():
        raw_land_clusters.append((cl_cells, "main_island"))

    # Taiwan / Ryukyu / Hainan -> 1-2 provinces each depending on size
    for comp in minor_island_comps:
        if len(comp) >= 12:
            sub_cl = _cluster_cells(comp, 2, pts, adj, elevations, rng)
            for cl_cells in sub_cl.values():
                raw_land_clusters.append((cl_cells, "minor_island"))
        else:
            raw_land_clusters.append((comp, "minor_island"))

    # Sea -> 14 navigable sea zones
    sea_clusters = _cluster_cells(all_water_cells, 14, pts, adj, elevations, rng)

    cell_to_prov: dict[int, str] = {}
    provinces: list[Province] = []
    prov_meta_region: dict[str, str] = {}
    prov_has_river: dict[str, bool] = {}

    mountain_peaks: list[MountainPeak] = []
    forest_clusters: list[ForestCluster] = []

    for idx, (cl_cells, region_tag) in enumerate(raw_land_clusters):
        pid = f"prov_{idx + 1}"
        for c in cl_cells:
            cell_to_prov[c] = pid
        prov_meta_region[pid] = region_tag

        cx = float(np.mean([pts[c][0] for c in cl_cells]))
        cy = float(np.mean([pts[c][1] for c in cl_cells]))
        nx_c = cx / width
        ny_c = cy / height
        avg_elev = float(np.mean([elevations[c] for c in cl_cells]))
        avg_moist = float(np.mean([moistures[c] for c in cl_cells]))
        has_river = any(c in river_cells for c in cl_cells)
        prov_has_river[pid] = has_river

        # East-Asian biome classification (8 distinct land terrains!)
        if region_tag in ("main_island", "minor_island") and avg_elev < 0.48:
            terrain: TerrainType = "island"
        elif avg_elev >= 0.49:
            terrain = "mountain"
        elif nx_c < 0.25 and ny_c < 0.48 and avg_moist < 0.48:
            terrain = "desert"
        elif 0.22 <= nx_c < 0.66 and ny_c < 0.25 and avg_elev < 0.42:
            terrain = "steppe"
        elif avg_elev >= 0.37:
            terrain = "hills"
        elif ny_c >= 0.62 and avg_moist >= 0.66:
            terrain = "marsh" if has_river else "forest"
        elif (nx_c >= 0.66 and ny_c < 0.36) or avg_moist >= 0.64:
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

        prov_name = f"待定{idx + 1}郡"

        yield_table = {
            "plains": (15, 13, 64),
            "hills": (10, 11, 52),
            "mountain": (7, 9, 44),
            "forest": (11, 10, 50),
            "marsh": (13, 10, 49),
            "steppe": (10, 10, 48),
            "desert": (6, 12, 42),
            "island": (11, 14, 56),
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
            control=int(rng.integers(58, 88)),
            unrest=int(rng.integers(6, 24)),
            garrison=int(rng.integers(850, 1850)),
            food_yield=food_y,
            gold_yield=gold_y,
        ))

    # 6.5 Global Optimal Geo-Anchored Naming (strict max_dist=0.075, never teleports names across regions!)
    land_only = [p for p in provinces if p.kind == "land"]
    pair_candidates: list[tuple[float, Province, str]] = []
    max_geo_dist = 0.075
    for p in land_only:
        pnx = p.center[0] / width
        pny = p.center[1] / height
        for a_name, ax, ay in GEO_NAMED_ANCHORS:
            d = math.hypot(pnx - ax, pny - ay)
            if d <= max_geo_dist:
                pair_candidates.append((d, p, a_name))
    pair_candidates.sort(key=lambda item: item[0])

    named_provs: set[str] = set()
    used_names: set[str] = set()
    for _, p, a_name in pair_candidates:
        if p.id in named_provs or a_name in used_names:
            continue
        p.name = a_name
        named_provs.add(p.id)
        used_names.add(a_name)

    # Assign region-appropriate fictional names for any province without a close historical anchor
    regional_queues: dict[str, list[str]] = {k: list(v) for k, v in REGIONAL_FICTIONAL_POOLS.items()}
    for q_list in regional_queues.values():
        rng.shuffle(q_list)

    for p in land_only:
        if p.id in named_provs:
            continue
        pnx = p.center[0] / width
        pny = p.center[1] / height
        rtag = prov_meta_region.get(p.id, "mainland")
        if rtag == "main_island":
            bucket = "japan"
        elif rtag == "minor_island":
            bucket = "islet"
        elif pnx < 0.25 and pny < 0.48:
            bucket = "west"
        elif pnx < 0.31 and pny >= 0.48:
            bucket = "tibet"
        elif pny < 0.26 and pnx < 0.65:
            bucket = "steppe"
        elif pnx >= 0.65 and pny < 0.46:
            bucket = "northeast"
        elif pny >= 0.56:
            bucket = "south"
        else:
            bucket = "central"

        picked_name: str | None = None
        for cand_name in regional_queues[bucket]:
            if cand_name not in used_names:
                picked_name = cand_name
                break
        if picked_name is None:
            idx_num = len(used_names) + 1
            picked_name = f"{'东' if pnx > 0.5 else '西'}境{idx_num}郡"
        p.name = picked_name
        named_provs.add(p.id)
        used_names.add(picked_name)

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

    # 7. Extract province adjacency & strategic edges (including river crossings!)
    # For maritime realism on East-Asia map:
    # - Only East / Southeast sea zones (and seas touching islands) are navigable oceans.
    # - North / West / Southwest border waters represent off-map frontier steppe/mountains/jungles, NOT sea!
    # - Ports are restricted to curated Southeast mainland harbors (7) + 1~2 harbors per island group.
    edge_set: set[tuple[str, str]] = set()
    edges: list[MapEdge] = []
    raw_sea_pairs: list[tuple[str, str]] = []
    raw_land_sea_contacts: dict[str, list[str]] = {}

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
                elif prov_has_river.get(pa.id) and prov_has_river.get(pb.id):
                    kind = "river"
                else:
                    kind = "land"
                edges.append(MapEdge(source=pa.id, target=pb.id, kind=kind))
            elif pa.kind == "sea" and pb.kind == "sea":
                raw_sea_pairs.append((pa.id, pb.id))
            else:
                land_p = pa if pa.kind == "land" else pb
                sea_p = pb if pa.kind == "land" else pa
                raw_land_sea_contacts.setdefault(land_p.id, []).append(sea_p.id)

    # Identify true East / Southeast navigable sea zones
    island_sea_ids: set[str] = set()
    for lid, sids in raw_land_sea_contacts.items():
        if prov_meta_region.get(lid) in ("main_island", "minor_island"):
            island_sea_ids.update(sids)

    navigable_sea_ids: set[str] = set()
    for p in provinces:
        if p.kind != "sea":
            continue
        nx_s = p.center[0] / width
        ny_s = p.center[1] / height
        if (nx_s >= 0.56) or (nx_s >= 0.44 and ny_s >= 0.68) or (p.id in island_sea_ids):
            navigable_sea_ids.add(p.id)

    # Connect navigable sea zones only (north/west/southwest off-map zones stay disconnected)
    for sa_id, sb_id in raw_sea_pairs:
        if sa_id in navigable_sea_ids and sb_id in navigable_sea_ids:
            sa, sb = prov_by_id[sa_id], prov_by_id[sb_id]
            sa.sea_neighbors.append(sb.id)
            sb.sea_neighbors.append(sa.id)
            edges.append(MapEdge(source=sa.id, target=sb.id, kind="sea"))

    # Helper to greedily pick spatially well-distributed ports from a candidate pool
    def _pick_spaced_ports(cands: list[Province], count: int, seed_anchor: tuple[float, float] | None = None) -> list[Province]:
        if len(cands) <= count:
            return list(cands)
        chosen: list[Province] = []
        remaining = list(cands)
        if seed_anchor is not None:
            first = min(
                remaining,
                key=lambda p: (p.center[0] / width - seed_anchor[0]) ** 2 + (p.center[1] / height - seed_anchor[1]) ** 2,
            )
        else:
            first = min(remaining, key=lambda p: p.center[1])  # northernmost first
        chosen.append(first)
        remaining.remove(first)
        while len(chosen) < count and remaining:
            nxt = max(
                remaining,
                key=lambda p: min(
                    (p.center[0] - c.center[0]) ** 2 + (p.center[1] - c.center[1]) ** 2
                    for c in chosen
                ),
            )
            chosen.append(nxt)
            remaining.remove(nxt)
        return chosen

    selected_ports: set[str] = set()

    # A. Mainland Southeast Coast ports (strictly East/Southeast coastline touching navigable seas)
    se_mainland_cands: list[Province] = []
    for lid, sids in raw_land_sea_contacts.items():
        if prov_meta_region.get(lid) != "mainland":
            continue
        if not any(sid in navigable_sea_ids for sid in sids):
            continue
        lp = prov_by_id[lid]
        nx_l = lp.center[0] / width
        ny_l = lp.center[1] / height
        if (nx_l >= 0.52 and ny_l >= 0.24) or (nx_l >= 0.44 and ny_l >= 0.68):
            se_mainland_cands.append(lp)

    for lp in _pick_spaced_ports(se_mainland_cands, count=7, seed_anchor=(0.64, 0.58)):
        selected_ports.add(lp.id)

    # B. Main Island (Japan archipelago): 2 spaced ports
    mi_cands = [
        prov_by_id[lid]
        for lid, sids in raw_land_sea_contacts.items()
        if prov_meta_region.get(lid) == "main_island" and any(sid in navigable_sea_ids for sid in sids)
    ]
    for lp in _pick_spaced_ports(mi_cands, count=2):
        selected_ports.add(lp.id)

    # C. Each Minor Island connected component (Taiwan, Ryukyu, Hainan, etc.): 1~2 ports per island
    minor_ids = [
        lid for lid in raw_land_sea_contacts
        if prov_meta_region.get(lid) == "minor_island" and any(sid in navigable_sea_ids for sid in raw_land_sea_contacts[lid])
    ]
    minor_visited: set[str] = set()
    for mid in minor_ids:
        if mid in minor_visited:
            continue
        comp_provs: list[Province] = []
        q_m = deque([mid])
        minor_visited.add(mid)
        while q_m:
            u = q_m.popleft()
            comp_provs.append(prov_by_id[u])
            for nb in prov_by_id[u].neighbors:
                if nb not in minor_visited and prov_meta_region.get(nb) == "minor_island":
                    minor_visited.add(nb)
                    q_m.append(nb)
        island_port_count = 2 if len(comp_provs) >= 3 else 1
        for lp in _pick_spaced_ports(comp_provs, count=island_port_count):
            selected_ports.add(lp.id)

    # Wire port flags & edges ONLY for curated ports touching navigable seas
    for pid in selected_ports:
        land_p = prov_by_id[pid]
        land_p.is_port = True
        for sid in raw_land_sea_contacts.get(pid, []):
            if sid not in navigable_sea_ids:
                continue
            sea_p = prov_by_id[sid]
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

    # 8.4 Place strictly 5 iconic strategic passes (嘉峪关/剑门关/函谷关/居庸关/山海关)
    # and prune bypass edges around them so enemies must storm the pass or take a long detour!
    used_landmarks: set[str] = set()
    mainland_provs = [p for p in land_provs if prov_meta_region[p.id] == "mainland"]
    main_island_provs = [p for p in land_provs if prov_meta_region[p.id] == "main_island"]
    pass_ids: set[str] = set()

    def _is_fully_connected() -> bool:
        vis: set[str] = {land_provs[0].id}
        q_c = deque([land_provs[0].id])
        while q_c:
            u = q_c.popleft()
            pu = prov_by_id[u]
            for nb in pu.neighbors + pu.sea_neighbors:
                if nb not in vis:
                    vis.add(nb)
                    q_c.append(nb)
        return all(p.id in vis for p in land_provs)

    for pass_name, px, py, lm_kind in STRATEGIC_PASS_ANCHORS:
        avail_p = [p for p in mainland_provs if p.id not in pass_ids]
        if not avail_p:
            continue
        chosen_p = min(avail_p, key=lambda p: (p.center[0] / width - px) ** 2 + (p.center[1] / height - py) ** 2)
        chosen_p.name = pass_name
        chosen_p.is_chokepoint = True
        pass_ids.add(chosen_p.id)
        if lm_kind is not None:
            chosen_p.landmark = lm_kind
            chosen_p.landmark_name = LANDMARK_META[lm_kind][0]
            used_landmarks.add(chosen_p.id)

        # Prune direct bypass edges between pairs of chosen_p's neighbors (turning chosen_p into a true bottleneck!)
        nbs = list(chosen_p.neighbors)
        for i in range(len(nbs)):
            for j in range(i + 1, len(nbs)):
                a_id, b_id = nbs[i], nbs[j]
                pa, pb = prov_by_id[a_id], prov_by_id[b_id]
                if b_id not in pa.neighbors or a_id in pass_ids or b_id in pass_ids:
                    continue
                # Temporarily remove bypass edge; keep removal only if full connectivity still holds
                pa.neighbors.remove(b_id)
                pb.neighbors.remove(a_id)
                if _is_fully_connected():
                    edges = [
                        e for e in edges
                        if not ((e.source == a_id and e.target == b_id) or (e.source == b_id and e.target == a_id))
                    ]
                else:
                    pa.neighbors.append(b_id)
                    pb.neighbors.append(a_id)

    # 8.5 Place remaining Iconic Strategic Landmarks (天下兵家必争之地)
    def assign_landmark(kind: LandmarkKind, pool: list[Province], anchor_xy: tuple[float, float]):
        if any(p.landmark == kind for p in land_provs):
            return
        avail = [p for p in pool if p.id not in used_landmarks]
        if not avail:
            avail = [p for p in land_provs if p.id not in used_landmarks]
        if not avail:
            return
        ax, ay = anchor_xy
        chosen = min(avail, key=lambda p: (p.center[0] / width - ax) ** 2 + (p.center[1] / height - ay) ** 2)
        chosen.landmark = kind
        chosen.landmark_name = LANDMARK_META[kind][0]
        if kind == "fortress":
            chosen.is_chokepoint = True
        elif kind == "granary":
            chosen.food_yield *= 2
        elif kind == "gold_port":
            chosen.gold_yield *= 2
        used_landmarks.add(chosen.id)

    assign_landmark("imperial_seat", [p for p in mainland_provs if p.terrain == "plains"] or mainland_provs, (0.48, 0.45))
    assign_landmark("granary", [p for p in mainland_provs if p.terrain in ("plains", "marsh")] or mainland_provs, (0.54, 0.56))
    assign_landmark("fortress", [p for p in mainland_provs if p.terrain in ("mountain", "hills")] or mainland_provs, (0.34, 0.56))
    assign_landmark("gold_port", [p for p in land_provs if p.is_port] or land_provs, (0.64, 0.58))

    # 8.6 Place 8 Scarce Strategic Resources (2 of each: horses, iron, salt, timber)
    used_resources: set[str] = set(used_landmarks)

    def assign_resources(kind: ResourceKind, pool: list[Province], count: int = 2):
        avail = [p for p in pool if p.id not in used_resources]
        if len(avail) < count:
            avail = [p for p in land_provs if p.id not in used_resources]
        if not avail:
            return
        pick_n = min(count, len(avail))
        idxs = rng.choice(len(avail), size=pick_n, replace=False)
        for i in idxs:
            p = avail[int(i)]
            p.resource = kind
            p.resource_name = RESOURCE_META[kind][0]
            if kind == "salt":
                p.gold_yield = int(round(p.gold_yield * 1.6))
            used_resources.add(p.id)

    assign_resources("horses", [p for p in mainland_provs if p.terrain in ("steppe", "desert")], 2)
    assign_resources("iron", [p for p in mainland_provs if p.terrain in ("mountain", "hills")], 2)
    assign_resources("salt", [p for p in land_provs if p.is_port], 2)
    assign_resources("timber", [p for p in land_provs if p.terrain in ("forest", "island")], 2)

    # 9. Truly Randomized Asymmetric Nation Placement across East-Asian grand regions
    # 8 well-spaced regional spawn slots, shuffled per seed so every nation spawns in genuinely different regions!
    region_slots = [
        (0.50, 0.45, "mainland"),    # Central Plains (中原)
        (0.45, 0.16, "mainland"),    # Northern Steppe (漠北)
        (0.28, 0.56, "mainland"),    # Southwest Mountains (巴蜀/藏东)
        (0.48, 0.72, "mainland"),    # Lingnan / South (江南岭南)
        (0.73, 0.34, "mainland"),    # Liaodong & Korea (辽东半岛)
        (0.89, 0.36, "main_island"), # Japanese Archipelago (东海群岛)
        (0.60, 0.28, "mainland"),    # North China / Bohai (燕云华北)
        (0.14, 0.32, "mainland"),    # Western Regions (西域大漠)
    ]
    slot_indices = [int(i) for i in rng.permutation(len(region_slots))]
    tier_target_size = {"strong": 6, "medium": 5, "weak": 3}

    selected_presets = NATION_PRESETS[:nation_count]
    used_provs: set[str] = set()
    nations: list[Nation] = []

    for idx, preset in enumerate(selected_presets):
        base_ax, base_ay, reg_pref = region_slots[slot_indices[idx]]
        # Add organic per-seed jitter so even the same region spawns different capitals
        ax = min(0.95, max(0.05, base_ax + float(rng.uniform(-0.045, 0.045))))
        ay = min(0.92, max(0.08, base_ay + float(rng.uniform(-0.045, 0.045))))
        target_size = tier_target_size.get(preset["tier"], 4)

        pool = main_island_provs if (reg_pref == "main_island" and main_island_provs) else mainland_provs
        avail = [p for p in pool if p.id not in used_provs]
        if not avail:
            avail = [p for p in land_provs if p.id not in used_provs]
        if not avail:
            break

        cap = min(avail, key=lambda p: (p.center[0] / width - ax) ** 2 + (p.center[1] / height - ay) ** 2)
        nid = f"nation_{idx + 1}"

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
            cand_nbs.sort(
                key=lambda p: math.hypot(p.center[0] - cap.center[0], p.center[1] - cap.center[1])
                * float(rng.uniform(0.85, 1.18))
            )
            for nb_p in cand_nbs:
                if len(owned) >= target_size:
                    break
                owned.append(nb_p)
                used_provs.add(nb_p.id)
                frontier.append(nb_p)

        cap.is_capital = True
        cap.development = min(95, cap.development + 15)
        cap.garrison += 1600

        for p in owned:
            p.owner_id = nid

        lx = round(sum(p.center[0] for p in owned) / len(owned), 1)
        ly = round(sum(p.center[1] for p in owned) / len(owned), 1)

        total_gold = sum(p.gold_yield for p in owned)
        total_food = sum(p.food_yield for p in owned)
        tier = preset["tier"]
        base_treasury = 1300 if tier == "strong" else (900 if tier == "medium" else 560)
        base_manpower = sum(p.garrison for p in owned) + (4200 if tier == "strong" else (2600 if tier == "medium" else 1300))

        nations.append(Nation(
            id=nid,
            name=preset["name"],
            short_name=preset["short"],
            archetype=preset["archetype"],
            tier=tier,
            color=preset["color"],
            capital_province_id=cap.id,
            treasury=base_treasury + total_gold * 10,
            food=1100 + total_food * 18,
            manpower=base_manpower,
            control=int(np.mean([p.control for p in owned])),
            unrest=int(np.mean([p.unrest for p in owned])),
            province_count=len(owned),
            label_pos=[lx, ly],
        ))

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
