<script lang="ts">
  import { onDestroy, onMount } from "svelte";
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
  import { CharacterView } from "../ywon-engine/index.ts";
  import { assistantStore } from "../lib/assistantStore.svelte";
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
    onSummonCouncil?: () => void;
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
    onSummonCouncil,
    onRoomChanged,
    onToast,
  }: Props = $props();

  // Original Ywon overlay aspect ratio & sizing (exact fit for CharacterView FRAME_HEIGHT = 1.3, zero clipping!)
  const SIZES: Record<WidgetSize, { charW: number; charH: number; reactor: number }> = {
    sm: { charW: 168, charH: 224, reactor: 78 },
    md: { charW: 216, charH: 288, reactor: 96 },
    lg: { charW: 276, charH: 368, reactor: 120 },
  };

  let size = $state<WidgetSize>(
    (typeof localStorage !== "undefined" && (localStorage.getItem("ywon_widget_size") as WidgetSize)) || "md"
  );
  let pos = $state<{ x: number; y: number }>(loadInitialPos());
  let dragging = $state(false);
  let dragStart = { px: 0, py: 0, x: 0, y: 0, moved: false };
  let nativeDragging = false;
  let nativeDragLast = { sx: 0, sy: 0, moved: false };
  let desktopWinRect = { x: 0, y: 0, w: 560, h: 460 };

  let quickOpen = $state(false);
  let viewMenuOpen = $state(false);
  let bubbleVisible = $state(false);
  let bubbleComposing = $state(false);
  let input = $state("");

  let canvasEl = $state<HTMLCanvasElement | null>(null);
  let micEl = $state<HTMLSpanElement | null>(null);
  let bubbleInputEl = $state<HTMLTextAreaElement | null>(null);
  let reactorImgSrc = $state<string>("");
  let loadError = $state("");
  let nearCursor = false;

  // Original CharacterView instance (verbatim @ywon/character-engine on three@0.160.0)
  let view: CharacterView | null = null;
  let paceTimer: number | null = null;
  let tailAnchor = $state<{ x: number; y: number } | null>(null);

  function loadInitialPos(): { x: number; y: number } {
    if (typeof window === "undefined") return { x: 900, y: 380 };
    try {
      const saved = JSON.parse(localStorage.getItem("ywon_widget_pos") || "null");
      if (saved && typeof saved.x === "number" && typeof saved.y === "number") {
        return clampPos(saved.x, saved.y, 216, 288);
      }
    } catch {
      /* ignore */
    }
    return {
      x: Math.max(20, window.innerWidth - 236),
      y: Math.max(64, window.innerHeight - 332),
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
      y: Math.max(44, Math.min(window.innerHeight - h - 8, y)),
    };
  }

  const dims = $derived(currentDims());
  const bubbleSide = $derived<"left" | "right">(
    standalone
      ? "left"
      : typeof window !== "undefined" && pos.x + dims.w / 2 > window.innerWidth * 0.48
        ? "left"
        : "right"
  );

  function setSize(next: WidgetSize) {
    size = next;
    try { localStorage.setItem("ywon_widget_size", next); } catch { /* ignore */ }
    const d = currentDims();
    pos = clampPos(pos.x, pos.y, d.w, d.h);
    if (view && viewMode === "character") {
      view.resize(d.w, d.h);
      tailAnchor = null;
    }
  }

  function savePos() {
    try { localStorage.setItem("ywon_widget_pos", JSON.stringify(pos)); } catch { /* ignore */ }
  }

  // ---------- Original Reactor Glyph Cutter (verbatim from ywon-widget/apps/desktop/src/renderer/reactor/reactor.ts) ----------
  async function cutReactorGlyph(src: string): Promise<string> {
    const im = new Image();
    im.crossOrigin = "anonymous";
    im.src = src;
    await im.decode();
    const c = document.createElement("canvas");
    c.width = im.naturalWidth;
    c.height = im.naturalHeight;
    const g = c.getContext("2d", { willReadFrequently: true })!;
    g.drawImage(im, 0, 0);
    const d = g.getImageData(0, 0, c.width, c.height);
    const cx = c.width / 2, cy = c.height / 2, rMax = Math.min(cx, cy) * 0.8;
    for (let y = 0; y < c.height; y++) {
      for (let x = 0; x < c.width; x++) {
        const i = (y * c.width + x) * 4;
        const r = d.data[i]!, gg = d.data[i + 1]!, b = d.data[i + 2]!, a = d.data[i + 3]!;
        const fromWhite = Math.max(255 - r, 255 - gg, 255 - b);
        const inside = Math.hypot(x - cx, y - cy) < rMax;
        d.data[i + 3] = inside ? Math.min(a, Math.max(0, Math.min(255, (fromWhite - 14) * 10))) : 0;
      }
    }
    g.putImageData(d, 0, 0);
    return c.toDataURL("image/png");
  }

  // ---------- Original CharacterView Lifecycle ----------
  function disposeView() {
    if (paceTimer) {
      clearInterval(paceTimer);
      paceTimer = null;
    }
    if (view) {
      try { view.dispose(); } catch { /* ignore */ }
      view = null;
    }
  }

  async function mountOriginalYwon() {
    disposeView();
    loadError = "";
    if (!canvasEl || viewMode !== "character") return;

    const targetCanvas = canvasEl;
    const d = SIZES[size];
    try {
      const created = await CharacterView.create(
        targetCanvas,
        { base: "/characters/ywon_original" },
        { lowPower: false }
      );
      if (canvasEl !== targetCanvas || viewMode !== "character") {
        created.dispose();
        return;
      }
      view = created;
      view.resize(d.charW, d.charH);
      view.setState(assistantStore.charState);

      // Exact original ear mic anchor + tail quickbar anchor (overlay.ts lines 48-63)
      let accN = 0, accTx = 0, accTy = 0, sentTail = false;
      view.onFrame = () => {
        if (!view) return;
        const p = view.headPointPx([0.1, 0.07, 0]);
        if (p && micEl && (assistantStore.recording || assistantStore.wakeListening)) {
          micEl.style.top = "0px";
          micEl.style.left = "0px";
          micEl.style.right = "auto";
          micEl.style.transform = `translate3d(${(p.x + 7).toFixed(2)}px, ${(p.y - 7).toFixed(2)}px, 0)`;
        }
        const t = view.tailMidPx();
        if (!sentTail && t) {
          accN++;
          accTx += t.x;
          accTy += t.y;
          if (accN >= 45) {
            sentTail = true;
            tailAnchor = { x: accTx / accN, y: accTy / accN };
          }
        }
      };

      // Original adaptive FPS pacing (20 sleeping / 30 idle / 60 active or cursor near — overlay.ts line 70)
      const updatePace = () => {
        if (!view) return;
        const st = assistantStore.charState;
        view.setTargetFps(st === "sleeping" ? 20 : st !== "idle" || nearCursor ? 60 : 30);
      };
      updatePace();
      paceTimer = window.setInterval(updatePace, 250);
    } catch (err: any) {
      loadError = err?.message || "Не удалось загрузить 3D Ювона";
      console.error("Original CharacterView load error:", err);
    }
  }

  // Mount/remount original CharacterView when entering character mode
  $effect(() => {
    const mode = viewMode;
    const el = canvasEl;
    if (mode === "character" && el) {
      mountOriginalYwon();
    } else {
      disposeView();
    }
  });

  // Sync unified assistantStore state -> original CharacterView methods
  $effect(() => {
    const st = assistantStore.charState;
    if (view) view.setState(st);
  });

  $effect(() => {
    const track = assistantStore.mouthTrack;
    const text = assistantStore.spokenText;
    if (view) view.setMouthTrack(track, text);
  });

  $effect(() => {
    const emo = assistantStore.speechEmotion;
    if (view) view.setSpeechEmotion(emo);
  });

  $effect(() => {
    const lvl = assistantStore.talkLevel;
    if (view) view.setTalkLevel(lvl);
  });

  // ---------- Dragging (In-Page + Native pywebview + Tauri) ----------
  function onDragStart(e: PointerEvent) {
    if (e.button !== 0) return;
    if ((e.target as HTMLElement)?.closest("button, textarea, input, .ywon-bubble, .ywon-quickbar, .ywon-view-pop")) return;
    if (standalone) {
      const pyApi = (window as any).pywebview?.api;
      if (pyApi?.move_by) {
        nativeDragging = true;
        nativeDragLast = { sx: e.screenX, sy: e.screenY, moved: false };
        (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
      } else if ((window as any).__TAURI_INTERNALS__?.invoke) {
        // Native Tauri 2 window drag without requiring external JS package
        (window as any).__TAURI_INTERNALS__
          .invoke("plugin:window|start_dragging")
          .catch(() => openWriteBubble());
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
        view?.setMotion(dx * 22, dy * 22);
        (window as any).pywebview?.api?.move_by?.(dx, dy);
      }
      return;
    }
    if (!dragging) return;
    const dx = e.clientX - dragStart.px;
    const dy = e.clientY - dragStart.py;
    if (Math.hypot(dx, dy) > 4) dragStart.moved = true;
    view?.setMotion(e.movementX * 22, e.movementY * 22);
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
      openWriteBubble();
    }
  }

  // ---------- Unified Actions ----------
  function openWriteBubble() {
    bubbleVisible = true;
    bubbleComposing = true;
    viewMenuOpen = false;
    setTimeout(() => bubbleInputEl?.focus(), 35);
  }

  function getCallbacks() {
    return {
      onOpenSettings,
      onSelectRoom: onRoomChanged,
      onSummonCouncil,
      onHideWidget: () => onChangeViewMode("hidden"),
      onToast,
    };
  }

  async function sendFromBubble(override?: string) {
    const txt = (override ?? input).trim();
    if (!txt) return;
    if (!override) input = "";
    bubbleVisible = true;
    await assistantStore.sendMessage(txt, activeRoom?.id || "", lang, getCallbacks());
  }

  function handleMicClick() {
    assistantStore.toggleDictation(
      (txt) => {
        input = txt;
        sendFromBubble(txt);
      },
      lang,
      onToast
    );
  }

  function handleWakeToggle() {
    assistantStore.toggleWakeWord(
      (cmd) => sendFromBubble(cmd),
      () => {
        openWriteBubble();
        assistantStore.lastReplyText = "Слушаю!";
        assistantStore.speak("Слушаю!", lang);
      },
      lang,
      onToast
    );
  }

  async function pinToDesktopOverlay() {
    const started = await assistantStore.toggleDesktopOverlay(onToast);
    if (started) {
      onChangeViewMode("hidden");
    }
  }

  async function openMainFromStandalone() {
    const pyApi = (window as any).pywebview?.api;
    if (pyApi?.open_main) {
      pyApi.open_main();
      return;
    }
    // Mint fresh session link on demand (never use an expired 60s code!)
    try {
      await fetch("/api/assistant/overlay/open-main", { method: "POST", credentials: "same-origin" });
    } catch {
      window.open(window.location.origin + "/", "_blank");
    }
  }

  onMount(() => {
    cutReactorGlyph("/characters/ywon_original/logo_y.png")
      .then((src) => (reactorImgSrc = src))
      .catch(() => {});

    const onMove = (e: PointerEvent) => {
      if (standalone || !view) return;
      const hx = pos.x + dims.w * 0.5;
      const hy = pos.y + dims.h * 0.27;
      nearCursor =
        e.clientX > pos.x - 240 &&
        e.clientY > pos.y - 240 &&
        e.clientX < pos.x + dims.w + 240 &&
        e.clientY < pos.y + dims.h + 240;
      const dw = window.innerWidth || 1280;
      const dh = window.innerHeight || 800;
      view.setLookTarget({ x: (e.clientX - hx) / (dw * 0.35), y: -(e.clientY - hy) / (dh * 0.35) });
    };

    const onResize = () => {
      const d = currentDims();
      pos = clampPos(pos.x, pos.y, d.w, d.h);
    };

    window.addEventListener("pointermove", onMove, { passive: true });
    window.addEventListener("resize", onResize);

    // Native desktop overlay bridge: real alpha-pixel silhouette hit-test + whole-desktop gaze tracking!
    if (standalone) {
      (window as any).__ywonDesktopCursor = (cx: number, cy: number, wx: number, wy: number, ww: number, wh: number) => {
        desktopWinRect = { x: wx, y: wy, w: ww, h: wh };
        const lx = cx - wx;
        const ly = cy - wy;
        const insideWin = lx >= 0 && ly >= 0 && lx <= ww && ly <= wh;
        nearCursor = lx > -250 && ly > -250 && lx < ww + 250 && ly < wh + 250;

        // Character sits in bottom-right of standalone stage
        const rect = canvasEl?.getBoundingClientRect();
        if (view && rect) {
          const hx = wx + rect.left + rect.width * 0.5;
          const hy = wy + rect.top + rect.height * 0.27;
          const dw = window.screen?.width || 1920;
          const dh = window.screen?.height || 1080;
          view.setLookTarget({ x: (cx - hx) / (dw * 0.35), y: -(cy - hy) / (dh * 0.35) });

          const clx = lx - rect.left;
          const cly = ly - rect.top;
          const inCanvas = clx >= 0 && cly >= 0 && clx < rect.width && cly < rect.height;
          view.setProbe(inCanvas ? { x: clx, y: cly } : null);
        }

        const pyApi = (window as any).pywebview?.api;
        if (!pyApi?.set_click_through || nativeDragging) return;
        if (!insideWin) {
          pyApi.set_click_through(false);
          return;
        }
        const hitEls = document.elementsFromPoint(lx, ly);
        const overUi = hitEls.some((el) => !!el.closest(".ywon-bubble, .ywon-quickbar, .ywon-view-pop, .ywon-reactor"));
        const overCharacter = view && viewMode === "character" ? view.hitAtProbe() : false;
        pyApi.set_click_through(!(overUi || overCharacter));
      };
    }

    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("resize", onResize);
      if (standalone) delete (window as any).__ywonDesktopCursor;
    };
  });

  onDestroy(() => {
    disposeView();
  });
</script>

{#if viewMode !== "hidden" || standalone}
  <!-- svelte-ignore a11y_no_static_element_interactions -->
  <div
    class="ywon-widget-root"
    class:is-standalone={standalone}
    class:is-dragging={dragging}
    data-state={assistantStore.charState}
    style:left={standalone ? "auto" : `${pos.x}px`}
    style:top={standalone ? "auto" : `${pos.y}px`}
    style:width={`${dims.w}px`}
    style:height={`${dims.h}px`}
    style:--lvl={assistantStore.talkLevel.toFixed(2)}
    onpointerdown={onDragStart}
    onpointermove={onDragMove}
    onpointerup={onDragEnd}
    onpointercancel={onDragEnd}
    oncontextmenu={(e) => { e.preventDefault(); quickOpen = !quickOpen; viewMenuOpen = false; }}
  >
    <!-- MODE A: Original 3D Ywon CharacterView (three@0.160.0 + 15.5MB ywon.glb + physics + clips + real viseme lipsync) -->
    {#if viewMode === "character"}
      <canvas
        bind:this={canvasEl}
        class="ywon-canvas"
        width={SIZES[size].charW}
        height={SIZES[size].charH}
        title="Помощник Ювон · перетащите по экрану или кликните, чтобы сказать/написать"
      ></canvas>
      {#if loadError}
        <div class="absolute inset-x-2 bottom-10 p-1.5 rounded-lg text-[10px] text-center" style="background:var(--side);color:var(--risk-text);border:1px solid var(--risk)">
          {loadError}
        </div>
      {/if}
      <!-- Exact ear-anchored mic / wake ring (positioned via view.headPointPx([0.1, 0.07, 0])) -->
      <span
        bind:this={micEl}
        class="ywon-mic-dot"
        class:on={assistantStore.recording || assistantStore.wakeListening}
        class:wake={assistantStore.wakeListening && !assistantStore.recording}
        class:speaking={assistantStore.recording}
        title={assistantStore.recording ? "Микрофон открыт" : "Жду имя «Ювон»"}
      ></span>

    <!-- MODE B: Original Ywon Arc Reactor (verbatim cutGlyph + reactor.html glow/ring animations) -->
    {:else}
      <div class="ywon-reactor" title="Реактор Ювона · перетащите или кликните, чтобы открыть облачко">
        <div class="ywon-reactor-glow"></div>
        <div class="ywon-reactor-ring"></div>
        {#if reactorImgSrc}
          <img class="ywon-reactor-img" src={reactorImgSrc} alt="Ywon" draggable="false" />
        {:else}
          <svg class="ywon-reactor-glyph" viewBox="0 0 64 64" fill="none" aria-hidden="true">
            <path d="M17 15 L32 34 L47 15 M32 34 L32 51" stroke="#9cb5ff" stroke-width="6.5" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        {/if}
        <span
          class="ywon-mic-dot reactor-mic"
          class:on={assistantStore.recording || assistantStore.wakeListening}
          class:wake={assistantStore.wakeListening && !assistantStore.recording}
          class:speaking={assistantStore.recording}
        ></span>
      </div>
    {/if}

    <!-- Original Ywon Quickbar anchored cleanly at tail -->
    <div
      class="ywon-quickbar"
      class:open={quickOpen}
      class:flip-right={bubbleSide === "right"}
      style:right={tailAnchor && viewMode === "character" && bubbleSide === "left" ? `${Math.max(2, dims.w - tailAnchor.x - 36)}px` : undefined}
    >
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
            class:is-active={assistantStore.recording}
            title={assistantStore.recording ? "Остановить запись" : "Сказать голосом"}
            onclick={(e) => { e.stopPropagation(); handleMicClick(); }}
          >
            {#if assistantStore.recording}<MicOff size={14} />{:else}<Mic size={14} />{/if}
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
              if (standalone) openMainFromStandalone();
              else onOpenFullChat();
            }}
          >
            <Home size={14} />
          </button>
          <button
            type="button"
            class="qb-stop"
            title="Стоп — остановить озвучку и запись"
            onclick={(e) => { e.stopPropagation(); assistantStore.stopAll(); quickOpen = false; }}
          >
            <Square size={12} />
          </button>
        </div>
      {/if}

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
            <input type="checkbox" checked={assistantStore.wakeListening} onchange={handleWakeToggle} />
            <span>Слушать имя «Ювон»</span>
          </label>
          <label class="flex items-center gap-1.5 text-[11px] cursor-pointer mb-2">
            <input type="checkbox" bind:checked={assistantStore.speakAloud} />
            <span>Озвучивать ответы</span>
          </label>

          {#if !standalone && assistantStore.overlaySupported}
            <button
              type="button"
              class="w-full text-[11px] py-1.5 px-2 rounded-lg border inline-flex items-center justify-center gap-1"
              style="background:var(--field);border-color:var(--main);color:var(--main)"
              onclick={() => { pinToDesktopOverlay(); viewMenuOpen = false; }}
            >
              <ExternalLink size={12} /> На рабочий стол (поверх окон)
            </button>
          {:else if standalone}
            <button
              type="button"
              class="w-full text-[11px] py-1.5 px-2 rounded-lg border inline-flex items-center justify-center gap-1"
              style="background:var(--field);border-color:var(--line);color:var(--soft)"
              onclick={() => { (window as any).pywebview?.api?.close_overlay?.() || window.close(); }}
            >
              <X size={12} /> Скрыть виджет
            </button>
          {/if}
        </div>
      {/if}
    </div>

    <!-- Original Ywon Speech Bubble (shared unified assistantStore!) -->
    {#if bubbleVisible}
      <div
        class="ywon-bubble"
        class:side-left={bubbleSide === "left"}
        class:side-right={bubbleSide === "right"}
        onclick={(e) => e.stopPropagation()}
      >
        <div class="flex items-center justify-between gap-2 mb-1">
          <div class="flex items-center gap-1.5 min-w-0">
            <span class="text-[11px] font-semibold" style="color:var(--main)">Ювон</span>
            {#if assistantStore.activeSeatInfo?.provider_id}
              <span class="text-[10px] truncate" style="color:var(--soft)">· {assistantStore.activeSeatInfo.model || assistantStore.activeSeatInfo.provider_id}</span>
            {/if}
          </div>
          <div class="flex items-center gap-1 shrink-0">
            <button
              type="button"
              class="ghost text-[11px] px-1.5 py-0.5"
              style="color:var(--soft)"
              onclick={() => {
                bubbleVisible = false;
                if (standalone) openMainFromStandalone();
                else onOpenFullChat();
              }}
            >
              Единый чат
            </button>
            <button type="button" class="ghost p-0.5" onclick={() => { bubbleVisible = false; bubbleComposing = false; }}>
              <X size={13} />
            </button>
          </div>
        </div>

        {#if assistantStore.sending}
          <div class="text-xs italic py-1" style="color:var(--soft)">Думаю…</div>
        {:else if assistantStore.lastReplyText}
          <div class="text-xs max-h-48 overflow-y-auto pr-1 mb-2">
            <MarkdownView content={assistantStore.lastReplyText} roomId={activeRoom?.id || ""} />
          </div>
        {/if}

        {#if assistantStore.lastReplyImage}
          <img src={assistantStore.lastReplyImage} alt="Скриншот экрана" class="w-full max-h-40 object-cover rounded-xl border mb-2" style="border-color:var(--line)" />
        {/if}

        {#if bubbleComposing || !assistantStore.lastReplyText}
          <form
            class="flex items-end gap-1.5 pt-1"
            onsubmit={(e) => { e.preventDefault(); sendFromBubble(); }}
          >
            <button
              type="button"
              class="btn-sec p-1.5 rounded-full shrink-0"
              style:background={assistantStore.recording ? "var(--main)" : undefined}
              style:color={assistantStore.recording ? "var(--on-main)" : undefined}
              onclick={handleMicClick}
              title="Надиктовать Ювону"
            >
              {#if assistantStore.recording}<MicOff size={13} />{:else}<Mic size={13} />{/if}
            </button>
            <textarea
              bind:this={bubbleInputEl}
              rows="1"
              class="flex-1 min-w-0 px-2.5 py-1.5 rounded-2xl border text-xs resize-none outline-none"
              style="background:var(--field);border-color:var(--line)"
              bind:value={input}
              placeholder="Напишите Ювону…"
              onkeydown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  sendFromBubble();
                }
              }}
            ></textarea>
            <button type="submit" class="btn-main p-2 rounded-full shrink-0" disabled={assistantStore.sending || !input.trim()} title="Отправить">
              <Send size={13} />
            </button>
          </form>
        {/if}
      </div>
    {/if}
  </div>
{/if}
