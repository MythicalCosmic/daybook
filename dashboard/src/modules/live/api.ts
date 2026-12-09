/**
 * `GET live/`: one company's whole day in one request (types.ts). The key starts with
 * `[companyId, "live"]`, so the pulse keys in index.ts refetch it when check-ins, tasks, readings or
 * sales move; while the day is today a 30 s fallback runs too (paused while the tab is hidden).
 * The previous answer stays on screen while a new one loads: nothing ever flashes.
 */
import { keepPreviousData, useQuery } from "@tanstack/vue-query";
import { computed, toValue, type MaybeRefOrGetter } from "vue";

import { http, ownerPath } from "@/api/http";
import { useCompanyId } from "@/stores/company";

import type { LivePayload } from "./types";

export const MODULE = "live";
/** Fallback refresh while the day shown is today; the pulse usually comes first. */
export const LIVE_REFRESH_MS = 30_000;

export interface LiveParams {
  /** "2026-12-10"; null for today. */
  date: string | null;
  branch: number | null;
}

export const liveKeys = {
  day: (companyId: number, params: LiveParams) => [companyId, MODULE, params.date ?? "today", params.branch ?? "all"] as const,
};

export function getLive(companyId: number, params: LiveParams, signal?: AbortSignal): Promise<LivePayload> {
  return http.get<LivePayload>(ownerPath(companyId, "live/"), { date: params.date ?? undefined, branch: params.branch ?? undefined }, { signal });
}

export function useLive(params: MaybeRefOrGetter<LiveParams>) {
  const companyId = useCompanyId();
  const query = useQuery({
    queryKey: computed(() => liveKeys.day(companyId.value, toValue(params))),
    queryFn: ({ signal }) => getLive(companyId.value, toValue(params), signal),
    enabled: computed(() => companyId.value > 0),
    placeholderData: keepPreviousData,
    staleTime: 10_000,
    refetchInterval: (q) => (q.state.data?.is_today ? LIVE_REFRESH_MS : false),
    refetchIntervalInBackground: false,
  });
  return query;
}
