<script setup lang="ts">
/**
 * "Hozir" (Now): what happened up to the moment shown, newest first: arrivals (late ones marked),
 * departures, tasks done or overdue, storage readings (out of range in red) and each branch's first
 * sale. A coloured icon and a label say what each line is; new lines slide in from the top with a
 * brief highlight. Filtered to one branch when a room was clicked.
 */
import { AlarmClockOff, CircleCheckBig, Clock3, LogIn, LogOut, Radio, ShoppingBag, Thermometer, ThermometerSun, X } from "@lucide/vue";
import { computed, type Component } from "vue";
import { useI18n } from "vue-i18n";

import { useFormat } from "@/lib/useFormat";

import { clockAt, type LiveEvent, type Prepared } from "../engine";

const props = withDefaults(
  defineProps<{
    events: LiveEvent[];
    prepared: Prepared;
    /** Events up to the moment (for "show more"). */
    total: number;
    live: boolean;
    branch?: number | null;
    animate?: boolean;
  }>(),
  { branch: null, animate: true },
);
const emit = defineEmits<{ more: []; clear: [] }>();

const { t } = useI18n();
const fmt = useFormat();

const branchName = (id: number | null) => (id === null ? "" : (props.prepared.branches.find((b) => b.id === id)?.name ?? ""));
const short = (id: number | null) => (id === null ? "" : (props.prepared.people.get(id)?.short ?? ""));
const filterName = computed(() => branchName(props.branch));

interface Line {
  key: string;
  icon: Component;
  tone: "success" | "warning" | "danger" | "info" | "neutral" | "primary";
  text: string;
  meta: string;
  time: string;
  kind: string;
}

function source(value: string | null): string {
  if (!value) return "";
  return ["face", "app", "bot", "manual", "system"].includes(value) ? t(`live.source.${value}`) : value;
}

function reading(event: LiveEvent): string {
  const value = event.reading!.value;
  const unit = event.point!.unit;
  const number = fmt.number(value, 1);
  return unit === "°C" || unit === "°" ? `${number}°` : `${number} ${unit}`;
}

function line(event: LiveEvent): Line {
  const where = branchName(event.branch);
  const meta = (...parts: Array<string | false | null | undefined>) => parts.filter(Boolean).join(" · ");
  const base = { key: event.key, time: clockAt(event.at, props.prepared.offset), kind: event.kind };
  switch (event.kind) {
    case "arrived":
      return { ...base, icon: LogIn, tone: "success", text: t("live.event.arrived", { name: short(event.person) }), meta: meta(where, source(event.stay!.source)) };
    case "late":
      return {
        ...base,
        icon: Clock3,
        tone: "warning",
        text: t("live.event.late", { name: short(event.person) }),
        meta: meta(where, source(event.stay!.source), t("live.event.lateBy", { n: event.stay!.late_min })),
      };
    case "left":
      return {
        ...base,
        icon: LogOut,
        tone: "neutral",
        text: t("live.event.left", { name: short(event.person) }),
        meta: meta(where, event.stay!.status === "auto_closed" && t("live.event.auto")),
      };
    case "task_done": {
      const task = event.task!;
      const late = !!task.due && !!task.done && Date.parse(task.done) > Date.parse(task.due);
      return { ...base, icon: CircleCheckBig, tone: "success", text: t("live.event.taskDone", { title: task.title }), meta: meta(where, short(event.person), late && t("live.event.doneLate")) };
    }
    case "task_overdue":
      return { ...base, icon: AlarmClockOff, tone: "danger", text: t("live.event.taskOverdue", { title: event.task!.title }), meta: meta(where, short(event.person)) };
    case "reading":
      return event.bad
        ? { ...base, icon: ThermometerSun, tone: "danger", text: t("live.event.readingBad", { point: event.point!.name, value: reading(event) }), meta: meta(where, short(event.person)) }
        : { ...base, icon: Thermometer, tone: "info", text: t("live.event.reading", { point: event.point!.name, value: reading(event) }), meta: meta(where, short(event.person)) };
    case "first_sale":
    default:
      return {
        ...base,
        icon: ShoppingBag,
        tone: "primary",
        text: t("live.event.firstSale"),
        meta: meta(where, event.sale ? fmt.money(event.sale.amount, props.prepared.currency, { compact: true }) : ""),
      };
  }
}

const lines = computed(() => props.events.map(line));
</script>

<template>
  <section class="feed flex min-h-0 flex-col" :aria-label="live ? t('live.feed.title') : t('live.feed.titleReplay')">
    <header class="flex items-center gap-2 px-4 pb-2 pt-4">
      <Radio v-if="live" :size="15" class="text-danger" aria-hidden="true" />
      <h2 class="text-sm font-semibold text-fg">{{ live ? t("live.feed.title") : t("live.feed.titleReplay") }}</h2>
      <span class="num rounded-full bg-surface-2 px-1.5 text-xs font-semibold text-muted">{{ total }}</span>
      <span class="flex-1" />
      <button v-if="branch !== null" type="button" class="filter-chip" :aria-label="t('live.feed.clear')" @click="emit('clear')">
        <span class="max-w-[140px] truncate">{{ t("live.feed.only", { branch: filterName }) }}</span>
        <X :size="12" aria-hidden="true" />
      </button>
    </header>

    <div v-if="!lines.length" class="flex flex-1 flex-col items-center justify-center gap-2 px-6 py-10 text-center">
      <span class="grid size-10 place-items-center rounded-full bg-surface-2 text-subtle"><Radio :size="18" aria-hidden="true" /></span>
      <p class="text-sm font-medium text-fg">{{ t("live.feed.empty") }}</p>
      <p class="max-w-[240px] text-xs text-muted">{{ t("live.feed.emptyHint") }}</p>
    </div>

    <TransitionGroup v-else tag="ol" :name="animate ? 'feed' : 'instant'" class="feed-list relative flex min-h-0 flex-1 flex-col overflow-y-auto px-2 pb-2" :aria-live="live ? 'polite' : 'off'">
      <li v-for="item in lines" :key="item.key" :class="['feed-item', `tone-${item.tone}`]">
        <span class="feed-icon" aria-hidden="true"><component :is="item.icon" :size="14" /></span>
        <div class="min-w-0 flex-1">
          <p class="feed-text text-sm leading-[18px] text-fg">{{ item.text }}</p>
          <p v-if="item.meta" class="mt-0.5 truncate text-xs text-muted">{{ item.meta }}</p>
        </div>
        <time class="num shrink-0 pt-px text-xs text-subtle">{{ item.time }}</time>
      </li>
      <li v-if="total > lines.length" key="more" class="px-2 pt-1">
        <button type="button" class="more-button" @click="emit('more')">{{ t("live.feed.more") }}</button>
      </li>
    </TransitionGroup>
  </section>
</template>

<style scoped>
.feed-item {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  border-radius: 10px;
  padding: 8px 8px;
}
.feed-item + .feed-item {
  margin-top: 1px;
}
.feed-icon {
  display: grid;
  width: 26px;
  height: 26px;
  flex-shrink: 0;
  place-items: center;
  border-radius: 999px;
}
.feed-text {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  overflow: hidden;
  overflow-wrap: anywhere;
}
.tone-success .feed-icon {
  background: var(--c-success-soft);
  color: var(--c-success);
}
.tone-warning .feed-icon {
  background: var(--c-warning-soft);
  color: var(--c-warning);
}
.tone-danger .feed-icon {
  background: var(--c-danger-soft);
  color: var(--c-danger);
}
.tone-danger .feed-text {
  color: var(--c-danger);
  font-weight: 500;
}
.tone-info .feed-icon {
  background: var(--c-info-soft);
  color: var(--c-info);
}
.tone-neutral .feed-icon {
  background: var(--c-surface-2);
  color: var(--c-muted);
}
.tone-primary .feed-icon {
  background: var(--c-accent-soft);
  color: var(--c-accent-fg);
}
.filter-chip {
  display: inline-flex;
  height: 24px;
  align-items: center;
  gap: 4px;
  border-radius: 999px;
  background: var(--c-accent-soft);
  padding: 0 8px;
  font-size: 12px;
  font-weight: 500;
  color: var(--c-accent-fg);
}
.more-button {
  width: 100%;
  border-radius: 8px;
  padding: 8px;
  font-size: 13px;
  font-weight: 500;
  color: var(--c-muted);
  transition: background-color var(--dur-press) var(--ease-standard);
}
.more-button:hover {
  background: var(--c-highlight);
  color: var(--c-text);
}

/* New lines slide in from the top and glow for a moment. */
.feed-enter-active {
  transition:
    opacity 320ms var(--ease-out),
    transform 320ms var(--ease-out);
  animation: feed-glow 1.6s var(--ease-standard);
}
.feed-enter-from {
  opacity: 0;
  transform: translateY(-10px);
}
.feed-move {
  transition: transform 320ms var(--ease-out);
}
.feed-leave-active {
  display: none;
}
@keyframes feed-glow {
  0%,
  30% {
    background-color: color-mix(in srgb, var(--c-primary) 10%, transparent);
  }
  100% {
    background-color: transparent;
  }
}
@media (prefers-reduced-motion: reduce) {
  .feed-enter-active,
  .feed-move {
    transition: opacity 80ms linear !important;
    transform: none !important;
    animation: none !important;
  }
}
</style>
