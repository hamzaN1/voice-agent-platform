"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, unwrap, type Schemas } from "@/lib/api/client";

export type Suite = Schemas["SuiteOut"];
export type Scenario = Schemas["Scenario"];
export type RunSummary = Schemas["RunSummary"];
export type Run = Schemas["RunOut"];
export type RunIn = Schemas["RunIn"];

export const skeys = {
  suites: (slug: string, emp: string) => ["ws", slug, "employees", emp, "suites"] as const,
  runs: (slug: string, suite: string) => ["ws", slug, "suites", suite, "runs"] as const,
  run: (slug: string, id: string) => ["ws", slug, "sim-runs", id] as const,
};

const active = (r?: { status: string } | null) => r?.status === "pending" || r?.status === "running";

export function useSuites(slug: string, employeeId: string) {
  return useQuery({
    queryKey: skeys.suites(slug, employeeId),
    queryFn: () =>
      unwrap(
        api.GET("/api/w/{slug}/employees/{employee_id}/suites", {
          params: { path: { slug, employee_id: employeeId } },
        }),
      ),
    refetchInterval: (q) => (q.state.data?.some((s) => active(s.last_run)) ? 2000 : false),
  });
}

export function useRuns(slug: string, suiteId: string) {
  return useQuery({
    queryKey: skeys.runs(slug, suiteId),
    queryFn: () =>
      unwrap(api.GET("/api/w/{slug}/suites/{suite_id}/runs", { params: { path: { slug, suite_id: suiteId } } })),
    refetchInterval: (q) => (q.state.data?.some(active) ? 2000 : false),
  });
}

export function useRun(slug: string, id: string | null) {
  return useQuery({
    queryKey: skeys.run(slug, id ?? ""),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/sim-runs/{run_id}", { params: { path: { slug, run_id: id ?? "" } } })),
    enabled: !!id,
    refetchInterval: (q) => (active(q.state.data) ? 2000 : false),
  });
}

export function useSimActions(slug: string, employeeId: string) {
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: ["ws", slug] });
  return {
    create: useMutation({
      mutationFn: (name: string) =>
        unwrap(
          api.POST("/api/w/{slug}/employees/{employee_id}/suites", {
            params: { path: { slug, employee_id: employeeId } },
            body: { name, starter: true },
          }),
        ),
      onSuccess: refresh,
    }),
    update: useMutation({
      mutationFn: (v: { id: string; name?: string; gate?: boolean }) =>
        unwrap(
          api.PATCH("/api/w/{slug}/suites/{suite_id}", {
            params: { path: { slug, suite_id: v.id } },
            body: { name: v.name ?? null, gate: v.gate ?? null },
          }),
        ),
      onSuccess: refresh,
    }),
    saveScenarios: useMutation({
      mutationFn: (v: { id: string; scenarios: Scenario[] }) =>
        unwrap(
          api.PUT("/api/w/{slug}/suites/{suite_id}/scenarios", {
            params: { path: { slug, suite_id: v.id } },
            body: { scenarios: v.scenarios },
          }),
        ),
      onSuccess: refresh,
    }),
    remove: useMutation({
      mutationFn: (id: string) =>
        unwrap(api.DELETE("/api/w/{slug}/suites/{suite_id}", { params: { path: { slug, suite_id: id } } })),
      onSuccess: refresh,
    }),
    run: useMutation({
      mutationFn: (v: { id: string; body: RunIn }) =>
        unwrap(
          api.POST("/api/w/{slug}/suites/{suite_id}/runs", { params: { path: { slug, suite_id: v.id } }, body: v.body }),
        ),
      onSuccess: refresh,
    }),
  };
}

export const OUTCOMES = ["booked", "cancelled", "transferred", "message", "lead", "answered"] as const;
export const SIM_TOOLS = [
  "check_availability",
  "book_appointment",
  "find_appointments",
  "cancel_appointment",
  "take_message",
  "save_lead",
  "transfer_call",
  "search_knowledge",
  "end_call",
] as const;

export function emptyScenario(): Scenario {
  return {
    name: "New scenario",
    persona: "A polite caller.",
    goal: "",
    facts: { name: "Jordan Lee", phone: "555-0142", extra: {} },
    script: [],
    interrupt: false,
    expect: {
      outcome: null,
      tools_called: [],
      tools_not_called: [],
      mentions: [],
      never_mentions: [],
      no_unbacked_promises: true,
      max_turns: 12,
    },
  };
}

export function ms(v: unknown): string {
  return typeof v === "number" ? `${Math.round(v)} ms` : "–";
}
