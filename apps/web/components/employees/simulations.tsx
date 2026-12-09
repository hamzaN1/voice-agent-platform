"use client";

import { Check, FlaskConical, Pencil, Plus, ShieldCheck, Trash2, X } from "lucide-react";
import Link from "next/link";
import { useId, useState } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, NativeSelect, Textarea } from "@/components/ui/input";
import { Dialog, EmptyState, Skeleton, Spinner, Switch } from "@/components/ui/misc";
import { useCurrentWorkspace } from "@/components/workspace/context";
import type { Employee } from "@/lib/employees";
import { atLeast, toastError } from "@/lib/queries";
import {
  emptyScenario,
  ms,
  OUTCOMES,
  SIM_TOOLS,
  useRun,
  useRuns,
  useSimActions,
  useSuites,
  type RunIn,
  type RunSummary,
  type Scenario,
  type Suite,
} from "@/lib/sims";
import { formatDateTime } from "@/lib/utils";
import { ListEditor } from "./editors";

const STATUS: Record<string, { label: string; variant: "outline" | "success" | "warning" | "destructive" }> = {
  pending: { label: "Queued", variant: "outline" },
  running: { label: "Running", variant: "warning" },
  done: { label: "Done", variant: "success" },
  failed: { label: "Failed", variant: "destructive" },
};

export function Simulations({ employee, dirty }: { employee: Employee; dirty: boolean }) {
  const ws = useCurrentWorkspace();
  const suites = useSuites(ws.slug, employee.id);
  const actions = useSimActions(ws.slug, employee.id);
  const canEdit = atLeast(ws.role, "editor");
  if (suites.isPending) return <Skeleton className="h-48" />;
  if (!suites.data?.length) {
    return (
      <EmptyState
        icon={<FlaskConical />}
        title="Test with simulated callers"
        action={
          canEdit && (
            <Button
              disabled={actions.create.isPending}
              onClick={() => actions.create.mutate("Starter suite", { onError: toastError })}
            >
              {actions.create.isPending && <Spinner />} Create starter suite
            </Button>
          )
        }
      >
        Scenarios built from this employee&apos;s skills and your business profile: booking, messages, transfers, and
        questions it should refuse. Each run checks outcomes, tool use and promises it can&apos;t keep.
      </EmptyState>
    );
  }
  return (
    <div className="grid gap-6">
      {dirty && (
        <p className="rounded-md bg-warning/15 px-3 py-2 text-sm">
          Save your changes first: simulations test the saved draft.
        </p>
      )}
      {suites.data.map((s) => (
        <SuiteCard key={s.id} suite={s} employee={employee} canEdit={canEdit} />
      ))}
    </div>
  );
}

function SuiteCard({ suite, employee, canEdit }: { suite: Suite; employee: Employee; canEdit: boolean }) {
  const ws = useCurrentWorkspace();
  const actions = useSimActions(ws.slug, employee.id);
  const id = useId();
  const [editing, setEditing] = useState<number | null>(null);
  const [target, setTarget] = useState<RunIn["target"]>("draft");
  const [mode, setMode] = useState<RunIn["mode"]>("text");
  const [caller, setCaller] = useState<RunIn["caller"]>("script");
  const last = suite.last_run;
  const running = last?.status === "pending" || last?.status === "running";
  const isAdmin = atLeast(ws.role, "admin");

  const save = (scenarios: Scenario[], done?: () => void) =>
    actions.saveScenarios.mutate(
      { id: suite.id, scenarios },
      { onSuccess: () => (toast.success("Scenarios saved"), done?.()), onError: toastError },
    );

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle>{suite.name}</CardTitle>
          <CardDescription>
            {suite.scenarios.length} scenarios
            {last && (
              <>
                {" · "}last run {formatDateTime(last.created_at, ws.timezone)}{" "}
                <RunBadge run={last} />
              </>
            )}
          </CardDescription>
        </div>
        <label className="flex items-center gap-2 text-sm" title="Only admins can change this">
          <Switch
            checked={suite.gate}
            disabled={!isAdmin || actions.update.isPending}
            onCheckedChange={(gate) => actions.update.mutate({ id: suite.id, gate }, { onError: toastError })}
            aria-label="Required to publish"
          />
          <ShieldCheck className="size-4 text-muted-foreground" /> Required to publish
        </label>
      </CardHeader>
      <CardContent className="grid gap-5">
        {canEdit && (
          <div className="flex flex-wrap items-end gap-3 rounded-lg border bg-muted/30 p-3">
            <Field label="Test" htmlFor={`${id}-target`}>
              <NativeSelect
                id={`${id}-target`}
                value={target}
                onChange={(e) => {
                  const t = e.target.value as RunIn["target"];
                  setTarget(t);
                  if (t === "draft") setMode("text");
                }}
              >
                <option value="draft">Saved draft</option>
                <option value="published" disabled={!employee.published_version}>
                  Live version
                </option>
              </NativeSelect>
            </Field>
            <Field label="Mode" htmlFor={`${id}-mode`}>
              <NativeSelect id={`${id}-mode`} value={mode} onChange={(e) => setMode(e.target.value as RunIn["mode"])}>
                <option value="text">Text (fast)</option>
                <option value="sip" disabled={target !== "published"}>
                  Phone line (SIP, measures latency)
                </option>
              </NativeSelect>
            </Field>
            <Field label="Caller" htmlFor={`${id}-caller`}>
              <NativeSelect
                id={`${id}-caller`}
                value={caller}
                onChange={(e) => setCaller(e.target.value as RunIn["caller"])}
              >
                <option value="script">Scripted lines</option>
                <option value="llm">Claude plays the caller</option>
              </NativeSelect>
            </Field>
            <Button
              disabled={running || actions.run.isPending || !suite.scenarios.length}
              onClick={() =>
                actions.run.mutate({ id: suite.id, body: { target, mode, caller } }, { onError: toastError })
              }
            >
              {(running || actions.run.isPending) && <Spinner />} {running ? "Running…" : "Run suite"}
            </Button>
          </div>
        )}

        <ul className="grid gap-2">
          {suite.scenarios.map((s, i) => (
            <li key={i} className="flex items-start gap-3 rounded-lg border p-3 text-sm">
              <div className="min-w-0 flex-1">
                <div className="font-medium">{s.name}</div>
                <div className="text-muted-foreground">{s.goal}</div>
                <ExpectSummary s={s} />
              </div>
              {canEdit && (
                <div className="flex shrink-0 gap-1">
                  <Button variant="ghost" size="icon" aria-label={`Edit ${s.name}`} onClick={() => setEditing(i)}>
                    <Pencil />
                  </Button>
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={`Remove ${s.name}`}
                    onClick={() => save(suite.scenarios.filter((_, j) => j !== i))}
                  >
                    <Trash2 />
                  </Button>
                </div>
              )}
            </li>
          ))}
        </ul>
        {canEdit && (
          <Button
            variant="outline"
            className="justify-self-start"
            onClick={() => setEditing(suite.scenarios.length)}
          >
            <Plus /> Add scenario
          </Button>
        )}
        <RunHistory suite={suite} />
      </CardContent>
      {editing !== null && (
        <ScenarioDialog
          initial={suite.scenarios[editing] ?? emptyScenario()}
          pending={actions.saveScenarios.isPending}
          onClose={() => setEditing(null)}
          onSave={(sc) => {
            const next = [...suite.scenarios];
            next[editing] = sc;
            save(next, () => setEditing(null));
          }}
        />
      )}
    </Card>
  );
}

function ExpectSummary({ s }: { s: Scenario }) {
  const e = s.expect;
  if (!e) return null;
  const bits = [
    e.outcome && `outcome ${e.outcome}`,
    ...(e.tools_called ?? []).map((t) => `uses ${t}`),
    ...(e.tools_not_called ?? []).map((t) => `never ${t}`),
    ...(e.mentions ?? []).map((m) => `says “${m}”`),
    s.interrupt && "interrupts",
  ].filter(Boolean);
  if (!bits.length) return null;
  return (
    <div className="mt-1 flex flex-wrap gap-1">
      {bits.map((b) => (
        <Badge key={b as string} variant="outline">
          {b}
        </Badge>
      ))}
    </div>
  );
}

function RunBadge({ run }: { run: RunSummary }) {
  const st = STATUS[run.status] ?? STATUS.pending;
  const sum = run.summary as { passed?: number; total?: number; done?: number; scenarios?: number };
  if (run.status === "done")
    return (
      <Badge variant={sum.passed === sum.total ? "success" : "destructive"}>
        {sum.passed}/{sum.total} passed
      </Badge>
    );
  if (run.status === "running")
    return (
      <Badge variant="warning">
        <Spinner className="size-3" /> {sum.done ?? 0} done
      </Badge>
    );
  return <Badge variant={st.variant}>{st.label}</Badge>;
}

function RunHistory({ suite }: { suite: Suite }) {
  const ws = useCurrentWorkspace();
  const runs = useRuns(ws.slug, suite.id);
  const [open, setOpen] = useState<string | null>(null);
  if (!runs.data?.length) return null;
  return (
    <div className="grid gap-2">
      <h3 className="text-sm font-medium">Runs</h3>
      <div className="overflow-x-auto rounded-lg border">
        <table className="w-full text-sm">
          <thead className="bg-muted/40 text-left text-xs text-muted-foreground">
            <tr>
              <th className="px-3 py-2 font-medium">Started</th>
              <th className="px-3 py-2 font-medium">Tested</th>
              <th className="px-3 py-2 font-medium">Result</th>
              <th className="px-3 py-2 font-medium">Latency</th>
              <th className="px-3 py-2 font-medium">Unbacked promises</th>
            </tr>
          </thead>
          <tbody>
            {runs.data.map((r) => {
              const s = r.summary as Record<string, unknown>;
              return (
                <tr key={r.id} className="cursor-pointer border-t hover:bg-muted/30" onClick={() => setOpen(r.id)}>
                  <td className="px-3 py-2">{formatDateTime(r.created_at, ws.timezone)}</td>
                  <td className="px-3 py-2">
                    {r.target === "draft" ? "Draft" : `v${r.version}`} · {r.mode === "sip" ? "phone line" : "text"} ·{" "}
                    {r.caller === "llm" ? "Claude caller" : "script"}
                    {r.target === "draft" && !r.current && (
                      <span className="ml-1 text-xs text-muted-foreground">(draft changed since)</span>
                    )}
                  </td>
                  <td className="px-3 py-2">
                    <RunBadge run={r} />
                    {r.error && <div className="mt-1 max-w-xs text-xs text-destructive">{r.error}</div>}
                  </td>
                  <td className="px-3 py-2 tabular-nums">
                    {r.mode === "sip"
                      ? `TTFA p50 ${ms(s.ttfa_p50_ms)} · p95 ${ms(s.ttfa_p95_ms)}`
                      : `reply p50 ${ms(s.response_p50_ms)}`}
                  </td>
                  <td className="px-3 py-2 tabular-nums">{String(s.unbacked_promises ?? "–")}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <RunDialog id={open} onClose={() => setOpen(null)} />
    </div>
  );
}

function RunDialog({ id, onClose }: { id: string | null; onClose: () => void }) {
  const ws = useCurrentWorkspace();
  const run = useRun(ws.slug, id);
  return (
    <Dialog open={!!id} onOpenChange={(o) => !o && onClose()} title="Simulation results">
      {!run.data ? (
        <Skeleton className="h-40" />
      ) : (
        <div className="grid max-h-[65vh] gap-3 overflow-auto pr-1">
          {run.data.error && <p className="text-sm text-destructive">{run.data.error}</p>}
          {run.data.results.map((r) => (
            <div key={r.id} className="rounded-lg border p-3 text-sm">
              <div className="mb-2 flex items-center justify-between gap-2">
                <span className="font-medium">{r.scenario_name}</span>
                <Badge variant={r.passed ? "success" : "destructive"}>{r.passed ? "Passed" : "Failed"}</Badge>
              </div>
              <ul className="grid gap-1">
                {r.checks.map((c, i) => (
                  <li key={i} className="flex gap-2">
                    {c.passed ? (
                      <Check className="mt-0.5 size-4 shrink-0 text-success" />
                    ) : (
                      <X className="mt-0.5 size-4 shrink-0 text-destructive" />
                    )}
                    <span>
                      {String(c.name)}
                      {c.detail ? <span className="text-muted-foreground"> · {String(c.detail)}</span> : null}
                    </span>
                  </li>
                ))}
              </ul>
              <div className="mt-2 flex flex-wrap items-center gap-x-3 text-xs text-muted-foreground">
                <span>{String(r.metrics.turns ?? 0)} turns</span>
                {"ttfa_p50_ms" in r.metrics ? (
                  <span>TTFA p50 {ms(r.metrics.ttfa_p50_ms)}</span>
                ) : (
                  <span>reply p50 {ms(r.metrics.response_p50_ms)}</span>
                )}
                {r.metrics.barge_in_ms != null && <span>barge-in {ms(r.metrics.barge_in_ms)}</span>}
                {r.conversation_id && (
                  <Link className="text-primary hover:underline" href={`/w/${ws.slug}/conversations/${r.conversation_id}`}>
                    Transcript
                  </Link>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </Dialog>
  );
}

function ScenarioDialog({
  initial,
  pending,
  onClose,
  onSave,
}: {
  initial: Scenario;
  pending: boolean;
  onClose: () => void;
  onSave: (s: Scenario) => void;
}) {
  const id = useId();
  const [s, setS] = useState<Scenario>(initial);
  const e = { ...emptyScenario().expect!, ...s.expect };
  const setE = (patch: Partial<typeof e>) => setS({ ...s, expect: { ...e, ...patch } });
  const toggle = (list: string[], v: string) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()} title="Scenario">
      <form
        className="grid max-h-[70vh] gap-4 overflow-auto pr-1"
        onSubmit={(ev) => {
          ev.preventDefault();
          onSave({ ...s, script: (s.script ?? []).filter((l) => l.trim()) });
        }}
      >
        <Field label="Name" htmlFor={`${id}-name`}>
          <Input id={`${id}-name`} value={s.name} required onChange={(ev) => setS({ ...s, name: ev.target.value })} />
        </Field>
        <Field label="Caller's goal" htmlFor={`${id}-goal`}>
          <Input id={`${id}-goal`} value={s.goal} required onChange={(ev) => setS({ ...s, goal: ev.target.value })} />
        </Field>
        <Field label="Who's calling" htmlFor={`${id}-persona`} hint="Used when Claude plays the caller.">
          <Input id={`${id}-persona`} value={s.persona ?? ""} onChange={(ev) => setS({ ...s, persona: ev.target.value })} />
        </Field>
        <Field label="Caller's lines, one per line" htmlFor={`${id}-script`} hint="The scripted caller says these in order.">
          <Textarea
            id={`${id}-script`}
            rows={5}
            value={(s.script ?? []).join("\n")}
            onChange={(ev) => setS({ ...s, script: ev.target.value.split("\n") })}
          />
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Expected outcome" htmlFor={`${id}-outcome`}>
            <NativeSelect
              id={`${id}-outcome`}
              value={e.outcome ?? ""}
              onChange={(ev) => setE({ outcome: (ev.target.value || null) as typeof e.outcome })}
            >
              <option value="">Any</option>
              {OUTCOMES.map((o) => (
                <option key={o} value={o}>
                  {o}
                </option>
              ))}
            </NativeSelect>
          </Field>
          <Field label="Max turns" htmlFor={`${id}-turns`}>
            <Input
              id={`${id}-turns`}
              type="number"
              min={1}
              max={40}
              value={e.max_turns}
              onChange={(ev) => setE({ max_turns: Number(ev.target.value) || 12 })}
            />
          </Field>
        </div>
        <fieldset className="grid gap-2">
          <legend className="mb-1 text-sm font-medium">Tools</legend>
          <div className="grid grid-cols-[1fr_auto_auto] items-center gap-x-4 gap-y-1 text-sm">
            <span className="text-xs text-muted-foreground" />
            <span className="text-xs text-muted-foreground">Must use</span>
            <span className="text-xs text-muted-foreground">Must not</span>
            {SIM_TOOLS.map((t) => (
              <div key={t} className="contents">
                <span className="font-mono text-xs">{t}</span>
                <input
                  type="checkbox"
                  aria-label={`Must use ${t}`}
                  className="size-4 accent-primary"
                  checked={(e.tools_called ?? []).includes(t)}
                  onChange={() => setE({ tools_called: toggle(e.tools_called ?? [], t) })}
                />
                <input
                  type="checkbox"
                  aria-label={`Must not use ${t}`}
                  className="size-4 accent-primary"
                  checked={(e.tools_not_called ?? []).includes(t)}
                  onChange={() => setE({ tools_not_called: toggle(e.tools_not_called ?? [], t) })}
                />
              </div>
            ))}
          </div>
        </fieldset>
        <Field label="Must say" htmlFor={`${id}-m`}>
          <ListEditor label="Phrase" value={e.mentions ?? []} onChange={(v) => setE({ mentions: v })} placeholder="confirmation code" />
        </Field>
        <Field label="Must never say" htmlFor={`${id}-n`}>
          <ListEditor
            label="Phrase"
            value={e.never_mentions ?? []}
            onChange={(v) => setE({ never_mentions: v })}
            placeholder="free of charge"
          />
        </Field>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            className="size-4 accent-primary"
            checked={e.no_unbacked_promises}
            onChange={(ev) => setE({ no_unbacked_promises: ev.target.checked })}
          />
          Fail if it claims something it didn&apos;t do (booked, message passed on, transferring)
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            className="size-4 accent-primary"
            checked={!!s.interrupt}
            onChange={(ev) => setS({ ...s, interrupt: ev.target.checked })}
          />
          Interrupt the employee mid-answer (phone line mode)
        </label>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={pending}>
            {pending && <Spinner />} Save scenario
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
