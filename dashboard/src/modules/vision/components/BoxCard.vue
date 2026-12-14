<script setup lang="ts">
/**
 * A Ko‘z box (docs/KOZ.md §6.8, §14): online or not and since when, how long it has run and how
 * often it restarted, why it last stopped in words (the PC slept, Ko‘z froze, a power cut…), its
 * last interruptions with their times, and the PC it runs on (processor, memory, what the detection
 * runs on, the models, the cameras it analyses and the streams it decodes). An offline box says
 * calmly what to check on that PC. A box older than 0.4 reports none of this: the card shows what
 * there is. The menu gives a new pairing code (which revokes the old key) or removes the box (its
 * cameras stay, offline, with their history).
 */
import {
  AppWindow,
  CircleHelp,
  CircleStop,
  Cpu,
  Ellipsis,
  KeyRound,
  Moon,
  OctagonAlert,
  Power,
  RotateCcw,
  Snowflake,
  Trash2,
  WifiOff,
} from "@lucide/vue";
import { computed, ref, type Component } from "vue";
import { useI18n } from "vue-i18n";

import DropdownMenu from "@/components/DropdownMenu.vue";
import IconButton from "@/components/IconButton.vue";
import type { MenuEntry } from "@/components/menuTypes";
import StatusPill from "@/components/StatusPill.vue";
import { useFormat } from "@/lib/useFormat";
import { useNow } from "@/lib/useNow";

import { formatSpan } from "../lib/format";
import { WHY_TONE, adapterName, cpuName, gapLength, gigabytes, modelName, runningFor, silentSince, upSince, whyOf } from "../lib/health";
import type { Agent, InterruptionWhy } from "../types";

const props = defineProps<{ agent: Agent }>();
const emit = defineEmits<{ repair: [agent: Agent]; remove: [agent: Agent] }>();

const { t } = useI18n();
const fmt = useFormat();
const now = useNow();

const WHY_ICON: Record<InterruptionWhy, Component> = {
  crash: OctagonAlert,
  hang: Snowflake,
  closed: AppWindow,
  shutdown: Power,
  restarted: RotateCcw,
  stopped: CircleStop,
  unknown: CircleHelp,
  paused: Moon,
  offline: WifiOff,
};
/** The interruptions shown before "Show all". */
const FEW = 3;

const menu = computed<MenuEntry[]>(() => [
  { label: t("vision.boxes.newCode"), icon: KeyRound, onSelect: () => emit("repair", props.agent) },
  { type: "separator" },
  { label: t("vision.boxes.remove"), icon: Trash2, danger: true, onSelect: () => emit("remove", props.agent) },
]);

const health = computed(() => props.agent.health ?? null);
const state = computed<"waiting" | "online" | "offline">(() => (!props.agent.paired ? "waiting" : props.agent.online ? "online" : "offline"));
const nowMs = computed(() => now.value);

/** The company's day of an instant, to tell today from other days. */
const dayOf = (at: number | string | Date) => fmt.instant(new Date(at), "date");
/** When an instant is today, its time; else its day and time. */
function when(at: number | string): string {
  const date = new Date(at);
  return fmt.instant(date, dayOf(date) === dayOf(nowMs.value) ? "time" : "short");
}

const silent = computed(() => silentSince(props.agent));
const statusText = computed(() => {
  if (state.value === "waiting") return t("vision.boxes.waiting");
  if (state.value === "online") return t("vision.boxes.online");
  return silent.value !== null ? t("vision.health.offlineSince", { time: when(silent.value) }) : t("vision.boxes.offline");
});

// ─── The facts ──────────────────────────────────────────────────────────────

const running = computed(() => runningFor(props.agent, nowMs.value));
const started = computed(() => upSince(health.value));
const facts = computed(() => {
  const h = health.value;
  const list: Array<{ key: string; label: string; value: string; hint?: string; tone?: "warn" }> = [];
  if (running.value !== null && state.value === "online") {
    list.push({ key: "running", label: t("vision.health.running"), value: formatSpan(running.value, fmt.lang.value), hint: started.value !== null ? t("vision.health.since", { time: when(started.value) }) : undefined });
  }
  if (props.agent.version) list.push({ key: "version", label: t("vision.health.version"), value: props.agent.version });
  if (typeof h?.restarts === "number") {
    list.push({ key: "restarts", label: t("vision.health.restarts"), value: fmt.number(h.restarts), hint: t("vision.health.restartsHint"), tone: h.restarts > 2 ? "warn" : undefined });
  }
  const cameras = h?.cameras ?? props.agent.cameras;
  if (typeof h?.analysed === "number") list.push({ key: "cameras", label: t("vision.health.cameras"), value: t("vision.health.camerasValue", { analysed: fmt.number(h.analysed), cameras: fmt.number(cameras) }), hint: t("vision.health.camerasHint") });
  else list.push({ key: "cameras", label: t("vision.health.cameras"), value: fmt.number(cameras) });
  return list;
});

// ─── Why it stopped ─────────────────────────────────────────────────────────

const lastStop = computed(() => {
  const exit = health.value?.last_exit;
  if (!exit) return null;
  const why = whyOf(exit.why);
  return { why, icon: WHY_ICON[why], tone: WHY_TONE[why], text: t(`vision.health.why.${why}`), detail: exit.detail || null, at: when(exit.at) };
});

const showAll = ref(false);
const gaps = computed(() =>
  (props.agent.interruptions ?? []).map((gap, index) => {
    const why = whyOf(gap.why);
    const length = gapLength(gap, nowMs.value);
    const from = when(gap.from);
    const to = gap.to === null ? null : dayOf(gap.to) === dayOf(gap.from) ? fmt.instant(gap.to, "time") : when(gap.to);
    return {
      key: `${gap.from}-${index}`,
      why,
      icon: WHY_ICON[why],
      tone: WHY_TONE[why],
      text: t(`vision.health.why.${why}`),
      detail: gap.detail || null,
      span: to === null ? t("vision.health.ongoing", { from }) : from === to ? from : `${from} – ${to}`,
      length: length !== null && length >= 1 ? formatSpan(length, fmt.lang.value) : null,
      open: gap.to === null,
    };
  }),
);
const shownGaps = computed(() => (showAll.value ? gaps.value : gaps.value.slice(0, FEW)));

// ─── The PC ─────────────────────────────────────────────────────────────────

const pc = computed(() => {
  const h = health.value;
  if (!h) return [];
  const rows: Array<{ key: string; label: string; value: string; sub?: string; tone?: "warn" }> = [];
  const cpu = cpuName(h.cpu_name);
  if (cpu) rows.push({ key: "cpu", label: t("vision.health.cpu"), value: cpu, sub: typeof h.threads === "number" ? t("vision.health.threads", { n: h.threads }) : undefined });
  const free = gigabytes(h.ram_free_mb);
  const total = gigabytes(h.ram_total_mb);
  if (free !== null && total !== null) {
    rows.push({
      key: "memory",
      label: t("vision.health.memory"),
      value: t("vision.health.memoryValue", { free: fmt.number(free, 1), total: fmt.number(total, 1) }),
      tone: free / Math.max(0.1, total) < 0.1 ? "warn" : undefined,
    });
  }
  if (h.engine) {
    const adapter = adapterName(h.adapter);
    rows.push({ key: "engine", label: t("vision.health.engine"), value: t(`vision.health.engine.${h.engine === "cuda" || h.engine === "dml" ? h.engine : "cpu"}`), sub: adapter ?? undefined });
  }
  const model = modelName(h.model);
  const precise = modelName(h.precise);
  if (model) rows.push({ key: "models", label: t("vision.health.models"), value: precise && precise !== model ? t("vision.health.modelsValue", { model, precise }) : model });
  if (typeof h.decoding === "number") rows.push({ key: "streams", label: t("vision.health.streams"), value: t("vision.health.streamsValue", { n: fmt.number(h.decoding) }) });
  const system = [h.os, h.background ? t("vision.health.background") : null].filter(Boolean).join(" · ");
  if (system || h.awake === false) {
    rows.push({ key: "system", label: t("vision.health.system"), value: system || "—", sub: h.awake === false ? t("vision.health.notAwake") : undefined, tone: h.awake === false ? "warn" : undefined });
  }
  return rows;
});
const reported = computed(() => (health.value?.at ? fmt.relative(health.value.at, nowMs.value) : null));
const host = computed(() => [props.agent.branch.name, props.agent.host?.hostname].filter(Boolean).join(" · "));
</script>

<template>
  <article class="ui-card koz-box flex min-w-0 flex-col overflow-hidden @container" :data-agent="agent.id" :data-state="state">
    <header class="flex items-start gap-3 p-4 pb-3">
      <span class="koz-box-icon grid size-10 shrink-0 place-items-center rounded-[11px]" :data-state="state"><Cpu :size="19" /></span>
      <div class="min-w-0 flex-1">
        <h3 class="truncate text-base font-semibold text-fg">{{ agent.name }}</h3>
        <p class="truncate text-sm text-muted">{{ host }}<template v-if="agent.host?.os"> · {{ agent.host.os }}</template></p>
      </div>
      <StatusPill :tone="state === 'online' ? 'success' : state === 'offline' ? 'danger' : 'neutral'" :live="state === 'online'" size="sm" :label="statusText" data-status />
      <DropdownMenu :items="menu">
        <template #trigger><IconButton :icon="Ellipsis" :label="t('vision.boxes.actions', { name: agent.name })" size="sm" /></template>
      </DropdownMenu>
    </header>

    <!-- Offline: what to check on that PC, calmly. -->
    <section v-if="state === 'offline'" class="koz-check mx-4 mb-3 rounded-[12px] p-3.5" data-check>
      <p class="text-sm font-semibold text-fg">{{ silent !== null ? t("vision.health.check.silent", { time: when(silent), ago: fmt.relative(new Date(silent), nowMs) }) : t("vision.health.check.title") }}</p>
      <ol class="mt-2.5 flex flex-col gap-2">
        <li v-for="(step, index) in ['awake', 'running', 'restart', 'internet']" :key="step" class="flex items-start gap-2.5 text-sm text-fg/90">
          <span class="koz-step grid size-5 shrink-0 place-items-center rounded-full text-[11px] font-bold tabular-nums">{{ index + 1 }}</span>
          <span class="min-w-0">{{ t(`vision.health.check.${step}`) }}</span>
        </li>
      </ol>
    </section>

    <template v-if="agent.paired">
      <dl class="koz-facts mx-4 grid grid-cols-2 overflow-hidden rounded-[12px] sm:flex" data-facts>
        <div v-for="fact in facts" :key="fact.key" class="koz-fact min-w-0 flex-1 px-3 py-2.5" :data-fact="fact.key" :data-tone="fact.tone">
          <dt class="truncate text-[11px] font-semibold uppercase tracking-[0.06em] text-subtle">{{ fact.label }}</dt>
          <dd class="mt-0.5 truncate text-[15px] font-semibold tabular-nums text-fg">{{ fact.value }}</dd>
          <dd v-if="fact.hint" class="truncate text-xs text-muted">{{ fact.hint }}</dd>
        </div>
      </dl>

      <div v-if="lastStop" class="mx-4 mt-3 flex items-start gap-2.5" data-last-stop>
        <span class="koz-why grid size-7 shrink-0 place-items-center rounded-[9px]" :data-tone="lastStop.tone"><component :is="lastStop.icon" :size="15" /></span>
        <p class="min-w-0 text-sm leading-snug">
          <span class="text-muted">{{ `${t("vision.health.lastStop")}: ` }}</span><span class="font-medium text-fg">{{ lastStop.text }}</span><span v-if="lastStop.detail" class="font-mono text-xs text-muted">{{ ` (${lastStop.detail})` }}</span>
          <span class="block text-xs text-muted">{{ lastStop.at }}</span>
        </p>
      </div>

      <div class="koz-box-body mt-3 grid border-t border-line">
        <section class="min-w-0 px-4 py-3" data-gaps>
          <h4 class="text-[11px] font-semibold uppercase tracking-[0.08em] text-subtle">{{ t("vision.health.interruptions") }}</h4>
          <p v-if="!gaps.length" class="mt-2 text-sm text-muted">{{ t("vision.health.noInterruptions") }}</p>
          <ul v-else class="mt-2 flex flex-col gap-2.5">
            <li v-for="gap in shownGaps" :key="gap.key" class="flex items-start gap-2.5" :data-why="gap.why">
              <span class="koz-why mt-px grid size-6 shrink-0 place-items-center rounded-[8px]" :data-tone="gap.tone" :data-open="gap.open || undefined"><component :is="gap.icon" :size="13" /></span>
              <span class="min-w-0 flex-1">
                <span class="block text-sm font-medium leading-snug text-fg">{{ gap.text }}<span v-if="gap.detail" class="font-mono text-xs font-normal text-muted">{{ ` (${gap.detail})` }}</span></span>
                <span class="block text-xs tabular-nums text-muted">{{ gap.span }}<template v-if="gap.length"> · {{ gap.length }}</template></span>
              </span>
            </li>
          </ul>
          <button v-if="gaps.length > FEW" type="button" class="mt-2 text-xs font-semibold text-accent-fg hover:underline" :aria-expanded="showAll" @click="showAll = !showAll">
            {{ showAll ? t("vision.health.showLess") : t("vision.health.showAll", { n: gaps.length }) }}
          </button>
        </section>

        <section class="min-w-0 border-line px-4 py-3" data-pc>
          <h4 class="flex items-baseline gap-2 text-[11px] font-semibold uppercase tracking-[0.08em] text-subtle">
            {{ t("vision.health.pc") }}<span v-if="reported" class="font-medium normal-case tracking-normal">· {{ reported }}</span>
          </h4>
          <p v-if="!health" class="mt-2 text-sm text-muted" data-no-health>{{ t("vision.health.none") }}</p>
          <dl v-else class="mt-2 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2 text-sm">
            <template v-for="row in pc" :key="row.key">
              <dt class="text-muted">{{ row.label }}</dt>
              <dd class="min-w-0" :data-row="row.key" :data-tone="row.tone">
                <span class="block font-medium text-fg [overflow-wrap:anywhere]">{{ row.value }}</span>
                <span v-if="row.sub" class="block text-xs text-muted [overflow-wrap:anywhere]">{{ row.sub }}</span>
              </dd>
            </template>
          </dl>
        </section>
      </div>
    </template>
  </article>
</template>

<style scoped>
.koz-box-icon {
  background: var(--c-surface-2);
  color: var(--c-muted);
}
.koz-box-icon[data-state="online"] {
  background: var(--c-success-soft);
  color: var(--c-success);
}
.koz-box-icon[data-state="offline"] {
  background: var(--c-danger-soft);
  color: var(--c-danger);
}
/* What to check: warm and quiet, not an alarm. */
.koz-check {
  background: color-mix(in srgb, var(--c-warning-soft) 70%, var(--c-surface));
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--c-warning) 22%, transparent);
}
.koz-step {
  background: color-mix(in srgb, var(--c-warning) 16%, var(--c-surface));
  color: var(--c-warning-fg, var(--c-warning));
}
/* The facts on one panel, a hairline between them (two by two on a phone). */
.koz-facts {
  gap: 1px;
  background: var(--c-border);
}
.koz-fact {
  background: var(--c-surface-2);
}
.koz-fact:last-child:nth-child(odd) {
  grid-column: span 2;
}
.koz-fact[data-tone="warn"] dd:first-of-type {
  color: var(--c-warning-fg, var(--c-warning));
}
.koz-why {
  background: var(--c-surface-2);
  color: var(--c-muted);
}
.koz-why[data-tone="bad"] {
  background: var(--c-danger-soft);
  color: var(--c-danger);
}
.koz-why[data-tone="warn"] {
  background: var(--c-warning-soft);
  color: var(--c-warning-fg, var(--c-warning));
}
.koz-why[data-open] {
  box-shadow: 0 0 0 2px color-mix(in srgb, currentColor 30%, transparent);
}
dd[data-tone="warn"] span:first-child {
  color: var(--c-warning-fg, var(--c-warning));
}
/* A wide card (one box on the whole width): the gaps and the PC side by side. */
@container (min-width: 46rem) {
  .koz-box-body {
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  }
  .koz-box-body > section + section {
    border-left-width: 1px;
  }
}
@container (max-width: 45.99rem) {
  .koz-box-body > section + section {
    border-top-width: 1px;
  }
}
</style>
