<script setup lang="ts">
/**
 * Grading a whole topic at once, the way a teacher goes down the class after a lesson: pick the
 * topic and the day, tap each student's grade (or "everyone 5" and fix the few), write them all.
 * Students who already have a line for the topic show it and are skipped. Every line is written,
 * or none is (the server checks the whole batch). On a phone it is a bottom sheet with
 * thumb-sized buttons.
 */
import { CircleCheck, Users } from "@lucide/vue";
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";

import { isApiError, unshownFieldError } from "@/api/http";
import DatePicker from "@/components/DatePicker.vue";
import FormField from "@/components/FormField.vue";
import InlineAlert from "@/components/InlineAlert.vue";
import SelectBox from "@/components/SelectBox.vue";
import UiButton from "@/components/UiButton.vue";
import UiDialog from "@/components/UiDialog.vue";
import { toast } from "@/components/useToast";
import { useCompanyId, useCompanyToday } from "@/stores/company";

import { learningApi, useApplyList } from "../api";
import { cellKey, cellsOf, dayMonth, GRADES, studentLine } from "../lists";
import type { StudyListDetail } from "../types";
import GradeBadge from "./GradeBadge.vue";
import GradePicker from "./GradePicker.vue";

const open = defineModel<boolean>("open", { default: false });
const props = defineProps<{ list: StudyListDetail; topicId?: number | null }>();

const { t } = useI18n();
const cid = useCompanyId();
const today = useCompanyToday();
const apply = useApplyList();

const topic = ref<number | null>(null);
const day = ref<string | null>(null);
const grades = ref<Record<number, number | null>>({});
const busy = ref(false);
const formError = ref<string | null>(null);
const dayError = ref<string | undefined>();

const cells = computed(() => cellsOf(props.list.marks));
const topicOptions = computed(() => props.list.topics.map((row) => ({ value: row.id, label: `${row.number}. ${row.title}` })));
/** The topic's students: who still needs a line, and who has one already. */
const rows = computed(() => {
  const all = props.list.students.map((student) => ({
    student,
    line: topic.value === null ? null : (cells.value.get(cellKey(topic.value, student.id))?.standing ?? null),
  }));
  // Who still needs a grade first; who already has a line after them.
  return [...all.filter((row) => !row.line), ...all.filter((row) => row.line)];
});
const waiting = computed(() => rows.value.filter((row) => !row.line));
const picked = computed(() => waiting.value.filter((row) => grades.value[row.student.id] != null));

/** The first topic someone still lacks: where a teacher usually carries on. */
function firstOpenTopic(): number | null {
  const found = props.list.topics.find((row) => props.list.students.some((student) => !cells.value.get(cellKey(row.id, student.id))?.standing));
  return found?.id ?? props.list.topics[0]?.id ?? null;
}

watch(
  open,
  (now) => {
    if (!now) return;
    topic.value = props.topicId ?? firstOpenTopic();
    day.value = today.value;
    grades.value = {};
    formError.value = null;
    dayError.value = undefined;
  },
  { immediate: true },
);
watch(topic, () => {
  grades.value = {};
  formError.value = null;
});

function everyone(grade: number): void {
  const next = { ...grades.value };
  for (const row of waiting.value) next[row.student.id] = grade;
  grades.value = next;
}
function clearAll(): void {
  grades.value = {};
}

async function save(): Promise<void> {
  if (busy.value || topic.value === null || !picked.value.length) return;
  formError.value = null;
  dayError.value = undefined;
  if (day.value && day.value > today.value) {
    dayError.value = t("learning.lists.mark.future");
    return;
  }
  busy.value = true;
  try {
    apply(
      await learningApi.markMany(cid.value, props.list.id, {
        topic_id: topic.value,
        ...(day.value ? { studied_on: day.value } : {}),
        items: picked.value.map((row) => ({ student_id: row.student.id, grade: grades.value[row.student.id] })),
      }),
    );
    toast.success(t("learning.lists.batch.done", { n: picked.value.length }, picked.value.length));
    open.value = false;
  } catch (error) {
    const fields = isApiError(error) ? error.fieldErrors : {};
    dayError.value = fields.studied_on?.[0];
    formError.value = unshownFieldError(error, ["studied_on"]);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <UiDialog v-model:open="open" :title="t('learning.lists.batch.title')" :description="t('learning.lists.batch.description')" size="lg" :dismissable="!busy">
    <div class="flex flex-col gap-4" data-testid="batch-dialog">
      <div class="grid gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,13rem)]">
        <FormField :label="t('learning.lists.topic.label')" required>
          <SelectBox v-model="topic" :options="topicOptions" data-testid="batch-topic" />
        </FormField>
        <FormField :label="t('learning.lists.mark.day')" :error="dayError" required>
          <DatePicker v-model="day" :max="today" />
        </FormField>
      </div>

      <InlineAlert v-if="formError" tone="danger" :description="formError" />

      <div v-if="waiting.length" class="flex flex-wrap items-center gap-2 rounded-[10px] bg-surface-2/60 px-3 py-2 text-sm dark:bg-surface-3/40">
        <Users :size="15" class="shrink-0 text-subtle" aria-hidden="true" />
        <span class="text-muted">{{ t("learning.lists.batch.everyone") }}</span>
        <button
          v-for="grade in [...GRADES].reverse().slice(0, 3)"
          :key="grade"
          type="button"
          class="pressable rounded-[8px] border border-line bg-surface px-2.5 py-1 text-sm font-semibold tabular-nums text-fg hover:border-line-strong"
          :data-everyone="grade"
          @click="everyone(grade)"
        >
          {{ grade }}
        </button>
        <button v-if="picked.length" type="button" class="pressable ml-auto rounded-[8px] px-2 py-1 text-xs font-medium text-muted hover:text-fg" @click="clearAll">
          {{ t("learning.lists.batch.clear") }}
        </button>
      </div>

      <ul class="-mx-1 flex flex-col divide-y divide-line" data-testid="batch-rows">
        <li v-for="row in rows" :key="row.student.id" class="flex flex-wrap items-center gap-x-3 gap-y-2 px-1 py-2.5" :data-batch-student="row.student.id">
          <div class="min-w-0 flex-1 basis-40">
            <p class="truncate text-sm font-medium text-fg">
              <span class="mr-1 text-xs text-subtle tabular-nums">{{ row.student.number }}.</span>{{ row.student.name }}
            </p>
            <p v-if="studentLine(row.student)" class="truncate text-xs text-muted">{{ studentLine(row.student) }}</p>
          </div>
          <div v-if="row.line" class="flex items-center gap-2 text-xs text-muted">
            <GradeBadge v-if="row.line.grade !== null" :grade="row.line.grade" size="sm" />
            <CircleCheck v-else :size="16" class="text-success" aria-hidden="true" />
            {{ t("learning.lists.batch.already", { day: dayMonth(row.line.studied_on) }) }}
          </div>
          <GradePicker v-else :model-value="grades[row.student.id] ?? null" size="sm" :label="row.student.name" @update:model-value="(value) => (grades = { ...grades, [row.student.id]: value })" />
        </li>
      </ul>
      <p v-if="!waiting.length && topic !== null" class="rounded-[10px] bg-success-soft px-3 py-2.5 text-sm font-medium text-success">{{ t("learning.lists.batch.allDone") }}</p>

      <p class="text-xs text-muted">{{ t("learning.lists.batch.warning") }}</p>
    </div>

    <template #footer>
      <UiButton variant="ghost" :disabled="busy" @click="open = false">{{ t("common.cancel") }}</UiButton>
      <UiButton variant="primary" :loading="busy" :disabled="!picked.length" data-testid="batch-save" @click="save">
        {{ picked.length ? t("learning.lists.batch.submit", { n: picked.length }, picked.length) : t("learning.lists.batch.submitEmpty") }}
      </UiButton>
    </template>
  </UiDialog>
</template>
