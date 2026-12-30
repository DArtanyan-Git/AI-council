<script lang="ts">
  import { onDestroy, onMount } from "svelte";
  import * as THREE from "three";
  import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
  import {
    ExternalLink,
    Home,
    MessageCircle,
    MessageCircleOff,
    Mic,
    MicOff,
    PenLine,
    Send,
    SlidersHorizontal,
    Square,
    X,
  } from "@lucide/svelte";
  import { post } from "../lib/api";
  import { drawGenieFace, hasCast, loadCast, makeGenie } from "../hall/genies.js";
  import MarkdownView from "./MarkdownView.svelte";
  import type { Lang, Room } from "../lib/types";

  export type WidgetViewMode = "character" | "reactor" | "hidden";
  export type WidgetSize = "sm" | "md" | "lg";

  interface Props {
    activeRoom: Room | null;
    lang: Lang;
    standalone?: boolean;
    viewMode: WidgetViewMode;
    onChangeViewMode: (m: WidgetViewMode) => void;
    onOpenFullChat: () => void;
    onOpenSettings: (tab: "connections" | "memory" | "voice" | "remote" | "security" | "doctor" | "help") => void;
    onRoomChanged?: (roomId: string) => void;
    onToast?: (msg: string) => void;
  }

  let {
    activeRoom,
    lang,
    standalone = false,
    viewMode,
    onChangeViewMode,
    onOpenFullChat,
    onOpenSettings,
    onRoomChanged,
    onToast,
  }: Props = $props();

  const SIZES: Record<WidgetSize, { charW: number; charH: number; reactor: number }> = {
    sm: { charW: 132, charH: 176, reactor: 72 },
    md: { charW: 172, charH: 230, reactor: 92 },
    lg: { charW: 224, charH: 298, reactor: 118 },
  };

  let size = $state<WidgetSize>(
    (typeof localStorage !== "undefined" && (localStorage.getItem("ywon_widget_size") as WidgetSize)) || "md"
  );
  let pos = $state<{ x: number; y: number }>(loadInitialPos());
  let dragging = $state(false);
  let dragStart = { px: 0, py: 0, x: 0, y: 0, moved: false };
  let dragVel = { vx: 0, vy: 0 };

  // Authentic Ywon states: idle | listening | thinking | speaking | working | error
  let ywonState = $state<"idle" | "listening" | "thinking" | "speaking" | "error">("idle");
  let quickOpen = $state(false);
  let viewMenuOpen = $state(false);
  let bubbleVisible = $state(false);
  let bubbleComposing = $state(false);
  let input = $state("");
  let replyText = $state("");
  let replyImage = $state("");
  let sending = $state(false);
  let recording = $state(false);
  let wakeListening = $state(false);
  let speakAloud = $state(true);
  let speechLevel = $state(0);

  let canvasEl = $state<HTMLCanvasElement | null>(null);
  let widgetRootEl = $state<HTMLDivElement | null>(null);
  let bubbleInputEl = $state<HTMLTextAreaElement | null>(null);
  let speechRec: any = null;
  let wakeRec: any = null;
  let hideBubbleTimer: number | null = null;
  let talkLevelTimer: number | null = null;
  let desktopWinRect = { x: 0, y: 0, w: 540, h: 420 };
  let nativeDragging = false;
  let nativeDragLast = { sx: 0, sy: 0, moved: false };

  // 3D character renderer state
  let renderer: THREE.WebGLRenderer | null = null;
  let scene: THREE.Scene | null = null;
  let camera: THREE.PerspectiveCamera | null = null;
  let genie: any = null;
  let rafId = 0;
  let castAvailable = $state(true);
  let pointerScreen = { x: 0, y: 0 };

  function loadInitialPos(): { x: number; y: number } {
    if (typeof window === "undefined") return { x: 900, y: 420 };
    try {
      const saved = JSON.parse(localStorage.getItem("ywon_widget_pos") || "null");
      if (saved && typeof saved.x === "number" && typeof saved.y === "number") {
        return clampPos(saved.x, saved.y, 180, 230);
      }
    } catch {
      /* ignore */
    }
    return {
      x: Math.max(24, window.innerWidth - 208),
      y: Math.max(76, window.innerHeight - 310),
    };
  }

  function currentDims() {
    const d = SIZES[size] || SIZES.md;
    return viewMode === "reactor" ? { w: d.reactor, h: d.reactor } : { w: d.charW, h: d.charH };
  }

  function clampPos(x: number, y: number, w: number, h: number) {
    if (typeof window === "undefined") return { x, y };
    return {
      x: Math.max(8, Math.min(window.innerWidth - w - 8, x)),
      y: Math.max(48, Math.min(window.innerHeight - h - 8, y)),
    };
  }

  const dims = $derived(currentDims());
  const bubbleSide = $derived<"left" | "right">(
    typeof window !== "undefined" && pos.x + dims.w / 2 > window.innerWidth * 0.48 ? "left" : "right"
  );

  function setSize(next: WidgetSize) {
    size = next;
    try { localStorage.setItem("ywon_widget_size", next); } catch { /* ignore */ }
    const d = currentDims();
    pos = clampPos(pos.x, pos.y, d.w, d.h);
  }

  function savePos() {
    try { localStorage.setItem("ywon_widget_pos", JSON.stringify(pos)); } catch { /* ignore */ }
  }

  // ---------- 3D Ywon Character Renderer ----------
  function dispose3D() {
    if (rafId) cancelAnimationFrame(rafId);
    rafId = 0;
    try { genie?.dispose(); } catch { /* ignore */ }
    genie = null;
    try { renderer?.dispose(); } catch { /* ignore */ }
    renderer = null;
    scene = null;
    camera = null;
  }

  async function mount3D() {
    dispose3D();
    if (!canvasEl || viewMode !== "character") return;
    const ok = await loadCast();
    if (!ok || !hasCast || !canvasEl || viewMode !== "character") {
      castAvailable = false;
      return;
    }
    castAvailable = true;

    const d = SIZES[size];
    renderer = new THREE.WebGLRenderer({ canvas: canvasEl, alpha: true, antialias: true, powerPreference: "high-performance" });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(d.charW, d.charH, false);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.12;

    scene = new THREE.Scene();
    const pmrem = new THREE.PMREMGenerator(renderer);
    scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    pmrem.dispose();

    camera = new THREE.PerspectiveCamera(31, d.charW / d.charH, 0.1, 40);
    camera.position.set(0, 1.35, 6.2);
    camera.lookAt(0, 1.15, 0);

    const keyLight = new THREE.DirectionalLight("#ffffff", 1.75);
    keyLight.position.set(2.8, 4.5, 4.2);
    const rimLight = new THREE.DirectionalLight("#8a78ff", 1.3);
    rimLight.position.set(-3.2, 2.2, -2.5);
    const fill = new THREE.HemisphereLight("#e8f0ff", "#242833", 0.9);
    scene.add(keyLight, rimLight, fill);

    genie = makeGenie("ywon", "#8a78ff");
    scene.add(genie.root);

    let last = performance.now();
    let yawCur = 0;
    let pitchCur = 0;
    const startTs = last;

    const tick = (now: number) => {
      rafId = requestAnimationFrame(tick);
      if (!renderer || !scene || !camera || !genie) return;
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      const t = (now - startTs) / 1000;

      // Smooth cursor gaze relative to widget head center (works both in-page and across the whole Windows desktop!)
      const headX = standalone ? desktopWinRect.x + desktopWinRect.w - dims.w * 0.5 - 12 : pos.x + dims.w * 0.5;
      const headY = standalone ? desktopWinRect.y + desktopWinRect.h - dims.h * 0.7 - 12 : pos.y + dims.h * 0.3;
      const targetYaw = Math.max(-0.85, Math.min(0.85, (pointerScreen.x - headX) / 420));
      const targetPitch = Math.max(-0.45, Math.min(0.45, (pointerScreen.y - headY) / 360));
      yawCur += (targetYaw - yawCur) * Math.min(1, dt * 6);
      pitchCur += (targetPitch - pitchCur) * Math.min(1, dt * 6);

      // Gentle drag tilt + hovering
      const lean = Math.max(-0.25, Math.min(0.25, dragVel.vy * 0.0004));
      const roll = Math.max(-0.22, Math.min(0.22, -dragVel.vx * 0.0005));
      dragVel.vx *= 0.85;
      dragVel.vy *= 0.85;

      const status =
        ywonState === "speaking"
          ? "speaking"
          : ywonState === "thinking"
            ? "thinking"
            : ywonState === "listening"
              ? "reading"
              : "idle";
      const blink = Math.sin(t * 0.85) > 0.985 ? 0.1 : 1;
      const x = {
        by: Math.sin(t * 2.1) * 0.09,
        rise: ywonState === "listening" ? 0.08 : 0,
        lean,
        pitch: pitchCur,
        yaw: yawCur,
        roll,
        open: ywonState === "thinking" ? 0.85 : 0,
        talk: ywonState === "speaking" ? Math.max(0.45, speechLevel) : 0,
        power: 1,
      };
      const st = { status, tool: ywonState === "listening" ? "peers" : "", verdict: ywonState === "error" ? "disagree" : "" };
      genie.power(1);
      genie.move({
        x,
        st,
        state: { step: ywonState === "idle" ? "idle" : "run" },
        T: t,
        t,
        dt,
        listening: ywonState === "listening" || recording || wakeListening,
      });
      drawGenieFace(
        genie,
        {
          lookX: yawCur,
          lookY: -pitchCur,
          eye: blink,
          talk: x.talk,
          happy: ywonState === "speaking" ? 0.3 : 0,
          angry: ywonState === "error" ? 0.8 : 0,
        },
        st,
        t
      );
      renderer.render(scene, camera);
    };
    rafId = requestAnimationFrame(tick);
  }

  $effect(() => {
    const mode = viewMode;
    const sz = size;
    const el = canvasEl;
    if (mode === "character" && el) {
      sz;
      mount3D();
    } else {
      dispose3D();
    }
  });

  // ---------- Dragging (in-page OR native OS desktop window!) ----------
  function onDragStart(e: PointerEvent) {
    if (e.button !== 0) return;
    if ((e.target as HTMLElement)?.closest("button, textarea, input, .ywon-bubble, .ywon-quickbar, .ywon-view-pop")) return;
    if (standalone) {
      const pyApi = (window as any).pywebview?.api;
      if (pyApi?.move_by) {
        nativeDragging = true;
        nativeDragLast = { sx: e.screenX, sy: e.screenY, moved: false };
        (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
      } else {
        openWriteBubble();
      }
      return;
    }
    dragging = true;
    dragStart = { px: e.clientX, py: e.clientY, x: pos.x, y: pos.y, moved: false };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  }

  function onDragMove(e: PointerEvent) {
    if (standalone && nativeDragging) {
      const dx = e.screenX - nativeDragLast.sx;
      const dy = e.screenY - nativeDragLast.sy;
      if (Math.abs(dx) > 1 || Math.abs(dy) > 1) {
        nativeDragLast.moved = true;
        nativeDragLast.sx = e.screenX;
        nativeDragLast.sy = e.screenY;
        dragVel.vx = dx * 12;
        dragVel.vy = dy * 12;
        (window as any).pywebview?.api?.move_by?.(dx, dy);
      }
      return;
    }
    if (!dragging) return;
    const dx = e.clientX - dragStart.px;
    const dy = e.clientY - dragStart.py;
    if (Math.hypot(dx, dy) > 4) dragStart.moved = true;
    dragVel.vx = e.movementX * 14;
    dragVel.vy = e.movementY * 14;
    const d = currentDims();
    pos = clampPos(dragStart.x + dx, dragStart.y + dy, d.w, d.h);
  }

  function onDragEnd() {
    if (standalone && nativeDragging) {
      nativeDragging = false;
      if (!nativeDragLast.moved) openWriteBubble();
      return;
    }
    if (!dragging) return;
    dragging = false;
    if (dragStart.moved) {
      savePos();
    } else {
      // Short click on Ywon opens speech bubble / composer
      openWriteBubble();
    }
  }

  // ---------- Speech Bubble & Chat ----------
  function clearBubbleHide() {
    if (hideBubbleTimer) {
      clearTimeout(hideBubbleTimer);
      hideBubbleTimer = null;
    }
  }

  function openWriteBubble() {
    clearBubbleHide();
    bubbleVisible = true;
    bubbleComposing = true;
    viewMenuOpen = false;
    setTimeout(() => bubbleInputEl?.focus(), 35);
  }

  function stopAll() {
    try { window.speechSynthesis?.cancel(); } catch { /* ignore */ }
    try { speechRec?.stop(); } catch { /* ignore */ }
    if (talkLevelTimer) { clearInterval(talkLevelTimer); talkLevelTimer = null; }
    recording = false;
    speechLevel = 0;
    ywonState = "idle";
  }

  async function speakText(raw: string) {
    if (!speakAloud || typeof window === "undefined" || !("speechSynthesis" in window)) return;
    try {
      window.speechSynthesis.cancel();
      const norm = await post("/api/voice/speech-text", { text: raw }).catch(() => ({ speech: raw }));
      const txt = (norm.speech || raw).trim();
      if (!txt) return;
      const utt = new SpeechSynthesisUtterance(txt);
      utt.lang = lang === "en" ? "en-US" : "ru-RU";
      utt.rate = 1.04;
      utt.onstart = () => {
        ywonState = "speaking";
        if (talkLevelTimer) clearInterval(talkLevelTimer);
        talkLevelTimer = window.setInterval(() => {
          speechLevel = 0.35 + Math.random() * 0.65;
        }, 90);
      };
      utt.onend = utt.onerror = () => {
        if (talkLevelTimer) { clearInterval(talkLevelTimer); talkLevelTimer = null; }
        speechLevel = 0;
        if (ywonState === "speaking") ywonState = "idle";
      };
      window.speechSynthesis.speak(utt);
    } catch {
      /* ignore */
    }
  }

  async function sendToYwon(overrideText?: string) {
    const text = (overrideText ?? input).trim();
    if (!text || sending) return;
    clearBubbleHide();
    bubbleVisible = true;
    sending = true;
    ywonState = "thinking";
    replyImage = "";
    if (!overrideText) input = "";

    try {
      const res = await post("/api/assistant/chat", {
        room_id: activeRoom?.id || "",
        message: text,
      });
      if (res.command === "be_quiet") {
        stopAll();
        replyText = "Молчу.";
      } else if (res.command === "hide_widget") {
        onChangeViewMode("hidden");
        return;
      } else if (res.command === "summon_council") {
        replyText = "Собираю совет!";
      } else {
        replyText = res.reply || "Готово.";
        if (res.pc_action?.url) replyImage = res.pc_action.url;
        if (res.actions?.length) {
          for (const a of res.actions) {
            if (a.action === "open_settings") onOpenSettings(a.tab || "connections");
            else if ((a.action === "create_council" || a.action === "send_to_council") && a.room_id) {
              onRoomChanged?.(a.room_id);
            }
          }
        }
        if (res.captured?.reminders?.length) {
          onToast?.(`Напоминание: ${res.captured.reminders[0].title}`);
        }
        speakText(replyText);
      }
      ywonState = "idle";
    } catch (err: any) {
      ywonState = "error";
      replyText = err?.message || "Не удалось выполнить запрос";
      setTimeout(() => { if (ywonState === "error") ywonState = "idle"; }, 1800);
    } finally {
      sending = false;
    }
  }

  function toggleMic() {
    if (recording) {
      try { speechRec?.stop(); } catch { /* ignore */ }
      recording = false;
      if (ywonState === "listening") ywonState = "idle";
      return;
    }
    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SR) {
      onToast?.("Диктовка в виджете использует микрофон браузера");
      return;
    }
    stopWakeWord();
    speechRec = new SR();
    speechRec.lang = lang === "en" ? "en-US" : "ru-RU";
    speechRec.interimResults = false;
    speechRec.onresult = (ev: any) => {
      const txt = ev.results?.[0]?.[0]?.transcript || "";
      if (txt) {
        input = txt;
        sendToYwon(txt);
      }
    };
    speechRec.onend = () => {
      recording = false;
      if (ywonState === "listening") ywonState = "idle";
    };
    speechRec.onerror = () => {
      recording = false;
      if (ywonState === "listening") ywonState = "idle";
    };
    recording = true;
    ywonState = "listening";
    speechRec.start();
  }

  // Optional wake-word listening ("Ювон ...")
  function stopWakeWord() {
    wakeListening = false;
    try { wakeRec?.stop(); } catch { /* ignore */ }
    wakeRec = null;
  }

  function toggleWakeWord() {
    if (wakeListening) {
      stopWakeWord();
      return;
    }
    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SR) {
      onToast?.("Голосовой вызов по имени «Ювон» требует микрофон в Chrome/Edge");
      return;
    }
    wakeRec = new SR();
    wakeRec.lang = lang === "en" ? "en-US" : "ru-RU";
    wakeRec.continuous = true;
    wakeRec.interimResults = false;
    wakeRec.onresult = (ev: any) => {
      const lastRes = ev.results?.[ev.results.length - 1];
      const txt = (lastRes?.[0]?.transcript || "").trim();
      const m = txt.match(/(?:ювон|ywon|юван|эвон)[,\s]+(.+)/i);
      if (m && m[1]?.trim()) {
        sendToYwon(m[1].trim());
      } else if (/^(?:ювон|ywon)$/i.test(txt)) {
        openWriteBubble();
        replyText = "Слушаю!";
        speakText("Слушаю!");
      }
    };
    wakeRec.onend = () => {
      if (wakeListening) {
        try { wakeRec.start(); } catch { wakeListening = false; }
      }
    };
    wakeRec.onerror = () => {
      wakeListening = false;
    };
    wakeListening = true;
    wakeRec.start();
    onToast?.("Ювон ждёт имя «Ювон …» (кольцо у уха активно)");
  }

  async function pinToDesktopOverlay() {
    try {
      const res = await post("/api/assistant/overlay/start", {});
      if (res.ok) {
        onChangeViewMode("hidden");
        onToast?.("3D Ювон закреплён на рабочем столе поверх всех окон!");
        return;
      }
    } catch {
      /* fallback to popup window */
    }
    const url = `${window.location.origin}/?widget=1`;
    window.open(url, "ywon_overlay", "width=520,height=420,menubar=no,toolbar=no,location=no,status=no");
  }

  onMount(() => {
    const onMove = (e: PointerEvent) => {
      if (!standalone) {
        pointerScreen.x = e.clientX;
        pointerScreen.y = e.clientY;
      }
    };
    const onResize = () => {
      const d = currentDims();
      pos = clampPos(pos.x, pos.y, d.w, d.h);
    };
    window.addEventListener("pointermove", onMove, { passive: true });
    window.addEventListener("resize", onResize);

    // Bridge for native pywebview desktop overlay: global desktop cursor tracking + smart click-through
    if (standalone) {
      (window as any).__ywonDesktopCursor = (cx: number, cy: number, wx: number, wy: number, ww: number, wh: number) => {
        pointerScreen.x = cx;
        pointerScreen.y = cy;
        desktopWinRect = { x: wx, y: wy, w: ww, h: wh };
        const pyApi = (window as any).pywebview?.api;
        if (!pyApi?.set_click_through || nativeDragging) return;
        const lx = cx - wx;
        const ly = cy - wy;
        const insideWin = lx >= 0 && ly >= 0 && lx <= ww && ly <= wh;
        if (!insideWin) {
          pyApi.set_click_through(false);
          return;
        }
        const hitEls = document.elementsFromPoint(lx, ly);
        const overInteractive = hitEls.some((el) =>
          el.classList.contains("ywon-canvas") ||
          el.classList.contains("ywon-reactor") ||
          !!el.closest(".ywon-bubble, .ywon-quickbar, .ywon-view-pop")
        );
        pyApi.set_click_through(!overInteractive);
      };
    }

    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("resize", onResize);
      if (standalone) delete (window as any).__ywonDesktopCursor;
    };
  });

  onDestroy(() => {
    dispose3D();
    stopAll();
    stopWakeWord();
    clearBubbleHide();
  });
</script>

{#if viewMode !== "hidden" || standalone}
  <!-- svelte-ignore a11y_no_static_element_interactions -->
  <div
    bind:this={widgetRootEl}
    class="ywon-widget-root"
    class:is-standalone={standalone}
    class:is-dragging={dragging}
    data-state={ywonState}
    style:left={standalone ? "auto" : `${pos.x}px`}
    style:top={standalone ? "auto" : `${pos.y}px`}
    style:width={`${dims.w}px`}
    style:height={`${dims.h}px`}
    style:--lvl={speechLevel.toFixed(2)}
    onpointerdown={onDragStart}
    onpointermove={onDragMove}
    onpointerup={onDragEnd}
    onpointercancel={onDragEnd}
    oncontextmenu={(e) => { e.preventDefault(); quickOpen = !quickOpen; viewMenuOpen = false; }}
  >
    <!-- MODE A: 3D Character (Ywon GLB) -->
    {#if viewMode === "character" && castAvailable}
      <canvas
        bind:this={canvasEl}
        class="ywon-canvas"
        width={SIZES[size].charW}
        height={SIZES[size].charH}
        title="Помощник Ювон · перетащите в любое место или кликните, чтобы сказать/написать"
      ></canvas>
      <!-- Mic / Wake indicator near Ywon's left ear -->
      <span
        class="ywon-mic-dot"
        class:on={recording || wakeListening}
        class:wake={wakeListening && !recording}
        class:speaking={recording}
        title={recording ? "Микрофон открыт" : "Жду имя «Ювон»"}
      ></span>

    <!-- MODE B: Authentic Ywon Arc Reactor (or fallback when 3D cast absent) -->
    {:else}
      <div class="ywon-reactor" title="Реактор Ювона · перетащите или кликните, чтобы открыть облачко">
        <div class="ywon-reactor-glow"></div>
        <div class="ywon-reactor-ring"></div>
        <svg class="ywon-reactor-glyph" viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <path
            d="M17 15 L32 34 L47 15 M32 34 L32 51"
            stroke="url(#ywonYGrad)"
            stroke-width="6.5"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
          <defs>
            <linearGradient id="ywonYGrad" x1="16" y1="12" x2="48" y2="52" gradientUnits="userSpaceOnUse">
              <stop offset="0%" stop-color="#9cb5ff" />
              <stop offset="55%" stop-color="#a58cf5" />
              <stop offset="100%" stop-color="#5be0c2" />
            </linearGradient>
          </defs>
        </svg>
        <span
          class="ywon-mic-dot reactor-mic"
          class:on={recording || wakeListening}
          class:wake={wakeListening && !recording}
          class:speaking={recording}
        ></span>
      </div>
    {/if}

    <!-- Authentic Ywon Quickbar tucked near the tail/bottom-right -->
    <div class="ywon-quickbar" class:open={quickOpen} class:flip-right={bubbleSide === "right"}>
      <button
        type="button"
        class="ywon-qb-toggle"
        aria-label="Быстрое меню Ювона"
        aria-expanded={quickOpen}
        onclick={(e) => { e.stopPropagation(); quickOpen = !quickOpen; viewMenuOpen = false; }}
        title="Быстрое меню Ювона (ПКМ — тоже)"
      >
        {#if quickOpen}
          <X size={13} />
        {:else}
          <svg viewBox="0 0 24 24" class="w-3.5 h-3.5" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
            <path d="M4.5 6.5L12 11l7.5-4.5" /><path d="M7 14.5h10" /><path d="M9.5 19h5" />
          </svg>
        {/if}
      </button>

      {#if quickOpen}
        <div class="ywon-qb-bar" role="toolbar" aria-label="Быстрое меню Ювона">
          <button
            type="button"
            title={bubbleVisible ? "Скрыть облачко" : "Показать облачко"}
            onclick={(e) => { e.stopPropagation(); bubbleVisible = !bubbleVisible; if (bubbleVisible) bubbleComposing = true; }}
          >
            {#if bubbleVisible}<MessageCircle size={14} />{:else}<MessageCircleOff size={14} />{/if}
          </button>
          <button
            type="button"
            title="Написать Ювону"
            onclick={(e) => { e.stopPropagation(); openWriteBubble(); quickOpen = false; }}
          >
            <PenLine size={14} />
          </button>
          <button
            type="button"
            class:is-active={recording}
            title={recording ? "Остановить запись" : "Сказать голосом"}
            onclick={(e) => { e.stopPropagation(); toggleMic(); }}
          >
            {#if recording}<MicOff size={14} />{:else}<Mic size={14} />{/if}
          </button>
          <button
            type="button"
            class:is-active={viewMenuOpen}
            title="Вид (3D Персонаж / Реактор / Скрыть) и размер"
            onclick={(e) => { e.stopPropagation(); viewMenuOpen = !viewMenuOpen; }}
          >
            <SlidersHorizontal size={14} />
          </button>
          <button
            type="button"
            title={standalone ? "Открыть AI Council" : "Открыть единый чат Ювона"}
            onclick={(e) => {
              e.stopPropagation();
              quickOpen = false;
              if (standalone) {
                const pyApi = (window as any).pywebview?.api;
                if (pyApi?.open_main) pyApi.open_main();
                else window.open(window.location.origin + "/", "_blank");
              } else {
                onOpenFullChat();
              }
            }}
          >
            <Home size={14} />
          </button>
          <button
            type="button"
            class="qb-stop"
            title="Стоп — остановить озвучку и запись"
            onclick={(e) => { e.stopPropagation(); stopAll(); quickOpen = false; }}
          >
            <Square size={12} />
          </button>
        </div>
      {/if}

      <!-- View & Size Popover -->
      {#if viewMenuOpen}
        <div class="ywon-view-pop" onclick={(e) => e.stopPropagation()}>
          <div class="text-[11px] font-semibold mb-1.5" style="color:var(--soft)">Вид виджета Ювона</div>
          <div class="grid grid-cols-3 gap-1 mb-2">
            <button
              type="button"
              class="text-[11px] py-1 px-1.5 rounded-lg"
              style:background={viewMode === "character" ? "var(--main)" : "var(--field)"}
              style:color={viewMode === "character" ? "var(--on-main)" : "var(--ink)"}
              onclick={() => { onChangeViewMode("character"); viewMenuOpen = false; }}
            >
              3D Ювон
            </button>
            <button
              type="button"
              class="text-[11px] py-1 px-1.5 rounded-lg"
              style:background={viewMode === "reactor" ? "var(--main)" : "var(--field)"}
              style:color={viewMode === "reactor" ? "var(--on-main)" : "var(--ink)"}
              onclick={() => { onChangeViewMode("reactor"); viewMenuOpen = false; }}
            >
              Реактор
            </button>
            {#if !standalone}
              <button
                type="button"
                class="text-[11px] py-1 px-1.5 rounded-lg"
                style="background:var(--field);color:var(--soft)"
                onclick={() => { onChangeViewMode("hidden"); viewMenuOpen = false; quickOpen = false; }}
              >
                Скрыть
              </button>
            {/if}
          </div>

          <div class="text-[11px] font-semibold mb-1" style="color:var(--soft)">Размер</div>
          <div class="grid grid-cols-3 gap-1 mb-2">
            {#each [["sm", "S"], ["md", "M"], ["lg", "L"]] as [id, lbl]}
              <button
                type="button"
                class="text-[11px] py-1 rounded-lg"
                style:background={size === id ? "var(--active)" : "var(--field)"}
                style:color={size === id ? "var(--main)" : "var(--ink)"}
                onclick={() => setSize(id as WidgetSize)}
              >
                {lbl}
              </button>
            {/each}
          </div>

          <label class="flex items-center gap-1.5 text-[11px] cursor-pointer mb-1.5">
            <input type="checkbox" checked={wakeListening} onchange={toggleWakeWord} />
            <span>Слушать имя «Ювон»</span>
          </label>
          <label class="flex items-center gap-1.5 text-[11px] cursor-pointer mb-2">
            <input type="checkbox" bind:checked={speakAloud} />
            <span>Озвучивать ответы</span>
          </label>

          {#if !standalone}
            <button
              type="button"
              class="w-full text-[11px] py-1.5 px-2 rounded-lg border inline-flex items-center justify-center gap-1"
              style="background:var(--field);border-color:var(--main);color:var(--main)"
              onclick={() => { pinToDesktopOverlay(); viewMenuOpen = false; }}
            >
              <ExternalLink size={12} /> На рабочий стол (поверх окон)
            </button>
          {:else}
            <button
              type="button"
              class="w-full text-[11px] py-1.5 px-2 rounded-lg border inline-flex items-center justify-center gap-1"
              style="background:var(--field);border-color:var(--line);color:var(--soft)"
              onclick={() => { (window as any).pywebview?.api?.close_overlay?.() || window.close(); }}
            >
              <X size={12} /> Закрыть виджет
            </button>
          {/if}
        </div>
      {/if}
    </div>

    <!-- Authentic Ywon Speech Bubble (auto-positioned left or right of Ywon) -->
    {#if bubbleVisible}
      <div
        class="ywon-bubble"
        class:side-left={bubbleSide === "left"}
        class:side-right={bubbleSide === "right"}
        onclick={(e) => e.stopPropagation()}
      >
        <div class="flex items-center justify-between gap-2 mb-1">
          <span class="text-[11px] font-semibold" style="color:var(--main)">Ювон</span>
          <div class="flex items-center gap-1">
            {#if !standalone}
              <button
                type="button"
                class="ghost text-[11px] px-1.5 py-0.5"
                style="color:var(--soft)"
                onclick={() => { bubbleVisible = false; onOpenFullChat(); }}
              >
                Единый чат
              </button>
            {/if}
            <button type="button" class="ghost p-0.5" onclick={() => { bubbleVisible = false; bubbleComposing = false; }}>
              <X size={13} />
            </button>
          </div>
        </div>

        {#if sending}
          <div class="text-xs italic py-1" style="color:var(--soft)">Думаю…</div>
        {:else if replyText}
          <div class="text-xs max-h-48 overflow-y-auto pr-1 mb-2">
            <MarkdownView content={replyText} roomId={activeRoom?.id || ""} />
          </div>
        {/if}

        {#if replyImage}
          <img src={replyImage} alt="Скриншот экрана" class="w-full max-h-40 object-cover rounded-xl border mb-2" style="border-color:var(--line)" />
        {/if}

        {#if bubbleComposing || !replyText}
          <form
            class="flex items-end gap-1.5 pt-1"
            onsubmit={(e) => { e.preventDefault(); sendToYwon(); }}
          >
            <button
              type="button"
              class="btn-sec p-1.5 rounded-full shrink-0"
              style:background={recording ? "var(--main)" : undefined}
              style:color={recording ? "var(--on-main)" : undefined}
              onclick={toggleMic}
              title="Надиктовать Ювону"
            >
              {#if recording}<MicOff size={13} />{:else}<Mic size={13} />{/if}
            </button>
            <textarea
              bind:this={bubbleInputEl}
              rows="1"
              class="flex-1 min-w-0 px-2.5 py-1.5 rounded-2xl border text-xs resize-none outline-none"
              style="background:var(--field);border-color:var(--line)"
              bind:value={input}
              placeholder="Напишите Ювону… («Открой YouTube», «Напомни…»)"
              onkeydown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  sendToYwon();
                }
              }}
            ></textarea>
            <button type="submit" class="btn-main p-2 rounded-full shrink-0" disabled={sending || !input.trim()} title="Отправить">
              <Send size={13} />
            </button>
          </form>
        {/if}
      </div>
    {/if}
  </div>
{/if}
