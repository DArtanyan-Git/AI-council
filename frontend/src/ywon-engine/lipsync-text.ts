// Рот по речи, шаг 1: из текста реплики получаем последовательность слогов с формой рта (русский и английский).
// Чистая функция без графики и звука: работает и в окне персонажа, и в мини-приложении. Реализация своя.
// Формы рта — из атласа лица Ywon: A, E, I, O, U (гласные) и MBP (губы сомкнуты: м, б, п / m, b, p).

export type Vowel = 'A' | 'E' | 'I' | 'O' | 'U';
export type Lang = 'ru' | 'en';

export interface Syllable {
  vowel: Vowel;
  /** Перед гласной смыкаются губы (б, п, м). */
  labialBefore: boolean;
  /** После гласной смыкаются губы (слово кончается на б, п, м или кластер «…мк»). */
  labialAfter: boolean;
  /** Пауза перед слогом по знакам препинания: 0 нет, 1 запятая и подобное, 2 конец предложения. */
  pauseBefore: 0 | 1 | 2;
  /** Слог начинает слово. */
  wordStart: boolean;
  /** Относительная длительность слога (число букв слога вместе с согласными вокруг), нужна для первой прикидки по времени. */
  weight: number;
}

const RU_VOWELS: Record<string, Vowel> = { а: 'A', я: 'A', о: 'O', ё: 'O', у: 'U', ю: 'U', э: 'E', е: 'E', и: 'I', ы: 'I' };
const RU_LABIAL = new Set(['б', 'п', 'м']);
const EN_LABIAL = new Set(['b', 'p', 'm']);
const EN_SINGLE: Record<string, Vowel> = { a: 'A', e: 'E', i: 'I', o: 'O', u: 'U', y: 'I' };
/** Двухбуквенные сочетания гласных (в английском это один слог). */
const EN_DIGRAPH: Record<string, Vowel> = {
  ee: 'I', ea: 'I', ie: 'I', ei: 'I', oo: 'U', ou: 'O', ow: 'O', oa: 'O', oi: 'O', oy: 'O', ai: 'E', ay: 'E', ey: 'E', au: 'O', aw: 'O', eu: 'U', ew: 'U', ue: 'U', ui: 'U',
};
/** Допустимые начала слога из двух согласных: такие пары не делятся между слогами. */
const ONSET2: Record<Lang, RegExp> = {
  ru: /(бл|бр|пл|пр|вл|вр|тр|др|кр|кл|гр|гл|тв|св|хр|хл|ст|сп|ск|сн|см|вз|вс|вм)$/,
  en: /(bl|br|pl|pr|tr|dr|cl|cr|gl|gr|fl|fr|sp|st|sk|sm|sn|sw|tw|th|ch|sh|wh|ph)$/,
};
const SENTENCE_END = new Set(['.', '!', '?', '…', ';', '\n']);
const CLAUSE_END = new Set([',', ':', '—', '–', '-', '(', ')', '«', '»', '"']);

export function detectLang(text: string): Lang {
  let cyr = 0, lat = 0;
  for (const ch of text.toLowerCase()) {
    if (ch >= 'а' && ch <= 'я' || ch === 'ё') cyr++;
    else if (ch >= 'a' && ch <= 'z') lat++;
  }
  return cyr >= lat ? 'ru' : 'en';
}

interface Nucleus { vowel: Vowel; start: number; end: number } // границы группы гласных в слове [start, end)

function ruNuclei(w: string): Nucleus[] {
  const out: Nucleus[] = [];
  for (let i = 0; i < w.length; i++) { const v = RU_VOWELS[w[i]!]; if (v) out.push({ vowel: v, start: i, end: i + 1 }); }
  return out;
}

function enNuclei(w: string): Nucleus[] {
  const isV = (c: string | undefined) => !!c && c in EN_SINGLE;
  const groups: Nucleus[] = [];
  let i = 0;
  while (i < w.length) {
    const c = w[i]!;
    // «y» — гласная, если не стоит перед гласной в начале слова («yes», «you»)
    const vowelHere = isV(c) && !(c === 'y' && (i === 0 || isV(w[i - 1])) && isV(w[i + 1]));
    if (!vowelHere) { i++; continue; }
    let j = i + 1;
    while (j < w.length && isV(w[j]) && !(w[j] === 'y' && isV(w[j + 1]))) j++;
    const grp = w.slice(i, j);
    const vowel = grp.length >= 2 ? (EN_DIGRAPH[grp.slice(0, 2)] ?? EN_SINGLE[grp[0]!]!) : EN_SINGLE[grp]!;
    groups.push({ vowel, start: i, end: j });
    i = j;
  }
  // Немая «e» на конце («make», «time») — не слог; «-ed» после не-t/d тоже («helped»).
  if (groups.length > 1) {
    const last = groups[groups.length - 1]!;
    if (last.end === w.length && w.slice(last.start) === 'e' && !/[^aeiouy]le$/.test(w)) groups.pop();
    else if (/[^aeiouytd]ed$/.test(w) && last.start === w.length - 2) groups.pop();
    else if (/[^aeiouyszxc]es$/.test(w) && !/(ch|sh)es$/.test(w) && last.start === w.length - 2) groups.pop();
  }
  return groups;
}

/** Слоги одного слова. */
function wordSyllables(raw: string, lang: Lang): Omit<Syllable, 'pauseBefore'>[] {
  const w = raw.toLowerCase();
  const labial = lang === 'ru' ? RU_LABIAL : EN_LABIAL;
  const nuclei = lang === 'ru' ? ruNuclei(w) : enNuclei(w);
  if (!nuclei.length) return [];
  const out: Omit<Syllable, 'pauseBefore'>[] = [];
  nuclei.forEach((n, k) => {
    const prevEnd = k === 0 ? 0 : nuclei[k - 1]!.end;
    const nextStart = k === nuclei.length - 1 ? w.length : nuclei[k + 1]!.start;
    const before = w.slice(prevEnd, n.start);         // согласные перед гласной (с хвостом прошлого слога)
    const after = w.slice(n.end, nextStart);          // согласные между этой гласной и следующей (или концом слова)
    const hasL = (x: string) => [...x].some((c) => labial.has(c));
    const clean = (x: string) => x.replace(/[ьъ'’]/g, '');
    const isLast = k === nuclei.length - 1;
    // Кластер между гласными: начало следующего слога — одна последняя согласная или допустимое начальное сочетание
    // (бл, пр, sp, tr…); остальное — конец этого слога.
    const onsetOf = (cl: string): string => (ONSET2[lang].test(clean(cl)) ? clean(cl).slice(-2) : clean(cl).slice(-1));
    const labialBefore = k === 0 ? hasL(before) : hasL(onsetOf(before));
    const coda = isLast ? clean(after) : clean(after).slice(0, Math.max(0, clean(after).length - onsetOf(after).length));
    const labialAfter = hasL(coda);
    out.push({ vowel: n.vowel, labialBefore, labialAfter, wordStart: k === 0, weight: Math.max(1, (n.end - n.start) + Math.min(3, before.length) * 0.5 + Math.min(3, coda.length) * 0.5) });
  });
  return out;
}

/** Фраза между знаками препинания: номера первого и последнего слога и знак в конце ('' — текст кончился без знака). */
export interface Phrase { first: number; last: number; mark: '.' | '!' | '?' | ',' | '' }

const MARK_OF: Record<string, Phrase['mark']> = { '.': '.', '…': '.', ';': '.', '\n': '.', '!': '!', '?': '?', ',': ',', ':': ',', '—': ',', '–': ',' };

/** Слоги всей реплики с паузами по знакам препинания. Цифры и символы пропускаются (их ровняет звук). */
export function textToSyllables(text: string, lang: Lang = detectLang(text)): Syllable[] {
  return analyzeText(text, lang).syllables;
}

/** Слоги и фразы: фразы нужны жестам (вопрос, восклицание, перечисление). */
export function analyzeText(text: string, lang: Lang = detectLang(text)): { syllables: Syllable[]; phrases: Phrase[] } {
  const out: Syllable[] = [];
  const phrases: Phrase[] = [];
  let pause: 0 | 1 | 2 = 0, phraseStart = 0;
  const tokens = text.match(/[\p{L}'’]+|[^\p{L}\s]|\n/gu) ?? [];
  const close = (mark: Phrase['mark']) => {
    if (out.length > phraseStart) { phrases.push({ first: phraseStart, last: out.length - 1, mark }); phraseStart = out.length; }
    else if (phrases.length && (mark === '?' || mark === '!')) phrases[phrases.length - 1]!.mark = mark;
  };
  for (const t of tokens) {
    if (SENTENCE_END.has(t)) { pause = 2; close(MARK_OF[t] ?? '.'); continue; }
    if (CLAUSE_END.has(t)) { if (pause < 1) pause = 1; if (MARK_OF[t]) close(MARK_OF[t]!); continue; }
    if (!/\p{L}/u.test(t)) continue;
    const isCyr = /[а-яё]/i.test(t);
    const tl: Lang = lang === 'ru' ? (isCyr ? 'ru' : 'en') : (/[a-z]/i.test(t) ? 'en' : 'ru');
    const syl = wordSyllables(t, tl);
    syl.forEach((s, k) => { out.push({ ...s, pauseBefore: k === 0 ? pause : 0 }); });
    if (syl.length) pause = 0;
  }
  close('');
  return { syllables: out, phrases };
}
