<script setup lang="ts">
/**
 * Setting up a pharmacy's cameras in minutes (docs/KOZ.md §4): four steps with what each one would
 * do now. Roles read from the cameras' names (`POST cameras/suggest-roles/`), the counting cameras
 * turned on, the zones each counting camera still needs (straight to its editor), and the staff
 * uniform (optional, in Settings). A done step says so quietly; the guide goes once all are done.
 */
import { ArrowRight, Check, Power, Sparkles } from "@lucide/vue";
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";

import UiButton from "@/components/UiButton.vue";
import { useCompanyStore } from "@/stores/company";

import type { Setup } from "../lib/setup";
import type { VisionSettings } from "../types";

const props = defineProps<{
  setup: Setup;
  settings: Pick<VisionSettings, "staff_uniform" | "staff_uniform_extra"> | null;
  suggesting?: boolean;
  enabling?: boolean;
  /** Can change the settings (the uniform). */
  canManage?: boolean;
}>();
const emit = defineEmits<{ suggest: []; enable: [] }>();

const { t } = useI18n();
const company = useCompanyStore();

/** Zone chips before "+N more". */
const CHIPS = 4;
const base = computed(() => `/c/${company.currentId}/vision`);
const step = (id: Setup["steps"][number]["id"]) => props.setup.steps.find((item) => item.id === id)!;
const unset = computed(() => props.setup.steps.find((item) => item.id === "roles")?.count ?? 0);
const uniform = computed(() => {
  const main = props.settings?.staff_uniform;
  if (!main) return "";
  const extra = props.settings?.staff_uniform_extra;
  return [main, extra].filter(Boolean).map((color) => t(`vision.uniform.${color}`)).join(" + ");
});
const percent = computed(() => Math.round((props.setup.done / props.setup.steps.length) * 100));
</script>

<template>
  <section class="ui-card koz-guide overflow-hidden" :aria-label="t('vision.setup.guide.title')" data-setup-guide>
    <header class="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 pt-4 md:px-5">
      <span class="koz-guide-mark grid size-9 shrink-0 place-items-center rounded-[11px]"><Sparkles :size="17" /></span>
      <h2 class="min-w-0 flex-1 text-base font-semibold text-fg">{{ t("vision.setup.guide.title") }}</h2>
      <span class="text-sm font-medium tabular-nums text-muted" data-progress>{{ t("vision.setup.guide.progress", { done: setup.done, all: setup.steps.length }) }}</span>
      <div class="koz-guide-bar h-1.5 w-full overflow-hidden rounded-full" role="progressbar" :aria-valuenow="setup.done" aria-valuemin="0" :aria-valuemax="setup.steps.length">
        <div class="koz-guide-fill h-full rounded-full" :style="{ width: `${percent}%` }" />
      </div>
    </header>

    <ol class="grid gap-px p-4 pt-3 md:grid-cols-2 md:p-5 md:pt-4 2xl:grid-cols-4">
      <!-- 1. Roles from names -->
      <li class="koz-step" :data-done="step('roles').done || undefined" data-step="roles">
        <span class="koz-step-n" aria-hidden="true"><Check v-if="step('roles').done" :size="13" :stroke-width="3" /><template v-else>1</template></span>
        <div class="min-w-0 flex-1">
          <h3 class="text-sm font-semibold text-fg">{{ t("vision.setup.step.roles.title") }}</h3>
          <p class="mt-0.5 text-sm text-muted">
            <template v-if="setup.suggestions.length">{{ t("vision.setup.step.roles.body", { n: setup.suggestions.length }, setup.suggestions.length) }}</template>
            <template v-else-if="step('roles').done">{{ t("vision.setup.step.roles.done") }}</template>
            <template v-else>{{ t("vision.setup.step.roles.manual", { n: unset }, unset) }}</template>
          </p>
          <UiButton v-if="setup.suggestions.length && canManage" class="mt-2.5" variant="primary" size="sm" :icon="Sparkles" :loading="suggesting" data-suggest @click="emit('suggest')">
            {{ t("vision.setup.step.roles.action") }} · {{ setup.suggestions.length }}
          </UiButton>
        </div>
      </li>

      <!-- 2. Turn on the counting cameras -->
      <li class="koz-step" :data-done="step('enable').done || undefined" data-step="enable">
        <span class="koz-step-n" aria-hidden="true"><Check v-if="step('enable').done" :size="13" :stroke-width="3" /><template v-else>2</template></span>
        <div class="min-w-0 flex-1">
          <h3 class="text-sm font-semibold text-fg">{{ t("vision.setup.step.enable.title") }}</h3>
          <p class="mt-0.5 text-sm text-muted">
            <template v-if="setup.off.length">{{ t("vision.setup.step.enable.body", { n: setup.off.length }, setup.off.length) }}</template>
            <template v-else-if="step('enable').done">{{ t("vision.setup.step.enable.done") }}</template>
            <template v-else>{{ t("vision.setup.step.enable.wait") }}</template>
          </p>
          <UiButton v-if="setup.off.length && canManage" class="mt-2.5" variant="secondary" size="sm" :icon="Power" :loading="enabling" data-enable @click="emit('enable')">
            {{ t("vision.setup.step.enable.action") }} · {{ setup.off.length }}
          </UiButton>
        </div>
      </li>

      <!-- 3. Zones, straight to each camera's editor -->
      <li class="koz-step" :data-done="step('zones').done || undefined" data-step="zones">
        <span class="koz-step-n" aria-hidden="true"><Check v-if="step('zones').done" :size="13" :stroke-width="3" /><template v-else>3</template></span>
        <div class="min-w-0 flex-1">
          <h3 class="text-sm font-semibold text-fg">{{ t("vision.setup.step.zones.title") }}</h3>
          <p class="mt-0.5 text-sm text-muted">{{ step("zones").done ? t("vision.setup.step.zones.done") : t("vision.setup.step.zones.body") }}</p>
          <div v-if="setup.zones.length" class="mt-2.5 flex flex-wrap gap-1.5">
            <RouterLink
              v-for="camera in setup.zones.slice(0, CHIPS)"
              :key="camera.id"
              :to="`${base}/cameras/${camera.id}/zones`"
              class="koz-chip-link pressable inline-flex h-7 items-center gap-1 rounded-full px-2.5 text-xs font-semibold"
              data-zone-link
            >
              {{ camera.name }}<ArrowRight :size="12" aria-hidden="true" />
            </RouterLink>
            <span v-if="setup.zones.length > CHIPS" class="inline-flex h-7 items-center px-1 text-xs font-medium text-muted">{{ t("vision.setup.step.zones.more", { n: setup.zones.length - CHIPS }) }}</span>
          </div>
        </div>
      </li>

      <!-- 4. The staff uniform (optional) -->
      <li class="koz-step" :data-done="step('uniform').done || undefined" data-step="uniform">
        <span class="koz-step-n" aria-hidden="true"><Check v-if="step('uniform').done" :size="13" :stroke-width="3" /><template v-else>4</template></span>
        <div class="min-w-0 flex-1">
          <h3 class="flex flex-wrap items-center gap-x-2 text-sm font-semibold text-fg">
            {{ t("vision.setup.step.uniform.title") }}<span class="text-xs font-medium text-subtle">{{ t("vision.setup.guide.optional") }}</span>
          </h3>
          <p class="mt-0.5 text-sm text-muted">{{ uniform ? t("vision.setup.step.uniform.done", { colors: uniform }) : t("vision.setup.step.uniform.body") }}</p>
          <RouterLink v-if="!uniform" :to="`${base}/settings`" class="mt-2 inline-flex items-center gap-1 text-sm font-semibold text-accent-fg hover:underline" data-uniform-link>
            {{ t("vision.setup.step.uniform.action") }}<ArrowRight :size="13" aria-hidden="true" />
          </RouterLink>
        </div>
      </li>
    </ol>
  </section>
</template>

<style scoped>
.koz-guide {
  background:
    radial-gradient(120% 140% at 100% 0%, color-mix(in srgb, var(--c-primary) 7%, transparent), transparent 55%),
    var(--c-surface);
}
.koz-guide-mark {
  background: color-mix(in srgb, var(--c-primary) 14%, var(--c-surface));
  color: var(--c-primary);
}
.koz-guide-bar {
  background: var(--c-surface-2);
}
.koz-guide-fill {
  background: linear-gradient(90deg, color-mix(in srgb, var(--c-primary) 75%, var(--c-success)), var(--c-success));
  transition: width 0.6s var(--ease-out);
}
.koz-step {
  display: flex;
  gap: 0.75rem;
  padding: 0.75rem;
  border-radius: 12px;
}
.koz-step-n {
  display: grid;
  width: 1.5rem;
  height: 1.5rem;
  flex-shrink: 0;
  place-items: center;
  border-radius: 999px;
  font-size: 0.75rem;
  font-weight: 700;
  color: var(--c-primary);
  box-shadow: inset 0 0 0 1.5px color-mix(in srgb, var(--c-primary) 45%, transparent);
}
.koz-step[data-done] .koz-step-n {
  background: var(--c-success);
  color: #fff;
  box-shadow: none;
}
.koz-step[data-done] h3 {
  color: var(--c-muted);
}
.koz-chip-link {
  background: var(--c-surface-2);
  color: var(--c-text);
  box-shadow: inset 0 0 0 1px var(--c-border);
}
.koz-chip-link:hover {
  background: var(--c-surface-3);
}
:root[data-motion="reduced"] .koz-guide-fill {
  transition: none;
}
</style>
