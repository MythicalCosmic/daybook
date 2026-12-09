<script setup lang="ts">
/**
 * A person on a room's floor: their photo, or initials on a tint derived from their id (stable
 * across refreshes). A tiny green cross marks a pharmacist; the late get an amber ring and a clock
 * badge; an expected person not in yet is a dashed empty seat.
 */
import { Clock3 } from "@lucide/vue";
import { computed, ref, watch } from "vue";

import { toneOf } from "../engine";
import type { LivePerson } from "../types";

const props = withDefaults(
  defineProps<{
    person: LivePerson;
    size?: number;
    late?: boolean;
    /** Dashed empty seat: "missing" (should be in) or "upcoming" (later shift). */
    seat?: "missing" | "upcoming" | null;
    badges?: boolean;
  }>(),
  { size: 44, late: false, seat: null, badges: true },
);

const failed = ref(false);
watch(
  () => props.person.avatar,
  () => (failed.value = false),
);
const tint = computed(() => `var(--c-chart-${toneOf(props.person.id) + 1})`);
const photo = computed(() => (!props.seat && props.person.avatar && !failed.value ? props.person.avatar : null));
const font = computed(() => Math.max(10, Math.round(props.size * 0.36)));
const badge = computed(() => Math.max(14, Math.round(props.size * 0.36)));
</script>

<template>
  <span class="live-avatar relative inline-flex shrink-0" :style="{ width: `${size}px`, height: `${size}px` }">
    <span
      v-if="seat"
      :class="['seat flex size-full items-center justify-center rounded-full font-semibold', seat === 'missing' ? 'is-missing' : 'is-upcoming']"
      :style="{ fontSize: `${font}px` }"
      >{{ person.initials }}</span
    >
    <span
      v-else
      :class="['face flex size-full items-center justify-center overflow-hidden rounded-full font-semibold', late && 'is-late']"
      :style="{
        fontSize: `${font}px`,
        '--tint': tint,
      }"
    >
      <img v-if="photo" :src="photo" alt="" class="size-full object-cover" loading="lazy" decoding="async" @error="failed = true" />
      <template v-else>{{ person.initials }}</template>
    </span>
    <!-- A pharmacist: the green cross of a pharmacy sign. -->
    <span
      v-if="badges && !seat && person.pharmacist"
      class="badge cross absolute -bottom-0.5 -right-0.5 grid place-items-center rounded-full"
      :style="{ width: `${badge}px`, height: `${badge}px` }"
      aria-hidden="true"
    >
      <svg viewBox="0 0 12 12" :width="badge * 0.62" :height="badge * 0.62"><path d="M4.5 1h3v3.5H11v3H7.5V11h-3V7.5H1v-3h3.5z" fill="currentColor" /></svg>
    </span>
    <span
      v-if="badges && !seat && late"
      class="badge late absolute -right-1 -top-1 grid place-items-center rounded-full"
      :style="{ width: `${badge}px`, height: `${badge}px` }"
      aria-hidden="true"
    >
      <Clock3 :size="Math.round(badge * 0.7)" :stroke-width="2.5" />
    </span>
  </span>
</template>

<style scoped>
.face {
  background: color-mix(in srgb, var(--tint) 24%, var(--c-surface));
  color: color-mix(in srgb, var(--tint) 70%, var(--c-text));
  box-shadow:
    0 0 0 2px var(--c-surface),
    0 0 0 3px color-mix(in srgb, var(--tint) 30%, transparent),
    0 6px 14px -6px color-mix(in srgb, var(--tint) 60%, transparent);
  letter-spacing: 0.01em;
}
.face.is-late {
  box-shadow:
    0 0 0 2px var(--c-surface),
    0 0 0 4px var(--c-warning),
    0 6px 14px -6px color-mix(in srgb, var(--c-warning) 70%, transparent);
}
.seat {
  border: 1.5px dashed var(--c-border-strong);
  color: var(--c-subtle);
  background: color-mix(in srgb, var(--c-surface) 55%, transparent);
}
.seat.is-missing {
  border-color: color-mix(in srgb, var(--c-danger) 55%, transparent);
  color: color-mix(in srgb, var(--c-danger) 75%, var(--c-muted));
  background: color-mix(in srgb, var(--c-danger) 6%, var(--c-surface));
}
.badge {
  box-shadow: 0 0 0 2px var(--c-surface);
}
.cross {
  background: var(--c-success);
  color: #fff;
}
.late {
  background: var(--c-warning);
  color: #fff;
}
</style>
