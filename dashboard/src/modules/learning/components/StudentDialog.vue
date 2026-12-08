<script setup lang="ts">
/**
 * One student across the list: their average, how many topics they studied, and every topic with
 * its grade (or a check, or "not yet"). A topic opens its cell.
 */
import { Check, Circle } from "@lucide/vue";
import { computed } from "vue";
import { useI18n } from "vue-i18n";

import UiDialog from "@/components/UiDialog.vue";

import { cellKey, dottedDay, gradeTone, studentLine, type GradeSummary, type StudyCell, type StudyProgress } from "../lists";
import type { StudyListDetail } from "../types";
import GradeBadge from "./GradeBadge.vue";

const open = defineModel<boolean>("open", { default: false });
const props = defineProps<{ list: StudyListDetail; studentId: number; cells: Map<string, StudyCell>; grades: GradeSummary; progress: StudyProgress }>();
const emit = defineEmits<{ openCell: [topicId: number, studentId: number] }>();

const { t } = useI18n();
const student = computed(() => props.list.students.find((row) => row.id === props.studentId) ?? null);
const line = computed(() => props.grades.byStudent[props.studentId] ?? { average: null, graded: 0 });
const topics = computed(() => props.list.topics.map((topic) => ({ topic, standing: props.cells.get(cellKey(topic.id, props.studentId))?.standing ?? null })));

function openCell(topicId: number): void {
  open.value = false;
  emit("openCell", topicId, props.studentId);
}
</script>

<template>
  <UiDialog v-model:open="open" :title="student?.name ?? '—'" :description="student ? studentLine(student) || undefined : undefined" size="md">
    <div class="flex flex-col gap-4" data-testid="student-dialog">
      <div class="flex items-center gap-3 rounded-[12px] border border-line p-3.5">
        <GradeBadge v-if="line.average !== null" :grade="line.average" average size="lg" />
        <div class="min-w-0">
          <p class="text-sm font-semibold text-fg">{{ line.average !== null ? t(`learning.lists.results.tone.${gradeTone(line.average)}`) : t("learning.lists.grade.none") }}</p>
          <p class="text-xs text-muted">
            {{ t("learning.lists.results.studiedOf", { n: progress.byStudent[studentId] ?? 0, of: list.topics.length }) }} ·
            {{ t("learning.lists.results.gradedCount", { n: line.graded }, line.graded) }}
          </p>
        </div>
      </div>
      <ul class="flex flex-col divide-y divide-line rounded-[10px] border border-line">
        <li v-for="row in topics" :key="row.topic.id">
          <button type="button" class="pressable flex w-full items-center gap-3 px-3 py-2.5 text-left hover:bg-highlight" @click="openCell(row.topic.id)">
            <span class="grid h-5 min-w-5 shrink-0 place-items-center rounded-[6px] bg-surface-2 px-1 text-[11px] font-semibold text-muted tabular-nums dark:bg-surface-3">{{ row.topic.number }}</span>
            <span class="min-w-0 flex-1">
              <span class="block truncate text-sm text-fg">{{ row.topic.title }}</span>
              <span class="block text-xs text-muted">{{ row.standing ? dottedDay(row.standing.studied_on) : t("learning.lists.results.notYet") }}</span>
            </span>
            <GradeBadge v-if="row.standing?.grade != null" :grade="row.standing.grade" size="md" />
            <span v-else-if="row.standing" class="grid size-8 place-items-center rounded-[8px] bg-success-soft text-success"><Check :size="16" :stroke-width="3" aria-hidden="true" /></span>
            <Circle v-else :size="16" class="mx-2 text-line-strong" aria-hidden="true" />
          </button>
        </li>
      </ul>
    </div>
  </UiDialog>
</template>
