<script setup lang="ts">
/**
 * A list's results: the average grade, how much is graded and studied, how the grades spread
 * (5, 4, 3, below), the students ranked by their average with the topics each still lacks, and
 * every topic's average, so the teacher sees which one to go over again. Everything is read from
 * the lines the list holds now (a corrected line no longer counts).
 */
import { Award, BookOpenCheck, ChartColumn, ListChecks, Star } from "@lucide/vue";
import { computed } from "vue";
import { useI18n } from "vue-i18n";

import EmptyState from "@/components/EmptyState.vue";
import ProgressBar from "@/components/ProgressBar.vue";

import { GRADE_BAR_CLASSES, gradeTone, rankingOf, studentLine, type GradeSummary, type StudyProgress } from "../lists";
import type { StudyListDetail } from "../types";
import GradeBadge from "./GradeBadge.vue";

const props = defineProps<{ list: StudyListDetail; grades: GradeSummary; progress: StudyProgress }>();
const emit = defineEmits<{ openStudent: [studentId: number]; gradeTopic: [topicId: number] }>();
defineSlots<{ default?: () => unknown }>();

const { t } = useI18n();

const ranking = computed(() => rankingOf(props.list));
const excellent = computed(() => ranking.value.filter((row) => row.average !== null && row.average >= 4.75).length);
const spread = computed(() => {
  const max = Math.max(1, ...Object.values(props.grades.spread));
  return ([5, 4, 3, 2, 1] as const).map((grade) => ({ grade, count: props.grades.spread[grade], width: (props.grades.spread[grade] / max) * 100 }));
});
const topics = computed(() =>
  props.list.topics.map((topic) => ({
    topic,
    average: props.grades.byTopic[topic.id]?.average ?? null,
    studied: props.progress.byTopic[topic.id] ?? 0,
  })),
);
const PLACE_CLASSES: Record<number, string> = {
  1: "bg-[#f5c542] text-[#5c4300]",
  2: "bg-[#d5dae1] text-[#39424e]",
  3: "bg-[#e2a878] text-[#5a2f0c]",
};
</script>

<template>
  <div class="flex flex-col gap-4" data-testid="list-results">
    <div class="grid grid-cols-2 gap-3 lg:grid-cols-4">
      <div class="ui-card flex items-center gap-3 p-4">
        <GradeBadge v-if="grades.average !== null" :grade="grades.average" average size="lg" />
        <span v-else class="grid size-12 place-items-center rounded-[12px] bg-surface-2 text-subtle"><Star :size="20" aria-hidden="true" /></span>
        <div class="min-w-0">
          <p class="text-xs text-muted">{{ t("learning.lists.results.average") }}</p>
          <p class="text-sm font-semibold text-fg">{{ grades.average !== null ? t(`learning.lists.results.tone.${gradeTone(grades.average)}`) : "—" }}</p>
        </div>
      </div>
      <div class="ui-card p-4">
        <p class="flex items-center gap-1.5 text-xs text-muted"><ListChecks :size="14" aria-hidden="true" />{{ t("learning.lists.results.graded") }}</p>
        <p class="mt-1 text-2xl font-bold text-fg tabular-nums">{{ grades.graded }}<span class="text-base font-medium text-subtle"> / {{ progress.cells }}</span></p>
      </div>
      <div class="ui-card p-4">
        <p class="flex items-center gap-1.5 text-xs text-muted"><BookOpenCheck :size="14" aria-hidden="true" />{{ t("learning.lists.col.progress") }}</p>
        <p class="mt-1 text-2xl font-bold text-fg tabular-nums">{{ progress.percent }}<span class="text-base font-medium text-subtle"> %</span></p>
        <ProgressBar class="mt-2" size="sm" :value="progress.studied" :max="progress.cells || 1" tone="success" />
      </div>
      <div class="ui-card p-4">
        <p class="flex items-center gap-1.5 text-xs text-muted"><Award :size="14" aria-hidden="true" />{{ t("learning.lists.results.excellent") }}</p>
        <p class="mt-1 text-2xl font-bold text-fg tabular-nums">{{ excellent }}<span class="text-base font-medium text-subtle"> / {{ list.students.length }}</span></p>
      </div>
    </div>

    <div v-if="!grades.graded" class="ui-card">
      <EmptyState :icon="ChartColumn" size="sm" :title="t('learning.lists.results.emptyTitle')" :description="t('learning.lists.results.emptyBody')"><slot /></EmptyState>
    </div>

    <div class="grid gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <!-- The students, best average first. -->
      <section class="ui-card overflow-hidden" data-testid="results-ranking">
        <h2 class="border-b border-line px-4 py-3 text-sm font-semibold text-fg">{{ t("learning.lists.results.ranking") }}</h2>
        <ol class="divide-y divide-line">
          <li v-for="row in ranking" :key="row.student.id">
            <button type="button" class="pressable flex w-full items-center gap-3 px-4 py-3 text-left hover:bg-highlight" @click="emit('openStudent', row.student.id)">
              <span
                :class="['grid size-7 shrink-0 place-items-center rounded-full text-xs font-bold tabular-nums', row.place && PLACE_CLASSES[row.place] ? PLACE_CLASSES[row.place] : 'bg-surface-2 text-muted dark:bg-surface-3']"
              >
                {{ row.place ?? "–" }}
              </span>
              <span class="min-w-0 flex-1">
                <span class="block truncate text-sm font-medium text-fg">{{ row.student.name }}</span>
                <span class="block truncate text-xs text-muted">
                  {{ t("learning.lists.results.studiedOf", { n: row.studied, of: list.topics.length }) }}<template v-if="studentLine(row.student)"> · {{ studentLine(row.student) }}</template>
                </span>
                <span v-if="row.missing.length && row.missing.length < list.topics.length" class="mt-1 block truncate text-[11px] text-warning">
                  {{ t("learning.lists.results.missing", { topics: row.missing.map((topic) => `${topic.number}. ${topic.title}`).join(", ") }) }}
                </span>
              </span>
              <GradeBadge v-if="row.average !== null" :grade="row.average" average size="md" />
              <span v-else class="text-xs text-subtle">{{ t("learning.lists.grade.none") }}</span>
            </button>
          </li>
        </ol>
      </section>

      <div class="flex flex-col gap-4">
        <!-- How the grades spread. -->
        <section class="ui-card p-4" data-testid="results-spread">
          <h2 class="mb-3 text-sm font-semibold text-fg">{{ t("learning.lists.results.spread") }}</h2>
          <ul class="flex flex-col gap-2">
            <li v-for="row in spread" :key="row.grade" class="flex items-center gap-3 text-sm">
              <GradeBadge :grade="row.grade" size="sm" />
              <span class="h-2.5 flex-1 overflow-hidden rounded-full bg-surface-2 dark:bg-surface-3">
                <span :class="['block h-full rounded-full transition-[width]', GRADE_BAR_CLASSES[gradeTone(row.grade)]]" :style="{ width: `${row.width}%` }" />
              </span>
              <span class="w-8 text-right text-xs text-muted tabular-nums">{{ row.count }}</span>
            </li>
          </ul>
        </section>

        <!-- Each topic's average: which one to go over again. -->
        <section class="ui-card overflow-hidden" data-testid="results-topics">
          <h2 class="border-b border-line px-4 py-3 text-sm font-semibold text-fg">{{ t("learning.lists.results.topics") }}</h2>
          <ul class="divide-y divide-line">
            <li v-for="row in topics" :key="row.topic.id">
              <button type="button" class="pressable flex w-full items-center gap-3 px-4 py-2.5 text-left hover:bg-highlight" @click="emit('gradeTopic', row.topic.id)">
                <span class="grid h-5 min-w-5 shrink-0 place-items-center rounded-[6px] bg-surface-2 px-1 text-[11px] font-semibold text-muted tabular-nums dark:bg-surface-3">{{ row.topic.number }}</span>
                <span class="min-w-0 flex-1">
                  <span class="block truncate text-sm text-fg">{{ row.topic.title }}</span>
                  <span class="block text-xs text-muted tabular-nums">{{ row.studied }}/{{ list.students.length }}</span>
                </span>
                <GradeBadge v-if="row.average !== null" :grade="row.average" average size="sm" />
              </button>
            </li>
          </ul>
        </section>
      </div>
    </div>
  </div>
</template>
