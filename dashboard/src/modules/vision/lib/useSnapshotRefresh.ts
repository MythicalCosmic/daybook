/**
 * "New picture" for a camera (docs/KOZ.md §6.4): asks the box for a fresh snapshot, then follows the
 * camera until its `snapshot_at` changes (the box sends it on its next turn: a second or two, longer
 * for a closed camera, §14.7), so the button visibly waits and the picture changes when it comes.
 * After 45 s it stops waiting and says the picture will still come.
 */
import { getCurrentScope, onScopeDispose, ref, toValue, watch, type MaybeRefOrGetter } from "vue";
import { useI18n } from "vue-i18n";

import { toast } from "@/components/useToast";
import { useCompanyId } from "@/stores/company";

import { requestSnapshot, useRefresh } from "../api";
import type { Camera } from "../types";

const POLL_MS = 2_000;
const GIVE_UP_MS = 45_000;

export function useSnapshotRefresh(camera: MaybeRefOrGetter<Camera>) {
  const { t } = useI18n();
  const companyId = useCompanyId();
  const refresh = useRefresh();
  const waiting = ref(false);
  let timer: ReturnType<typeof setTimeout> | undefined;
  let before: string | null = null;
  let until = 0;

  function stop(): void {
    clearTimeout(timer);
    timer = undefined;
    waiting.value = false;
  }

  function follow(): void {
    timer = setTimeout(() => {
      if (!waiting.value) return;
      if (Date.now() > until) {
        stop();
        toast.info(t("vision.snapshot.slow"));
        return;
      }
      refresh();
      follow();
    }, POLL_MS);
  }

  async function ask(): Promise<void> {
    if (waiting.value) return;
    const current = toValue(camera);
    before = current.snapshot_at;
    waiting.value = true;
    try {
      await requestSnapshot(companyId.value, current.id);
    } catch {
      // Shown by the HTTP layer.
      stop();
      return;
    }
    until = Date.now() + GIVE_UP_MS;
    follow();
  }

  watch(
    () => toValue(camera).snapshot_at,
    (at) => {
      if (!waiting.value || at === before) return;
      stop();
      toast.success(t("vision.snapshot.fresh"));
    },
  );
  watch(
    () => toValue(camera).id,
    () => stop(),
  );
  if (getCurrentScope()) onScopeDispose(() => clearTimeout(timer));

  return { waiting, ask };
}
