// Жесты в такт речи: по дорожке рта (ударные места, фразы) и тексту строится план жестов реплики.
// Правила: жест — на ударном слове, а не на каждом; вопрос поднимает открытую ладонь, восклицание — сильный взмах,
// перечисление — «тики» пальцем по пунктам, неуверенность («может», «maybe») — пожатие плечами. Одно и то же подряд не
// повторяется (память живёт между репликами), рука чередуется, размах немного гуляет. Чистая функция, без three.
import type { MouthTrack } from './lipsync.ts';
import type { HandPoseName, Side } from './hand-poses.ts';

export type GestureKind = 'beat' | 'open' | 'emphasis' | 'rise' | 'tick' | 'shrug' | 'thumbs' | 'stop' | 'wide' | 'pinch';

export interface Gesture {
  /** Начало и длительность, мс от начала реплики (рука начинает чуть раньше слова). */
  t: number; dur: number;
  kind: GestureKind;
  side: Side | 'both';
  /** Размах 0,5…1,3 от номинала. */
  amp: number;
}

/** Что помнит планировщик: последние жесты (вид и рука) для запрета повторов подряд. */
export interface GestureMemory { recent: { kind: GestureKind; side: Side | 'both' }[]; lastSide: Side }
export const newGestureMemory = (): GestureMemory => ({ recent: [], lastSide: 'right' });

/** Длительность и поза кисти каждого вида жеста. */
export const GESTURE_SPEC: Record<GestureKind, { dur: number; pose: HandPoseName }> = {
  beat: { dur: 520, pose: 'cup' },
  open: { dur: 900, pose: 'open' },
  emphasis: { dur: 700, pose: 'fist' },
  rise: { dur: 850, pose: 'open' },
  tick: { dur: 420, pose: 'point' },
  shrug: { dur: 1000, pose: 'open' },
  thumbs: { dur: 900, pose: 'thumbsUp' },
  stop: { dur: 850, pose: 'open' },
  wide: { dur: 1000, pose: 'open' },
  pinch: { dur: 750, pose: 'pinch' },
};

/**
 * Слова, на которые жест подбирается по смыслу, а не по ударению: «отлично» — большой палец, «подождите» — ладонь вперёд,
 * «много» — руки в стороны, «чуть-чуть» и «именно» — щепоть. Время слова оценивается по его месту в тексте (точных слов в дорожке нет),
 * поэтому такой жест ставится только на ближайшее ударное место (не дальше LEX_REACH_MS), а не на каждое слово.
 */
export const LEXICAL_GESTURES: { kind: GestureKind; re: RegExp }[] = [
  { kind: 'thumbs', re: /(?<![\p{L}])(отлично|молодец|супер|класс|готово|замечательно|прекрасно|здорово|ура|great|perfect|awesome|well done|nice|excellent|wonderful|fantastic|good job)(?![\p{L}])/iu },
  { kind: 'stop', re: /(?<![\p{L}])(стоп|подожди(?:те)?|погоди(?:те)?|нельзя|не надо|осторожно|хватит|минуточку|секундочку|stop|wait|careful|don't|hold on|hang on|just a moment|one moment)(?![\p{L}])/iu },
  { kind: 'wide', re: /(?<![\p{L}])(много|огромн\p{L}*|большо\p{L}*|все вместе|везде|повсюду|множество|гигантск\p{L}*|huge|everything|everywhere|a lot|big|lots of|plenty|enormous|giant|massive)(?![\p{L}])/iu },
  { kind: 'pinch', re: /(?<![\p{L}])(чуть-чуть|чуть|немного|мелк\p{L}*|именно|точно|тонк\p{L}*|крошечн\p{L}*|капельку|ровно|exactly|precisely|tiny|a bit|slightly|detail|just right)(?![\p{L}])/iu },
];
const LEX_REACH_MS = 800;
const LEX_SIDE_BOTH: GestureKind[] = ['wide'];

/**
 * Приблизительное время слов-смыслов (мс от начала реплики). Если число кусков текста (по знакам, как режет рот) совпало с числом фраз
 * дорожки, слово ставится внутри своей фразы по доле позиции; иначе — по доле позиции во всей реплике.
 */
function lexicalHits(text: string, spans: MouthTrack['phrases']): { kind: GestureKind; t: number }[] {
  const out: { kind: GestureKind; t: number }[] = [];
  if (!text) return out;
  const parts = [...text.matchAll(/[^.…;\n!?,:—–]+/g)].filter((m) => /\p{L}/u.test(m[0]));
  const startMs = spans[0]!.startMs, endMs = spans[spans.length - 1]!.endMs;
  const timeAt = (pos: number): number => {
    if (parts.length === spans.length) {
      const i = parts.findIndex((m) => pos >= m.index! && pos < m.index! + m[0].length);
      if (i >= 0) { const m = parts[i]!, f = (pos - m.index!) / Math.max(1, m[0].length); return spans[i]!.startMs + f * (spans[i]!.endMs - spans[i]!.startMs); }
    }
    return startMs + (pos / text.length) * (endMs - startMs);
  };
  for (const { kind, re } of LEXICAL_GESTURES) {
    const m = re.exec(text); if (!m) continue;
    out.push({ kind, t: timeAt(m.index + m[0].length / 2) });
  }
  return out.sort((a, b) => a.t - b.t);
}

/** Слова неуверенности, на которых уместно пожать плечами. */
export const HEDGE = /(?<![\p{L}])(может|наверное|возможно|вроде|не знаю|кажется|maybe|perhaps|probably|i guess|i don't know|not sure)(?![\p{L}])/iu;

const MIN_GAP_MS = 650;       // между жестами
const LEAD_MS = 140;           // жест начинается раньше слова

export function planGestures(track: MouthTrack, text: string, rng: () => number, mem: GestureMemory): Gesture[] {
  const out: Gesture[] = [];
  if (track.syllables < 3 || !track.phrases.length) return out;
  const spans = track.phrases;
  // перечисление: три и больше коротких фраз подряд, разделённых запятыми
  const isList = (i: number): boolean => {
    let a = i, b = i;
    while (a > 0 && spans[a - 1]!.mark === ',' && spans[a - 1]!.syllables <= 4) a--;
    while (b < spans.length - 1 && spans[b]!.mark === ',' && spans[b]!.syllables <= 4) b++;
    return spans[i]!.syllables <= 4 && b - a >= 2;
  };
  const hedged = HEDGE.test(text);
  const lex = lexicalHits(text, spans);
  let last = -1e9;
  const pick = (kinds: GestureKind[]): GestureKind => {
    const blocked = new Set(mem.recent.slice(-2).map((r) => r.kind));
    const free = kinds.filter((k) => !blocked.has(k));
    const pool = free.length ? free : kinds;
    return pool[Math.floor(rng() * pool.length)]!;
  };
  spans.forEach((ph, pi) => {
    if (ph.endMs - ph.startMs < 500) return;
    const acc = track.accents.filter((a) => a.phrase === pi && a.t - ph.startMs > 150).sort((p, q) => q.strength - p.strength);
    const list = isList(pi);
    const want = list ? 1 : Math.min(2, Math.floor((ph.endMs - ph.startMs) / 1300) + (ph.mark === '?' || ph.mark === '!' ? 1 : 0));
    const chosen: { t: number; strength: number; final?: boolean }[] = [];
    // вопрос и восклицание — на конец фразы (final), остальное — по силе ударения
    if (ph.mark === '?' || ph.mark === '!') {
      const near = acc.filter((a) => ph.endMs - a.t < 1100).sort((p, q) => q.t - p.t)[0];
      if (near) chosen.push({ t: near.t, strength: near.strength, final: true });
    }
    for (const a of acc) { if (chosen.length >= want) break; if (chosen.every((c) => Math.abs(c.t - a.t) >= MIN_GAP_MS)) chosen.push(a); }
    if (!chosen.length && (ph.mark === '?' || ph.mark === '!') && ph.endMs - ph.startMs > 800) chosen.push({ t: ph.endMs - 500, strength: 0.7, final: true });
    for (const c of chosen.sort((p, q) => p.t - q.t)) {
      const t = Math.max(0, c.t - LEAD_MS);
      if (t - last < MIN_GAP_MS) continue;
      let kind: GestureKind;
      if (hedged && out.length === 0) kind = 'shrug';
      else if (list) kind = 'tick';
      else if (ph.mark === '?' && c.final) kind = 'rise';
      else if (ph.mark === '!' && c.final) kind = 'emphasis';
      else {
        // смысловое слово рядом с ударением: жест по смыслу (по одному разу за реплику и не два подряд одного вида)
        const li = lex.findIndex((h) => Math.abs(h.t - c.t) <= LEX_REACH_MS && !mem.recent.slice(-2).some((r) => r.kind === h.kind));
        if (li >= 0) kind = lex.splice(li, 1)[0]!.kind;
        else kind = pick(c.strength > 0.85 ? ['emphasis', 'beat', 'open'] : ['beat', 'open']);
      }
      let side: Side | 'both' = mem.lastSide === 'left' ? 'right' : 'left';
      if ((kind === 'open' || kind === 'rise') && rng() < 0.35) side = 'both';
      if (kind === 'shrug' || LEX_SIDE_BOTH.includes(kind)) side = 'both';
      // тот же вид и та же рука подряд не повторяются
      const prev = mem.recent[mem.recent.length - 1];
      if (prev && prev.kind === kind && prev.side === side) side = side === 'both' ? (mem.lastSide === 'left' ? 'right' : 'left') : (side === 'left' ? 'right' : 'left');
      const spec = GESTURE_SPEC[kind];
      out.push({ t, dur: spec.dur, kind, side, amp: Math.round((0.75 + 0.35 * c.strength + (rng() - 0.5) * 0.3) * 100) / 100 });
      mem.recent.push({ kind, side }); if (mem.recent.length > 6) mem.recent.shift();
      if (side !== 'both') mem.lastSide = side;
      last = t;
    }
  });
  return out;
}
