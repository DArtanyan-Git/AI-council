// Объём корпуса для упора рук. Жесты и клипы сделаны под тонкую Ywon; у плотного персонажа (мужской Ignis: броня, грудь на 4 см глубже)
// кисть при движении к груди уходит внутрь тела. Здесь по вершинам самого корпуса строится «карта радиусов»: на каждой высоте — расстояние
// от оси до поверхности по 24 направлениям. Точка (кисть, локоть) внутри карты — глубина проникновения и направление наружу.
// Чистая математика на массивах (оси кости груди): без three.js, годится и движку, и тестам.

export interface TorsoMap {
  yMin: number; yMax: number;
  /** Ось корпуса на каждой высоте (x, z) и радиусы по направлениям: radii[слой][направление]. */
  slices: { y: number; cx: number; cz: number; r: Float32Array }[];
}

export const TORSO_BINS = 24;
const TAU = Math.PI * 2;
const binOf = (a: number): number => Math.floor((((a % TAU) + TAU) % TAU) / TAU * TORSO_BINS) % TORSO_BINS;

/**
 * Карта корпуса по точкам (x, y, z подряд): layers слоёв по высоте. Пустые направления заполняются соседними, затем радиусы
 * чуть сглаживаются (максимум по соседям), чтобы углы брони не давали провалов между вершинами.
 */
export function buildTorso(points: ArrayLike<number>, layers = 10): TorsoMap | null {
  const n = points.length / 3;
  if (n < 50) return null;
  let yMin = Infinity, yMax = -Infinity;
  for (let i = 0; i < n; i++) { const y = points[i * 3 + 1]!; if (y < yMin) yMin = y; if (y > yMax) yMax = y; }
  if (!(yMax > yMin)) return null;
  const h = (yMax - yMin) / layers, slices: TorsoMap['slices'] = [];
  for (let L = 0; L <= layers; L++) {
    const y = yMin + L * h, idx: number[] = [];
    for (let i = 0; i < n; i++) if (Math.abs(points[i * 3 + 1]! - y) <= h * 0.75) idx.push(i);
    if (idx.length < 8) { const prev = slices.at(-1); if (prev) slices.push({ ...prev, y }); continue; }
    let x0 = Infinity, x1 = -Infinity, z0 = Infinity, z1 = -Infinity;
    for (const i of idx) { const x = points[i * 3]!, z = points[i * 3 + 2]!; if (x < x0) x0 = x; if (x > x1) x1 = x; if (z < z0) z0 = z; if (z > z1) z1 = z; }
    const cx = (x0 + x1) / 2, cz = (z0 + z1) / 2, raw = new Float32Array(TORSO_BINS);
    for (const i of idx) { const dx = points[i * 3]! - cx, dz = points[i * 3 + 2]! - cz, b = binOf(Math.atan2(dz, dx)); raw[b] = Math.max(raw[b]!, Math.hypot(dx, dz)); }
    const r = new Float32Array(TORSO_BINS);
    for (let b = 0; b < TORSO_BINS; b++) r[b] = Math.max(raw[b]!, raw[(b + 1) % TORSO_BINS]! * 0.9, raw[(b + TORSO_BINS - 1) % TORSO_BINS]! * 0.9);
    // направление без вершин (дыра) — ближайший непустой сосед
    for (let b = 0; b < TORSO_BINS; b++) if (r[b]! <= 0) { for (let s = 1; s < TORSO_BINS && r[b]! <= 0; s++) r[b] = Math.max(r[(b + s) % TORSO_BINS]!, r[(b + TORSO_BINS - s) % TORSO_BINS]!) * 0.9; }
    slices.push({ y, cx, cz, r });
  }
  return slices.length === layers + 1 ? { yMin, yMax, slices } : null;
}

export interface Penetration { /** Глубина внутрь корпуса с учётом радиуса точки, м (>0 — внутри). */ depth: number; /** Направление наружу (x, z), единичное. */ nx: number; nz: number }

/** Проникновение точки (x, y, z) радиуса rad в корпус; null — точка вне корпуса по высоте или снаружи. */
export function torsoPenetration(t: TorsoMap, x: number, y: number, z: number, rad: number): Penetration | null {
  if (y < t.yMin - rad * 0.5 || y > t.yMax + rad * 0.5) return null;
  const f = Math.min(t.slices.length - 1.001, Math.max(0, (y - t.yMin) / (t.yMax - t.yMin) * (t.slices.length - 1))), i = Math.floor(f), k = f - i;
  const a = t.slices[i]!, b = t.slices[i + 1]!;
  const cx = a.cx + (b.cx - a.cx) * k, cz = a.cz + (b.cz - a.cz) * k;
  const dx = x - cx, dz = z - cz, d = Math.hypot(dx, dz), ang = Math.atan2(dz, dx);
  // радиус поверхности в направлении точки: линейно между двумя ближайшими направлениями и двумя слоями
  const fb = (((ang % TAU) + TAU) % TAU) / TAU * TORSO_BINS - 0.5, b0 = Math.floor(fb), kb = fb - b0;
  const at = (s: TorsoMap['slices'][number]) => s.r[((b0 % TORSO_BINS) + TORSO_BINS) % TORSO_BINS]! * (1 - kb) + s.r[(((b0 + 1) % TORSO_BINS) + TORSO_BINS) % TORSO_BINS]! * kb;
  const R = at(a) * (1 - k) + at(b) * k;
  const depth = R + rad - d;
  if (depth <= 0) return null;
  return d < 1e-5 ? { depth, nx: 0, nz: 1 } : { depth, nx: dx / d, nz: dz / d };
}
