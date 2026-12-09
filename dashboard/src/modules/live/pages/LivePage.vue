<script setup lang="ts">
/**
 * Jonli (Live): the whole chain on one screen. Live, the playhead is glued to now: the clock ticks,
 * people pop into their branches as they check in, tasks tick to done, readings and sales come in.
 * Drag the timeline (or press ▶, Space, ← →, Home/End) and the same payload replays any moment of
 * the day ("Kun filmi"); another day loads for replay. TV mode (`?tv=1`) fills the screen, hides
 * the console around the page and goes dark, for a screen on the office wall.
 *
 * One request per day (`GET live/`); the pulse refetches it when check-ins, tasks, readings or sales
 * move, with a 30 s fallback while the day is today. The engine (engine.ts) answers every moment.
 */
import { ArrowLeft, ArrowRight, Fingerprint, Maximize2, Minimize2, Radio, RotateCcw, Tv, Users, X } from "@lucide/vue";
import { computed, markRaw, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { useI18n } from "vue-i18n";

import BranchPicker from "@/components/BranchPicker.vue";
import DatePicker from "@/components/DatePicker.vue";
import EmptyState from "@/components/EmptyState.vue";
import ErrorState from "@/components/ErrorState.vue";
import SkeletonBlock from "@/components/SkeletonBlock.vue";
import UiButton from "@/components/UiButton.vue";
import { fadeMask } from "@/components/useScrollFade";
import { addDays } from "@/lib/dates";
import { useBreakpoints } from "@/lib/useBreakpoints";
import { useDelayedPending } from "@/lib/useDelayedPending";
import { useFormat } from "@/lib/useFormat";
import { rs, useRouteState } from "@/lib/useRouteState";
import { useCompanyStore, useCompanyToday } from "@/stores/company";

import { useLive } from "../api";
import BranchRoom from "../components/BranchRoom.vue";
import LiveFeed from "../components/LiveFeed.vue";
import LiveKpis from "../components/LiveKpis.vue";
import LiveTimeline, { type Speed } from "../components/LiveTimeline.vue";
import { clampTime, clockAt, eventCount, feed, MINUTE, prepare, presenceCurve, snapshot, type Prepared } from "../engine";

const { t } = useI18n();
const fmt = useFormat();
const company = useCompanyStore();
const { isPhone } = useBreakpoints();

const today = useCompanyToday();
const day = useRouteState("date", rs.day());
const branch = useRouteState("branch", rs.optionalNumber());
const tv = useRouteState("tv", rs.boolean());

const shownDay = computed(() => (day.value && day.value < today.value ? day.value : today.value));
const params = computed(() => ({ date: shownDay.value === today.value ? null : shownDay.value, branch: branch.value }));
const query = useLive(params);
const skeleton = useDelayedPending(computed(() => query.isPending.value));
const switching = computed(() => query.isPlaceholderData.value);

// ─── The day, prepared once per answer ──────────────────────────────────────

const prepared = shallowRef<Prepared | null>(null);
/** Server clock minus this browser's, so the live clock shows the company's time. */
let skew = 0;
watch(
  () => query.data.value,
  (payload) => {
    prepared.value = payload ? markRaw(prepare(payload)) : null;
    if (payload?.is_today && !query.isPlaceholderData.value) skew = Date.parse(payload.now) - Date.now();
  },
  { immediate: true },
);

// ─── Modes: live (glued to now) or replay (the playhead) ────────────────────

const mode = ref<"live" | "replay">("live");
const playhead = ref(0);
const playing = ref(false);
const scrubbing = ref(false);
const speed = ref<Speed>(30);
const clientNow = ref(Date.now());

const isLive = computed(() => mode.value === "live" && !!prepared.value?.isToday);
const liveNow = computed(() => clientNow.value + skew);
const moment = computed(() => {
  const p = prepared.value;
  if (!p) return 0;
  if (isLive.value) return Math.min(Math.max(liveNow.value, p.start), p.end);
  return clampTime(p, playhead.value);
});
const snap = computed(() => (prepared.value ? snapshot(prepared.value, moment.value) : null));
const curve = computed(() => (prepared.value ? presenceCurve(prepared.value) : []));

/** The busiest moment of a past day (most people in), where its replay opens. */
function busiest(p: Prepared): number {
  let best = p.last;
  let most = -1;
  for (let at = p.start; at <= p.last; at += 10 * MINUTE) {
    const present = snapshot(p, at).totals.present;
    if (present > most) {
      most = present;
      best = at;
    }
  }
  return most > 0 ? best : p.last;
}

// A new day (or the first answer): today opens live, another day opens on its busiest moment.
watch(
  () => (prepared.value ? `${prepared.value.payload.date}:${prepared.value.isToday}` : null),
  (key) => {
    const p = prepared.value;
    if (!key || !p) return;
    playing.value = false;
    if (p.isToday) mode.value = "live";
    else {
      mode.value = "replay";
      playhead.value = busiest(p);
    }
  },
  { immediate: true },
);

function seek(at: number): void {
  const p = prepared.value;
  if (!p) return;
  mode.value = "replay";
  playhead.value = clampTime(p, at);
}

function onScrub(active: boolean): void {
  scrubbing.value = active;
  if (active) playing.value = false;
  // Let go at the very end of today: back to live.
  const p = prepared.value;
  if (!active && p?.isToday && playhead.value >= p.last - MINUTE) mode.value = "live";
}

function togglePlay(): void {
  const p = prepared.value;
  if (!p) return;
  if (playing.value) {
    playing.value = false;
    return;
  }
  // From live, or from the end, the film starts at the beginning of the day.
  if (isLive.value || playhead.value >= p.last - MINUTE) playhead.value = p.start;
  mode.value = "replay";
  playing.value = true;
}

function backToLive(): void {
  playing.value = false;
  if (prepared.value?.isToday) mode.value = "live";
  else day.value = null;
}

// The film: the whole replayable span in `speed` seconds.
let frame = 0;
let lastFrame = 0;
function step(now: number): void {
  const p = prepared.value;
  if (!p || !playing.value) return;
  const dt = lastFrame ? Math.min(100, now - lastFrame) : 16;
  lastFrame = now;
  const next = playhead.value + (dt * (p.last - p.start)) / (speed.value * 1000);
  if (next >= p.last) {
    playhead.value = p.last;
    playing.value = false;
    if (p.isToday) mode.value = "live";
    return;
  }
  playhead.value = next;
  frame = requestAnimationFrame(step);
}
watch(playing, (on) => {
  cancelAnimationFrame(frame);
  lastFrame = 0;
  if (on) frame = requestAnimationFrame(step);
});

// The live clock: one tick a second, on the second.
let tick: ReturnType<typeof setTimeout> | undefined;
function schedule(): void {
  clientNow.value = Date.now();
  tick = setTimeout(schedule, 1000 - (Date.now() % 1000) + 5);
}

// ─── Keyboard ───────────────────────────────────────────────────────────────

function onKey(event: KeyboardEvent): void {
  if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return;
  const target = event.target instanceof Element ? event.target : null;
  if (event.key === "Escape" && tv.value) {
    void exitTv();
    return;
  }
  if (target?.closest("input, textarea, select, button, a, [contenteditable='true'], [role='slider'], [role='dialog'], [role='menu'], [role='listbox']")) return;
  const p = prepared.value;
  if (!p) return;
  const keys: Record<string, () => void> = {
    " ": togglePlay,
    ArrowLeft: () => seek(moment.value - 5 * MINUTE),
    ArrowRight: () => (isLive.value ? undefined : seek(moment.value + 5 * MINUTE)),
    Home: () => seek(p.start),
    End: () => (p.isToday ? backToLive() : seek(p.last)),
  };
  const action = keys[event.key];
  if (!action) return;
  event.preventDefault();
  action();
}

// ─── TV mode ────────────────────────────────────────────────────────────────

const fullscreen = ref(false);
async function enterTv(): Promise<void> {
  tv.value = true;
  await goFullscreen();
}
async function goFullscreen(): Promise<void> {
  try {
    await document.documentElement.requestFullscreen?.();
  } catch {
    // Refused (no user gesture, an iframe): TV mode still covers the console.
  }
}
async function exitTv(): Promise<void> {
  tv.value = false;
  if (document.fullscreenElement) await document.exitFullscreen?.().catch(() => undefined);
}
function onFullscreen(): void {
  const was = fullscreen.value;
  fullscreen.value = !!document.fullscreenElement;
  // Esc in full screen leaves TV mode too.
  if (was && !fullscreen.value && tv.value) tv.value = false;
}

onMounted(() => {
  schedule();
  window.addEventListener("keydown", onKey);
  document.addEventListener("fullscreenchange", onFullscreen);
});
onBeforeUnmount(() => {
  clearTimeout(tick);
  cancelAnimationFrame(frame);
  window.removeEventListener("keydown", onKey);
  document.removeEventListener("fullscreenchange", onFullscreen);
  if (document.fullscreenElement) void document.exitFullscreen?.().catch(() => undefined);
});

// ─── What the page shows ────────────────────────────────────────────────────

const feedBranch = ref<number | null>(null);
const feedLimit = ref(40);
watch([shownDay, branch], () => {
  feedBranch.value = null;
  feedLimit.value = 40;
});
const events = computed(() => (prepared.value ? feed(prepared.value, moment.value, { branch: feedBranch.value, limit: feedLimit.value }) : []));
const eventTotal = computed(() => (prepared.value ? eventCount(prepared.value, moment.value, feedBranch.value) : 0));
const feedOpen = ref(false);

function selectRoom(id: number): void {
  feedBranch.value = feedBranch.value === id ? null : id;
  if (isPhone.value && feedBranch.value !== null) feedOpen.value = true;
}

const animate = computed(() => !scrubbing.value);

// The rooms scroll in their own box when the page fits the window: a soft fade on the side that
// has more to show (none when everything fits).
const roomsEl = ref<HTMLElement | null>(null);
const roomsMask = ref<string | null>(null);
function updateMask(): void {
  const el = roomsEl.value;
  roomsMask.value = el ? fadeMask(el.scrollTop, el.clientHeight, el.scrollHeight) : null;
}
let roomsObserver: ResizeObserver | null = null;
function observeRooms(): void {
  roomsObserver?.disconnect();
  const el = roomsEl.value;
  if (!el || typeof ResizeObserver === "undefined") return;
  roomsObserver = new ResizeObserver(updateMask);
  roomsObserver.observe(el);
  for (const child of el.children) roomsObserver.observe(child);
}
watch(roomsEl, (el, old) => {
  old?.removeEventListener("scroll", updateMask);
  el?.addEventListener("scroll", updateMask, { passive: true });
  observeRooms();
  updateMask();
});
watch(
  () => snap.value?.rooms.length,
  () => void nextTick(observeRooms),
);
onBeforeUnmount(() => roomsObserver?.disconnect());
const clock = computed(() => (prepared.value ? clockAt(moment.value, prepared.value.offset, isLive.value) : ""));
const clockMain = computed(() => clock.value.slice(0, 5));
const clockSeconds = computed(() => clock.value.slice(5));
const dateLabel = computed(() => fmt.day(shownDay.value, "weekday"));
const yesterday = computed(() => addDays(today.value, -1));
const isToday = computed(() => shownDay.value === today.value);

const noBranches = computed(() => !!prepared.value && prepared.value.payload.branches.length === 0);
const quietDay = computed(() => {
  const p = prepared.value;
  if (!p || p.isToday || noBranches.value) return false;
  return p.events.length === 0 && p.shifts.length === 0 && p.taskRows.length === 0;
});
const roomSize = computed(() => (tv.value ? 52 : isPhone.value ? 40 : 44));

function shiftDay(delta: number): void {
  const next = addDays(shownDay.value, delta);
  day.value = next >= today.value ? null : next;
}
</script>

<template>
  <Teleport to="body" :disabled="!tv">
    <div :class="['live-page', tv && 'live-tv-root']" :data-theme="tv ? 'dark' : undefined">
      <div :class="['live-frame mx-auto flex w-full flex-col gap-5', tv ? 'max-w-[2200px] px-8 pb-6 pt-6' : 'max-w-[1440px] px-4 pb-10 pt-5 md:px-8 md:pt-7']">
        <!-- Header: the clock of the moment shown, live or replay, and the controls. -->
        <header class="flex flex-wrap items-end gap-x-6 gap-y-4">
          <div class="min-w-0 flex-1">
            <div class="flex min-w-0 flex-wrap items-center gap-2.5">
              <span v-if="isLive" class="live-pill" role="status">
                <span class="live-pill-dot" aria-hidden="true" />{{ t("live.pill.live") }}
              </span>
              <span v-else-if="prepared" class="replay-pill num">
                <RotateCcw :size="12" aria-hidden="true" />{{ t("live.pill.at", { time: clockMain }) }}
              </span>
              <p class="min-w-0 truncate text-sm text-muted">
                <span class="font-semibold text-fg">{{ prepared?.payload.company.name ?? company.current?.name }}</span>
                <span> · {{ dateLabel }}</span>
              </p>
            </div>
            <div class="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-2">
              <h1 class="sr-only">{{ t("live.title") }}</h1>
              <p class="clock num" :aria-label="t('live.clock')">
                <span>{{ clockMain || "--:--" }}</span><span v-if="clockSeconds" class="clock-seconds">{{ clockSeconds }}</span>
              </p>
              <UiButton v-if="prepared && !isLive" size="sm" variant="secondary" :icon="Radio" class="back-live" @click="backToLive">{{ t("live.backToLive") }}</UiButton>
            </div>
          </div>

          <div v-if="!tv" class="controls flex flex-wrap items-center gap-2 max-sm:grid max-sm:w-full max-sm:grid-cols-[auto_minmax(0,1fr)]">
            <div class="day-switch flex items-center">
              <button type="button" class="day-arrow" :aria-label="t('live.date.prev')" @click="shiftDay(-1)"><ArrowLeft :size="15" /></button>
              <button v-if="isToday" type="button" class="day-quick" @click="day = yesterday">{{ t("live.date.yesterday") }}</button>
              <button v-else type="button" class="day-quick" @click="day = null">{{ t("live.date.today") }}</button>
              <button type="button" class="day-arrow" :disabled="isToday" :aria-label="t('live.date.next')" @click="shiftDay(1)"><ArrowRight :size="15" /></button>
            </div>
            <DatePicker v-model="day" size="sm" :max="today" :placeholder="t('live.date.today')" format="weekday" class="w-48 max-sm:w-auto max-sm:min-w-0" />
            <BranchPicker v-model="branch" size="sm" :placeholder="t('live.branch.all')" class="w-44 max-sm:col-span-2 max-sm:w-auto max-sm:min-w-0" />
            <UiButton size="sm" variant="secondary" :icon="Tv" class="max-sm:hidden" @click="enterTv">{{ t("live.tv.enter") }}</UiButton>
          </div>
          <div v-else class="flex items-center gap-2">
            <button v-if="!fullscreen" type="button" class="tv-button" @click="goFullscreen"><Maximize2 :size="15" aria-hidden="true" />{{ t("live.tv.fullscreen") }}</button>
            <button type="button" class="tv-button" @click="exitTv">
              <component :is="fullscreen ? Minimize2 : X" :size="15" aria-hidden="true" />{{ t("live.tv.exit") }}
            </button>
          </div>
        </header>

        <!-- Loading: shaped like the page, never empty. -->
        <div v-if="skeleton" class="flex flex-col gap-5" aria-busy="true">
          <div class="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
            <SkeletonBlock v-for="n in 6" :key="n" height="104px" radius="14px" />
          </div>
          <div class="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
            <div class="grid gap-3 sm:grid-cols-2">
              <div v-for="n in 4" :key="n" class="flex flex-col gap-3 rounded-[16px] border border-line p-4">
                <div class="flex items-center gap-3"><SkeletonBlock circle height="40px" /><SkeletonBlock width="50%" /></div>
                <SkeletonBlock height="96px" radius="12px" />
                <SkeletonBlock height="8px" radius="99px" />
              </div>
            </div>
            <div class="flex flex-col gap-3 rounded-[16px] border border-line p-4 max-lg:hidden">
              <SkeletonBlock width="40%" />
              <SkeletonBlock v-for="n in 7" :key="n" height="36px" radius="10px" />
            </div>
          </div>
        </div>

        <ErrorState v-else-if="query.isError.value && !prepared" :error="query.error.value" :retry="() => query.refetch()" />

        <EmptyState v-else-if="noBranches" :icon="Users" :title="t('live.empty.title')" :description="t('live.empty.body')">
          <div class="flex flex-wrap justify-center gap-2">
            <UiButton variant="primary" :to="`/c/${company.currentId}/faceid`"><Fingerprint :size="15" aria-hidden="true" />{{ t("live.empty.faceid") }}</UiButton>
            <UiButton variant="secondary" :to="`/c/${company.currentId}/attendance/schedules`">{{ t("live.empty.schedules") }}</UiButton>
            <UiButton variant="ghost" :to="`/c/${company.currentId}/tasks`">{{ t("live.empty.tasks") }}</UiButton>
          </div>
        </EmptyState>

        <template v-else-if="prepared && snap">
          <LiveKpis :totals="snap.totals" :prepared="prepared" :live="isLive" :instant="scrubbing" :curve="curve" :t="moment" />

          <EmptyState v-if="quietDay" :icon="Radio" tone="neutral" size="sm" :title="t('live.quiet.title')" :description="t('live.quiet.body')" />

          <div :class="['live-body grid items-start gap-4', switching && 'is-switching']">
            <section ref="roomsEl" class="rooms" :style="roomsMask ? { maskImage: roomsMask, WebkitMaskImage: roomsMask } : undefined" :aria-label="t('live.title')">
              <BranchRoom
                v-for="room in snap.rooms"
                :key="room.branch.id"
                :room="room"
                :prepared="prepared"
                :t="moment"
                :selected="feedBranch === room.branch.id"
                :animate="animate"
                :size="roomSize"
                @select="selectRoom"
              />
            </section>

            <button v-if="isPhone && !tv" type="button" class="feed-toggle" :aria-expanded="feedOpen" @click="feedOpen = !feedOpen">
              <Radio :size="15" class="text-danger" aria-hidden="true" />
              <span class="flex-1 text-left">{{ feedOpen ? t("live.feed.hide") : t("live.feed.show") }}</span>
              <span class="num rounded-full bg-surface-2 px-1.5 text-xs font-semibold text-muted">{{ eventTotal }}</span>
            </button>
            <aside v-if="!isPhone || feedOpen || tv" class="feed-card">
              <LiveFeed
                :events="events"
                :prepared="prepared"
                :total="eventTotal"
                :live="isLive"
                :branch="feedBranch"
                :animate="animate"
                @more="feedLimit += 40"
                @clear="feedBranch = null"
              />
            </aside>
          </div>

          <div class="timeline-dock">
            <LiveTimeline
              :prepared="prepared"
              :t="moment"
              :now="prepared.isToday ? liveNow : null"
              :live="isLive"
              :playing="playing"
              :speed="speed"
              :compact="isPhone"
              @seek="seek"
              @scrub="onScrub"
              @toggle="togglePlay"
              @speed="(value) => (speed = value)"
            />
          </div>
        </template>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.clock {
  font-size: 52px;
  line-height: 56px;
  font-weight: 650;
  letter-spacing: -0.035em;
  color: var(--c-text);
}
.clock-seconds {
  margin-left: 2px;
  font-weight: 500;
  color: var(--c-subtle);
}
.live-pill {
  display: inline-flex;
  height: 24px;
  align-items: center;
  gap: 7px;
  border-radius: 999px;
  background: var(--c-danger);
  padding: 0 10px 0 9px;
  font-size: 11px;
  font-weight: 750;
  letter-spacing: 0.09em;
  text-transform: uppercase;
  color: #fff;
  box-shadow: 0 4px 14px -4px color-mix(in srgb, var(--c-danger) 70%, transparent);
}
.live-pill-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: #fff;
  color: #fff;
  animation: breathe 1.6s var(--ease-standard) infinite;
}
.replay-pill {
  display: inline-flex;
  height: 24px;
  align-items: center;
  gap: 6px;
  border-radius: 999px;
  background: var(--c-warning-soft);
  padding: 0 10px;
  font-size: 12px;
  font-weight: 650;
  color: var(--c-warning);
}

.day-switch {
  height: 28px;
  border: 1px solid var(--c-border-strong);
  border-radius: var(--r-input);
  background: var(--c-surface);
  box-shadow: var(--sh-xs);
}
.day-arrow {
  display: grid;
  width: 28px;
  height: 100%;
  place-items: center;
  color: var(--c-muted);
}
.day-arrow:hover:not(:disabled) {
  color: var(--c-text);
  background: var(--c-highlight);
}
.day-arrow:disabled {
  opacity: 0.4;
}
.day-quick {
  height: 100%;
  border-inline: 1px solid var(--c-border);
  padding: 0 10px;
  font-size: 13px;
  font-weight: 550;
  color: var(--c-text);
}
.day-quick:hover {
  background: var(--c-highlight);
}

.live-body {
  grid-template-columns: minmax(0, 1fr) 340px;
  transition: opacity 200ms var(--ease-standard);
}
.live-body.is-switching {
  opacity: 0.55;
}
.rooms {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 14px;
  align-items: stretch;
}
/* The feed is as tall as the rooms beside it and scrolls inside. */
.feed-card {
  position: relative;
  align-self: stretch;
  min-height: 380px;
  overflow: hidden;
  border: 1px solid var(--c-border);
  border-radius: 16px;
  background: var(--c-surface);
  box-shadow: var(--sh-xs);
}
.feed-card > :deep(.feed) {
  position: absolute;
  inset: 0;
}
.feed-toggle {
  display: flex;
  height: 44px;
  align-items: center;
  gap: 8px;
  border: 1px solid var(--c-border);
  border-radius: 12px;
  background: var(--c-surface);
  padding: 0 14px;
  font-size: 14px;
  font-weight: 600;
  color: var(--c-text);
}
.timeline-dock {
  position: sticky;
  bottom: 12px;
  flex-shrink: 0;
  z-index: 20;
  border: 1px solid var(--c-border);
  border-radius: 16px;
  background: color-mix(in srgb, var(--c-surface) 90%, transparent);
  padding: 12px 16px 14px;
  box-shadow: var(--sh-pop);
  backdrop-filter: blur(14px) saturate(1.2);
  -webkit-backdrop-filter: blur(14px) saturate(1.2);
}

/* Desktop with room to spare, and TV: the page fits the window. The rooms and the feed scroll in
   their own boxes and the timeline is docked under them, so nothing ever hides beneath it. */
@media (min-width: 1024px) and (min-height: 720px) {
  .live-page {
    height: 100%;
  }
  .live-frame {
    height: 100%;
    gap: 16px;
    padding-bottom: 16px;
  }
  .clock {
    font-size: 48px;
    line-height: 52px;
  }
  .timeline-dock {
    padding: 10px 16px 12px;
  }
  .live-body {
    flex: 1 1 0;
    min-height: 0;
    grid-template-rows: minmax(0, 1fr);
  }
  .rooms {
    min-height: 0;
    max-height: 100%;
    overflow-y: auto;
    align-content: start;
    padding: 2px 2px 8px;
    margin: -2px;
    scrollbar-gutter: stable;
  }
  .feed-card {
    min-height: 0;
  }
  .timeline-dock {
    position: relative;
    bottom: auto;
  }
}
.live-tv-root .live-frame {
  height: 100%;
}

@media (max-width: 1023.98px) {
  .live-body {
    grid-template-columns: minmax(0, 1fr);
  }
  .feed-card {
    min-height: 0;
    height: 480px;
  }
}
@media (max-width: 767.98px) {
  .clock {
    font-size: 40px;
    line-height: 44px;
  }
  .rooms {
    grid-template-columns: minmax(0, 1fr);
    gap: 12px;
  }
  .timeline-dock {
    bottom: calc(var(--tabbar-h) + var(--safe-bottom) + 8px);
    margin-inline: -4px;
    border-radius: 14px;
    padding: 8px 10px;
  }
}
</style>

<style>
/* TV mode: the page alone on the screen, deep ink and navy, soft glows, bigger type. */
.live-tv-root {
  position: fixed;
  inset: 0;
  z-index: 60;
  overflow-y: auto;
  --c-canvas: #060a13;
  --c-surface: #0c1322;
  --c-surface-2: #121b2e;
  --c-surface-3: #1a2540;
  --c-border: rgb(150 175 230 / 0.1);
  --c-border-strong: rgb(150 175 230 / 0.18);
  --c-text: #eaf0ff;
  --c-muted: #9eabc9;
  --c-subtle: #6f7c9c;
  --c-highlight: rgb(150 175 230 / 0.07);
  --c-success: #5fd39a;
  --c-success-soft: rgb(95 211 154 / 0.12);
  --c-warning: #f4b65a;
  --c-warning-soft: rgb(244 182 90 / 0.13);
  --c-danger: #ff6b6b;
  --c-danger-soft: rgb(255 107 107 / 0.13);
  --c-info: #7db4ff;
  --c-info-soft: rgb(125 180 255 / 0.12);
  --c-chart-6: #4fd1c5;
  background:
    radial-gradient(1200px 600px at 10% -10%, rgb(56 99 196 / 0.22), transparent 60%),
    radial-gradient(900px 500px at 100% 0%, rgb(79 209 197 / 0.1), transparent 60%),
    var(--c-canvas);
  color: var(--c-text);
  zoom: 1.05;
}
@media (min-width: 1700px) {
  .live-tv-root {
    zoom: 1.22;
  }
}
@media (min-width: 2500px) {
  .live-tv-root {
    zoom: 1.7;
  }
}
.live-tv-root .room,
.live-tv-root .tile,
.live-tv-root .feed-card,
.live-tv-root .timeline-dock {
  border-color: rgb(150 175 230 / 0.12);
  box-shadow:
    0 0 0 1px rgb(150 175 230 / 0.04),
    0 18px 40px -18px rgb(0 0 0 / 0.8);
}
.live-tv-root .room.is-open {
  box-shadow:
    0 0 0 1px rgb(95 211 154 / 0.1),
    0 0 40px -12px rgb(95 211 154 / 0.25),
    0 18px 40px -18px rgb(0 0 0 / 0.8);
}
.live-tv-root .keys-hint {
  display: none;
}
.live-tv-root .tv-button {
  display: inline-flex;
  height: 30px;
  align-items: center;
  gap: 6px;
  border-radius: 8px;
  padding: 0 10px;
  font-size: 13px;
  font-weight: 550;
  color: var(--c-muted);
  background: rgb(150 175 230 / 0.06);
}
.live-tv-root .tv-button:hover {
  color: var(--c-text);
  background: rgb(150 175 230 / 0.12);
}
</style>
