"use client";

import { Copy, KeyRound, MoreHorizontal, Plus, Send, Trash2, X } from "lucide-react";
import { useId, useState } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/input";
import { Dialog, EmptyState, Menu, MenuContent, MenuItem, MenuTrigger, Skeleton, Spinner, Switch } from "@/components/ui/misc";
import {
  useAnalyticsActions,
  useDeliveries,
  useRecordingSettings,
  useRubric,
  useUsage,
  useWebhooks,
  type Criterion,
  type Webhook,
} from "@/lib/analytics";
import type { Schemas } from "@/lib/api/client";
import { atLeast, toastError } from "@/lib/queries";
import { formatDateTime } from "@/lib/utils";
import { useCurrentWorkspace } from "./context";

type WebhookEvent = Schemas["WebhookIn"]["events"][number];

const EVENTS = [
  { key: "conversation.completed", label: "Conversation completed", hint: "After each call, with summary and transcript" },
  { key: "appointment.created", label: "Appointment booked" },
  { key: "message.created", label: "Message or lead taken" },
] as const;

// -- recording + QA rubric ---------------------------------------------------------------
export function CallSettings() {
  const ws = useCurrentWorkspace();
  const isAdmin = atLeast(ws.role, "admin");
  const rec = useRecordingSettings(ws.slug);
  const actions = useAnalyticsActions(ws.slug);
  return (
    <div className="grid gap-6">
      <Card>
        <CardHeader>
          <CardTitle>Call recording</CardTitle>
          <CardDescription>
            Stereo recordings (caller and employee on separate channels), kept with each conversation. Check the consent
            rules where you and your callers are.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-3">
          {!rec.data ? (
            <Skeleton className="h-12" />
          ) : (
            <>
              <label className="flex items-center gap-3 text-sm">
                <Switch
                  aria-label="Record calls"
                  checked={rec.data.enabled}
                  disabled={!isAdmin || actions.saveRecording.isPending}
                  onCheckedChange={(enabled) => actions.saveRecording.mutate({ ...rec.data!, enabled }, { onError: toastError })}
                />
                Record calls
              </label>
              <label className="flex items-center gap-3 text-sm">
                <Switch
                  aria-label="Tell callers"
                  checked={rec.data.announce ?? true}
                  disabled={!isAdmin || !rec.data.enabled || actions.saveRecording.isPending}
                  onCheckedChange={(announce) => actions.saveRecording.mutate({ ...rec.data!, announce }, { onError: toastError })}
                />
                Tell callers the call is recorded, before the greeting
              </label>
            </>
          )}
        </CardContent>
      </Card>
      <RubricEditor canEdit={isAdmin} />
    </div>
  );
}

function RubricEditor({ canEdit }: { canEdit: boolean }) {
  const ws = useCurrentWorkspace();
  const q = useRubric(ws.slug);
  if (!q.data) return <Skeleton className="h-64" />;
  return <RubricForm key={JSON.stringify(q.data.criteria)} initial={q.data.criteria} isDefault={q.data.is_default} canEdit={canEdit} />;
}

function slugId(s: string) {
  return s.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "").slice(0, 40) || "criterion";
}

function RubricForm({ initial, isDefault, canEdit }: { initial: Criterion[]; isDefault: boolean; canEdit: boolean }) {
  const ws = useCurrentWorkspace();
  const actions = useAnalyticsActions(ws.slug);
  const [rows, setRows] = useState(initial.map((c) => ({ ...c, weight: c.weight ?? 1 })));
  const dirty = JSON.stringify(rows) !== JSON.stringify(initial.map((c) => ({ ...c, weight: c.weight ?? 1 })));
  const set = (i: number, patch: Partial<Criterion>) => setRows((r) => r.map((x, j) => (j === i ? { ...x, ...patch } : x)));
  return (
    <Card>
      <CardHeader>
        <CardTitle>QA scorecard</CardTitle>
        <CardDescription>
          What every analysed call is scored on. Each verdict quotes the call; the score is the weighted share met.
          {isDefault && " These are the defaults."}
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-2">
        {rows.map((c, i) => (
          <div key={i} className="grid grid-cols-[1fr_5.5rem_auto] items-center gap-2">
            <Input
              aria-label={`Criterion ${i + 1}`}
              value={c.question}
              disabled={!canEdit}
              onChange={(e) => set(i, { question: e.target.value })}
            />
            <select
              aria-label={`Weight of criterion ${i + 1}`}
              className="h-9 rounded-md border bg-background px-2 text-sm"
              value={c.weight}
              disabled={!canEdit}
              onChange={(e) => set(i, { weight: Number(e.target.value) })}
            >
              {[1, 2, 3, 4, 5].map((w) => (
                <option key={w} value={w}>
                  Weight {w}
                </option>
              ))}
            </select>
            <Button
              variant="ghost"
              size="icon"
              aria-label={`Remove criterion ${i + 1}`}
              disabled={!canEdit || rows.length === 1}
              onClick={() => setRows((r) => r.filter((_, j) => j !== i))}
            >
              <X />
            </Button>
          </div>
        ))}
        {canEdit && rows.length < 15 && (
          <Button
            variant="outline"
            className="justify-self-start"
            onClick={() => setRows((r) => [...r, { id: `criterion_${r.length + 1}`, question: "", weight: 1 }])}
          >
            <Plus /> Add criterion
          </Button>
        )}
      </CardContent>
      {canEdit && (
        <CardFooter className="justify-end gap-2">
          {!isDefault && (
            <Button variant="ghost" onClick={() => actions.resetRubric.mutate(undefined, { onError: toastError })}>
              Reset to defaults
            </Button>
          )}
          <Button
            disabled={!dirty || actions.saveRubric.isPending || rows.some((r) => r.question.trim().length < 3)}
            onClick={() => {
              // New criteria get ids from their text; existing ones keep theirs so old scorecards still line up.
              const seen = new Set<string>();
              const criteria = rows.map((r) => {
                let id = initial.some((x) => x.id === r.id) ? r.id : slugId(r.question);
                while (seen.has(id)) id = `${id}_2`;
                seen.add(id);
                return { ...r, id, question: r.question.trim() };
              });
              actions.saveRubric.mutate(criteria, { onSuccess: () => toast.success("Scorecard saved"), onError: toastError });
            }}
          >
            {actions.saveRubric.isPending && <Spinner />} Save scorecard
          </Button>
        </CardFooter>
      )}
    </Card>
  );
}

// -- webhooks ---------------------------------------------------------------------------------
export function WebhookSettings() {
  const ws = useCurrentWorkspace();
  const hooks = useWebhooks(ws.slug, true);
  const [adding, setAdding] = useState(false);
  const [secret, setSecret] = useState<string | null>(null);
  const [log, setLog] = useState<Webhook | null>(null);
  return (
    <div className="grid gap-4">
      <div className="flex items-start justify-between gap-3">
        <p className="max-w-prose text-sm text-muted-foreground">
          Send calls, bookings and messages to your CRM or automation tool. Requests are JSON, signed with{" "}
          <code className="text-xs">X-VAP-Signature: t=…,v1=HMAC-SHA256(secret, &quot;t.body&quot;)</code>, and retried
          with backoff for about seven hours.
        </p>
        <Button onClick={() => setAdding(true)}>
          <Plus /> Add endpoint
        </Button>
      </div>
      {!hooks.data ? (
        <Skeleton className="h-24" />
      ) : hooks.data.length === 0 ? (
        <EmptyState title="No endpoints">Add one to receive events.</EmptyState>
      ) : (
        hooks.data.map((h) => <HookRow key={h.id} hook={h} onSecret={setSecret} onLog={() => setLog(h)} />)
      )}
      {adding && <AddHookDialog onClose={() => setAdding(false)} onCreated={setSecret} />}
      {secret && (
        <Dialog open onOpenChange={(o) => !o && setSecret(null)} title="Signing secret" description="Shown once. Store it where your receiver can read it.">
          <div className="flex gap-2">
            <Input readOnly value={secret} aria-label="Signing secret" className="font-mono text-xs" />
            <Button
              variant="outline"
              size="icon"
              aria-label="Copy secret"
              onClick={() => navigator.clipboard.writeText(secret).then(() => toast.success("Copied"))}
            >
              <Copy />
            </Button>
          </div>
        </Dialog>
      )}
      <DeliveriesDialog hook={log} onClose={() => setLog(null)} />
    </div>
  );
}

function HookRow({ hook: h, onSecret, onLog }: { hook: Webhook; onSecret: (s: string) => void; onLog: () => void }) {
  const ws = useCurrentWorkspace();
  const actions = useAnalyticsActions(ws.slug);
  return (
    <Card className="flex flex-wrap items-center gap-3 p-4">
      <Switch
        aria-label={`Enable ${h.url}`}
        checked={h.active}
        onCheckedChange={(active) => actions.updateHook.mutate({ id: h.id, body: { active } }, { onError: toastError })}
      />
      <div className="min-w-0 flex-1">
        <div className="truncate font-mono text-sm">{h.url}</div>
        <div className="mt-1 flex flex-wrap gap-1">
          {h.events.map((e) => (
            <Badge key={e} variant="outline">
              {e}
            </Badge>
          ))}
        </div>
      </div>
      <Button variant="outline" size="sm" onClick={onLog}>
        Deliveries
      </Button>
      <Menu>
        <MenuTrigger asChild>
          <Button variant="ghost" size="icon" aria-label={`Actions for ${h.url}`}>
            <MoreHorizontal />
          </Button>
        </MenuTrigger>
        <MenuContent align="end">
          <MenuItem
            onSelect={() =>
              actions.testHook.mutate(h.id, {
                onSuccess: (d) =>
                  d.status === "delivered"
                    ? toast.success(`Delivered (HTTP ${d.last_status_code})`)
                    : toast.error(`Not delivered: ${d.last_error ?? "unknown error"}`),
                onError: toastError,
              })
            }
          >
            <Send /> Send test event
          </MenuItem>
          <MenuItem onSelect={() => actions.rotateHook.mutate(h.id, { onSuccess: (r) => r.secret && onSecret(r.secret), onError: toastError })}>
            <KeyRound /> Rotate secret
          </MenuItem>
          <MenuItem
            className="text-destructive"
            onSelect={() => actions.deleteHook.mutate(h.id, { onSuccess: () => toast.success("Endpoint removed"), onError: toastError })}
          >
            <Trash2 /> Remove
          </MenuItem>
        </MenuContent>
      </Menu>
    </Card>
  );
}

function AddHookDialog({ onClose, onCreated }: { onClose: () => void; onCreated: (secret: string) => void }) {
  const ws = useCurrentWorkspace();
  const id = useId();
  const actions = useAnalyticsActions(ws.slug);
  const [url, setUrl] = useState("");
  const [events, setEvents] = useState<string[]>(EVENTS.map((e) => e.key));
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()} title="Add endpoint">
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          actions.createHook.mutate(
            { url, events: events as WebhookEvent[], active: true },
            {
              onSuccess: (h) => {
                onClose();
                if (h.secret) onCreated(h.secret);
              },
              onError: toastError,
            },
          );
        }}
      >
        <Field label="URL" htmlFor={`${id}-url`} hint="https, on a public address.">
          <Input id={`${id}-url`} placeholder="https://example.com/hooks/vap" value={url} required onChange={(e) => setUrl(e.target.value)} />
        </Field>
        <fieldset className="grid gap-2">
          <legend className="mb-1 text-sm font-medium">Events</legend>
          {EVENTS.map((ev) => (
            <label key={ev.key} className="flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                className="mt-0.5 size-4 accent-primary"
                checked={events.includes(ev.key)}
                onChange={() => setEvents((cur) => (cur.includes(ev.key) ? cur.filter((x) => x !== ev.key) : [...cur, ev.key]))}
              />
              <span>
                {ev.label} <code className="text-xs text-muted-foreground">{ev.key}</code>
                {"hint" in ev && <span className="block text-xs text-muted-foreground">{ev.hint}</span>}
              </span>
            </label>
          ))}
        </fieldset>
        <Button type="submit" className="justify-self-end" disabled={!url || !events.length || actions.createHook.isPending}>
          {actions.createHook.isPending && <Spinner />} Add endpoint
        </Button>
      </form>
    </Dialog>
  );
}

function DeliveriesDialog({ hook, onClose }: { hook: Webhook | null; onClose: () => void }) {
  const ws = useCurrentWorkspace();
  const q = useDeliveries(ws.slug, hook?.id ?? null);
  const actions = useAnalyticsActions(ws.slug);
  const variant = { delivered: "success", pending: "warning", failed: "destructive" } as const;
  return (
    <Dialog open={!!hook} onOpenChange={(o) => !o && onClose()} title="Deliveries" description={hook?.url}>
      {!q.data ? (
        <Skeleton className="h-24" />
      ) : q.data.length === 0 ? (
        <p className="text-sm text-muted-foreground">Nothing sent yet.</p>
      ) : (
        <ul className="grid max-h-[60vh] gap-2 overflow-auto text-sm">
          {q.data.map((d) => (
            <li key={d.id} className="rounded-lg border p-2">
              <div className="flex items-center gap-2">
                <Badge variant={variant[d.status as keyof typeof variant] ?? "outline"}>{d.status}</Badge>
                <span className="font-mono text-xs">{d.event}</span>
                <span className="ml-auto text-xs text-muted-foreground">{formatDateTime(d.created_at, ws.timezone)}</span>
              </div>
              <div className="mt-1 text-xs text-muted-foreground">
                {d.attempts} attempt{d.attempts === 1 ? "" : "s"}
                {d.last_status_code ? ` · HTTP ${d.last_status_code}` : ""}
                {d.last_error ? ` · ${d.last_error}` : ""}
                {d.status === "pending" && d.next_attempt_at ? ` · next ${formatDateTime(d.next_attempt_at, ws.timezone)}` : ""}
              </div>
              {d.status !== "pending" && (
                <button
                  type="button"
                  className="mt-1 text-xs text-primary hover:underline"
                  onClick={() => actions.redeliver.mutate(d.id, { onError: toastError })}
                >
                  Send again
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </Dialog>
  );
}

// -- usage -------------------------------------------------------------------------------------
export function UsageView() {
  const ws = useCurrentWorkspace();
  const q = useUsage(ws.slug);
  if (!q.data) return <Skeleton className="h-40" />;
  const u = q.data;
  const ch = (k: string) => u.channels[k] ?? { conversations: 0, minutes: 0 };
  const rows = [
    ["Phone calls", `${ch("phone").conversations} calls · ${ch("phone").minutes} min`],
    ["Browser test calls", `${ch("webcall").conversations} calls · ${ch("webcall").minutes} min`],
    ["Simulated calls", `${ch("simulation").conversations} conversations in ${u.simulation_runs} runs`],
    ["Calls analysed by a model", String(u.analyses)],
    ["Messages and leads taken", String(u.messages_and_leads)],
    ["Knowledge", `${u.knowledge_documents} documents · ${u.knowledge_passages} passages`],
  ];
  return (
    <Card>
      <CardHeader>
        <CardTitle>This month</CardTitle>
        <CardDescription>Since {formatDateTime(u.period_start, ws.timezone)}.</CardDescription>
      </CardHeader>
      <CardContent>
        <dl className="divide-y text-sm">
          {rows.map(([k, v]) => (
            <div key={k} className="flex justify-between gap-4 py-2">
              <dt className="text-muted-foreground">{k}</dt>
              <dd className="tabular-nums">{v}</dd>
            </div>
          ))}
        </dl>
      </CardContent>
    </Card>
  );
}
