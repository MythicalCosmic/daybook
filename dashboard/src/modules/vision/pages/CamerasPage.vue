<script setup lang="ts">
/**
 * Ko‘z › Cameras and boxes (docs/KOZ.md §6.4, §6.8): the boxes (how each one is doing, a new code
 * or removing one), pairing a new box (`?pair=1`), and every camera by branch with its picture,
 * role, switch, till and zones. Until the pharmacy is set up, a guide on top says what is left in
 * four steps: roles read from the cameras' names (`POST cameras/suggest-roles/`, one click for
 * 25 cameras), the counting cameras turned on, their zones, and the staff uniform. "Turn all on"
 * switches on every camera that is off. `vision.manage` only.
 */
import { Cctv, Plus, Power } from "@lucide/vue";
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";

import EmptyState from "@/components/EmptyState.vue";
import ErrorState from "@/components/ErrorState.vue";
import PageHeader from "@/components/PageHeader.vue";
import SkeletonBlock from "@/components/SkeletonBlock.vue";
import UiButton from "@/components/UiButton.vue";
import { useConfirm } from "@/components/useConfirm";
import { toast } from "@/components/useToast";
import { rs, useRouteState } from "@/lib/useRouteState";
import { useCompanyId, useCompanyStore } from "@/stores/company";

import { deleteAgent, newPairing, suggestRoles, updateCamera, useAgents, useCameras, useRefresh, useRegisters, useSettings } from "../api";
import BoxCard from "../components/BoxCard.vue";
import CameraCard from "../components/CameraCard.vue";
import PairDialog from "../components/PairDialog.vue";
import SetupGuide from "../components/SetupGuide.vue";
import { ROLE_ORDER } from "../lib/rules";
import { setupOf } from "../lib/setup";
import type { Agent, Camera, Pairing } from "../types";

const { t } = useI18n();
const company = useCompanyStore();
const companyId = useCompanyId();
const confirm = useConfirm();
const refresh = useRefresh();

const pairing = useAgents(false);
const agents = computed(() => pairing.data.value ?? []);
const cameras = useCameras(null);
const registers = useRegisters(computed(() => company.enabled("sales")));
const pair = useRouteState("pair", rs.boolean(), { push: true });

const repairing = ref<{ agent: Agent; pairing: Pairing } | null>(null);
const repairOpen = computed({ get: () => repairing.value !== null, set: (value: boolean) => (repairing.value = value ? repairing.value : null) });

async function repair(agent: Agent): Promise<void> {
  const answer = await confirm({ title: t("vision.boxes.repairTitle", { name: agent.name }), message: t("vision.boxes.repairBody"), confirmLabel: t("vision.boxes.newCode") });
  if (!answer) return;
  try {
    repairing.value = { agent, pairing: await newPairing(companyId.value, agent.id) };
    refresh();
  } catch {
    // Shown by the HTTP layer.
  }
}

async function remove(agent: Agent): Promise<void> {
  const answer = await confirm({ title: t("vision.boxes.removeTitle", { name: agent.name }), message: t("vision.boxes.removeBody"), confirmLabel: t("vision.boxes.remove"), tone: "danger" });
  if (!answer) return;
  try {
    await deleteAgent(companyId.value, agent.id);
    toast.success(t("vision.boxes.removed", { name: agent.name }));
    refresh();
  } catch {
    // Shown by the HTTP layer.
  }
}

const groups = computed(() => {
  const list = cameras.data.value ?? [];
  const branches = company.current?.branches ?? [];
  return branches
    .map((branch) => ({
      branch,
      cameras: list
        .filter((camera: Camera) => camera.branch.id === branch.id)
        .sort((a, b) => Number(b.enabled) - Number(a.enabled) || ROLE_ORDER.indexOf(a.role) - ROLE_ORDER.indexOf(b.role) || a.name.localeCompare(b.name)),
    }))
    .filter((group) => group.cameras.length);
});

/** Cameras that are off, for "Turn all on". */
const off = computed(() => (cameras.data.value ?? []).filter((camera) => !camera.enabled));
const enabling = ref(false);
async function enableAll(): Promise<void> {
  const list = off.value;
  if (!list.length || enabling.value) return;
  const answer = await confirm({ title: t("vision.cameras.enableAllTitle", { n: list.length }, list.length), message: t("vision.cameras.enableAllBody"), confirmLabel: t("vision.cameras.enableAll") });
  if (!answer) return;
  await enable(list);
}

// ─── Setting the pharmacy up (docs/KOZ.md §4) ───────────────────────────────

const settings = useSettings();
const setup = computed(() => setupOf(cameras.data.value ?? [], settings.data.value ?? null));
const showGuide = computed(() => !!(cameras.data.value ?? []).length && !setup.value.complete);

const suggesting = ref(false);
/** Every camera still "Not set" gets the role its name says; a toast lists what changed. */
async function suggest(): Promise<void> {
  if (suggesting.value) return;
  suggesting.value = true;
  try {
    const { changed } = await suggestRoles(companyId.value);
    if (!changed.length) toast.info(t("vision.setup.roles.none"));
    else {
      const shown = changed.slice(0, 6).map((camera) => `${camera.name} → ${t(`vision.role.${camera.role}`)}`);
      if (changed.length > shown.length) shown.push(t("vision.setup.roles.more", { n: changed.length - shown.length }));
      toast.success(t("vision.setup.roles.changed", { n: changed.length }, changed.length), { description: shown.join(", "), duration: 9000 });
    }
  } catch {
    // Shown by the HTTP layer.
  } finally {
    suggesting.value = false;
    refresh();
  }
}

/** Turns these cameras on, one after another: the box hears one new config, not 24 at once. */
async function enable(list: Camera[]): Promise<void> {
  if (!list.length || enabling.value) return;
  enabling.value = true;
  let done = 0;
  try {
    for (const camera of list) {
      try {
        await updateCamera(companyId.value, camera.id, { enabled: true }, false);
        done++;
      } catch {
        // The rest still go; the count says how many did.
      }
    }
    if (done) toast.success(t("vision.cameras.enableAllDone", { n: done }, done));
    if (done < list.length) toast.error(t("vision.cameras.enableAllSome", { n: list.length - done }));
  } finally {
    enabling.value = false;
    refresh();
  }
}

function done(): void {
  document.getElementById("koz-cameras")?.scrollIntoView({ behavior: "smooth", block: "start" });
}
</script>

<template>
  <div class="flex flex-col gap-6">
    <PageHeader :title="t('vision.cameras.title')" :description="t('vision.cameras.description')" class="!mb-0">
      <template #actions>
        <UiButton variant="primary" :icon="Plus" @click="pair = true">{{ t("vision.boxes.add") }}</UiButton>
      </template>
    </PageHeader>

    <section :aria-label="t('vision.boxes.section')" class="flex flex-col gap-3">
      <h2 class="px-1 text-base font-semibold text-fg">{{ t("vision.boxes.section") }}</h2>
      <div v-if="pairing.isPending.value" class="grid gap-3 lg:grid-cols-2"><SkeletonBlock v-for="n in 2" :key="n" height="260px" radius="12px" /></div>
      <ErrorState v-else-if="pairing.isError.value" class="ui-card" :error="pairing.error.value" :retry="() => pairing.refetch()" />
      <EmptyState v-else-if="!agents.length" class="ui-card py-10" :icon="Cctv" :title="t('vision.boxes.emptyTitle')" :description="t('vision.boxes.emptyBody')">
        <UiButton variant="primary" :icon="Plus" @click="pair = true">{{ t("vision.pitch.cta") }}</UiButton>
      </EmptyState>
      <div v-else class="grid items-start gap-3 lg:grid-cols-2">
        <BoxCard v-for="agent in agents" :key="agent.id" :agent="agent" @repair="repair" @remove="remove" />
      </div>
    </section>

    <SetupGuide
      v-if="showGuide"
      :setup="setup"
      :settings="settings.data.value ?? null"
      :suggesting="suggesting"
      :enabling="enabling"
      :can-manage="company.can('vision.manage')"
      @suggest="suggest"
      @enable="enable(setup.off)"
    />

    <section id="koz-cameras" :aria-label="t('vision.cameras.section')" class="flex scroll-mt-20 flex-col gap-3">
      <div class="flex flex-wrap items-center justify-between gap-2 px-1">
        <h2 class="text-base font-semibold text-fg">{{ t("vision.cameras.section") }}</h2>
        <UiButton v-if="off.length > 1" variant="secondary" size="sm" :icon="Power" :loading="enabling" data-enable-all @click="enableAll">{{ t("vision.cameras.enableAll") }} · {{ off.length }}</UiButton>
      </div>
      <div v-if="cameras.isPending.value" class="grid gap-3 sm:grid-cols-2 xl:grid-cols-3"><SkeletonBlock v-for="n in 3" :key="n" height="330px" radius="12px" /></div>
      <ErrorState v-else-if="cameras.isError.value" class="ui-card" :error="cameras.error.value" :retry="() => cameras.refetch()" />
      <EmptyState v-else-if="!groups.length" class="ui-card py-10" :icon="Cctv" :title="t('vision.cameras.emptyTitle')" :description="t('vision.cameras.emptyBody')" tone="neutral" />
      <template v-else>
        <div v-for="group in groups" :key="group.branch.id" class="flex flex-col gap-3">
          <h3 v-if="groups.length > 1" class="px-1 text-sm font-semibold text-muted">{{ group.branch.name }}</h3>
          <div class="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            <CameraCard v-for="camera in group.cameras" :key="camera.id" :camera="camera" :registers="registers.data.value ?? null" />
          </div>
        </div>
      </template>
    </section>

    <PairDialog v-model:open="pair" @done="done" />
    <PairDialog v-model:open="repairOpen" :agent="repairing?.agent ?? null" :pairing="repairing?.pairing ?? null" />
  </div>
</template>
