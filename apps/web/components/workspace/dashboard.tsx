"use client";

import { useId, useState } from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { NativeSelect } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/misc";
import { OUTCOME_SERIES, useDashboard, type Dashboard } from "@/lib/analytics";
import { cn } from "@/lib/utils";
import { useCurrentWorkspace } from "./context";

const fmtMs = (v: number | null) => (v == null ? "–" : `${(v / 1000).toFixed(2)} s`);
const humanize = (s: string) => s.replace(/_/g, " ");

export function DashboardSection() {
  const ws = useCurrentWorkspace();
  const id = useId();
  const [days, setDays] = useState(14);
  const [sims, setSims] = useState(false);
  const q = useDashboard(ws.slug, days, sims);
  const d = q.data;
  return (
    <section className="grid gap-4" aria-label="Activity">
      {/* Filters: one row above the charts. */}
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="mr-auto text-lg font-semibold">Activity</h2>
        <label className="flex items-center gap-2 text-sm" htmlFor={`${id}-days`}>
          Range
          <NativeSelect id={`${id}-days`} value={days} onChange={(e) => setDays(Number(e.target.value))} className="w-36">
            <option value={7}>Last 7 days</option>
            <option value={14}>Last 14 days</option>
            <option value={30}>Last 30 days</option>
            <option value={90}>Last 90 days</option>
          </NativeSelect>
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" className="size-4 accent-primary" checked={sims} onChange={(e) => setSims(e.target.checked)} />
          Include simulations
        </label>
      </div>
      {!d ? (
        <Skeleton className="h-72" />
      ) : (
        <>
          <dl className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Tile label="Conversations" value={String(d.conversations)} hint={`${d.minutes} minutes`} />
            <Tile label="Appointments booked" value={String(d.outcomes.booked ?? 0)} />
            <Tile
              label="Response time"
              value={fmtMs(d.ttfa_p50_ms)}
              hint={d.ttfa_turns ? `median · p95 ${fmtMs(d.ttfa_p95_ms)} · ${d.ttfa_turns} replies` : "no measured replies"}
            />
            <Tile
              label="QA score"
              value={d.qa_avg == null ? "–" : `${d.qa_avg}`}
              hint={
                d.qa_count
                  ? `average of ${d.qa_count} · ${d.unbacked_promises} unbacked promise${d.unbacked_promises === 1 ? "" : "s"}`
                  : "needs ANTHROPIC_API_KEY"
              }
            />
          </dl>
          <CallsChart d={d} />
          <div className="grid gap-4 lg:grid-cols-2">
            <EmployeesTable d={d} />
            <TopList
              title="Why people call"
              empty="Appears once calls are analysed."
              rows={d.top_intents}
              extra={d.top_labels.length ? d.top_labels : undefined}
            />
          </div>
        </>
      )}
    </section>
  );
}

function Tile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-xl border bg-card p-4">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-1 text-2xl font-semibold tabular-nums">{value}</dd>
      {hint && <dd className="mt-0.5 text-xs text-muted-foreground">{hint}</dd>}
    </div>
  );
}

function niceMax(v: number) {
  if (v <= 4) return Math.max(v, 1);
  const pow = 10 ** Math.floor(Math.log10(v));
  return Math.ceil(v / (pow / 2)) * (pow / 2);
}

function CallsChart({ d }: { d: Dashboard }) {
  const [table, setTable] = useState(false);
  const [hover, setHover] = useState<number | null>(null);
  const max = niceMax(Math.max(...d.series.map((s) => s.total), 0));
  const labelEvery = d.series.length > 31 ? 14 : d.series.length > 14 ? 5 : d.series.length > 7 ? 2 : 1;
  const day = (iso: string) =>
    new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-2">
        <div>
          <CardTitle>Conversations per day</CardTitle>
          <CardDescription>By outcome. Hover a day for the breakdown.</CardDescription>
        </div>
        <button type="button" className="text-sm text-primary hover:underline" onClick={() => setTable((t) => !t)}>
          {table ? "Show chart" : "Show as table"}
        </button>
      </CardHeader>
      <CardContent>
        <ul className="mb-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground" aria-label="Legend">
          {OUTCOME_SERIES.map((s) => (
            <li key={s.key} className="flex items-center gap-1.5">
              <span className="size-2.5 rounded-sm" style={{ background: s.color }} aria-hidden />
              {s.label}
            </li>
          ))}
        </ul>
        {table ? (
          <div className="max-h-72 overflow-auto">
            <table className="w-full text-sm tabular-nums">
              <thead className="text-left text-xs text-muted-foreground">
                <tr>
                  <th className="py-1 pr-3 font-medium">Day</th>
                  {OUTCOME_SERIES.map((s) => (
                    <th key={s.key} className="px-2 py-1 text-right font-medium">
                      {s.label}
                    </th>
                  ))}
                  <th className="py-1 pl-2 text-right font-medium">Total</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {d.series.map((r) => (
                  <tr key={r.date}>
                    <td className="py-1 pr-3">{day(r.date)}</td>
                    {OUTCOME_SERIES.map((s) => (
                      <td key={s.key} className="px-2 py-1 text-right">
                        {Number(r[s.key] ?? 0)}
                      </td>
                    ))}
                    <td className="py-1 pl-2 text-right font-medium">{r.total}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="relative grid grid-cols-[auto_1fr] gap-x-2">
            {/* y axis: recessive, two ticks */}
            <div className="flex h-48 flex-col justify-between text-right text-[11px] tabular-nums text-muted-foreground">
              <span>{max}</span>
              <span>0</span>
            </div>
            <div className="relative h-48 border-b border-border">
              <div className="pointer-events-none absolute inset-x-0 top-0 border-t border-dashed border-border/70" />
              <div className="absolute inset-0 flex items-end gap-[2px]">
                {d.series.map((r, i) => {
                  const segs = OUTCOME_SERIES.map((s) => ({ ...s, n: Number(r[s.key] ?? 0) })).filter((s) => s.n > 0);
                  return (
                    <div
                      key={r.date}
                      className="relative flex h-full flex-1 flex-col justify-end"
                      onMouseEnter={() => setHover(i)}
                      onMouseLeave={() => setHover((h) => (h === i ? null : h))}
                      aria-label={`${day(r.date)}: ${r.total} conversations`}
                      role="img"
                    >
                      {/* Hit target spans the full column height, not just the bar. */}
                      <div
                        className={cn("mx-auto flex w-full max-w-10 flex-col-reverse gap-[2px]", hover === i && "opacity-90")}
                        style={{ height: `${(r.total / max) * 100}%` }}
                      >
                        {segs.map((s, j) => (
                          <div
                            key={s.key}
                            style={{ flexGrow: s.n, flexBasis: 0, background: s.color }}
                            className={cn("min-h-[2px]", j === segs.length - 1 && "rounded-t")}
                          />
                        ))}
                      </div>
                      {hover === i && (
                        <div
                          className={cn(
                            "absolute bottom-full z-10 mb-2 w-40 rounded-lg border bg-popover p-2 text-xs shadow-md",
                            i > d.series.length / 2 ? "right-0" : "left-0",
                          )}
                        >
                          <div className="mb-1 font-medium">
                            {day(r.date)} · {r.total}
                          </div>
                          {OUTCOME_SERIES.map((s) => (
                            <div key={s.key} className="flex items-center gap-1.5 tabular-nums">
                              <span className="size-2 rounded-sm" style={{ background: s.color }} aria-hidden />
                              <span className="flex-1 text-muted-foreground">{s.label}</span>
                              {Number(r[s.key] ?? 0)}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
            <div />
            <div className="mt-1 flex gap-[2px] text-[11px] text-muted-foreground">
              {d.series.map((r, i) => (
                <span key={r.date} className="flex-1 truncate text-center">
                  {i % labelEvery === 0 ? day(r.date) : ""}
                </span>
              ))}
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function EmployeesTable({ d }: { d: Dashboard }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>By employee</CardTitle>
      </CardHeader>
      <CardContent>
        {d.employees.length === 0 ? (
          <p className="text-sm text-muted-foreground">No conversations in this range.</p>
        ) : (
          <table className="w-full text-sm tabular-nums">
            <thead className="text-left text-xs text-muted-foreground">
              <tr>
                <th className="py-1 font-medium">Employee</th>
                <th className="py-1 text-right font-medium">Calls</th>
                <th className="py-1 text-right font-medium">Booked</th>
                <th className="py-1 text-right font-medium">Minutes</th>
                <th className="py-1 text-right font-medium">QA</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {d.employees.map((e) => (
                <tr key={e.employee}>
                  <td className="py-1.5">{e.employee}</td>
                  <td className="py-1.5 text-right">{e.calls}</td>
                  <td className="py-1.5 text-right">{e.booked}</td>
                  <td className="py-1.5 text-right">{e.minutes}</td>
                  <td className="py-1.5 text-right">{e.qa_avg ?? "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </CardContent>
    </Card>
  );
}

function TopList({
  title,
  rows,
  extra,
  empty,
}: {
  title: string;
  rows: [string, number][];
  extra?: [string, number][];
  empty: string;
}) {
  const max = Math.max(...rows.map((r) => r[1]), 1);
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
      </CardHeader>
      <CardContent className="grid gap-4">
        {rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">{empty}</p>
        ) : (
          <ul className="grid gap-2 text-sm">
            {rows.map(([k, n]) => (
              <li key={k} className="grid grid-cols-[8rem_1fr_auto] items-center gap-2">
                <span className="truncate capitalize">{humanize(k)}</span>
                <span className="h-2 rounded-r" style={{ width: `${(n / max) * 100}%`, background: "var(--series-1)" }} />
                <span className="tabular-nums text-muted-foreground">{n}</span>
              </li>
            ))}
          </ul>
        )}
        {extra && (
          <div className="flex flex-wrap gap-1.5">
            {extra.map(([k, n]) => (
              <span key={k} className="rounded-full border px-2 py-0.5 text-xs text-muted-foreground">
                {humanize(k)} · {n}
              </span>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
