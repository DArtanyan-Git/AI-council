// Real text-to-MouthTrack builder powered by Ywon's original syllable/phrase analyzer (ywon-engine/lipsync-text.ts).
// Produces genuine viseme events (A, E, I, O, U, MBP, closed), phrase boundaries, and word accents for CharacterView.setMouthTrack().
import { analyzeText, detectLang } from "../ywon-engine/lipsync-text.ts";
import { MOUTH_LEAD_MS, MOUTH_MIN_HOLD_MS, type MouthEvent, type MouthTrack, type SpeechAccent, type SpeechPhrase } from "../ywon-engine/lipsync.ts";

export function buildTextMouthTrack(text: string, rate = 1.04): MouthTrack {
  const clean = (text || "").trim();
  const lang = detectLang(clean);
  const { syllables, phrases } = analyzeText(clean, lang);
  if (!syllables.length) {
    return { events: [], durationMs: 0, syllables: 0, nuclei: 0, matched: 0, phrases: [], accents: [] };
  }

  // Natural speaking pace (~185 ms per weighted syllable at rate=1.0, plus punctuation pauses)
  const baseUnitMs = 155 / Math.max(0.6, Math.min(1.6, rate));
  const items: { on: number; end: number; vowel: string; labialBefore: boolean; labialAfter: boolean; wordStart: boolean }[] = [];
  let cursor = 60;

  for (const s of syllables) {
    if (s.pauseBefore === 2) cursor += 340 / rate;
    else if (s.pauseBefore === 1) cursor += 180 / rate;
    const dur = Math.max(95, Math.min(290, s.weight * baseUnitMs));
    items.push({
      on: cursor,
      end: cursor + dur,
      vowel: s.vowel,
      labialBefore: s.labialBefore,
      labialAfter: s.labialAfter,
      wordStart: s.wordStart,
    });
    cursor += dur + 18;
  }

  const raw: MouthEvent[] = [];
  for (let k = 0; k < items.length; k++) {
    const it = items[k]!;
    const vt = Math.max(0, it.on - MOUTH_LEAD_MS);
    if (it.labialBefore) {
      raw.push({ t: Math.max(0, vt - 55), v: "MBP" });
    }
    raw.push({ t: vt, v: it.vowel });
    if (it.labialAfter) {
      raw.push({ t: Math.max(vt + MOUTH_MIN_HOLD_MS, it.end - 35), v: "MBP" });
    }
    const next = items[k + 1];
    if (!next || next.on - it.end >= 130) {
      raw.push({ t: it.end, v: "closed" });
    }
  }

  raw.sort((a, b) => a.t - b.t);
  const events: MouthEvent[] = [];
  for (const e of raw) {
    const prev = events[events.length - 1];
    if (prev && prev.v === e.v) continue;
    if (prev && e.t - prev.t < MOUTH_MIN_HOLD_MS) continue;
    events.push(e);
  }
  const lastEv = events[events.length - 1];
  if (lastEv && lastEv.v !== "closed") {
    events.push({ t: lastEv.t + MOUTH_MIN_HOLD_MS, v: "closed" });
  }

  const speechPhrases: SpeechPhrase[] = phrases
    .filter((p) => items[p.first] && items[p.last])
    .map((p) => ({
      startMs: items[p.first]!.on,
      endMs: items[p.last]!.end,
      mark: p.mark,
      syllables: p.last - p.first + 1,
    }));

  const accents: SpeechAccent[] = [];
  phrases.forEach((p, pi) => {
    for (let i = p.first; i <= p.last; i++) {
      if (items[i]?.wordStart && (i === p.first || (i - p.first) % 2 === 0)) {
        accents.push({ t: items[i]!.on, strength: i === p.first ? 0.85 : 0.55, phrase: pi });
      }
    }
  });

  return {
    events,
    durationMs: cursor + 80,
    syllables: syllables.length,
    nuclei: syllables.length,
    matched: syllables.length,
    phrases: speechPhrases,
    accents,
  };
}
