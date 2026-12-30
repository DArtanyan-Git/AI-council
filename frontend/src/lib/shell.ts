// The window of AI Council in its own desktop shell (desktop-ywon). In a browser and on a phone there is none.
export interface ShellVoice { hears: boolean; speaks: boolean; wake: boolean; running: boolean; ready: boolean; listening: string | null }
interface Shell {
  voice(): Promise<ShellVoice | null>;
  say(text: string): Promise<boolean | null>;
  dictate(): Promise<{ ok: boolean; reason?: string } | null>;
  onDictation(fn: (state: { on: boolean; text?: string | null }) => void): () => void;
}
export const shell: Shell | undefined = (window as any).councilShell;

let off: (() => void) | undefined;
/** The character is listening for a text field now. The next call of shellDictation stops it. */
export const shellDictating = () => !!off;

/** Dictation with the hearing of the character: on this computer, without keys. False: it cannot hear, use another way.
 *  `once` ends after the first phrase. */
export async function shellDictation(onText: (text: string) => void, onState: (on: boolean) => void, once = false): Promise<boolean> {
  if (!shell) return false;
  if (off) { await shell.dictate().catch(() => null); return true; } // its last state arrives through the first call
  off = shell.onDictation((s) => {
    onState(s.on);
    if (s.text) {
      onText(s.text);
      if (once) void shell.dictate(); // the second call stops
    }
    if (!s.on) { off?.(); off = undefined; }
  });
  const res = await shell.dictate().catch(() => null);
  if (res?.ok) return true;
  if (res?.reason === "stopped") { onState(false); return true; }
  off?.();
  off = undefined;
  return false;
}
