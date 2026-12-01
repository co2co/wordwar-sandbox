import type { SceneAssetKey } from '../assets/artAssets';
import type { LayerMode, SeasonType } from '../types/map';

export const LAYER_TABS: { key: LayerMode; label: string }[] = [
  { key: 'political', label: '国家' },
  { key: 'terrain', label: '地形' },
  { key: 'development', label: '发展度' },
  { key: 'control', label: '控制力' },
  { key: 'unrest', label: '动荡度' },
];

export const SEASON_CN: Record<SeasonType, string> = {
  spring: '春季',
  summer: '夏季',
  autumn: '秋季',
  winter: '冬季',
};

export const SEASON_HINT: Record<SeasonType, string> = {
  spring: '春耕开垦 · 农产丰盈宜休养',
  summer: '盛夏通航 · 海贸与远征顺畅',
  autumn: '秋收粮足 · 大军南征北战黄金季',
  winter: '雪封险关 · 易守难攻行军耗损',
};

export const SEASON_SCENE_KEY: Record<SeasonType, SceneAssetKey> = {
  spring: 'season_spring',
  summer: 'season_summer',
  autumn: 'season_autumn',
  winter: 'season_winter',
};

export const EVENT_SCENE_META: Record<string, { scene: SceneAssetKey; seal: string; priority: number }> = {
  elimination: { scene: 'event_elimination', seal: '王朝覆灭', priority: 8 },
  schism: { scene: 'event_schism', seal: '藩镇割据', priority: 7 },
  council: { scene: 'event_council', seal: '沧澜会盟', priority: 6 },
  betrayal: { scene: 'event_betrayal', seal: '密约背刺', priority: 5 },
  capture: { scene: 'event_capture_capital', seal: '名城易主', priority: 4 },
  succession: { scene: 'event_succession', seal: '国丧易主', priority: 3 },
  hero: { scene: 'event_hero', seal: '名将风云', priority: 2 },
  narrative: { scene: 'event_narrative', seal: '天道大势', priority: 1 },
};

export const TERRAIN_CN: Record<string, string> = {
  plains: '平原沃土',
  hills: '丘陵高地',
  mountain: '险峻山地',
  forest: '茂密林地',
  marsh: '水网泽国',
  steppe: '万里草原',
  desert: '大漠戈壁',
  island: '海岛要地',
  sea: '可航海域',
};

export const TIER_CN: Record<string, string> = {
  strong: '强国',
  medium: '中强',
  weak: '弱国',
};

export const LAW_CN: Record<string, string> = {
  conscription: '全民兵役',
  elite_army: '精锐募兵',
  agrarian_focus: '重农屯田',
  maritime_trade: '海贸重商',
  iron_rule: '严刑集权',
  light_tax: '轻徭减负',
};

export const BLD_CN: Record<string, string> = {
  granary: '大粮仓',
  armory: '兵工坊',
  shipyard: '深水船坞',
  relay_station: '枢密驿站',
};

export const TRAIT_CN: Record<string, { name: string; desc: string; negative?: boolean }> = {
  bellicose: { name: '好战尚武', desc: '进攻战力+10%，每季动荡+1' },
  benevolent: { name: '仁厚爱民', desc: '每季动荡-2、控制力+1' },
  suspicious: { name: '生性多疑', desc: '遇背刺动荡减半，对外谨慎' },
  ambitious: { name: '雄才大略', desc: '钱粮产出+8%，渴望扩张' },
  cautious: { name: '老成持重', desc: '守城战力+12%，稳健守成' },
  mercantile: { name: '精于算计', desc: '钱财收入+12%，善算筹码' },
  honorable: { name: '重诺守信', desc: '履约信誉恢复加倍、控制力+1' },
  treacherous: { name: '权谋善变', desc: '背刺惩罚减半，为利可随时翻脸', negative: true },
  tyrannical: { name: '残暴不仁', desc: '每季动荡+3、名将忠诚-2，极易逼反与割据', negative: true },
  extravagant: { name: '奢靡无度', desc: '每季赋税净损-15%，挥霍国库易铤而走险', negative: true },
  paranoid_purger: { name: '猜忌功臣', desc: '麾下名将每季忠诚-3，极易被敌国挖角叛逃', negative: true },
  indecisive: { name: '优柔寡断', desc: '进攻战力-10%，临阵迟疑易错失良机或爽约', negative: true },
  reckless: { name: '穷兵黩武', desc: '进攻+8%但守城-12%、动荡+2，易打空家底崩盘', negative: true },
  vengeful: { name: '睚眦必报', desc: '进攻战力+10%、动荡+1，记恨宿敌极难讲和', negative: true },
  corrupt: { name: '宠信奸佞', desc: '每季控制力-2、赋税-12%，朝纲败坏边疆失控', negative: true },
  timid: { name: '怯懦畏战', desc: '进攻战力-14%、守城+5%，面对强敌易求和退让', negative: true },
};

export const TTS_VOICES = [
  { id: 'zh-CN-YunjianNeural', label: '云健（沉稳古史男声）' },
  { id: 'zh-CN-YunxiNeural', label: '云希（清朗说书男声）' },
  { id: 'zh-CN-YunyangNeural', label: '云扬（播音战报男声）' },
  { id: 'zh-CN-XiaoxiaoNeural', label: '晓晓（温润叙事女声）' },
  { id: 'zh-CN-liaoning-XiaobeiNeural', label: '晓北（爽朗评书女声）' },
];
