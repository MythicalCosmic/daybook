<script setup lang="ts">
/**
 * A person on a room's floor: their photo, or initials on a tint derived from their id (stable
 * across refreshes). A pharmacist wears a thin green ring and a small plate with a pharmacy cross;
 * the late get an amber ring and a clock badge; an expected person not in yet is a dashed empty
 * seat, someone absent for the day a faded one.
 */
import { Clock3 } from "@lucide/vue";
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";

import { toneOf } from "../engine";
import type { LivePerson } from "../types";

const props = withDefaults(
  defineProps<{
    person: LivePerson;
    size?: number;
    late?: boolean;
    /** Dashed empty seat: "missing" (should be in) or "upcoming" (later shift); faded: "absent". */
    seat?: "missing" | "upcoming" | "absent" | null;
    badges?: boolean;
  }>(),
  { size: 44, late: false, seat: null, badges: true },
);

const { t } = useI18n();
const failed = ref(false);
watch(
  () => props.person.avatar,
  () => (failed.value = false),
);
const tint = computed(() => `var(--c-chart-${toneOf(props.person.id) + 1})`);
const photo = computed(() => (!props.seat && props.person.avatar && !failed.value ? props.person.avatar : null));
const font = computed(() => Math.max(10, Math.round(props.size * 0.36)));
const badge = computed(() => Math.max(14, Math.round(props.size * 0.36)));
const chip = computed(() => Math.max(14, Math.round(props.size * 0.34)));
</script>

<template>
  <span class="live-avatar relative inline-flex shrink-0" :style="{ width: `${size}px`, height: `${size}px` }">
    <span
      v-if="seat"
      :class="['seat flex size-full items-center justify-center rounded-full font-semibold', `is-${seat}`]"
      :style="{ fontSize: `${font}px` }"
      >{{ person.initials }}</span
    >
    <span
      v-else
      :class="['face flex size-full items-center justify-center overflow-hidden rounded-full font-semibold', late ? 'is-late' : person.pharmacist && 'is-pharmacist']"
      :style="{
        fontSize: `${font}px`,
        '--tint': tint,
      }"
    >
      <img v-if="photo" :src="photo" alt="" class="size-full object-cover" loading="lazy" decoding="async" @error="failed = true" />
      <template v-else>{{ person.initials }}</template>
    </span>
    <!-- A pharmacist: the green cross of a pharmacy sign, on a small white plate. -->
    <span
      v-if="badges && !seat && person.pharmacist"
      class="rx absolute -bottom-1 -right-1 grid place-items-center"
      :style="{ width: `${chip}px`, height: `${chip}px` }"
      role="img"
      :aria-label="t('live.person.pharmacist')"
      :title="t('live.person.pharmacist')"
    >
      <svg viewBox="0 0 12 12" :width="chip * 0.66" :height="chip * 0.66" aria-hidden="true"><path d="M4.6 1.2h2.8v3.4h3.4v2.8H7.4v3.4H4.6V7.4H1.2V4.6h3.4z" fill="currentColor" /></svg>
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
  border: 1.5px dashed color-mix(in srgb, var(--c-text) 30%, transparent);
  color: var(--c-muted);
  background: color-mix(in srgb, var(--c-surface) 55%, transparent);
}
.face.is-pharmacist {
  box-shadow:
    0 0 0 2px var(--c-surface),
    0 0 0 3.5px color-mix(in srgb, var(--c-success) 55%, transparent),
    0 6px 14px -6px color-mix(in srgb, var(--tint) 60%, transparent);
}
.seat.is-absent {
  border-style: solid;
  border-color: color-mix(in srgb, var(--c-text) 14%, transparent);
  background: color-mix(in srgb, var(--c-text) 7%, var(--c-surface));
  color: var(--c-subtle);
}
.seat.is-missing {
  border-color: color-mix(in srgb, var(--c-danger) 55%, transparent);
  color: color-mix(in srgb, var(--c-danger) 75%, var(--c-muted));
  background: color-mix(in srgb, var(--c-danger) 6%, var(--c-surface));
}
.badge {
  box-shadow: 0 0 0 2px var(--c-surface);
}
/* Not a button: a plate with a pharmacy cross, like the sign over the door. */
.rx {
  border-radius: 28%;
  background: var(--c-surface);
  color: var(--c-success);
  box-shadow:
    0 0 0 1px color-mix(in srgb, var(--c-success) 40%, transparent),
    0 1px 3px rgb(0 0 0 / 0.18);
}
.late {
  background: var(--c-warning);
  color: #fff;
}
</style>
