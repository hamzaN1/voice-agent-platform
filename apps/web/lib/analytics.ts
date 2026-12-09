"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, unwrap, type Schemas } from "@/lib/api/client";

export type Analysis = Schemas["AnalysisOut"];
export type Criterion = Schemas["Criterion"];
export type Webhook = Schemas["WebhookOut"];
export type Delivery = Schemas["DeliveryOut"];
export type RecordingSettings = Schemas["RecordingSettings"];

export type Dashboard = {
  days: number;
  conversations: number;
  minutes: number;
  avg_duration_s: number | null;
  outcomes: Record<string, number>;
  qa_avg: number | null;
  qa_count: number;
  unbacked_promises: number;
  ttfa_p50_ms: number | null;
  ttfa_p95_ms: number | null;
  ttfa_turns: number;
  sentiment: Record<string, number>;
  top_intents: [string, number][];
  top_labels: [string, number][];
  series: ({ date: string; total: number } & Record<string, number | string>)[];
  employees: { employee: string; calls: number; booked: number; minutes: number; qa_avg: number | null }[];
};

export type Usage = {
  period_start: string;
  channels: Record<string, { conversations: number; minutes: number }>;
  analyses: number;
  simulation_runs: number;
  messages_and_leads: number;
  knowledge_documents: number;
  knowledge_passages: number;
};

export const akeys = {
  analysis: (slug: string, id: string) => ["ws", slug, "conversations", id, "analysis"] as const,
  dashboard: (slug: string, days: number, sims: boolean) => ["ws", slug, "dashboard", days, sims] as const,
  usage: (slug: string) => ["ws", slug, "usage"] as const,
  rubric: (slug: string) => ["ws", slug, "qa-rubric"] as const,
  recording: (slug: string) => ["ws", slug, "recording-settings"] as const,
  webhooks: (slug: string) => ["ws", slug, "webhooks"] as const,
  deliveries: (slug: string, id: string) => ["ws", slug, "webhooks", id, "deliveries"] as const,
};

const p = (slug: string) => ({ params: { path: { slug } } });

export function useAnalysis(slug: string, id: string, ended: boolean) {
  return useQuery({
    queryKey: akeys.analysis(slug, id),
    queryFn: () =>
      unwrap(
        api.GET("/api/w/{slug}/conversations/{conversation_id}/analysis", {
          params: { path: { slug, conversation_id: id } },
        }),
      ),
    enabled: ended,
    // Written shortly after the call ends.
    refetchInterval: (q) => (ended && (!q.state.data || q.state.data.status === "pending") ? 3000 : false),
  });
}

export function useDashboard(slug: string, days: number, sims: boolean) {
  return useQuery({
    queryKey: akeys.dashboard(slug, days, sims),
    queryFn: async () =>
      (await unwrap(
        api.GET("/api/w/{slug}/dashboard", { params: { path: { slug }, query: { days, include_simulations: sims } } }),
      )) as unknown as Dashboard,
  });
}

export function useUsage(slug: string) {
  return useQuery({
    queryKey: akeys.usage(slug),
    queryFn: async () => (await unwrap(api.GET("/api/w/{slug}/usage", p(slug)))) as unknown as Usage,
  });
}

export function useRubric(slug: string) {
  return useQuery({ queryKey: akeys.rubric(slug), queryFn: () => unwrap(api.GET("/api/w/{slug}/qa-rubric", p(slug))) });
}

export function useRecordingSettings(slug: string) {
  return useQuery({
    queryKey: akeys.recording(slug),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/recording-settings", p(slug))),
  });
}

export function useWebhooks(slug: string, enabled: boolean) {
  return useQuery({
    queryKey: akeys.webhooks(slug),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/webhooks", p(slug))),
    enabled,
  });
}

export function useDeliveries(slug: string, id: string | null) {
  return useQuery({
    queryKey: akeys.deliveries(slug, id ?? ""),
    queryFn: () =>
      unwrap(api.GET("/api/w/{slug}/webhooks/{hook_id}/deliveries", { params: { path: { slug, hook_id: id ?? "" } } })),
    enabled: !!id,
    refetchInterval: (q) => (q.state.data?.some((d) => d.status === "pending") ? 3000 : false),
  });
}

export function useAnalyticsActions(slug: string) {
  const qc = useQueryClient();
  const inv = (key: readonly unknown[]) => () => qc.invalidateQueries({ queryKey: key });
  return {
    reanalyze: useMutation({
      mutationFn: (id: string) =>
        unwrap(
          api.POST("/api/w/{slug}/conversations/{conversation_id}/analysis", {
            params: { path: { slug, conversation_id: id } },
          }),
        ),
      onSuccess: (_d, id) => qc.invalidateQueries({ queryKey: akeys.analysis(slug, id) }),
    }),
    toScenario: useMutation({
      mutationFn: (v: { id: string; suite_id: string }) =>
        unwrap(
          api.POST("/api/w/{slug}/conversations/{conversation_id}/scenario", {
            params: { path: { slug, conversation_id: v.id } },
            body: { suite_id: v.suite_id },
          }),
        ),
      onSuccess: () => qc.invalidateQueries({ queryKey: ["ws", slug, "employees"] }),
    }),
    saveRubric: useMutation({
      mutationFn: (criteria: Criterion[]) =>
        unwrap(api.PUT("/api/w/{slug}/qa-rubric", { ...p(slug), body: { criteria } })),
      onSuccess: inv(akeys.rubric(slug)),
    }),
    resetRubric: useMutation({
      mutationFn: () => unwrap(api.DELETE("/api/w/{slug}/qa-rubric", p(slug))),
      onSuccess: inv(akeys.rubric(slug)),
    }),
    saveRecording: useMutation({
      mutationFn: (body: RecordingSettings) => unwrap(api.PUT("/api/w/{slug}/recording-settings", { ...p(slug), body })),
      onSuccess: inv(akeys.recording(slug)),
    }),
    createHook: useMutation({
      mutationFn: (body: Schemas["WebhookIn"]) => unwrap(api.POST("/api/w/{slug}/webhooks", { ...p(slug), body })),
      onSuccess: inv(akeys.webhooks(slug)),
    }),
    updateHook: useMutation({
      mutationFn: (v: { id: string; body: Schemas["WebhookPatch"] }) =>
        unwrap(api.PATCH("/api/w/{slug}/webhooks/{hook_id}", { params: { path: { slug, hook_id: v.id } }, body: v.body })),
      onSuccess: inv(akeys.webhooks(slug)),
    }),
    rotateHook: useMutation({
      mutationFn: (id: string) =>
        unwrap(api.POST("/api/w/{slug}/webhooks/{hook_id}/rotate-secret", { params: { path: { slug, hook_id: id } } })),
    }),
    deleteHook: useMutation({
      mutationFn: (id: string) =>
        unwrap(api.DELETE("/api/w/{slug}/webhooks/{hook_id}", { params: { path: { slug, hook_id: id } } })),
      onSuccess: inv(akeys.webhooks(slug)),
    }),
    testHook: useMutation({
      mutationFn: (id: string) =>
        unwrap(api.POST("/api/w/{slug}/webhooks/{hook_id}/test", { params: { path: { slug, hook_id: id } } })),
      onSuccess: (_d, id) => qc.invalidateQueries({ queryKey: akeys.deliveries(slug, id) }),
    }),
    redeliver: useMutation({
      mutationFn: (id: string) =>
        unwrap(
          api.POST("/api/w/{slug}/webhook-deliveries/{delivery_id}/redeliver", {
            params: { path: { slug, delivery_id: id } },
          }),
        ),
      onSuccess: () => qc.invalidateQueries({ queryKey: ["ws", slug, "webhooks"] }),
    }),
  };
}

// Fixed order (color follows the outcome, never its rank). Validated palette slots 1-6.
export const OUTCOME_SERIES = [
  { key: "booked", label: "Booked", color: "var(--series-1)" },
  { key: "message", label: "Message", color: "var(--series-2)" },
  { key: "lead", label: "Lead", color: "var(--series-3)" },
  { key: "transferred", label: "Transferred", color: "var(--series-4)" },
  { key: "cancelled", label: "Cancelled", color: "var(--series-5)" },
  { key: "answered", label: "Answered", color: "var(--series-6)" },
] as const;
