"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, Check, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton, Spinner } from "@/components/ui/misc";
import { useCurrentWorkspace } from "@/components/workspace/context";
import { PageHeader } from "@/components/workspace/shell";
import { api, unwrap } from "@/lib/api/client";
import {
  AFTER_HOURS,
  ekeys,
  SKILL_META,
  useProfile,
  useRoles,
  useVoices,
  fullConfig,
  type EmployeeConfig,
  type RoleTemplate,
} from "@/lib/employees";
import { toastError } from "@/lib/queries";
import { cn } from "@/lib/utils";
import { PersonaEditor, RulesEditor, SkillsEditor } from "./editors";

const STEPS = ["Role", "Persona", "Skills", "Rules", "Review"] as const;

export function NewEmployeeWizard() {
  const ws = useCurrentWorkspace();
  const roles = useRoles();
  const profile = useProfile(ws.slug);
  const router = useRouter();
  const qc = useQueryClient();
  const [step, setStep] = useState(0);
  const [role, setRole] = useState<RoleTemplate | null>(null);
  const [config, setConfig] = useState<EmployeeConfig | null>(null);

  const services = (profile.data?.profile.services ?? []).filter((s) => s.bookable !== false).map((s) => s.name);
  const create = useMutation({
    mutationFn: (cfg: EmployeeConfig) =>
      unwrap(
        api.POST("/api/w/{slug}/employees", {
          params: { path: { slug: ws.slug } },
          body: { role: cfg.role, name: cfg.persona?.name, config: cfg },
        }),
      ),
    onSuccess: (emp) => {
      qc.setQueryData(ekeys.employee(ws.slug, emp.id), emp);
      qc.invalidateQueries({ queryKey: ekeys.employees(ws.slug), exact: true });
      toast.success(`${emp.name} is ready to test${emp.extension ? ` (extension ${emp.extension})` : ""}`);
      router.push(`/w/${ws.slug}/employees/${emp.id}?tab=test`);
    },
    onError: toastError,
  });

  const pick = (t: RoleTemplate) => {
    setRole(t);
    setConfig(fullConfig(structuredClone(t.default_config)));
    setStep(1);
  };

  return (
    <>
      <PageHeader
        title="New employee"
        description="Pick a role, then shape it. Everything can be changed later."
        actions={
          <Button variant="ghost" asChild>
            <Link href={`/w/${ws.slug}/employees`}>Cancel</Link>
          </Button>
        }
      />
      <ol className="mb-6 flex flex-wrap gap-2" aria-label="Steps">
        {STEPS.map((label, i) => (
          <li key={label}>
            <button
              type="button"
              disabled={i > 0 && !config}
              aria-current={i === step ? "step" : undefined}
              onClick={() => setStep(i)}
              className={cn(
                "flex items-center gap-2 rounded-full border px-3 py-1 text-sm text-muted-foreground disabled:opacity-50",
                i === step && "border-primary bg-primary/10 font-medium text-foreground",
                i < step && "text-foreground",
              )}
            >
              <span
                className={cn(
                  "grid size-5 place-items-center rounded-full bg-muted text-xs",
                  i < step && "bg-primary text-primary-foreground",
                )}
              >
                {i < step ? <Check className="size-3" /> : i + 1}
              </span>
              {label}
            </button>
          </li>
        ))}
      </ol>

      {step === 0 && (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {roles.isPending
            ? [0, 1, 2, 3, 4].map((i) => <Skeleton key={i} className="h-40" />)
            : roles.data?.map((t) => (
                <button key={t.key} type="button" onClick={() => pick(t)} className="text-left">
                  <Card
                    className={cn(
                      "grid h-full gap-2 p-5 transition-colors hover:border-primary/50 hover:bg-accent/30",
                      role?.key === t.key && "border-primary ring-1 ring-primary",
                    )}
                  >
                    <div className="font-semibold">{t.name}</div>
                    <div className="text-sm font-medium text-primary">{t.tagline}</div>
                    <p className="text-sm text-muted-foreground">{t.description}</p>
                  </Card>
                </button>
              ))}
        </div>
      )}

      {config && step === 1 && <PersonaEditor value={config} onChange={setConfig} />}
      {config && step === 2 && <SkillsEditor value={config} onChange={setConfig} services={services} />}
      {config && step === 3 && <RulesEditor value={config} onChange={setConfig} />}
      {config && role && step === 4 && <Review role={role} config={config} hasServices={services.length > 0} />}

      {step > 0 && config && (
        <div className="mt-6 flex justify-between gap-2">
          <Button variant="outline" onClick={() => setStep(step - 1)}>
            <ArrowLeft /> Back
          </Button>
          {step < STEPS.length - 1 ? (
            <Button onClick={() => setStep(step + 1)}>
              Next <ArrowRight />
            </Button>
          ) : (
            <Button onClick={() => create.mutate(config)} disabled={create.isPending}>
              {create.isPending && <Spinner />} Create {config.persona?.name || "employee"}
            </Button>
          )}
        </div>
      )}
    </>
  );
}

function Review({ role, config, hasServices }: { role: RoleTemplate; config: EmployeeConfig; hasServices: boolean }) {
  const ws = useCurrentWorkspace();
  const voices = useVoices();
  const p = config.persona;
  const r = config.rules;
  const voice = voices.data?.find((v) => v.id === p.voice)?.label ?? p.voice;
  const needsServices = config.skills?.some((s) => s.type === "booking") && !hasServices;
  return (
    <div className="grid gap-4">
      {needsServices && (
        <div className="flex gap-3 rounded-lg border border-warning/50 bg-warning/10 p-4 text-sm">
          <TriangleAlert className="size-5 shrink-0 text-warning" />
          <p>
            Booking needs at least one bookable service. You can create {p.name || "the employee"} now and
            test it, but add services in the{" "}
            <Link className="font-medium underline" href={`/w/${ws.slug}/business`}>
              business profile
            </Link>{" "}
            before publishing.
          </p>
        </div>
      )}
      <Card>
        <CardHeader>
          <CardTitle>
            {p.name} · {role.name}
          </CardTitle>
          <CardDescription>
            {voice} voice, {p.tone} tone
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 text-sm">
          <div>
            <div className="mb-1 font-medium">Greeting</div>
            <p className="text-muted-foreground">
              “{(p.greeting ?? "").replaceAll("{business}", ws.name).replaceAll("{name}", p.name ?? "")}”
            </p>
          </div>
          <div>
            <div className="mb-1 font-medium">Skills</div>
            <ul className="flex flex-wrap gap-2">
              {(config.skills ?? []).map((s) => (
                <li key={s.type} className="rounded-full bg-secondary px-2.5 py-0.5 text-secondary-foreground">
                  {SKILL_META[s.type].label}
                </li>
              ))}
              {!config.skills?.length && <li className="text-muted-foreground">None: it can only chat.</li>}
            </ul>
          </div>
          <div>
            <div className="mb-1 font-medium">Rules</div>
            <ul className="list-inside list-disc text-muted-foreground">
              {(r.never ?? []).filter(Boolean).map((x) => (
                <li key={`n-${x}`}>Never {x}</li>
              ))}
              {(r.always ?? []).filter(Boolean).map((x) => (
                <li key={`a-${x}`}>Always {x}</li>
              ))}
              <li>
                After hours: {AFTER_HOURS.find((o) => o.value === r.after_hours)?.label.toLowerCase() ?? "answer normally"}
              </li>
              <li>Calls end after {r.max_call_minutes ?? 10} minutes</li>
            </ul>
          </div>
        </CardContent>
      </Card>
      <p className="text-sm text-muted-foreground">
        It starts as a draft: test it in the browser, then publish to put it on its extension.
      </p>
    </div>
  );
}
