/**
 * One camera's pictures for the live view, whichever way they come: straight from the Ko‘z box on
 * this PC when it streams that camera (docs/KOZ.md §12, `useBoxDirect`), else relayed through
 * Daybook (§6.3, `useFramePoll`). The answer has the same shape either way, so the picture looks
 * the same; from the box it is only smoother (8–15 frames a second instead of 2) and carries a
 * little more (how long each person has been in view, the entrance counts).
 */
import { useDocumentVisibility } from "@vueuse/core";
import { computed, onScopeDispose, ref, shallowRef, toValue, watch, type MaybeRefOrGetter } from "vue";

import type { ShownFrame } from "../types";
import { useBoxDirect, type DirectFrame, type Tier } from "./useBoxDirect";
import { useFramePoll, type FrameStatus } from "./useFramePoll";

/** No frame from the box for this long: the camera is waiting (the picture goes). */
const DIRECT_KEEP_MS = 6_000;

export function shownFromDirect(frame: DirectFrame): ShownFrame {
  const { meta } = frame;
  return {
    at: meta.at,
    w: meta.w,
    h: meta.h,
    people: meta.people,
    // Read only by an <img>: a canvas decodes the blob and no URL is made.
    get src() {
      return frame.src;
    },
    blob: frame.blob,
    direct: { seq: meta.seq, analysed: meta.analysed, fps: meta.fps ?? null, entered: meta.entered_today ?? null, exited: meta.exited_today ?? null },
  };
}

export function useLiveFrames(
  cameraId: MaybeRefOrGetter<number | null>,
  options: { interval?: MaybeRefOrGetter<number>; enabled?: MaybeRefOrGetter<boolean>; tier?: MaybeRefOrGetter<Tier> } = {},
) {
  const hub = useBoxDirect();
  const visibility = useDocumentVisibility();
  const key = computed(() => {
    const id = toValue(cameraId);
    return hub && id ? (hub.keys.value.get(id) ?? null) : null;
  });
  const direct = computed(() => key.value !== null);
  const wanted = computed(() => (toValue(options.enabled) ?? true) && visibility.value !== "hidden");

  const relay = useFramePoll(cameraId, { interval: options.interval, enabled: () => wanted.value && !direct.value });

  const directFrame = shallowRef<ShownFrame | null>(null);
  const directAt = ref(0);
  const directGap = ref<number | null>(null);
  const directStatus = ref<FrameStatus>("idle");
  let unsubscribe: (() => void) | null = null;
  let keepTimer: ReturnType<typeof setTimeout> | undefined;

  function keep(): void {
    clearTimeout(keepTimer);
    keepTimer = setTimeout(() => {
      directFrame.value = null;
      directStatus.value = "waiting";
    }, DIRECT_KEEP_MS);
  }

  watch(
    [key, wanted, () => toValue(options.tier) ?? "wall"],
    ([next, on, tier], previous) => {
      unsubscribe?.();
      unsubscribe = null;
      clearTimeout(keepTimer);
      if (next !== previous?.[0]) {
        directFrame.value = null;
        directGap.value = null;
        directStatus.value = "idle";
      }
      if (!next || !on || !hub) return;
      if (!directFrame.value) directStatus.value = "connecting";
      keep();
      unsubscribe = hub.subscribe(next, tier, (frame) => {
        directFrame.value = shownFromDirect(frame);
        directAt.value = frame.receivedAt;
        directGap.value = frame.gap;
        directStatus.value = "live";
        keep();
      });
    },
    { immediate: true },
  );
  onScopeDispose(() => {
    unsubscribe?.();
    clearTimeout(keepTimer);
  });

  // The relay's base64 as a data: URL, once per frame.
  const relayFrame = computed<ShownFrame | null>(() => {
    const frame = relay.frame.value;
    return frame ? { at: frame.at, w: frame.w, h: frame.h, people: frame.people, src: `data:image/jpeg;base64,${frame.image_b64}` } : null;
  });

  return {
    key,
    direct,
    frame: computed(() => (direct.value ? directFrame.value : relayFrame.value)),
    receivedAt: computed(() => (direct.value ? directAt.value : relay.receivedAt.value)),
    interval: computed(() => (direct.value ? directGap.value : relay.interval.value)),
    status: computed<FrameStatus>(() => (direct.value ? directStatus.value : relay.status.value)),
    active: computed(() => (direct.value ? wanted.value : relay.active.value)),
  };
}
