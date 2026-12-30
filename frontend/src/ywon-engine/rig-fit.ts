// Посадка деталей облика на другое тело. Рецепты деталей (characters/skins.json) нарисованы в осях модели основной Ywon:
// «макушка на высоте 0,95», «плечо на 0,73». У другого персонажа (мужской Ignis) голова выше и уже, плечи шире и выше, поэтому
// деталь «как есть» тонет в голове или висит в воздухе. Здесь положение и размер детали пересчитываются по замеру тела самого
// персонажа: берутся вершины, чей главный вес у нужной кости, и по их габаритам строится точка привязки. Без числа «на глаз».
// Чистая математика на массивах: без three.js, годится и движку, и тестам.
import type { SkinAccessory, SkinV3 } from './shared-types.ts';

export type FitGroup = 'head' | 'neck' | 'shoulder';
export type Box = { min: SkinV3; max: SkinV3 };

/** Точка привязки части тела и её ширина (по x). */
export interface Anchor { p: SkinV3; w: number }

/** Подстройка по персонажу (character.json → rig_tune.attachments): множитель размера и сдвиг в осях модели после посадки. */
export interface FitTune { scale?: number; offset?: SkinV3 }
export type FitTuneMap = Partial<Record<FitGroup, FitTune>>;

/** Кости замера для каждой группы (по главному весу вершины). */
export const FIT_BONES: Record<FitGroup, string[]> = { head: ['head'], neck: ['neck'], shoulder: ['leftShoulder'] };

/** Какой группе принадлежит деталь, посаженная на кость; null — деталь не пересчитывается. */
export function fitGroupOf(bone: string): FitGroup | null {
  if (bone === 'head' || /^(left|right)Ear\d*$/.test(bone)) return 'head';
  if (bone === 'neck') return 'neck';
  if (/^(left|right)Shoulder$/.test(bone)) return 'shoulder';
  return null;
}

/** Точка привязки по габаритам: голова и плечо — верх по центру (деталь стоит сверху), шея — середина (ворот охватывает шею). */
export function anchorOfBox(b: Box, group: FitGroup): Anchor {
  const cx = (b.min[0] + b.max[0]) / 2, cy = (b.min[1] + b.max[1]) / 2, cz = (b.min[2] + b.max[2]) / 2;
  return { p: [cx, group === 'neck' ? cy : b.max[1], cz], w: b.max[0] - b.min[0] };
}

/** Доля наибольшей ширины, на которой кончается «макушка»: выше неё голова уже заметно уже самой широкой части (острый шлем), деталь там не стоит. */
export const DOME_TOP_FRAC = 0.6;

/**
 * Габариты вершин, у которых главный вес (из четырёх) приходится на одну из костей bones. null — таких вершин нет.
 * domeFrac — верх считается не по самой высокой вершине (у шлема это острая вершина-гребень), а по самой высокой высоте, где
 * сечение ещё не уже domeFrac от наибольшего: на куполе деталь сидит, а не висит над острием.
 */
export function boxOfBones(names: string[], positions: ArrayLike<number>, joints: ArrayLike<number>, weights: ArrayLike<number>, bones: string[], domeFrac?: number): Box | null {
  const want = new Set<number>();
  names.forEach((n, i) => { if (bones.includes(n)) want.add(i); });
  const lo: SkinV3 = [Infinity, Infinity, Infinity], hi: SkinV3 = [-Infinity, -Infinity, -Infinity];
  let n = 0;
  for (let v = 0; v < positions.length / 3; v++) {
    let best = 0;
    for (let q = 1; q < 4; q++) if (weights[v * 4 + q]! > weights[v * 4 + best]!) best = q;
    if (weights[v * 4 + best]! <= 0 || !want.has(joints[v * 4 + best]!)) continue;
    n++;
    for (let k = 0; k < 3; k++) { const x = positions[v * 3 + k]!; if (x < lo[k]!) lo[k] = x; if (x > hi[k]!) hi[k] = x; }
  }
  if (n < 8) return null;
  if (domeFrac) {
    // ширина (по x от центра) по поясам высоты; верх — выше всех поясов не уже domeFrac от наибольшего
    const bins = 40, h = (hi[1] - lo[1]) / bins, cx = (lo[0] + hi[0]) / 2, ext = new Float32Array(bins);
    for (let v = 0; v < positions.length / 3; v++) {
      let best = 0;
      for (let q = 1; q < 4; q++) if (weights[v * 4 + q]! > weights[v * 4 + best]!) best = q;
      if (weights[v * 4 + best]! <= 0 || !want.has(joints[v * 4 + best]!)) continue;
      const b = Math.min(bins - 1, Math.floor((positions[v * 3 + 1]! - lo[1]) / Math.max(h, 1e-9)));
      ext[b] = Math.max(ext[b]!, Math.abs(positions[v * 3]! - cx));
    }
    const wide = Math.max(...ext);
    for (let b = bins - 1; b >= 0; b--) if (ext[b]! >= wide * domeFrac) { hi[1] = lo[1] + (b + 1) * h; break; }
  }
  return { min: lo, max: hi };
}

/** Опорные замеры основной Ywon (в осях её модели): рецепты деталей нарисованы относительно них. Снято по ywon.glb тем же замером (сверяет tests/unit/male-character.test.ts). */
export const YWON_REF: Record<FitGroup, Box> = {
  head: { min: [-0.11, 0.789, -0.065], max: [0.11, 0.944, 0.054] },   // верх — купол (DOME_TOP_FRAC), не самая высокая вершина
  neck: { min: [-0.044, 0.761, -0.04], max: [0.044, 0.796, 0.024] },
  shoulder: { min: [0.005, 0.666, -0.051], max: [0.122, 0.781, 0.065] },
};

export interface FitFrame { ref: Anchor; tgt: Anchor; scale: number; offset: SkinV3 }

/** Посадка группы: размер — по отношению ширин, точка — привязка тела персонажа плюс подстройка. */
export function frameOf(group: FitGroup, target: Box, tune?: FitTune): FitFrame {
  const ref = anchorOfBox(YWON_REF[group], group), tgt = anchorOfBox(target, group);
  const scale = (tgt.w / ref.w) * (tune?.scale ?? 1);
  return { ref, tgt, scale, offset: tune?.offset ?? [0, 0, 0] };
}

/** Деталь на теле персонажа: центр переносится от привязки Ywon к привязке персонажа, размеры умножаются на масштаб посадки. */
export function fitAccessory(a: SkinAccessory, f: FitFrame): SkinAccessory {
  const at: SkinV3 = [0, 1, 2].map((k) => f.tgt.p[k]! + (a.at[k]! - f.ref.p[k]!) * f.scale + f.offset[k]!) as SkinV3;
  const size: SkinV3 = [a.size[0] * f.scale, a.size[1] * f.scale, a.size[2] * f.scale];
  return { ...a, at, size };
}

/** Посадка всего списка деталей по готовым посадкам групп; деталь без группы или без замера остаётся как есть. */
export function fitAccessories(list: SkinAccessory[] | undefined, frames: Partial<Record<FitGroup, FitFrame>>): SkinAccessory[] | undefined {
  if (!list) return list;
  return list.map((a) => { const g = fitGroupOf(a.bone), f = g ? frames[g] : undefined; return f ? fitAccessory(a, f) : a; });
}
