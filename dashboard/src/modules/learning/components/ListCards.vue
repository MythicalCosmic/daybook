<script setup lang="ts">
/**
 * An unchangeable list on a phone: one card per topic instead of the wide grid. A card shows the
 * topic's number, title, how many studied it and its average, then every student as a tap target
 * with their grade (or a check, or an empty dot). "Grade" opens the whole topic for grading.
 * Only the first topic someone still lacks starts open; the others fold to one line with their
 * grades as small squares, and open with a tap.
 */
import { Check, ChevronDown, Ellipsis, Lock, Pencil, Plus, Star, Trash2 } from "@lucide/vue";
import { ref, watch } from "vue";
import { useI18n } from "vue-i18n";

import DropdownMenu, { type MenuEntry } from "@/components/DropdownMenu.vue";
import IconButton from "@/components/IconButton.vue";
import UiButton from "@/components/UiButton.vue";

import { cellKey, dayMonth, type GradeSummary, type StudyCell, type StudyProgress } from "../lists";
import type { StudyListDetail, StudyStudent, StudyTopic } from "../types";
import GradeBadge from "./GradeBadge.vue";

const props = defineProps<{ list: StudyListDetail; cells: Map<string, StudyCell>; progress: StudyProgress; grades: GradeSummary; canWrite: boolean }>();
const emit = defineEmits<{
  open: [topicId: number, studentId: number];
  gradeTopic: [topicId: number];
  editTopic: [topic: StudyTopic];
  removeTopic: [topic: StudyTopic];
}>();

const { t } = useI18n();
const cellOf = (topic: StudyTopic, student: StudyStudent): StudyCell | null => props.cells.get(cellKey(topic.id, student.id)) ?? null;
const complete = (topic: StudyTopic) => (props.progress.byTopic[topic.id] ?? 0) >= props.list.students.length;

const expanded = ref(new Set<number>());
// Opened once per list: the first topic someone still lacks (else the last one).
watch(
  () => props.list.id,
  () => {
    const first = props.list.topics.find((topic) => !complete(topic)) ?? props.list.topics.at(-1);
    expanded.value = new Set(first ? [first.id] : []);
  },
  { immediate: true },
);
function toggle(topic: StudyTopic): void {
  const next = new Set(expanded.value);
  if (next.has(topic.id)) next.delete(topic.id);
  else next.add(topic.id);
  expanded.value = next;
}
const lines = (topic: StudyTopic) => props.list.students.map((student) => cellOf(topic, student)?.standing ?? null);

function topicMenu(topic: StudyTopic): MenuEntry[] {
  return [
    { label: t("learning.lists.topic.rename"), icon: Pencil, onSelect: () => emit("editTopic", topic) },
    { type: "separator" },
    { label: t("learning.lists.topic.remove"), icon: Trash2, danger: true, onSelect: () => emit("removeTopic", topic) },
  ];
}
</script>

<template>
  <div class="flex flex-col gap-3" data-testid="list-cards">
    <section v-for="topic in list.topics" :key="topic.id" class="ui-card overflow-hidden" :data-topic-card="topic.id">
      <header :class="['flex items-start gap-2.5 px-3.5 py-3', expanded.has(topic.id) && 'border-b border-line']">
        <button type="button" class="pressable -m-1 flex min-w-0 flex-1 items-start gap-2.5 rounded-[8px] p-1 text-left" :aria-expanded="expanded.has(topic.id)" :data-topic-toggle="topic.id" @click="toggle(topic)">
          <span class="mt-0.5 grid h-6 min-w-6 shrink-0 place-items-center rounded-[7px] bg-surface-2 px-1 text-xs font-semibold text-muted tabular-nums dark:bg-surface-3">{{ topic.number }}</span>
          <span class="min-w-0 flex-1">
            <span class="block text-[15px] font-semibold leading-5 text-fg">{{ topic.title }}</span>
            <span class="mt-1 flex items-center gap-2 text-xs text-muted tabular-nums">
              {{ t("learning.lists.results.studentsOf", { n: progress.byTopic[topic.id] ?? 0, of: list.students.length }) }}
              <GradeBadge v-if="grades.byTopic[topic.id]?.average != null" :grade="grades.byTopic[topic.id]!.average!" average size="xs" />
            </span>
            <!-- Folded: the grades at a glance. -->
            <span v-if="!expanded.has(topic.id)" class="mt-2 flex flex-wrap gap-1" aria-hidden="true">
              <template v-for="(line, index) in lines(topic)" :key="index">
                <GradeBadge v-if="line?.grade != null" :grade="line.grade" size="xs" />
                <span v-else-if="line" class="grid size-5 place-items-center rounded-[5px] bg-success-soft text-success"><Check :size="11" :stroke-width="3" /></span>
                <span v-else class="size-5 rounded-[5px] border border-dashed border-line" />
              </template>
            </span>
          </span>
          <ChevronDown :size="16" :class="['mt-1 shrink-0 text-subtle transition-transform', expanded.has(topic.id) && 'rotate-180']" aria-hidden="true" />
        </button>
        <UiButton v-if="canWrite && !complete(topic)" variant="primary" size="sm" :icon="Star" :data-grade-topic="topic.id" @click="emit('gradeTopic', topic.id)">
          {{ t("learning.lists.batch.short") }}
        </UiButton>
        <DropdownMenu v-if="canWrite && !topic.locked" :items="topicMenu(topic)" width="200px">
          <template #trigger>
            <IconButton :icon="Ellipsis" size="sm" :label="t('learning.lists.topic.menu', { n: topic.number })" />
          </template>
        </DropdownMenu>
        <Lock v-else-if="canWrite && complete(topic)" :size="13" class="mt-1.5 text-subtle" aria-hidden="true" />
      </header>
      <ul v-if="expanded.has(topic.id)" class="grid grid-cols-1 divide-y divide-line min-[420px]:grid-cols-2 min-[420px]:divide-y-0">
        <li v-for="student in list.students" :key="student.id" class="min-[420px]:border-b min-[420px]:border-line min-[420px]:odd:border-r">
          <button
            type="button"
            class="pressable flex w-full items-center gap-2.5 px-3.5 py-2.5 text-left hover:bg-highlight disabled:pointer-events-none"
            :disabled="!canWrite && !cellOf(topic, student)"
            :data-cell="`${topic.id}:${student.id}`"
            @click="emit('open', topic.id, student.id)"
          >
            <span class="min-w-0 flex-1">
              <span class="block truncate text-sm text-fg">{{ student.name }}</span>
              <span v-if="cellOf(topic, student)?.standing" class="block text-[11px] text-muted tabular-nums">{{ dayMonth(cellOf(topic, student)!.standing!.studied_on) }}</span>
            </span>
            <GradeBadge v-if="cellOf(topic, student)?.standing?.grade != null" :grade="cellOf(topic, student)!.standing!.grade!" size="md" />
            <span v-else-if="cellOf(topic, student)?.standing" class="grid size-8 place-items-center rounded-[8px] bg-success-soft text-success"><Check :size="16" :stroke-width="3" aria-hidden="true" /></span>
            <span v-else-if="canWrite" class="grid size-8 place-items-center rounded-[8px] border border-dashed border-line text-subtle"><Plus :size="15" aria-hidden="true" /></span>
            <span v-else class="grid size-8 place-items-center"><span class="size-1.5 rounded-full bg-line-strong" /></span>
            <span v-if="cellOf(topic, student)?.corrected" class="-ml-1.5 size-1.5 self-start rounded-full bg-warning" aria-hidden="true" />
          </button>
        </li>
      </ul>
    </section>
  </div>
</template>
