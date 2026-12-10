"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, MailPlus, Trash2 } from "lucide-react";
import { useId, useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, NativeSelect } from "@/components/ui/input";
import { Dialog, Spinner, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/misc";
import { api, unwrap } from "@/lib/api/client";
import { allTimezones, INDUSTRIES } from "@/lib/constants";
import { atLeast, keys, toastError, useMe, type Role } from "@/lib/queries";
import { formatDateTime } from "@/lib/utils";
import { useCurrentWorkspace } from "./context";
import { CallSettings, UsageView, WebhookSettings } from "./settings-calls";
import { PhoneSettings } from "./settings-phone";
import { PageHeader } from "./shell";

const ROLES: { value: Role; label: string; help: string }[] = [
  { value: "viewer", label: "Viewer", help: "Sees employees, calls and analytics." },
  { value: "editor", label: "Editor", help: "Builds and tests employees, manages knowledge." },
  { value: "admin", label: "Admin", help: "Also manages members, numbers and integrations." },
  { value: "owner", label: "Owner", help: "Full control, including deleting the workspace." },
];

export function SettingsView() {
  const ws = useCurrentWorkspace();
  const isAdmin = atLeast(ws.role, "admin");
  return (
    <>
      <PageHeader title="Settings" description="Workspace details, members, calls, integrations and usage." />
      <Tabs defaultValue="general">
        <TabsList className="mb-6">
          <TabsTrigger value="general">General</TabsTrigger>
          <TabsTrigger value="members">Members</TabsTrigger>
          <TabsTrigger value="calls">Calls</TabsTrigger>
          <TabsTrigger value="phone">Phone</TabsTrigger>
          {isAdmin && <TabsTrigger value="webhooks">Webhooks</TabsTrigger>}
          <TabsTrigger value="usage">Usage</TabsTrigger>
          {isAdmin && <TabsTrigger value="activity">Activity</TabsTrigger>}
        </TabsList>
        <TabsContent value="general">
          <GeneralSettings />
        </TabsContent>
        <TabsContent value="members">
          <Members />
        </TabsContent>
        <TabsContent value="calls">
          <CallSettings />
        </TabsContent>
        <TabsContent value="phone">
          <PhoneSettings />
        </TabsContent>
        {isAdmin && (
          <TabsContent value="webhooks">
            <WebhookSettings />
          </TabsContent>
        )}
        <TabsContent value="usage">
          <UsageView />
        </TabsContent>
        {isAdmin && (
          <TabsContent value="activity">
            <Activity />
          </TabsContent>
        )}
      </Tabs>
    </>
  );
}

const generalSchema = z.object({
  name: z.string().trim().min(1, "Required").max(120),
  industry: z.string(),
  timezone: z.string(),
});

function GeneralSettings() {
  const ws = useCurrentWorkspace();
  const qc = useQueryClient();
  const canEdit = atLeast(ws.role, "admin");
  const uid = useId();
  // Rendered only after the workspace loads in the browser, so Intl is safe here.
  const [zones] = useState(allTimezones);
  const form = useForm({
    resolver: zodResolver(generalSchema),
    defaultValues: { name: ws.name, industry: ws.industry ?? "other", timezone: ws.timezone },
  });
  const save = useMutation({
    mutationFn: (body: z.infer<typeof generalSchema>) =>
      unwrap(api.PATCH("/api/w/{slug}", { params: { path: { slug: ws.slug } }, body })),
    onSuccess: (_data, body) => {
      form.reset(body);
      qc.invalidateQueries({ queryKey: keys.ws(ws.slug) });
      qc.invalidateQueries({ queryKey: keys.me });
      toast.success("Saved");
    },
    onError: toastError,
  });
  return (
    <Card className="max-w-2xl">
      <form onSubmit={form.handleSubmit((v) => save.mutate(v))}>
        <CardHeader>
          <CardTitle>Business</CardTitle>
          <CardDescription>Shared by every virtual employee in this workspace.</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4">
          <Field label="Business name" htmlFor={`${uid}-ws-name`} error={form.formState.errors.name?.message}>
            <Input id={`${uid}-ws-name`} disabled={!canEdit} {...form.register("name")} />
          </Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Industry" htmlFor={`${uid}-ws-industry`}>
              <NativeSelect id={`${uid}-ws-industry`} disabled={!canEdit} {...form.register("industry")}>
                {INDUSTRIES.map((i) => (
                  <option key={i.value} value={i.value}>
                    {i.label}
                  </option>
                ))}
              </NativeSelect>
            </Field>
            <Field label="Time zone" htmlFor={`${uid}-ws-tz`}>
              <NativeSelect id={`${uid}-ws-tz`} disabled={!canEdit} {...form.register("timezone")}>
                {zones.map((z) => (
                  <option key={z}>{z}</option>
                ))}
              </NativeSelect>
            </Field>
          </div>
          <p className="text-xs text-muted-foreground">
            Workspace URL: <code className="font-mono">/w/{ws.slug}</code>
          </p>
        </CardContent>
        {canEdit && (
          <CardFooter className="justify-end">
            <Button type="submit" disabled={save.isPending || !form.formState.isDirty}>
              {save.isPending && <Spinner />}
              Save changes
            </Button>
          </CardFooter>
        )}
      </form>
    </Card>
  );
}

function Members() {
  const ws = useCurrentWorkspace();
  const router = useRouter();
  const me = useMe();
  const qc = useQueryClient();
  const isAdmin = atLeast(ws.role, "admin");
  const [inviteOpen, setInviteOpen] = useState(false);
  const path = { params: { path: { slug: ws.slug } } };

  const members = useQuery({
    queryKey: keys.members(ws.slug),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/members", path)),
  });
  const invitations = useQuery({
    queryKey: keys.invitations(ws.slug),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/invitations", path)),
    enabled: isAdmin,
  });
  const changeRole = useMutation({
    mutationFn: ({ user_id, role }: { user_id: string; role: Role }) =>
      unwrap(
        api.PATCH("/api/w/{slug}/members/{user_id}", {
          params: { path: { slug: ws.slug, user_id } },
          body: { role },
        }),
      ),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.members(ws.slug) }),
    onError: toastError,
  });
  const remove = useMutation({
    mutationFn: (user_id: string) =>
      unwrap(api.DELETE("/api/w/{slug}/members/{user_id}", { params: { path: { slug: ws.slug, user_id } } })),
    onSuccess: (_d, user_id) => {
      if (user_id === me.data?.user.id) {
        qc.invalidateQueries({ queryKey: keys.me });
        return router.push("/");
      }
      qc.invalidateQueries({ queryKey: keys.members(ws.slug) });
    },
    onError: toastError,
  });
  const revoke = useMutation({
    mutationFn: (invitation_id: string) =>
      unwrap(
        api.DELETE("/api/w/{slug}/invitations/{invitation_id}", {
          params: { path: { slug: ws.slug, invitation_id } },
        }),
      ),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.invitations(ws.slug) }),
    onError: toastError,
  });

  const pending = invitations.data?.filter(
    (i) => !i.accepted_at && !i.revoked_at && new Date(i.expires_at) > new Date(),
  );
  const roleOptions = ROLES.filter((r) => r.value !== "owner" || ws.role === "owner");

  return (
    <div className="grid max-w-3xl gap-6">
      <Card>
        <CardHeader className="flex-row items-center justify-between">
          <div className="grid gap-1">
            <CardTitle>Members</CardTitle>
            <CardDescription>People who can access this workspace.</CardDescription>
          </div>
          {isAdmin && (
            <Button size="sm" onClick={() => setInviteOpen(true)}>
              <MailPlus /> Invite
            </Button>
          )}
        </CardHeader>
        <CardContent>
          <ul className="divide-y">
            {members.data?.map((m) => {
              const self = m.user_id === me.data?.user.id;
              const canManage = isAdmin && !self && (m.role !== "owner" || ws.role === "owner");
              return (
                <li key={m.user_id} className="flex items-center gap-3 py-3">
                  <span className="grid size-8 place-items-center rounded-full bg-secondary text-xs font-semibold">
                    {m.name.slice(0, 1).toUpperCase()}
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium">
                      {m.name} {self && <span className="text-muted-foreground">(you)</span>}
                    </p>
                    <p className="truncate text-xs text-muted-foreground">{m.email}</p>
                  </div>
                  {canManage ? (
                    <NativeSelect
                      aria-label={`Role for ${m.name}`}
                      className="w-28"
                      value={m.role}
                      onChange={(e) => changeRole.mutate({ user_id: m.user_id, role: e.target.value as Role })}
                    >
                      {roleOptions.map((r) => (
                        <option key={r.value} value={r.value}>
                          {r.label}
                        </option>
                      ))}
                    </NativeSelect>
                  ) : (
                    <Badge variant="outline" className="capitalize">
                      {m.role}
                    </Badge>
                  )}
                  {(canManage || self) && (
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={self ? "Leave workspace" : `Remove ${m.name}`}
                      onClick={() => {
                        if (confirm(self ? `Leave ${ws.name}?` : `Remove ${m.name} from ${ws.name}?`))
                          remove.mutate(m.user_id);
                      }}
                    >
                      <Trash2 />
                    </Button>
                  )}
                </li>
              );
            })}
          </ul>
        </CardContent>
      </Card>

      {isAdmin && !!pending?.length && (
        <Card>
          <CardHeader>
            <CardTitle>Pending invitations</CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="divide-y">
              {pending.map((i) => (
                <li key={i.id} className="flex items-center gap-3 py-3 text-sm">
                  <span className="flex-1 truncate">{i.email}</span>
                  <Badge variant="outline" className="capitalize">
                    {i.role}
                  </Badge>
                  <span className="text-xs text-muted-foreground">expires {formatDateTime(i.expires_at)}</span>
                  <Button variant="ghost" size="sm" onClick={() => revoke.mutate(i.id)}>
                    Revoke
                  </Button>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      )}

      <Card className="bg-muted/40">
        <CardContent className="grid gap-2 pt-5 text-sm sm:grid-cols-2">
          {ROLES.map((r) => (
            <p key={r.value}>
              <b>{r.label}:</b> <span className="text-muted-foreground">{r.help}</span>
            </p>
          ))}
        </CardContent>
      </Card>

      <InviteDialog open={inviteOpen} onOpenChange={setInviteOpen} roles={roleOptions} />
    </div>
  );
}

const inviteSchema = z.object({ email: z.email("Enter a valid email"), role: z.string() });

function InviteDialog({
  open,
  onOpenChange,
  roles,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  roles: typeof ROLES;
}) {
  const ws = useCurrentWorkspace();
  const qc = useQueryClient();
  const [link, setLink] = useState<string | null>(null);
  const uid = useId();
  const form = useForm({ resolver: zodResolver(inviteSchema), defaultValues: { email: "", role: "editor" } });
  const invite = useMutation({
    mutationFn: (v: z.infer<typeof inviteSchema>) =>
      unwrap(
        api.POST("/api/w/{slug}/invitations", {
          params: { path: { slug: ws.slug } },
          body: { email: v.email, role: v.role as Role },
        }),
      ),
    onSuccess: (inv) => {
      setLink(inv.accept_url);
      qc.invalidateQueries({ queryKey: keys.invitations(ws.slug) });
    },
    onError: toastError,
  });
  function close(o: boolean) {
    onOpenChange(o);
    if (!o) {
      setLink(null);
      form.reset();
    }
  }
  return (
    <Dialog
      open={open}
      onOpenChange={close}
      title="Invite a teammate"
      description="They'll get access once they accept with this email address."
    >
      {link ? (
        <div className="grid gap-3">
          <p className="text-sm">Share this link with them. It works once and expires in 7 days.</p>
          <div className="flex gap-2">
            <Input
              readOnly
              aria-label="Invitation link"
              value={link}
              className="font-mono text-xs"
              onFocus={(e) => e.target.select()}
            />
            <Button
              variant="outline"
              size="icon"
              aria-label="Copy link"
              onClick={() => navigator.clipboard.writeText(link).then(() => toast.success("Copied"))}
            >
              <Copy />
            </Button>
          </div>
          <Button onClick={() => close(false)}>Done</Button>
        </div>
      ) : (
        <form className="grid gap-4" onSubmit={form.handleSubmit((v) => invite.mutate(v))}>
          <Field label="Email" htmlFor={`${uid}-inv-email`} error={form.formState.errors.email?.message}>
            <Input id={`${uid}-inv-email`} type="email" {...form.register("email")} />
          </Field>
          <Field label="Role" htmlFor={`${uid}-inv-role`}>
            <NativeSelect id={`${uid}-inv-role`} {...form.register("role")}>
              {roles.map((r) => (
                <option key={r.value} value={r.value}>
                  {r.label}: {r.help}
                </option>
              ))}
            </NativeSelect>
          </Field>
          <Button type="submit" disabled={invite.isPending}>
            {invite.isPending && <Spinner />}
            Create invitation link
          </Button>
        </form>
      )}
    </Dialog>
  );
}

const ACTION_LABELS: Record<string, string> = {
  "workspace.created": "created the workspace",
  "workspace.updated": "updated workspace settings",
  "member.role_changed": "changed a member's role",
  "member.removed": "removed a member",
  "invitation.created": "invited",
  "invitation.revoked": "revoked an invitation",
  "invitation.accepted": "joined the workspace",
  "employee.created": "created employee",
  "employee.updated": "edited employee",
  "employee.published": "published employee",
  "employee.rolled_back": "rolled back employee",
  "employee.deleted": "deleted employee",
};

function Activity() {
  const ws = useCurrentWorkspace();
  const audit = useQuery({
    queryKey: keys.audit(ws.slug),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/audit", { params: { path: { slug: ws.slug } } })),
  });
  const members = useQuery({
    queryKey: keys.members(ws.slug),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/members", { params: { path: { slug: ws.slug } } })),
  });
  const name = (id?: string | null) => members.data?.find((m) => m.user_id === id)?.name ?? "Someone";
  return (
    <Card className="max-w-3xl">
      <CardHeader>
        <CardTitle>Activity</CardTitle>
        <CardDescription>Publishes, member and settings changes.</CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="divide-y text-sm">
          {audit.data?.map((a) => (
            <li key={a.id} className="flex gap-3 py-2.5">
              <span className="w-40 shrink-0 text-xs text-muted-foreground">
                {formatDateTime(a.at, ws.timezone)}
              </span>
              <span>
                <b>{name(a.actor_user_id)}</b> {ACTION_LABELS[a.action] ?? a.action}
                {typeof a.data.email === "string" && ` ${a.data.email}`}
                {typeof a.data.name === "string" && a.action.startsWith("employee") && ` ${a.data.name}`}
                {typeof a.data.version === "number" && ` (v${a.data.version})`}
              </span>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}
