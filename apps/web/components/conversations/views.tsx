"use client";

import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, MessagesSquare, Wrench } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { NativeSelect } from "@/components/ui/input";
import { EmptyState, Skeleton, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/misc";
import { useCurrentWorkspace } from "@/components/workspace/context";
import { PageHeader } from "@/components/workspace/shell";
import { ApiError } from "@/lib/api/client";
import {
  ekeys,
  formatDuration,
  OUTCOME_LABEL,
  useAppointments,
  useConversation,
  useConversations,
  useEmployees,
  useMessages,
  type Conversation,
} from "@/lib/employees";
import { cn, formatDateTime } from "@/lib/utils";
import { Recording, Review } from "./review";

const END_REASON: Record<string, string> = {
  caller: "Caller hung up",
  agent: "Employee ended the call",
  transfer: "Transferred",
  max_length: "Time limit reached",
  silence: "Caller went silent",
  unknown: "Unknown",
};

function useEmployeeNames(slug: string) {
  const employees = useEmployees(slug);
  return (id: string | null) => employees.data?.find((e) => e.id === id)?.name ?? "Deleted employee";
}

function callerLabel(c: Conversation) {
  return c.channel === "webcall" ? "Browser test call" : c.from_number || "Unknown caller";
}

export function ConversationsView() {
  const ws = useCurrentWorkspace();
  const [employeeId, setEmployeeId] = useState("");
  const employees = useEmployees(ws.slug);
  const convs = useConversations(ws.slug, employeeId || undefined);
  const nameOf = useEmployeeNames(ws.slug);
  const router = useRouter();
  return (
    <>
      <PageHeader
        title="Conversations"
        description="Every call your employees handled, with transcripts, actions and response times."
        actions={
          <NativeSelect
            aria-label="Filter by employee"
            className="w-48"
            value={employeeId}
            onChange={(e) => setEmployeeId(e.target.value)}
          >
            <option value="">All employees</option>
            {employees.data?.map((e) => (
              <option key={e.id} value={e.id}>
                {e.name}
              </option>
            ))}
          </NativeSelect>
        }
      />
      {convs.isPending ? (
        <Skeleton className="h-64" />
      ) : !convs.data?.length ? (
        <EmptyState icon={<MessagesSquare />} title="No conversations yet">
          Calls show up here as they happen, including browser test calls.
        </EmptyState>
      ) : (
        <Card className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="border-b text-left text-xs text-muted-foreground">
              <tr>
                <th className="px-4 py-2 font-medium">When</th>
                <th className="px-4 py-2 font-medium">Employee</th>
                <th className="px-4 py-2 font-medium">Caller</th>
                <th className="px-4 py-2 font-medium">Length</th>
                <th className="px-4 py-2 font-medium">Outcome</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {convs.data.map((c) => {
                const href = `/w/${ws.slug}/conversations/${c.id}`;
                return (
                  <tr
                    key={c.id}
                    className="cursor-pointer hover:bg-accent/40"
                    onClick={() => router.push(href)}
                  >
                    <td className="whitespace-nowrap px-4 py-2.5">
                      <Link href={href} className="hover:underline" onClick={(e) => e.stopPropagation()}>
                        {formatDateTime(c.started_at, ws.timezone)}
                      </Link>
                    </td>
                    <td className="px-4 py-2.5">{nameOf(c.employee_id)}</td>
                    <td className="px-4 py-2.5">{callerLabel(c)}</td>
                    <td className="px-4 py-2.5 tabular-nums">
                      {c.ended_at ? formatDuration(c.started_at, c.ended_at) : <Badge variant="success">Live</Badge>}
                    </td>
                    <td className="px-4 py-2.5">
                      {c.outcome && <Badge variant="outline">{OUTCOME_LABEL[c.outcome] ?? c.outcome}</Badge>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Card>
      )}
    </>
  );
}

export function ConversationDetailView() {
  const ws = useCurrentWorkspace();
  const { id } = useParams<{ id: string }>();
  const q = useConversation(ws.slug, id);
  const qc = useQueryClient();
  const nameOf = useEmployeeNames(ws.slug);
  const live = !!q.data && !q.data.ended_at;

  // While the call is in progress, refetch the record whenever something happens.
  useEffect(() => {
    if (!live) return;
    const es = new EventSource(`/api/w/${ws.slug}/conversations/${id}/events`);
    es.onmessage = (m) => {
      qc.invalidateQueries({ queryKey: ekeys.conversation(ws.slug, id) });
      if (JSON.parse(m.data).type === "ended") es.close();
    };
    return () => es.close();
  }, [live, ws.slug, id, qc]);

  if (q.error instanceof ApiError && (q.error.status === 404 || q.error.status === 422)) {
    return <EmptyState title="Conversation not found" />;
  }
  if (!q.data) return <Skeleton className="h-96" />;
  const c = q.data;
  const measured = c.turns.filter((t) => t.ttfa_ms != null && !t.interrupted && t.idx > 0);
  const avg = measured.length ? Math.round(measured.reduce((a, t) => a + (t.ttfa_ms ?? 0), 0) / measured.length) : null;

  return (
    <>
      <Button variant="ghost" size="sm" className="-ml-2 mb-2" asChild>
        <Link href={`/w/${ws.slug}/conversations`}>
          <ArrowLeft /> Conversations
        </Link>
      </Button>
      <PageHeader
        title={
          <span className="flex flex-wrap items-center gap-3">
            {callerLabel(c)}
            {live ? (
              <Badge variant="success">Live</Badge>
            ) : (
              c.outcome && <Badge variant="outline">{OUTCOME_LABEL[c.outcome] ?? c.outcome}</Badge>
            )}
          </span>
        }
        description={
          <>
            {c.employee_id ? (
              <Link className="hover:underline" href={`/w/${ws.slug}/employees/${c.employee_id}`}>
                {nameOf(c.employee_id)}
              </Link>
            ) : (
              "No employee"
            )}{" "}
            · {formatDateTime(c.started_at, ws.timezone)}
          </>
        }
      />
      <dl className="mb-6 grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Stat label="Length" value={live ? "In progress" : formatDuration(c.started_at, c.ended_at)} />
        <Stat label="Avg response time" value={avg != null ? `${avg} ms` : "—"} />
        <Stat label="Turns" value={String(c.turns.length)} />
        <Stat
          label="Ended by"
          value={c.end_reason ? (END_REASON[c.end_reason] ?? c.end_reason) : "—"}
          hint={c.transfer_target ? `to ${c.transfer_target}` : undefined}
        />
      </dl>
      <Recording c={c} />
      <Review c={c} />
      <Tabs defaultValue="transcript">
        <TabsList className="mb-4">
          <TabsTrigger value="transcript">Transcript</TabsTrigger>
          <TabsTrigger value="actions">Actions ({c.tool_calls.length})</TabsTrigger>
          <TabsTrigger value="latency">Latency</TabsTrigger>
        </TabsList>
        <TabsContent value="transcript">
          <Card>
            <CardContent className="grid gap-2 pt-5">
              {c.transcript.length === 0 && (
                <p className="py-8 text-center text-sm text-muted-foreground">Nothing was said.</p>
              )}
              {c.transcript.map((s, i) =>
                s.role === "system" ? (
                  <p key={i} className="justify-self-center text-xs text-muted-foreground">
                    {s.text}
                  </p>
                ) : (
                  <div
                    key={i}
                    className={cn(
                      "max-w-[85%] rounded-2xl px-3 py-2 text-sm",
                      s.role === "user"
                        ? "justify-self-end rounded-br-sm bg-primary text-primary-foreground"
                        : "justify-self-start rounded-bl-sm bg-muted",
                    )}
                  >
                    {s.text}
                  </div>
                ),
              )}
            </CardContent>
          </Card>
        </TabsContent>
        <TabsContent value="actions">
          <div className="grid gap-3">
            {c.tool_calls.length === 0 && <EmptyState title="No actions">The employee only talked.</EmptyState>}
            {c.tool_calls.map((t, i) => (
              <Card key={i}>
                <CardHeader className="flex flex-row flex-wrap items-center gap-2">
                  <Wrench className="size-4 text-muted-foreground" />
                  <CardTitle className="font-mono text-sm">{t.name}</CardTitle>
                  <Badge variant={t.ok ? "success" : "destructive"}>{t.ok ? "ok" : "error"}</Badge>
                  <CardDescription className="ml-auto tabular-nums">{t.ms} ms</CardDescription>
                </CardHeader>
                <CardContent className="grid gap-2 sm:grid-cols-2">
                  <Json label="Input" value={t.args} />
                  <Json label="Result" value={t.result} />
                </CardContent>
              </Card>
            ))}
          </div>
        </TabsContent>
        <TabsContent value="latency">
          <Card className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-b text-left text-xs text-muted-foreground">
                <tr>
                  <th className="px-4 py-2 font-medium">Turn</th>
                  <th className="px-4 py-2 font-medium">Caller said</th>
                  <th className="px-4 py-2 text-right font-medium">Speech to text</th>
                  <th className="px-4 py-2 text-right font-medium">LLM first token</th>
                  <th className="px-4 py-2 text-right font-medium">TTS first audio</th>
                  <th className="px-4 py-2 text-right font-medium">Response time</th>
                </tr>
              </thead>
              <tbody className="divide-y tabular-nums">
                {c.turns.map((t) => (
                  <tr key={t.idx}>
                    <td className="px-4 py-2">{t.idx === 0 ? "Greeting" : t.idx}</td>
                    <td className="max-w-64 truncate px-4 py-2">
                      {t.user_text ?? "—"}
                      {t.interrupted && <Badge className="ml-2" variant="warning">interrupted</Badge>}
                    </td>
                    <td className="px-4 py-2 text-right">{ms(t.stt_ms)}</td>
                    <td className="px-4 py-2 text-right">{ms(t.llm_ttft_ms)}</td>
                    <td className="px-4 py-2 text-right">{ms(t.tts_ttfb_ms)}</td>
                    <td className="px-4 py-2 text-right font-medium">{ms(t.ttfa_ms)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="border-t px-4 py-2 text-xs text-muted-foreground">
              Response time is from the end of the caller&apos;s speech to the first audio of the reply
              (for the greeting: from connect).
            </p>
          </Card>
        </TabsContent>
      </Tabs>
    </>
  );
}

const ms = (v: number | null) => (v == null ? "—" : `${v} ms`);

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg border bg-card p-3">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="font-semibold">{value}</dd>
      {hint && <dd className="text-xs text-muted-foreground">{hint}</dd>}
    </div>
  );
}

function Json({ label, value }: { label: string; value: unknown }) {
  return (
    <div className="grid gap-1">
      <span className="text-xs font-medium text-muted-foreground">{label}</span>
      <pre className="max-h-48 overflow-auto rounded-md bg-muted p-2 text-xs">{JSON.stringify(value, null, 2)}</pre>
    </div>
  );
}

export function InboxView() {
  const ws = useCurrentWorkspace();
  const messages = useMessages(ws.slug);
  const appts = useAppointments(ws.slug);
  const nameOf = useEmployeeNames(ws.slug);
  return (
    <>
      <PageHeader title="Inbox" description="Messages, leads and appointments your employees collected." />
      <Tabs defaultValue="messages">
        <TabsList className="mb-4">
          <TabsTrigger value="messages">Messages and leads</TabsTrigger>
          <TabsTrigger value="appointments">Appointments</TabsTrigger>
        </TabsList>
        <TabsContent value="messages">
          {messages.isPending ? (
            <Skeleton className="h-40" />
          ) : !messages.data?.length ? (
            <EmptyState title="No messages yet">Messages and leads from calls appear here.</EmptyState>
          ) : (
            <div className="grid gap-3">
              {messages.data.map((m) => (
                <Card key={m.id} className="grid gap-2 p-4 text-sm">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold">{m.name || "Unknown"}</span>
                    {m.phone && <span className="tabular-nums text-muted-foreground">{m.phone}</span>}
                    <Badge variant={m.kind === "lead" ? "default" : "outline"}>{m.kind === "lead" ? "Lead" : "Message"}</Badge>
                    {m.urgent && <Badge variant="destructive">Urgent</Badge>}
                    <span className="ml-auto text-xs text-muted-foreground">
                      {formatDateTime(m.created_at, ws.timezone)} · {nameOf(m.employee_id)}
                    </span>
                  </div>
                  <p>{m.body}</p>
                  {m.kind === "lead" && Object.keys(m.data).length > 0 && (
                    <dl className="grid gap-x-4 gap-y-1 text-xs sm:grid-cols-[auto_1fr]">
                      {Object.entries(m.data).map(([k, v]) => (
                        <div key={k} className="contents">
                          <dt className="text-muted-foreground">{k.replaceAll("_", " ")}</dt>
                          <dd>{String(v)}</dd>
                        </div>
                      ))}
                    </dl>
                  )}
                  {m.conversation_id && (
                    <Link className="text-xs text-primary hover:underline" href={`/w/${ws.slug}/conversations/${m.conversation_id}`}>
                      View conversation
                    </Link>
                  )}
                </Card>
              ))}
            </div>
          )}
        </TabsContent>
        <TabsContent value="appointments">
          {appts.isPending ? (
            <Skeleton className="h-40" />
          ) : !appts.data?.length ? (
            <EmptyState title="No appointments yet">Bookings made on calls appear here.</EmptyState>
          ) : (
            <Card className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="border-b text-left text-xs text-muted-foreground">
                  <tr>
                    <th className="px-4 py-2 font-medium">When</th>
                    <th className="px-4 py-2 font-medium">Service</th>
                    <th className="px-4 py-2 font-medium">Name</th>
                    <th className="px-4 py-2 font-medium">Phone</th>
                    <th className="px-4 py-2 font-medium">Code</th>
                    <th className="px-4 py-2 font-medium">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y">
                  {appts.data.map((a) => (
                    <tr key={a.id}>
                      <td className="whitespace-nowrap px-4 py-2">{formatDateTime(a.starts_at, ws.timezone)}</td>
                      <td className="px-4 py-2">{a.service}</td>
                      <td className="px-4 py-2">{a.name}</td>
                      <td className="px-4 py-2 tabular-nums">{a.phone}</td>
                      <td className="px-4 py-2 font-mono">{a.confirmation_code}</td>
                      <td className="px-4 py-2">
                        <Badge variant={a.status === "booked" ? "success" : "outline"}>{a.status}</Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>
          )}
        </TabsContent>
      </Tabs>
    </>
  );
}
