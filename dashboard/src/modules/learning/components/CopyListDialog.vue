<script setup lang="ts">
/**
 * The next session of the same group: a new open list with this one's students, teacher, branch
 * and description (and its topics, if asked). Lines never carry over. The title starts as today's
 * date, the way these lists are usually named; the new list opens once made.
 */
import { Copy } from "@lucide/vue";
import { ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";

import { isApiError, unshownFieldError } from "@/api/http";
import CheckBox from "@/components/CheckBox.vue";
import FormField from "@/components/FormField.vue";
import InlineAlert from "@/components/InlineAlert.vue";
import TextInput from "@/components/TextInput.vue";
import UiButton from "@/components/UiButton.vue";
import UiDialog from "@/components/UiDialog.vue";
import { toast } from "@/components/useToast";
import { useCompanyId, useCompanyStore, useCompanyToday } from "@/stores/company";

import { learningApi, useApplyList } from "../api";
import { dottedDay } from "../lists";
import type { StudyListDetail } from "../types";

const open = defineModel<boolean>("open", { default: false });
const props = defineProps<{ list: StudyListDetail }>();

const { t } = useI18n();
const cid = useCompanyId();
const company = useCompanyStore();
const today = useCompanyToday();
const router = useRouter();
const apply = useApplyList();

const title = ref("");
const withTopics = ref(false);
const error = ref<string | undefined>();
const formError = ref<string | null>(null);
const busy = ref(false);

watch(
  open,
  (now) => {
    if (!now) return;
    title.value = dottedDay(today.value);
    withTopics.value = false;
    error.value = undefined;
    formError.value = null;
  },
  { immediate: true },
);

async function save(): Promise<void> {
  const text = title.value.trim();
  if (!text) {
    error.value = t("common.form.required");
    return;
  }
  if (busy.value) return;
  busy.value = true;
  try {
    const made = apply(await learningApi.copyList(cid.value, props.list.id, { title: text, with_topics: withTopics.value }));
    toast.success(t("learning.lists.copy.done"));
    open.value = false;
    await router.push(`/c/${company.currentId}/learning/lists/${made.id}`);
  } catch (failure) {
    error.value = isApiError(failure) ? failure.fieldErrors.title?.[0] : undefined;
    formError.value = unshownFieldError(failure, ["title"]);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <UiDialog v-model:open="open" :title="t('learning.lists.copy.title')" :description="t('learning.lists.copy.description', { n: list.students.length }, list.students.length)" :dismissable="!busy">
    <form class="flex flex-col gap-4" data-testid="copy-form" @submit.prevent="save">
      <InlineAlert v-if="formError" tone="danger" :description="formError" />
      <FormField :label="t('learning.lists.field.title')" :error="error" required>
        <TextInput v-model="title" :maxlength="200" autofocus />
      </FormField>
      <CheckBox v-model="withTopics" :label="t('learning.lists.copy.withTopics')" :description="t('learning.lists.copy.withTopicsHint', { n: list.topics.length }, list.topics.length)" />
      <button type="submit" class="hidden" tabindex="-1" aria-hidden="true" />
    </form>
    <template #footer>
      <UiButton variant="ghost" :disabled="busy" @click="open = false">{{ t("common.cancel") }}</UiButton>
      <UiButton variant="primary" :icon="Copy" :loading="busy" data-testid="copy-save" @click="save">{{ t("learning.lists.copy.submit") }}</UiButton>
    </template>
  </UiDialog>
</template>
