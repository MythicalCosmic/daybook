<script setup lang="ts">
/**
 * One colour of the staff uniform (Ko‘z › Settings, docs/KOZ.md §4): a radio group of round
 * swatches with "Off" or "None" first. Arrow keys move the choice (reka-ui's radio group, as in
 * SegmentedControl); every swatch is named by its colour and shows the name in a tooltip, the
 * chosen one is ringed and ticked, and its name stands beside the row, as touch has no tooltips.
 * A phone gets two rows of larger swatches (5 and 4) instead of seven and an orphaned two.
 */
import { Check } from "@lucide/vue";
import { RadioGroupItem, RadioGroupRoot } from "reka-ui";
import { computed } from "vue";
import { useI18n } from "vue-i18n";

import UiTooltip from "@/components/UiTooltip.vue";

import { UNIFORM_SWATCHES } from "../lib/rules";
import type { UniformColor } from "../types";

const model = defineModel<UniformColor | "">({ required: true });

const props = withDefaults(
  defineProps<{
    colors: readonly UniformColor[];
    /** The first swatch's name: "Off" for the main colour, "None" for the second one. */
    emptyLabel: string;
    disabled?: boolean;
    labelledby?: string;
    describedby?: string;
  }>(),
  { disabled: false, labelledby: undefined, describedby: undefined },
);

const { t } = useI18n();
const name = (color: UniformColor | "") => (color ? t(`vision.uniform.${color}`) : props.emptyLabel);
const chosen = computed(() => name(model.value));

function onUpdate(value: unknown): void {
  model.value = value as UniformColor | "";
}
</script>

<template>
  <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
    <RadioGroupRoot
      :model-value="model"
      :disabled="disabled"
      :aria-labelledby="labelledby"
      :aria-describedby="describedby"
      loop
      class="grid grid-cols-[repeat(5,2.25rem)] gap-3 sm:flex sm:flex-wrap sm:items-center sm:gap-2.5"
      @update:model-value="onUpdate"
    >
      <UiTooltip :content="emptyLabel">
        <RadioGroupItem value="" :aria-label="emptyLabel" data-color="" class="swatch swatch-none pressable grid size-9 shrink-0 place-items-center rounded-full text-subtle sm:size-8">
          <svg viewBox="0 0 32 32" class="size-full" aria-hidden="true"><path d="M10.5 21.5 21.5 10.5" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" /></svg>
        </RadioGroupItem>
      </UiTooltip>
      <UiTooltip v-for="color in colors" :key="color" :content="name(color)">
        <RadioGroupItem
          :value="color"
          :aria-label="name(color)"
          :data-color="color"
          class="swatch pressable grid size-9 shrink-0 place-items-center rounded-full sm:size-8"
          :style="{ backgroundColor: UNIFORM_SWATCHES[color].hex }"
        >
          <Check v-if="model === color" :size="16" :class="UNIFORM_SWATCHES[color].tick === 'dark' ? 'text-black/70' : 'text-white'" aria-hidden="true" />
        </RadioGroupItem>
      </UiTooltip>
    </RadioGroupRoot>
    <span class="text-sm font-medium text-fg" aria-hidden="true" data-chosen>{{ chosen }}</span>
  </div>
</template>

<style scoped>
/* A hairline keeps light colours visible on the card (white a stronger one); the chosen swatch
   gets a ring set off by a gap of the card's own colour, a hovered one a faint ring. */
.swatch {
  --swatch-edge: var(--c-border);
  --swatch-ring: transparent;
  box-shadow:
    inset 0 0 0 1px var(--swatch-edge),
    0 0 0 2px var(--c-surface),
    0 0 0 4px var(--swatch-ring);
}
.swatch[data-color="white"] {
  --swatch-edge: var(--c-border-strong);
}
.swatch-none {
  --swatch-edge: transparent;
  border: 1.5px dashed var(--c-border-strong);
}
/* Only where hover is real: a tap leaves :hover behind, which would grey the ring just chosen. */
@media (hover: hover) {
  .swatch[data-state="unchecked"]:enabled:hover {
    --swatch-ring: var(--c-border-strong);
  }
}
.swatch[data-state="checked"] {
  --swatch-ring: color-mix(in srgb, var(--c-text) 72%, transparent);
}
/* Keyboard focus sits outside the chosen ring, so both show. */
.swatch:focus-visible {
  outline-offset: 6px;
}
.swatch[data-disabled] {
  opacity: 0.4;
}
</style>
