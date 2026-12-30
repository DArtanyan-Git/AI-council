// Сборка клипов Ywon из рецептов: ключевые позы кодом (руки — по целям кисти через обратную кинематику), зеркало,
// размах, темп, смесь с готовым клипом. Из одного набора рецептов получаются десятки вариантов поверх 15 клипов модели.
// Всё считается из позы покоя скелета; результат — обычные AnimationClip, их играет миксер движка и проверяет приёмка.
import * as THREE from 'three-ywon';

export type Side = 'left' | 'right';
const SIDES: Side[] = ['left', 'right'];

/**
 * Поза руки: цель запястья относительно плеча в длинах руки; оси общие для обеих рук: x — наружу от тела,
 * y — вверх, z — вперёд (к зрителю). В покое рука висит примерно в (0,47; −0,87; −0,05).
 */
export interface ArmKey {
  hand: [number, number, number];
  /** Куда смотрит локоть (направление подсказки, те же оси); по умолчанию вниз-наружу-назад. */
  pole?: [number, number, number];
}

export interface PoseKey {
  /** Момент 0…1 от длительности клипа. */
  t: number;
  /**
   * Добавочные повороты костей от позы покоя, градусы XYZ в осях родителя (мировых для верха тела):
   * +x — вперёд (кивок), +y — влево по лицу Ywon (на экране вправо), +z — наклон к её правому плечу.
   */
  r?: Record<string, [number, number, number]>;
  arm?: Partial<Record<Side, ArmKey>>;
}

export interface ClipRecipe {
  id: string;
  /** Роль в пуле вариантов: idle, listen, think, talk, work, success, error, wave, sleep, point, confirm, easter. */
  role: string;
  duration: number;
  loop: boolean;
  /** Ключевые позы; пусто — клип целиком выводится из from. */
  keys?: PoseKey[];
  /** Клип, чьи дорожки остаются у костей, которых рецепт не трогает (по умолчанию idle_hover). */
  base?: string;
  /** Вывести из готового клипа или рецепта: зеркало, размах, темп, сдвиг по фазе (доля цикла). */
  from?: string;
  mirror?: boolean;
  amp?: number;
  speed?: number;
  phase?: number;
  /** Что допустимо касанием: head (рука у лица и головы), body. Приёмка не считает это проникновением. */
  contact?: ('head' | 'body')[];
  /** Вес в пуле (по умолчанию 1); редкие «пасхалки» — малым весом. */
  weight?: number;
  rare?: boolean;
  /** Лицо во время клипа (ключ из face_atlas.json). */
  face?: string;
}

const KEY_FPS = 24;

const vec3 = (a: [number, number, number]) => new THREE.Vector3(a[0], a[1], a[2]);

/** Поворот → вектор вращения (ось × угол, кратчайший путь) и обратно. */
function toRotVec(q: THREE.Quaternion, out = new THREE.Vector3()): THREE.Vector3 {
  const w = q.w < 0 ? -1 : 1, x = q.x * w, y = q.y * w, z = q.z * w, s = Math.hypot(x, y, z);
  if (s < 1e-9) return out.set(0, 0, 0);
  const ang = 2 * Math.atan2(s, q.w * w);
  return out.set(x / s * ang, y / s * ang, z / s * ang);
}
function fromRotVec(v: THREE.Vector3, out = new THREE.Quaternion()): THREE.Quaternion {
  const a = v.length();
  return a < 1e-9 ? out.set(0, 0, 0, 1) : out.setFromAxisAngle(v.clone().divideScalar(a), a);
}

/** Эрмитов сплайн Катмулла — Рома по времени: непрерывная скорость в ключах, без «стоп-кадров». */
function spline(times: number[], vals: THREE.Vector3[], t: number, loop: boolean, D: number, out: THREE.Vector3): THREE.Vector3 {
  const n = times.length;
  if (n === 1) return out.copy(vals[0]!);
  let k = 0;
  while (k < n - 2 && t >= times[k + 1]!) k++;
  const idx = (i: number): { t: number; v: THREE.Vector3 } => {
    if (i >= 0 && i < n) return { t: times[i]!, v: vals[i]! };
    if (!loop) return i < 0 ? { t: times[0]!, v: vals[0]! } : { t: times[n - 1]!, v: vals[n - 1]! };
    // цикл: последний ключ совпадает с первым, поэтому соседи берутся через n − 1
    return i < 0 ? { t: times[n - 2 + (i + 1)]! - D, v: vals[n - 2 + (i + 1)]! } : { t: times[i - (n - 1) + 1]! + D, v: vals[i - (n - 1) + 1]! };
  };
  const p0 = idx(k - 1), p1 = idx(k), p2 = idx(k + 1), p3 = idx(k + 2);
  const dt = Math.max(1e-6, p2.t - p1.t), u = Math.min(1, Math.max(0, (t - p1.t) / dt));
  const tangent = (a: { t: number; v: THREE.Vector3 }, b: { t: number; v: THREE.Vector3 }) => b.v.clone().sub(a.v).divideScalar(Math.max(1e-6, b.t - a.t));
  const m1 = tangent(p0, p2), m2 = tangent(p1, p3);
  const u2 = u * u, u3 = u2 * u;
  const h00 = 2 * u3 - 3 * u2 + 1, h10 = u3 - 2 * u2 + u, h01 = -2 * u3 + 3 * u2, h11 = u3 - u2;
  return out.set(0, 0, 0).addScaledVector(p1.v, h00).addScaledVector(m1, h10 * dt).addScaledVector(p2.v, h01).addScaledVector(m2, h11 * dt);
}

export class ClipFactory {
  private bones: Record<string, THREE.Bone> = {};
  private rest: Record<string, THREE.Quaternion> = {};
  private restPos: Record<string, THREE.Vector3> = {};
  private clips = new Map<string, THREE.AnimationClip>();
  private recipes = new Map<string, ClipRecipe>();
  private building = new Set<string>();

  private readonly root: THREE.Object3D;
  constructor(root: THREE.Object3D, base: THREE.AnimationClip[]) {
    this.root = root;
    root.traverse((o) => { if ((o as THREE.Bone).isBone) { const b = o as THREE.Bone; this.bones[b.name] = b; this.rest[b.name] = b.quaternion.clone(); this.restPos[b.name] = b.position.clone(); } });
    for (const c of base) this.clips.set(c.name, c);
  }

  /** Готовый клип (модельный или собранный) по имени. */
  get(id: string): THREE.AnimationClip | undefined { return this.clips.get(id); }
  all(): THREE.AnimationClip[] { return [...this.clips.values()]; }
  /** Длина руки (плечо → локоть → запястье), м. */
  armLength(side: Side): number {
    const b = this.bones;
    const S = b[`${side}UpperArm`]!.getWorldPosition(new THREE.Vector3()), E = b[`${side}LowerArm`]!.getWorldPosition(new THREE.Vector3()), H = b[`${side}Hand`]!.getWorldPosition(new THREE.Vector3());
    return S.distanceTo(E) + E.distanceTo(H);
  }

  /** Собрать все рецепты (порядок любой: «from» разрешается сам). Возвращает собранные клипы. */
  buildAll(recipes: ClipRecipe[]): THREE.AnimationClip[] {
    for (const r of recipes) this.recipes.set(r.id, r);
    const out: THREE.AnimationClip[] = [];
    for (const r of recipes) out.push(this.build(r.id));
    return out;
  }

  build(id: string): THREE.AnimationClip {
    const have = this.clips.get(id);
    if (have) return have;
    const r = this.recipes.get(id);
    if (!r) throw new Error(`нет клипа или рецепта ${id}`);
    if (this.building.has(id)) throw new Error(`рецепт ${id}: цикл в from`);
    this.building.add(id);
    let clip: THREE.AnimationClip;
    if (r.from) clip = this.derive(r, this.build(r.from));
    else clip = this.fromKeys(r);
    this.building.delete(id);
    this.clips.set(id, clip);
    return clip;
  }

  // ---------- производные ----------

  private derive(r: ClipRecipe, src: THREE.AnimationClip): THREE.AnimationClip {
    let tracks = src.tracks.map((t) => t.clone());
    if (r.mirror) tracks = tracks.map((t) => this.mirrorTrack(t));
    if (r.amp !== undefined && r.amp !== 1) tracks = tracks.map((t) => this.ampTrack(t, r.amp!));
    const baseDur = src.duration > 0 ? src.duration : Math.max(...tracks.map((t) => t.times[t.times.length - 1] ?? 0));
    const dur = r.duration || baseDur, k = (dur / baseDur) / (r.speed ?? 1);
    const D = baseDur * k;
    tracks = tracks.map((t) => { const times = Array.from(t.times, (x) => x * k); t.times = new Float32Array(times); return t; });
    if (r.phase) tracks = tracks.map((t) => this.shiftTrack(t, r.phase! * D, D));
    return new THREE.AnimationClip(r.id, D, tracks);
  }

  private swap(name: string): string { return name.startsWith('left') ? 'right' + name.slice(4) : name.startsWith('right') ? 'left' + name.slice(5) : name; }

  /** Зеркало: кости левой и правой стороны меняются местами; поворот q → (x, −y, −z, w), смещение (x, y, z) → (−x, y, z). */
  private mirrorTrack(t: THREE.KeyframeTrack): THREE.KeyframeTrack {
    const dot = t.name.lastIndexOf('.'), bone = this.swap(t.name.slice(0, dot)), prop = t.name.slice(dot + 1);
    const v = Array.from(t.values);
    if (prop === 'quaternion') for (let i = 0; i < v.length; i += 4) { v[i + 1] = -v[i + 1]!; v[i + 2] = -v[i + 2]!; }
    else if (prop === 'position') for (let i = 0; i < v.length; i += 3) v[i] = -v[i]!;
    const T = prop === 'quaternion' ? THREE.QuaternionKeyframeTrack : THREE.VectorKeyframeTrack;
    const out = new T(`${bone}.${prop}`, Array.from(t.times), v);
    out.setInterpolation(t.getInterpolation());
    return out;
  }

  /** Размах: поворот и смещение от позы покоя умножаются на k. */
  private ampTrack(t: THREE.KeyframeTrack, k: number): THREE.KeyframeTrack {
    const dot = t.name.lastIndexOf('.'), bone = t.name.slice(0, dot), prop = t.name.slice(dot + 1);
    const v = Array.from(t.values);
    if (prop === 'quaternion' && this.rest[bone]) {
      const rest = this.rest[bone]!, cur = new THREE.Quaternion(), q = new THREE.Quaternion();
      for (let i = 0; i < v.length; i += 4) { cur.fromArray(v, i); q.copy(rest).slerp(cur, k); q.toArray(v, i); }
    } else if (prop === 'position' && this.restPos[bone]) {
      const rp = this.restPos[bone]!;
      for (let i = 0; i < v.length; i += 3) { v[i] = rp.x + (v[i]! - rp.x) * k; v[i + 1] = rp.y + (v[i + 1]! - rp.y) * k; v[i + 2] = rp.z + (v[i + 2]! - rp.z) * k; }
    }
    const T = prop === 'quaternion' ? THREE.QuaternionKeyframeTrack : THREE.VectorKeyframeTrack;
    const out = new T(t.name, Array.from(t.times), v);
    out.setInterpolation(t.getInterpolation());
    return out;
  }

  /** Сдвиг по фазе для цикла: дорожка пересэмплируется со сдвигом начала. */
  private shiftTrack(t: THREE.KeyframeTrack, shift: number, D: number): THREE.KeyframeTrack {
    const n = Math.max(2, Math.round(D * KEY_FPS)), size = t.getValueSize(), times: number[] = [], vals: number[] = [];
    const interp = t.createInterpolant() as unknown as { evaluate(t: number): ArrayLike<number> };
    for (let i = 0; i <= n; i++) { const tt = (i / n) * D; times.push(tt); const src = interp.evaluate(((tt + shift) % D + D) % D); for (let k = 0; k < size; k++) vals.push(src[k]!); }
    const T = t.name.endsWith('.quaternion') ? THREE.QuaternionKeyframeTrack : THREE.VectorKeyframeTrack;
    return new T(t.name, times, vals);
  }

  // ---------- по ключевым позам ----------

  private poseAt(key: PoseKey, qs: Map<string, THREE.Quaternion>): void {
    const bones = this.bones;
    for (const [n, b] of Object.entries(bones)) b.quaternion.copy(this.rest[n]!);
    if (key.r) {
      for (const [n, e] of Object.entries(key.r)) {
        const b = bones[n]; if (!b) throw new Error(`нет кости ${n}`);
        const d = new THREE.Quaternion().setFromEuler(new THREE.Euler(THREE.MathUtils.degToRad(e[0]), THREE.MathUtils.degToRad(e[1]), THREE.MathUtils.degToRad(e[2]), 'XYZ'));
        b.quaternion.copy(this.rest[n]!);
        // дельта задана в осях родителя: q = d · rest
        b.quaternion.premultiply(d);
      }
    }
    this.root.updateMatrixWorld(true);
    for (const side of SIDES) {
      const a = key.arm?.[side]; if (!a) continue;
      this.reach(side, a);
    }
    for (const n of Object.keys(bones)) qs.set(n, bones[n]!.quaternion.clone());
  }

  /** Двухзвенная обратная кинематика: запястье в цель (в длинах руки от плеча), локоть по подсказке. */
  private reach(side: Side, a: ArmKey): void {
    const sgn = side === 'left' ? 1 : -1, b = this.bones;
    const up = b[`${side}UpperArm`]!, lo = b[`${side}LowerArm`]!, ha = b[`${side}Hand`]!;
    const S = up.getWorldPosition(new THREE.Vector3()), E = lo.getWorldPosition(new THREE.Vector3()), H = ha.getWorldPosition(new THREE.Vector3());
    const la = S.distanceTo(E), lb = E.distanceTo(H), L = la + lb;
    const rel = new THREE.Vector3(a.hand[0] * sgn, a.hand[1], a.hand[2]).multiplyScalar(L);
    let d = rel.length(); const u = rel.clone().divideScalar(Math.max(1e-6, d));
    d = Math.min(L * 0.985, Math.max(Math.abs(la - lb) + 0.015, d));
    const G = S.clone().addScaledVector(u, d);
    const pole = a.pole ? new THREE.Vector3(a.pole[0] * sgn, a.pole[1], a.pole[2]) : new THREE.Vector3(sgn * 0.35, -0.8, -0.5);
    const perp = pole.clone().addScaledVector(u, -pole.dot(u)); if (perp.lengthSq() < 1e-6) perp.set(0, 0, -1); perp.normalize();
    const cosA = THREE.MathUtils.clamp((la * la + d * d - lb * lb) / (2 * la * d), -1, 1), sinA = Math.sqrt(1 - cosA * cosA);
    const Etar = S.clone().addScaledVector(u, la * cosA).addScaledVector(perp, la * sinA);
    // плечевая кость
    const wq = up.getWorldQuaternion(new THREE.Quaternion());
    wq.premultiply(new THREE.Quaternion().setFromUnitVectors(E.clone().sub(S).normalize(), Etar.clone().sub(S).normalize()));
    this.setWorld(up, wq);
    up.updateMatrixWorld(true);
    // предплечье
    const E2 = lo.getWorldPosition(new THREE.Vector3()), H2 = ha.getWorldPosition(new THREE.Vector3());
    const lq = lo.getWorldQuaternion(new THREE.Quaternion());
    lq.premultiply(new THREE.Quaternion().setFromUnitVectors(H2.clone().sub(E2).normalize(), G.clone().sub(E2).normalize()));
    this.setWorld(lo, lq);
    lo.updateMatrixWorld(true);
  }

  private setWorld(bone: THREE.Bone, worldQ: THREE.Quaternion): void {
    const p = bone.parent ? bone.parent.getWorldQuaternion(new THREE.Quaternion()).invert() : new THREE.Quaternion();
    bone.quaternion.copy(p.multiply(worldQ));
  }

  private fromKeys(r: ClipRecipe): THREE.AnimationClip {
    const keys = [...(r.keys ?? [])].sort((p, q) => p.t - q.t);
    if (keys.length < 2) throw new Error(`рецепт ${r.id}: нужно не меньше двух ключей`);
    const D = r.duration, loop = r.loop;
    // у цикла последний ключ совпадает с первым
    if (loop && keys[keys.length - 1]!.t < 1) keys.push({ ...keys[0]!, t: 1 });
    if (keys[0]!.t > 0) keys.unshift({ ...keys[0]!, t: 0 });
    if (keys[keys.length - 1]!.t < 1) keys.push({ ...keys[keys.length - 1]!, t: 1 });
    const poses = keys.map((k) => { const m = new Map<string, THREE.Quaternion>(); this.poseAt(k, m); return m; });
    // кости, у которых хоть в одном ключе есть отличие от покоя
    const touched: string[] = [];
    for (const n of Object.keys(this.bones)) if (poses.some((p) => p.get(n)!.angleTo(this.rest[n]!) > 1e-4)) touched.push(n);
    for (const [n, b] of Object.entries(this.bones)) b.quaternion.copy(this.rest[n]!);
    this.root.updateMatrixWorld(true);
    const times = keys.map((k) => k.t * D);
    const nOut = Math.max(2, Math.round(D * KEY_FPS));
    const tracks: THREE.KeyframeTrack[] = [];
    const tmp = new THREE.Vector3();
    for (const n of touched) {
      const vals = poses.map((p) => toRotVec(p.get(n)!.clone().multiply(this.rest[n]!.clone().invert())));
      const outT: number[] = [], outV: number[] = [];
      const q = new THREE.Quaternion();
      for (let i = 0; i <= nOut; i++) {
        const t = (i / nOut) * D;
        spline(times, vals, t, loop, D, tmp);
        fromRotVec(tmp, q).multiply(this.rest[n]!);
        outT.push(t); outV.push(q.x, q.y, q.z, q.w);
      }
      tracks.push(new THREE.QuaternionKeyframeTrack(`${n}.quaternion`, outT, outV));
    }
    // остальное — из базового клипа (покачивание, подъём), растянутое на длительность рецепта
    const base = this.clips.get(r.base ?? 'idle_hover');
    if (base) {
      const bd = base.duration > 0 ? base.duration : Math.max(...base.tracks.map((t) => t.times[t.times.length - 1] ?? 0));
      const k = D / bd, taken = new Set(touched.map((n) => `${n}.quaternion`));
      for (const t of base.tracks) {
        if (taken.has(t.name)) continue;
        const c = t.clone(); c.times = new Float32Array(Array.from(t.times, (x) => x * k)); tracks.push(c);
      }
    }
    return new THREE.AnimationClip(r.id, D, tracks);
  }

  /** Для проверок: поза покоя. */
  restQuat(name: string): THREE.Quaternion | undefined { return this.rest[name]?.clone(); }
}
