<script setup lang="ts">
/**
 * The day's timeline: hour ticks across the window, a heat strip of events per 10 minutes (warmer
 * where more of them were bad: late arrivals, overdue tasks, readings out of range), small marks
 * for arrivals and overdue moments, the "now" line, and the playhead with its time. The track is a
 * slider: drag or click it, or use the keys (← → 5 minutes, Shift 1 minute, PgUp/PgDn an hour,
 * Home/End, Space to play). ▶ plays the window in 30 s, 1 min or 2 min.
 */
import { Pause, Play } from "@lucide/vue";
import { useElementSize } from "@vueuse/core";
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";

import { clockAt, hourTicks, markers, MINUTE, type Prepared } from "../engine";

export type Speed = 30 | 60 | 120;

const props = withDefaults(
  defineProps<{
    prepared: Prepared;
    t: number;
    /** The live clock (today only), for the "now" line. */
    now: number | null;
    live: boolean;
    playing: boolean;
    speed: Speed;
    compact?: boolean;
  }>(),
  { compact: false },
);
const emit = defineEmits<{ seek: [t: number]; scrub: [active: boolean]; toggle: []; speed: [value: Speed] }>();

const { t: tr } = useI18n();

const track = ref<HTMLElement | null>(null);
const { width } = useElementSize(track);

const span = computed(() => Math.max(1, props.prepared.end - props.prepared.start));
const pct = (at: number) => Math.min(100, Math.max(0, ((at - props.prepared.start) / span.value) * 100));
const clock = (at: number) => clockAt(at, props.prepared.offset);

const ticks = computed(() => {
  const all = hourTicks(props.prepared);
  const room = width.value || 800;
  const every = props.compact ? Math.max(3, Math.ceil(all.length / 5)) : room / all.length < 44 ? 2 : 1;
  return all.map((at, i) => ({ at, label: i % every === 0 ? clock(at) : "" }));
});

const maxCount = computed(() => Math.max(1, ...props.prepared.density.map((b) => b.count)));
const bars = computed(() =>
  props.prepared.density.map((bucket) => {
    const share = bucket.count ? bucket.bad / bucket.count : 0;
    // Teal when all is well, through amber to red as the share of bad events grows.
    const color =
      share <= 0.5
        ? `color-mix(in oklab, var(--live-calm) ${100 - share * 200}%, var(--c-warning))`
        : `color-mix(in oklab, var(--c-warning) ${200 - share * 200}%, var(--c-danger))`;
    return {
      key: bucket.start,
      left: pct(bucket.start),
      height: bucket.count ? 18 + Math.sqrt(bucket.count / maxCount.value) * 82 : 0,
      color,
      after: bucket.start > props.t,
    };
  }),
);
const barWidth = computed(() => (10 * MINUTE * 100) / span.value);
const marks = computed(() => markers(props.prepared).map((m, i) => ({ key: `${m.kind}${i}`, left: pct(m.at), kind: m.kind })));

const head = computed(() => pct(props.t));
/** Hour labels the playhead's time bubble would sit on are hidden while it is there. */
const BUBBLE = 46;
const LABEL = 34;
function covered(at: number): boolean {
  const room = width.value;
  if (!room) return false;
  const x = (pct(at) / 100) * room;
  const h = head.value / 100;
  const left = h * room - h * BUBBLE - 4;
  const right = left + BUBBLE + 8;
  return x + LABEL / 2 > left && x - LABEL / 2 < right;
}
const lastPct = computed(() => pct(props.prepared.last));
const nowPct = computed(() => (props.now !== null && props.prepared.isToday ? pct(props.now) : null));

// Dragging.
let dragging = false;
function timeAt(clientX: number): number {
  const rect = track.value!.getBoundingClientRect();
  const ratio = rect.width ? (clientX - rect.left) / rect.width : 0;
  const at = props.prepared.start + ratio * span.value;
  const snapped = Math.round(at / MINUTE) * MINUTE;
  return Math.min(props.prepared.last, Math.max(props.prepared.start, snapped));
}
function onDown(event: PointerEvent): void {
  if (event.button !== 0 || !track.value) return;
  dragging = true;
  track.value.setPointerCapture?.(event.pointerId);
  emit("scrub", true);
  emit("seek", timeAt(event.clientX));
}
function onMove(event: PointerEvent): void {
  if (dragging) emit("seek", timeAt(event.clientX));
}
function onUp(event: PointerEvent): void {
  if (!dragging) return;
  dragging = false;
  track.value?.releasePointerCapture?.(event.pointerId);
  emit("scrub", false);
}

function onKey(event: KeyboardEvent): void {
  const step = event.shiftKey ? MINUTE : 5 * MINUTE;
  const keys: Record<string, () => number | null> = {
    ArrowLeft: () => props.t - step,
    ArrowDown: () => props.t - step,
    ArrowRight: () => props.t + step,
    ArrowUp: () => props.t + step,
    PageDown: () => props.t - 60 * MINUTE,
    PageUp: () => props.t + 60 * MINUTE,
    Home: () => props.prepared.start,
    End: () => props.prepared.last,
  };
  if (event.key === " " || event.key === "Spacebar") {
    event.preventDefault();
    emit("toggle");
    return;
  }
  const next = keys[event.key]?.();
  if (next === undefined || next === null) return;
  event.preventDefault();
  emit("seek", Math.min(props.prepared.last, Math.max(props.prepared.start, next)));
}

const SPEEDS: Speed[] = [30, 60, 120];
const speedLabel = (value: Speed) => tr(`live.timeline.speed${value}`);
</script>

<template>
  <div :class="['timeline', compact && 'is-compact', live && 'is-live']">
    <div class="flex items-center gap-3">
      <button
        type="button"
        class="play pressable grid shrink-0 place-items-center rounded-full"
        :aria-label="playing ? tr('live.timeline.pause') : tr('live.timeline.play')"
        :title="playing ? tr('live.timeline.pause') : tr('live.timeline.play')"
        @click="emit('toggle')"
      >
        <Pause v-if="playing" :size="compact ? 16 : 18" fill="currentColor" aria-hidden="true" />
        <Play v-else :size="compact ? 16 : 18" fill="currentColor" class="translate-x-px" aria-hidden="true" />
      </button>

      <div v-if="!compact" class="flex min-w-0 items-baseline gap-2">
        <span class="num text-lg font-semibold leading-6 text-fg">{{ clock(t) }}</span>
        <span class="truncate text-xs text-muted">{{ live ? tr("live.pill.live") : tr("live.pill.film") }}</span>
      </div>

      <!-- On a phone the track sits in the same row. -->
      <div v-if="compact" class="relative min-w-0 flex-1">
        <div
          ref="track"
          class="track"
          role="slider"
          tabindex="0"
          :aria-label="tr('live.timeline.label')"
          :aria-valuemin="prepared.start"
          :aria-valuemax="prepared.last"
          :aria-valuenow="Math.round(t)"
          :aria-valuetext="clock(t)"
          @pointerdown="onDown"
          @pointermove="onMove"
          @pointerup="onUp"
          @pointercancel="onUp"
          @keydown="onKey"
        >
          <div class="bars" aria-hidden="true">
            <span v-for="bar in bars" :key="bar.key" :class="['bar', bar.after && 'is-after']" :style="{ left: `${bar.left}%`, width: `${barWidth}%`, height: `${bar.height}%`, background: bar.color }" />
          </div>
          <div v-if="lastPct < 100" class="future" :style="{ left: `${lastPct}%` }" aria-hidden="true" />
          <div v-if="nowPct !== null && !live" class="now-line" :style="{ left: `${nowPct}%` }" aria-hidden="true" />
          <div class="head" :style="{ left: `${head}%` }" aria-hidden="true"><span class="knob" /></div>
        </div>
      </div>
      <span v-if="compact" class="num w-11 shrink-0 text-right text-sm font-semibold text-fg">{{ clock(t) }}</span>

      <template v-if="!compact">
        <span class="flex-1" />
        <span class="hidden items-center gap-3 text-xs text-muted xl:flex">
          <span class="inline-flex items-center gap-1.5"><span class="legend-dot bg-success" />{{ tr("live.timeline.legendArrival") }}</span>
          <span class="inline-flex items-center gap-1.5"><span class="legend-dot bg-danger" />{{ tr("live.timeline.legendBad") }}</span>
          <span class="keys-hint text-subtle">{{ tr("live.timeline.keys") }}</span>
        </span>
        <div class="speeds" role="group" :aria-label="tr('live.timeline.speed')">
          <button
            v-for="value in SPEEDS"
            :key="value"
            type="button"
            :class="['speed', speed === value && 'is-on']"
            :aria-pressed="speed === value"
            @click="emit('speed', value)"
          >
            {{ speedLabel(value) }}
          </button>
        </div>
      </template>
    </div>

    <div v-if="!compact" class="mt-3">
      <div class="relative h-4" aria-hidden="true">
        <span v-for="tick in ticks" v-show="tick.label && !covered(tick.at)" :key="tick.at" class="hour num" :style="{ left: `${pct(tick.at)}%` }">{{ tick.label }}</span>
      </div>
      <div
        ref="track"
        class="track"
        role="slider"
        tabindex="0"
        :aria-label="tr('live.timeline.label')"
        :aria-valuemin="prepared.start"
        :aria-valuemax="prepared.last"
        :aria-valuenow="Math.round(t)"
        :aria-valuetext="clock(t)"
        @pointerdown="onDown"
        @pointermove="onMove"
        @pointerup="onUp"
        @pointercancel="onUp"
        @keydown="onKey"
      >
        <div class="grid-lines" aria-hidden="true">
          <span v-for="tick in ticks" :key="tick.at" :style="{ left: `${pct(tick.at)}%` }" />
        </div>
        <div class="bars" aria-hidden="true">
          <span v-for="bar in bars" :key="bar.key" :class="['bar', bar.after && 'is-after']" :style="{ left: `${bar.left}%`, width: `${barWidth}%`, height: `${bar.height}%`, background: bar.color }" />
        </div>
        <div class="marks" aria-hidden="true">
          <span v-for="mark in marks" :key="mark.key" :class="['mark', `mark-${mark.kind}`]" :style="{ left: `${mark.left}%` }" />
        </div>
        <div v-if="lastPct < 100" class="future" :style="{ left: `${lastPct}%` }" aria-hidden="true" />
        <div v-if="nowPct !== null && !live" class="now-line" :style="{ left: `${nowPct}%` }" aria-hidden="true">
          <span class="now-label">{{ tr("live.timeline.now") }}</span>
        </div>
        <div class="head" :style="{ left: `${head}%` }" aria-hidden="true">
          <span class="bubble num" :style="{ transform: `translateX(-${head}%)` }">{{ clock(t) }}</span>
          <span class="knob" />
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.timeline {
  --live-calm: var(--c-chart-6);
}
.play {
  width: 40px;
  height: 40px;
  background: var(--c-text);
  color: var(--c-surface);
  box-shadow: 0 6px 16px -6px color-mix(in srgb, var(--c-text) 55%, transparent);
}
.play:hover {
  background: color-mix(in srgb, var(--c-text) 86%, var(--c-primary));
}
.is-compact .play {
  width: 36px;
  height: 36px;
}

.speeds {
  display: inline-flex;
  gap: 2px;
  border-radius: 9px;
  background: var(--c-surface-2);
  padding: 2px;
}
.speed {
  height: 26px;
  border-radius: 7px;
  padding: 0 9px;
  font-size: 12px;
  font-weight: 600;
  color: var(--c-muted);
  transition:
    background-color var(--dur-press) var(--ease-standard),
    color var(--dur-press) var(--ease-standard);
}
.speed:hover {
  color: var(--c-text);
}
.speed.is-on {
  background: var(--c-surface);
  color: var(--c-text);
  box-shadow: var(--sh-xs);
}
.legend-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
}

.hour {
  position: absolute;
  top: 0;
  translate: -50% 0;
  font-size: 11px;
  line-height: 14px;
  color: var(--c-subtle);
  white-space: nowrap;
}

.track {
  position: relative;
  height: 58px;
  border-radius: 10px;
  background: color-mix(in srgb, var(--c-text) 3.5%, var(--c-surface));
  box-shadow: inset 0 0 0 1px var(--c-border);
  cursor: pointer;
  touch-action: none;
  user-select: none;
}
.track:focus-visible {
  outline: 2px solid var(--c-ring);
  outline-offset: 2px;
}
.is-compact .track {
  height: 36px;
  border-radius: 8px;
}
.grid-lines span {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 1px;
  background: color-mix(in srgb, var(--c-text) 6%, transparent);
}
.bars {
  position: absolute;
  inset: 6px 0 14px;
}
.is-compact .bars {
  inset: 5px 0 5px;
}
.bar {
  position: absolute;
  bottom: 0;
  border-radius: 2px 2px 1px 1px;
  min-width: 2px;
  transform: scaleX(0.72);
  transition: opacity 200ms var(--ease-standard);
}
.bar.is-after {
  opacity: 0.28;
}
.marks {
  position: absolute;
  inset: auto 0 4px;
  height: 6px;
}
.mark {
  position: absolute;
  top: 0;
  width: 2px;
  height: 6px;
  border-radius: 1px;
  translate: -50% 0;
  opacity: 0.85;
}
.mark-arrival {
  background: var(--c-success);
  opacity: 0.55;
}
.mark-late {
  background: var(--c-warning);
}
.mark-overdue,
.mark-reading {
  background: var(--c-danger);
}
.future {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  border-radius: 0 10px 10px 0;
  background: repeating-linear-gradient(-45deg, color-mix(in srgb, var(--c-text) 3.5%, transparent) 0 1.5px, transparent 1.5px 7px);
  cursor: not-allowed;
}
.now-line {
  position: absolute;
  top: -4px;
  bottom: -4px;
  width: 2px;
  translate: -50% 0;
  border-radius: 2px;
  background: color-mix(in srgb, var(--c-danger) 70%, transparent);
}
.now-label {
  position: absolute;
  bottom: calc(100% + 1px);
  left: 50%;
  translate: -50% 0;
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--c-danger);
  white-space: nowrap;
}

.head {
  position: absolute;
  top: -6px;
  bottom: -6px;
  width: 2px;
  translate: -50% 0;
  border-radius: 2px;
  background: var(--c-text);
  pointer-events: none;
}
.is-live .head {
  background: var(--c-danger);
}
.knob {
  position: absolute;
  bottom: -5px;
  left: 50%;
  width: 14px;
  height: 14px;
  translate: -50% 0;
  border-radius: 999px;
  background: var(--c-text);
  box-shadow:
    0 0 0 3px var(--c-surface),
    0 2px 6px rgb(0 0 0 / 0.25);
}
.is-compact .head {
  top: -3px;
  bottom: -3px;
}
.is-compact .knob {
  bottom: auto;
  top: 50%;
  translate: -50% -50%;
}
.is-live .knob {
  background: var(--c-danger);
  animation: breathe 2s var(--ease-standard) infinite;
  color: var(--c-danger);
}
.bubble {
  position: absolute;
  bottom: calc(100% + 4px);
  left: 0;
  border-radius: 6px;
  background: var(--c-text);
  padding: 2px 6px;
  font-size: 11px;
  font-weight: 650;
  line-height: 14px;
  color: var(--c-surface);
  white-space: nowrap;
}
.is-live .bubble {
  background: var(--c-danger);
  color: #fff;
}
</style>
