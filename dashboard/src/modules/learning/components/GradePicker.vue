<script setup lang="ts">
/**
 * Picks a grade: five big buttons, 1 to 5, and "+½" for a half step (4 and ½ make 4.5). Tapping
 * the picked grade again clears it when `clearable`. Sized for a thumb on a phone.
 */
import { computed } from "vue";
import { useI18n } from "vue-i18n";

import { GRADE_TONE_CLASSES, GRADES, gradeTone, TOP_GRADE } from "../lists";

const model = defineModel<number | null>({ default: null });
const props = withDefaults(defineProps<{ clearable?: boolean; size?: "sm" | "md"; disabled?: boolean; label?: string }>(), {
  clearable: true,
  size: "md",
  disabled: false,
  label: undefined,
});

const { t } = useI18n();
const whole = computed(() => (model.value === null ? null : Math.floor(model.value)));
const half = computed(() => model.value !== null && !Number.isInteger(model.value));

function pick(grade: number): void {
  if (props.disabled) return;
  if (whole.value === grade) {
    if (props.clearable) model.value = null;
    return;
  }
  model.value = grade === TOP_GRADE ? grade : grade + (half.value ? 0.5 : 0);
}
function toggleHalf(): void {
  if (props.disabled || whole.value === null || whole.value >= TOP_GRADE) return;
  model.value = half.value ? whole.value : whole.value + 0.5;
}
const box = computed(() => (props.size === "sm" ? "h-9 min-w-9 text-[15px] rounded-[9px]" : "h-11 min-w-11 text-lg rounded-[11px] sm:h-10 sm:min-w-10"));
</script>

<template>
  <div class="inline-flex items-center gap-1.5" role="group" :aria-label="label ?? t('learning.lists.grade.label')" data-testid="grade-picker">
    <button
      v-for="grade in GRADES"
      :key="grade"
      type="button"
      :disabled="disabled"
      :aria-pressed="whole === grade"
      :data-grade-button="grade"
      :class="[
        'pressable grid place-items-center font-bold tabular-nums transition-colors disabled:opacity-50',
        box,
        whole === grade ? `${GRADE_TONE_CLASSES[gradeTone(model ?? grade)]} shadow-sm` : 'border border-line bg-surface text-muted hover:border-line-strong hover:text-fg',
      ]"
      @click="pick(grade)"
    >
      {{ grade }}<span v-if="whole === grade && half" class="text-[0.7em]">½</span>
    </button>
    <button
      type="button"
      :disabled="disabled || whole === null || whole >= TOP_GRADE"
      :aria-pressed="half"
      :title="t('learning.lists.grade.half')"
      :aria-label="t('learning.lists.grade.half')"
      data-grade-half
      :class="[
        'pressable grid place-items-center px-2 text-sm font-semibold transition-colors disabled:opacity-40',
        box,
        half ? 'bg-accent-soft text-accent-fg' : 'border border-dashed border-line text-muted hover:text-fg',
      ]"
      @click="toggleHalf"
    >
      +½
    </button>
  </div>
</template>
