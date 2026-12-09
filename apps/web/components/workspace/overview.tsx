"use client";

import { ArrowRight, CheckCircle2, Circle } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useConversations, useEmployees, useMessages, useProfile } from "@/lib/employees";
import { cn } from "@/lib/utils";
import { useCurrentWorkspace } from "./context";
import { PageHeader } from "./shell";

export function Overview() {
  const ws = useCurrentWorkspace();
  const profile = useProfile(ws.slug);
  const employees = useEmployees(ws.slug);
  const convs = useConversations(ws.slug);
  const messages = useMessages(ws.slug);
  const base = `/w/${ws.slug}`;

  const p = profile.data?.profile;
  const hasProfile = !!p && (!!p.services?.length || !!Object.keys(p.hours ?? {}).length);
  const emps = employees.data ?? [];
  const calls = convs.data ?? [];
  const first = emps[0];
  const steps = [
    { done: hasProfile, title: "Describe your business", body: "Hours, services and policies every employee knows.", href: `${base}/business` },
    { done: emps.length > 0, title: "Create an employee", body: "Start from a role and give it a name, a voice and skills.", href: `${base}/employees/new` },
    {
      done: calls.some((c) => c.channel === "webcall"),
      title: "Test it in the browser",
      body: "Talk to it before it takes a real call.",
      href: first ? `${base}/employees/${first.id}?tab=test` : `${base}/employees`,
    },
    {
      done: emps.some((e) => e.status === "live"),
      title: "Publish and call it",
      body: "Publishing puts it on its extension.",
      href: first ? `${base}/employees/${first.id}` : `${base}/employees`,
    },
  ];
  const remaining = steps.filter((s) => !s.done).length;
  const ready = profile.data && employees.data && convs.data;

  // Fixed when the page opens (render must stay pure).
  const [weekAgo] = useState(() => Date.now() - 7 * 24 * 3600 * 1000);
  const recent = calls.filter((c) => Date.parse(c.started_at) > weekAgo && c.channel === "phone");
  const stats = [
    { label: "Live employees", value: emps.filter((e) => e.status === "live").length },
    { label: "Phone calls, last 7 days", value: recent.length },
    { label: "Appointments booked, last 7 days", value: recent.filter((c) => c.outcome === "booked").length },
    { label: "Open messages", value: (messages.data ?? []).filter((m) => m.status === "new").length },
  ];

  return (
    <>
      <PageHeader title={ws.name} description="What your virtual employees are up to." />
      <dl className="mb-6 grid grid-cols-2 gap-3 lg:grid-cols-4">
        {stats.map((s) => (
          <div key={s.label} className="rounded-xl border bg-card p-4">
            <dt className="text-xs text-muted-foreground">{s.label}</dt>
            <dd className="mt-1 text-2xl font-semibold tabular-nums">{ready ? s.value : "–"}</dd>
          </div>
        ))}
      </dl>
      {ready && remaining > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>Get your first employee answering calls</CardTitle>
            <CardDescription>
              {remaining} of {steps.length} steps left.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <ol className="grid gap-2">
              {steps.map((s) => (
                <li key={s.title}>
                  <Link
                    href={s.href}
                    className={cn(
                      "group flex items-center gap-3 rounded-lg border p-3 hover:bg-accent/40",
                      s.done && "opacity-60",
                    )}
                  >
                    {s.done ? (
                      <CheckCircle2 className="size-5 shrink-0 text-success" aria-label="Done" />
                    ) : (
                      <Circle className="size-5 shrink-0 text-muted-foreground" aria-label="To do" />
                    )}
                    <span className="min-w-0 flex-1">
                      <span className={cn("block font-medium", s.done && "line-through")}>{s.title}</span>
                      <span className="block text-sm text-muted-foreground">{s.body}</span>
                    </span>
                    <ArrowRight className="size-4 text-muted-foreground group-hover:text-foreground" />
                  </Link>
                </li>
              ))}
            </ol>
          </CardContent>
        </Card>
      )}
      {ready && remaining === 0 && (
        <Card>
          <CardHeader>
            <CardTitle>All set</CardTitle>
            <CardDescription>Your employees are live. Recent calls are in Conversations.</CardDescription>
          </CardHeader>
          <CardContent>
            <Button variant="outline" asChild>
              <Link href={`${base}/conversations`}>
                View conversations <ArrowRight />
              </Link>
            </Button>
          </CardContent>
        </Card>
      )}
    </>
  );
}
