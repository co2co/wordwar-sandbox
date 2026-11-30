/**
 * 前端离线静态美术资产异步加载器（零阻塞首屏 + 订阅重绘 + 缺失静默回退）。
 *
 * 遵循《本地ComfyUI离线美术资产生成与前端注入的设计规范与项目接入逻辑》：
 * - 所有路径按稳定主键 id 绑定，不依赖中文显示名
 * - 永不阻塞首屏渲染；每加载就绪一张即通知订阅者轻量重绘
 * - 任意资产缺失时静默忽略、零控制台报错，自动回退至程序化手绘视觉
 */

export type UiAssetKey = 'parchment_tile' | 'ocean_tile' | 'compass_rose';

export type SpriteAssetKey =
  | 'city_capital'
  | 'city_fort'
  | 'city_port'
  | 'terrain_mountain'
  | 'terrain_forest'
  | 'terrain_desert'
  | 'terrain_steppe'
  | 'landmark_fortress'
  | 'landmark_granary'
  | 'landmark_gold_port'
  | 'landmark_imperial_seat';

export type SceneAssetKey =
  | 'season_spring'
  | 'season_summer'
  | 'season_autumn'
  | 'season_winter'
  | 'hegemony_victory'
  | 'event_council'
  | 'event_betrayal'
  | 'event_succession'
  | 'event_schism'
  | 'event_hero'
  | 'event_narrative';

const avatarImages = new Map<string, HTMLImageElement>();
const uiImages = new Map<UiAssetKey, HTMLImageElement>();
const spriteImages = new Map<SpriteAssetKey, HTMLImageElement>();
const sceneImages = new Map<SceneAssetKey, HTMLImageElement>();
let worldMapImage: HTMLImageElement | null = null;
const requestedUrls = new Set<string>();
const listeners = new Set<() => void>();

let coreBooted = false;

function notify() {
  listeners.forEach((fn) => {
    try {
      fn();
    } catch {
      // ignore subscriber error
    }
  });
}

function loadAsync(url: string, onOk: (img: HTMLImageElement) => void) {
  if (requestedUrls.has(url)) return;
  requestedUrls.add(url);
  const img = new Image();
  img.decoding = 'async';
  img.onload = () => {
    if (img.naturalWidth > 0) {
      onOk(img);
      notify();
    }
  };
  img.onerror = () => {
    // 缺失静默回退，不抛错、不污染控制台
  };
  img.src = url;
}

function bootCoreAssets() {
  if (coreBooted) return;
  coreBooted = true;

  const uiKeys: UiAssetKey[] = ['parchment_tile', 'ocean_tile', 'compass_rose'];
  for (const key of uiKeys) {
    loadAsync(`/assets/ui/${key}.webp`, (img) => uiImages.set(key, img));
  }

  const spriteKeys: SpriteAssetKey[] = [
    'city_capital',
    'city_fort',
    'city_port',
    'terrain_mountain',
    'terrain_forest',
    'terrain_desert',
    'terrain_steppe',
    'landmark_fortress',
    'landmark_granary',
    'landmark_gold_port',
    'landmark_imperial_seat',
  ];
  for (const key of spriteKeys) {
    loadAsync(`/assets/sprites/${key}.webp`, (img) => spriteImages.set(key, img));
  }

  const sceneKeys: SceneAssetKey[] = [
    'season_spring',
    'season_summer',
    'season_autumn',
    'season_winter',
    'hegemony_victory',
    'event_council',
    'event_betrayal',
    'event_succession',
    'event_schism',
    'event_hero',
    'event_narrative',
  ];
  for (const key of sceneKeys) {
    loadAsync(`/assets/scenes/${key}.webp`, (img) => sceneImages.set(key, img));
  }

  loadAsync('/assets/avatars/chronicler.webp', (img) => avatarImages.set('chronicler', img));
  loadAsync('/assets/maps/east_asia_ink_v1.webp', (img) => {
    worldMapImage = img;
  });
}

export function ensureAvatarPreloaded(entityIds: string[]) {
  bootCoreAssets();
  for (const id of entityIds) {
    if (!id) continue;
    loadAsync(`/assets/avatars/${encodeURIComponent(id)}.webp`, (img) => avatarImages.set(id, img));
  }
}

export function subscribeArtAssets(entityIds: string[], onUpdate: () => void): () => void {
  listeners.add(onUpdate);
  ensureAvatarPreloaded(entityIds);
  return () => {
    listeners.delete(onUpdate);
  };
}

export function getAvatarImage(entityId: string): HTMLImageElement | undefined {
  return avatarImages.get(entityId);
}

export function getUiImage(key: UiAssetKey): HTMLImageElement | undefined {
  return uiImages.get(key);
}

export function getSpriteImage(key: SpriteAssetKey): HTMLImageElement | undefined {
  return spriteImages.get(key);
}

export function getSceneImage(key: SceneAssetKey): HTMLImageElement | undefined {
  return sceneImages.get(key);
}

export function getWorldMapImage(): HTMLImageElement | null {
  return worldMapImage;
}

export function getAvatarUrl(entityId: string): string {
  return `/assets/avatars/${encodeURIComponent(entityId)}.webp`;
}

export function getSceneUrl(key: SceneAssetKey): string {
  return `/assets/scenes/${key}.webp`;
}
