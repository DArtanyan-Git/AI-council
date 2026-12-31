// The desktop session and full chat share messages and voice preferences via WebSocket.
import { get, post, put } from "./api";
import { shellDictating, shellDictation } from "./shell";
import { buildTextMouthTrack } from "./ywonLipsync";
import type { CharacterState } from "../ywon-engine/shared-types.ts";
import type { MouthTrack } from "../ywon-engine/lipsync.ts";
import type { Lang, Message, Room } from "./types";

export interface AssistantPermissions {
  open_links_apps: boolean;
  read_screen: boolean;
  input_control: boolean;
  app_control: boolean;
  overlay_autostart: boolean;
  shell: boolean;
  target_mode: string;
}

export type SettingsTab = "connections" | "character" | "memory" | "voice" | "remote" | "security" | "doctor" | "help";

export interface AssistantCallbacks {
  onOpenSettings?: (tab: SettingsTab) => void;
  onSelectRoom?: (roomId: string) => void;
  onSummonCouncil?: () => void;
  onHideWidget?: () => void;
  onToast?: (msg: string) => void;
}

class AssistantStore {
  room = $state<Room | null>(null);
  messages = $state<Message[]>([]);
  rollingSummary = $state("");
  permissions = $state<AssistantPermissions>({
    open_links_apps: true,
    read_screen: false,
    input_control: false,
    app_control: true,
    overlay_autostart: true,
    shell: false,
    target_mode: "ai_council",
  });
  seatId = $state("");
  activeSeatInfo = $state<{ seat_id: string; seat_name: string; provider_id: string; model: string } | null>(null);

  charState = $state<CharacterState>("idle");
  sending = $state(false);
  recording = $state(false);
  wakeListening = $state(false);
  speakAloud = $state(false);

  lastReplyText = $state("");
  lastReplyImage = $state("");
  mouthTrack = $state<MouthTrack | null>(null);
  spokenText = $state("");
  speechEmotion = $state<string | null>(null);
  talkLevel = $state(0);

  overlayRunning = $state(false);
  overlaySupported = $state(false);

  /** Settings of the screen character and what they can be (voices, apps to attach to). */
  character = $state<any>(null);
  characterInfo = $state<any>(null);

  private mediaRecorder: MediaRecorder | null = null;
  private audioChunks: Blob[] = [];
  private speechGeneration = 0;
  private recordingGeneration = 0;
  private speechRec: any = null;
  private wakeRec: any = null;
  private activeUtterance: SpeechSynthesisUtterance | null = null;
  private levelDecayTimer: number | null = null;

  async loadHistory() {
    try {
      const res = await get("/api/assistant/history");
      this.speakAloud = !!(await get("/api/voice/status").catch(() => null))?.tts_enabled;
      this.room = res.room || null;
      this.messages = res.messages || [];
      this.rollingSummary = res.rolling_summary || "";
      if (res.permissions) this.permissions = { ...this.permissions, ...res.permissions };
      if (!this.seatId && this.room?.seats?.length) {
        this.seatId = this.room.seats[0].id;
      }
      const lastBot = [...this.messages].reverse().find((m) => m.sender !== "user");
      if (lastBot) {
        this.lastReplyText = lastBot.content || "";
        const img = lastBot.meta?.images?.[0]?.url || "";
        if (img) this.lastReplyImage = img;
      }
    } catch {
      /* ignore */
    }
  }

  async refreshOverlayStatus() {
    try {
      const st = await get("/api/assistant/overlay/status");
      this.overlayRunning = !!st.running;
      this.overlaySupported = !!st.supported;
    } catch {
      /* ignore */
    }
  }

  async loadCharacter() {
    this.characterInfo = await get("/api/assistant/character");
    this.character = this.characterInfo.settings;
  }

  async setCharacter(changes: Record<string, unknown>, onToast?: (m: string) => void) {
    try {
      this.character = (await put("/api/assistant/character", changes)).settings;
    } catch (err: any) {
      onToast?.(err?.message || "Не удалось сохранить");
      await this.loadCharacter().catch(() => {}); // the control shows what is really saved
    }
  }

  /** Attach the character to an AI app: the server also connects that app through MCP. */
  async attach(target: string): Promise<string> {
    const res = await post("/api/assistant/attach", { target });
    this.permissions = { ...this.permissions, ...res.permissions };
    return res.message;
  }

  async setPermissions(partial: Partial<AssistantPermissions>, onToast?: (m: string) => void) {
    try {
      const next = { ...this.permissions, ...partial };
      const res = await put("/api/assistant/permissions", next);
      if (res.permissions) this.permissions = { ...this.permissions, ...res.permissions };
      onToast?.("Настройки помощника сохранены");
    } catch (err: any) {
      onToast?.(err?.message || "Не удалось сохранить разрешения");
    }
  }

  async toggleDesktopOverlay(onToast?: (m: string) => void): Promise<boolean> {
    try {
      const res = await post(this.overlayRunning ? "/api/assistant/overlay/stop" : "/api/assistant/overlay/start", {});
      this.overlayRunning = !!res.running;
      if (this.overlayRunning) {
        onToast?.("3D Ювон закреплён на рабочем столе поверх всех окон");
      } else if (res.ok) {
        onToast?.("Экранный виджет Ювона на рабочем столе закрыт");
      } else {
        onToast?.(res.error || "Не удалось запустить экранный виджет");
      }
      return this.overlayRunning;
    } catch (err: any) {
      onToast?.(err?.message || "Ошибка управления экранным виджетом");
      return this.overlayRunning;
    }
  }

  handleWsEvent(ev: any) {
    if (!ev) return;
    if (ev.type === "voice_settings") {
      this.speakAloud = !!ev.tts_enabled;
      if (!this.speakAloud) this.stopSpeaking();
    }
    if (ev.type === "assistant_message_created" && ev.message) {
      const msg: Message = ev.message;
      if (!this.messages.some((m) => m.id === msg.id)) {
        this.messages = [...this.messages, msg];
      }
      if (msg.sender !== "user") {
        this.lastReplyText = msg.content || "";
        const img = msg.meta?.images?.[0]?.url || "";
        if (img) this.lastReplyImage = img;
      }
    } else if (ev.type === "assistant_permissions_updated" && ev.permissions) {
      this.permissions = { ...this.permissions, ...ev.permissions };
    } else if (ev.type === "character_settings" && ev.settings) {
      this.character = ev.settings;
    } else if (ev.type === "desktop_command" && ev.command === "character") {
      this.overlayRunning = !!ev.on;
    }
  }

  stopSpeaking() {
    this.speechGeneration++;
    try { window.speechSynthesis?.cancel(); } catch { /* ignore */ }
    this.activeUtterance = null;
    if (this.levelDecayTimer) {
      clearInterval(this.levelDecayTimer);
      this.levelDecayTimer = null;
    }
    this.mouthTrack = null;
    this.spokenText = "";
    this.speechEmotion = null;
    this.talkLevel = 0;
    if (this.charState === "speaking") this.charState = "idle";
  }

  stopAll() {
    this.stopSpeaking();
    this.stopWakeWord();
    this.recordingGeneration++;
    try { this.mediaRecorder?.stop(); } catch { /* ignore */ }
    try { this.speechRec?.stop(); } catch { /* ignore */ }
    this.recording = false;
    this.charState = "idle";
  }

  async speak(raw: string, lang: Lang = "ru") {
    if (!this.speakAloud || typeof window === "undefined" || !("speechSynthesis" in window)) return;
    try {
      this.stopSpeaking();
      const generation = this.speechGeneration;
      const norm = await post("/api/voice/speech-text", { text: raw }).catch(() => ({ speech: raw }));
      const txt = (norm.speech || raw).trim();
      if (!txt || !this.speakAloud || generation !== this.speechGeneration) return;

      const rate = 1.04;
      const track = buildTextMouthTrack(txt, rate);
      const utt = new SpeechSynthesisUtterance(txt);
      utt.lang = lang === "en" ? "en-US" : "ru-RU";
      utt.rate = rate;
      this.activeUtterance = utt;

      utt.onstart = () => {
        this.charState = "speaking";
        this.spokenText = txt;
        this.mouthTrack = track;
        this.speechEmotion = txt.includes("!") ? "happy" : txt.includes("?") ? "curious" : "neutral";
        this.talkLevel = 0.65;
        if (this.levelDecayTimer) clearInterval(this.levelDecayTimer);
        this.levelDecayTimer = window.setInterval(() => {
          this.talkLevel = Math.max(0.18, this.talkLevel * 0.82);
        }, 70);
      };
      utt.onboundary = () => {
        this.talkLevel = 0.92;
      };
      utt.onend = utt.onerror = () => {
        if (this.activeUtterance === utt) {
          this.stopSpeaking();
        }
      };
      window.speechSynthesis.speak(utt);
    } catch {
      /* ignore */
    }
  }

  async sendMessage(text: string, activeRoomId = "", lang: Lang = "ru", cb: AssistantCallbacks = {}) {
    const clean = (text || "").trim();
    if (!clean || this.sending) return;
    this.sending = true;
    this.charState = "thinking";
    this.lastReplyImage = "";

    const tempId = -Date.now();
    this.messages = [
      ...this.messages,
      {
        id: tempId,
        room_id: this.room?.id || "",
        sender: "user",
        sender_label: "Вы",
        sender_type: "user",
        content: clean,
        via: "assistant",
        round_num: 0,
        is_error: false,
        meta: {},
        created_at: new Date().toISOString(),
      },
    ];

    try {
      const res = await post("/api/assistant/chat", {
        room_id: activeRoomId,
        seat_id: this.seatId,
        message: clean,
      });

      // Unified voice commands (matches backend/voice/commands.py exactly!)
      if (res.command === "stop_speaking") {
        this.stopAll();
        this.messages = this.messages.filter((m) => m.id !== tempId);
        this.lastReplyText = "Хорошо, молчу.";
        cb.onToast?.("Озвучка остановлена");
        return;
      }
      if (["delivered", "stopped", "replaced"].includes(res.command)) {
        this.charState = "idle";
        await this.loadHistory();
        return;
      }
      if (res.command === "hide_assistant") {
        this.stopAll();
        this.messages = this.messages.filter((m) => m.id !== tempId);
        cb.onHideWidget?.();
        return;
      }
      if (res.command === "summon_council") {
        this.messages = this.messages.filter((m) => m.id !== tempId);
        this.lastReplyText = "Переключаю на совет!";
        this.charState = "idle";
        cb.onSummonCouncil?.();
        return;
      }

      if (res.seat_id) {
        this.activeSeatInfo = {
          seat_id: res.seat_id,
          seat_name: res.seat_name || "Ювон",
          provider_id: res.provider_id || "",
          model: res.model || "",
        };
      }

      this.lastReplyText = res.reply || "Готово.";
      if (res.pc_action?.url) this.lastReplyImage = res.pc_action.url;

      await this.loadHistory();

      if (res.captured?.reminders?.length) {
        cb.onToast?.(`Напоминание: «${res.captured.reminders[0].title}»`);
      } else if (res.captured?.preferences?.length) {
        cb.onToast?.("Сохранил в личную память");
      }

      for (const act of res.actions || []) {
        if (act.action === "open_settings" && act.tab) {
          cb.onOpenSettings?.(act.tab);
        } else if ((act.action === "create_council" || act.action === "send_to_council") && act.ok && act.room_id) {
          cb.onSelectRoom?.(act.room_id);
        } else if (act.ok === false && act.error) {
          cb.onToast?.(act.error);
        }
      }

      this.charState = "idle";
      if (!this.overlayRunning) this.speak(this.lastReplyText, lang);
    } catch (err: any) {
      this.messages = this.messages.filter((m) => m.id !== tempId);
      this.charState = "error";
      this.lastReplyText = err?.message || "Не удалось получить ответ";
      cb.onToast?.(this.lastReplyText);
      setTimeout(() => {
        if (this.charState === "error") this.charState = "idle";
      }, 2500);
    } finally {
      this.sending = false;
    }
  }

  /** Unified dictation using the app's configured Whisper backend (local/Groq/OpenAI) with clean browser fallback. */
  async toggleDictation(
    onTranscript: (text: string) => void,
    lang: Lang = "ru",
    onToast?: (msg: string) => void
  ) {
    if (this.recording) {
      this.recording = false;
      if (shellDictating()) { await shellDictation(() => {}, () => {}); this.charState = "idle"; return; }
      try { this.mediaRecorder?.stop(); } catch { /* ignore */ }
      try { this.speechRec?.stop(); } catch { /* ignore */ }
      if (this.charState === "listening") this.charState = "idle";
      return;
    }

    this.stopWakeWord();
    const generation = ++this.recordingGeneration;
    const vs = await get("/api/voice/status").catch(() => null);
    if (generation !== this.recordingGeneration) return;
    if (["auto", "browser"].includes(vs?.engine ?? "auto") && await shellDictation(onTranscript, (on) => {
      this.recording = on;
      this.charState = on ? "listening" : "idle";
    }, true)) return;
    const useBackend =
      vs && (vs.local_ready || vs.cloud_ready?.groq || vs.cloud_ready?.openai) && vs.engine !== "browser";

    if (useBackend && navigator.mediaDevices?.getUserMedia) {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        if (generation !== this.recordingGeneration) { stream.getTracks().forEach(t => t.stop()); return; }
        this.audioChunks = [];
        this.mediaRecorder = new MediaRecorder(stream);
        this.mediaRecorder.ondataavailable = (ev) => {
          if (ev.data.size) this.audioChunks.push(ev.data);
        };
        this.mediaRecorder.onstop = async () => {
          stream.getTracks().forEach((tr) => tr.stop());
          if (generation !== this.recordingGeneration) return;
          const blob = new Blob(this.audioChunks, { type: "audio/webm" });
          const b64 = await new Promise<string>((resolve) => {
            const r = new FileReader();
            r.onload = () => resolve(String(r.result || ""));
            r.readAsDataURL(blob);
          });
          try {
            const res = await post("/api/voice/transcribe", { audio_b64: b64, filename: "assistant.webm" });
            let txt = (res.text || "").trim();
            if (txt && vs?.polish_enabled) {
              const p = await post("/api/voice/polish", { text: txt }).catch(() => ({ polished: txt }));
              txt = (p.polished || txt).trim();
            }
            if (txt && generation === this.recordingGeneration) onTranscript(txt);
          } catch (err: any) {
            onToast?.(err?.message || "Ошибка распознавания речи");
          }
        };
        this.mediaRecorder.start();
        this.recording = true;
        this.charState = "listening";
        return;
      } catch {
        /* fallback to browser speech */
      }
    }

    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SR) {
      onToast?.("Диктовка недоступна: установите Whisper или ключ Groq/OpenAI в Настройках → Голос.");
      return;
    }
    this.speechRec = new SR();
    this.speechRec.lang = lang === "en" ? "en-US" : "ru-RU";
    this.speechRec.interimResults = false;
    this.speechRec.onresult = async (ev: any) => {
      if (generation !== this.recordingGeneration) return;
      const raw = (ev.results?.[0]?.[0]?.transcript || "").trim();
      if (!raw) return;
      const p = await post("/api/voice/polish", { text: raw }).catch(() => ({ polished: raw }));
      onTranscript((p.polished || raw).trim());
    };
    this.speechRec.onend = () => {
      this.recording = false;
      if (this.charState === "listening") this.charState = "idle";
    };
    this.speechRec.onerror = () => {
      this.recording = false;
      if (this.charState === "listening") this.charState = "idle";
      onToast?.("Не удалось получить доступ к микрофону");
    };
    this.recording = true;
    this.charState = "listening";
    this.speechRec.start();
  }

  stopWakeWord() {
    this.wakeListening = false;
    try { this.wakeRec?.stop(); } catch { /* ignore */ }
    this.wakeRec = null;
  }

  toggleWakeWord(onCommand: (cmd: string) => void, onWakeOnly: () => void, lang: Lang = "ru", onToast?: (m: string) => void) {
    if (this.wakeListening) {
      this.stopWakeWord();
      return;
    }
    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SR) {
      onToast?.("Ожидание имени «Ювон» использует микрофон Chrome/Edge");
      return;
    }
    this.wakeRec = new SR();
    this.wakeRec.lang = lang === "en" ? "en-US" : "ru-RU";
    this.wakeRec.continuous = true;
    this.wakeRec.interimResults = false;
    this.wakeRec.onresult = (ev: any) => {
      const lastRes = ev.results?.[ev.results.length - 1];
      const txt = (lastRes?.[0]?.transcript || "").trim();
      const m = txt.match(/(?:ювон|ywon|юван|эвон)[,\s]+(.+)/i);
      if (m && m[1]?.trim()) {
        onCommand(m[1].trim());
      } else if (/^(?:ювон|ywon)$/i.test(txt)) {
        onWakeOnly();
      }
    };
    this.wakeRec.onend = () => {
      if (this.wakeListening) {
        try { this.wakeRec.start(); } catch { this.wakeListening = false; }
      }
    };
    this.wakeRec.onerror = () => {
      this.wakeListening = false;
    };
    this.wakeListening = true;
    this.wakeRec.start();
    onToast?.("Ювон ждёт имя «Ювон …» (красное кольцо у уха активно)");
  }
}

export const assistantStore = new AssistantStore();
