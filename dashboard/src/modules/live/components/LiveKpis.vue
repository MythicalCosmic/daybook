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

const props = withDefaults(defineProps<{ totals: Totals; prepared: Prepared; live: boolean; instant?: boolean }>(), { instant: false });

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
const RADIUS = 17;
const CIRCUMFERENCE = 2 * Math.PI * RADIUS;
</script>

<template>
  <div class="kpis no-scrollbar" role="list">
    <div v-if="prepared.attendance" class="kpi" role="listitem">
      <div class="kpi-head">
        <span class="kpi-icon tone-success"><Users :size="15" aria-hidden="true" /></span>
        <span class="kpi-label">{{ live ? t("live.kpi.present") : t("live.kpi.presentAt") }}</span>
      </div>
      <p class="kpi-value">
        {{ present }}<span class="kpi-of">/{{ totals.expected }}</span>
      </p>
      <p class="kpi-hint">
        {{ totals.missing ? t("live.kpi.missingHint", { n: totals.missing }) : t("live.kpi.presentHint", { n: totals.expected }) }}
      </p>
    </div>

    <div v-if="prepared.attendance" :class="['kpi', totals.late && 'is-warn']" role="listitem">
      <div class="kpi-head">
        <span class="kpi-icon tone-warning"><Clock3 :size="15" aria-hidden="true" /></span>
        <span class="kpi-label">{{ t("live.kpi.late") }}</span>
      </div>
      <p class="kpi-value">{{ late }}</p>
      <p class="kpi-hint">{{ totals.late ? t("live.kpi.lateHint") : t("live.kpi.lateNone") }}</p>
    </div>

    <div v-if="prepared.tasks" class="kpi" role="listitem">
      <div class="kpi-head">
        <span class="kpi-icon tone-info"><ListChecks :size="15" aria-hidden="true" /></span>
        <span class="kpi-label">{{ t("live.kpi.tasks") }}</span>
      </div>
      <div class="flex items-center justify-between gap-2">
        <p class="kpi-value">
          {{ done }}<span class="kpi-of">/{{ totals.tasks.total }}</span>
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
      <p class="kpi-hint">
        {{ !totals.tasks.total ? t("live.kpi.tasksNone") : totals.tasks.done === totals.tasks.total ? t("live.kpi.tasksAll") : t("live.kpi.tasksHint", { n: totals.tasks.open + totals.tasks.overdue }) }}
      </p>
    </div>

    <div v-if="prepared.tasks" :class="['kpi', totals.tasks.overdue && 'is-bad']" role="listitem">
      <div class="kpi-head">
        <span class="kpi-icon tone-danger"><AlertTriangle :size="15" aria-hidden="true" /></span>
        <span class="kpi-label">{{ t("live.kpi.overdue") }}</span>
      </div>
      <p class="kpi-value">{{ overdue }}</p>
      <p class="kpi-hint">{{ totals.tasks.overdue ? t("live.kpi.overdueHint") : t("live.kpi.overdueNone") }}</p>
    </div>

    <div v-if="prepared.readings" :class="['kpi', totals.readingsBad && 'is-bad']" role="listitem">
      <div class="kpi-head">
        <span class="kpi-icon tone-info"><Thermometer :size="15" aria-hidden="true" /></span>
        <span class="kpi-label">{{ t("live.kpi.storage") }}</span>
      </div>
      <p v-if="totals.readingsBad" class="kpi-value text-danger">
        <AlertTriangle :size="22" class="-mt-1 mr-1 inline" aria-hidden="true" />{{ totals.readingsBad }}
      </p>
      <p v-else-if="totals.readingsTaken" class="kpi-value kpi-word text-success">
        <BadgeCheck :size="24" class="-mt-1 mr-1 inline" aria-hidden="true" />{{ t("live.kpi.storageOk") }}
      </p>
      <p v-else class="kpi-value kpi-word text-subtle">—</p>
      <p class="kpi-hint">
        {{
          totals.readingsBad
            ? t("live.kpi.storageBad", { n: totals.readingsBad })
            : totals.readingsTaken
              ? t("live.kpi.storageHint", { n: totals.readingsTaken, total: totals.readingsTotal })
              : t("live.kpi.storageNone")
        }}
      </p>
    </div>

    <div v-if="prepared.sales" class="kpi" role="listitem">
      <div class="kpi-head">
        <span class="kpi-icon tone-primary"><ReceiptText :size="15" aria-hidden="true" /></span>
        <span class="kpi-label">{{ t("live.kpi.sales") }}</span>
      </div>
      <p class="kpi-value kpi-money">{{ fmt.money(Math.round(sales), prepared.currency, { compact: true }) }}</p>
      <p class="kpi-hint">
        <CircleCheckBig :size="12" class="mr-1 inline text-subtle" aria-hidden="true" />{{ t("live.kpi.salesHint", { n: totals.salesCount }) }}
      </p>
    </div>
  </div>
</template>

<style scoped>
.kpis {
  display: grid;
  grid-auto-flow: column;
  grid-auto-columns: minmax(0, 1fr);
  gap: 12px;
}
.kpi {
  position: relative;
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 6px;
  overflow: hidden;
  border: 1px solid var(--c-border);
  border-radius: 14px;
  background: var(--c-surface);
  padding: 14px 16px 13px;
  box-shadow: var(--sh-xs);
}
.kpi::before {
  content: "";
  position: absolute;
  inset: 0 0 auto;
  height: 2px;
  background: transparent;
  transition: background-color 300ms var(--ease-out);
}
.kpi.is-warn::before {
  background: var(--c-warning);
}
.kpi.is-bad::before {
  background: var(--c-danger);
}
.kpi.is-bad .kpi-value {
  color: var(--c-danger);
}
.kpi-head {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.kpi-icon {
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
.kpi-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--text-sm);
  font-weight: 500;
  color: var(--c-muted);
}
.kpi-value {
  font-size: 30px;
  line-height: 36px;
  font-weight: 650;
  letter-spacing: -0.025em;
  font-variant-numeric: tabular-nums;
  color: var(--c-text);
  white-space: nowrap;
}
.kpi-word {
  font-size: 22px;
}
.kpi-money {
  font-size: 24px;
}
.kpi-of {
  margin-left: 1px;
  font-size: 16px;
  font-weight: 500;
  letter-spacing: 0;
  color: var(--c-subtle);
}
.kpi-hint {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--text-xs);
  line-height: var(--text-xs--line-height);
  color: var(--c-muted);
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
  .kpis {
    grid-auto-columns: minmax(148px, 46%);
    overflow-x: auto;
    scroll-snap-type: x mandatory;
    margin-inline: -16px;
    padding-inline: 16px;
    scroll-padding-inline: 16px;
  }
  .kpi {
    scroll-snap-align: start;
    padding: 12px 14px 11px;
  }
  .kpi-value {
    font-size: 24px;
    line-height: 30px;
  }
  .kpi-word,
  .kpi-money {
    font-size: 19px;
  }
}
</style>
