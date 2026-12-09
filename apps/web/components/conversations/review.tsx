"use client";

import { Check, CircleSlash, Copy, FlaskConical, Minus, RefreshCw, TriangleAlert, X } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { NativeSelect } from "@/components/ui/input";
import { Dialog, Skeleton, Spinner } from "@/components/ui/misc";
import { useCurrentWorkspace } from "@/components/workspace/context";
import { useAnalysis, useAnalyticsActions } from "@/lib/analytics";
import type { Conversation } from "@/lib/employees";
import { atLeast, toastError } from "@/lib/queries";
import { useSuites } from "@/lib/sims";

const VERDICT = {
  met: { icon: Check, cls: "text-success", label: "Met" },
  partly: { icon: Minus, cls: "text-warning", label: "Partly" },
  not_met: { icon: X, cls: "text-destructive", label: "Not met" },
  "n/a": { icon: CircleSlash, cls: "text-muted-foreground", label: "N/A" },
} as const;

export function Recording({ c }: { c: Conversation }) {
  const ws = useCurrentWorkspace();
  if (!c.recording_path || !c.ended_at) return null;
  return (
    <Card className="mb-6 flex flex-wrap items-center gap-3 p-4">
      <span className="text-sm font-medium">Recording</span>
      <audio
        controls
        preload="none"
        className="h-9 min-w-64 flex-1"
        src={`/api/w/${ws.slug}/conversations/${c.id}/recording`}
      />
      <span className="text-xs text-muted-foreground">Stereo: caller left, employee right</span>
    </Card>
  );
}

export function Review({ c }: { c: Conversation }) {
  const ws = useCurrentWorkspace();
  const q = useAnalysis(ws.slug, c.id, !!c.ended_at);
  const actions = useAnalyticsActions(ws.slug);
  const canEdit = atLeast(ws.role, "editor");
  const [toSuite, setToSuite] = useState(false);
  if (!c.ended_at) return null;
  const a = q.data;
  return (
    <Card className="mb-6">
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-2">
        <div>
          <CardTitle>Review</CardTitle>
          <CardDescription>
            {!a || a.status === "pending"
              ? "Analysing the call…"
              : a.model
                ? `Written by ${a.model} after the call.`
                : "Checks run after the call."}
          </CardDescription>
        </div>
        {canEdit && (
          <div className="flex gap-2">
            {c.employee_id && (
              <Button variant="outline" size="sm" onClick={() => setToSuite(true)}>
                <FlaskConical /> Add to simulations
              </Button>
            )}
            <Button
              variant="outline"
              size="sm"
              disabled={actions.reanalyze.isPending}
              onClick={() =>
                actions.reanalyze.mutate(c.id, { onSuccess: () => toast.success("Analysis queued"), onError: toastError })
              }
            >
              <RefreshCw /> Analyse again
            </Button>
          </div>
        )}
      </CardHeader>
      <CardContent className="grid gap-5">
        {!a ? (
          <Skeleton className="h-24" />
        ) : (
          <>
            {a.error && <p className="rounded-md bg-muted px-3 py-2 text-sm text-muted-foreground">{a.error}</p>}
            {a.summary && (
              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <h3 className="mb-1 text-xs font-medium text-muted-foreground">Summary</h3>
                  <p className="text-sm">{a.summary}</p>
                </div>
                {a.crm_note && (
                  <div>
                    <h3 className="mb-1 flex items-center gap-2 text-xs font-medium text-muted-foreground">
                      CRM note
                      <button
                        type="button"
                        aria-label="Copy CRM note"
                        className="hover:text-foreground"
                        onClick={() => navigator.clipboard.writeText(a.crm_note ?? "").then(() => toast.success("Copied"))}
                      >
                        <Copy className="size-3.5" />
                      </button>
                    </h3>
                    <p className="whitespace-pre-line text-sm">{a.crm_note}</p>
                  </div>
                )}
              </div>
            )}
            {(a.intent || a.sentiment || a.labels.length > 0) && (
              <div className="flex flex-wrap gap-1.5">
                {a.intent && <Badge>{a.intent.replace(/_/g, " ")}</Badge>}
                {a.sentiment && <Badge variant="outline">{a.sentiment}</Badge>}
                {a.labels.map((l) => (
                  <Badge key={l} variant="outline">
                    {l.replace(/_/g, " ")}
                  </Badge>
                ))}
              </div>
            )}
            <Promises a={a} />
            {a.scorecard.length > 0 && (
              <div>
                <h3 className="mb-2 flex items-baseline gap-2 text-xs font-medium text-muted-foreground">
                  QA scorecard
                  {a.qa_score != null && <span className="text-base font-semibold text-foreground">{a.qa_score}</span>}
                </h3>
                <ul className="grid gap-1.5 text-sm">
                  {a.scorecard.map((r) => {
                    const v = VERDICT[r.verdict as keyof typeof VERDICT] ?? VERDICT["n/a"];
                    const Icon = v.icon;
                    return (
                      <li key={String(r.id)} className="flex gap-2">
                        <Icon className={`mt-0.5 size-4 shrink-0 ${v.cls}`} aria-label={v.label} />
                        <span>
                          {String(r.question)}
                          {r.evidence ? <span className="text-muted-foreground"> · “{String(r.evidence)}”</span> : null}
                        </span>
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}
          </>
        )}
      </CardContent>
      {toSuite && c.employee_id && (
        <ToSuiteDialog conversationId={c.id} employeeId={c.employee_id} onClose={() => setToSuite(false)} />
      )}
    </Card>
  );
}

function Promises({ a }: { a: NonNullable<ReturnType<typeof useAnalysis>["data"]> }) {
  if (!a.promises.length) return null;
  return (
    <div>
      <h3 className="mb-1 text-xs font-medium text-muted-foreground">Promises made</h3>
      <ul className="grid gap-1 text-sm">
        {a.promises.map((p, i) => (
          <li key={i} className="flex gap-2">
            {p.backed ? (
              <Check className="mt-0.5 size-4 shrink-0 text-success" aria-label="Backed by an action" />
            ) : (
              <TriangleAlert className="mt-0.5 size-4 shrink-0 text-destructive" aria-label="No matching action" />
            )}
            <span>
              “{String(p.text)}”
              <span className="text-muted-foreground">
                {" "}
                · {String(p.claim)} {p.backed ? "done" : "claimed, but no action backs it"}
              </span>
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function ToSuiteDialog({
  conversationId,
  employeeId,
  onClose,
}: {
  conversationId: string;
  employeeId: string;
  onClose: () => void;
}) {
  const ws = useCurrentWorkspace();
  const suites = useSuites(ws.slug, employeeId);
  const actions = useAnalyticsActions(ws.slug);
  const [suite, setSuite] = useState("");
  const chosen = suite || suites.data?.[0]?.id || "";
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title="Add to simulations"
      description="Replays what this caller said as a scripted scenario, so a fix can be checked against it."
    >
      {!suites.data ? (
        <Skeleton className="h-10" />
      ) : suites.data.length === 0 ? (
        <p className="text-sm text-muted-foreground">Create a suite on the employee&apos;s Simulations tab first.</p>
      ) : (
        <div className="grid gap-4">
          <NativeSelect aria-label="Suite" value={chosen} onChange={(e) => setSuite(e.target.value)}>
            {suites.data.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </NativeSelect>
          <Button
            className="justify-self-end"
            disabled={actions.toScenario.isPending}
            onClick={() =>
              actions.toScenario.mutate(
                { id: conversationId, suite_id: chosen },
                {
                  onSuccess: () => {
                    toast.success("Scenario added");
                    onClose();
                  },
                  onError: toastError,
                },
              )
            }
          >
            {actions.toScenario.isPending && <Spinner />} Add scenario
          </Button>
        </div>
      )}
    </Dialog>
  );
}
