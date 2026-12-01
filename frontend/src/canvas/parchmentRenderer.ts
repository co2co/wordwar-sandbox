import { getAvatarImage, getSpriteImage, getUiImage, getWorldMapImage, type SpriteAssetKey } from '../assets/artAssets';
import type { BattleRecord, LayerMode, MapGraph, Nation, Province, TerrainType } from '../types/map';

const TERRAIN_COLORS: Record<TerrainType, string> = {
  plains: '#e3d9b8',
  hills: '#d6c69e',
  mountain: '#c6b699',
  forest: '#b4c599',
  marsh: '#a7bda3',
  steppe: '#cfd5a6',
  desert: '#e5ce9c',
  island: '#dfd1a8',
  sea: '#b2c1bc',
};

function traceRing(ctx: CanvasRenderingContext2D, ring: number[][]) {
  if (ring.length < 3) return;
  ctx.moveTo(ring[0][0], ring[0][1]);
  for (let i = 1; i < ring.length; i++) {
    ctx.lineTo(ring[i][0], ring[i][1]);
  }
  ctx.closePath();
}

function extractOuterBoundarySegments(provs: Province[]): [number, number, number, number][] {
  const edgeMap = new Map<string, { seg: [number, number, number, number]; count: number }>();
  const q = (v: number) => Math.round(v * 2) / 2;

  for (const prov of provs) {
    for (const ring of prov.rings) {
      if (ring.length < 3) continue;
      for (let i = 0; i < ring.length; i++) {
        const a = ring[i];
        const b = ring[(i + 1) % ring.length];
        const ax = q(a[0]);
        const ay = q(a[1]);
        const bx = q(b[0]);
        const by = q(b[1]);
        if (ax === bx && ay === by) continue;
        const ka = `${ax},${ay}`;
        const kb = `${bx},${by}`;
        const key = ka < kb ? `${ka}|${kb}` : `${kb}|${ka}`;
        const existing = edgeMap.get(key);
        if (existing) {
          existing.count += 1;
        } else {
          edgeMap.set(key, { seg: [a[0], a[1], b[0], b[1]], count: 1 });
        }
      }
    }
  }

  const outer: [number, number, number, number][] = [];
  for (const entry of edgeMap.values()) {
    if (entry.count === 1) {
      outer.push(entry.seg);
    }
  }
  return outer;
}

function hexToRgba(hex: string, alpha: number): string {
  const clean = hex.replace('#', '');
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function heatColor(value: number, lowRgb: [number, number, number], highRgb: [number, number, number], alpha = 0.72): string {
  const t = Math.max(0, Math.min(1, value / 100));
  const r = Math.round(lowRgb[0] + (highRgb[0] - lowRgb[0]) * t);
  const g = Math.round(lowRgb[1] + (highRgb[1] - lowRgb[1]) * t);
  const b = Math.round(lowRgb[2] + (highRgb[2] - lowRgb[2]) * t);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function getProvinceFill(prov: Province, layer: LayerMode, nationMap: Map<string, Nation>): string {
  if (prov.kind === 'sea') return 'transparent';
  if (layer === 'political') {
    if (!prov.owner_id) return 'rgba(227, 217, 184, 0.35)';
    const n = nationMap.get(prov.owner_id);
    return n ? hexToRgba(n.color, 0.54) : 'rgba(227, 217, 184, 0.35)';
  }
  if (layer === 'terrain') {
    return TERRAIN_COLORS[prov.terrain] ?? '#e3d9b8';
  }
  if (layer === 'development') {
    return heatColor(prov.development, [232, 224, 198], [198, 128, 38], 0.78);
  }
  if (layer === 'control') {
    return heatColor(prov.control, [224, 178, 146], [56, 134, 118], 0.75);
  }
  // unrest
  return heatColor(prov.unrest * 2.2, [196, 214, 184], [192, 68, 56], 0.78);
}

function drawInkSprite(
  ctx: CanvasRenderingContext2D,
  key: SpriteAssetKey,
  x: number,
  y: number,
  size: number,
  alpha = 0.92,
): boolean {
  const img = getSpriteImage(key);
  if (!img) return false;
  ctx.save();
  ctx.globalCompositeOperation = 'multiply';
  ctx.globalAlpha = alpha;
  ctx.drawImage(img, x - size / 2, y - size / 2, size, size);
  ctx.restore();
  return true;
}

function drawMountain(ctx: CanvasRenderingContext2D, x: number, y: number, size: number) {
  if (drawInkSprite(ctx, 'terrain_mountain', x, y - size * 0.1, size * 2.45, 0.88)) {
    return;
  }
  const half = size * 0.65;
  const h = size * 0.72;
  // Lit left slope
  ctx.beginPath();
  ctx.moveTo(x, y - h);
  ctx.lineTo(x - half, y + h * 0.35);
  ctx.lineTo(x + size * 0.08, y + h * 0.35);
  ctx.closePath();
  ctx.fillStyle = '#e7ddc4';
  ctx.fill();

  // Shaded right slope
  ctx.beginPath();
  ctx.moveTo(x, y - h);
  ctx.lineTo(x + size * 0.08, y + h * 0.35);
  ctx.lineTo(x + half, y + h * 0.35);
  ctx.closePath();
  ctx.fillStyle = '#b49e7c';
  ctx.fill();

  // Ink ridge outline
  ctx.beginPath();
  ctx.moveTo(x - half, y + h * 0.35);
  ctx.lineTo(x, y - h);
  ctx.lineTo(x + half, y + h * 0.35);
  ctx.moveTo(x, y - h);
  ctx.lineTo(x + size * 0.08, y + h * 0.35);
  ctx.strokeStyle = 'rgba(66, 52, 38, 0.78)';
  ctx.lineWidth = 1.25;
  ctx.stroke();
}

function drawForestCluster(ctx: CanvasRenderingContext2D, x: number, y: number, radius: number) {
  if (drawInkSprite(ctx, 'terrain_forest', x, y, radius * 2.5, 0.82)) {
    return;
  }
  const puffs: [number, number, number][] = [
    [0, 0, radius * 0.62],
    [-radius * 0.48, radius * 0.16, radius * 0.48],
    [radius * 0.46, radius * 0.14, radius * 0.5],
    [0, -radius * 0.36, radius * 0.45],
  ];
  ctx.fillStyle = 'rgba(116, 146, 86, 0.62)';
  ctx.strokeStyle = 'rgba(62, 82, 48, 0.62)';
  ctx.lineWidth = 1.1;
  ctx.beginPath();
  for (const [dx, dy, r] of puffs) {
    ctx.moveTo(x + dx + r, y + dy);
    ctx.arc(x + dx, y + dy, r, 0, Math.PI * 2);
  }
  ctx.fill();
  ctx.stroke();
}

function drawCastleIcon(ctx: CanvasRenderingContext2D, x: number, y: number, isCapital: boolean) {
  const spriteKey: SpriteAssetKey = isCapital ? 'city_capital' : 'city_fort';
  if (drawInkSprite(ctx, spriteKey, x, y - (isCapital ? 4 : 2), isCapital ? 40 : 28, 0.96)) {
    return;
  }
  const s = isCapital ? 7.5 : 5.2;
  ctx.save();
  ctx.fillStyle = isCapital ? '#f7f1df' : '#ede4cb';
  ctx.strokeStyle = '#3b2e22';
  ctx.lineWidth = 1.4;

  // Base fortress walls
  ctx.beginPath();
  ctx.rect(x - s, y - s * 0.55, s * 2, s * 1.15);
  ctx.fill();
  ctx.stroke();

  // Battlements
  const merlonW = (s * 2) / 5;
  for (let i = 0; i < 5; i += 2) {
    ctx.fillRect(x - s + i * merlonW, y - s * 0.95, merlonW, s * 0.4);
    ctx.strokeRect(x - s + i * merlonW, y - s * 0.95, merlonW, s * 0.4);
  }

  // Flag for capital
  if (isCapital) {
    ctx.beginPath();
    ctx.moveTo(x, y - s * 0.95);
    ctx.lineTo(x, y - s * 2.2);
    ctx.strokeStyle = '#3b2e22';
    ctx.lineWidth = 1.4;
    ctx.stroke();

    ctx.beginPath();
    ctx.moveTo(x, y - s * 2.2);
    ctx.lineTo(x + s * 1.1, y - s * 1.85);
    ctx.lineTo(x, y - s * 1.45);
    ctx.closePath();
    ctx.fillStyle = '#b93b32';
    ctx.fill();
    ctx.stroke();
  }
  ctx.restore();
}

function drawBattleArrow(ctx: CanvasRenderingContext2D, b: BattleRecord, animPhase = 0) {
  const [x2, y2] = b.to_pos;
  const origins: [number, number][] = [b.from_pos, ...(b.extra_from_pos ?? [])];

  const strokeColor = b.is_naval
    ? (b.captured ? '#1c5d85' : 'rgba(28, 93, 133, 0.72)')
    : (b.captured ? '#b82d20' : 'rgba(138, 62, 42, 0.72)');

  ctx.save();
  let drewAny = false;
  origins.forEach(([x1, y1], idx) => {
    const dx = x2 - x1;
    const dy = y2 - y1;
    const dist = Math.hypot(dx, dy);
    if (dist < 10) return;
    drewAny = true;

    // Slight curve control point (alternate slight bend for extra prongs so converging arrows stay distinct)
    const bend = idx === 0 ? 0.14 : (idx % 2 === 1 ? -0.14 : 0.18);
    const mx = (x1 + x2) * 0.5 - dy * bend;
    const my = (y1 + y2) * 0.5 + dx * bend;

    // Soft luminous under-glow for marching route
    ctx.setLineDash([]);
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.quadraticCurveTo(mx, my, x2, y2);
    ctx.strokeStyle = b.is_naval ? 'rgba(216, 240, 250, 0.45)' : 'rgba(255, 232, 184, 0.45)';
    ctx.lineWidth = b.captured ? 6.0 : 4.2;
    ctx.stroke();

    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.quadraticCurveTo(mx, my, x2, y2);
    ctx.strokeStyle = strokeColor;
    ctx.lineWidth = b.captured ? 3.2 : 2.1;
    if (!b.captured) {
      ctx.setLineDash([7, 5]);
      ctx.lineDashOffset = -(animPhase * 28);
    }
    ctx.stroke();

    // Animated marching gold spark along curve
    const t = (animPhase * 0.45 + idx * 0.18) % 1;
    const inv = 1 - t;
    const sx = inv * inv * x1 + 2 * inv * t * mx + t * t * x2;
    const sy = inv * inv * y1 + 2 * inv * t * my + t * t * y2;
    ctx.setLineDash([]);
    ctx.beginPath();
    ctx.arc(sx, sy, b.captured ? 3.4 : 2.5, 0, Math.PI * 2);
    ctx.fillStyle = '#fff5cc';
    ctx.fill();

    // Arrowhead at target
    const angle = Math.atan2(y2 - my, x2 - mx);
    const headLen = b.captured ? 12 : 9;
    ctx.beginPath();
    ctx.moveTo(x2, y2);
    ctx.lineTo(x2 - headLen * Math.cos(angle - 0.42), y2 - headLen * Math.sin(angle - 0.42));
    ctx.lineTo(x2 - headLen * Math.cos(angle + 0.42), y2 - headLen * Math.sin(angle + 0.42));
    ctx.closePath();
    ctx.fillStyle = strokeColor;
    ctx.fill();
  });

  // Pulsing beacon ring on captured city (drawn once at target)
  if (drewAny && b.captured) {
    const pulse = (animPhase * 0.8) % 1;
    ctx.setLineDash([]);
    ctx.beginPath();
    ctx.arc(x2, y2, 7.5 + pulse * 10, 0, Math.PI * 2);
    ctx.strokeStyle = `rgba(214, 150, 44, ${(1 - pulse) * 0.78})`;
    ctx.lineWidth = 2.2;
    ctx.stroke();
  }
  ctx.restore();
}

function drawMonarchSeal(
  ctx: CanvasRenderingContext2D,
  img: HTMLImageElement,
  x: number,
  y: number,
  radius: number,
  accentColor: string,
) {
  ctx.save();
  // Soft drop shadow on parchment
  ctx.shadowColor = 'rgba(42, 30, 18, 0.34)';
  ctx.shadowBlur = 7;
  ctx.shadowOffsetY = 2;

  // Outer parchment medallion rim
  ctx.beginPath();
  ctx.arc(x, y, radius + 3.2, 0, Math.PI * 2);
  ctx.fillStyle = '#f8f0dc';
  ctx.fill();

  ctx.shadowColor = 'transparent';

  // Faction-colored ring
  ctx.beginPath();
  ctx.arc(x, y, radius + 2.2, 0, Math.PI * 2);
  ctx.strokeStyle = accentColor;
  ctx.lineWidth = 2.6;
  ctx.stroke();

  // Clip & draw portrait (upper-center bias to keep head/face nicely framed)
  ctx.save();
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, Math.PI * 2);
  ctx.clip();
  const d = radius * 2;
  ctx.drawImage(img, x - radius, y - radius, d, d);
  ctx.restore();

  // Crisp antique ink inner outline
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, Math.PI * 2);
  ctx.strokeStyle = 'rgba(59, 46, 34, 0.72)';
  ctx.lineWidth = 1.2;
  ctx.stroke();
  ctx.restore();
}

const RESOURCE_SHORT: Record<string, string> = {
  horses: '马',
  iron: '铁',
  salt: '盐',
  timber: '木',
};

function drawLandmarkMedallion(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  label: string,
  kind?: string | null,
  animPhase = 0,
) {
  ctx.save();
  // Breathing soft golden aura behind wonder
  const auraR = 24 + Math.sin(animPhase * 2.4) * 3;
  const aura = ctx.createRadialGradient(x, y - 6, 3, x, y - 6, auraR);
  aura.addColorStop(0, 'rgba(232, 184, 72, 0.36)');
  aura.addColorStop(1, 'rgba(232, 184, 72, 0)');
  ctx.fillStyle = aura;
  ctx.beginPath();
  ctx.arc(x, y - 6, auraR, 0, Math.PI * 2);
  ctx.fill();

  const spriteKey = kind ? (`landmark_${kind}` as SpriteAssetKey) : null;
  const drewSprite = spriteKey ? drawInkSprite(ctx, spriteKey, x, y - 10, 48, 0.96) : false;

  if (!drewSprite) {
    // Fallback golden octagonal seal
    const cy = y - 16;
    const r = 7.5;
    ctx.beginPath();
    for (let i = 0; i < 8; i++) {
      const ang = (Math.PI / 4) * i + Math.PI / 8;
      const px = x + Math.cos(ang) * r;
      const py = cy + Math.sin(ang) * r;
      if (i === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    ctx.closePath();
    ctx.fillStyle = '#d49a2a';
    ctx.fill();
    ctx.strokeStyle = '#4e2f0e';
    ctx.lineWidth = 1.4;
    ctx.stroke();
  }

  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.font = '700 12px "Noto Serif SC", "Songti SC", serif';
  ctx.lineWidth = 3.4;
  ctx.strokeStyle = 'rgba(255, 248, 224, 0.95)';
  const labelY = drewSprite ? y - 34 : y - 29;
  ctx.strokeText(`★${label}`, x, labelY);
  ctx.fillStyle = '#8b2f14';
  ctx.fillText(`★${label}`, x, labelY);
  ctx.restore();
}

function drawCompassRose(ctx: CanvasRenderingContext2D, width: number, height: number) {
  const cx = width * 0.91;
  const cy = height * 0.84;
  const compassImg = getUiImage('compass_rose');
  if (compassImg) {
    const size = Math.min(width, height) * 0.17;
    ctx.save();
    ctx.globalCompositeOperation = 'multiply';
    ctx.globalAlpha = 0.78;
    ctx.drawImage(compassImg, cx - size / 2, cy - size / 2, size, size);
    ctx.restore();
    return;
  }

  // Fallback minimal hand-drawn vector compass if asset missing
  const r = 34;
  ctx.save();
  ctx.translate(cx, cy);
  ctx.strokeStyle = 'rgba(59, 46, 34, 0.42)';
  ctx.lineWidth = 1.2;
  ctx.beginPath();
  ctx.arc(0, 0, r, 0, Math.PI * 2);
  ctx.stroke();
  for (let i = 0; i < 4; i++) {
    ctx.rotate(Math.PI / 2);
    ctx.beginPath();
    ctx.moveTo(0, -r * 1.12);
    ctx.lineTo(5, 0);
    ctx.lineTo(0, 0);
    ctx.closePath();
    ctx.fillStyle = 'rgba(59, 46, 34, 0.5)';
    ctx.fill();
  }
  ctx.restore();
}

function drawOffmapFrontierMask(
  ctx: CanvasRenderingContext2D,
  map: MapGraph,
  hasWorldArt: boolean,
) {
  const { width, height } = map;
  const offmapZones = map.provinces.filter(
    (p) => p.kind === 'sea' && p.rings.length > 0 && p.neighbors.length === 0 && p.sea_neighbors.length === 0,
  );
  if (offmapZones.length === 0) return;

  ctx.save();
  if (!hasWorldArt) {
    // Fallback mode without ink world map: paint warm parchment wash over non-navigable zones
    ctx.beginPath();
    for (const z of offmapZones) {
      for (const ring of z.rings) {
        traceRing(ctx, ring);
      }
    }
    const grad = ctx.createLinearGradient(0, 0, width * 0.7, height);
    grad.addColorStop(0, '#ddd0b6');
    grad.addColorStop(0.5, '#d5c6a8');
    grad.addColorStop(1, '#c9be9f');
    ctx.fillStyle = grad;
    ctx.fill();
    ctx.strokeStyle = '#d6c8ac';
    ctx.lineWidth = 3.5;
    ctx.lineJoin = 'round';
    ctx.stroke();
  }

  // Subtle classical cartography labels for off-map frontier regions (deduplicated)
  const usedLabels = new Set<string>();
  for (const z of offmapZones) {
    const [cx, cy] = z.center;
    const nx = cx / width;
    const ny = cy / height;
    let label = '塞外边荒';
    if (ny < 0.34) {
      label = nx < 0.36 ? '西域大漠' : '漠北草原';
    } else if (nx < 0.38) {
      label = ny > 0.56 ? '昆仑雪岭' : '大漠戈壁';
    } else {
      label = '南疆瘴林';
    }
    if (usedLabels.has(label)) continue;
    usedLabels.add(label);

    ctx.save();
    ctx.font = 'italic 600 16px "Noto Serif SC", "Songti SC", serif';
    ctx.fillStyle = 'rgba(84, 66, 44, 0.38)';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(label, cx, cy);
    ctx.restore();
  }
  ctx.restore();
}

export function renderParchmentMap(
  ctx: CanvasRenderingContext2D,
  map: MapGraph,
  opts: {
    layer: LayerMode;
    showLabels: boolean;
    showRoutes: boolean;
    selectedProvinceId: string | null;
    selectedNationId?: string | null;
    hoveredProvinceId: string | null;
    zoom: number;
    battles?: BattleRecord[];
    animPhase?: number;
  },
) {
  const { width, height } = map;
  const nationMap = new Map<string, Nation>(map.nations.map((n) => [n.id, n]));
  const provMap = new Map<string, Province>(map.provinces.map((p) => [p.id, p]));
  const worldMapImg = getWorldMapImage();

  if (worldMapImg) {
    // === 真水墨古舆图模式（三层渲染：水墨画卷底层 + 轻薄淡彩势力晕染与外疆界中层 + 军政要素顶层） ===
    // 1. 底层：完整铺开 ComfyUI 精绘东亚青绿淡墨古舆图（彻底盖住程序网格与多边形海岸）
    ctx.drawImage(worldMapImg, 0, 0, width, height);

    // 1b. 原画已自带塞外大漠/雪岭/瘴林，此处仅叠印极淡的域外古卷标注
    drawOffmapFrontierMask(ctx, map, true);

    // 2. 中层 A：轻薄势力淡彩 / 热力晕染（multiply 融合，透出底下连绵山川、松林与大河）
    for (const prov of map.provinces) {
      if (prov.kind !== 'land' || prov.rings.length === 0) continue;
      let fill = 'transparent';
      if (opts.layer === 'political') {
        if (prov.owner_id) {
          const n = nationMap.get(prov.owner_id);
          if (n) fill = hexToRgba(n.color, 0.34);
        }
      } else if (opts.layer === 'terrain') {
        // 地形图层下直接展现纯净原画水墨山川
        fill = 'transparent';
      } else {
        fill = getProvinceFill(prov, opts.layer, nationMap);
      }

      if (fill !== 'transparent') {
        ctx.save();
        ctx.beginPath();
        for (const ring of prov.rings) {
          traceRing(ctx, ring);
        }
        ctx.globalCompositeOperation = 'multiply';
        ctx.fillStyle = fill;
        ctx.fill();
        ctx.restore();
      }

      // 仅当用户主动开启「路网/网格」开关时，淡淡显出内部省界虚线；平时彻底隐藏网格
      if (opts.showRoutes) {
        ctx.save();
        ctx.beginPath();
        for (const ring of prov.rings) {
          traceRing(ctx, ring);
        }
        ctx.strokeStyle = 'rgba(74, 58, 42, 0.26)';
        ctx.lineWidth = 0.95;
        ctx.setLineDash([4, 4]);
        ctx.stroke();
        ctx.restore();
      }
    }

    // 2b. 中层 B：各国柔和外围疆界墨线（只勾勒国家外轮廓，不切割内部山水）
    if (opts.layer === 'political') {
      for (const nation of map.nations) {
        if (nation.is_alive === false || nation.province_count <= 0) continue;
        const nProvs = map.provinces.filter(
          (p) => p.kind === 'land' && p.owner_id === nation.id && p.rings.length > 0,
        );
        if (nProvs.length === 0) continue;
        const outerSegs = extractOuterBoundarySegments(nProvs);
        if (outerSegs.length === 0) continue;
        ctx.save();
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';
        ctx.beginPath();
        for (const [x1, y1, x2, y2] of outerSegs) {
          ctx.moveTo(x1, y1);
          ctx.lineTo(x2, y2);
        }
        ctx.strokeStyle = 'rgba(248, 240, 218, 0.42)';
        ctx.lineWidth = 4.2;
        ctx.stroke();
        ctx.strokeStyle = hexToRgba(nation.color, 0.78);
        ctx.lineWidth = 2.0;
        ctx.stroke();
        ctx.restore();
      }
    }
  } else {
    // === 回退模式：程序化羊皮古卷渲染（当水墨底图尚未加载就绪或缺失时自动接管） ===
    // 1. Ocean parchment background + seamless antique sea chart texture overlay
    const oceanGrad = ctx.createRadialGradient(
      width * 0.68,
      height * 0.5,
      120,
      width * 0.5,
      height * 0.5,
      width * 0.85,
    );
    oceanGrad.addColorStop(0, '#c0ceca');
    oceanGrad.addColorStop(1, '#a6b7b2');
    ctx.fillStyle = oceanGrad;
    ctx.fillRect(0, 0, width, height);

    const oceanTile = getUiImage('ocean_tile');
    if (oceanTile) {
      const pat = ctx.createPattern(oceanTile, 'repeat');
      if (pat) {
        ctx.save();
        ctx.globalCompositeOperation = 'multiply';
        ctx.globalAlpha = 0.28;
        ctx.fillStyle = pat;
        ctx.fillRect(0, 0, width, height);
        ctx.restore();
      }
    }

    // Subtle cartographic sea graticule
    ctx.save();
    ctx.strokeStyle = 'rgba(65, 86, 84, 0.11)';
    ctx.lineWidth = 1;
    for (let gx = 160; gx < width; gx += 160) {
      ctx.beginPath();
      ctx.moveTo(gx, 0);
      ctx.lineTo(gx, height);
      ctx.stroke();
    }
    for (let gy = 160; gy < height; gy += 160) {
      ctx.beginPath();
      ctx.moveTo(0, gy);
      ctx.lineTo(width, gy);
      ctx.stroke();
    }
    ctx.restore();

    // 2. Concentric coastline water ripples (crisp Civ-Atlas style contour rings)
    const rippleSpecs: [number, string][] = [
      [32, 'rgba(84, 108, 104, 0.14)'],
      [22, 'rgba(84, 108, 104, 0.22)'],
      [13, 'rgba(76, 98, 94, 0.30)'],
      [6, 'rgba(66, 86, 82, 0.38)'],
    ];
    ctx.save();
    ctx.lineJoin = 'round';
    ctx.lineCap = 'round';
    for (const [lw, color] of rippleSpecs) {
      ctx.beginPath();
      for (const loop of map.coastline_loops) {
        traceRing(ctx, loop);
      }
      ctx.strokeStyle = color;
      ctx.lineWidth = lw;
      ctx.stroke();
    }
    ctx.restore();

    // 3. Base warm parchment landmass
    ctx.save();
    ctx.beginPath();
    for (const loop of map.coastline_loops) {
      traceRing(ctx, loop);
    }
    const landGrad = ctx.createLinearGradient(0, 0, width, height);
    landGrad.addColorStop(0, '#e5dcc1');
    landGrad.addColorStop(0.5, '#dfd4b5');
    landGrad.addColorStop(1, '#d7caa6');
    ctx.fillStyle = landGrad;
    ctx.fill();
    ctx.restore();

    // 4. Province thematic fills & internal dashed borders
    for (const prov of map.provinces) {
      if (prov.kind !== 'land' || prov.rings.length === 0) continue;
      ctx.save();
      ctx.beginPath();
      for (const ring of prov.rings) {
        traceRing(ctx, ring);
      }
      ctx.fillStyle = getProvinceFill(prov, opts.layer, nationMap);
      ctx.fill();

      ctx.strokeStyle = 'rgba(74, 58, 42, 0.34)';
      ctx.lineWidth = 1.1;
      ctx.setLineDash([4, 4]);
      ctx.stroke();
      ctx.restore();
    }

    // 4b. Seamless parchment fiber texture multiplied over landmass so colors soak into paper
    const parchmentTile = getUiImage('parchment_tile');
    if (parchmentTile) {
      const landPat = ctx.createPattern(parchmentTile, 'repeat');
      if (landPat) {
        ctx.save();
        ctx.beginPath();
        for (const loop of map.coastline_loops) {
          traceRing(ctx, loop);
        }
        ctx.clip();
        ctx.globalCompositeOperation = 'multiply';
        ctx.globalAlpha = 0.34;
        ctx.fillStyle = landPat;
        ctx.fillRect(0, 0, width, height);
        ctx.restore();
      }
    }

    // 5. Crisp dark ink coastlines
    ctx.save();
    ctx.beginPath();
    for (const loop of map.coastline_loops) {
      traceRing(ctx, loop);
    }
    ctx.strokeStyle = '#3b2f24';
    ctx.lineWidth = 2.4;
    ctx.lineJoin = 'round';
    ctx.stroke();
    ctx.restore();

    // 6. Winding rivers
    ctx.save();
    ctx.strokeStyle = '#5a829c';
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    for (const river of map.rivers) {
      if (river.length < 2) continue;
      ctx.beginPath();
      ctx.moveTo(river[0][0], river[0][1]);
      for (let i = 1; i < river.length - 1; i++) {
        const mx = (river[i][0] + river[i + 1][0]) * 0.5;
        const my = (river[i][1] + river[i + 1][1]) * 0.5;
        ctx.quadraticCurveTo(river[i][0], river[i][1], mx, my);
      }
      const last = river[river.length - 1];
      ctx.lineTo(last[0], last[1]);
      ctx.lineWidth = 2.3;
      ctx.stroke();
    }
    ctx.restore();

    // 7. Hand-drawn forest clusters, mountain peaks, and steppe/desert ink vignettes
    for (const f of map.forest_clusters) {
      drawForestCluster(ctx, f.x, f.y, f.radius);
    }
    for (const m of map.mountain_peaks) {
      drawMountain(ctx, m.x, m.y, m.size);
    }
    for (const prov of map.provinces) {
      if (prov.kind !== 'land' || prov.landmark) continue;
      if (prov.terrain === 'desert') {
        drawInkSprite(ctx, 'terrain_desert', prov.center[0], prov.center[1] - 4, 44, 0.78);
      } else if (prov.terrain === 'steppe') {
        drawInkSprite(ctx, 'terrain_steppe', prov.center[0], prov.center[1] - 4, 42, 0.76);
      }
    }
  }

  // 8. Optional strategic routes & sea lanes
  if (opts.showRoutes) {
    ctx.save();
    for (const edge of map.edges) {
      const a = provMap.get(edge.source);
      const b = provMap.get(edge.target);
      if (!a || !b) continue;
      ctx.beginPath();
      ctx.moveTo(a.center[0], a.center[1]);
      ctx.lineTo(b.center[0], b.center[1]);
      if (edge.kind === 'sea' || edge.kind === 'port') {
        ctx.strokeStyle = 'rgba(42, 88, 114, 0.38)';
        ctx.lineWidth = 1.4;
        ctx.setLineDash([6, 6]);
      } else if (edge.kind === 'mountain_pass') {
        ctx.strokeStyle = 'rgba(154, 62, 42, 0.58)';
        ctx.lineWidth = 1.8;
        ctx.setLineDash([3, 3]);
      } else {
        ctx.strokeStyle = 'rgba(90, 74, 52, 0.22)';
        ctx.lineWidth = 1;
        ctx.setLineDash([]);
      }
      ctx.stroke();
    }
    ctx.restore();
  }

  // 9a. Highlight entire selected nation territory (including enclaves/exclaves)
  if (opts.selectedNationId) {
    const nationProvs = map.provinces.filter(
      (p) => p.kind === 'land' && p.owner_id === opts.selectedNationId && p.rings.length > 0,
    );
    if (nationProvs.length > 0) {
      // Soft luminous fill over all owned provinces (mainland + exclaves)
      ctx.save();
      ctx.beginPath();
      for (const prov of nationProvs) {
        for (const ring of prov.rings) traceRing(ctx, ring);
      }
      ctx.fillStyle = 'rgba(255, 246, 196, 0.30)';
      ctx.fill();
      ctx.restore();

      // Crisp double-stroke outer border around every contiguous territory & exclave
      const outerSegs = extractOuterBoundarySegments(nationProvs);
      if (outerSegs.length > 0) {
        ctx.save();
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';
        ctx.beginPath();
        for (const [x1, y1, x2, y2] of outerSegs) {
          ctx.moveTo(x1, y1);
          ctx.lineTo(x2, y2);
        }
        ctx.strokeStyle = 'rgba(255, 245, 200, 0.88)';
        ctx.lineWidth = 6.4;
        ctx.stroke();

        ctx.strokeStyle = '#9c3d1e';
        ctx.lineWidth = 3.2;
        ctx.stroke();
        ctx.restore();
      }
    }
  }

  // 9b. Highlight selected / hovered province + reachable neighbors
  const activeId = opts.selectedProvinceId ?? opts.hoveredProvinceId;
  if (activeId) {
    const activeProv = provMap.get(activeId);
    if (activeProv) {
      // Subtle highlight on neighbors
      for (const nbId of [...activeProv.neighbors, ...activeProv.sea_neighbors]) {
        const nb = provMap.get(nbId);
        if (!nb) continue;
        ctx.save();
        ctx.beginPath();
        for (const ring of nb.rings) traceRing(ctx, ring);
        ctx.fillStyle = nb.kind === 'sea' ? 'rgba(64, 134, 168, 0.14)' : 'rgba(255, 240, 175, 0.22)';
        ctx.fill();
        ctx.restore();
      }
      // Crisp gold border on active province
      ctx.save();
      ctx.beginPath();
      for (const ring of activeProv.rings) traceRing(ctx, ring);
      ctx.fillStyle = 'rgba(255, 246, 200, 0.24)';
      ctx.fill();
      ctx.strokeStyle = '#9c3d1e';
      ctx.lineWidth = 2.8;
      ctx.stroke();
      ctx.restore();

      // 按需显路：当全局路网关闭时，悬停/选中某郡仅浮现与该郡直接相连的战路
      if (!opts.showRoutes) {
        ctx.save();
        for (const edge of map.edges) {
          if (edge.source !== activeProv.id && edge.target !== activeProv.id) continue;
          const a = provMap.get(edge.source);
          const b = provMap.get(edge.target);
          if (!a || !b) continue;
          ctx.beginPath();
          ctx.moveTo(a.center[0], a.center[1]);
          ctx.lineTo(b.center[0], b.center[1]);
          if (edge.kind === 'sea' || edge.kind === 'port') {
            ctx.strokeStyle = 'rgba(34, 96, 128, 0.62)';
            ctx.lineWidth = 1.8;
            ctx.setLineDash([6, 5]);
          } else if (edge.kind === 'mountain_pass') {
            ctx.strokeStyle = 'rgba(168, 52, 34, 0.82)';
            ctx.lineWidth = 2.4;
            ctx.setLineDash([4, 3]);
          } else {
            ctx.strokeStyle = 'rgba(104, 72, 42, 0.56)';
            ctx.lineWidth = 1.6;
            ctx.setLineDash([5, 4]);
          }
          ctx.stroke();
        }
        ctx.restore();
      }
    }
  }

  // 10. City / Fortress / Port Icons (skip base icon on landmark wonders which draw their own grand sprite)
  for (const prov of map.provinces) {
    if (prov.kind !== 'land' || prov.landmark) continue;
    const [cx, cy] = prov.center;
    if (prov.is_capital) {
      drawCastleIcon(ctx, cx, cy, true);
    } else if (prov.is_chokepoint) {
      drawCastleIcon(ctx, cx, cy, false);
    } else if (prov.is_port) {
      if (!drawInkSprite(ctx, 'city_port', cx, cy - 2, 26, 0.92)) {
        ctx.save();
        ctx.beginPath();
        ctx.arc(cx, cy, 4.2, 0, Math.PI * 2);
        ctx.fillStyle = '#f5eed8';
        ctx.strokeStyle = '#2d4b5a';
        ctx.lineWidth = 1.6;
        ctx.fill();
        ctx.stroke();
        ctx.restore();
      }
    } else {
      ctx.save();
      ctx.beginPath();
      ctx.arc(cx, cy, 3.0, 0, Math.PI * 2);
      ctx.fillStyle = '#f2e8cc';
      ctx.strokeStyle = '#5a4734';
      ctx.lineWidth = 1.2;
      ctx.fill();
      ctx.stroke();
      ctx.restore();
    }
  }

  // 11. Calligraphy Labels (Sea name, Nation names, Province names)
  if (opts.showLabels) {
    ctx.save();
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';

    // Sea Name placed cleanly in open southeastern ocean (avoiding Japan/Taiwan/Ryukyu)
    const spacedSea = map.sea_name.split('').join('  ');
    const seaLabelX = width * 0.84;
    const seaLabelY = height * 0.78;
    ctx.font = '600 32px "Noto Serif SC", "Songti SC", "STSong", serif';
    ctx.fillStyle = 'rgba(46, 84, 102, 0.80)';
    ctx.fillText(spacedSea, seaLabelX, seaLabelY);

    // Province labels (always visible for all land provinces when showLabels is on)
    for (const prov of map.provinces) {
      if (prov.kind !== 'land') continue;
      const [cx, cy] = prov.center;
      const fontSize = prov.is_capital ? 14 : 11.5;
      ctx.font = `${prov.is_capital ? '700' : '500'} ${fontSize}px "Noto Serif SC", "Songti SC", serif`;
      ctx.lineWidth = 3.2;
      ctx.strokeStyle = 'rgba(244, 236, 214, 0.88)';
      ctx.strokeText(prov.name, cx, cy + (prov.is_capital ? 17 : 14));
      ctx.fillStyle = prov.is_capital ? '#2b1e14' : '#4a3b2c';
      ctx.fillText(prov.name, cx, cy + (prov.is_capital ? 17 : 14));
      if (prov.landmark && prov.landmark_name) {
        drawLandmarkMedallion(ctx, cx, cy, prov.landmark_name, prov.landmark, opts.animPhase ?? 0);
      } else if (prov.resource && RESOURCE_SHORT[prov.resource]) {
        ctx.save();
        ctx.font = '700 10px "Noto Serif SC", "Songti SC", serif';
        ctx.fillStyle = '#35666e';
        ctx.strokeStyle = 'rgba(255, 250, 236, 0.92)';
        ctx.lineWidth = 2.6;
        const rTag = `[${RESOURCE_SHORT[prov.resource]}]`;
        ctx.strokeText(rTag, cx, cy - 12);
        ctx.fillText(rTag, cx, cy - 12);
        ctx.restore();
      }
    }

    // Large Nation names + optional Monarch portrait seal (alive nations only)
    for (const nation of map.nations) {
      if (nation.is_alive === false || nation.province_count <= 0) continue;
      const [lx, ly] = nation.label_pos;
      const avatarImg = getAvatarImage(nation.id);
      if (avatarImg) {
        drawMonarchSeal(ctx, avatarImg, lx, ly - 52, 17, nation.color);
      }
      ctx.font = '700 34px "Noto Serif SC", "Kaiti SC", "STKaiti", "Songti SC", serif';
      ctx.lineWidth = 5;
      ctx.strokeStyle = 'rgba(245, 238, 218, 0.82)';
      ctx.strokeText(nation.short_name, lx, ly - 18);
      ctx.fillStyle = '#2c2017';
      ctx.fillText(nation.short_name, lx, ly - 18);
    }
    ctx.restore();
  }

  // 11b. Antique hand-drawn cartographic compass rose in open sea corner
  drawCompassRose(ctx, width, height);

  // 12. Battle & March Arrows for current quarter
  if (opts.battles && opts.battles.length > 0) {
    for (const b of opts.battles) {
      drawBattleArrow(ctx, b, opts.animPhase ?? 0);
    }
  }

  // 13. Subtle aged parchment vignette framing the map scroll
  ctx.save();
  const vig = ctx.createRadialGradient(
    width * 0.5,
    height * 0.5,
    Math.min(width, height) * 0.36,
    width * 0.5,
    height * 0.5,
    Math.max(width, height) * 0.72,
  );
  vig.addColorStop(0, 'rgba(60, 44, 24, 0)');
  vig.addColorStop(1, 'rgba(54, 40, 24, 0.16)');
  ctx.fillStyle = vig;
  ctx.fillRect(0, 0, width, height);
  ctx.restore();
}

function pointInRing(x: number, y: number, ring: number[][]): boolean {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const xi = ring[i][0];
    const yi = ring[i][1];
    const xj = ring[j][0];
    const yj = ring[j][1];
    const intersect = yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi + 1e-9) + xi;
    if (intersect) inside = !inside;
  }
  return inside;
}

export function findProvinceAtPoint(map: MapGraph, x: number, y: number): Province | null {
  // Check land provinces first so islands/coasts win over sea zones
  for (const prov of map.provinces) {
    if (prov.kind !== 'land') continue;
    for (const ring of prov.rings) {
      if (pointInRing(x, y, ring)) return prov;
    }
  }
  for (const prov of map.provinces) {
    if (prov.kind !== 'sea') continue;
    for (const ring of prov.rings) {
      if (pointInRing(x, y, ring)) return prov;
    }
  }
  return null;
}
