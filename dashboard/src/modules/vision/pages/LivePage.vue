<script setup lang="ts">
/**
 * Ko‘z › Live: what the cameras see right now (docs/KOZ.md §6.2, §6.3). Big live numbers (came
 * in today, in the queue, at the counter, the longest wait ticking), open alerts sliding in with
 * their timers, and the cameras: a wall of every camera of the branch, or one in focus with the
 * rest on a rail. Numbers every 5 s, and only for the cameras on screen while the tab is visible:
 * real video through Daybook (docs/KOZ.md §13), the small one (sd) on the wall's tiles and the
 * rail, asked for in one `POST videos/` every 2 s for at most 12 cameras (6 on a phone, the
 * largest first: each video costs the pharmacy's upload), the big one (hd) in focus. Pictures every
 * 500 ms stand in until a video plays, and for the cameras without one. TV mode (the button, F, or
 * `?tv=1`) fills the screen for a wall TV. Branch, view, camera and TV live in the URL.
 *
 * On the PC of the Ko‘z box (docs/KOZ.md §12) the pictures come straight from the box, 8 a second
 * on the wall and up to 15 in focus, and a chip says so. The wall then fits every camera on one
 * screen (up to 24 and more), and trails and the day's heat can be laid over the pictures.
 */
import { Cctv, Flame, Focus, Footprints, Grid3x3, LayoutGrid, Plus, Shapes, Tv, Zap } from "@lucide/vue";
import { useElementBounding, useLocalStorage, useMediaQuery, useResizeObserver, useWindowSize } from "@vueuse/core";
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useI18n } from "vue-i18n";

import EmptyState from "@/components/EmptyState.vue";
import ErrorState from "@/components/ErrorState.vue";
import PageHeader from "@/components/PageHeader.vue";
import SegmentedControl from "@/components/SegmentedControl.vue";
import SelectBox from "@/components/SelectBox.vue";
import SkeletonBlock from "@/components/SkeletonBlock.vue";
import StatusPill from "@/components/StatusPill.vue";
import UiButton from "@/components/UiButton.vue";
import { useHotkey } from "@/core/hotkeys";
import { useBreakpoints } from "@/lib/useBreakpoints";
import { rs, useRouteState } from "@/lib/useRouteState";
import { useCompanyStore, useCompanyToday } from "@/stores/company";

import { noteDirectView, useCameras, useLive, useOverview, useSettings } from "../api";
import AlertBanner from "../components/AlertBanner.vue";
import CameraTile from "../components/CameraTile.vue";
import ClipPlayer from "../components/ClipPlayer.vue";
import LiveCounters from "../components/LiveCounters.vue";
import TvMode from "../components/TvMode.vue";
import { boxSummary } from "../lib/boxDirect";
import { bySeverity } from "../lib/overview";
import { provideBoxDirect } from "../lib/useBoxDirect";
import { fitGrid } from "../lib/wallGrid";
import { DEFAULT_RULES, ROLE_ORDER } from "../lib/rules";
import { provideFrameWaits } from "../lib/frameWaits";
import { freshReport, type WaitStarts } from "../lib/tracks";
import { provideVideoWall } from "../lib/videoWall";
import type { Alert, CameraRole, ClipRequest, Live, LiveCamera, Zone } from "../types";

const { t } = useI18n();
const company = useCompanyStore();
const today = useCompanyToday();
const { isPhone } = useBreakpoints();

const canVideo = computed(() => company.can("vision.video"));
const canManage = computed(() => company.can("vision.manage"));

const allCameras = useCameras(null);
const settings = useSettings();
// The box on this PC, when there is one: the pictures below take their frames from it.
// Pictures straight from the box still reach the audit log (a first look per 10 minutes).
const box = provideBoxDirect(() => allCameras.data.value ?? [], {
  onView: (cameraId) => {
    if (company.currentId) void noteDirectView(company.currentId, cameraId).catch(() => undefined);
  },
});
const rules = computed(() => ({ ...DEFAULT_RULES, ...(settings.data.value ?? {}) }));
// The video of every picture on screen, asked for in one go (docs/KOZ.md §13.4a).
provideVideoWall({ enabled: canVideo, cap: () => (isPhone.value ? 6 : 12) });

const branchParam = useRouteState("branch", rs.optionalNumber());
const branches = computed(() => company.current?.branches ?? []);
/** Branches that have cameras, the first of them by default. */
const withCameras = computed(() => branches.value.filter((branch) => (allCameras.data.value ?? []).some((camera) => camera.branch.id === branch.id)));
const branch = computed<number | null>(() => branchParam.value ?? withCameras.value[0]?.id ?? branches.value[0]?.id ?? null);
const branchName = computed(() => branches.value.find((b) => b.id === branch.value)?.name ?? "");
const branchOptions = computed(() => (withCameras.value.length ? withCameras.value : branches.value).map((b) => ({ value: b.id, label: b.name })));

const live = useLive(branch, computed(() => branch.value !== null));
const liveAt = computed(() => live.dataUpdatedAt.value || Date.now());
// Each camera's longest wait from its pictures while they arrive, else steady from the report
// (lib/tracks.ts `freshReport`): the tiles, the counters and the banner read the same second as
// the pill of the one waiting.
const frameWaits = provideFrameWaits();
let liveStarts: WaitStarts = new Map();
const report = computed<Live | null>(() => {
  const data = live.data.value;
  if (!data) return null;
  const read = freshReport(data, liveAt.value, liveStarts, frameWaits);
  liveStarts = read.starts;
  return read.report;
});

const view = useRouteState("view", rs.enum(["wall", "focus"] as const, "wall"));
const focusId = useRouteState("camera", rs.optionalNumber());
const tv = useRouteState("tv", rs.boolean(), { push: true });
const tvFullscreen = ref(false);

const zonesOf = (id: number): Zone[] => (allCameras.data.value ?? []).find((camera) => camera.id === id)?.zones ?? [];
const enabledOf = (id: number): boolean => (allCameras.data.value ?? []).find((camera) => camera.id === id)?.enabled ?? true;

const cameras = computed<LiveCamera[]>(() =>
  [...(report.value?.cameras ?? [])]
    .filter((camera) => camera.branch_id === branch.value || branch.value === null)
    .sort(
      (a, b) =>
        Number(b.online) - Number(a.online) ||
        Number(enabledOf(b.id)) - Number(enabledOf(a.id)) ||
        ROLE_ORDER.indexOf(a.role as CameraRole) - ROLE_ORDER.indexOf(b.role as CameraRole) ||
        a.name.localeCompare(b.name),
    ),
);
const focused = computed(() => cameras.value.find((camera) => camera.id === focusId.value) ?? cameras.value.find((camera) => camera.role === "counter") ?? cameras.value[0] ?? null);
const rail = computed(() => cameras.value.filter((camera) => camera.id !== focused.value?.id));
const alerts = computed<Alert[]>(() => report.value?.open_alerts ?? []);
const streaming = computed(() => live.isSuccess.value && !live.isError.value && cameras.value.some((camera) => camera.online && !camera.stale));

/** The branch's cameras whose pictures come straight from the box on this PC. */
const direct = computed(() => cameras.value.filter((camera) => box.keys.value.has(camera.id)).length);
const summary = computed(() => (direct.value ? boxSummary(box.hello.value) : null));
const directLabel = computed(() => {
  if (!summary.value) return "";
  const parts = [t("vision.direct.chip"), t("vision.boxes.cameras", { n: direct.value }, direct.value)];
  if (summary.value.device) parts.push(summary.value.device === "gpu" ? "GPU" : "CPU");
  return parts.join(" · ");
});
/** People on all the cameras now (one person can be on two). */
const inView = computed(() => {
  const on = cameras.value.filter((camera) => camera.online && !camera.stale && camera.people !== null);
  return on.length ? on.reduce((sum, camera) => sum + (camera.people ?? 0), 0) : null;
});

// Layers over the pictures and the wall's size, kept on this device.
const trails = useLocalStorage("koz.live.trails", true);
const zonesShown = useLocalStorage("koz.live.zones", true);
const heat = useLocalStorage("koz.live.heat", false);
const density = useLocalStorage<"fit" | "large">("koz.live.density", "fit");
const canHeat = computed(() => direct.value > 0);
const manyCameras = computed(() => cameras.value.length > 4);
const fitting = computed(() => density.value === "fit" && manyCameras.value);

// The wall "on one screen": as many columns as make every camera largest in the space left.
const wallRoom = ref<HTMLElement | null>(null);
const room = useElementBounding(wallRoom);
const windowSize = useWindowSize();
// Alerts coming and going above the wall move it without resizing it: measure again now and then.
const remeasure = setInterval(() => room.update(), 1000);
onBeforeUnmount(() => clearInterval(remeasure));
const fit = computed(() => {
  const n = cameras.value.length;
  if (!fitting.value || !n || room.width.value <= 0) return null;
  // Room below the wall for the legend and the page's padding, measured from the top of the page
  // (so scrolling never resizes the wall). The shell scrolls #content, not the window.
  const scrolled = typeof document !== "undefined" ? (document.getElementById("content")?.scrollTop ?? 0) + window.scrollY : 0;
  const top = room.top.value + scrolled;
  const height = Math.max(320, windowSize.height.value - top - 64);
  return fitGrid(n, room.width.value, height, { gap: 10, minTile: isPhone.value ? 150 : 160, maxCols: isPhone.value ? 2 : 8 });
});
const wallStyle = computed(() =>
  fit.value ? { gridTemplateColumns: `repeat(${fit.value.cols}, minmax(0, 1fr))`, maxWidth: `${fit.value.width}px`, marginInline: "auto", gap: "10px" } : undefined,
);
const dense = computed(() => !!fit.value && fit.value.tile < 340);
/** With many cameras the alerts and numbers take one slim row each: the pictures need the screen. */
const compactTop = computed(() => manyCameras.value && !isPhone.value && (view.value === "focus" || fitting.value));
/** On a phone the alerts keep their big buttons; the numbers still take one slim block. */
const denseCounters = computed(() => compactTop.value || (manyCameras.value && isPhone.value));

function openCamera(id: number): void {
  focusId.value = id;
  view.value = "focus";
}

function openTv(fullscreen: boolean): void {
  tvFullscreen.value = fullscreen;
  tv.value = true;
}

useHotkey("f", () => (tv.value ? (tv.value = false) : openTv(true)), { group: "page", description: "vision.hotkey.tv" });

// TV mode shows the day's most important insight.
const day = useOverview(
  computed(() => ({ branch: branch.value, day: today.value })),
  computed(() => tv.value),
);
const insight = computed(() => (tv.value ? (bySeverity(day.data.value?.insights ?? [])[0] ?? null) : null));

const clip = ref<ClipRequest | null>(null);
const clipOpen = computed({ get: () => clip.value !== null, set: (value: boolean) => (clip.value = value ? clip.value : null) });
function video(alert: Alert): void {
  clip.value = { alert_id: alert.id };
}

const densityOptions = computed(() => [
  { value: "fit" as const, label: t("vision.live.fit"), icon: Grid3x3 },
  { value: "large" as const, label: t("vision.live.large"), icon: LayoutGrid },
]);

const viewOptions = computed(() => [
  { value: "wall" as const, label: t("vision.live.wall"), icon: LayoutGrid },
  { value: "focus" as const, label: t("vision.live.focus"), icon: Focus },
]);

watch(branch, () => (focusId.value = null));

// The rail beside the focused camera is as tall as its picture, and scrolls.
const focusTile = ref<InstanceType<typeof CameraTile> | null>(null);
const focusHeight = ref(0);
const isDesktopWide = useMediaQuery("(min-width: 1280px)");
useResizeObserver(
  () => (focusTile.value?.$el as HTMLElement | undefined) ?? null,
  (entries) => (focusHeight.value = Math.round(entries[0]?.contentRect.height ?? 0)),
);
const loading = computed(() => live.isPending.value || allCameras.isPending.value);
const empty = computed(() => !loading.value && !live.isError.value && !(allCameras.data.value ?? []).length);
</script>

<template>
  <div class="mx-auto flex w-full max-w-[2400px] flex-col gap-4 px-4 pb-10 pt-5 md:px-8 md:pt-7">
    <PageHeader :title="t('vision.live.title')" :description="t('vision.live.description')">
      <template #actions>
        <SelectBox v-if="branchOptions.length > 1" :model-value="branch" size="sm" class="w-48 max-sm:w-full" :options="branchOptions" :aria-label="t('vision.filter.branch')" @update:model-value="branchParam = $event" />
        <SegmentedControl v-model="view" size="sm" :options="viewOptions" :aria-label="t('vision.live.layout')" />
        <UiButton variant="primary" size="sm" :icon="Tv" kbd="F" @click="openTv(true)">{{ t("vision.live.tv") }}</UiButton>
      </template>
      <template #meta>
        <StatusPill v-if="streaming" tone="success" live size="sm" :label="t('vision.live.live')" />
        <StatusPill v-else-if="live.isError.value" tone="warning" size="sm" :label="t('vision.live.reconnecting')" />
        <span v-if="summary" class="koz-direct inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold" :title="t('vision.direct.title')" data-direct-chip>
          <Zap :size="12" class="shrink-0" aria-hidden="true" />{{ directLabel }}
        </span>
      </template>
    </PageHeader>

    <EmptyState v-if="empty" class="ui-card py-14" :icon="Cctv" :title="t('vision.camera.none')" :description="canManage ? t('vision.camera.noneBody') : t('vision.pitch.ask')">
      <UiButton v-if="canManage" variant="primary" :icon="Plus" :to="`/c/${company.currentId}/vision/cameras?pair=1`">{{ t("vision.pitch.cta") }}</UiButton>
    </EmptyState>
    <ErrorState v-else-if="live.isError.value && !live.data.value" class="ui-card" :error="live.error.value" :retry="() => live.refetch()" />

    <template v-else>
      <AlertBanner :alerts="alerts" :cameras="cameras" :live-at="liveAt" :can-video="canVideo" :dense="compactTop" @look="openCamera" @video="video" />

      <LiveCounters :live="report" :live-at="liveAt" :queue-people="rules.queue_people" :queue-wait-s="rules.queue_wait_s" :loading="loading" :in-view="inView" :dense="denseCounters" />

      <div v-if="!loading && cameras.length" class="flex flex-wrap items-center gap-2" role="toolbar" :aria-label="t('vision.live.layers')">
        <SegmentedControl v-if="view === 'wall' && manyCameras" v-model="density" size="sm" :options="densityOptions" :aria-label="t('vision.live.density')" />
        <button type="button" class="koz-layer" :aria-pressed="zonesShown" @click="zonesShown = !zonesShown"><Shapes :size="14" aria-hidden="true" />{{ t("vision.live.zones") }}</button>
        <button type="button" class="koz-layer" :aria-pressed="trails" :title="t('vision.live.trailsHint')" @click="trails = !trails"><Footprints :size="14" aria-hidden="true" />{{ t("vision.live.trails") }}</button>
        <button v-if="canHeat" type="button" class="koz-layer" :aria-pressed="heat" :title="t('vision.live.heatHint')" @click="heat = !heat"><Flame :size="14" aria-hidden="true" />{{ t("vision.live.heat") }}</button>
      </div>

      <!-- First load: the wall's own shape. -->
      <div v-if="loading" class="grid gap-3 md:grid-cols-2">
        <SkeletonBlock v-for="n in 4" :key="n" class="aspect-video" height="auto" radius="16px" />
      </div>

      <div v-else-if="view === 'wall'" ref="wallRoom" class="min-w-0">
        <section :class="['grid', fitting ? '' : 'gap-3 md:grid-cols-2 2xl:grid-cols-3']" :style="wallStyle" :aria-label="t('vision.live.wall')" data-view="wall" :data-cols="fit?.cols">
          <CameraTile
            v-for="camera in cameras"
            :key="camera.id"
            :camera="camera"
            :zones="zonesOf(camera.id)"
            :analysed="enabledOf(camera.id)"
            :enabled="!tv"
            :can-video="canVideo"
            :queue-people="rules.queue_people"
            :queue-wait-s="rules.queue_wait_s"
            :live-at="liveAt"
            :trails="trails"
            :heat="heat && canHeat"
            :show-zones="zonesShown"
            :dense="dense"
            size="wall"
            @open="openCamera"
          />
        </section>
      </div>

      <section v-else-if="focused" class="koz-focus grid items-start gap-3 xl:grid-cols-[minmax(0,1fr)_280px]" :aria-label="focused.name" data-view="focus">
        <CameraTile
          ref="focusTile"
          :key="focused.id"
          :camera="focused"
          :zones="zonesOf(focused.id)"
          :analysed="enabledOf(focused.id)"
          :enabled="!tv"
          :can-video="canVideo"
          :queue-people="rules.queue_people"
          :queue-wait-s="rules.queue_wait_s"
          :live-at="liveAt"
          :trails="trails"
          :heat="heat && canHeat"
          :show-zones="zonesShown"
          size="focus"
        />
        <div
          v-if="rail.length"
          :class="['flex gap-3', isPhone ? 'no-scrollbar -mx-4 overflow-x-auto px-4 pb-1' : 'max-xl:grid max-xl:grid-cols-3 xl:flex-col xl:overflow-y-auto xl:pr-1']"
          :style="isDesktopWide && focusHeight ? { maxHeight: `${focusHeight}px` } : undefined"
          role="list"
          :aria-label="t('vision.live.others')"
        >
          <div v-for="camera in rail" :key="camera.id" role="listitem" :class="isPhone ? 'w-44 shrink-0' : 'min-w-0'">
            <CameraTile
              :camera="camera"
              :zones="zonesOf(camera.id)"
              :analysed="enabledOf(camera.id)"
              :enabled="!tv"
              :can-video="canVideo"
              :queue-people="rules.queue_people"
              :queue-wait-s="rules.queue_wait_s"
              :live-at="liveAt"
              size="rail"
              @open="openCamera"
            />
          </div>
        </div>
      </section>

      <ul class="flex flex-wrap items-center gap-x-5 gap-y-2 px-1 text-xs text-muted" :aria-label="t('vision.live.legend')">
        <li class="inline-flex items-center gap-2"><span class="koz-key rounded-[4px] border-2 border-[#e8a35d]" />{{ t("vision.person.customer") }}</li>
        <li class="inline-flex items-center gap-2"><span class="koz-key rounded-[4px] border-2 border-[#4fb986]" />{{ t("vision.person.staff") }}</li>
        <li class="inline-flex items-center gap-2"><span class="koz-key rounded-[4px] border border-dashed border-[#e8a35d] bg-[#ffb46e]/15" />{{ t("vision.zone.queue") }}</li>
        <li class="inline-flex items-center gap-2"><span class="koz-key rounded-[4px] border border-dashed border-[#4fb986] bg-[#74d4a3]/15" />{{ t("vision.zone.staff") }}</li>
        <li class="inline-flex items-center gap-2"><span class="koz-key koz-key-mask rounded-[4px]" />{{ t("vision.zone.mask") }}</li>
        <li class="ml-auto max-sm:ml-0">{{ t("vision.live.privacy") }}</li>
      </ul>
    </template>

    <TvMode
      v-if="tv"
      :branch-name="branchName"
      :live="report"
      :live-at="liveAt"
      :zones-of="zonesOf"
      :queue-people="rules.queue_people"
      :queue-wait-s="rules.queue_wait_s"
      :can-video="canVideo"
      :insight="insight"
      :fullscreen="tvFullscreen"
      @close="tv = false"
    />
    <ClipPlayer v-model:open="clipOpen" :request="clip" />
  </div>
</template>

<style scoped>
.koz-key {
  width: 14px;
  height: 11px;
}
/* On a wide screen the camera in focus is as big as the screen's height allows, never taller. */
@media (min-width: 1280px) {
  .koz-focus {
    max-width: calc((100dvh - 24rem) * 16 / 9 + 292px);
    margin-inline: auto;
    width: 100%;
  }
}
.koz-direct {
  color: color-mix(in srgb, var(--c-success) 82%, var(--c-text));
  background: color-mix(in srgb, var(--c-success) 13%, transparent);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--c-success) 26%, transparent);
}
.koz-layer {
  display: inline-flex;
  height: 1.75rem;
  align-items: center;
  gap: 0.375rem;
  border-radius: 999px;
  padding-inline: 0.7rem;
  font-size: 0.75rem;
  font-weight: 600;
  color: var(--c-muted);
  box-shadow: inset 0 0 0 1px var(--c-border);
  transition:
    color 0.15s ease,
    background 0.15s ease,
    box-shadow 0.15s ease;
}
.koz-layer:hover {
  color: var(--c-text);
  background: var(--c-surface-2);
}
.koz-layer[aria-pressed="true"] {
  color: var(--c-primary);
  background: color-mix(in srgb, var(--c-primary) 10%, transparent);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--c-primary) 35%, transparent);
}
.koz-layer:focus-visible {
  outline: none;
  box-shadow:
    0 0 0 2px var(--c-canvas),
    0 0 0 4px var(--c-ring);
}
.koz-key-mask {
  background: repeating-linear-gradient(45deg, #1a1a1a 0 3px, #3a3a3a 3px 5px);
}
</style>
