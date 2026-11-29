<script setup lang="ts">
/**
 * Open alerts, sliding in at the top of the live view (docs/KOZ.md §5.8, §7): amber for a queue,
 * red for customers waiting with nobody at the counter, each with its timer running, the people
 * waiting and the longest wait right now, who said "Men boraman", and buttons to look at the camera
 * or open the video. Nobody at the counter comes first.
 */
import { Check, Hand, Play, ScanEye, UsersRound } from "@lucide/vue";
import { computed } from "vue";
import { useI18n } from "vue-i18n";

import UiButton from "@/components/UiButton.vue";

import { useSecondClock } from "../lib/clock";
import { alertWeight } from "../lib/look";
import { formatClock, tickingWait } from "../lib/tracks";
import type { Alert, LiveCamera } from "../types";

const props = withDefaults(
  defineProps<{
    alerts: Alert[];
    cameras?: LiveCamera[];
    liveAt?: number;
    canVideo?: boolean;
    size?: "page" | "tv";
    /** Show the camera button (not on the TV). */
    actions?: boolean;
    /** Side by side in one row, one line each: the wall of many cameras needs the screen. */
    dense?: boolean;
  }>(),
  { cameras: () => [], liveAt: 0, canVideo: false, size: "page", actions: true, dense: false },
);

const emit = defineEmits<{ look: [cameraId: number]; video: [alert: Alert] }>();

const { t } = useI18n();
const clock = useSecondClock();

const shown = computed(() =>
  props.alerts
    .filter((alert) => alert.state === "open" && alert.kind !== "agent_offline")
    .sort((a, b) => alertWeight(a.kind) - alertWeight(b.kind) || a.started_at.localeCompare(b.started_at))
    .slice(0, 3)
    .map((alert) => {
      const camera = props.cameras.find((c) => c.id === alert.camera?.id);
      const waiting = camera?.queue ?? alert.peak_queue ?? 0;
      const wait = camera?.wait_s ? tickingWait(camera.wait_s, props.liveAt, clock.value) : alert.peak_wait_s;
      const since = Math.max(0, Math.floor((clock.value - new Date(alert.started_at).getTime()) / 1000));
      // Side by side there is room for the camera, not the branch (it is the page's branch).
      const where = alert.camera ? (props.dense ? alert.camera.name : `${alert.camera.name} (${alert.branch.name})`) : alert.branch.name;
      return {
        alert,
        title: `${t(`vision.alert.kind.${alert.kind}`)} · ${where}`,
        body:
          alert.kind === "unattended"
            ? t("vision.banner.unattendedBody", { n: waiting, wait: formatClock(wait ?? 0) })
            : t("vision.banner.queueBody", { n: waiting, wait: formatClock(wait ?? 0) }),
        since: formatClock(since),
      };
    }),
);
</script>

<template>
  <TransitionGroup tag="div" name="koz-banner" :class="[dense ? 'grid gap-2 md:grid-cols-2 xl:grid-cols-3' : 'flex flex-col', size === 'tv' ? 'gap-3' : 'gap-2']" role="status" aria-live="polite">
    <article
      v-for="item in shown"
      :key="item.alert.id"
      :class="['koz-banner relative flex items-center overflow-hidden', dense ? 'min-w-0 gap-3 rounded-[14px] px-3 py-2' : 'flex-wrap gap-x-4 gap-y-2 rounded-[16px] px-4 py-3']"
      :data-kind="item.alert.kind"
      :data-size="size"
      :data-dense="dense || undefined"
      :data-alert="item.alert.id"
    >
      <span class="koz-banner-sweep pointer-events-none absolute inset-0" aria-hidden="true" />
      <span class="koz-banner-icon relative grid shrink-0 place-items-center rounded-full" aria-hidden="true">
        <Hand v-if="item.alert.kind === 'unattended'" :size="18" class="koz-banner-glyph" />
        <UsersRound v-else :size="18" class="koz-banner-glyph" />
      </span>
      <div class="relative min-w-0 flex-1">
        <h3 class="koz-banner-title truncate font-semibold">{{ item.title }}</h3>
        <p class="koz-banner-body truncate">{{ item.body }}</p>
      </div>
      <div :class="['relative flex min-w-0 items-center', dense ? 'shrink-0 gap-1.5' : 'flex-wrap gap-2 max-sm:w-full sm:shrink-0']">
        <span v-if="item.alert.acknowledged_by" class="koz-banner-chip inline-flex max-w-[16rem] items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold">
          <Check :size="13" class="shrink-0" /><span class="truncate">{{ t("vision.banner.going", { name: item.alert.acknowledged_by.name }) }}</span>
        </span>
        <span class="koz-banner-timer inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 font-semibold tabular-nums" :aria-label="t('vision.banner.since', { time: item.since })">
          <span class="koz-banner-dot size-1.5 rounded-full" aria-hidden="true" />{{ item.since }}
        </span>
        <template v-if="actions && size !== 'tv' && dense">
          <button v-if="item.alert.camera" type="button" class="koz-banner-mini" :aria-label="t('vision.banner.look')" :title="t('vision.banner.look')" @click="emit('look', item.alert.camera.id)"><ScanEye :size="15" /></button>
          <button v-if="canVideo && item.alert.camera" type="button" class="koz-banner-mini" :aria-label="t('vision.video')" :title="t('vision.video')" @click="emit('video', item.alert)"><Play :size="15" /></button>
        </template>
        <template v-else-if="actions && size !== 'tv'">
          <UiButton v-if="item.alert.camera" size="sm" variant="secondary" :icon="ScanEye" @click="emit('look', item.alert.camera.id)">{{ t("vision.banner.look") }}</UiButton>
          <UiButton v-if="canVideo && item.alert.camera" size="sm" variant="secondary" :icon="Play" @click="emit('video', item.alert)">{{ t("vision.video") }}</UiButton>
        </template>
      </div>
    </article>
  </TransitionGroup>
</template>

<style scoped>
.koz-banner {
  --tone: #d98a1c;
  --tone-soft: #fff2d9;
  --tone-ink: #7a4a05;
  background: color-mix(in srgb, var(--tone-soft) 92%, var(--c-surface));
  border: 1px solid color-mix(in srgb, var(--tone) 45%, transparent);
  color: var(--tone-ink);
  box-shadow: 0 10px 28px -16px color-mix(in srgb, var(--tone) 70%, transparent);
}
.koz-banner[data-kind="unattended"] {
  --tone: #d9452e;
  --tone-soft: #ffe7e1;
  --tone-ink: #7c1f10;
}
[data-theme="dark"] .koz-banner {
  --tone-soft: #3a2a0f;
  --tone-ink: #ffd99a;
}
[data-theme="dark"] .koz-banner[data-kind="unattended"] {
  --tone-soft: #3d1711;
  --tone-ink: #ffc2b5;
}
/* Dense: one line each, side by side. */
.koz-banner[data-dense] .koz-banner-icon {
  width: 1.75rem;
  height: 1.75rem;
}
.koz-banner[data-dense] .koz-banner-title {
  font-size: 0.8125rem;
  line-height: 1.15rem;
}
.koz-banner[data-dense] .koz-banner-body {
  font-size: 0.75rem;
  line-height: 1rem;
}
.koz-banner[data-dense] .koz-banner-timer {
  padding: 0.125rem 0.5rem;
  font-size: 0.75rem;
}
/* Dense on the TV: still read from across the room. */
.koz-banner[data-dense][data-size="tv"] .koz-banner-title {
  font-size: 1.125rem;
  line-height: 1.5rem;
}
.koz-banner[data-dense][data-size="tv"] .koz-banner-body {
  font-size: 0.95rem;
  line-height: 1.3rem;
}
.koz-banner[data-dense][data-size="tv"] .koz-banner-timer {
  font-size: 1rem;
}
.koz-banner-mini {
  display: grid;
  width: 1.75rem;
  height: 1.75rem;
  place-items: center;
  border-radius: 999px;
  color: inherit;
  background: color-mix(in srgb, var(--tone) 16%, transparent);
  transition: background 0.15s ease;
}
.koz-banner-mini:hover {
  background: color-mix(in srgb, var(--tone) 28%, transparent);
}
.koz-banner-mini:focus-visible {
  outline: 2px solid var(--tone);
  outline-offset: 1px;
}
.koz-banner-sweep {
  background: linear-gradient(105deg, transparent 20%, color-mix(in srgb, var(--tone) 14%, transparent) 45%, transparent 70%);
  background-size: 250% 100%;
  animation: koz-sweep 3.2s ease-in-out infinite;
}
@keyframes koz-sweep {
  from {
    background-position: 130% 0;
  }
  to {
    background-position: -130% 0;
  }
}
.koz-banner-icon {
  width: 2.25rem;
  height: 2.25rem;
  background: var(--tone);
  color: #fff;
  box-shadow: 0 0 0 0 color-mix(in srgb, var(--tone) 55%, transparent);
  animation: koz-ping 1.8s ease-out infinite;
}
@keyframes koz-ping {
  70% {
    box-shadow: 0 0 0 10px color-mix(in srgb, var(--tone) 0%, transparent);
  }
}
.koz-banner-title {
  font-size: var(--text-base);
  line-height: 1.3;
}
.koz-banner-body {
  font-size: var(--text-sm);
  opacity: 0.85;
}
.koz-banner-chip {
  background: color-mix(in srgb, var(--c-success) 16%, var(--c-surface));
  color: var(--c-success);
}
.koz-banner-timer {
  background: color-mix(in srgb, var(--tone) 16%, transparent);
  font-size: var(--text-sm);
}
.koz-banner-dot {
  background: var(--tone);
}
/* The TV's banner is read from across the room; on a phone it stays the page's size. */
@media (min-width: 768px) {
  .koz-banner[data-size="tv"] {
    padding: 1.25rem 1.5rem;
    border-radius: 22px;
  }
  .koz-banner[data-size="tv"] .koz-banner-icon {
    width: 3.5rem;
    height: 3.5rem;
  }
  .koz-banner[data-size="tv"] .koz-banner-glyph {
    width: 26px;
    height: 26px;
  }
  .koz-banner[data-size="tv"] .koz-banner-title {
    font-size: 1.75rem;
  }
  .koz-banner[data-size="tv"] .koz-banner-body {
    font-size: 1.25rem;
  }
  .koz-banner[data-size="tv"] .koz-banner-timer {
    font-size: 1.5rem;
    padding: 0.4rem 1rem;
  }
}
.koz-banner[data-size="tv"] .koz-banner-title,
.koz-banner[data-size="tv"] .koz-banner-body {
  white-space: normal;
}
.koz-banner-enter-active,
.koz-banner-leave-active {
  transition:
    opacity 0.32s var(--ease-out),
    transform 0.42s var(--ease-out);
}
.koz-banner-enter-from,
.koz-banner-leave-to {
  opacity: 0;
  transform: translateY(-12px) scale(0.985);
}
:root[data-motion="reduced"] .koz-banner-sweep,
:root[data-motion="reduced"] .koz-banner-icon {
  animation: none;
}
:root[data-motion="reduced"] .koz-banner-enter-active,
:root[data-motion="reduced"] .koz-banner-leave-active {
  transition: opacity 80ms linear;
}
</style>
