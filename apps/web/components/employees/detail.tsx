"use client";

import { ArrowLeft, Info, MoreHorizontal, Pause, Phone, Play, Rocket, Trash2, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useId, useState } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/input";
import {
  Dialog,
  EmptyState,
  Menu,
  MenuContent,
  MenuItem,
  MenuSeparator,
  MenuTrigger,
  Skeleton,
  Spinner,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/components/ui/misc";
import { useCurrentWorkspace } from "@/components/workspace/context";
import { PageHeader } from "@/components/workspace/shell";
import { ApiError } from "@/lib/api/client";
import {
  formatDuration,
  fullConfig,
  OUTCOME_LABEL,
  sameConfig,
  STATUS_LABEL,
  STATUS_VARIANT,
  useConversations,
  useEmployee,
  useEmployeeActions,
  usePreview,
  useProfile,
  useRoles,
  useVersion,
  useVersions,
  type Employee,
  type EmployeeConfig,
} from "@/lib/employees";
import { atLeast, toastError } from "@/lib/queries";
import { formatDateTime } from "@/lib/utils";
import { PersonaEditor, RulesEditor, SkillsEditor } from "./editors";
import { Simulations } from "./simulations";
import { TestCall } from "./test-call";

const TABS = ["overview", "persona", "skills", "rules", "test", "simulations", "versions", "prompt"] as const;
type Tab = (typeof TABS)[number];

export function EmployeeDetail() {
  const ws = useCurrentWorkspace();
  const { id } = useParams<{ id: string }>();
  const q = useEmployee(ws.slug, id);
  if (q.error instanceof ApiError && (q.error.status === 404 || q.error.status === 422)) {
    return (
      <EmptyState
        title="Employee not found"
        action={
          <Button asChild>
            <Link href={`/w/${ws.slug}/employees`}>All employees</Link>
          </Button>
        }
      >
        It may have been deleted.
      </EmptyState>
    );
  }
  if (!q.data) {
    return (
      <div className="grid gap-4">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-64" />
      </div>
    );
  }
  return <EmployeeEditor key={q.data.id} employee={q.data} />;
}

function EmployeeEditor({ employee }: { employee: Employee }) {
  const ws = useCurrentWorkspace();
  const router = useRouter();
  const search = useSearchParams();
  const roles = useRoles();
  const profile = useProfile(ws.slug);
  const actions = useEmployeeActions(ws.slug, employee.id);
  const canEdit = atLeast(ws.role, "editor");
  const isAdmin = atLeast(ws.role, "admin");
  const [draft, setDraft] = useState<EmployeeConfig>(fullConfig(employee.config));
  const [publishOpen, setPublishOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const dirty = !sameConfig(draft, employee.config);

  const tabParam = search.get("tab");
  const tab: Tab = TABS.includes(tabParam as Tab) ? (tabParam as Tab) : "overview";
  const setTab = (t: string) => router.replace(`?tab=${t}`, { scroll: false });

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const services = (profile.data?.profile.services ?? []).filter((s) => s.bookable !== false).map((s) => s.name);
  const roleName = roles.data?.find((r) => r.key === employee.role)?.name ?? employee.role;

  const save = () =>
    actions.save.mutateAsync(
      { config: draft, name: draft.persona?.name || undefined },
      {
        onSuccess: (e) => {
          setDraft(fullConfig(e.config));
          toast.success("Draft saved");
        },
        onError: toastError,
      },
    );

  const setStatus = (status: "live" | "paused") =>
    actions.save.mutate(
      { status },
      {
        onSuccess: (e) =>
          toast.success(status === "paused" ? `${e.name} is paused and won't answer calls` : `${e.name} is live again`),
        onError: toastError,
      },
    );

  const neverPublished = !employee.published_version;
  return (
    <div className="pb-20">
      <Button variant="ghost" size="sm" className="-ml-2 mb-2" asChild>
        <Link href={`/w/${ws.slug}/employees`}>
          <ArrowLeft /> Employees
        </Link>
      </Button>
      <PageHeader
        title={
          <span className="flex flex-wrap items-center gap-3">
            {employee.name}
            <Badge variant={STATUS_VARIANT[employee.status]}>{STATUS_LABEL[employee.status]}</Badge>
          </span>
        }
        description={
          <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span>{roleName}</span>
            {employee.extension && (
              <span className="inline-flex items-center gap-1">
                <Phone className="size-3.5" /> Extension {employee.extension}
              </span>
            )}
            <span>
              {employee.published_version ? `Live version ${employee.published_version}` : "Not published yet"}
            </span>
          </span>
        }
        actions={
          canEdit && (
            <>
              <Button onClick={() => setPublishOpen(true)} disabled={employee.problems.length > 0 && !dirty}>
                <Rocket /> Publish
              </Button>
              <Menu>
                <MenuTrigger asChild>
                  <Button variant="outline" size="icon" aria-label="More actions">
                    <MoreHorizontal />
                  </Button>
                </MenuTrigger>
                <MenuContent align="end">
                  {employee.status === "live" && (
                    <MenuItem onSelect={() => setStatus("paused")}>
                      <Pause /> Pause
                    </MenuItem>
                  )}
                  {employee.status === "paused" && (
                    <MenuItem onSelect={() => setStatus("live")}>
                      <Play /> Resume
                    </MenuItem>
                  )}
                  {employee.status === "draft" && <MenuItem disabled>Publish to go live</MenuItem>}
                  {isAdmin && (
                    <>
                      <MenuSeparator />
                      <MenuItem className="text-destructive" onSelect={() => setDeleteOpen(true)}>
                        <Trash2 /> Delete
                      </MenuItem>
                    </>
                  )}
                </MenuContent>
              </Menu>
            </>
          )
        }
      />

      {employee.problems.length > 0 && (
        <div className="mb-6 flex gap-3 rounded-lg border border-warning/50 bg-warning/10 p-4 text-sm">
          <TriangleAlert className="size-5 shrink-0 text-warning" />
          <div className="grid gap-1">
            <p className="font-medium">Before {employee.name} can be published:</p>
            <ul className="list-inside list-disc">
              {employee.problems.map((p) => (
                <li key={p}>{p}</li>
              ))}
            </ul>
            <Link className="font-medium underline" href={`/w/${ws.slug}/business`}>
              Open the business profile
            </Link>
          </div>
        </div>
      )}
      {employee.profile_changed_since_publish && employee.status !== "draft" && (
        <div className="mb-6 flex gap-3 rounded-lg border bg-accent/40 p-4 text-sm">
          <Info className="size-5 shrink-0 text-primary" />
          <p>
            The business profile changed after version {employee.published_version} was published. Publish again
            so {employee.name} uses the new details.
          </p>
        </div>
      )}

      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="mb-6 overflow-x-auto">
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="persona">Persona</TabsTrigger>
          <TabsTrigger value="skills">Skills</TabsTrigger>
          <TabsTrigger value="rules">Rules</TabsTrigger>
          <TabsTrigger value="test">Test call</TabsTrigger>
          <TabsTrigger value="simulations">Simulations</TabsTrigger>
          <TabsTrigger value="versions">Versions</TabsTrigger>
          <TabsTrigger value="prompt">Prompt</TabsTrigger>
        </TabsList>
        <TabsContent value="overview">
          <Overview employee={employee} neverPublished={neverPublished} onTest={() => setTab("test")} />
        </TabsContent>
        <TabsContent value="persona">
          <PersonaEditor value={draft} onChange={setDraft} disabled={!canEdit} />
        </TabsContent>
        <TabsContent value="skills">
          <SkillsEditor value={draft} onChange={setDraft} disabled={!canEdit} services={services} />
        </TabsContent>
        <TabsContent value="rules">
          <RulesEditor value={draft} onChange={setDraft} disabled={!canEdit} />
        </TabsContent>
        <TabsContent value="test">
          {canEdit ? (
            <TestCall slug={ws.slug} employee={employee} dirty={dirty} />
          ) : (
            <EmptyState title="Editors only">Ask an editor to run test calls.</EmptyState>
          )}
        </TabsContent>
        <TabsContent value="simulations">
          <Simulations employee={employee} dirty={dirty} />
        </TabsContent>
        <TabsContent value="versions">
          <Versions employee={employee} canEdit={canEdit} onRestored={(c) => setDraft(c)} />
        </TabsContent>
        <TabsContent value="prompt">
          <PromptPreview employee={employee} active={tab === "prompt"} dirty={dirty} />
        </TabsContent>
      </Tabs>

      {dirty && canEdit && (
        <div className="fixed inset-x-0 bottom-0 z-30 border-t bg-card/95 backdrop-blur md:left-60">
          <div className="mx-auto flex max-w-6xl items-center justify-between gap-3 px-4 py-3 md:px-8">
            <span className="text-sm">You have unsaved changes.</span>
            <div className="flex gap-2">
              <Button variant="ghost" onClick={() => setDraft(fullConfig(employee.config))} disabled={actions.save.isPending}>
                Discard
              </Button>
              <Button onClick={() => save().catch(() => undefined)} disabled={actions.save.isPending}>
                {actions.save.isPending && <Spinner />} Save draft
              </Button>
            </div>
          </div>
        </div>
      )}

      <PublishDialog
        open={publishOpen}
        onOpenChange={setPublishOpen}
        employee={employee}
        dirty={dirty}
        onPublish={async (notes) => {
          if (dirty) await save();
          const e = await actions.publish.mutateAsync(notes);
          setDraft(fullConfig(e.config));
          toast.success(
            `${e.name} version ${e.published_version} is live${e.extension ? ` on extension ${e.extension}` : ""}`,
          );
        }}
      />
      <Dialog
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        title={`Delete ${employee.name}?`}
        description="Its extension stops answering. Past conversations are kept."
      >
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={() => setDeleteOpen(false)}>
            Cancel
          </Button>
          <Button
            variant="destructive"
            disabled={actions.remove.isPending}
            onClick={() =>
              actions.remove.mutate(undefined, {
                onSuccess: () => {
                  toast.success(`${employee.name} deleted`);
                  router.push(`/w/${ws.slug}/employees`);
                },
                onError: toastError,
              })
            }
          >
            Delete
          </Button>
        </div>
      </Dialog>
    </div>
  );
}

function PublishDialog({
  open,
  onOpenChange,
  employee,
  dirty,
  onPublish,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  employee: Employee;
  dirty: boolean;
  onPublish: (notes: string) => Promise<void>;
}) {
  const id = useId();
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const next = (employee.published_version ?? 0) + 1;
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Publish version ${next}`}
      description={
        employee.extension
          ? `Calls to extension ${employee.extension} will use this version right away.`
          : "This version will answer calls right away."
      }
    >
      <form
        className="grid gap-4"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          try {
            await onPublish(notes);
            setNotes("");
            onOpenChange(false);
          } catch (err) {
            toastError(err);
          } finally {
            setBusy(false);
          }
        }}
      >
        {dirty && <p className="text-sm text-muted-foreground">Your unsaved changes will be saved first.</p>}
        <Field label="What changed? (optional)" htmlFor={`${id}-notes`}>
          <Input
            id={`${id}-notes`}
            value={notes}
            maxLength={500}
            placeholder="e.g. Added Saturday hours"
            onChange={(e) => setNotes(e.target.value)}
          />
        </Field>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button type="submit" disabled={busy}>
            {busy && <Spinner />} Publish
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function Overview({
  employee,
  neverPublished,
  onTest,
}: {
  employee: Employee;
  neverPublished: boolean;
  onTest: () => void;
}) {
  const ws = useCurrentWorkspace();
  const convs = useConversations(ws.slug, employee.id);
  const recent = convs.data?.slice(0, 8) ?? [];
  return (
    <div className="grid gap-4 lg:grid-cols-[1fr_2fr]">
      <Card className="self-start">
        <CardHeader>
          <CardTitle>How to reach {employee.name}</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-3 text-sm">
          {employee.status === "live" ? (
            <p>
              Dial <strong className="tabular-nums">{employee.extension}</strong> from a phone registered to the
              PBX. Calls are answered by version {employee.published_version}.
            </p>
          ) : employee.status === "paused" ? (
            <p>Paused: calls to extension {employee.extension} hear a not-in-service message.</p>
          ) : (
            <p>
              {neverPublished ? "Not published yet" : "Draft"}: extension {employee.extension} goes live when you
              publish.
            </p>
          )}
          <Button variant="outline" className="justify-self-start" onClick={onTest}>
            <Phone /> Test in the browser
          </Button>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>Recent conversations</CardTitle>
          <CardDescription>Phone calls and test calls with {employee.name}.</CardDescription>
        </CardHeader>
        <CardContent>
          {convs.isPending ? (
            <Skeleton className="h-24" />
          ) : recent.length === 0 ? (
            <p className="py-6 text-center text-sm text-muted-foreground">No conversations yet.</p>
          ) : (
            <ul className="divide-y">
              {recent.map((c) => (
                <li key={c.id}>
                  <Link
                    href={`/w/${ws.slug}/conversations/${c.id}`}
                    className="flex items-center gap-3 py-2 text-sm hover:text-primary"
                  >
                    <span className="w-36 shrink-0 text-muted-foreground">{formatDateTime(c.started_at, ws.timezone)}</span>
                    <span className="flex-1 truncate">
                      {c.channel === "webcall" ? "Test call" : c.from_number || "Unknown caller"}
                    </span>
                    <span className="tabular-nums text-muted-foreground">{formatDuration(c.started_at, c.ended_at)}</span>
                    {c.outcome && <Badge variant="outline">{OUTCOME_LABEL[c.outcome] ?? c.outcome}</Badge>}
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function Versions({
  employee,
  canEdit,
  onRestored,
}: {
  employee: Employee;
  canEdit: boolean;
  onRestored: (c: EmployeeConfig) => void;
}) {
  const ws = useCurrentWorkspace();
  const versions = useVersions(ws.slug, employee.id);
  const actions = useEmployeeActions(ws.slug, employee.id);
  const [viewing, setViewing] = useState<number | null>(null);
  const detail = useVersion(ws.slug, employee.id, viewing);

  if (versions.isPending) return <Skeleton className="h-40" />;
  if (!versions.data?.length) {
    return <EmptyState title="No versions yet">Each publish creates a version you can come back to.</EmptyState>;
  }
  return (
    <>
      <Card>
        <ul className="divide-y">
          {versions.data.map((v) => (
            <li key={v.id} className="flex flex-wrap items-center gap-3 px-5 py-3 text-sm">
              <span className="font-semibold tabular-nums">v{v.version}</span>
              {v.version === employee.published_version && <Badge variant="success">Live</Badge>}
              <span className="min-w-0 flex-1 truncate">{v.notes || <span className="text-muted-foreground">No notes</span>}</span>
              <span className="text-muted-foreground">{formatDateTime(v.published_at, ws.timezone)}</span>
              <Button variant="ghost" size="sm" onClick={() => setViewing(v.version)}>
                View
              </Button>
              {canEdit && (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={actions.restore.isPending}
                  onClick={() =>
                    actions.restore.mutate(v.version, {
                      onSuccess: (e) => {
                        onRestored(fullConfig(e.config));
                        toast.success(`Version ${v.version} copied to the draft. Publish to make it live.`);
                      },
                      onError: toastError,
                    })
                  }
                >
                  Restore to draft
                </Button>
              )}
            </li>
          ))}
        </ul>
      </Card>
      <Dialog
        open={viewing !== null}
        onOpenChange={(o) => !o && setViewing(null)}
        title={`Version ${viewing}`}
        description="The exact instructions this version runs with."
      >
        {detail.data ? (
          <pre className="max-h-[60vh] overflow-auto whitespace-pre-wrap rounded-md bg-muted p-3 text-xs">
            {detail.data.compiled_prompt}
          </pre>
        ) : (
          <Skeleton className="h-60" />
        )}
      </Dialog>
    </>
  );
}

function PromptPreview({ employee, active, dirty }: { employee: Employee; active: boolean; dirty: boolean }) {
  const ws = useCurrentWorkspace();
  const preview = usePreview(ws.slug, employee.id, active);
  if (!preview.data) return <Skeleton className="h-80" />;
  const tools = preview.data.tools as { name: string; description: string }[];
  return (
    <div className="grid gap-4 lg:grid-cols-[2fr_1fr]">
      <Card>
        <CardHeader>
          <CardTitle>Instructions</CardTitle>
          <CardDescription>
            Generated from the saved draft and the business profile{dirty ? " (unsaved changes aren't included)" : ""}.
            Each call also gets the current date and caller ID.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-3">
          <p className="rounded-md border bg-accent/30 p-3 text-sm">
            <span className="font-medium">Greeting:</span> “{preview.data.greeting}”
          </p>
          <pre className="max-h-[65vh] overflow-auto whitespace-pre-wrap rounded-md bg-muted p-3 text-xs leading-relaxed">
            {preview.data.system_prompt}
          </pre>
        </CardContent>
      </Card>
      <Card className="self-start">
        <CardHeader>
          <CardTitle>Tools</CardTitle>
          <CardDescription>Actions the employee can take during a call.</CardDescription>
        </CardHeader>
        <CardContent>
          <ul className="grid gap-3 text-sm">
            {tools.map((t) => (
              <li key={t.name}>
                <code className="font-medium">{t.name}</code>
                <p className="text-muted-foreground">{t.description}</p>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>
    </div>
  );
}
