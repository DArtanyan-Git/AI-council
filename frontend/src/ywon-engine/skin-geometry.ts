// Чистая геометрия облика (скина): без three.js и без файлов, одни массивы чисел. Её используют и движок (рисует облик на живой модели),
// и конвейер (запекает тот же облик в GLB и проверяет его замерами), поэтому результат у них один и тот же.
// Что считается: растяжение частей тела по весам кожи, краска тела по зонам, детали (шар, коробка, конус, цилиндр, тор) в осях модели.
import type { SkinAccessory, SkinRecipe, SkinV3 } from './shared-types.ts';

/** Скелет облика: по номеру сустава (как в skin.joints / skeleton.bones). */
export interface SkinRig {
  names: string[];
  /** Номер ближайшего предка-сустава или −1. */
  parent: number[];
  /** Положение сустава в позе покоя, в осях модели. */
  bind: SkinV3[];
  /** Обратные матрицы привязки (16 чисел на сустав, по столбцам): из осей модели в оси кости. */
  ibm: ArrayLike<number>[];
}

export type Rgb = [number, number, number];

/** Цвет #rrggbb (sRGB) в линейные 0–1: так хранятся цвета вершин и материалов glTF. */
export function hexToLinear(hex: string): Rgb {
  const c = (i: number) => { const v = parseInt(hex.slice(1 + i * 2, 3 + i * 2), 16) / 255; return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
  return [c(0), c(1), c(2)];
}

function boneIndex(rig: SkinRig, name: string): number {
  const i = rig.names.indexOf(name);
  if (i < 0) throw new Error(`в модели нет кости «${name}»`);
  return i;
}

/** Кость и все её потомки: 1 — входит. */
export function subtreeMask(rig: SkinRig, bone: string): Uint8Array {
  const root = boneIndex(rig, bone), mask = new Uint8Array(rig.names.length);
  mask[root] = 1;
  // родитель может стоять в списке после потомка, поэтому идём, пока что-то добавляется
  for (let changed = true; changed;) {
    changed = false;
    for (let i = 0; i < mask.length; i++) if (!mask[i] && rig.parent[i]! >= 0 && mask[rig.parent[i]!]) { mask[i] = 1; changed = true; }
  }
  return mask;
}

/** Доля вершины, которая принадлежит маске (сумма весов суставов маски). */
function share(mask: Uint8Array, joints: ArrayLike<number>, weights: ArrayLike<number>, v: number): number {
  let m = 0;
  for (let q = 0; q < 4; q++) { const w = weights[v * 4 + q]!; if (w > 0 && mask[joints[v * 4 + q]!]) m += w; }
  return Math.min(1, m);
}

/** Растяжение частей тела: позиции и нормали правятся на месте. Сустав остаётся там, где был, поэтому кости и клипы не меняются. */
export function deformBody(rig: SkinRig, positions: Float32Array, normals: Float32Array | null, joints: ArrayLike<number>, weights: ArrayLike<number>, proportions: SkinRecipe['proportions']): void {
  for (const p of proportions ?? []) {
    const root = boneIndex(rig, p.bone), mask = subtreeMask(rig, p.bone), pv = rig.bind[root]!;
    // кисти не растягиваем (если сама кость не в кисти); перечисленные в except части — тоже
    const skip = [...(p.except ?? [])];
    for (const hand of ['leftHand', 'rightHand']) if (rig.names.includes(hand) && !subtreeMask(rig, hand)[root]) skip.push(hand);
    for (const b of skip) { const sk = subtreeMask(rig, b); for (let i = 0; i < mask.length; i++) if (sk[i]) mask[i] = 0; }
    for (let v = 0; v < positions.length / 3; v++) {
      const m = share(mask, joints, weights, v);
      if (m <= 0) continue;
      const s: SkinV3 = [1 + m * (p.scale[0] - 1), 1 + m * (p.scale[1] - 1), 1 + m * (p.scale[2] - 1)];
      for (let k = 0; k < 3; k++) positions[v * 3 + k] = pv[k]! + (positions[v * 3 + k]! - pv[k]!) * s[k]!;
      if (normals) {
        const nx = normals[v * 3]! / s[0], ny = normals[v * 3 + 1]! / s[1], nz = normals[v * 3 + 2]! / s[2], l = Math.hypot(nx, ny, nz) || 1;
        normals[v * 3] = nx / l; normals[v * 3 + 1] = ny / l; normals[v * 3 + 2] = nz / l;
      }
    }
  }
}

/** Цвета вершин тела (линейные RGB): общая краска, поверх неё зоны по весам. null — тело остаётся как в исходной карте. */
export function bodyColors(rig: SkinRig, vertexCount: number, joints: ArrayLike<number>, weights: ArrayLike<number>, body: SkinRecipe['body']): Float32Array | null {
  if (!body.color && !body.zones?.length) return null;
  const base: Rgb = body.color ? hexToLinear(body.color) : [1, 1, 1];
  const zones = (body.zones ?? []).map((z) => {
    const mask = new Uint8Array(rig.names.length);
    for (const b of z.bones) { const m = subtreeMask(rig, b); for (let i = 0; i < mask.length; i++) if (m[i]) mask[i] = 1; }
    return { mask, color: hexToLinear(z.color) };
  });
  const out = new Float32Array(vertexCount * 3);
  for (let v = 0; v < vertexCount; v++) {
    const c: Rgb = [base[0], base[1], base[2]];
    for (const z of zones) { const m = share(z.mask, joints, weights, v); for (let k = 0; k < 3; k++) c[k] = c[k]! + (z.color[k]! - c[k]!) * m; }
    out[v * 3] = c[0]; out[v * 3 + 1] = c[1]; out[v * 3 + 2] = c[2];
  }
  return out;
}

// ---------- детали ----------

export interface AccessoryMaterial { color: Rgb; metalness: number; roughness: number; emissive: Rgb | null; emissiveStrength: number }
export interface AccessoryMesh {
  id: string;
  /** Кость, к которой деталь прикреплена. */
  bone: string;
  /** Номер сустава. */
  joint: number;
  /** Вершины в осях модели (поза покоя); в осях кости их переводит ibm сустава. */
  positions: Float32Array;
  normals: Float32Array;
  indices: Uint16Array;
  material: AccessoryMaterial;
}

interface Raw { p: number[]; n: number[]; i: number[] }

function sphere(r: SkinV3, d: number): Raw {
  const lat = 12 * d, lon = 20 * d, out: Raw = { p: [], n: [], i: [] };
  for (let a = 0; a <= lat; a++) for (let b = 0; b <= lon; b++) {
    const th = (a / lat) * Math.PI, ph = (b / lon) * Math.PI * 2, ux = Math.sin(th) * Math.cos(ph), uy = Math.cos(th), uz = Math.sin(th) * Math.sin(ph);
    out.p.push(r[0] * ux, r[1] * uy, r[2] * uz);
    const nx = ux / r[0], ny = uy / r[1], nz = uz / r[2], l = Math.hypot(nx, ny, nz) || 1;
    out.n.push(nx / l, ny / l, nz / l);
  }
  for (let a = 0; a < lat; a++) for (let b = 0; b < lon; b++) { const i0 = a * (lon + 1) + b, i1 = i0 + lon + 1; out.i.push(i0, i1, i0 + 1, i0 + 1, i1, i1 + 1); }
  return out;
}

function box(s: SkinV3): Raw {
  const out: Raw = { p: [], n: [], i: [] }, h = [s[0] / 2, s[1] / 2, s[2] / 2];
  const faces: [number, number, number][] = [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]];
  for (const f of faces) {
    const ax = f.findIndex((x) => x !== 0), u = (ax + 1) % 3, w = (ax + 2) % 3, base = out.p.length / 3;
    for (const [du, dw] of [[-1, -1], [1, -1], [1, 1], [-1, 1]] as const) {
      const q = [0, 0, 0]; q[ax] = f[ax]! * h[ax]!; q[u] = du * h[u]!; q[w] = dw * h[w]!;
      out.p.push(q[0]!, q[1]!, q[2]!); out.n.push(f[0], f[1], f[2]);
    }
    out.i.push(base, base + 1, base + 2, base, base + 2, base + 3);
  }
  return out;
}

/** Конус (верхний радиус 0) и цилиндр вдоль оси Y; боковая поверхность с плавными нормалями, торцы плоские. rings — поясов по высоте. */
function revolved(r: number, height: number, cone: boolean, d: number): Raw {
  const n = 20 * d, rings = d > 1 ? 6 * d : 1, out: Raw = { p: [], n: [], i: [] }, hh = height / 2, rt = cone ? 0 : r;
  const slant = Math.atan2(r - rt, height);
  for (let j = 0; j <= n; j++) {
    const ph = (j / n) * Math.PI * 2, c = Math.cos(ph), s = Math.sin(ph), nx = Math.cos(slant) * c, ny = Math.sin(slant), nz = Math.cos(slant) * s;
    for (let q = 0; q <= rings; q++) {
      const t = q / rings, rad = r + (rt - r) * t;
      out.p.push(rad * c, -hh + height * t, rad * s); out.n.push(nx, ny, nz);
    }
  }
  for (let j = 0; j < n; j++) for (let q = 0; q < rings; q++) { const a = j * (rings + 1) + q, b = a + rings + 1; out.i.push(a, b, a + 1, a + 1, b, b + 1); }
  const cap = (y: number, rad: number, ny: number) => {
    const c0 = out.p.length / 3; out.p.push(0, y, 0); out.n.push(0, ny, 0);
    for (let j = 0; j <= n; j++) { const ph = (j / n) * Math.PI * 2; out.p.push(rad * Math.cos(ph), y, rad * Math.sin(ph)); out.n.push(0, ny, 0); }
    for (let j = 0; j < n; j++) out.i.push(c0, c0 + 1 + j, c0 + 2 + j);
  };
  cap(-hh, r, -1);
  if (!cone) cap(hh, rt, 1);
  return out;
}

function torus(major: number, minor: number): Raw {
  const nu = 28, nv = 12, out: Raw = { p: [], n: [], i: [] };
  for (let a = 0; a <= nu; a++) for (let b = 0; b <= nv; b++) {
    const u = (a / nu) * Math.PI * 2, v = (b / nv) * Math.PI * 2, cx = Math.cos(u), cz = Math.sin(u);
    out.p.push((major + minor * Math.cos(v)) * cx, minor * Math.sin(v), (major + minor * Math.cos(v)) * cz);
    out.n.push(Math.cos(v) * cx, Math.sin(v), Math.cos(v) * cz);
  }
  for (let a = 0; a < nu; a++) for (let b = 0; b < nv; b++) { const i0 = a * (nv + 1) + b, i1 = i0 + nv + 1; out.i.push(i0, i1, i0 + 1, i0 + 1, i1, i1 + 1); }
  return out;
}

/** Повернуть так, чтобы каждый треугольник смотрел наружу (по средней нормали вершин): не зависит от порядка обхода в построителях выше. */
function orient(g: Raw): void {
  for (let t = 0; t < g.i.length; t += 3) {
    const [a, b, c] = [g.i[t]! * 3, g.i[t + 1]! * 3, g.i[t + 2]! * 3];
    const ux = g.p[b]! - g.p[a]!, uy = g.p[b + 1]! - g.p[a + 1]!, uz = g.p[b + 2]! - g.p[a + 2]!, vx = g.p[c]! - g.p[a]!, vy = g.p[c + 1]! - g.p[a + 1]!, vz = g.p[c + 2]! - g.p[a + 2]!;
    const fx = uy * vz - uz * vy, fy = uz * vx - ux * vz, fz = ux * vy - uy * vx;
    const nx = g.n[a]! + g.n[b]! + g.n[c]!, ny = g.n[a + 1]! + g.n[b + 1]! + g.n[c + 1]!, nz = g.n[a + 2]! + g.n[b + 2]! + g.n[c + 2]!;
    if (fx * nx + fy * ny + fz * nz < 0) { const tmp = g.i[t + 1]!; g.i[t + 1] = g.i[t + 2]!; g.i[t + 2] = tmp; }
  }
}

/** Поворот на углы (градусы) вокруг x, затем y, затем z. */
function rotator(deg: SkinV3 | undefined): (v: [number, number, number]) => [number, number, number] {
  const [ax, ay, az] = (deg ?? [0, 0, 0]).map((d) => (d * Math.PI) / 180) as SkinV3;
  const cx = Math.cos(ax), sx = Math.sin(ax), cy = Math.cos(ay), sy = Math.sin(ay), cz = Math.cos(az), sz = Math.sin(az);
  return ([x, y, z]) => {
    const y1 = y * cx - z * sx, z1 = y * sx + z * cx;
    const x2 = x * cy + z1 * sy, z2 = -x * sy + z1 * cy;
    return [x2 * cz - y1 * sz, x2 * sz + y1 * cz, z2];
  };
}

function materialOf(a: SkinAccessory): AccessoryMaterial {
  const color = hexToLinear(a.color), glow = a.glow ?? 0;
  return { color, metalness: a.metalness ?? 0, roughness: a.roughness ?? 0.6, emissive: glow > 0 ? color : null, emissiveStrength: glow };
}

/** Сетка одной формы в осях модели (с поворотом и сдвигом), треугольники наружу. Годится и для деталей облика, и для заглушки поставщика сетки. */
export function primitiveGeometry(a: Pick<SkinAccessory, 'shape' | 'size' | 'rotate' | 'at'>, detail = 1): { positions: Float32Array; normals: Float32Array; indices: Uint16Array | Uint32Array } {
  const raw = a.shape === 'sphere' ? sphere(a.size, detail) : a.shape === 'box' ? box(a.size) : a.shape === 'cone' ? revolved(a.size[0], a.size[1], true, detail)
    : a.shape === 'cylinder' ? revolved(a.size[0], a.size[1], false, detail) : torus(a.size[0], a.size[1]);
  const rot = rotator(a.rotate), n = raw.p.length / 3, positions = new Float32Array(n * 3), normals = new Float32Array(n * 3);
  for (let v = 0; v < n; v++) {
    const p = rot([raw.p[v * 3]!, raw.p[v * 3 + 1]!, raw.p[v * 3 + 2]!]), q = rot([raw.n[v * 3]!, raw.n[v * 3 + 1]!, raw.n[v * 3 + 2]!]);
    for (let k = 0; k < 3; k++) { positions[v * 3 + k] = p[k]! + a.at[k]!; normals[v * 3 + k] = q[k]!; }
  }
  const fix: Raw = { p: Array.from(positions), n: Array.from(normals), i: raw.i.slice() };
  orient(fix);
  return { positions, normals, indices: positions.length / 3 > 65535 ? Uint32Array.from(fix.i) : Uint16Array.from(fix.i) };
}

/** Детали рецепта в осях модели; пара (mirror) даёт вторую деталь с id «…_r» на кости правой стороны. */
export function buildAccessories(rig: SkinRig, list: SkinAccessory[] | undefined): AccessoryMesh[] {
  const res: AccessoryMesh[] = [];
  for (const a of list ?? []) {
    const { positions, normals, indices: ix } = primitiveGeometry(a), indices = ix as Uint16Array, n = positions.length / 3;
    const joint = boneIndex(rig, a.bone), material = materialOf(a);
    res.push({ id: a.id, bone: a.bone, joint, positions, normals, indices, material });
    if (a.mirror) {
      const mb = a.bone.replace(/^left/, 'right'), mp = Float32Array.from(positions), mn = Float32Array.from(normals), mi = Uint16Array.from(indices);
      for (let v = 0; v < n; v++) { mp[v * 3] = -mp[v * 3]!; mn[v * 3] = -mn[v * 3]!; }
      for (let t = 0; t < mi.length; t += 3) { const tmp = mi[t + 1]!; mi[t + 1] = mi[t + 2]!; mi[t + 2] = tmp; }
      res.push({ id: `${a.id}_r`, bone: mb, joint: boneIndex(rig, mb), positions: mp, normals: mn, indices: mi, material });
    }
  }
  return res;
}

/** Ограничивающий параллелепипед детали: [min, max]. */
export function accessoryBounds(m: AccessoryMesh): [SkinV3, SkinV3] {
  const lo: SkinV3 = [Infinity, Infinity, Infinity], hi: SkinV3 = [-Infinity, -Infinity, -Infinity];
  for (let v = 0; v < m.positions.length / 3; v++) for (let k = 0; k < 3; k++) { lo[k] = Math.min(lo[k]!, m.positions[v * 3 + k]!); hi[k] = Math.max(hi[k]!, m.positions[v * 3 + k]!); }
  return [lo, hi];
}
