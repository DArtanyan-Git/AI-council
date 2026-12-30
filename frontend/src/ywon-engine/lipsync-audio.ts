// Рот по речи, шаг 2: время из звука. По записи реплики находим «ядра» слогов (пики огибающей речевой полосы),
// начало и конец каждого и паузы между ними. Без текста форм рта не знает, только когда рот должен двигаться.
// Чистая функция над массивом отсчётов: работает в окне звука, в мини-приложении и в тестах. Реализация своя.

export interface Nucleus {
  /** Время пика, начала и конца ядра, мс от начала записи. */
  tPeak: number; tOnset: number; tEnd: number;
  /** Громкость пика, дБ относительно самого громкого места записи (0 — максимум). */
  db: number;
  /** Тишина перед ядром, мс (0 — слитно с предыдущим). Для первого ядра — от начала записи. */
  gapBefore: number;
  /** Время самой тихой точки между предыдущим ядром и этим (там обычно смыкаются губы). */
  tValley: number;
}

export interface SpeechAnalysis {
  nuclei: Nucleus[];
  /** Где в записи речь: от первого до последнего звучащего кадра, мс. */
  startMs: number; endMs: number;
  durationMs: number;
  /** В записи есть звучащие кадры (иначе — тишина). */
  speech: boolean;
}

const HOP_MS = 10, WIN_MS = 30;
/** Ниже максимума на столько дБ — тишина. */
const SILENCE_DB = -35;
/** Пик слога должен быть не ниже максимума на столько дБ. */
const PEAK_FLOOR_DB = -28;
/** Абсолютный порог: речь громче этого (дБ от полной шкалы в речевой полосе). */
const ABS_FLOOR_DB = -60;
const MIN_PROMINENCE_DB = 1.5;
const MIN_PEAK_DISTANCE_MS = 85;
/** Доля пересечений нуля в кадре выше этой — шипящий или взрывной шум, а не гласная. */
const MAX_ZCR = 0.16;

/** Фильтр второго порядка (биквад): тип 'hp' или 'lp'. */
function biquad(x: Float32Array, kind: 'hp' | 'lp', fc: number, fs: number): Float32Array {
  const w0 = (2 * Math.PI * fc) / fs, cos = Math.cos(w0), alpha = Math.sin(w0) / (2 * Math.SQRT1_2);
  const a0 = 1 + alpha, a1 = -2 * cos / a0, a2 = (1 - alpha) / a0;
  const b0 = (kind === 'lp' ? (1 - cos) / 2 : (1 + cos) / 2) / a0, b1 = (kind === 'lp' ? 1 - cos : -(1 + cos)) / a0, b2 = b0;
  const y = new Float32Array(x.length);
  let x1 = 0, x2 = 0, y1 = 0, y2 = 0;
  for (let i = 0; i < x.length; i++) {
    const xi = x[i]!, yi = b0 * xi + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2;
    x2 = x1; x1 = xi; y2 = y1; y1 = yi; y[i] = yi;
  }
  return y;
}

const frameMs = (i: number, fs: number): number => ((i * Math.round(fs * HOP_MS / 1000) + Math.round(fs * WIN_MS / 1000) / 2) / fs) * 1000;

export function analyzeSpeech(samples: Float32Array, sampleRate: number): SpeechAnalysis {
  const hop = Math.max(1, Math.round(sampleRate * HOP_MS / 1000)), win = Math.max(2, Math.round(sampleRate * WIN_MS / 1000));
  const durationMs = (samples.length / sampleRate) * 1000;
  const n = Math.floor((samples.length - win) / hop) + 1;
  if (n < 8) return { nuclei: [], startMs: 0, endMs: durationMs, durationMs, speech: false };
  // речевая полоса: 250 Гц … 3,5 кВт (выше — шипящие, ниже — гул)
  const band = biquad(biquad(samples, 'hp', 250, sampleRate), 'lp', Math.min(3500, sampleRate * 0.45), sampleRate);
  const db = new Float32Array(n), zcr = new Float32Array(n);
  for (let f = 0; f < n; f++) {
    let e = 0, z = 0;
    const s0 = f * hop;
    for (let i = 0; i < win; i++) { const v = band[s0 + i]!; e += v * v; if (i && (samples[s0 + i]! >= 0) !== (samples[s0 + i - 1]! >= 0)) z++; }
    db[f] = 20 * Math.log10(Math.sqrt(e / win) + 1e-6);
    zcr[f] = z / win * (sampleRate / 16000) * 0.5; // нормировка к 16 кГц: доля пересечений на отсчёт
  }
  // уровень относительно громкого места (98-й процентиль, чтобы одиночный щелчок не задавал масштаб)
  const sorted = Array.from(db).sort((a, b) => a - b);
  const top = sorted[Math.floor(sorted.length * 0.98)] ?? sorted[sorted.length - 1]!;
  if (top < ABS_FLOOR_DB) return { nuclei: [], startMs: 0, endMs: durationMs, durationMs, speech: false }; // цифровая тишина или еле слышный шум
  const rel = db.map((v) => v - top);
  // сглаживание: треугольное окно ±3 кадра
  const sm = new Float32Array(n), zs = new Float32Array(n);
  const K = [1, 2, 3, 4, 3, 2, 1];
  for (let i = 0; i < n; i++) {
    let a = 0, z = 0, w = 0;
    for (let k = -3; k <= 3; k++) { const j = i + k; if (j < 0 || j >= n) continue; const c = K[k + 3]!; a += rel[j]! * c; z += zcr[j]! * c; w += c; }
    sm[i] = a / w; zs[i] = z / w;
  }
  let first = -1, last = -1;
  for (let i = 0; i < n; i++) if (rel[i]! > SILENCE_DB) { if (first < 0) first = i; last = i; }
  if (first < 0) return { nuclei: [], startMs: 0, endMs: durationMs, durationMs, speech: false };

  // кандидаты: локальные максимумы с заметной выпуклостью
  const cand: { i: number; prom: number }[] = [];
  for (let i = 1; i < n - 1; i++) {
    if (!(sm[i]! >= sm[i - 1]! && sm[i]! > sm[i + 1]!)) continue;
    if (sm[i]! < PEAK_FLOOR_DB || zs[i]! > MAX_ZCR) continue;
    let l = i; let lmin = sm[i]!;
    while (l > 0 && sm[l - 1]! <= sm[i]!) { l--; lmin = Math.min(lmin, sm[l]!); }
    let r = i; let rmin = sm[i]!;
    while (r < n - 1 && sm[r + 1]! <= sm[i]!) { r++; rmin = Math.min(rmin, sm[r]!); }
    // выпуклость — над более высокой из двух впадин; у края записи впадиной считается сам край
    const prom = sm[i]! - Math.max(l === 0 ? SILENCE_DB : lmin, r === n - 1 ? SILENCE_DB : rmin);
    if (prom >= MIN_PROMINENCE_DB) cand.push({ i, prom });
  }
  // слишком близкие пики: остаётся более выраженный
  const minDist = MIN_PEAK_DISTANCE_MS / HOP_MS;
  cand.sort((a, b) => b.prom - a.prom);
  const kept: { i: number; prom: number }[] = [];
  for (const c of cand) if (kept.every((k) => Math.abs(k.i - c.i) >= minDist)) kept.push(c);
  kept.sort((a, b) => a.i - b.i);

  const nuclei: Nucleus[] = [];
  kept.forEach((c, idx) => {
    const prev = idx ? kept[idx - 1]!.i : first;
    const next = idx < kept.length - 1 ? kept[idx + 1]!.i : last;
    // впадина между предыдущим пиком и этим
    let v = c.i;
    for (let j = c.i; j >= prev; j--) if (sm[j]! < sm[v]!) v = j;
    const level = sm[c.i]!;
    let o = c.i; while (o > v && sm[o - 1]! > level - 6) o--;
    let e = c.i; while (e < next && e < n - 1 && sm[e + 1]! > level - 6) e++;
    // тишина перед ядром: самая длинная подряд идущая тишина между предыдущим пиком и началом этого
    let run = 0, best = 0;
    for (let j = prev; j <= o; j++) { if (rel[j]! <= SILENCE_DB) { run++; best = Math.max(best, run); } else run = 0; }
    const gap = idx === 0 ? Math.max(0, (o - first) * HOP_MS) : best * HOP_MS;
    nuclei.push({ tPeak: frameMs(c.i, sampleRate), tOnset: frameMs(o, sampleRate), tEnd: frameMs(e, sampleRate), db: level, gapBefore: gap, tValley: frameMs(v, sampleRate) });
  });
  return { nuclei, startMs: frameMs(first, sampleRate), endMs: frameMs(last, sampleRate), durationMs, speech: true };
}
