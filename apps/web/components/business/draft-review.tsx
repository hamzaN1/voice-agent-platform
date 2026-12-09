"use client";

import { useQueryClient } from "@tanstack/react-query";
import { Sparkles } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Spinner } from "@/components/ui/misc";
import { useCurrentWorkspace } from "@/components/workspace/context";
import { ekeys, type BusinessProfile } from "@/lib/employees";
import { useKnowledgeActions, useProfileDraft, type ProfileDraft } from "@/lib/knowledge";
import { atLeast, toastError } from "@/lib/queries";

type Section = "about" | "contact" | "hours" | "services" | "policies" | "faqs";
const DAY_LABEL: Record<string, string> = { mon: "Mon", tue: "Tue", wed: "Wed", thu: "Thu", fri: "Fri", sat: "Sat", sun: "Sun" };

function summaries(p: BusinessProfile): { key: Section; label: string; lines: string[] }[] {
  const out: { key: Section; label: string; lines: string[] }[] = [];
  if (p.description) out.push({ key: "about", label: "Description", lines: [p.description] });
  const contact = [p.address, p.phone, p.email].filter(Boolean) as string[];
  if (contact.length) out.push({ key: "contact", label: "Contact details", lines: contact });
  const hours = Object.entries(p.hours ?? {}).filter(([, v]) => v.length);
  if (hours.length)
    out.push({
      key: "hours",
      label: "Opening hours",
      lines: hours.map(([d, ivs]) => `${DAY_LABEL[d] ?? d}: ${ivs.map((i) => `${i.opens}–${i.closes}`).join(", ")}`),
    });
  if (p.services?.length)
    out.push({
      key: "services",
      label: `Services (${p.services.length})`,
      lines: p.services.map((s) => [s.name, s.price, s.duration_min ? `${s.duration_min} min` : ""].filter(Boolean).join(" · ")),
    });
  if (p.policies?.length)
    out.push({ key: "policies", label: `Policies (${p.policies.length})`, lines: p.policies.map((x) => `${x.title}: ${x.text}`) });
  if (p.faqs?.length) out.push({ key: "faqs", label: `FAQs (${p.faqs.length})`, lines: p.faqs.map((x) => x.question) });
  return out;
}

export function DraftReview({ onApplied }: { onApplied: () => void }) {
  const ws = useCurrentWorkspace();
  const draft = useProfileDraft(ws.slug);
  const actions = useKnowledgeActions(ws.slug);
  const canEdit = atLeast(ws.role, "editor");
  const d = draft.data;
  if (!d || !canEdit) return null;

  if (d.status === "pending") {
    return (
      <Card className="mb-6 flex items-center gap-3 p-4 text-sm">
        <Spinner className="text-primary" />
        <span>Reading your website and drafting a profile. This usually takes under a minute…</span>
      </Card>
    );
  }
  if (d.status === "failed") {
    return (
      <Card className="mb-6 grid gap-3 p-4 text-sm">
        <p>
          <span className="font-medium">Couldn&apos;t draft a profile from your website.</span> {d.error}
        </p>
        <div className="flex gap-2">
          {d.source_id && (
            <Button size="sm" variant="outline" disabled={actions.redraft.isPending} onClick={() => actions.redraft.mutate(d.source_id!, { onError: toastError })}>
              Try again
            </Button>
          )}
          <Button size="sm" variant="ghost" onClick={() => actions.dismissDraft.mutate(d.id, { onError: toastError })}>
            Dismiss
          </Button>
        </div>
      </Card>
    );
  }
  return <ReadyDraft key={d.id} draft={d} onApplied={onApplied} />;
}

function ReadyDraft({ draft, onApplied }: { draft: ProfileDraft; onApplied: () => void }) {
  const ws = useCurrentWorkspace();
  const qc = useQueryClient();
  const actions = useKnowledgeActions(ws.slug);
  const sections = summaries(draft.profile);
  const [chosen, setChosen] = useState<Set<Section>>(() => new Set(sections.map((s) => s.key)));
  const toggle = (k: Section) =>
    setChosen((cur) => {
      const next = new Set(cur);
      if (next.has(k)) next.delete(k);
      else next.add(k);
      return next;
    });
  if (!sections.length) {
    return (
      <Card className="mb-6 flex items-center justify-between gap-3 p-4 text-sm">
        <span>Your website didn&apos;t have profile details we could use.</span>
        <Button size="sm" variant="ghost" onClick={() => actions.dismissDraft.mutate(draft.id)}>
          Dismiss
        </Button>
      </Card>
    );
  }
  return (
    <Card className="mb-6 border-primary/40">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Sparkles className="size-4 text-primary" /> A profile draft from your website is ready
        </CardTitle>
        <CardDescription>Pick the sections to use. They replace what&apos;s in those sections now; nothing else changes.</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3">
        {sections.map((s) => {
          const cites = draft.citations[s.key] ?? [];
          return (
            <label key={s.key} className="flex gap-3 rounded-lg border p-3 text-sm">
              <input
                type="checkbox"
                className="mt-0.5 size-4 accent-primary"
                checked={chosen.has(s.key)}
                onChange={() => toggle(s.key)}
                aria-label={s.label}
              />
              <span className="min-w-0 flex-1">
                <span className="block font-medium">{s.label}</span>
                <ul className="mt-1 grid gap-0.5 text-muted-foreground">
                  {s.lines.slice(0, 6).map((l, i) => (
                    <li key={i} className="truncate">
                      {l}
                    </li>
                  ))}
                  {s.lines.length > 6 && <li>…and {s.lines.length - 6} more</li>}
                </ul>
                {cites.length > 0 && (
                  <span className="mt-1 flex flex-wrap gap-x-3 text-xs">
                    From{" "}
                    {cites.map((u) => (
                      <a key={u} href={u} target="_blank" rel="noreferrer" className="text-primary hover:underline" onClick={(e) => e.stopPropagation()}>
                        {u.replace(/^https?:\/\//, "")}
                      </a>
                    ))}
                  </span>
                )}
              </span>
            </label>
          );
        })}
      </CardContent>
      <CardFooter className="justify-end">
        <Button variant="ghost" onClick={() => actions.dismissDraft.mutate(draft.id, { onError: toastError })}>
          Dismiss
        </Button>
        <Button
          disabled={chosen.size === 0 || actions.applyDraft.isPending}
          onClick={() =>
            actions.applyDraft.mutate(
              { id: draft.id, sections: [...chosen] },
              {
                onSuccess: async () => {
                  await qc.refetchQueries({ queryKey: ekeys.profile(ws.slug) });
                  onApplied();
                  toast.success("Applied to your business profile");
                },
                onError: toastError,
              },
            )
          }
        >
          {actions.applyDraft.isPending && <Spinner />} Apply {chosen.size} {chosen.size === 1 ? "section" : "sections"}
        </Button>
      </CardFooter>
    </Card>
  );
}
