// Рот по речи, запасной путь: гласная по спектру, когда текста нет (живой голос из микрофона или потока).
// Спектральная огибающая линейным предсказанием, из неё две первые форманты, ближайшая из пяти гласных атласа.
// Работает кадрами по 20–40 мс, без текста и без задержки на всю запись. Реализация своя.
import type { Vowel } from './lipsync-text.ts';

/** Типичные первые две форманты, Гц. Брали средние для русских и английских гласных; голос выше или ниже сдвигает их вместе. */
const PROTO: Record<Vowel, [number, number]> = { A: [780, 1350], E: [540, 1850], I: [320, 2300], O: [500, 950], U: [350, 800] };

export interface VowelGuess { vowel: Vowel; f1: number; f2: number; /** 0…1: насколько уверенно (запас над второй гласной). */ confidence: number }

/** Спектральная огибающая кадра по линейному предсказанию: значения на сетке частот (Гц → мощность). */
function lpcEnvelope(frame: Float32Array, fs: number, freqs: number[]): number[] | null {
  const n = frame.length;
  const order = Math.min(18, Math.round(fs / 1000) + 2);
  if (n < order * 4) return null;
  const x = new Float64Array(n);
  let prev = 0, energy = 0;
  for (let i = 0; i < n; i++) {
    const w = 0.54 - 0.46 * Math.cos((2 * Math.PI * i) / (n - 1));   // окно Хэмминга
    const v = frame[i]! - 0.97 * prev; prev = frame[i]!;             // предыскажение: подъём верхних частот
    x[i] = v * w; energy += x[i]! * x[i]!;
  }
  if (energy < 1e-9) return null;
  const r = new Float64Array(order + 1);
  for (let k = 0; k <= order; k++) { let s = 0; for (let i = k; i < n; i++) s += x[i]! * x[i - k]!; r[k] = s; }
  r[0] = r[0]! * 1.0001 + 1e-9;
  // Левинсон — Дурбин
  const a = new Float64Array(order + 1); a[0] = 1;
  let err = r[0]!;
  for (let i = 1; i <= order; i++) {
    let acc = r[i]!;
    for (let j = 1; j < i; j++) acc += a[j]! * r[i - j]!;
    const k = -acc / err;
    const tmp = a.slice();
    for (let j = 1; j < i; j++) a[j] = tmp[j]! + k * tmp[i - j]!;
    a[i] = k;
    err *= 1 - k * k;
    if (err <= 0) return null;
  }
  return freqs.map((f) => {
    const w = (2 * Math.PI * f) / fs;
    let re = 1, im = 0;
    for (let j = 1; j <= order; j++) { re += a[j]! * Math.cos(w * j); im -= a[j]! * Math.sin(w * j); }
    return 1 / (re * re + im * im + 1e-12);
  });
}

const FREQS = Array.from({ length: 134 }, (_, i) => 200 + i * 25); // 200 … 3500 Гц

/** Гласная по одному кадру (лучше 25–40 мс речи). null — кадр без явной гласной (тишина, шум). */
export function guessVowel(frame: Float32Array, sampleRate: number): VowelGuess | null {
  const env = lpcEnvelope(frame, sampleRate, FREQS);
  if (!env) return null;
  // локальные максимумы огибающей
  const peaks: number[] = [];
  for (let i = 1; i < env.length - 1; i++) if (env[i]! > env[i - 1]! && env[i]! >= env[i + 1]!) peaks.push(i);
  const f1i = peaks.find((i) => FREQS[i]! >= 220 && FREQS[i]! <= 1000);
  if (f1i === undefined) return null;
  const f2i = peaks.find((i) => FREQS[i]! >= FREQS[f1i]! + 250 && FREQS[i]! <= 3000);
  const f1 = FREQS[f1i]!;
  // если второго пика нет, форманты слились (характерно для «у», «о»): вторая — чуть выше первой
  const f2 = f2i === undefined ? Math.min(1200, f1 * 1.7) : FREQS[f2i]!;
  const scored = (Object.keys(PROTO) as Vowel[]).map((v) => {
    const [p1, p2] = PROTO[v];
    const d1 = Math.log(f1 / p1) / 0.22, d2 = Math.log(f2 / p2) / 0.18;
    return { v, d: d1 * d1 + d2 * d2 };
  }).sort((p, q) => p.d - q.d);
  const best = scored[0]!, second = scored[1]!;
  return { vowel: best.v, f1, f2, confidence: Math.min(1, Math.max(0, (second.d - best.d) / (second.d + 1e-6))) };
}

/**
 * Потоковый расчёт формы рта по кадрам звука (из AnalyserNode или микрофона). Каждый кадр — push(). Возвращает форму рта сейчас.
 * Тишина закрывает рот, гласная меняется не чаще, чем раз в 50 мс, и только если новая устойчива два кадра подряд.
 */
export class VowelTracker {
  private maxRms = 0.02;
  private current = 'closed';
  private since = -1e9;
  private candidate: Vowel | null = null;
  private candidateN = 0;

  private readonly minHoldMs: number;
  constructor(minHoldMs = 50) { this.minHoldMs = minHoldMs; }

  /** nowMs — часы вызывающего (performance.now()). */
  push(frame: Float32Array, sampleRate: number, nowMs: number): string {
    let e = 0; for (let i = 0; i < frame.length; i++) e += frame[i]! * frame[i]!;
    const rms = Math.sqrt(e / Math.max(1, frame.length));
    this.maxRms = Math.max(rms, this.maxRms * 0.9995);
    const silent = rms < Math.max(0.004, this.maxRms * 0.06);
    let next: string = this.current;
    if (silent) { next = 'closed'; this.candidate = null; this.candidateN = 0; } else {
      const g = guessVowel(frame, sampleRate);
      if (g) {
        if (g.vowel === this.candidate) this.candidateN++; else { this.candidate = g.vowel; this.candidateN = 1; }
        if (this.candidateN >= 2 || this.current === 'closed') next = g.vowel;
      } else if (this.current === 'closed') next = 'E';
    }
    if (next !== this.current && nowMs - this.since >= this.minHoldMs) { this.current = next; this.since = nowMs; }
    return this.current;
  }

  reset(): void { this.current = 'closed'; this.since = -1e9; this.candidate = null; this.candidateN = 0; this.maxRms = 0.02; }
}
