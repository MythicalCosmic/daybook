<script setup lang="ts">
/**
 * The big numbers of the moment shown: who is at work, who came late, tasks done (with a ring),
 * overdue tasks, storage readings and today's sales (only when the sales section is there). Numbers
 * glide to their new values (useTween); while scrubbing they follow the playhead at once. On a phone
 * the strip is a row of chips that scrolls sideways.
 */
import { AlertTriangle, BadgeCheck, CircleCheckBig, Clock3, ListChecks, ReceiptText, Thermometer, Users } from "@lucide/vue";
import { computed } from "vue";
import { useI18n } from "vue-i18n";

import { useFormat } from "@/lib/useFormat";
import { useTween } from "@/lib/useTween";

import type { Prepared, Totals } from "../engine";

const props = withDefaults(
  defineProps<{
    totals: Totals;
    prepared: Prepared;
    live: boolean;
    instant?: boolean;
    /** Who was in through the day (engine.presenceCurve) and the moment shown. */
    curve?: Array<{ at: number; present: number }>;
    t?: number;
  }>(),
  { instant: false, curve: () => [], t: 0 },
);

const { t } = useI18n();
const fmt = useFormat();

function tweened(source: () => number) {
  const tween = useTween(source, 450);
  return computed(() => (props.instant ? source() : Math.round(tween.value.value ?? source())));
}
const present = tweened(() => props.totals.present);
const late = tweened(() => props.totals.late);
const done = tweened(() => props.totals.tasks.done);
const overdue = tweened(() => props.totals.tasks.overdue);
const salesTween = useTween(() => props.totals.salesSum, 600);
const sales = computed(() => (props.instant ? props.totals.salesSum : (salesTween.value.value ?? props.totals.salesSum)));

const ring = computed(() => {
  const total = props.totals.tasks.total;
  return total ? props.totals.tasks.done / total : 0;
});
/** The day's "at work" curve: drawn up to what has happened, solid up to the moment shown. */
const presence = computed(() => {
  const points = props.curve.filter((point) => point.at <= props.prepared.last);
  // One or two people through the night draw a line that says nothing.
  if (points.length < 2 || Math.max(...points.map((point) => point.present)) < 3) return null;
  const w = 64;
  const h = 30;
  const max = Math.max(1, ...points.map((point) => point.present));
  const span = Math.max(1, props.prepared.end - props.prepared.start);
  const xy = points.map((point) => [((point.at - props.prepared.start) / span) * w, h - 1 - (point.present / max) * (h - 4)] as const);
  const path = (list: ReadonlyArray<readonly [number, number]>) => list.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`).join(" ");
  const cut = Math.max(1, points.findIndex((point) => point.at > props.t));
  const past = cut > 0 ? xy.slice(0, cut) : xy;
  const last = past.at(-1)!;
  return {
    w,
    h,
    all: path(xy),
    past: path(past),
    area: `${path(past)} L${last[0].toFixed(1)} ${h} L${past[0]![0].toFixed(1)} ${h} Z`,
    dot: last,
  };
});

const RADIUS = 17;
const CIRCUMFERENCE = 2 * Math.PI * RADIUS;
</script>

<template>
  <div class="tiles no-scrollbar" role="list">
    <div v-if="prepared.attendance" class="tile" role="listitem">
      <div class="tile-head">
        <span class="tile-icon tone-success"><Users :size="15" aria-hidden="true" /></span>
        <span class="tile-label">{{ live ? t("live.kpi.present") : t("live.kpi.presentAt") }}</span>
      </div>
      <div class="flex items-center justify-between gap-2">
        <p class="tile-value">
          {{ present }}<span class="tile-of">/{{ totals.expected }}</span>
        </p>
        <svg v-if="presence" class="presence shrink-0" :viewBox="`0 0 ${presence.w} ${presence.h}`" :width="presence.w" :height="presence.h" aria-hidden="true">
          <path :d="presence.all" class="presence-all" />
          <path :d="presence.area" class="presence-area" />
          <path :d="presence.past" class="presence-line" />
          <circle :cx="presence.dot[0]" :cy="presence.dot[1]" r="2.5" class="presence-dot" />
        </svg>
      </div>
      <p class="tile-hint">
        {{ totals.missing ? t("live.kpi.missingHint", { n: totals.missing }) : t("live.kpi.presentHint", { n: totals.expected }) }}
      </p>
    </div>

    <div v-if="prepared.attendance" :class="['tile', totals.late && 'is-warn']" role="listitem">
      <div class="tile-head">
        <span class="tile-icon tone-warning"><Clock3 :size="15" aria-hidden="true" /></span>
        <span class="tile-label">{{ t("live.kpi.late") }}</span>
      </div>
      <p class="tile-value">{{ late }}</p>
      <p class="tile-hint">{{ totals.late ? t("live.kpi.lateHint") : t("live.kpi.lateNone") }}</p>
    </div>

    <div v-if="prepared.tasks" class="tile" role="listitem">
      <div class="tile-head">
        <span class="tile-icon tone-info"><ListChecks :size="15" aria-hidden="true" /></span>
        <span class="tile-label">{{ t("live.kpi.tasks") }}</span>
      </div>
      <div class="flex items-center justify-between gap-2">
        <p class="tile-value">
          {{ done }}<span class="tile-of">/{{ totals.tasks.total }}</span>
        </p>
        <svg class="task-ring shrink-0" viewBox="0 0 40 40" width="40" height="40" aria-hidden="true">
          <circle cx="20" cy="20" :r="RADIUS" class="ring-track" />
          <circle
            cx="20"
            cy="20"
            :r="RADIUS"
            class="ring-value"
            :stroke-dasharray="CIRCUMFERENCE"
            :stroke-dashoffset="CIRCUMFERENCE * (1 - ring)"
            transform="rotate(-90 20 20)"
          />
        </svg>
      </div>
      <p class="tile-hint">
        {{ !totals.tasks.total ? t("live.kpi.tasksNone") : totals.tasks.done === totals.tasks.total ? t("live.kpi.tasksAll") : t("live.kpi.tasksHint", { n: totals.tasks.open + totals.tasks.overdue }) }}
      </p>
    </div>

    <div v-if="prepared.tasks" :class="['tile', totals.tasks.overdue && 'is-bad']" role="listitem">
      <div class="tile-head">
        <span class="tile-icon tone-danger"><AlertTriangle :size="15" aria-hidden="true" /></span>
        <span class="tile-label">{{ t("live.kpi.overdue") }}</span>
      </div>
      <p class="tile-value">{{ overdue }}</p>
      <p class="tile-hint">{{ totals.tasks.overdue ? t("live.kpi.overdueHint") : t("live.kpi.overdueNone") }}</p>
    </div>

    <div v-if="prepared.readings" :class="['tile', totals.readingsBad && 'is-bad']" role="listitem">
      <div class="tile-head">
        <span class="tile-icon tone-info"><Thermometer :size="15" aria-hidden="true" /></span>
        <span class="tile-label">{{ t("live.kpi.storage") }}</span>
      </div>
      <p v-if="totals.readingsBad" class="tile-value text-danger">
        <AlertTriangle :size="22" class="-mt-1 mr-1 inline" aria-hidden="true" />{{ totals.readingsBad }}
      </p>
      <p v-else-if="totals.readingsTaken" class="tile-value tile-word text-success">
        <BadgeCheck :size="24" class="-mt-1 mr-1 inline" aria-hidden="true" />{{ t("live.kpi.storageOk") }}
      </p>
      <p v-else class="tile-value tile-word text-subtle">—</p>
      <p class="tile-hint">
        {{
          totals.readingsBad
            ? t("live.kpi.storageBad", { n: totals.readingsBad })
            : totals.readingsTaken
              ? t("live.kpi.storageHint", { n: totals.readingsTaken, total: totals.readingsTotal })
              : t("live.kpi.storageNone")
        }}
      </p>
    </div>

    <div v-if="prepared.sales" class="tile" role="listitem">
      <div class="tile-head">
        <span class="tile-icon tone-primary"><ReceiptText :size="15" aria-hidden="true" /></span>
        <span class="tile-label">{{ t("live.kpi.sales") }}</span>
      </div>
      <p class="tile-value tile-money">{{ fmt.money(Math.round(sales), prepared.currency, { compact: true }) }}</p>
      <p class="tile-hint">
        <CircleCheckBig :size="12" class="mr-1 inline text-subtle" aria-hidden="true" />{{ t("live.kpi.salesHint", { n: totals.salesCount }) }}
      </p>
    </div>
  </div>
</template>

<style scoped>
.tiles {
  display: grid;
  grid-auto-flow: column;
  grid-auto-columns: minmax(0, 1fr);
  gap: 12px;
}
.tile {
  container-type: inline-size;
  position: relative;
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 6px;
  overflow: hidden;
  border: 1px solid var(--c-border);
  border-radius: 14px;
  background: var(--c-surface);
  padding: 12px 16px 11px;
  box-shadow: var(--sh-xs);
}
.tile::before {
  content: "";
  position: absolute;
  inset: 0 0 auto;
  height: 2px;
  background: transparent;
  transition: background-color 300ms var(--ease-out);
}
.tile.is-warn::before {
  background: var(--c-warning);
}
.tile.is-bad::before {
  background: var(--c-danger);
}
.tile.is-bad .tile-value {
  color: var(--c-danger);
}
.tile-head {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.tile-icon {
  display: grid;
  width: 24px;
  height: 24px;
  flex-shrink: 0;
  place-items: center;
  border-radius: 7px;
}
.tone-success {
  background: var(--c-success-soft);
  color: var(--c-success);
}
.tone-warning {
  background: var(--c-warning-soft);
  color: var(--c-warning);
}
.tone-danger {
  background: var(--c-danger-soft);
  color: var(--c-danger);
}
.tone-info {
  background: var(--c-info-soft);
  color: var(--c-info);
}
.tone-primary {
  background: var(--c-accent-soft);
  color: var(--c-accent-fg);
}
.tile-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--text-sm);
  font-weight: 500;
  color: var(--c-muted);
}
.tile-value {
  font-size: 30px;
  line-height: 36px;
  font-weight: 650;
  letter-spacing: -0.025em;
  font-variant-numeric: tabular-nums;
  color: var(--c-text);
  white-space: nowrap;
}
.tile-word {
  font-size: 22px;
}
.tile-money {
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: min(24px, 12.5cqi);
}
.tile-of {
  margin-left: 1px;
  font-size: 16px;
  font-weight: 500;
  letter-spacing: 0;
  color: var(--c-subtle);
}
.tile-hint {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--text-xs);
  line-height: var(--text-xs--line-height);
  color: var(--c-muted);
}
.presence-all {
  fill: none;
  stroke: color-mix(in srgb, var(--c-text) 14%, transparent);
  stroke-width: 1.25;
  stroke-dasharray: 2 2;
}
.presence-area {
  fill: color-mix(in srgb, var(--c-success) 16%, transparent);
}
.presence-line {
  fill: none;
  stroke: var(--c-success);
  stroke-width: 1.75;
  stroke-linejoin: round;
  stroke-linecap: round;
}
.presence-dot {
  fill: var(--c-success);
  stroke: var(--c-surface);
  stroke-width: 1.5;
}
@container (max-width: 8.5rem) {
  .presence {
    display: none;
  }
}
.ring-track {
  fill: none;
  stroke: var(--c-surface-3);
  stroke-width: 5;
}
.ring-value {
  fill: none;
  stroke: var(--c-success);
  stroke-width: 5;
  stroke-linecap: round;
  transition: stroke-dashoffset 450ms var(--ease-out);
}

/* Phones: chips that scroll sideways. */
@media (max-width: 767.98px) {
  .tiles {
    gap: 8px;
    grid-auto-columns: minmax(136px, 40%);
    overflow-x: auto;
    scroll-snap-type: x mandatory;
    margin-inline: -16px;
    padding-inline: 16px;
    scroll-padding-inline: 16px;
  }
  .tile {
    scroll-snap-align: start;
    gap: 4px;
    border-radius: 12px;
    padding: 10px 12px 9px;
  }
  .tile-icon {
    width: 20px;
    height: 20px;
    border-radius: 6px;
  }
  .tile-label {
    font-size: 12px;
  }
  .tile-value {
    font-size: 22px;
    line-height: 28px;
  }
  .tile-word {
    font-size: 17px;
  }
  .tile-money {
    font-size: min(18px, 13cqi);
  }
  .task-ring {
    width: 30px;
    height: 30px;
  }
}
</style>
