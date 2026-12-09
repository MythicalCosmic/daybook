<script setup lang="ts">
/**
 * One branch as a room seen from above: its name, kind and hours, open or closed (a green glow
 * breathes while it is open), whether a pharmacist is in, and on its floor the people present at
 * the moment shown, with dashed empty seats for those expected and not in yet. Under the floor:
 * the day's tasks as one segmented bar, the storage readings, and the sales so far.
 * Clicking the room's name filters the feed to it.
 */
import { AlertTriangle, Building2, ShieldAlert, ShieldCheck, Thermometer, Warehouse } from "@lucide/vue";
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useI18n } from "vue-i18n";

import { useFormat } from "@/lib/useFormat";

import { clockAt, tasksDoneBy, type Prepared, type RoomState, type Seat } from "../engine";
import LiveAvatar from "./LiveAvatar.vue";

const props = withDefaults(
  defineProps<{
    room: RoomState;
    prepared: Prepared;
    t: number;
    selected?: boolean;
    /** Off while scrubbing: people jump instead of popping in. */
    animate?: boolean;
    size?: number;
  }>(),
  { selected: false, animate: true, size: 44 },
);
const emit = defineEmits<{ select: [branchId: number] }>();

const { t: tr } = useI18n();
const fmt = useFormat();

const MAX_WAITING = 6;
const clock = (ms: number) => clockAt(ms, props.prepared.offset);
const branch = computed(() => props.room.branch);
const hours = computed(() => {
  const b = branch.value;
  if (b.open_24h) return tr("live.room.allDay");
  if (!b.open_today) return tr("live.room.dayOff");
  if (b.opens_at && b.closes_at) return `${b.opens_at.slice(0, 5)}–${b.closes_at.slice(0, 5)}`;
  return "";
});
const kindLabel = computed(() => {
  const kind = branch.value.kind;
  return kind === "pharmacy" || kind === "warehouse" || kind === "office" ? tr(`live.room.kind.${kind}`) : "";
});
const isOpen = computed(() => props.room.open === true || (props.room.open === null && props.room.present.length > 0));
const shownWaiting = computed(() => props.room.waiting.slice(0, MAX_WAITING));
const moreWaiting = computed(() => Math.max(0, props.room.waiting.length - MAX_WAITING));
/** A room with few people gets bigger faces, so the floor never looks deserted. */
const seats = computed(() => props.room.present.length + shownWaiting.value.length + props.room.absent.length);
const face = computed(() => (seats.value <= 4 ? props.size + 8 : seats.value <= 6 ? props.size + 4 : props.size));
const cell = computed(() => `${face.value + 22}px`);

const tasks = computed(() => props.room.tasks);
const share = (n: number) => (tasks.value.total ? `${(n / tasks.value.total) * 100}%` : "0%");

const sales = computed(() => props.room.sales);
/** The sparkline's path over the whole axis, so it grows from left to right as the day goes. */
const spark = computed(() => {
  const series = sales.value?.series ?? [];
  const slots = props.prepared.salesByBranch.get(branch.value.id)?.slots.length ?? 0;
  if (!slots || !series.length) return null;
  const max = Math.max(...(props.prepared.salesByBranch.get(branch.value.id)?.slots ?? [1]), 1);
  const w = 120;
  const h = 28;
  const step = slots > 1 ? w / (slots - 1) : w;
  const points = series.map((value, i) => [i * step, h - 2 - (value / max) * (h - 4)] as const);
  const line = points.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`).join(" ");
  const last = points.at(-1)!;
  return { line, area: `${line} L${last[0].toFixed(1)} ${h} L0 ${h} Z`, end: last, w, h };
});

function readingText(value: number, unit: string): string {
  const number = fmt.number(value, 1);
  return unit === "°C" || unit === "°" ? `${number}°` : `${number} ${unit}`;
}

// The person card: one at a time, on hover, focus or tap.
const active = ref<number | null>(null);
const align = ref<"start" | "center" | "end">("center");
function show(seat: Seat, event: Event): void {
  active.value = seat.person.id;
  const el = event.currentTarget as HTMLElement | null;
  const floor = el?.closest(".floor") as HTMLElement | null;
  if (el && floor) {
    const x = el.offsetLeft + el.offsetWidth / 2;
    align.value = x < 110 ? "start" : x > floor.clientWidth - 110 ? "end" : "center";
  }
}
function hide(id: number): void {
  if (active.value === id) active.value = null;
}
/** A finger lifting also "leaves": on touch the card stays until a tap elsewhere. */
function leave(event: PointerEvent, id: number): void {
  if (event.pointerType !== "touch") hide(id);
}
function outside(event: PointerEvent): void {
  if (!(event.target instanceof Element) || !event.target.closest(".seat-cell")) active.value = null;
}
watch(active, (id) => {
  document.removeEventListener("pointerdown", outside, true);
  if (id !== null) document.addEventListener("pointerdown", outside, true);
});
onBeforeUnmount(() => document.removeEventListener("pointerdown", outside, true));
function sourceLabel(source: string | null): string {
  if (!source) return "";
  return ["face", "app", "bot", "manual", "system"].includes(source) ? tr(`live.source.${source}`) : source;
}
function cardLines(seat: Seat): string[] {
  const lines: string[] = [];
  if (seat.state === "present" && seat.stay) {
    lines.push([tr("live.person.in", { time: clock(seat.since) }), sourceLabel(seat.stay.source)].filter(Boolean).join(" · "));
    if (seat.lateMin > 0) lines.push(tr("live.person.late", { n: seat.lateMin }));
  } else if (seat.state === "absent" || seat.state === "excused") {
    if (seat.shift) lines.push(tr("live.person.shift", { from: clock(Date.parse(seat.shift.start)), to: clock(Date.parse(seat.shift.end)) }));
    lines.push(tr(seat.state === "excused" ? "live.person.excused" : "live.person.absent"));
  } else if (seat.shift) {
    lines.push(tr("live.person.shift", { from: clock(Date.parse(seat.shift.start)), to: clock(Date.parse(seat.shift.end)) }));
    lines.push(seat.state === "missing" ? tr("live.person.notIn") : tr("live.seat.upcoming", { time: clock(seat.since) }));
  }
  if (props.prepared.tasks) lines.push(tr("live.person.tasks", { n: tasksDoneBy(props.prepared, seat.person.id, props.t) }));
  return lines;
}
function seatLabel(seat: Seat): string {
  if (seat.state !== "missing" && seat.state !== "upcoming") return [seat.person.name, ...cardLines(seat)].join(", ");
  const time = clock(seat.since);
  return `${seat.person.name}, ${seat.state === "missing" ? tr("live.seat.missing", { time }) : tr("live.seat.upcoming", { time })}`;
}
function waitingHint(seat: Seat): string {
  if (seat.state === "upcoming") return clock(seat.since);
  const h = Math.floor(seat.lateMin / 60);
  const m = seat.lateMin % 60;
  return h ? `+${h}:${m < 10 ? `0${m}` : m}` : tr("live.event.lateBy", { n: m });
}
</script>

<template>
  <article
    :class="['room relative flex min-w-0 flex-col rounded-[16px] border bg-surface', isOpen ? 'is-open' : 'is-closed', selected && 'is-selected']"
    :aria-label="branch.name"
  >
    <header class="flex items-start gap-3 px-4 pb-3 pt-4">
      <span :class="['kind grid size-10 shrink-0 place-items-center rounded-[12px]', `kind-${branch.kind}`]" aria-hidden="true">
        <svg v-if="branch.kind === 'pharmacy'" viewBox="0 0 24 24" width="20" height="20">
          <path d="M9 3.5h6v5.5h5.5v6H15v5.5H9V15H3.5V9H9z" fill="currentColor" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" />
        </svg>
        <Warehouse v-else-if="branch.kind === 'warehouse'" :size="19" />
        <Building2 v-else :size="19" />
      </span>
      <div class="min-w-0 flex-1">
        <button
          type="button"
          class="room-name block max-w-full truncate rounded-[6px] text-left text-md font-semibold leading-6 text-fg"
          :aria-pressed="selected"
          :title="tr('live.room.filter')"
          @click="emit('select', branch.id)"
        >
          {{ branch.name }}
        </button>
        <p class="truncate text-xs text-muted">
          <span v-if="kindLabel">{{ kindLabel }}</span><span v-if="kindLabel && hours"> · </span><span class="num">{{ hours }}</span>
        </p>
        <div class="mt-2 flex flex-wrap items-center gap-1.5">
          <span :class="['pill', isOpen ? 'pill-open' : 'pill-closed']">
            <span :class="['dot', isOpen && 'breathing']" aria-hidden="true" />{{ isOpen ? tr("live.room.open") : tr("live.room.closed") }}
          </span>
          <span v-if="room.covered === true" class="pill pill-ok"><ShieldCheck :size="12" aria-hidden="true" />{{ tr("live.room.covered") }}</span>
          <span v-else-if="room.covered === false" class="pill pill-bad"><ShieldAlert :size="12" aria-hidden="true" />{{ tr("live.room.uncovered") }}</span>
        </div>
      </div>
      <div v-if="prepared.attendance" class="shrink-0 text-right" :aria-label="tr('live.room.inCount', { n: room.present.length, total: room.expected })">
        <p class="num text-[28px] font-semibold leading-8 tracking-[-0.02em] text-fg">
          {{ room.present.length }}<span class="text-base font-medium text-subtle">/{{ room.expected }}</span>
        </p>
        <p v-if="room.left" class="text-xs text-subtle">{{ tr("live.room.left", { n: room.left }) }}</p>
      </div>
    </header>

    <div v-if="prepared.attendance" class="floor relative mx-3 rounded-[12px] px-3 pb-3 pt-3.5">
      <TransitionGroup tag="ul" :name="animate ? 'person' : 'instant'" class="relative flex flex-wrap content-start justify-center gap-x-1 gap-y-2.5" :aria-label="branch.name">
        <li
          v-for="seat in room.present"
          :key="`p${seat.person.id}`"
          class="seat-cell relative"
          @pointerenter="show(seat, $event)"
          @pointerleave="leave($event, seat.person.id)"
        >
          <button
            type="button"
            class="seat-button flex flex-col items-center gap-1.5 rounded-[10px] pb-0.5 pt-1"
            :style="{ width: cell }"
            :aria-label="seatLabel(seat)"
            @focus="show(seat, $event)"
            @blur="hide(seat.person.id)"
            @click="show(seat, $event)"
          >
            <span class="ripple-host relative">
              <LiveAvatar :person="seat.person" :size="face" :late="seat.lateMin > 0" />
            </span>
            <span class="w-full truncate text-center text-[11px] font-medium leading-3 text-muted">{{ seat.person.short }}</span>
          </button>
          <Transition name="card">
            <div v-if="active === seat.person.id" :class="['person-card', `align-${align}`]" role="tooltip">
              <div class="flex items-center gap-2.5">
                <LiveAvatar :person="seat.person" :size="36" :late="seat.lateMin > 0" />
                <div class="min-w-0">
                  <p class="truncate text-sm font-semibold text-fg">{{ seat.person.name }}</p>
                  <p class="truncate text-xs text-muted">{{ seat.person.position ?? "" }}<template v-if="seat.person.pharmacist && seat.person.position"> · </template><span v-if="seat.person.pharmacist" class="text-success">{{ tr("live.person.pharmacist") }}</span></p>
                </div>
              </div>
              <ul class="mt-2 flex flex-col gap-0.5 border-t border-line pt-2 text-xs text-muted">
                <li v-for="line in cardLines(seat)" :key="line" class="num">{{ line }}</li>
              </ul>
            </div>
          </Transition>
        </li>
        <li
          v-for="seat in shownWaiting"
          :key="`w${seat.person.id}`"
          class="seat-cell relative"
          @pointerenter="show(seat, $event)"
          @pointerleave="leave($event, seat.person.id)"
        >
          <button
            type="button"
            class="seat-button flex flex-col items-center gap-1.5 rounded-[10px] pb-0.5 pt-1"
            :style="{ width: cell }"
            :aria-label="seatLabel(seat)"
            @focus="show(seat, $event)"
            @blur="hide(seat.person.id)"
            @click="show(seat, $event)"
          >
            <LiveAvatar :person="seat.person" :size="face" :seat="seat.state === 'missing' ? 'missing' : 'upcoming'" />
            <span :class="['num w-full truncate text-center text-[11px] font-medium leading-3', seat.state === 'missing' ? 'text-danger' : 'text-subtle']">{{ waitingHint(seat) }}</span>
          </button>
          <Transition name="card">
            <div v-if="active === seat.person.id" :class="['person-card', `align-${align}`]" role="tooltip">
              <div class="flex items-center gap-2.5">
                <LiveAvatar :person="seat.person" :size="36" />
                <div class="min-w-0">
                  <p class="truncate text-sm font-semibold text-fg">{{ seat.person.name }}</p>
                  <p class="truncate text-xs text-muted">{{ seat.person.position ?? "" }}</p>
                </div>
              </div>
              <ul class="mt-2 flex flex-col gap-0.5 border-t border-line pt-2 text-xs text-muted">
                <li v-for="line in cardLines(seat)" :key="line" class="num">{{ line }}</li>
              </ul>
            </div>
          </Transition>
        </li>
        <li
          v-for="seat in room.absent"
          :key="`a${seat.person.id}`"
          class="seat-cell relative"
          @pointerenter="show(seat, $event)"
          @pointerleave="leave($event, seat.person.id)"
        >
          <button
            type="button"
            class="seat-button flex flex-col items-center gap-1.5 rounded-[10px] pb-0.5 pt-1"
            :style="{ width: cell }"
            :aria-label="seatLabel(seat)"
            @focus="show(seat, $event)"
            @blur="hide(seat.person.id)"
            @click="show(seat, $event)"
          >
            <LiveAvatar :person="seat.person" :size="face" seat="absent" />
            <span class="w-full truncate text-center text-[11px] font-medium leading-3 text-subtle">{{ tr(seat.state === "excused" ? "live.seat.excused" : "live.seat.absent") }}</span>
          </button>
          <Transition name="card">
            <div v-if="active === seat.person.id" :class="['person-card', `align-${align}`]" role="tooltip">
              <div class="flex items-center gap-2.5">
                <LiveAvatar :person="seat.person" :size="36" seat="absent" />
                <div class="min-w-0">
                  <p class="truncate text-sm font-semibold text-fg">{{ seat.person.name }}</p>
                  <p class="truncate text-xs text-muted">{{ seat.person.position ?? "" }}</p>
                </div>
              </div>
              <ul class="mt-2 flex flex-col gap-0.5 border-t border-line pt-2 text-xs text-muted">
                <li v-for="line in cardLines(seat)" :key="line" class="num">{{ line }}</li>
              </ul>
            </div>
          </Transition>
        </li>
        <li v-if="moreWaiting" key="more" class="flex h-[62px] items-center px-1">
          <span class="rounded-full bg-surface-2 px-2 py-1 text-xs font-medium text-muted">{{ tr("live.seat.more", { n: moreWaiting }) }}</span>
        </li>
      </TransitionGroup>
      <p v-if="!room.present.length && !room.waiting.length && !room.absent.length" class="flex h-[62px] flex-col items-center justify-center gap-0.5 text-center text-sm text-subtle">
        <span>{{ isOpen ? tr("live.room.nobody") : tr("live.room.nobodyClosed") }}</span>
        <span v-if="room.later" class="num text-xs">{{ tr("live.room.next", { time: clock(room.later.first), n: room.later.count }) }}</span>
      </p>
      <p v-else-if="room.later" class="num mt-2 text-xs text-subtle">{{ tr("live.room.next", { time: clock(room.later.first), n: room.later.count }) }}</p>
    </div>

    <footer class="mt-auto flex flex-col gap-2.5 px-4 pb-4 pt-3">
      <div v-if="prepared.tasks" class="flex items-center gap-3">
        <span class="w-[72px] shrink-0 truncate text-xs font-medium text-muted">{{ tr("live.room.tasks") }}</span>
        <div
          class="task-bar flex h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-surface-3"
          role="img"
          :aria-label="[tr('live.task.done', { n: tasks.done }), tr('live.task.open', { n: tasks.open }), tr('live.task.overdue', { n: tasks.overdue })].join(', ')"
        >
          <span class="seg bg-success" :style="{ width: share(tasks.done) }" />
          <span class="seg bg-danger" :style="{ width: share(tasks.overdue) }" />
        </div>
        <span class="num w-12 shrink-0 text-right text-xs font-semibold text-fg">
          <template v-if="tasks.total">{{ tasks.done }}<span class="font-normal text-subtle">/{{ tasks.total }}</span></template>
          <span v-else class="font-normal text-subtle">0</span>
        </span>
      </div>

      <div v-if="room.readings.length" class="flex flex-wrap gap-1.5">
        <span
          v-for="state in room.readings"
          :key="state.point.id"
          :class="['reading', state.bad ? 'is-bad' : state.reading ? 'is-ok' : 'is-none']"
          :title="state.point.min !== null && state.point.max !== null ? tr('live.reading.range', { min: state.point.min, max: state.point.max }) : state.point.name"
        >
          <AlertTriangle v-if="state.bad" :size="12" aria-hidden="true" />
          <Thermometer v-else :size="12" aria-hidden="true" />
          <span class="max-w-[112px] truncate">{{ state.point.name }}</span>
          <span class="num font-semibold">{{ state.reading ? readingText(state.reading.value, state.point.unit) : "—" }}</span>
          <span v-if="state.bad" class="sr-only">{{ tr("live.reading.bad") }}</span>
        </span>
      </div>

      <div v-if="sales" class="flex items-center gap-3">
        <span class="w-[72px] shrink-0 truncate text-xs font-medium text-muted">{{ tr("live.room.sales") }}</span>
        <svg v-if="spark" class="spark min-w-0 flex-1" :viewBox="`0 0 ${spark.w} ${spark.h}`" preserveAspectRatio="none" height="28" aria-hidden="true">
          <path :d="spark.area" class="spark-area" />
          <path :d="spark.line" class="spark-line" vector-effect="non-scaling-stroke" />
        </svg>
        <span v-else class="h-px min-w-0 flex-1 bg-line" aria-hidden="true" />
        <span class="num shrink-0 text-right text-xs font-semibold text-fg">{{ fmt.money(sales.sum, prepared.currency, { compact: true }) }}</span>
      </div>
    </footer>
  </article>
</template>

<style scoped>
.room {
  border-color: var(--c-border);
  box-shadow: var(--sh-xs);
  transition:
    box-shadow 240ms var(--ease-out),
    border-color 240ms var(--ease-out);
}
.room.is-open {
  background:
    radial-gradient(120% 60% at 50% -10%, color-mix(in srgb, var(--c-success) 9%, transparent), transparent 60%),
    var(--c-surface);
}
.room.is-selected {
  border-color: color-mix(in srgb, var(--c-primary) 55%, transparent);
  box-shadow:
    0 0 0 3px color-mix(in srgb, var(--c-primary) 16%, transparent),
    var(--sh-xs);
}
.room-name {
  transition: color var(--dur-press) var(--ease-standard);
}
.room-name:hover {
  color: var(--c-primary);
}

.kind {
  background: color-mix(in srgb, var(--c-text) 6%, transparent);
  color: var(--c-muted);
}
.kind-pharmacy {
  background: color-mix(in srgb, var(--c-success) 14%, transparent);
  color: var(--c-success);
}
.is-closed .kind-pharmacy {
  background: color-mix(in srgb, var(--c-text) 6%, transparent);
  color: var(--c-subtle);
}

.pill {
  display: inline-flex;
  height: 20px;
  align-items: center;
  gap: 5px;
  border-radius: 999px;
  padding: 0 8px;
  font-size: 11px;
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
}
.pill-open {
  background: var(--c-success-soft);
  color: var(--c-success);
}
.pill-closed {
  background: var(--c-surface-2);
  color: var(--c-muted);
}
.pill-ok {
  background: transparent;
  color: var(--c-success);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--c-success) 30%, transparent);
}
.pill-bad {
  background: var(--c-danger);
  color: #fff;
}
.dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: currentColor;
}
.breathing {
  animation: breathe 2.4s var(--ease-standard) infinite;
}

/* The floor: a soft tiled surface people stand on. */
.floor {
  min-height: 92px;
  background-color: color-mix(in srgb, var(--c-text) 2.5%, var(--c-surface));
  background-image: radial-gradient(color-mix(in srgb, var(--c-text) 13%, transparent) 0.9px, transparent 1.3px);
  background-size: 14px 14px;
  background-position: 7px 7px;
  box-shadow: inset 0 1px 3px color-mix(in srgb, var(--c-text) 7%, transparent);
}
.is-closed .floor {
  background-image: radial-gradient(color-mix(in srgb, var(--c-text) 8%, transparent) 0.9px, transparent 1.3px);
}
.seat-button {
  transition: background-color var(--dur-press) var(--ease-standard);
}
.seat-button:hover {
  background: color-mix(in srgb, var(--c-surface) 70%, transparent);
}

/* Arrivals pop in with a spring and a ripple; leavers fade and shrink; the rest glide (FLIP). */
.person-move {
  transition: transform 380ms cubic-bezier(0.22, 1.2, 0.36, 1);
}
.person-enter-active {
  transition:
    transform 460ms cubic-bezier(0.34, 1.56, 0.64, 1),
    opacity 220ms var(--ease-out);
}
.person-enter-active .ripple-host::after {
  content: "";
  position: absolute;
  inset: -2px;
  border-radius: 999px;
  border: 2px solid var(--c-success);
  animation: ripple 900ms var(--ease-out) forwards;
  pointer-events: none;
}
.person-leave-active {
  position: absolute;
  transition:
    transform 260ms var(--ease-in),
    opacity 260ms var(--ease-in);
}
.person-enter-from {
  opacity: 0;
  transform: scale(0.4);
}
.person-leave-to {
  opacity: 0;
  transform: scale(0.6);
}
@keyframes ripple {
  from {
    opacity: 0.9;
    transform: scale(1);
  }
  to {
    opacity: 0;
    transform: scale(1.9);
  }
}
@media (prefers-reduced-motion: reduce) {
  .person-move,
  .person-enter-active,
  .person-leave-active {
    transition: opacity 80ms linear !important;
    transform: none !important;
  }
  .person-enter-active .ripple-host::after {
    display: none;
  }
}
:root[data-motion="reduced"] .person-enter-active .ripple-host::after {
  display: none;
}

/* The person card. */
.person-card {
  position: absolute;
  bottom: calc(100% + 6px);
  z-index: 30;
  width: 224px;
  border-radius: 12px;
  background: var(--c-surface);
  padding: 10px 12px;
  box-shadow: var(--sh-pop);
  pointer-events: none;
}
.align-center {
  left: 50%;
  translate: -50% 0;
}
.align-start {
  left: 0;
}
.align-end {
  right: 0;
}
.card-enter-active {
  transition:
    opacity 160ms var(--ease-out),
    transform 160ms var(--ease-out);
}
.card-enter-from {
  opacity: 0;
  transform: translateY(4px) scale(0.98);
}

.task-bar .seg {
  display: block;
  height: 100%;
  transition: width 360ms var(--ease-out);
}
.task-bar .seg + .seg {
  box-shadow: inset 1px 0 0 var(--c-surface);
}

.reading {
  display: inline-flex;
  height: 24px;
  align-items: center;
  gap: 5px;
  border-radius: 999px;
  padding: 0 9px;
  font-size: 11px;
  line-height: 1;
}
.reading.is-ok {
  background: var(--c-info-soft);
  color: var(--c-info);
}
.reading.is-none {
  background: var(--c-surface-2);
  color: var(--c-muted);
}
.reading.is-bad {
  background: var(--c-danger-soft);
  color: var(--c-danger);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--c-danger) 35%, transparent);
}

.spark {
  overflow: visible;
}
.spark-area {
  fill: color-mix(in srgb, var(--c-primary) 14%, transparent);
}
.spark-line {
  fill: none;
  stroke: var(--c-primary);
  stroke-width: 1.5;
  stroke-linejoin: round;
}
</style>
