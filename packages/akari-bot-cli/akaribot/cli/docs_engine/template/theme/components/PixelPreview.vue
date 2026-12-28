<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useData, withBase } from "vitepress";

import {
  CAPTIONS,
  DIRECTION_LABELS,
  DIRECTIONS,
  EVENT_LABELS,
  FACES,
  ONE_SHOT_CLIPS,
  PRESET_SIZES,
  TRIO_SIZES,
  createPyodideWorkerClient,
  groundRow,
  releaseClipBitmap,
  standingHeight,
  summarizeError,
  type PixelCatalog,
  type PixelChoice,
  type PixelFrame,
  type PixelMarker,
  type PixelPreviewConfig,
  type PixelSample,
  type PixelWorkerClient,
} from "./pixelPreview";

const props = withDefaults(
  defineProps<{
    initialClip?: string;
    initialSize?: number;
    autoStart?: boolean;
  }>(),
  {
    initialClip: "read",
    initialSize: 50,
    autoStart: true,
  },
);

const { theme, site } = useData();

const pixelConfig = computed<PixelPreviewConfig | null>(() => {
  const fromTheme = (theme.value as { akari?: { pixelPreview?: PixelPreviewConfig } } | undefined)?.akari
    ?.pixelPreview;
  const fromSite = (site.value?.themeConfig as { akari?: { pixelPreview?: PixelPreviewConfig } } | undefined)?.akari
    ?.pixelPreview;
  const candidate = fromTheme ?? fromSite;
  if (!candidate || typeof candidate.runtime !== "string" || typeof candidate.worker !== "string") {
    return null;
  }
  if (!candidate.runtime.trim() || !candidate.worker.trim()) {
    return null;
  }
  return candidate;
});

const rootEl = ref<HTMLElement | null>(null);
const stageEl = ref<HTMLElement | null>(null);
const heroCanvas = ref<HTMLCanvasElement | null>(null);
const actualCanvas = ref<HTMLCanvasElement | null>(null);
const inverseCanvas = ref<HTMLCanvasElement | null>(null);
const trioCanvas = ref<HTMLCanvasElement | null>(null);
const angleCanvases: (HTMLCanvasElement | null)[] = Array(DIRECTIONS.length).fill(null);

function setAngleCanvas(element: unknown, index: number): void {
  angleCanvases[index] = element instanceof HTMLCanvasElement ? element : null;
}

const clampedInitialSize = Math.min(100, Math.max(25, Math.round(props.initialSize)));

const offline = ref(false);
const started = ref(false);
const booted = ref(false);
const ready = ref(false);
const busyLoading = ref(false);
const loadingText = ref("正在启动浏览器 Python 运行时…");
const errorMessage = ref("");
const connectionState = ref<"idle" | "booting" | "live" | "error">("idle");
const connectionLabel = ref("等待启动");

const motion = ref(true);
const playing = ref(true);
const size = ref(clampedInitialSize);
const sizeInput = ref(String(clampedInitialSize));
const angle = ref(0);
const clipName = ref(props.initialClip);
const faceName = ref("auto");
const seed = ref(7);
const seedInput = ref("7");
const autoNext = ref(true);
const showGround = ref(false);
const zoom = ref(0);
const lightStage = ref(false);
const speed = ref(1);
const pixelStep = ref(1);

const clipOptions = ref<Array<{ value: string; label: string }>>([]);
const faceOptions = ref<Array<{ value: string; label: string }>>([]);
const markers = ref<PixelMarker[]>([]);
const currentMarker = ref(-1);

const stageTitle = ref(CAPTIONS[props.initialClip] || "翻书");
const infoText = ref("");
const clockText = ref("");
const noteText = ref("首次加载浏览器端 Pyodide 与 Pillow 约 10 MB，完成后由浏览器缓存复用。");
const counterText = ref("");
const progressText = ref("");

const sliderMin = ref(0);
const sliderMax = ref(100);
const sliderStep = ref(40);
const sliderValue = ref(0);
const exportingFormat = ref<"" | "apng" | "webp" | "gif" | "png">("");

const faceLocked = computed(
  () => clipName.value === "random" || clipName.value in FACES || ["expressions", "interrupt"].includes(clipName.value),
);

const controlsDisabled = computed(() => !booted.value || offline.value || !pixelConfig.value);

const actualSizeLabel = computed(() => `${size.value} × ${size.value} px`);

interface ActiveRenderState {
  choice: PixelChoice;
  controller: AbortController;
  revision: number;
  pending: boolean;
  clip: PixelFrame | null;
}

let client: PixelWorkerClient | null = null;
let catalog: PixelCatalog | null = null;
let activeState: ActiveRenderState | null = null;
const strips = new Map<number, ImageBitmap>();

let stepMs = 40;
let timelineMs = 0;
let lastTimestamp = 0;
let stageSkipped = false;
let disposed = false;
let reduceMotion = false;
let rafId = 0;
let resizeRafId = 0;
let stripTimer: ReturnType<typeof setTimeout> | null = null;
let loadingTimer: ReturnType<typeof setTimeout> | null = null;
let reduceMotionQuery: MediaQueryList | null = null;
let visibilityObserver: IntersectionObserver | null = null;
let bootObserver: IntersectionObserver | null = null;
let resizeObserver: ResizeObserver | null = null;

watch(faceLocked, (locked) => {
  if (locked && faceName.value !== "auto") {
    faceName.value = "auto";
  }
});

function resolveAssetUrl(path: string): string {
  const resolved = /^(?:[a-z][a-z\d+.-]*:|\/\/)/i.test(path) ? path : withBase(path);
  return new URL(resolved, window.location.href).href;
}

function resolvePyodideUrl(config: PixelPreviewConfig): string {
  const fromQuery = new URLSearchParams(window.location.search).get("pyodide")?.trim() || "";
  return fromQuery || (config.pyodideUrl || "").trim();
}

function frameTime(): number {
  return Math.floor(timelineMs / stepMs) * stepMs;
}

function currentChoice(): PixelChoice {
  return {
    name: clipName.value,
    face: faceLocked.value ? "auto" : faceName.value,
    seed: seed.value,
  };
}

function setPlayingState(value: boolean): void {
  playing.value = value;
  lastTimestamp = 0;
}

function stillSample(targetSize: number, index: number): PixelSample | null {
  const sheet = strips.get(targetSize);
  if (!sheet) return null;
  return {
    rect: [targetSize * index, 0, targetSize, targetSize],
    sprite: [sheet, targetSize * index, 0, targetSize, targetSize],
    offset: [0, 0],
    ground: groundRow(targetSize),
  };
}

function sampleFor(targetSize: number): PixelSample | null {
  if (!motion.value) return stillSample(targetSize, angle.value);
  return activeState?.clip?.samples[targetSize] ?? null;
}

function drawFrame(
  canvas: HTMLCanvasElement | null,
  frame: PixelSample | null,
  bodyHeight: number,
  width: number,
  height: number,
  baseline: number,
  margin: number,
  drawGuide = true,
): void {
  if (!canvas || !frame?.sprite) return;
  if (canvas.width !== width) canvas.width = width;
  if (canvas.height !== height) canvas.height = height;
  const context = canvas.getContext("2d");
  if (!context) return;
  context.imageSmoothingEnabled = false;
  context.clearRect(0, 0, width, height);
  const currentSize = size.value;
  const scale = bodyHeight / standingHeight(currentSize);
  const edge = Math.round(currentSize * scale);
  const aboveGround = Math.round((frame.ground + 1) * scale);
  const travel = frame.travel_x ?? 0;
  const space = Math.max(0, (width - edge) / 2 - margin);
  const start = Math.round(
    (width - edge) / 2 + Math.max(-space, Math.min(space, travel * scale)) + (frame.offset[0] - travel) * scale,
  );
  const top = baseline - aboveGround + Math.round(frame.offset[1] * scale);
  const [image, sourceX, sourceY] = frame.sprite;
  context.drawImage(image, sourceX, sourceY, currentSize, frame.ground + 1, start, top, edge, aboveGround);
  if (drawGuide && showGround.value) {
    context.fillStyle = "#cb87bc";
    context.fillRect(0, baseline, width, 1);
  }
}

function drawStrip(): void {
  const currentSize = size.value;
  if (!strips.has(currentSize)) return;
  for (let index = 0; index < DIRECTIONS.length; index++) {
    drawFrame(angleCanvases[index], stillSample(currentSize, index), 95, 100, 100, 98, 0, false);
  }
}

async function loadStrip(targetSize: number): Promise<void> {
  if (!client || strips.has(targetSize)) return;
  const bitmap = await client.getAngles(targetSize);
  if (disposed) {
    bitmap.close();
    return;
  }
  if (strips.has(targetSize)) {
    bitmap.close();
    return;
  }
  strips.set(targetSize, bitmap);
}

function scheduleStripUpdate(): void {
  if (stripTimer) {
    clearTimeout(stripTimer);
    stripTimer = null;
  }
  const targetSize = size.value;
  if (strips.has(targetSize)) {
    drawStrip();
    return;
  }
  stripTimer = setTimeout(async () => {
    try {
      await loadStrip(targetSize);
      if (!disposed && size.value === targetSize) {
        drawStrip();
      }
    } catch (error) {
      if (!disposed && size.value === targetSize) {
        showError(error);
      }
    }
  }, 80);
}

function display(moment: number): void {
  const currentSize = size.value;
  const frame = sampleFor(currentSize);
  const clip = activeState?.clip;
  const stage = stageEl.value;
  if (!frame || !stage) return;

  const availableWidth = Math.max(220, stage.clientWidth - 24);
  const availableHeight = Math.max(220, stage.clientHeight - 24);
  const nativeHeight = standingHeight(currentSize);
  const fixedZoom = zoom.value;
  const target = fixedZoom
    ? nativeHeight * fixedZoom
    : Math.max(nativeHeight, Math.floor(Math.min(availableWidth * 0.7, availableHeight / 1.2)));
  const edge = Math.round((currentSize * target) / nativeHeight);
  const margin =
    motion.value && ["random", "swing"].includes(activeState?.choice.name || "") ? Math.round(currentSize * 0.1) : 0;
  const room = Math.ceil((margin * target) / nativeHeight);
  const width = Math.max(availableWidth, edge + 2 * room);
  const height = Math.max(availableHeight, Math.ceil(edge * 1.12) + 2);
  const baseline = Math.round((height + (fixedZoom ? edge : target) * 1.12) / 2) - 1;

  drawFrame(heroCanvas.value, frame, target, width, height, baseline, room);

  const jump = Math.round(currentSize * 0.12);
  drawFrame(
    actualCanvas.value,
    frame,
    nativeHeight,
    currentSize + 2 * margin,
    currentSize + jump + 2,
    frame.ground + 1 + jump,
    margin,
  );
  drawFrame(
    inverseCanvas.value,
    frame,
    nativeHeight,
    currentSize + 2 * margin,
    currentSize + jump + 2,
    frame.ground + 1 + jump,
    margin,
  );

  const trioContext = trioCanvas.value?.getContext("2d");
  if (trioContext) {
    trioContext.imageSmoothingEnabled = false;
    trioContext.clearRect(0, 0, 266, 128);
    TRIO_SIZES.forEach((trioSize, index) => {
      const other = sampleFor(trioSize);
      if (!other?.sprite) return;
      const across = other.offset[0] - (other.travel_x ?? 0);
      const [image, sx, sy, sw, sh] = other.sprite;
      trioContext.drawImage(
        image,
        sx,
        sy,
        sw,
        sh,
        [12, 62, 146][index] + across,
        115 - other.ground + other.offset[1],
        trioSize,
        trioSize,
      );
    });
  }

  infoText.value = `${currentSize} × ${currentSize} px  /  ${Number((edge / currentSize).toFixed(2))}×`;
  sliderValue.value = motion.value ? moment : currentSize;
  clockText.value = motion.value && clip ? `${moment} / ${clip.duration_ms} ms` : `${currentSize} × ${currentSize} px`;

  if (!motion.value) {
    stageTitle.value = DIRECTION_LABELS[angle.value];
    noteText.value = `${DIRECTION_LABELS[angle.value]} · ${currentSize % 2 ? "单列中线" : "双列之间"}`;
    counterText.value = `中线 ${(currentSize - 1) / 2} px`;
    return;
  }

  if (!clip || !activeState) return;
  const cues = clip.events
    .filter((item) => item.time_ms <= moment && item.time_ms > moment - 180)
    .map((item) => EVENT_LABELS[item.kind]);
  const choice = activeState.choice;
  let name = CAPTIONS[choice.name] || choice.name;
  let expression = FACES[choice.face] || "";
  if (choice.name === "expressions" && catalog) {
    const faceKey = catalog.faces[Math.floor(moment / 1200)];
    expression = FACES[faceKey] || "";
  }
  if (choice.name === "random" && clip.markers?.length) {
    let markerIndex = 0;
    for (let index = clip.markers.length - 1; index >= 0; index--) {
      if (clip.markers[index][0] <= moment) {
        markerIndex = index;
        break;
      }
    }
    const [, action, markerFace] = clip.markers[markerIndex];
    name = CAPTIONS[action] || action;
    expression = FACES[markerFace] || markerFace;
    stageTitle.value = name;
    if (currentMarker.value !== markerIndex) {
      currentMarker.value = markerIndex;
      const faceCount = catalog?.faces.length || 1;
      progressText.value = `第 ${(seed.value % faceCount) + 1} / ${faceCount} 组 · 第 ${markerIndex + 1} / ${clip.markers.length} 段`;
    }
  } else {
    stageTitle.value = name;
  }
  noteText.value = [name, expression, ...cues].filter(Boolean).join(" · ");
  counterText.value = `浏览器实时渲染 · ${Math.round(1000 / stepMs)} fps`;
}

async function requestFrame(state: ActiveRenderState): Promise<void> {
  if (!client || state.pending) return;
  state.pending = true;
  const revision = state.revision;
  try {
    const frame = await client.getFrame(size.value, state.choice, frameTime(), state.controller.signal);
    if (disposed || state !== activeState) {
      releaseClipBitmap(frame);
      return;
    }
    state.pending = false;
    if (revision === state.revision && frame.size === size.value && (playing.value || frame.time_ms === frameTime())) {
      const previous = state.clip;
      state.clip = frame;
      display(frame.time_ms);
      if (previous && previous !== frame) releaseClipBitmap(previous);
    } else {
      releaseClipBitmap(frame);
    }
    if (frame.size !== size.value || frame.time_ms !== frameTime() || revision !== state.revision) {
      paint();
    }
  } catch (error) {
    if (disposed || state !== activeState || (error instanceof Error && error.name === "AbortError")) return;
    state.pending = false;
    showError(error);
  }
}

function paint(): void {
  if (!ready.value || !activeState) return;
  const moment = frameTime();
  if (
    motion.value &&
    (!activeState.clip || activeState.clip.time_ms !== moment || activeState.clip.size !== size.value)
  ) {
    void requestFrame(activeState);
    return;
  }
  display(moment);
}

function showError(error: unknown): void {
  ready.value = false;
  busyLoading.value = false;
  errorMessage.value = summarizeError(error);
  connectionState.value = "error";
  connectionLabel.value = "Pyodide 异常";
  noteText.value = "可点击重试，或通过 ?pyodide=<镜像地址> 指定自托管镜像地址。";
}

async function refresh(): Promise<void> {
  if (!client || disposed) return;
  ready.value = false;
  if (activeState) {
    activeState.controller.abort();
    releaseClipBitmap(activeState.clip);
  }
  if (stripTimer) {
    clearTimeout(stripTimer);
    stripTimer = null;
  }
  if (loadingTimer) {
    clearTimeout(loadingTimer);
    loadingTimer = null;
  }

  const state: ActiveRenderState = {
    choice: currentChoice(),
    controller: new AbortController(),
    revision: 0,
    pending: false,
    clip: null,
  };
  activeState = state;
  errorMessage.value = "";
  busyLoading.value = false;
  loadingText.value = "正在加载画面…";
  noteText.value = "正在生成…";
  counterText.value = "";
  markers.value = [];
  currentMarker.value = -1;
  progressText.value = "";
  if (!motion.value) {
    stageTitle.value = DIRECTION_LABELS[angle.value];
  } else if (clipName.value !== "random") {
    stageTitle.value = CAPTIONS[clipName.value] || clipName.value;
  }

  loadingTimer = setTimeout(() => {
    if (activeState === state && !disposed) {
      busyLoading.value = true;
    }
  }, 160);

  try {
    if (motion.value) {
      state.clip = await client.getFrame(size.value, state.choice, frameTime(), state.controller.signal);
    } else {
      await Promise.all([...new Set([size.value, ...TRIO_SIZES])].map(loadStrip));
    }
    if (disposed || activeState !== state) {
      releaseClipBitmap(state.clip);
      return;
    }
    const clip = state.clip;
    if (motion.value && clip) {
      sliderMin.value = 0;
      sliderMax.value = Math.max(0, clip.duration_ms - stepMs);
      sliderStep.value = stepMs;
      timelineMs %= clip.duration_ms;
      markers.value = clip.markers ? [...clip.markers] : [];
    } else {
      sliderMin.value = 25;
      sliderMax.value = 100;
      sliderStep.value = 1;
      markers.value = [];
    }
    scheduleStripUpdate();
    ready.value = true;
    lastTimestamp = 0;
    paint();
  } catch (error) {
    if (disposed || activeState !== state || (error instanceof Error && error.name === "AbortError")) return;
    showError(error);
  } finally {
    if (loadingTimer) {
      clearTimeout(loadingTimer);
      loadingTimer = null;
    }
    if (activeState === state && !disposed) {
      busyLoading.value = false;
    }
  }
}

function setMode(nextMotion: boolean): void {
  if (controlsDisabled.value) return;
  motion.value = nextMotion;
  timelineMs = 0;
  setPlayingState(nextMotion && !reduceMotion);
  void refresh();
}

function changeSize(nextSize: number): void {
  if (!Number.isInteger(nextSize) || nextSize < 25 || nextSize > 100) {
    sizeInput.value = String(size.value);
    return;
  }
  sizeInput.value = String(nextSize);
  if (size.value === nextSize) return;
  size.value = nextSize;
  if (!motion.value || !ready.value) {
    void refresh();
    return;
  }
  scheduleStripUpdate();
  paint();
}

function onSizeInput(event: Event): void {
  const input = event.target as HTMLInputElement;
  sizeInput.value = input.value;
  if (input.value && input.validity.valid && input.valueAsNumber !== size.value) {
    changeSize(input.valueAsNumber);
  }
}

function onSizeBlur(): void {
  sizeInput.value = String(size.value);
}

function seek(moment: number): void {
  if (!ready.value || !activeState) return;
  timelineMs = moment;
  lastTimestamp = 0;
  activeState.revision++;
  paint();
}

function advance(delta: number): void {
  if (!ready.value || !activeState) return;
  setPlayingState(false);
  if (!motion.value) {
    changeSize(size.value + delta * pixelStep.value);
    return;
  }
  const clip = activeState.clip;
  if (!clip) return;
  const duration = clip.duration_ms;
  const target = frameTime() + stepMs * delta;
  const nextMoment = ONE_SHOT_CLIPS.has(activeState.choice.name)
    ? Math.max(0, Math.min(target, duration - stepMs))
    : (target + duration) % duration;
  seek(nextMoment);
}

function togglePlayback(): void {
  if (
    !playing.value &&
    ready.value &&
    motion.value &&
    activeState?.clip &&
    ONE_SHOT_CLIPS.has(activeState.choice.name) &&
    frameTime() === activeState.clip.duration_ms - stepMs
  ) {
    seek(0);
  }
  setPlayingState(!playing.value);
}

function rollSeed(): number {
  const count = catalog?.faces.length || 1;
  return Math.floor(Math.random() * Math.floor(2 ** 32 / count)) * count;
}

function nextSeed(): number {
  const count = catalog?.faces.length || 1;
  return (seed.value + 1) % count && seed.value < 4294967295 ? seed.value + 1 : rollSeed();
}

function shuffleWith(nextValue: number): void {
  clipName.value = "random";
  faceName.value = "auto";
  seed.value = nextValue;
  seedInput.value = String(nextValue);
  timelineMs = 0;
  setPlayingState(true);
  void refresh();
}

function onClipOrFaceChange(): void {
  if (clipName.value === "random") {
    shuffleWith(rollSeed());
    return;
  }
  timelineMs = 0;
  setPlayingState(!reduceMotion);
  void refresh();
}

function onSeedCommit(event: Event): void {
  const input = event.target as HTMLInputElement;
  if (input.value && input.validity.valid && input.valueAsNumber !== seed.value) {
    shuffleWith(input.valueAsNumber);
  } else {
    seedInput.value = String(seed.value);
  }
}

function onScrubberInput(event: Event): void {
  const value = (event.target as HTMLInputElement).valueAsNumber;
  if (!motion.value) {
    changeSize(value);
    return;
  }
  setPlayingState(false);
  seek(value);
}

function selectAngle(index: number): void {
  if (controlsDisabled.value) return;
  angle.value = index;
  setMode(false);
}

function replaySequence(): void {
  if (!ready.value) return;
  setPlayingState(true);
  seek(0);
}

function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function handleExport(format: "apng" | "webp" | "gif" | "png"): Promise<void> {
  if (!client || exportingFormat.value || !ready.value) return;
  exportingFormat.value = format;
  try {
    const choice = currentChoice();
    const isRandom = choice.name === "random";
    let path: string;
    let filename: string;
    let direction = "";
    if (format === "png") {
      path = "/api/angles.png";
      direction = DIRECTIONS[angle.value];
      filename = `akaribot_${direction}_${size.value}.png`;
    } else {
      path = `/api/animation.${format}`;
      filename = `akaribot_${choice.name}_${size.value}${isRandom ? `_${choice.seed}` : ""}.${format}`;
    }
    const blob = await client.exportFile(path, size.value, choice, direction);
    if (!disposed) {
      triggerBlobDownload(blob, filename);
    }
  } catch (error) {
    if (!disposed) showError(error);
  } finally {
    exportingFormat.value = "";
  }
}

function onKeyDown(event: KeyboardEvent): void {
  if (controlsDisabled.value) return;
  const target = event.target as HTMLElement | null;
  if (target && ["INPUT", "SELECT", "TEXTAREA"].includes(target.tagName)) return;
  if (event.code === "Space" && motion.value) {
    if (target && target.tagName === "BUTTON") return;
    event.preventDefault();
    togglePlayback();
  } else if (event.code === "ArrowLeft") {
    event.preventDefault();
    advance(-1);
  } else if (event.code === "ArrowRight") {
    event.preventDefault();
    advance(1);
  }
}

function tick(now: number): void {
  if (disposed) return;
  if (ready.value && motion.value && playing.value && lastTimestamp && !document.hidden && !stageSkipped) {
    const clip = activeState?.clip;
    if (clip && activeState) {
      const before = Math.floor(timelineMs / stepMs);
      const duration = clip.duration_ms;
      timelineMs += (now - lastTimestamp) * speed.value;
      if (timelineMs >= duration && ONE_SHOT_CLIPS.has(activeState.choice.name)) {
        setPlayingState(false);
        seek(Math.max(0, duration - stepMs));
      } else if (timelineMs >= duration && clipName.value === "random" && autoNext.value) {
        shuffleWith(nextSeed());
      } else {
        timelineMs %= duration;
        if (Math.floor(timelineMs / stepMs) !== before) {
          paint();
        }
      }
    }
  }
  lastTimestamp = now;
  rafId = requestAnimationFrame(tick);
}

async function bootRuntime(): Promise<void> {
  if (started.value || disposed) return;
  const config = pixelConfig.value;
  if (!config) return;
  if (window.location.protocol === "file:") {
    offline.value = true;
    connectionState.value = "error";
    connectionLabel.value = "文件协议受限";
    return;
  }

  started.value = true;
  errorMessage.value = "";
  busyLoading.value = true;
  connectionState.value = "booting";
  connectionLabel.value = "加载 Pyodide…";
  loadingText.value = "正在启动浏览器 Python 运行时…";
  noteText.value = "首次加载浏览器端 Pyodide 与 Pillow 约 10 MB，完成后由浏览器缓存复用。";

  const shortLabels: Record<string, string> = {
    runtime: "加载 Python…",
    pillow: "加载 Pillow…",
    bundle: "解包引擎…",
    ready: "初始化角色…",
  };

  try {
    const created = await createPyodideWorkerClient(
      resolveAssetUrl(config.worker),
      resolveAssetUrl(config.runtime),
      resolvePyodideUrl(config),
      (stage, text) => {
        if (disposed) return;
        loadingText.value = text;
        connectionState.value = "booting";
        connectionLabel.value = shortLabels[stage] || "加载 Pyodide…";
      },
    );
    if (disposed) {
      created.terminate();
      return;
    }
    client = created;
    catalog = created.catalog;
    stepMs = catalog.step_ms;
    clipOptions.value = Object.entries(CAPTIONS)
      .filter(([key]) => catalog?.clips.includes(key))
      .map(([value, label]) => ({ value, label }));
    faceOptions.value = catalog.faces.map((name) => ({ value: name, label: FACES[name] || name }));
    if (!catalog.clips.includes(clipName.value) && clipOptions.value.length > 0) {
      clipName.value = clipOptions.value[0].value;
    }
    booted.value = true;
    connectionState.value = "live";
    connectionLabel.value = "浏览器 Pyodide 已就绪";
    if (!rafId) {
      rafId = requestAnimationFrame(tick);
    }
    await refresh();
  } catch (error) {
    if (disposed) return;
    started.value = false;
    showError(error);
  }
}

function retry(): void {
  if (!booted.value) {
    client?.terminate();
    client = null;
    started.value = false;
    void bootRuntime();
    return;
  }
  void refresh();
}

function handleReduceMotionChange(event: MediaQueryListEvent): void {
  reduceMotion = event.matches;
  if (reduceMotion) setPlayingState(false);
}

onMounted(() => {
  if (typeof window === "undefined") return;
  if (window.location.protocol === "file:") {
    offline.value = true;
    connectionState.value = "error";
    connectionLabel.value = "文件协议受限";
    return;
  }

  if (typeof window.matchMedia === "function") {
    reduceMotionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
    reduceMotion = reduceMotionQuery.matches;
    playing.value = !reduceMotion;
    reduceMotionQuery.addEventListener("change", handleReduceMotionChange);
  }

  if ("IntersectionObserver" in window && stageEl.value) {
    visibilityObserver = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          stageSkipped = !entry.isIntersecting;
          if (!stageSkipped) lastTimestamp = 0;
        }
      },
      { rootMargin: "200px" },
    );
    visibilityObserver.observe(stageEl.value);
  }

  if ("ResizeObserver" in window && stageEl.value) {
    resizeObserver = new ResizeObserver(() => {
      if (resizeRafId) return;
      resizeRafId = requestAnimationFrame(() => {
        resizeRafId = 0;
        if (!disposed && ready.value) paint();
      });
    });
    resizeObserver.observe(stageEl.value);
  }

  if (!pixelConfig.value) return;

  if (props.autoStart) {
    if ("IntersectionObserver" in window && rootEl.value) {
      bootObserver = new IntersectionObserver(
        (entries) => {
          if (entries.some((entry) => entry.isIntersecting)) {
            bootObserver?.disconnect();
            bootObserver = null;
            void bootRuntime();
          }
        },
        { rootMargin: "240px" },
      );
      bootObserver.observe(rootEl.value);
    } else {
      void bootRuntime();
    }
  }
});

onBeforeUnmount(() => {
  disposed = true;
  if (rafId) {
    cancelAnimationFrame(rafId);
    rafId = 0;
  }
  if (resizeRafId) {
    cancelAnimationFrame(resizeRafId);
    resizeRafId = 0;
  }
  if (stripTimer) {
    clearTimeout(stripTimer);
    stripTimer = null;
  }
  if (loadingTimer) {
    clearTimeout(loadingTimer);
    loadingTimer = null;
  }
  if (activeState) {
    activeState.controller.abort();
    releaseClipBitmap(activeState.clip);
    activeState = null;
  }
  for (const bitmap of strips.values()) {
    bitmap.close();
  }
  strips.clear();
  visibilityObserver?.disconnect();
  bootObserver?.disconnect();
  resizeObserver?.disconnect();
  reduceMotionQuery?.removeEventListener("change", handleReduceMotionChange);
  client?.terminate();
  client = null;
});
</script>

<template>
  <section
    ref="rootEl"
    class="pixel-preview"
    tabindex="-1"
    aria-label="小可像素动画预览"
    @keydown="onKeyDown"
  >
    <div v-if="!pixelConfig" class="pixel-preview__notice" role="status">
      <div class="pixel-preview__notice-title">像素动画运行时不可用</div>
      <p class="pixel-preview__notice-body">
        当前站点未包含声明像素预览运行时的品牌资源包（<code>akari-bot-assets-brand</code>），请安装该包后重新构建文档站点。
      </p>
    </div>

    <template v-else>
      <header class="pixel-preview__header">
        <div class="pixel-preview__mode" role="group" aria-label="预览模式">
          <button
            type="button"
            class="pixel-preview__seg"
            :aria-pressed="motion"
            :disabled="controlsDisabled"
            @click="setMode(true)"
          >
            动作回放
          </button>
          <button
            type="button"
            class="pixel-preview__seg"
            :aria-pressed="!motion"
            :disabled="controlsDisabled"
            @click="setMode(false)"
          >
            逐像素检查
          </button>
        </div>

        <div class="pixel-preview__status-bar">
          <span
            class="pixel-preview__badge"
            :class="`pixel-preview__badge--${connectionState}`"
            role="status"
          >
            {{ connectionLabel }}
          </span>
          <button
            v-if="booted"
            type="button"
            class="pixel-preview__btn"
            :class="{ 'is-busy': exportingFormat === (motion ? 'apng' : 'png') }"
            :disabled="!ready || Boolean(exportingFormat)"
            :aria-busy="exportingFormat === (motion ? 'apng' : 'png')"
            :aria-label="motion ? '导出动画 APNG' : '导出当前方向 PNG 图片'"
            @click="handleExport(motion ? 'apng' : 'png')"
          >
            <svg class="pixel-preview__icon" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4" />
            </svg>
            <span>
              {{
                exportingFormat === "apng"
                  ? "生成 APNG…"
                  : exportingFormat === "png"
                    ? "导出中…"
                    : motion
                      ? "APNG"
                      : "导出图片"
              }}
            </span>
          </button>
          <button
            v-if="booted && motion"
            type="button"
            class="pixel-preview__btn"
            :class="{ 'is-busy': exportingFormat === 'webp' }"
            :disabled="!ready || Boolean(exportingFormat)"
            :aria-busy="exportingFormat === 'webp'"
            aria-label="导出动画 WebP"
            @click="handleExport('webp')"
          >
            <svg class="pixel-preview__icon" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4" />
            </svg>
            <span>{{ exportingFormat === "webp" ? "生成 WebP…" : "WebP" }}</span>
          </button>
          <button
            v-if="booted && motion"
            type="button"
            class="pixel-preview__btn"
            :class="{ 'is-busy': exportingFormat === 'gif' }"
            :disabled="!ready || Boolean(exportingFormat)"
            :aria-busy="exportingFormat === 'gif'"
            aria-label="导出动画 GIF"
            @click="handleExport('gif')"
          >
            <svg class="pixel-preview__icon" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4" />
            </svg>
            <span>{{ exportingFormat === "gif" ? "生成 GIF…" : "GIF" }}</span>
          </button>
        </div>
      </header>

      <div v-if="offline" class="pixel-preview__notice pixel-preview__notice--warn" role="alert">
        <div class="pixel-preview__notice-title">文件协议受限</div>
        <p class="pixel-preview__notice-body">
          浏览器安全策略限制直接以 <code>file://</code> 协议启动 Web Worker。请运行 <code>akaribot docs serve</code> 或通过静态托管服务访问该页面。
        </p>
      </div>

      <div class="pixel-preview__workspace">
        <div class="pixel-preview__panel pixel-preview__player">
          <div class="pixel-preview__toolbar">
            <div class="pixel-preview__title-group">
              <span class="pixel-preview__panel-title">{{ stageTitle }}</span>
              <span v-if="infoText" class="pixel-preview__mono">{{ infoText }}</span>
            </div>
            <div class="pixel-preview__tools">
              <label class="pixel-preview__check">
                <input v-model="showGround" type="checkbox" :disabled="controlsDisabled" @change="paint()" />
                <span>脚底线</span>
              </label>
              <select
                v-model.number="zoom"
                class="pixel-preview__select pixel-preview__select--compact"
                aria-label="放大倍数"
                :disabled="controlsDisabled"
                @change="paint()"
              >
                <option :value="0">自动放大</option>
                <option :value="1">原尺寸</option>
                <option :value="2">2×</option>
                <option :value="3">3×</option>
                <option :value="4">4×</option>
                <option :value="6">6×</option>
                <option :value="8">8×</option>
                <option :value="12">12×</option>
              </select>
              <button
                type="button"
                class="pixel-preview__icon-btn"
                :aria-pressed="lightStage"
                aria-label="切换舞台底色"
                title="切换舞台底色"
                @click="lightStage = !lightStage"
              >
                <svg class="pixel-preview__icon" viewBox="0 0 24 24" aria-hidden="true">
                  <circle cx="12" cy="12" r="4" />
                  <path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M19 5l-1.5 1.5m-11 11L5 19" />
                </svg>
              </button>
            </div>
          </div>

          <div
            ref="stageEl"
            class="pixel-preview__stage"
            :class="{ 'pixel-preview__stage--light': lightStage }"
            :aria-busy="busyLoading"
          >
            <canvas ref="heroCanvas" class="pixel-preview__canvas" aria-label="小可当前帧" />

            <div v-if="!started && !booted && !errorMessage && !offline" class="pixel-preview__overlay">
              <button type="button" class="pixel-preview__primary-btn" @click="bootRuntime">
                启动浏览器实时预览
              </button>
              <span class="pixel-preview__overlay-hint">基于 Pyodide 与 Pillow，无需后端服务</span>
            </div>

            <div v-if="busyLoading" class="pixel-preview__loading" role="status">
              <span class="pixel-preview__spinner" aria-hidden="true" />
              <span>{{ loadingText }}</span>
            </div>

            <div v-if="errorMessage" class="pixel-preview__error" role="alert">
              <span>{{ errorMessage }}</span>
              <button type="button" class="pixel-preview__retry-btn" @click="retry">重试</button>
            </div>
          </div>

          <div class="pixel-preview__playbar">
            <div class="pixel-preview__controls">
              <button
                type="button"
                class="pixel-preview__transport"
                aria-label="上一步"
                title="上一步（←）"
                :disabled="controlsDisabled"
                @click="advance(-1)"
              >
                <svg class="pixel-preview__icon" viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M5 5v14m13-14-10 7 10 7Z" />
                </svg>
              </button>
              <button
                v-if="motion"
                type="button"
                class="pixel-preview__play-btn"
                :aria-label="playing ? '暂停' : '播放'"
                title="播放或暂停（空格）"
                :disabled="controlsDisabled"
                @click="togglePlayback"
              >
                <svg v-if="playing" class="pixel-preview__icon" viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M8 5v14m8-14v14" stroke-width="3.2" />
                </svg>
                <svg v-else class="pixel-preview__icon" viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M7 4v16l13-8Z" fill="currentColor" stroke="none" />
                </svg>
              </button>
              <button
                type="button"
                class="pixel-preview__transport"
                aria-label="下一步"
                title="下一步（→）"
                :disabled="controlsDisabled"
                @click="advance(1)"
              >
                <svg class="pixel-preview__icon pixel-preview__icon--flip" viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M5 5v14m13-14-10 7 10 7Z" />
                </svg>
              </button>

              <input
                class="pixel-preview__range"
                type="range"
                :min="sliderMin"
                :max="sliderMax"
                :step="sliderStep"
                :value="sliderValue"
                :disabled="controlsDisabled"
                aria-label="帧时间或画布尺寸"
                @input="onScrubberInput"
              />

              <output class="pixel-preview__mono pixel-preview__clock">{{ clockText }}</output>

              <select
                v-if="motion"
                v-model.number="speed"
                class="pixel-preview__select pixel-preview__select--compact"
                aria-label="播放速度"
                :disabled="controlsDisabled"
              >
                <option :value="0.25">0.25×</option>
                <option :value="0.5">0.5×</option>
                <option :value="1">1×</option>
                <option :value="2">2×</option>
              </select>
              <select
                v-else
                v-model.number="pixelStep"
                class="pixel-preview__select pixel-preview__select--compact"
                aria-label="像素步长"
                :disabled="controlsDisabled"
              >
                <option :value="1">步长 1 px</option>
                <option :value="2">步长 2 px</option>
              </select>
            </div>
            <div class="pixel-preview__details">
              <span>{{ noteText }}</span>
              <span class="pixel-preview__mono">{{ counterText }}</span>
            </div>
          </div>
        </div>

        <div class="pixel-preview__panel pixel-preview__settings">
          <div v-if="motion" class="pixel-preview__section">
            <div class="pixel-preview__row">
              <span class="pixel-preview__panel-title">动作与表情</span>
              <button
                type="button"
                class="pixel-preview__accent-btn"
                :aria-pressed="clipName === 'random'"
                :disabled="controlsDisabled"
                @click="shuffleWith(rollSeed())"
              >
                <svg class="pixel-preview__icon" viewBox="0 0 24 24" aria-hidden="true">
                  <path
                    d="M3 6h2c6 0 7 12 13 12h3m-3-3 3 3-3 3M3 18h2c2 0 3.5-1.4 4.6-3.2M14 9c1.3-2.1 2.5-3 4-3h3m-3-3 3 3-3 3"
                  />
                </svg>
                <span>随机动作</span>
              </button>
            </div>
            <div class="pixel-preview__selectors">
              <label class="pixel-preview__field">
                <span>动作</span>
                <select
                  v-model="clipName"
                  class="pixel-preview__select"
                  :disabled="controlsDisabled"
                  @change="onClipOrFaceChange"
                >
                  <option v-for="item in clipOptions" :key="item.value" :value="item.value">
                    {{ item.label }}
                  </option>
                </select>
              </label>
              <label class="pixel-preview__field">
                <span>表情</span>
                <select
                  v-model="faceName"
                  class="pixel-preview__select"
                  :disabled="controlsDisabled || faceLocked"
                  @change="onClipOrFaceChange"
                >
                  <option value="auto">跟随动作</option>
                  <option v-for="item in faceOptions" :key="item.value" :value="item.value">
                    {{ item.label }}
                  </option>
                </select>
              </label>
            </div>
          </div>

          <div class="pixel-preview__sizing">
            <div class="pixel-preview__row">
              <span class="pixel-preview__panel-title">画布边长</span>
              <label class="pixel-preview__number-label">
                <input
                  class="pixel-preview__number"
                  type="number"
                  min="25"
                  max="100"
                  aria-label="画布边长"
                  :value="sizeInput"
                  :disabled="controlsDisabled"
                  @input="onSizeInput"
                  @blur="onSizeBlur"
                />
                <span>px</span>
              </label>
            </div>
            <label class="pixel-preview__resolution pixel-preview__mono">
              <span>25</span>
              <input
                class="pixel-preview__range"
                type="range"
                min="25"
                max="100"
                step="1"
                aria-label="分辨率"
                :aria-valuetext="actualSizeLabel"
                :value="size"
                :disabled="controlsDisabled"
                @input="changeSize(($event.target as HTMLInputElement).valueAsNumber)"
              />
              <span>100</span>
            </label>
            <div class="pixel-preview__segments" role="group" aria-label="常用尺寸">
              <button
                v-for="preset in PRESET_SIZES"
                :key="preset"
                type="button"
                class="pixel-preview__seg"
                :aria-pressed="size === preset"
                :disabled="controlsDisabled"
                @click="changeSize(preset)"
              >
                {{ preset }}
              </button>
            </div>
          </div>
        </div>

        <div class="pixel-preview__panel pixel-preview__inspect">
          <div class="pixel-preview__inspect-block">
            <div class="pixel-preview__row">
              <span class="pixel-preview__panel-title">原尺寸对照</span>
              <span class="pixel-preview__mono">{{ actualSizeLabel }}</span>
            </div>
            <div class="pixel-preview__swatches">
              <div class="pixel-preview__swatch pixel-preview__swatch--light">
                <canvas ref="actualCanvas" class="pixel-preview__canvas" aria-label="原尺寸浅色背景" />
              </div>
              <div class="pixel-preview__swatch pixel-preview__swatch--dark">
                <canvas ref="inverseCanvas" class="pixel-preview__canvas" aria-label="原尺寸深色背景" />
              </div>
            </div>
          </div>
          <div class="pixel-preview__inspect-block">
            <div class="pixel-preview__row">
              <span class="pixel-preview__panel-title">3 档同步</span>
              <span class="pixel-preview__mono">25 / 50 / 100 px</span>
            </div>
            <canvas
              ref="trioCanvas"
              class="pixel-preview__canvas pixel-preview__trio"
              width="266"
              height="128"
              aria-label="25、50 和 100 像素同步回放"
            />
          </div>
        </div>
      </div>

      <div v-if="motion && clipName === 'random'" class="pixel-preview__panel pixel-preview__below">
        <div class="pixel-preview__row">
          <div class="pixel-preview__title-group">
            <span class="pixel-preview__panel-title">随机组合</span>
            <span class="pixel-preview__mono">{{ progressText }}</span>
          </div>
          <div class="pixel-preview__tools">
            <label class="pixel-preview__number-label">
              <span>种子</span>
              <input
                v-model="seedInput"
                class="pixel-preview__number pixel-preview__number--seed"
                type="number"
                min="0"
                max="4294967295"
                :disabled="controlsDisabled"
                @change="onSeedCommit"
                @blur="onSeedCommit"
              />
            </label>
            <button type="button" class="pixel-preview__btn" :disabled="controlsDisabled" @click="replaySequence">
              <svg class="pixel-preview__icon" viewBox="0 0 24 24" aria-hidden="true">
                <path d="M4 10a8 8 0 1 1 1 7M4 4v6h6" />
              </svg>
              <span>重播</span>
            </button>
            <button
              type="button"
              class="pixel-preview__btn"
              :disabled="controlsDisabled"
              @click="shuffleWith(nextSeed())"
            >
              <svg class="pixel-preview__icon" viewBox="0 0 24 24" aria-hidden="true">
                <path
                  d="M3 6h2c6 0 7 12 13 12h3m-3-3 3 3-3 3M3 18h2c2 0 3.5-1.4 4.6-3.2M14 9c1.3-2.1 2.5-3 4-3h3m-3-3 3 3-3 3"
                />
              </svg>
              <span>换一组</span>
            </button>
            <label class="pixel-preview__check">
              <input v-model="autoNext" type="checkbox" :disabled="controlsDisabled" />
              <span>连续换组</span>
            </label>
          </div>
        </div>

        <div class="pixel-preview__markers">
          <button
            v-for="([moment, action, markerFace], index) in markers"
            :key="`${index}-${moment}-${action}`"
            type="button"
            class="pixel-preview__marker"
            :aria-pressed="currentMarker === index"
            @click="seek(moment)"
          >
            <span class="pixel-preview__marker-index">{{ String(index + 1).padStart(2, "0") }}</span>
            <span>{{ CAPTIONS[action] || action }} · {{ FACES[markerFace] || markerFace }}</span>
          </button>
        </div>
      </div>

      <div class="pixel-preview__panel pixel-preview__below">
        <div class="pixel-preview__row">
          <div class="pixel-preview__title-group">
            <span class="pixel-preview__panel-title">八向造型</span>
            <span class="pixel-preview__mono">{{ actualSizeLabel }}</span>
          </div>
          <span class="pixel-preview__hint">点击人物逐像素检查</span>
        </div>
        <div class="pixel-preview__angles">
          <button
            v-for="(label, index) in DIRECTION_LABELS"
            :key="DIRECTIONS[index]"
            type="button"
            class="pixel-preview__angle"
            :aria-pressed="!motion && angle === index"
            :disabled="controlsDisabled"
            @click="selectAngle(index)"
          >
            <canvas
              :ref="(el) => setAngleCanvas(el, index)"
              class="pixel-preview__canvas pixel-preview__angle-canvas"
              width="100"
              height="100"
            />
            <span>{{ label }}</span>
          </button>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
/* 内置默认主题的原始回退样式，仅使用 VitePress 标准变量。 */
.pixel-preview {
  container-type: inline-size;
  container-name: pixel-preview;
  margin: 20px 0 28px;
  padding: 16px;
  border: 1px solid var(--vp-c-divider);
  border-radius: 12px;
  background: var(--vp-c-bg-soft);
  color: var(--vp-c-text-1);
  font-family: var(--vp-font-family-base);
  font-size: 14px;
  line-height: 1.5;
  accent-color: var(--vp-c-brand-1);
  box-sizing: border-box;
}

.pixel-preview:focus {
  outline: none;
}

.pixel-preview *,
.pixel-preview *::before,
.pixel-preview *::after {
  box-sizing: border-box;
}

.pixel-preview__canvas {
  display: block;
  image-rendering: pixelated;
}

.pixel-preview__icon {
  flex: none;
  width: 16px;
  height: 16px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.9;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.pixel-preview__icon--flip {
  transform: rotate(180deg);
}

.pixel-preview__mono {
  font-family: var(--vp-font-family-mono);
  font-size: 12px;
  line-height: 1.4;
  font-variant-numeric: tabular-nums;
  color: var(--vp-c-text-2);
}

.pixel-preview__notice {
  padding: 12px 16px;
  border: 1px solid var(--vp-c-divider);
  border-radius: 10px;
  background: var(--vp-c-bg);
}

.pixel-preview__notice--warn {
  margin-bottom: 14px;
  border-color: var(--vp-c-danger-1);
  background: var(--vp-c-danger-soft);
  color: var(--vp-c-danger-1);
}

.pixel-preview__notice-title {
  margin: 0 0 4px;
  font-size: 14px;
  font-weight: 600;
}

.pixel-preview__notice-body {
  margin: 0;
  font-size: 13px;
}

.pixel-preview__header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
  margin-bottom: 14px;
}

.pixel-preview__mode,
.pixel-preview__segments {
  display: flex;
  align-items: center;
  gap: 3px;
  padding: 4px;
  border-radius: 10px;
  background: var(--vp-c-default-soft);
}

.pixel-preview__seg {
  appearance: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 30px;
  padding: 0 16px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--vp-c-text-2);
  font: inherit;
  font-size: 13px;
  white-space: nowrap;
  cursor: pointer;
}

.pixel-preview__seg:hover:not(:disabled) {
  color: var(--vp-c-text-1);
}

.pixel-preview__seg[aria-pressed="true"] {
  background: var(--vp-c-bg);
  color: var(--vp-c-brand-1);
  font-weight: 600;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.08);
}

.pixel-preview__status-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 10px;
}

.pixel-preview__badge {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 4px 10px;
  border: 1px solid var(--vp-c-divider);
  border-radius: 999px;
  background: var(--vp-c-bg);
  color: var(--vp-c-text-2);
  font-size: 12px;
  white-space: nowrap;
}

.pixel-preview__badge::before {
  content: "";
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--vp-c-text-3);
}

.pixel-preview__badge--booting::before {
  background: #d6973e;
}

.pixel-preview__badge--live::before {
  background: #3da374;
}

.pixel-preview__badge--error::before {
  background: var(--vp-c-danger-1);
}

.pixel-preview__btn,
.pixel-preview__accent-btn,
.pixel-preview__icon-btn,
.pixel-preview__primary-btn,
.pixel-preview__retry-btn,
.pixel-preview__transport,
.pixel-preview__play-btn {
  appearance: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  font: inherit;
  cursor: pointer;
  white-space: nowrap;
}

.pixel-preview__btn {
  height: 32px;
  padding: 0 11px;
  border: 1px solid var(--vp-c-divider);
  border-radius: 8px;
  background: var(--vp-c-bg);
  color: var(--vp-c-text-1);
  font-size: 13px;
}

.pixel-preview__btn:hover:not(:disabled) {
  border-color: var(--vp-c-brand-1);
  color: var(--vp-c-brand-1);
}

.pixel-preview__btn.is-busy {
  opacity: 0.65;
  cursor: progress;
}

.pixel-preview__accent-btn {
  height: 32px;
  padding: 0 11px;
  border: 1px solid var(--vp-c-brand-soft);
  border-radius: 8px;
  background: var(--vp-c-brand-soft);
  color: var(--vp-c-brand-1);
  font-size: 13px;
  font-weight: 500;
}

.pixel-preview__accent-btn[aria-pressed="true"] {
  border-color: var(--vp-c-brand-1);
  font-weight: 600;
}

.pixel-preview__primary-btn {
  height: 38px;
  padding: 0 18px;
  border: 0;
  border-radius: 8px;
  background: var(--vp-c-brand-1);
  color: #ffffff;
  font-size: 14px;
  font-weight: 600;
}

.pixel-preview__retry-btn {
  height: 28px;
  padding: 0 10px;
  border: 0;
  border-radius: 6px;
  background: var(--vp-c-brand-1);
  color: #ffffff;
  font-size: 12px;
}

.pixel-preview__icon-btn {
  width: 32px;
  height: 32px;
  padding: 0;
  border: 1px solid var(--vp-c-divider);
  border-radius: 8px;
  background: var(--vp-c-bg);
  color: var(--vp-c-text-2);
}

.pixel-preview__icon-btn[aria-pressed="true"] {
  border-color: var(--vp-c-brand-1);
  background: var(--vp-c-brand-soft);
  color: var(--vp-c-brand-1);
}

.pixel-preview button:disabled,
.pixel-preview select:disabled,
.pixel-preview input:disabled {
  cursor: default;
  opacity: 0.52;
}

.pixel-preview :focus-visible {
  outline: 2px solid var(--vp-c-brand-1);
  outline-offset: 2px;
}

.pixel-preview__workspace {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 296px;
  grid-template-areas:
    "player settings"
    "player inspect";
  grid-template-rows: auto 1fr;
  gap: 14px;
}

.pixel-preview__panel {
  min-width: 0;
  border: 1px solid var(--vp-c-divider);
  border-radius: 10px;
  background: var(--vp-c-bg);
}

.pixel-preview__player {
  grid-area: player;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.pixel-preview__settings {
  grid-area: settings;
  padding: 14px 16px;
}

.pixel-preview__inspect {
  grid-area: inspect;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 16px;
}

.pixel-preview__inspect-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.pixel-preview__below {
  margin-top: 14px;
  padding: 14px 16px;
}

.pixel-preview__toolbar,
.pixel-preview__row,
.pixel-preview__details {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 10px;
}

.pixel-preview__toolbar {
  padding: 12px 16px;
  border-bottom: 1px solid var(--vp-c-divider);
}

.pixel-preview__title-group,
.pixel-preview__tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.pixel-preview__panel-title {
  font-size: 14px;
  font-weight: 600;
}

.pixel-preview__hint {
  font-size: 12px;
  color: var(--vp-c-text-2);
}

.pixel-preview__check {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--vp-c-text-2);
  white-space: nowrap;
  cursor: pointer;
}

.pixel-preview__check input {
  width: 14px;
  height: 14px;
  margin: 0;
}

.pixel-preview__select,
.pixel-preview__number {
  height: 32px;
  padding: 0 8px;
  border: 1px solid var(--vp-c-divider);
  border-radius: 8px;
  background: var(--vp-c-bg-soft);
  color: var(--vp-c-text-1);
  font: inherit;
  font-size: 13px;
  min-width: 0;
}

.pixel-preview__select--compact {
  height: 30px;
}

.pixel-preview__stage {
  position: relative;
  flex: auto;
  min-height: 340px;
  height: clamp(340px, 44vh, 460px);
  display: flex;
  align-items: safe center;
  justify-content: safe center;
  overflow: auto;
  background-color: #302944;
  background-image: radial-gradient(rgba(235, 221, 255, 0.1) 0.85px, transparent 1px);
  background-size: 16px 16px;
  background-position: center;
}

.pixel-preview__stage--light {
  background-color: #f6f3fb;
  background-image: radial-gradient(rgba(115, 97, 158, 0.16) 0.85px, transparent 1px);
}

.pixel-preview__stage[aria-busy="true"] .pixel-preview__canvas {
  opacity: 0.45;
}

.pixel-preview__overlay {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 20px;
  text-align: center;
  background: rgba(24, 19, 38, 0.56);
}

.pixel-preview__overlay-hint {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.84);
}

.pixel-preview__loading,
.pixel-preview__error {
  position: absolute;
  display: flex;
  align-items: center;
  gap: 10px;
  max-width: min(92%, 480px);
  padding: 10px 14px;
  border: 1px solid rgba(255, 255, 255, 0.18);
  border-radius: 8px;
  background: rgba(24, 19, 38, 0.92);
  color: #ffffff;
  font-size: 13px;
  word-break: break-word;
}

.pixel-preview__loading {
  bottom: 16px;
}

.pixel-preview__spinner {
  flex: none;
  width: 11px;
  height: 11px;
  border-radius: 50%;
  border: 2px solid rgba(255, 255, 255, 0.35);
  border-top-color: #ffffff;
  animation: pixel-preview-spin 0.8s linear infinite;
}

@keyframes pixel-preview-spin {
  to {
    transform: rotate(360deg);
  }
}

.pixel-preview__playbar {
  padding: 12px 16px;
  border-top: 1px solid var(--vp-c-divider);
}

.pixel-preview__controls {
  display: flex;
  align-items: center;
  gap: 8px;
}

.pixel-preview__transport {
  flex: none;
  width: 30px;
  height: 30px;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--vp-c-text-1);
}

.pixel-preview__transport:hover:not(:disabled) {
  background: var(--vp-c-default-soft);
}

.pixel-preview__play-btn {
  flex: none;
  width: 36px;
  height: 36px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: var(--vp-c-brand-1);
  color: #ffffff;
}

.pixel-preview__range {
  flex: 1;
  min-width: 48px;
  margin: 0 4px;
  cursor: pointer;
}

.pixel-preview__clock {
  white-space: nowrap;
  color: var(--vp-c-text-1);
}

.pixel-preview__details {
  min-height: 22px;
  margin-top: 8px;
  font-size: 12px;
  color: var(--vp-c-text-2);
}

.pixel-preview__section {
  padding-bottom: 14px;
  margin-bottom: 14px;
  border-bottom: 1px solid var(--vp-c-divider);
}

.pixel-preview__selectors {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-top: 10px;
}

.pixel-preview__field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
  font-size: 12px;
  color: var(--vp-c-text-2);
}

.pixel-preview__field .pixel-preview__select {
  width: 100%;
}

.pixel-preview__number-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--vp-c-text-2);
  white-space: nowrap;
}

.pixel-preview__number {
  width: 62px;
  height: 28px;
  padding: 0 6px;
  font-family: var(--vp-font-family-mono);
  text-align: center;
}

.pixel-preview__number--seed {
  width: 110px;
  text-align: left;
}

.pixel-preview__resolution {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 10px 0;
}

.pixel-preview__segments {
  width: 100%;
}

.pixel-preview__segments .pixel-preview__seg {
  flex: 1;
  height: 28px;
  padding: 0;
}

.pixel-preview__swatches {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  border: 1px solid var(--vp-c-divider);
  border-radius: 8px;
  overflow: hidden;
}

.pixel-preview__swatch {
  height: 124px;
  display: grid;
  place-items: center;
}

.pixel-preview__swatch--light {
  background: #f6f4fb;
}

.pixel-preview__swatch--dark {
  background: #302944;
}

.pixel-preview__trio {
  width: 100%;
  max-width: 266px;
  height: auto;
  margin: 0 auto;
}

.pixel-preview__markers {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  margin-top: 12px;
}

.pixel-preview__marker {
  appearance: none;
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 36px;
  padding: 6px 9px;
  border: 1px solid var(--vp-c-divider);
  border-radius: 8px;
  background: var(--vp-c-bg-soft);
  color: var(--vp-c-text-1);
  font: inherit;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}

.pixel-preview__marker[aria-pressed="true"] {
  border-color: var(--vp-c-brand-1);
  background: var(--vp-c-brand-soft);
  color: var(--vp-c-brand-1);
  font-weight: 600;
}

.pixel-preview__marker-index {
  flex: none;
  font-family: var(--vp-font-family-mono);
  font-size: 11px;
  color: var(--vp-c-text-2);
}

.pixel-preview__angles {
  display: grid;
  grid-template-columns: repeat(8, minmax(0, 1fr));
  gap: 8px;
  margin-top: 12px;
}

.pixel-preview__angle {
  appearance: none;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 8px 4px 6px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: var(--vp-c-bg-soft);
  color: var(--vp-c-text-2);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}

.pixel-preview__angle[aria-pressed="true"] {
  border-color: var(--vp-c-brand-1);
  background: var(--vp-c-brand-soft);
  color: var(--vp-c-brand-1);
  font-weight: 600;
}

.pixel-preview__angle-canvas {
  width: 100%;
  max-width: 84px;
  height: auto;
}

@container pixel-preview (max-width: 780px) {
  .pixel-preview__workspace {
    grid-template-columns: 1fr;
    grid-template-areas:
      "settings"
      "player"
      "inspect";
    grid-template-rows: auto;
  }

  .pixel-preview__settings {
    display: grid;
    grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr);
    gap: 16px;
    align-items: start;
  }

  .pixel-preview__section {
    padding-bottom: 0;
    margin-bottom: 0;
    padding-right: 16px;
    border-bottom: 0;
    border-right: 1px solid var(--vp-c-divider);
  }

  .pixel-preview__sizing:only-child {
    grid-column: 1 / -1;
  }

  .pixel-preview__inspect {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 16px;
  }

  .pixel-preview__markers {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .pixel-preview__angles {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

@container pixel-preview (max-width: 560px) {
  .pixel-preview__settings,
  .pixel-preview__inspect {
    display: flex;
    flex-direction: column;
    gap: 14px;
  }

  .pixel-preview__section {
    padding-right: 0;
    padding-bottom: 14px;
    border-right: 0;
    border-bottom: 1px solid var(--vp-c-divider);
  }

  .pixel-preview__mode {
    width: 100%;
  }

  .pixel-preview__mode .pixel-preview__seg {
    flex: 1;
  }

  .pixel-preview__stage {
    min-height: 280px;
    height: 310px;
  }

  .pixel-preview__controls {
    flex-wrap: wrap;
  }

  .pixel-preview__range {
    order: -1;
    flex-basis: 100%;
    margin: 0 0 6px;
  }

  .pixel-preview__clock {
    flex: 1;
  }

  .pixel-preview__markers {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .pixel-preview__hint {
    display: none;
  }
}
</style>
