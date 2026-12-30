// Рот по речи без графики: то, что нужно звуковому окну и мини-приложению. Движок (index.ts) тянет three, этот вход — нет.
export { buildMouthTrack, buildMouthTrackFrom, mouthAt, alignSyllables, MOUTH_LEAD_MS, MOUTH_MIN_HOLD_MS, type MouthEvent, type MouthTrack, type SpeechPhrase, type SpeechAccent } from './lipsync.ts';
export { analyzeSpeech, type Nucleus, type SpeechAnalysis } from './lipsync-audio.ts';
export { VowelTracker, guessVowel, type VowelGuess } from './lipsync-spectrum.ts';
export { detectLang, textToSyllables, analyzeText, type Lang, type Syllable, type Vowel, type Phrase } from './lipsync-text.ts';
