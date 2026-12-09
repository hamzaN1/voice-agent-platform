"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Copy, Globe, Plus, Sparkles, X } from "lucide-react";
import { useEffect, useId, useState, type ReactNode } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, Textarea } from "@/components/ui/input";
import {
  Dialog,
  Menu,
  MenuContent,
  MenuItem,
  MenuLabel,
  MenuTrigger,
  Skeleton,
  Spinner,
  Switch,
} from "@/components/ui/misc";
import { AddSourceDialog } from "@/components/knowledge/view";
import { useCurrentWorkspace } from "@/components/workspace/context";
import { PageHeader } from "@/components/workspace/shell";
import { api, unwrap } from "@/lib/api/client";
import { ekeys, sameConfig, usePresets, useProfile, type BusinessProfile } from "@/lib/employees";
import { atLeast, toastError } from "@/lib/queries";
import { DraftReview } from "./draft-review";

const DAYS = [
  ["mon", "Monday"],
  ["tue", "Tuesday"],
  ["wed", "Wednesday"],
  ["thu", "Thursday"],
  ["fri", "Friday"],
  ["sat", "Saturday"],
  ["sun", "Sunday"],
] as const;

const PRESET_LABELS: Record<string, string> = {
  dental: "Dental clinic",
  salon: "Hair salon",
  home_services: "Home services",
  restaurant: "Restaurant",
};

const BOOKING_DEFAULTS = { slot_minutes: 30, min_notice_minutes: 60, max_days_ahead: 60, capacity: 1 };

const EMPTY: BusinessProfile = {
  description: "",
  address: "",
  phone: "",
  email: "",
  website: "",
  hours: {},
  services: [],
  policies: [],
  faqs: [],
  booking: BOOKING_DEFAULTS,
};

/** Drop half-filled rows the API would reject, so saving never fails on blanks. */
function clean(p: BusinessProfile): BusinessProfile {
  const hours = Object.fromEntries(
    Object.entries(p.hours ?? {}).map(([d, ivs]) => [d, ivs.filter((i) => i.opens && i.closes)]),
  );
  return {
    ...p,
    hours,
    services: (p.services ?? [])
      .filter((s) => s.name.trim())
      .map((s) => ({ ...s, price: s.price || null, description: s.description || null })),
    policies: (p.policies ?? []).filter((x) => x.title.trim() && x.text.trim()),
    faqs: (p.faqs ?? []).filter((x) => x.question.trim() && x.answer.trim()),
  };
}

export function ProfileView() {
  const ws = useCurrentWorkspace();
  const q = useProfile(ws.slug);
  const [rev, setRev] = useState(0); // bumped when a website draft is applied
  const [importing, setImporting] = useState(false);
  return (
    <>
      <PageHeader
        title="Business profile"
        description="Facts every employee knows: hours, services, policies and answers to common questions."
        actions={
          atLeast(ws.role, "editor") && (
            <Button variant="outline" onClick={() => setImporting(true)}>
              <Globe /> Import from website
            </Button>
          )
        }
      />
      <DraftReview onApplied={() => setRev((r) => r + 1)} />
      <AddSourceDialog open={importing} onOpenChange={setImporting} draftByDefault />
      {q.data ? (
        <ProfileEditor key={rev} initial={{ ...EMPTY, ...q.data.profile }} />
      ) : (
        <div className="grid gap-4">
          <Skeleton className="h-40" />
          <Skeleton className="h-64" />
        </div>
      )}
    </>
  );
}

function ProfileEditor({ initial }: { initial: BusinessProfile }) {
  const ws = useCurrentWorkspace();
  const qc = useQueryClient();
  const presets = usePresets();
  const canEdit = atLeast(ws.role, "editor");
  const disabled = !canEdit;
  const [p, setP] = useState<BusinessProfile>(initial);
  const [base, setBase] = useState<BusinessProfile>(initial);
  const [pendingPreset, setPendingPreset] = useState<string | null>(null);
  const dirty = !sameConfig(p, base);
  const set = (patch: Partial<BusinessProfile>) => setP((cur) => ({ ...cur, ...patch }));
  const id = useId();

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const save = useMutation({
    mutationFn: (body: BusinessProfile) =>
      unwrap(api.PUT("/api/w/{slug}/profile", { params: { path: { slug: ws.slug } }, body })),
    onSuccess: (res) => {
      const saved = { ...EMPTY, ...res.profile };
      setP(saved);
      setBase(saved);
      // The editor owns its state once mounted; this only refreshes other readers.
      qc.setQueryData(ekeys.profile(ws.slug), res);
      qc.invalidateQueries({ queryKey: ekeys.employees(ws.slug) });
      toast.success("Business profile saved");
    },
    onError: toastError,
  });

  const isEmpty = !p.services?.length && !Object.keys(p.hours ?? {}).length && !p.description;
  const loadPreset = (key: string) => {
    const preset = presets.data?.[key];
    if (preset) setP({ ...EMPTY, ...preset });
    setPendingPreset(null);
  };

  const services = p.services ?? [];
  const policies = p.policies ?? [];
  const faqs = p.faqs ?? [];
  const booking = { ...BOOKING_DEFAULTS, ...p.booking } as typeof BOOKING_DEFAULTS;

  return (
    <div className="grid gap-4 pb-20">
      {canEdit && (
        <div className="flex justify-end">
          <Menu>
            <MenuTrigger asChild>
              <Button variant="outline">
                <Sparkles /> Load sample data
              </Button>
            </MenuTrigger>
            <MenuContent align="end">
              <MenuLabel>Fill in an example business</MenuLabel>
              {Object.keys(presets.data ?? {}).map((k) => (
                <MenuItem key={k} onSelect={() => (isEmpty ? loadPreset(k) : setPendingPreset(k))}>
                  {PRESET_LABELS[k] ?? k}
                </MenuItem>
              ))}
            </MenuContent>
          </Menu>
        </div>
      )}

      <Section title="About the business">
        <Field label="Description" htmlFor={`${id}-desc`} hint="A sentence or two, in the way you'd describe it to a new hire.">
          <Textarea
            id={`${id}-desc`}
            rows={3}
            maxLength={2000}
            value={p.description ?? ""}
            disabled={disabled}
            onChange={(e) => set({ description: e.target.value })}
          />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          {(
            [
              ["address", "Address", "text"],
              ["phone", "Phone", "tel"],
              ["email", "Email", "email"],
              ["website", "Website", "url"],
            ] as const
          ).map(([key, label, type]) => (
            <Field key={key} label={label} htmlFor={`${id}-${key}`}>
              <Input
                id={`${id}-${key}`}
                type={type}
                value={p[key] ?? ""}
                disabled={disabled}
                onChange={(e) => set({ [key]: e.target.value })}
              />
            </Field>
          ))}
        </div>
      </Section>

      <Section title="Opening hours" description="Days without hours are closed. Times are in the workspace time zone.">
        <div className="grid gap-3">
          {DAYS.map(([day, label]) => {
            const ivs = p.hours?.[day] ?? [];
            const setDay = (next: typeof ivs) => set({ hours: { ...p.hours, [day]: next } });
            return (
              <div key={day} className="grid gap-2 sm:grid-cols-[7rem_1fr] sm:items-start">
                <div className="pt-2 text-sm font-medium">{label}</div>
                <div className="flex flex-wrap items-center gap-2">
                  {ivs.length === 0 && <span className="py-2 text-sm text-muted-foreground">Closed</span>}
                  {ivs.map((iv, i) => (
                    <div key={i} className="flex items-center gap-1">
                      <Input
                        type="time"
                        className="w-28"
                        aria-label={`${label} opens`}
                        value={iv.opens}
                        disabled={disabled}
                        onChange={(e) => setDay(ivs.map((x, j) => (j === i ? { ...x, opens: e.target.value } : x)))}
                      />
                      <span className="text-muted-foreground">–</span>
                      <Input
                        type="time"
                        className="w-28"
                        aria-label={`${label} closes`}
                        value={iv.closes}
                        disabled={disabled}
                        onChange={(e) => setDay(ivs.map((x, j) => (j === i ? { ...x, closes: e.target.value } : x)))}
                      />
                      {!disabled && (
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={`Remove ${label} hours ${i + 1}`}
                          onClick={() => setDay(ivs.filter((_, j) => j !== i))}
                        >
                          <X />
                        </Button>
                      )}
                    </div>
                  ))}
                  {!disabled && (
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={`Add ${label} hours`}
                      onClick={() =>
                        setDay([...ivs, ivs.length ? { opens: "13:00", closes: "17:00" } : { opens: "09:00", closes: "17:00" }])
                      }
                    >
                      <Plus /> {ivs.length ? "Split" : "Add hours"}
                    </Button>
                  )}
                  {!disabled && day === "mon" && ivs.length > 0 && (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() =>
                        set({ hours: { ...p.hours, tue: ivs, wed: ivs, thu: ivs, fri: ivs } })
                      }
                    >
                      <Copy /> Copy to weekdays
                    </Button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </Section>

      <Section title="Services" description="What you offer. Bookable services can be booked by employees with the booking skill.">
        {services.map((s, i) => {
          const setS = (patch: Partial<typeof s>) =>
            set({ services: services.map((x, j) => (j === i ? { ...x, ...patch } : x)) });
          return (
            <div key={i} className="grid gap-3 rounded-lg border p-3">
              <div className="grid gap-3 sm:grid-cols-[2fr_1fr_1fr_auto] sm:items-end">
                <Field label="Name" htmlFor={`${id}-s${i}-name`}>
                  <Input id={`${id}-s${i}-name`} value={s.name} disabled={disabled} onChange={(e) => setS({ name: e.target.value })} />
                </Field>
                <Field label="Minutes" htmlFor={`${id}-s${i}-dur`}>
                  <Input
                    id={`${id}-s${i}-dur`}
                    type="number"
                    min={5}
                    max={480}
                    step={5}
                    value={s.duration_min ?? 30}
                    disabled={disabled}
                    onChange={(e) => setS({ duration_min: Number(e.target.value) || 30 })}
                  />
                </Field>
                <Field label="Price" htmlFor={`${id}-s${i}-price`}>
                  <Input
                    id={`${id}-s${i}-price`}
                    placeholder="$120"
                    value={s.price ?? ""}
                    disabled={disabled}
                    onChange={(e) => setS({ price: e.target.value })}
                  />
                </Field>
                {!disabled && (
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={`Remove service ${s.name || i + 1}`}
                    onClick={() => set({ services: services.filter((_, j) => j !== i) })}
                  >
                    <X />
                  </Button>
                )}
              </div>
              <div className="grid gap-3 sm:grid-cols-[1fr_auto] sm:items-center">
                <Input
                  aria-label="Service description"
                  placeholder="Short description (optional)"
                  value={s.description ?? ""}
                  disabled={disabled}
                  onChange={(e) => setS({ description: e.target.value })}
                />
                <label className="flex items-center gap-2 text-sm">
                  <Switch
                    checked={s.bookable ?? true}
                    disabled={disabled}
                    onCheckedChange={(bookable) => setS({ bookable })}
                    aria-label={`${s.name || "Service"} is bookable`}
                  />
                  Bookable
                </label>
              </div>
            </div>
          );
        })}
        {!disabled && (
          <AddButton onClick={() => set({ services: [...services, { name: "", duration_min: 30, bookable: true }] })}>
            Add service
          </AddButton>
        )}
      </Section>

      <Section title="Booking rules" description="How appointments are offered.">
        <div className="grid gap-4 sm:grid-cols-4">
          {(
            [
              ["slot_minutes", "Slot length (min)", 5, 120],
              ["min_notice_minutes", "Minimum notice (min)", 0, 10080],
              ["max_days_ahead", "Book up to (days ahead)", 1, 365],
              ["capacity", "Bookings per slot", 1, 50],
            ] as const
          ).map(([key, label, min, max]) => (
            <Field key={key} label={label} htmlFor={`${id}-${key}`}>
              <Input
                id={`${id}-${key}`}
                type="number"
                min={min}
                max={max}
                value={booking[key]}
                disabled={disabled}
                onChange={(e) => set({ booking: { ...booking, [key]: Number(e.target.value) } })}
              />
            </Field>
          ))}
        </div>
      </Section>

      <Section title="Policies" description="Cancellation, payment, parking… anything callers ask about.">
        {policies.map((x, i) => (
          <PairRow
            key={i}
            a={{ label: "Title", value: x.title }}
            b={{ label: "Policy", value: x.text }}
            disabled={disabled}
            onChange={(title, text) => set({ policies: policies.map((y, j) => (j === i ? { title, text } : y)) })}
            onRemove={() => set({ policies: policies.filter((_, j) => j !== i) })}
          />
        ))}
        {!disabled && <AddButton onClick={() => set({ policies: [...policies, { title: "", text: "" }] })}>Add policy</AddButton>}
      </Section>

      <Section title="FAQs" description="Questions callers often ask, with the answer you'd give.">
        {faqs.map((x, i) => (
          <PairRow
            key={i}
            a={{ label: "Question", value: x.question }}
            b={{ label: "Answer", value: x.answer }}
            disabled={disabled}
            onChange={(question, answer) => set({ faqs: faqs.map((y, j) => (j === i ? { question, answer } : y)) })}
            onRemove={() => set({ faqs: faqs.filter((_, j) => j !== i) })}
          />
        ))}
        {!disabled && <AddButton onClick={() => set({ faqs: [...faqs, { question: "", answer: "" }] })}>Add FAQ</AddButton>}
      </Section>

      {dirty && canEdit && (
        <div className="fixed inset-x-0 bottom-0 z-30 border-t bg-card/95 backdrop-blur md:left-60">
          <div className="mx-auto flex max-w-6xl items-center justify-between gap-3 px-4 py-3 md:px-8">
            <span className="text-sm">You have unsaved changes.</span>
            <div className="flex gap-2">
              <Button variant="ghost" onClick={() => setP(base)} disabled={save.isPending}>
                Discard
              </Button>
              <Button onClick={() => save.mutate(clean(p))} disabled={save.isPending}>
                {save.isPending && <Spinner />} Save profile
              </Button>
            </div>
          </div>
        </div>
      )}

      <Dialog
        open={pendingPreset !== null}
        onOpenChange={(o) => !o && setPendingPreset(null)}
        title="Replace the current profile?"
        description="The sample replaces what's in the form. Nothing is saved until you click Save."
      >
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={() => setPendingPreset(null)}>
            Cancel
          </Button>
          <Button onClick={() => pendingPreset && loadPreset(pendingPreset)}>Replace</Button>
        </div>
      </Dialog>
    </div>
  );
}

function Section({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        {description && <CardDescription>{description}</CardDescription>}
      </CardHeader>
      <CardContent className="grid gap-4">{children}</CardContent>
    </Card>
  );
}

function AddButton({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return (
    <Button type="button" variant="outline" size="sm" className="justify-self-start" onClick={onClick}>
      <Plus /> {children}
    </Button>
  );
}

function PairRow({
  a,
  b,
  disabled,
  onChange,
  onRemove,
}: {
  a: { label: string; value: string };
  b: { label: string; value: string };
  disabled: boolean;
  onChange: (a: string, b: string) => void;
  onRemove: () => void;
}) {
  return (
    <div className="grid gap-2 rounded-lg border p-3">
      <div className="flex gap-2">
        <Input
          aria-label={a.label}
          placeholder={a.label}
          value={a.value}
          disabled={disabled}
          onChange={(e) => onChange(e.target.value, b.value)}
        />
        {!disabled && (
          <Button variant="ghost" size="icon" aria-label={`Remove ${a.value || a.label.toLowerCase()}`} onClick={onRemove}>
            <X />
          </Button>
        )}
      </div>
      <Textarea
        aria-label={b.label}
        placeholder={b.label}
        rows={2}
        value={b.value}
        disabled={disabled}
        onChange={(e) => onChange(a.value, e.target.value)}
      />
    </div>
  );
}
