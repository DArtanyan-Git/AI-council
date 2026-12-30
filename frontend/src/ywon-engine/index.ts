// Движок персонажа на three.js.
// Источник: Qwoom-bootstrap-spec-v04-foundation/tools/character-pipeline/preview/index.html @ 181d5bf,
// изменено: модуль TypeScript без UI-панели; состояния ТЗ 7 вместо прямых клипов; кадрирование под окно overlay;
// проверка попадания мыши по альфе пикселя (клик насквозь); замер FPS для отчёта.
import * as THREE from 'three-ywon';
import { GLTFLoader } from 'three-ywon/examples/jsm/loaders/GLTFLoader.js';
import { RoomEnvironment } from 'three-ywon/examples/jsm/environments/RoomEnvironment.js';
import type { CharacterEvent, CharacterState, RigTune, SkinRecipe } from './shared-types.ts';
import { BodyMotion } from './body.ts';
import { mouthAt, type MouthTrack } from './lipsync.ts';
import { ClipFactory, type ClipRecipe } from './clips.ts';
import { ClipPicker, roleOfClipName } from './pools.ts';
import { ProceduralLayers } from './layers.ts';
import { SkinApplier } from './skin-apply.ts';
import { ArmGuard } from './arm-guard.ts';
import { SpeechFallback, openOf } from './speech-fallback.ts';
import { GazeChain } from './gaze.ts';
import { newGestureMemory, planGestures } from './gestures.ts';
import type { HandPoseName } from './hand-poses.ts';
import { resolveCharacterUrls, type CustomAssets } from './custom-assets.ts';
export { fetchCustomAssets, resolveCharacterUrls, type CharacterUrls, type CustomAssets, type CustomPackageFiles } from './custom-assets.ts';
export { buildMouthTrack, mouthAt, type MouthEvent, type MouthTrack } from './lipsync.ts';
export { VowelTracker, guessVowel } from './lipsync-spectrum.ts';
export type { HandPoseName } from './hand-poses.ts';
export { BODY_TUNE } from './body.ts';
export { buildAccessories, deformBody, bodyColors, type SkinRig } from './skin-geometry.ts';

export interface CharacterAssets {
  /** Базовый URL папки персонажа: `<base>/ywon.glb`, `<base>/face/...`, `<base>/animation_map.json`, `<base>/physics.json`. */
  base: string;
  model?: string;
  /** Облик (скин) на этой модели: другие пропорции, краска и детали на том же скелете; нет — исходный вид. */
  skin?: SkinRecipe | null;
  /** Свой персонаж из пакета .ywonchar: его модель и файлы; чего в пакете нет (лицо, карта состояний, рецепты клипов) — берётся из `base` (Ywon). */
  custom?: CustomAssets | null;
}

export interface CharacterOptions {
  lowPower: boolean;
}

/** Настройки внешности от человека: цвет свечения (null — исходный) и множители движения от «энергии». */
export interface Appearance { glow: string | null; speed: number; amp: number }

/** Исходный цвет лица-экрана в атласе (face_atlas.json → color): от него считается перекраска. */
const FACE_BASE = '#9384FF';

interface AnimState { clip: string; loop: boolean; duration_s: number; blend_in_s: number; priority: number; face: string }
interface FaceAtlas {
  eyes: Record<string, { uv: number[] }>;
  mouth: Record<string, { uv: number[] }>;
  emotions: Record<string, { eyes: string; mouth: string }>;
  visemes: Record<string, unknown>;
  blink: { frames: string[]; frame_ms: number; interval_s: [number, number] };
  variants?: { small?: { atlas: string; use_when_char_height_px_below: number } };
}
interface Physics {
  substep_hz: number;
  chains: { name: string; bones: string[]; stiffness: number | number[]; damping: number; gravity: number; max_angle_deg: number }[];
}

/** Какой клип и какое лицо у каждого состояния ТЗ 7 (см. docs/INVENTORY.md, раздел 6). */
const STATE_CLIP: Record<CharacterState, { clip: string; face?: string }> = {
  idle: { clip: 'idle_hover' },
  listening: { clip: 'listen' },
  thinking: { clip: 'think' },
  speaking: { clip: 'talk_a' },
  working: { clip: 'work' },
  'waiting-confirm': { clip: 'idle_hover', face: 'surprised' },
  error: { clip: 'error' },
  sleeping: { clip: 'sleep' },
};
/** Жесты речи: talk_a — правая рука, talk_b — левая, talk_c — обе (по костям клипов). */
/** Речь (замечание владельца 28.10.2026): жесты чередуются случайно, между ними — короткие паузы без рук,
 *  чтобы руки махали примерно на 20% реже, чем при сплошном жесте. Жест — 1–2 круга клипа (в среднем 3 с),
 *  пауза — 0,5–1 с (в среднем 0,75 с): доля жестов ≈ 80%. */
const TALK_REST_CLIP = 'idle_hover';
/** Размышление (замечание владельца 28.10.2026: долго думает в одной позе — будто завис): поза «думаю» сменяется
 *  парением с поднятым взглядом, взгляд блуждает вверх-в-стороны. */
const THINK_POSE_S: [number, number] = [1.4, 2.4];
/** Потом «печатает ответ» обеими руками, иногда отрываясь на короткий взгляд в сторону (замечание владельца 28.10.2026). */
const THINK_TYPE_S: [number, number] = [2.8, 4.6];
const THINK_LOOK_S: [number, number] = [1.0, 1.6];
/** Покой: раз в 14–30 с — оглядывается или ненадолго меняет позу (не стоит истуканом). */
const IDLE_FIDGET_S: [number, number] = [14, 30];
const TALK_REST_S: [number, number] = [0.5, 1.0];
/** Роль пула вариантов по состоянию и как часто (с) в долгом состоянии меняется вариант клипа. */
const STATE_ROLE: Partial<Record<CharacterState, string>> = { idle: 'idle', listening: 'listen', working: 'work', 'waiting-confirm': 'confirm', sleeping: 'sleep', error: 'error' };
const ROTATE_S: Record<string, [number, number]> = { idle: [7, 14], listen: [5, 9], work: [5, 9], confirm: [6, 10], sleep: [20, 40] };

/** Хвост живёт отдельно от клипов (замечание владельца 25.10.2026: в рабочих клипах хвост метался слишком
 *  часто, а во сне продолжал дёргаться). Всегда одна плавная волна из idle_hover; состояние меняет только
 *  размах (amp — доля отклонения от позы покоя) и скорость (speed — множитель времени волны). */
const TAIL_SOURCE_CLIP = 'idle_hover';
const TAIL_PROFILE: Record<CharacterState, { amp: number; speed: number }> = {
  idle: { amp: 1, speed: 1 },
  listening: { amp: 1.25, speed: 0.85 },
  thinking: { amp: 1.25, speed: 0.85 },
  speaking: { amp: 1.3, speed: 0.9 },
  working: { amp: 1.35, speed: 0.85 },
  'waiting-confirm': { amp: 1.2, speed: 0.85 },
  error: { amp: 1, speed: 1 },
  sleeping: { amp: 0.3, speed: 0.4 },
};
const TAIL_EVENT = { amp: 1.3, speed: 1 };

/** Вертикальный охват кадра в метрах модели (рост персонажа 1.0 + запас на руки и парение). */
const FRAME_HEIGHT = 1.3;
const FRAME_CENTER_Y = 0.55;

export class CharacterView {
  readonly renderer: THREE.WebGLRenderer;
  private scene = new THREE.Scene();
  private camera: THREE.PerspectiveCamera;
  private mixer!: THREE.AnimationMixer;
  private actions: Record<string, THREE.AnimationAction> = {};
  private amap!: { states: Record<string, AnimState> };
  private face!: FaceAtlas;
  private phys!: Physics;
  private root!: THREE.Object3D;
  private head: THREE.Bone | null = null;
  private skins: SkinApplier | null = null;
  /** Подстройка под тело персонажа (встроенный Ignis): упор рук, запасной рот, посадка деталей. У Ywon пусто. */
  private tune: RigTune = {};
  private guard: ArmGuard | null = null;
  private speech: SpeechFallback | null = null;
  private speechOpen = 0;
  private visorMat: THREE.MeshStandardMaterial | null = null;
  private emblemMat: THREE.MeshStandardMaterial | null = null;
  private emblemBase = new THREE.Color();
  private faceU = {
    uEye: { value: new THREE.Vector4() }, uGaze: { value: new THREE.Vector2() }, uMouth: { value: new THREE.Vector4() },
    uTint: { value: new THREE.Color(1, 1, 1) }, uTintOn: { value: 0 }, uBaseLum: { value: 1 },
  };
  private motion = { speed: 1, amp: 1 };
  private glow: string | null = null;
  private faceAtlases: { normal: THREE.Texture | null; small: THREE.Texture | null; smallBelow: number } =
    { normal: null, small: null, smallBelow: 200 };
  private faceState = { emotion: 'neutral', eyes: 'open', mouth: 'smile', blinkEye: null as string | null, talkMouth: null as string | null, talk: false };
  private current: THREE.AnimationAction | null = null;
  private state: CharacterState = 'idle';
  private eventTimer: ReturnType<typeof setTimeout> | null = null;
  private talkLast = -1;
  private talkTimer: ReturnType<typeof setTimeout> | null = null;
  private thinkTimer: ReturnType<typeof setTimeout> | null = null;
  /** Куда смотрит Ywon, пока думает (вместо курсора). */
  private thinkLook: THREE.Vector2 | null = null;
  private thinkLookTimer: ReturnType<typeof setTimeout> | null = null;
  /** Для проверок: какие сегменты речи сыграны (клип и длительность, с). */
  talkLog: { clip: string; s: number }[] | null = null;
  private nextBlink = 0;
  private nextVis = 0;
  private blinkTimers: ReturnType<typeof setTimeout>[] = [];
  private lookTarget: THREE.Vector2 | null = null;
  /** Пулы вариантов клипов по ролям (покой, речь, слушание…): без повторов подряд, с редкими «пасхалками» (pools.ts). */
  private picker = new ClipPicker();
  private rotateTimer: ReturnType<typeof setTimeout> | null = null;
  private gaze = new GazeChain();
  /** Процедурные слои тела: позы кисти, наведение руки, жесты в такт речи, дыхание (layers.ts). */
  private layers: ProceduralLayers | null = null;
  private chestBone: THREE.Bone | null = null;
  private gestureMem = newGestureMemory();
  private chains: (Omit<Physics['chains'][number], 'bones'> & { bones: THREE.Bone[]; lens: number[]; p: THREE.Vector3[]; prev: THREE.Vector3[]; init: boolean })[] = [];
  private procBones: [THREE.Bone, THREE.Quaternion][] = [];
  /** Живое тело поверх клипов: ключицы, запястья, ладони при печати, «вжух», наклон (body.ts). */
  private body: BodyMotion | null = null;
  private tailBones: { bone: THREE.Bone; rest: THREE.Quaternion }[] = [];
  private tailAction: THREE.AnimationAction | null = null;
  private tailNow = { amp: 1, speed: 1 };
  private tailTarget = { amp: 1, speed: 1 };
  /** Для проверок: x кончика хвоста в каждом нарисованном кадре (включается тестом). */
  tailProbe: number[] | null = null;
  private clock = new THREE.Clock();
  private frames = 0;
  private fpsT = performance.now();
  private frameTimes: number[] = [];
  private probe: { x: number; y: number } | null = null;
  private probeHit = false;
  /** Зона захвата 7×7 физических пикселей вокруг курсора: персонаж покачивается, за край так легче ухватить. */
  private static readonly PROBE = 7;
  private px = new Uint8Array(CharacterView.PROBE * CharacterView.PROBE * 4);
  private disposed = false;
  private sizePx = { w: 1, h: 1 };
  /** Верхний предел частоты кадров; кадры сверх него пропускаются (экономия процессора и видеокарты). */
  private targetFps = 60;
  private acc = 0;
  /** Остаток времени физики в шагах: шаги ровные (1/substep_hz), дробная часть переносится на следующий кадр. */
  private physAcc = 0;
  fps = 0;

  private constructor(readonly canvas: HTMLCanvasElement, private readonly opts: CharacterOptions) {
    this.renderer = new THREE.WebGLRenderer({
      canvas, antialias: !opts.lowPower, alpha: true, premultipliedAlpha: true,
      powerPreference: opts.lowPower ? 'low-power' : 'default',
    });
    this.renderer.setClearColor(0x000000, 0);
    this.renderer.setPixelRatio(opts.lowPower ? 1 : Math.min(devicePixelRatio, 2));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.NoToneMapping;
    this.camera = new THREE.PerspectiveCamera(28, 1, 0.05, 20);
    if (!opts.lowPower) {
      this.scene.environment = new THREE.PMREMGenerator(this.renderer).fromScene(new RoomEnvironment(), 0.04).texture;
    }
    this.scene.add(new THREE.HemisphereLight(0xdcd8ff, 0x1a1830, opts.lowPower ? 1.6 : 0.8));
    const key = new THREE.DirectionalLight(0xffffff, 2.2); key.position.set(1.2, 2.2, 2.0); this.scene.add(key);
    const rim = new THREE.DirectionalLight(0xb8b0ff, 1.6); rim.position.set(0, 2, -2); this.scene.add(rim);
  }

  static async create(canvas: HTMLCanvasElement, assets: CharacterAssets, opts: CharacterOptions): Promise<CharacterView> {
    const v = new CharacterView(canvas, opts);
    await v.load(assets);
    return v;
  }

  private async load(a: CharacterAssets): Promise<void> {
    const urls = resolveCharacterUrls(a.base, a.custom);
    const recipesP = this.loadRecipes(urls.clipRecipes);
    const getJSON = async <T>(u: string): Promise<T> => {
      const r = await fetch(u);
      if (!r.ok) throw new Error(`${u}: HTTP ${r.status}`);
      return r.json() as Promise<T>;
    };
    const [gltf, face, amap, phys] = await Promise.all([
      new GLTFLoader().loadAsync(a.model ?? urls.model),
      getJSON<FaceAtlas>(urls.faceAtlas),
      getJSON<{ states: Record<string, AnimState> }>(urls.animationMap),
      getJSON<Physics>(urls.physics),
    ]);
    this.face = face; this.amap = amap; this.phys = phys;
    this.root = gltf.scene;
    this.scene.add(this.root);
    this.root.traverse((o) => {
      if ((o as THREE.Bone).isBone && o.name === 'head') this.head = o as THREE.Bone;
      const mesh = o as THREE.Mesh;
      if (mesh.isMesh) {
        mesh.frustumCulled = false;
        for (const m of ([] as THREE.Material[]).concat(mesh.material)) {
          if (m.name === 'visor_export') this.visorMat = m as THREE.MeshStandardMaterial;
          if (m.name === 'emblem_glow') { this.emblemMat = m as THREE.MeshStandardMaterial; this.emblemBase.copy(this.emblemMat.emissive); }
        }
      }
    });
    this.tune = a.custom?.tune ?? {};
    this.skins = new SkinApplier(this.root, a.custom ? (this.tune.attachments ?? {}) : null);
    if (a.skin) this.skins.apply(a.skin);
    this.setupFace(urls.faceBase);
    // Нет лица-экрана и морфов (закрытый шлем) — рот изображает свечение и кивок (speech-fallback.ts).
    if (!this.visorMat) this.speech = SpeechFallback.create(this.root, this.tune.mouth, null);
    this.setupPhysics();
    this.mixer = new THREE.AnimationMixer(this.root);
    // Кости хвоста: поза покоя (до любых клипов) и отдельный клип волны; из остальных клипов хвост убран.
    const tailNames = new Set(this.phys.chains.find((c) => c.name === 'tail')?.bones ?? []);
    const isTail = (track: THREE.KeyframeTrack) => tailNames.has(track.name.slice(0, track.name.lastIndexOf('.')));
    this.root.traverse((o) => {
      if ((o as THREE.Bone).isBone && tailNames.has(o.name)) this.tailBones.push({ bone: o as THREE.Bone, rest: o.quaternion.clone() });
    });
    // Варианты клипов по рецептам (clip_recipes.json): десятки поз и жестов поверх 15 клипов модели. Файл грузится параллельно,
    // фабрика запоминает позу покоя сейчас (до первого кадра), а сборка клипов идёт уже после старта — первый кадр не ждёт.
    const factory = new ClipFactory(this.root, gltf.animations);
    for (const name of Object.keys(this.amap.states)) this.picker.add(roleOfClipName(name), { id: name, weight: 1, rare: false });
    const bodyClips = gltf.animations.map((c) => new THREE.AnimationClip(c.name, c.duration, c.tracks.filter((t) => !isTail(t))));
    this.actions = Object.fromEntries(bodyClips.map((c) => [c.name, this.mixer.clipAction(c)]));
    const src = gltf.animations.find((c) => c.name === TAIL_SOURCE_CLIP);
    if (src && this.tailBones.length) {
      this.tailAction = this.mixer.clipAction(new THREE.AnimationClip('tail_wave', src.duration, src.tracks.filter(isTail)));
      this.tailAction.setLoop(THREE.LoopRepeat, Infinity).play();
    }
    this.nextBlink = performance.now() + 2500;
    this.applyState();
    this.renderer.setAnimationLoop(() => this.frame());
    void recipesP.then((recipes) => { if (!this.disposed) this.addRecipeClips(recipes, factory, isTail); });
  }

  /** Достроить варианты клипов по рецептам: состояния, действия миксера и пулы. Идёт одним куском между кадрами. */
  private addRecipeClips(recipes: ClipRecipe[], factory: ClipFactory, isTail: (t: THREE.KeyframeTrack) => boolean): void {
    if (!recipes.length) return;
    let made: THREE.AnimationClip[];
    try { made = factory.buildAll(recipes); } catch (e) { console.warn('рецепты клипов не собраны:', e); return; }
    for (const r of recipes) this.amap.states[r.id] = { clip: r.id, loop: r.loop, duration_s: r.duration, blend_in_s: r.loop ? 0.3 : 0.2, priority: 1, face: r.face ?? this.faceOfRecipe(r, recipes) };
    for (const c of made) this.actions[c.name] = this.mixer.clipAction(new THREE.AnimationClip(c.name, c.duration, c.tracks.filter((t) => !isTail(t))));
    for (const r of recipes) this.picker.add(r.role, { id: r.id, weight: r.weight ?? 1, rare: !!r.rare });
  }

  private async loadRecipes(url: string): Promise<ClipRecipe[]> {
    try {
      const r = await fetch(url);
      if (!r.ok) return [];
      return ((await r.json()) as { recipes?: ClipRecipe[] }).recipes ?? [];
    } catch { return []; }
  }
  /** Лицо варианта — как у клипа, из которого он выведен (success_b — «радость», как у success). */
  private faceOfRecipe(r: ClipRecipe, all: ClipRecipe[]): string {
    const src = r.from ?? r.base;
    if (src && this.amap.states[src]) return this.amap.states[src]!.face;
    const up = all.find((x) => x.id === src);
    return up ? this.faceOfRecipe(up, all) : 'neutral';
  }

  // --- лицо-экран: emissive = ячейка глаз + ячейка рта одного атласа ---
  private rect(uv: number[]): THREE.Vector4 {
    const [u0 = 0, v0 = 0, u1 = 0, v1 = 0] = uv;
    return new THREE.Vector4(u0, v0, u1 - u0, v1 - v0);
  }

  private setupFace(base: string): void {
    const vm = this.visorMat;
    // Персонажи со скульптурным лицом (без экрана visor_export) работают на том же скелете и клипах без атласа лица.
    if (!vm || !vm.emissiveMap) return;
    const t = vm.emissiveMap;
    t.offset.set(0, 0); t.repeat.set(1, 1); t.updateMatrix(); t.needsUpdate = true;
    t.premultiplyAlpha = false; t.generateMipmaps = false; t.minFilter = THREE.LinearFilter;
    this.faceAtlases.normal = t;
    const v = this.face.variants?.small;
    if (v) {
      new THREE.TextureLoader().load(`${base}/face/${v.atlas}`, (s) => {
        s.flipY = false; s.colorSpace = THREE.SRGBColorSpace; s.premultiplyAlpha = false;
        s.generateMipmaps = false; s.minFilter = THREE.LinearFilter; s.channel = t.channel;
        this.faceAtlases.small = s; this.faceAtlases.smallBelow = v.use_when_char_height_px_below;
        this.applyFaceAtlas();
      });
    }
    const faceU = this.faceU;
    vm.onBeforeCompile = (sh) => {
      Object.assign(sh.uniforms, faceU);
      sh.fragmentShader = 'uniform vec4 uEye;\nuniform vec2 uGaze;\nuniform vec4 uMouth;\nuniform vec3 uTint;\nuniform float uTintOn;\nuniform float uBaseLum;\n'
        + sh.fragmentShader.replace('#include <emissivemap_fragment>', `
        #ifdef USE_EMISSIVEMAP
          vec2 fuv = clamp(vEmissiveMapUv, 0.0, 1.0);
          vec3 eC = texture2D(emissiveMap, uEye.xy + clamp(fuv - uGaze, 0.0, 1.0) * uEye.zw).rgb;
          vec3 mC = texture2D(emissiveMap, uMouth.xy + fuv * uMouth.zw).rgb;
          vec3 fc = eC + mC;
          // Перекраска: яркость пикселя сохраняется, оттенок — выбранный (исходный цвет → ровно цвет свечения).
          if (uTintOn > 0.5) fc = uTint * (dot(fc, vec3(0.2126, 0.7152, 0.0722)) / uBaseLum);
          totalEmissiveRadiance *= fc;
        #endif`);
    };
    vm.needsUpdate = true;
    const b = new THREE.Color(FACE_BASE);
    this.faceU.uBaseLum.value = Math.max(1e-3, 0.2126 * b.r + 0.7152 * b.g + 0.0722 * b.b);
    this.setEmotion('neutral');
  }

  /** Цвет свечения и энергия движений (настройки персонажа). Применяется сразу, без перезагрузки модели. */
  setAppearance(a: Appearance): void {
    this.motion = { speed: Math.min(1.5, Math.max(0.5, a.speed)), amp: Math.min(1.5, Math.max(0.5, a.amp)) };
    const hex = a.glow && /^#[0-9a-fA-F]{6}$/.test(a.glow) ? a.glow : null;
    this.glow = hex;
    if (hex && !this.tune.mouth?.color) this.speech?.setColor(hex);   // полоса-«рот» у шлема светит цветом свечения персонажа
    this.faceU.uTintOn.value = hex ? 1 : 0;
    if (hex) this.faceU.uTint.value.set(hex);
    if (this.emblemMat) {
      if (hex) {
        // Та же насыщенность, что у исходной эмблемы: самый яркий канал = 1.
        const c = new THREE.Color(hex);
        const m = Math.max(c.r, c.g, c.b, 1e-3);
        this.emblemMat.emissive.setRGB(c.r / m, c.g / m, c.b / m);
      } else this.emblemMat.emissive.copy(this.emblemBase);
    }
  }

  /** Сменить облик (скин) на лету, без перезагрузки модели; null — исходный вид. */
  setSkin(skin: SkinRecipe | null): void { this.skins?.apply(skin); }

  /** Для проверок: id надетого облика (null — исходный) и число деталей на костях. */
  skinInfo(): { id: string | null; accessories: number } { return { id: this.skins?.id ?? null, accessories: this.skins?.accessoryCount ?? 0 }; }

  /** Для проверок: что сейчас применено. */
  appearance(): { glow: string | null; speed: number; amp: number; emblem: string | null } {
    return { glow: this.glow, ...this.motion, emblem: this.emblemMat ? '#' + this.emblemMat.emissive.getHexString() : null };
  }

  private applyFace(): void {
    const f = this.face, s = this.faceState;
    const eye = f.eyes[s.blinkEye ?? s.eyes] ?? f.eyes.open;
    const mouth = f.mouth[s.talkMouth ?? s.mouth] ?? f.mouth.smile;
    if (eye) this.faceU.uEye.value.copy(this.rect(eye.uv));
    if (mouth) this.faceU.uMouth.value.copy(this.rect(mouth.uv));
  }

  private setEmotion(e: string): void {
    const em = this.face.emotions[e] ?? this.face.emotions.neutral;
    if (!em) return;
    this.faceState.emotion = e; this.faceState.eyes = em.eyes; this.faceState.mouth = em.mouth;
    this.applyFace();
  }

  private blinkTick(now: number): void {
    if (!this.visorMat || now < this.nextBlink || this.faceState.emotion === 'sleepy') return;
    const seq = this.face.blink.frames, dt = this.face.blink.frame_ms;
    this.blinkTimers = seq.map((fr, i) => setTimeout(() => {
      this.faceState.blinkEye = i === seq.length - 1 ? null : fr; this.applyFace();
    }, i * dt));
    const [a, b] = this.face.blink.interval_s;
    this.nextBlink = now + (a + Math.random() * (b - a)) * 1000;
  }

  /** Громкость звучащей речи 0…1 (null — звука нет, рот «говорит» сам). */
  private talkLevel: number | null = null;
  private talkLevelAt = 0;
  setTalkLevel(v: number): void { this.talkLevel = v; this.talkLevelAt = performance.now(); }

  /** Эмоция текущей реплики (радость, грусть, удивление…) — лицо, пока Ywon говорит. */
  private speechFace: string | null = null;
  setSpeechEmotion(e: string | null): void {
    this.speechFace = e && e !== 'neutral' && this.face.emotions[e] ? e : null;
    if (this.state === 'speaking') this.setEmotion(this.speechFace ?? 'neutral');
  }

  /** Рот по звукам речи: дорожка «момент → форма» для звучащей реплики (отсчёт от вызова). null — вернуться к громкости. */
  private mouthTrack: MouthTrack | null = null;
  private mouthStart = 0;
  setMouthTrack(track: MouthTrack | null, text = ''): void {
    this.mouthTrack = track; this.mouthStart = performance.now(); if (track) this.mouthStats.tracks++;
    // Жесты в такт речи: план по ударным местам и фразам; тот же жест подряд не повторяется.
    if (track && this.layers) this.layers.playGestures(planGestures(track, text, Math.random, this.gestureMem)); else this.layers?.stopGestures();
  }
  /** Навести руку на точку экрана: смещение в пикселях от центра окна персонажа (x вправо, y вниз). holdMs — сколько держать. */
  aimAtPx(dxPx: number, dyPx: number, holdMs = 2500): void {
    const wpp = FRAME_HEIGHT / Math.max(1, this.sizePx.h);
    this.layers?.aimAt(new THREE.Vector3(dxPx * wpp, FRAME_CENTER_Y - dyPx * wpp, 0.12), holdMs);
  }
  clearAim(): void { this.layers?.aimAt(null); }
  /** Поза кисти: relaxed, open, point, fist, pinch, thumbsUp, cup. */
  setHandPose(side: 'left' | 'right' | 'both', pose: HandPoseName): void { this.layers?.hands.setPose(side, pose); }
  /** Для проверок. */
  layerDebug(): { aim: string | null; weights: { left: number; right: number }; gestures: number; err: { left: number; right: number }; dirErrDeg: { left: number; right: number } } {
    const l = this.layers;
    return { aim: l?.aiming() ?? null, weights: { left: l?.aim.left?.weight.x ?? 0, right: l?.aim.right?.weight.x ?? 0 }, gestures: l?.pendingGestures() ?? 0,
      err: { left: l?.aim.left?.debug().err ?? 0, right: l?.aim.right?.debug().err ?? 0 }, dirErrDeg: { left: l?.aim.left?.debug().dirErrDeg ?? 0, right: l?.aim.right?.debug().dirErrDeg ?? 0 } };
  }
  /** Для проверок: сколько дорожек принято и какие формы реально показаны по дорожке и по спектру. */
  private mouthStats = { tracks: 0, shown: new Set<string>(), live: new Set<string>() };
  mouthDebug(): { tracks: number; shown: string[]; live: string[] } { return { tracks: this.mouthStats.tracks, shown: [...this.mouthStats.shown], live: [...this.mouthStats.live] }; }
  /** Запасной путь для живого голоса без текста: форма рта по спектру (VowelTracker), свежая — не старше 150 мс. */
  private liveViseme: string | null = null;
  private liveVisemeAt = 0;
  setLiveViseme(v: string | null): void { this.liveViseme = v; this.liveVisemeAt = performance.now(); }

  /** Открытость рта 0…1 для модели без лица-экрана: по дорожке речи, форме по спектру, громкости; без звука — слоговой пульс. */
  private speechOpenNow(now: number): number {
    const tr = this.mouthTrack, el = now - this.mouthStart;
    if (tr && el < tr.durationMs + 300) return openOf(mouthAt(tr, el));
    if (this.liveViseme && now - this.liveVisemeAt < 150) return openOf(this.liveViseme);
    if (this.talkLevel !== null && now - this.talkLevelAt < 300) return Math.min(1, this.talkLevel * 1.6);
    return 0.25 + 0.55 * Math.abs(Math.sin(now / 95)) * Math.abs(Math.sin(now / 410 + 1));
  }

  /** Для проверок: что делает запасной рот (null — у модели настоящий рот в атласе лица). */
  speechDebug(): { open: number; glow: number; nodRad: number } | null { return this.speech?.state() ?? null; }
  /** Для проверок: упор рук — наибольшая глубина проникновения за кадр (м) до и после исправления по рукам [левая, правая] и число исправлений. */
  guardDebug(): { depth: number[]; after: number[]; fixes: number } | null { return this.guard ? { depth: [...this.guard.last.depth], after: [...this.guard.last.after], fixes: this.guard.last.fixes } : null; }
  /** Для проверок: посадка деталей облика по группам тела. */
  fitDebug(): Record<string, { scale: number; anchor: number[] }> { return this.skins?.fitInfo() ?? {}; }

  private talkTick(now: number): void {
    this.speechOpen = this.faceState.talk ? this.speechOpenNow(now) : 0;
    if (!this.visorMat) return;
    const s = this.faceState;
    if (!s.talk) { if (s.talkMouth) { s.talkMouth = null; this.applyFace(); } return; }
    const tr = this.mouthTrack, el = now - this.mouthStart;
    if (tr && el < tr.durationMs + 300) {
      const v = mouthAt(tr, el);
      if (v !== s.talkMouth && this.face.mouth[v]) { s.talkMouth = v; this.mouthStats.shown.add(v); this.applyFace(); }
      return;
    }
    if (this.liveViseme && now - this.liveVisemeAt < 150) {
      if (this.liveViseme !== s.talkMouth && this.face.mouth[this.liveViseme]) { s.talkMouth = this.liveViseme; this.mouthStats.live.add(this.liveViseme); this.applyFace(); }
      return;
    }
    if (now < this.nextVis) return;
    // Есть настоящий звук — рот по громкости: тишина → закрыт, тихо → узкие гласные, громко → широкие.
    const level = this.talkLevel !== null && now - this.talkLevelAt < 300 ? this.talkLevel : null;
    const pick = (xs: string[]) => xs[Math.floor(Math.random() * xs.length)] ?? null;
    const vis = Object.keys(this.face.visemes);
    s.talkMouth = level === null ? pick(vis)
      : level < 0.06 ? 'closed' : level < 0.2 ? pick(['MBP', 'U', 'I']) : level < 0.45 ? pick(['E', 'O']) : pick(['A', 'O']);
    this.applyFace();
    this.nextVis = now + (level === null ? 70 + Math.random() * 90 : 60);
  }

  // --- клипы и состояния ---
  private playClip(name: string, face?: string, once = false): void {
    const st = this.amap.states[name], a = this.actions[name];
    if (!st || !a) return;
    a.reset();
    // Реакция (помахать и т. п.) — один круг: иначе к концу таймера клип начинался заново и рука «подпрыгивала».
    const loop = st.loop && !once;
    a.setLoop(loop ? THREE.LoopRepeat : THREE.LoopOnce, Infinity);
    a.clampWhenFinished = !loop;
    a.play();
    if (this.current && this.current !== a) this.current.crossFadeTo(a, st.blend_in_s, false);
    this.current = a;
    this.setEmotion(face ?? st.face);
  }

  private applyState(): void {
    const m = STATE_CLIP[this.state];
    this.clearTalk();
    this.body?.setGesture(null);
    this.faceState.talk = this.state === 'speaking';
    this.tailTarget = TAIL_PROFILE[this.state];
    if (this.state === 'speaking') { this.talkGesture(); return; }
    if (this.state === 'thinking') { this.thinkPose(); this.thinkWander(); return; }
    const role = STATE_ROLE[this.state];
    const id = (role && this.picker.pick(role)) || m.clip;
    this.playClip(id, m.face);
    if (role) this.scheduleRotate(role, m.face);
    if (this.state === 'idle') this.idleFidget();
  }

  /** Долгое состояние не стоит в одной позе: через несколько секунд — другой вариант клипа (без повтора подряд), в покое иногда «пасхалка». */
  private scheduleRotate(role: string, face?: string): void {
    const every = ROTATE_S[role]; if (!every) return;
    if (this.rotateTimer) clearTimeout(this.rotateTimer);
    const state = this.state;
    this.rotateTimer = setTimeout(() => {
      this.rotateTimer = null;
      if (this.state !== state || this.disposed) return;
      const egg = role === 'idle' && Math.random() < 0.15 ? this.picker.pick('easter', { rare: true }) : null;
      const id = egg ?? this.picker.pick(role);
      if (id) this.playClip(id, face, !!egg);
      if (egg) {
        const dur = (this.amap.states[egg]?.duration_s ?? 2.5) + 0.2;
        this.rotateTimer = setTimeout(() => { this.rotateTimer = null; if (this.state === state && !this.disposed) { this.playClip(this.picker.pick(role) ?? STATE_CLIP[state].clip, face); this.scheduleRotate(role, face); } }, dur * 1000);
      } else this.scheduleRotate(role, face);
    }, this.rand(every) * 1000);
  }

  private rand([a, b]: [number, number]): number { return a + Math.random() * (b - a); }

  /** Думает: недолго — поза «думаю», затем печатает ответ обеими руками; изредка короткий взгляд в сторону. */
  private typingNow = false;
  private thinkPose(): void {
    if (this.state !== 'thinking' || this.disposed) return;
    this.typingNow = false;
    this.playClip(this.picker.pick('think') ?? STATE_CLIP.thinking.clip, STATE_CLIP.thinking.face);
    this.thinkTimer = setTimeout(() => this.thinkType(), this.rand(THINK_POSE_S) * 1000);
  }
  private thinkType(): void {
    if (this.state !== 'thinking' || this.disposed) return;
    this.typingNow = true;
    this.playClip(this.picker.pick('work') ?? 'work', 'focused');
    this.thinkTimer = setTimeout(() => {
      if (this.state !== 'thinking' || this.disposed) return;
      // Короткая пауза: оторвался от «клавиатуры», глянул в сторону — и снова печатать.
      this.typingNow = false;
      this.playClip(this.picker.pick('idle') ?? 'idle_hover', 'thinking');
      this.thinkTimer = setTimeout(() => this.thinkType(), this.rand(THINK_LOOK_S) * 1000);
    }, this.rand(THINK_TYPE_S) * 1000);
  }
  /** Печатает ли Ywon прямо сейчас (для ладоней вниз в body.ts). */
  isTyping(): boolean { return this.state === 'working' || (this.state === 'thinking' && this.typingNow); }

  /** Взгляд: чуть в сторону и немного вверх или вниз, как когда вспоминают; при печати — вниз, на «клавиатуру». */
  private thinkWander(): void {
    if (this.state !== 'thinking' || this.disposed) { this.thinkLook = null; return; }
    if (this.typingNow) this.thinkLook = new THREE.Vector2((Math.random() - 0.5) * 0.12, -0.14);
    else {
      const r = Math.random();
      this.thinkLook = r < 0.25 ? new THREE.Vector2(0, -0.06) : new THREE.Vector2((r < 0.62 ? -1 : 1) * (0.2 + Math.random() * 0.2), 0.04 + Math.random() * 0.12);
    }
    this.thinkLookTimer = setTimeout(() => this.thinkWander(), this.rand([1.2, 2.2]) * 1000);
  }

  /** Покой: время от времени — взгляд в сторону или короткая смена позы. */
  private idleFidget(): void {
    if (this.state !== 'idle' || this.disposed) return;
    this.thinkTimer = setTimeout(() => {
      if (this.state !== 'idle' || this.disposed) return;
      const r = Math.random();
      if (r < 0.55) {
        this.thinkLook = new THREE.Vector2((Math.random() < 0.5 ? -1 : 1) * (0.3 + Math.random() * 0.3), (Math.random() - 0.3) * 0.2);
        this.thinkLookTimer = setTimeout(() => { this.thinkLook = null; this.idleFidget(); }, this.rand([1.4, 2.4]) * 1000);
      } else {
        this.playClip(this.picker.pick(r < 0.8 ? 'listen' : 'think') ?? 'listen', 'neutral');
        this.thinkLookTimer = setTimeout(() => { if (this.state === 'idle') this.playClip(this.picker.pick('idle') ?? 'idle_hover'); this.idleFidget(); }, this.rand([1.8, 3]) * 1000);
      }
    }, this.rand(IDLE_FIDGET_S) * 1000);
  }

  private clearTalk(): void {
    if (this.talkTimer) { clearTimeout(this.talkTimer); this.talkTimer = null; }
    if (this.thinkTimer) { clearTimeout(this.thinkTimer); this.thinkTimer = null; }
    if (this.thinkLookTimer) { clearTimeout(this.thinkLookTimer); this.thinkLookTimer = null; }
    if (this.rotateTimer) { clearTimeout(this.rotateTimer); this.rotateTimer = null; }
    this.thinkLook = null;
  }

  /** Сегмент речи с жестом: случайная рука (не та же, что в прошлый раз), 1–2 круга клипа, затем пауза. */
  private talkGesture(): void {
    if (this.state !== 'speaking' || this.disposed) return;
    // Вариант жеста речи из пула (15 клипов), не повторяя недавние.
    const clip = this.picker.pick('talk') ?? 'talk_a';
    const st = this.amap.states[clip];
    const s = (st?.duration_s ?? 2) * (Math.random() < 0.5 ? 1 : 2) / this.motion.speed;
    this.playClip(clip, this.speechFace ?? STATE_CLIP.speaking.face);
    this.faceState.talk = true;
    this.talkLog?.push({ clip, s });
    this.talkTimer = setTimeout(() => this.talkRest(), s * 1000);
  }

  /** Пауза в речи: руки опущены (парение), рот продолжает говорить. */
  private talkRest(): void {
    if (this.state !== 'speaking' || this.disposed) return;
    const [a, b] = TALK_REST_S;
    const s = a + Math.random() * (b - a);
    this.playClip(TALK_REST_CLIP, this.speechFace ?? STATE_CLIP.speaking.face);
    this.faceState.talk = true;
    this.talkLog?.push({ clip: TALK_REST_CLIP, s });
    this.talkTimer = setTimeout(() => this.talkGesture(), s * 1000);
  }

  setState(s: CharacterState): void {
    if (this.disposed) return;
    if (this.eventTimer) { clearTimeout(this.eventTimer); this.eventTimer = null; }
    this.state = s;
    this.applyState();
  }

  /** Короткая реакция поверх состояния; затем возврат к клипу состояния. */
  playEvent(e: CharacterEvent): void {
    if (this.disposed || this.state === 'sleeping') return;
    // Реакция тоже из пула: «покажи вправо» — один из вариантов направления, «готово» и «помахать» — свои варианты.
    const picked = e.startsWith('point') ? this.picker.pick('point', { match: (id) => id.startsWith(e) }) : this.picker.pick(e);
    const clipName = picked && this.amap.states[picked] ? picked : e;
    const st = this.amap.states[clipName];
    if (!st) return;
    if (this.eventTimer) clearTimeout(this.eventTimer);
    this.clearTalk();
    this.playClip(clipName, undefined, true);
    this.body?.setGesture(e);
    if (e === 'success') this.body?.spin(); // «готово» — радость с оборотом вокруг себя
    this.tailTarget = TAIL_EVENT;
    const hold = e.startsWith('point') ? 1.2 : 0.2;
    // Клип идёт со скоростью «энергии»: при 0,75× он длиннее, таймер возврата — тоже.
    this.eventTimer = setTimeout(() => { this.eventTimer = null; this.applyState(); }, (st.duration_s / this.motion.speed + hold) * 1000);
  }

  /** Куда смотреть: точка в долях окна −1…1 (x вправо, y вверх) или null — прямо. */
  setLookTarget(t: { x: number; y: number } | null): void {
    this.lookTarget = t ? new THREE.Vector2(Math.max(-1, Math.min(1, t.x)), Math.max(-1, Math.min(1, t.y))) : null;
  }

  // --- взгляд на курсор ---
  private _qTmp = new THREE.Quaternion(); private _qParent = new THREE.Quaternion();
  private lookAt(dt: number): void {
    const head = this.head;
    if (!head || !head.parent) return;
    const target = this.state === 'sleeping' ? null : (this.state === 'thinking' || this.state === 'idle') && this.thinkLook ? this.thinkLook : this.lookTarget;
    // Взгляд цепочкой: глаза (по визору) → голова → грудь, у каждого звена своя скорость (gaze.ts).
    const g = this.gaze.update(dt, target ? { x: target.x, y: target.y } : null);
    this.faceU.uGaze.value.set(g.eye.x * 0.035, g.eye.y * 0.03);
    const cb = this.chestBone;
    if (cb && cb.parent && (Math.abs(g.chest.yaw) > 1e-4 || Math.abs(g.chest.pitch) > 1e-4)) {
      const qc = new THREE.Quaternion().setFromEuler(new THREE.Euler(-g.chest.pitch, g.chest.yaw, 0, 'YXZ'));
      cb.parent.getWorldQuaternion(this._qParent);
      this._qTmp.copy(this._qParent).invert().multiply(qc).multiply(this._qParent);
      cb.quaternion.premultiply(this._qTmp);
      cb.updateWorldMatrix(false, true);
    }
    const q = new THREE.Quaternion().setFromEuler(new THREE.Euler(-g.head.pitch, g.head.yaw, 0, 'YXZ'));
    head.parent.getWorldQuaternion(this._qParent);
    this._qTmp.copy(this._qParent).invert().multiply(q).multiply(this._qParent);
    head.quaternion.premultiply(this._qTmp);
  }

  // --- физика хвоста (physics.json): пружинная цепочка поверх анимации ---
  private setupPhysics(): void {
    const byName: Record<string, THREE.Bone> = {};
    this.root.traverse((o) => { if ((o as THREE.Bone).isBone) byName[o.name] = o as THREE.Bone; });
    this.chains = this.phys.chains.map((ch) => {
      const bones = ch.bones.map((n) => byName[n]).filter((b): b is THREE.Bone => !!b);
      const lens = bones.map((b, i) => (bones[i + 1] ? bones[i + 1]!.position.length() : b.position.length()));
      return { ...ch, bones, lens, p: bones.map(() => new THREE.Vector3()), prev: bones.map(() => new THREE.Vector3()), init: false };
    });
    // Кости, которые правит код поверх клипа: после кадра их надо вернуть к значениям клипа,
    // иначе поправки копятся (миксер не перезаписывает кость, если значение клипа не изменилось).
    this.body = new BodyMotion(this.root);
    try { this.layers = new ProceduralLayers(this.root); } catch { this.layers = null; } // у модели без рук слоёв нет
    this.chestBone = byName.chest ?? null;
    this.guard = this.tune.pose_limits ? ArmGuard.create(this.root, this.tune.pose_limits) : null;
    this.procBones = [...this.chains.flatMap((c) => c.bones), ...(this.head ? [this.head] : []), ...(this.chestBone ? [this.chestBone] : []), ...this.body.bones(), ...(this.layers?.bones() ?? [])]
      .map((b) => [b, b.quaternion.clone()]);
  }

  /** Скорость окна персонажа, px/с: Ywon наклоняется по ходу движения. */
  setMotion(vx: number, vy: number): void { this.body?.setMotion(vx, vy); }
  /** «Вжух» — оборот вокруг себя. */
  spin(): void { this.body?.spin(); }

  private _h = new THREE.Vector3(); private _v2 = new THREE.Vector2(); private _a = new THREE.Vector3(); private _d1 = new THREE.Vector3();
  private _d2 = new THREE.Vector3(); private _q = new THREE.Quaternion(); private _qw = new THREE.Quaternion();
  private _qp = new THREE.Quaternion(); private _s = new THREE.Vector3();
  private physicsStep(steps: number): void {
    this.root.updateMatrixWorld(true);
    for (const ch of this.chains) {
      const maxA = THREE.MathUtils.degToRad(ch.max_angle_deg);
      ch.bones.forEach((b, i) => {
        const { _h, _a, _d1, _d2, _q, _qw, _qp, _s } = this;
        b.getWorldPosition(_h); b.getWorldScale(_s);
        _a.set(0, ch.lens[i]!, 0); b.localToWorld(_a);
        const p = ch.p[i]!, pr = ch.prev[i]!;
        if (!ch.init) { p.copy(_a); pr.copy(_a); }
        const k = Array.isArray(ch.stiffness) ? ch.stiffness[i]! : ch.stiffness;
        for (let s = 0; s < steps; s++) {
          const vx = (p.x - pr.x) * ch.damping, vy = (p.y - pr.y) * ch.damping, vz = (p.z - pr.z) * ch.damping;
          pr.copy(p);
          p.x += vx + (_a.x - p.x) * k; p.y += vy + (_a.y - p.y) * k - ch.gravity * 1e-4; p.z += vz + (_a.z - p.z) * k;
          _d2.subVectors(p, _h).setLength(ch.lens[i]! * _s.y); p.addVectors(_h, _d2);
        }
        _d1.subVectors(_a, _h).normalize(); _d2.subVectors(p, _h).normalize();
        const ang = _d1.angleTo(_d2);
        if (ang > maxA) { _d2.lerpVectors(_d1, _d2, maxA / ang).normalize(); p.copy(_h).addScaledVector(_d2, ch.lens[i]! * _s.y); }
        _q.setFromUnitVectors(_d1, _d2);
        b.getWorldQuaternion(_qw); b.parent!.getWorldQuaternion(_qp);
        b.quaternion.copy(_qp.invert().multiply(_q.multiply(_qw)));
        b.updateMatrixWorld(true);
      });
      ch.init = true;
    }
  }

  private _tq = new THREE.Quaternion();
  /** Размах волны: поворот каждой кости хвоста = поза покоя → значение волны, доля amp (больше 1 — шире). */
  private applyTailAmp(): void {
    const a = this.tailNow.amp;
    if (Math.abs(a - 1) < 1e-3) return;
    for (const { bone, rest } of this.tailBones) {
      this._tq.copy(rest).slerp(bone.quaternion, a);
      bone.quaternion.copy(this._tq);
    }
  }

  /** Для проверок: текущие размах и скорость хвоста. */
  tailState(): { amp: number; speed: number } { return { amp: Math.round(this.tailNow.amp * 100) / 100, speed: Math.round(this.tailNow.speed * 100) / 100 }; }

  // --- размер окна и кадрирование ---
  resize(w: number, h: number): void {
    this.sizePx = { w, h };
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    const dist = (FRAME_HEIGHT / 2) / Math.tan(THREE.MathUtils.degToRad(this.camera.fov / 2));
    this.camera.position.set(0, FRAME_CENTER_Y, dist);
    this.camera.lookAt(0, FRAME_CENTER_Y, 0);
    this.camera.updateProjectionMatrix();
    this.applyFaceAtlas();
  }

  /** Рост персонажа в CSS-пикселях при текущем кадре. */
  charPx(): number { return this.sizePx.h / FRAME_HEIGHT; }

  private _ap = new THREE.Vector3();
  /** Вызывается после каждого нарисованного кадра (поза головы ещё как на экране): значки у головы
   *  двигаются ровно с кадром, без своего таймера и без рывков. */
  onFrame: (() => void) | null = null;
  /** Точка, привязанная к голове (смещение в осях кости головы, единицы модели), — в CSS-пикселях окна.
   *  Для значков, которые должны держаться у головы (кольцо микрофона у уха, D-071). */
  headPointPx(offset: [number, number, number]): { x: number; y: number } | null {
    if (!this.head) return null;
    this._ap.set(...offset);
    this.head.localToWorld(this._ap);
    this._ap.project(this.camera);
    return { x: (this._ap.x + 1) / 2 * this.sizePx.w, y: (1 - this._ap.y) / 2 * this.sizePx.h };
  }

  /** Середина хвоста (между основанием и кончиком) в CSS-пикселях окна — на её высоте стоит кнопка быстрого меню. */
  tailMidPx(): { x: number; y: number } | null {
    const ch = this.chains.find((c) => c.name === 'tail');
    const first = ch?.bones[0], last = ch?.bones.at(-1);
    if (!ch || !first || !last) return null;
    const px = (v: THREE.Vector3) => { v.project(this.camera); return { x: (v.x + 1) / 2 * this.sizePx.w, y: (1 - v.y) / 2 * this.sizePx.h }; };
    const base = px(first.getWorldPosition(this._ap));
    this._ap.set(0, ch.lens.at(-1) ?? 0, 0);
    last.localToWorld(this._ap);
    const tip = px(this._ap);
    return { x: (base.x + tip.x) / 2, y: (base.y + tip.y) / 2 };
  }

  private applyFaceAtlas(): void {
    if (!this.visorMat) return;
    const small = !!this.faceAtlases.small && this.charPx() < this.faceAtlases.smallBelow;
    const want = small ? this.faceAtlases.small : this.faceAtlases.normal;
    if (want && this.visorMat.emissiveMap !== want) this.visorMat.emissiveMap = want;
  }

  // --- клик насквозь: попадает ли точка окна в силуэт персонажа ---
  /** Задать точку проверки (CSS-пиксели окна) или null. Ответ — hitAtProbe() после следующего кадра. */
  setProbe(p: { x: number; y: number } | null): void { this.probe = p; if (!p) this.probeHit = false; }
  hitAtProbe(): boolean { return this.probeHit; }

  private sampleProbe(): void {
    const p = this.probe;
    if (!p) return;
    const gl = this.renderer.getContext();
    const ratio = this.renderer.getPixelRatio();
    const N = CharacterView.PROBE, half = (N - 1) / 2;
    const cx = Math.round(p.x * ratio), cy = Math.round((this.sizePx.h - p.y) * ratio) - 1;
    const W = gl.drawingBufferWidth, H = gl.drawingBufferHeight;
    const x = Math.min(Math.max(cx - half, 0), W - N), y = Math.min(Math.max(cy - half, 0), H - N);
    if (cx < 0 || cy < 0 || cx >= W || cy >= H || W < N || H < N) { this.probeHit = false; return; }
    gl.readPixels(x, y, N, N, gl.RGBA, gl.UNSIGNED_BYTE, this.px);
    let hit = false;
    for (let i = 3; i < this.px.length; i += 4) if ((this.px[i] ?? 0) > 24) { hit = true; break; }
    this.probeHit = hit;
  }

  /** Сколько кадров в секунду рисовать: 60 — когда персонаж занят или мышь рядом, меньше — в покое. */
  setTargetFps(fps: number): void { this.targetFps = Math.max(10, Math.min(60, Math.round(fps))); }

  private snapWaiters: ((b: Blob | null) => void)[] = [];
  private snapScale = 1;
  /** Демо-режим (ТЗ 7): PNG следующего кадра с прозрачным фоном — только персонаж, без облачков и значков окна.
   *  scale — во сколько раз крупнее окна (не больше 4096 точек по стороне). */
  captureFrame(scale = 1): Promise<Blob | null> {
    this.snapScale = Math.max(this.snapScale, Math.max(1, Math.min(4, scale)));
    return new Promise((r) => this.snapWaiters.push(r));
  }

  // --- цикл ---
  private frame(): void {
    this.acc += this.clock.getDelta();
    // Кадр рисуется, только если накопилось достаточно времени (допуск 2 мс под дрожание vsync).
    if (this.acc < 1 / this.targetFps - 0.002) return;
    const dt = Math.min(0.1, this.acc), now = performance.now();
    this.acc = 0;
    // Размах и скорость хвоста плавно (~0,6 с) догоняют профиль состояния — без рывков при смене.
    const k = 1 - Math.exp(-dt / 0.6);
    this.tailNow.amp += (this.tailTarget.amp * this.motion.amp - this.tailNow.amp) * k;
    this.tailNow.speed += (this.tailTarget.speed - this.tailNow.speed) * k;
    if (this.tailAction) this.tailAction.timeScale = this.tailNow.speed;
    // Энергия: весь миксер (тело и хвост) быстрее или медленнее.
    this.mixer.timeScale = this.motion.speed;
    this.mixer.update(dt);
    for (const [b, q] of this.procBones) q.copy(b.quaternion);
    this.applyTailAmp();
    this.lookAt(dt); // взгляд до физики: уши и голова реагируют на поворот головы
    // Округление dt давало то 1, то 3 шага при неровных кадрах — пружина получала неравные толчки и дрожала.
    this.physAcc = Math.min(8, this.physAcc + dt * this.phys.substep_hz);
    const steps = Math.floor(this.physAcc);
    this.physAcc -= steps;
    this.physicsStep(steps); // и при 0 шагов: кости после кадра вернулись к клипу, позу физики надо применить снова
    this.body?.update(dt, this.state, this.isTyping());
    this.layers?.update(dt);
    this.guard?.update(); // руки не уходят в корпус (после жестов и наведения, до кадра)
    this.blinkTick(now); this.talkTick(now);
    this.speech?.update(dt, this.speechOpen);
    if (this.tailProbe) { const tip = this.tailBones.at(-1)?.bone; if (tip) this.tailProbe.push(tip.getWorldPosition(this._a).x); }
    this.renderer.render(this.scene, this.camera);
    if (this.snapWaiters.length) {
      const w = this.snapWaiters.splice(0), pr = this.renderer.getPixelRatio(), size = this.renderer.getSize(this._v2);
      const k = Math.min(this.snapScale, 4096 / Math.max(1, size.x * pr, size.y * pr));
      this.snapScale = 1;
      // Крупный кадр: на один кадр — больше точек в буфере; размер окна на экране не меняется.
      if (k > 1) { this.renderer.setPixelRatio(pr * k); this.renderer.render(this.scene, this.camera); }
      this.canvas.toBlob((b) => { for (const f of w) f(b); }, 'image/png'); // снимок берётся сразу, в этом же такте
      if (k > 1) { this.renderer.setPixelRatio(pr); this.renderer.render(this.scene, this.camera); }
    }
    this.sampleProbe();
    if (this.onFrame) this.onFrame();
    for (const [b, q] of this.procBones) b.quaternion.copy(q);
    this.frames++;
    this.frameTimes.push(dt * 1000);
    if (this.frameTimes.length > 600) this.frameTimes.shift();
    if (now - this.fpsT >= 1000) { this.fps = Math.round(this.frames * 1000 / (now - this.fpsT)); this.frames = 0; this.fpsT = now; }
  }

  /** Сводка для отчёта: средний и худший FPS по последним ~600 кадрам, видеокарта. */
  stats(): { fps: number; avgFps: number; p95FrameMs: number; gpu: string; pixels: string; lowPower: boolean; charPx: number } {
    const ft = [...this.frameTimes].sort((a, b) => a - b);
    const avg = ft.length ? ft.reduce((s, x) => s + x, 0) / ft.length : 0;
    const p95 = ft.length ? ft[Math.min(ft.length - 1, Math.floor(ft.length * 0.95))]! : 0;
    const gl = this.renderer.getContext();
    const dbg = gl.getExtension('WEBGL_debug_renderer_info');
    return {
      fps: this.fps, avgFps: avg ? Math.round(1000 / avg) : 0, p95FrameMs: Math.round(p95 * 10) / 10,
      gpu: dbg ? String(gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL)) : 'unknown',
      pixels: `${gl.drawingBufferWidth}x${gl.drawingBufferHeight}`, lowPower: this.opts.lowPower,
      charPx: Math.round(this.charPx()),
    };
  }

  dispose(): void {
    this.disposed = true;
    this.renderer.setAnimationLoop(null);
    if (this.eventTimer) clearTimeout(this.eventTimer);
    this.clearTalk();
    this.blinkTimers.forEach(clearTimeout);
    this.scene.traverse((o) => {
      const mesh = o as THREE.Mesh;
      if (mesh.isMesh) {
        mesh.geometry.dispose();
        for (const m of ([] as THREE.Material[]).concat(mesh.material)) {
          for (const v of Object.values(m)) if (v instanceof THREE.Texture) v.dispose();
          m.dispose();
        }
      }
    });
    this.faceAtlases.small?.dispose();
    this.scene.environment?.dispose();
    this.renderer.dispose();
    this.renderer.forceContextLoss();
  }
}
