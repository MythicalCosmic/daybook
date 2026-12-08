<script setup lang="ts">
/**
 * A grade (1 to 5, halves allowed) or an average as a small coloured square: 5 green, 4 light
 * green, 3 amber, below that red. An average shows one decimal.
 */
import { computed } from "vue";
import { useI18n } from "vue-i18n";

import { formatAverage, formatGrade, GRADE_TONE_CLASSES, gradeTone } from "../lists";

const props = withDefaults(defineProps<{ grade: number; size?: "xs" | "sm" | "md" | "lg"; average?: boolean }>(), { size: "sm", average: false });

const { locale } = useI18n();
const text = computed(() => (props.average ? formatAverage(props.grade, locale.value) : formatGrade(props.grade, locale.value)));
const SIZES = {
  xs: "h-5 min-w-5 rounded-[5px] px-1 text-[11px]",
  sm: "h-6 min-w-6 rounded-[6px] px-1.5 text-[13px]",
  md: "h-8 min-w-8 rounded-[8px] px-2 text-base",
  lg: "h-12 min-w-12 rounded-[12px] px-2.5 text-2xl",
} as const;
</script>

<template>
  <span :class="['inline-grid shrink-0 place-items-center font-bold leading-none tabular-nums', SIZES[size], GRADE_TONE_CLASSES[gradeTone(grade)]]" :data-grade="grade">{{ text }}</span>
</template>
