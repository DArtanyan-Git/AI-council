// Плавность для процедурных слоёв: ничто не меняется рывком. Критически затухающая пружина — без перелёта и без излома
// на старте (в отличие от линейного приближения). Чистая математика, без three.

/** Экспоненциальное приближение: доля пути за dt. lambda — 1/с (больше — быстрее). */
export const damp = (cur: number, target: number, lambda: number, dt: number): number => cur + (target - cur) * (1 - Math.exp(-lambda * dt));

/** Критически затухающая пружина: ведёт значение к цели плавно, с непрерывной скоростью. omega ≈ 2/время_подхода_с. */
export class Smooth {
  x: number;
  v = 0;
  constructor(x0 = 0) { this.x = x0; }
  step(target: number, omega: number, dt: number): number {
    if (dt <= 0) return this.x;
    const e = omega * dt, k = 1 / (1 + e + 0.48 * e * e + 0.235 * e * e * e);
    const change = this.x - target, tmp = (this.v + omega * change) * dt;
    this.v = (this.v - omega * tmp) * k;
    this.x = target + (change + tmp) * k;
    return this.x;
  }
  set(x: number): void { this.x = x; this.v = 0; }
}

export const clamp = (x: number, lo: number, hi: number): number => Math.min(hi, Math.max(lo, x));
export const smoothstep = (e0: number, e1: number, x: number): number => { const t = clamp((x - e0) / (e1 - e0), 0, 1); return t * t * (3 - 2 * t); };

/** Огибающая жеста: плавный набор за attack, держится, плавный спад за release (в секундах от начала). 0…1. */
export function envelope(t: number, dur: number, attack: number, release: number): number {
  if (t <= 0 || t >= dur) return 0;
  const a = smoothstep(0, attack, t), r = 1 - smoothstep(dur - release, dur, t);
  return Math.min(a, r);
}
