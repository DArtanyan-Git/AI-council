// Рот по речи, шаг 3: форма из текста, время из звука. Слоги текста (lipsync-text) выравниваются по ядрам слогов в записи
// (lipsync-audio) и собираются в дорожку «момент → форма рта». Упреждение рта 60 мс, минимальное удержание формы 50 мс,
// без дрожания. Для живого голоса без текста есть запасной путь (lipsync-spectrum). Реализация своя.
import { analyzeSpeech, type Nucleus, type SpeechAnalysis } from './lipsync-audio.ts';
import { analyzeText, detectLang, type Lang, type Phrase, type Syllable } from './lipsync-text.ts';

export type { Lang, Syllable } from './lipsync-text.ts';

/** Форма рта из атласа лица: closed, A, E, I, O, U, MBP. */
export interface MouthEvent { t: number; v: string }
export interface MouthTrack {
  /** Формы по времени, мс от начала записи, по возрастанию. До первого события рот закрыт. */
  events: MouthEvent[];
  durationMs: number;
  /** Для проверок: слогов в тексте, ядер в звуке, сопоставлено. */
  syllables: number; nuclei: number; matched: number;
  /** Фразы реплики со временем и знаком в конце (вопрос, восклицание, запятая…): по ним строятся жесты. */
  phrases: SpeechPhrase[];
  /** Ударные места: начала громких слов, мс; strength 0…1. */
  accents: SpeechAccent[];
}
export interface SpeechPhrase { startMs: number; endMs: number; mark: Phrase['mark']; syllables: number }
export interface SpeechAccent { t: number; strength: number; phrase: number }

/** Рот открывается раньше звука. */
export const MOUTH_LEAD_MS = 60;
/** Форма держится не меньше этого времени (иначе дрожание). */
export const MOUTH_MIN_HOLD_MS = 50;
/** Тишина не короче этой закрывает рот. */
const PAUSE_CLOSE_MS = 140;
/** Пауза в звуке считается «настоящей» для сверки со знаками препинания. */
const AUDIO_PAUSE_MS = 150;

// ---------- выравнивание слогов текста по ядрам звука ----------

const POS_W = 6, SKIP_TEXT = 0.9, SKIP_AUDIO = 0.7;

/** Для каждого слога текста — номер ядра звука или -1. Монотонное сопоставление (динамическое программирование). */
export function alignSyllables(syl: Syllable[], nuclei: Nucleus[], startMs: number, endMs: number): number[] {
  const N = syl.length, M = nuclei.length;
  const result = new Array<number>(N).fill(-1);
  if (!N || !M) return result;
  const total = syl.reduce((a, s) => a + s.weight, 0);
  let acc = 0;
  const x = syl.map((s) => { const v = (acc + s.weight / 2) / total; acc += s.weight; return v; });
  const span = Math.max(1, endMs - startMs);
  const y = nuclei.map((n) => Math.min(1, Math.max(0, (n.tPeak - startMs) / span)));
  const match = (i: number, j: number): number => {
    let c = POS_W * Math.abs(x[i]! - y[j]!);
    const tp = syl[i]!.pauseBefore, ap = nuclei[j]!.gapBefore >= AUDIO_PAUSE_MS;
    if (tp === 2 && ap) c -= 0.8; else if (tp === 1 && ap) c -= 0.5; else if (tp > 0 && !ap) c += 0.3; else if (tp === 0 && ap) c += 0.7;
    return c;
  };
  // cost[i][j]: лучшая цена сопоставления первых i слогов с первыми j ядрами
  const W = M + 1;
  const cost = new Float32Array((N + 1) * W), from = new Uint8Array((N + 1) * W);
  for (let i = 1; i <= N; i++) { cost[i * W] = cost[(i - 1) * W]! + SKIP_TEXT; from[i * W] = 1; }
  for (let j = 1; j <= M; j++) { cost[j] = cost[j - 1]! + SKIP_AUDIO; from[j] = 2; }
  for (let i = 1; i <= N; i++) for (let j = 1; j <= M; j++) {
    const d = cost[(i - 1) * W + j - 1]! + match(i - 1, j - 1), t = cost[(i - 1) * W + j]! + SKIP_TEXT, a = cost[i * W + j - 1]! + SKIP_AUDIO;
    if (d <= t && d <= a) { cost[i * W + j] = d; from[i * W + j] = 0; } else if (t <= a) { cost[i * W + j] = t; from[i * W + j] = 1; } else { cost[i * W + j] = a; from[i * W + j] = 2; }
  }
  let i = N, j = M;
  while (i > 0 || j > 0) {
    const f = from[i * W + j]!;
    if (i > 0 && j > 0 && f === 0) { result[i - 1] = j - 1; i--; j--; } else if (i > 0 && (f === 1 || j === 0)) i--; else j--;
  }
  return result;
}

// ---------- сборка дорожки ----------

interface Item {
  /** Начало и конец звучания слога, пик, мс. */
  on: number; peak: number; end: number;
  vowel: string; labialBefore: boolean; labialAfter: boolean;
  nucleus: Nucleus | null;
  /** Перед слогом настоящая пауза. */
  pauseBefore: boolean;
}

const PRIORITY: Record<string, number> = { MBP: 3, A: 2, E: 2, I: 2, O: 2, U: 2, closed: 1 };

export function buildMouthTrack(text: string, samples: Float32Array, sampleRate: number, lang: Lang = detectLang(text)): MouthTrack {
  return buildMouthTrackFrom(text, analyzeSpeech(samples, sampleRate), lang);
}

/** То же по готовому разбору звука (его можно переиспользовать). */
export function buildMouthTrackFrom(text: string, a: SpeechAnalysis, lang: Lang = detectLang(text)): MouthTrack {
  const { syllables: syl, phrases: textPhrases } = analyzeText(text, lang);
  if (!a.speech) return { events: [], durationMs: a.durationMs, syllables: syl.length, nuclei: 0, matched: 0, phrases: [], accents: [] };
  const match = alignSyllables(syl, a.nuclei, a.startMs, a.endMs);
  const used = new Set(match.filter((m) => m >= 0));
  const items: Item[] = [];

  // время слога: по ядру; у слога без ядра — между соседями с ядрами пропорционально весу
  const ons: (number | null)[] = match.map((m) => (m >= 0 ? a.nuclei[m]!.tOnset : null));
  syl.forEach((s, i) => {
    if (ons[i] !== null) return;
    let l = i - 1; while (l >= 0 && ons[l] === null) l--;
    let r = i + 1; while (r < syl.length && ons[r] === null) r++;
    const t0 = l >= 0 ? ons[l]! : a.startMs, t1 = r < syl.length ? ons[r]! : a.endMs;
    const lo = l + 1, hi = r - 1;
    const w = syl.slice(lo, hi + 1).map((q) => q.weight), sum = w.reduce((p, q) => p + q, 0) || 1;
    let before = 0; for (let k = lo; k < i; k++) before += w[k - lo]!;
    // слоги без ядра делят отрезок между соседями; ядро соседа слева само занимает свою часть, поэтому берём середину отрезка
    const fall = l >= 0 && r < syl.length ? t0 + (t1 - t0) * (before + w[i - lo]! / 2) / (sum + 1) : t0 + (t1 - t0) * (before + w[i - lo]! / 2) / sum;
    ons[i] = fall;
  });
  syl.forEach((s, i) => {
    const m = match[i]!, nu = m >= 0 ? a.nuclei[m]! : null, on = ons[i]!;
    items.push({
      on, peak: nu ? nu.tPeak : on + 80, end: nu ? nu.tEnd : on + 140, vowel: s.vowel,
      labialBefore: s.labialBefore, labialAfter: s.labialAfter, nucleus: nu,
      pauseBefore: nu ? nu.gapBefore >= AUDIO_PAUSE_MS : s.pauseBefore > 0,
    });
  });
  const sylItems = items.slice(0, syl.length);
  // лишние ядра звука (слог без пары в тексте — цифры, вставки): нейтральная форма, чтобы рот двигался со звуком
  a.nuclei.forEach((nu, j) => { if (!used.has(j)) items.push({ on: nu.tOnset, peak: nu.tPeak, end: nu.tEnd, vowel: 'E', labialBefore: false, labialAfter: false, nucleus: nu, pauseBefore: nu.gapBefore >= AUDIO_PAUSE_MS }); });
  items.sort((p, q) => p.on - q.on);

  const raw: MouthEvent[] = [];
  items.forEach((it, k) => {
    const vt = it.on - MOUTH_LEAD_MS;
    if (it.labialBefore) {
      // губы смыкаются в самой тихой точке перед слогом; после паузы или у начала слова — за 70 мс до гласной
      const tm = it.nucleus && !it.pauseBefore && k > 0 ? it.nucleus.tValley - MOUTH_LEAD_MS : vt - 70;
      if (tm < vt - 20) raw.push({ t: tm, v: 'MBP' });
    }
    raw.push({ t: vt, v: it.vowel });
    if (it.labialAfter) raw.push({ t: it.end - 40, v: 'MBP' });
    const next = items[k + 1];
    if (!next || next.on - it.end >= PAUSE_CLOSE_MS) raw.push({ t: it.end - 20, v: 'closed' });
  });

  const events = settle(raw);
  const phrases: SpeechPhrase[] = textPhrases.map((p) => ({ startMs: sylItems[p.first]!.on, endMs: sylItems[p.last]!.end, mark: p.mark, syllables: p.last - p.first + 1 }));
  const accents: SpeechAccent[] = [];
  textPhrases.forEach((p, pi) => {
    for (let i = p.first; i <= p.last; i++) {
      const nu = sylItems[i]!.nucleus;
      if (!nu || !syl[i]!.wordStart || nu.db < -8) continue;
      accents.push({ t: sylItems[i]!.on, strength: Math.min(1, Math.max(0.2, 1 + nu.db / 10)), phrase: pi });
    }
  });
  // дорожка всегда кончается закрытым ртом
  const lastEv = events[events.length - 1];
  if (lastEv && lastEv.v !== 'closed') events.push({ t: lastEv.t + MOUTH_MIN_HOLD_MS, v: 'closed' });
  return { events, durationMs: a.durationMs, syllables: syl.length, nuclei: a.nuclei.length, matched: used.size, phrases, accents };
}

/** Порядок, склейка одинаковых, минимальное удержание (при конфликте остаётся важная форма: MBP, потом гласная, потом «закрыт»). */
function settle(raw: MouthEvent[]): MouthEvent[] {
  const ev = raw.map((e) => ({ t: Math.max(0, e.t), v: e.v })).sort((p, q) => p.t - q.t);
  const out: MouthEvent[] = [];
  for (const e of ev) {
    const last = out[out.length - 1];
    if (last && last.v === e.v) continue;
    if (last && e.t - last.t < MOUTH_MIN_HOLD_MS) {
      if ((PRIORITY[e.v] ?? 0) > (PRIORITY[last.v] ?? 0)) { out.pop(); const before = out[out.length - 1]; if (!before || before.v !== e.v) out.push({ t: Math.max(e.t, (before?.t ?? -1e9) + MOUTH_MIN_HOLD_MS), v: e.v }); }
      continue;
    }
    out.push(e);
  }
  return out;
}

/** Форма рта в момент t (мс от начала записи). До первого события и после конца — closed. */
export function mouthAt(track: MouthTrack, tMs: number): string {
  const ev = track.events;
  if (!ev.length || tMs < ev[0]!.t) return 'closed';
  let lo = 0, hi = ev.length - 1;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (ev[mid]!.t <= tMs) lo = mid; else hi = mid - 1; }
  return ev[lo]!.v;
}
