"use client";

import { Phone, Trash2 } from "lucide-react";
import { useId, useState } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/input";
import { Skeleton, Spinner, Switch } from "@/components/ui/misc";
import { useEmployees } from "@/lib/employees";
import { atLeast, toastError } from "@/lib/queries";
import { usePhoneNumbers, useTelephonyActions, useTrunk, type Trunk, type TrunkIn } from "@/lib/telephony";
import { formatDateTime } from "@/lib/utils";
import { useCurrentWorkspace } from "./context";

const selectCls = "h-9 w-full rounded-md border bg-background px-2 text-sm disabled:opacity-50";

export function formatNumber(digits: string) {
  if (digits.length === 11 && digits.startsWith("1"))
    return `+1 ${digits.slice(1, 4)} ${digits.slice(4, 7)} ${digits.slice(7)}`;
  return digits.length > 6 ? `+${digits}` : digits;
}

export function PhoneSettings() {
  const ws = useCurrentWorkspace();
  const isAdmin = atLeast(ws.role, "admin");
  return (
    <div className="grid gap-6">
      <Numbers canEdit={isAdmin} />
      {isAdmin && <TrunkSettings />}
    </div>
  );
}

// -- numbers --------------------------------------------------------------------------------
function Numbers({ canEdit }: { canEdit: boolean }) {
  const ws = useCurrentWorkspace();
  const id = useId();
  const numbers = usePhoneNumbers(ws.slug);
  const employees = useEmployees(ws.slug);
  const actions = useTelephonyActions(ws.slug);
  const [number, setNumber] = useState("");
  const [employee, setEmployee] = useState("");
  const name = (eid: string | null) => employees.data?.find((e) => e.id === eid)?.name;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Phone numbers</CardTitle>
        <CardDescription>
          Which employee answers each number. Extensions come with each employee; add your carrier’s numbers (DIDs) here
          and point them at your trunk below.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3">
        {!numbers.data ? (
          <Skeleton className="h-16" />
        ) : (
          <ul className="divide-y rounded-lg border">
            {numbers.data.length === 0 && <li className="p-3 text-sm text-muted-foreground">No numbers yet.</li>}
            {numbers.data.map((n) => (
              <li key={n.id} className="flex flex-wrap items-center gap-3 p-3 text-sm">
                <Phone className="size-4 text-muted-foreground" />
                <span className="font-mono tabular-nums">{formatNumber(n.number)}</span>
                <Badge variant="outline">{n.kind === "did" ? "Phone number" : "Extension"}</Badge>
                <div className="ml-auto flex min-w-48 items-center gap-2">
                  {n.kind === "did" && canEdit ? (
                    <>
                      <select
                        aria-label={`Employee answering ${formatNumber(n.number)}`}
                        className={selectCls}
                        value={n.employee_id ?? ""}
                        onChange={(e) =>
                          actions.assignNumber.mutate(
                            { id: n.id, employee_id: e.target.value || null },
                            { onError: toastError },
                          )
                        }
                      >
                        <option value="">Nobody (not in service)</option>
                        {employees.data?.map((e) => (
                          <option key={e.id} value={e.id}>
                            {e.name}
                          </option>
                        ))}
                      </select>
                      <Button
                        variant="ghost"
                        size="icon"
                        aria-label={`Remove ${formatNumber(n.number)}`}
                        onClick={() =>
                          actions.removeNumber.mutate(n.id, {
                            onError: toastError,
                          })
                        }
                      >
                        <Trash2 />
                      </Button>
                    </>
                  ) : (
                    <span className="text-muted-foreground">{name(n.employee_id) ?? "Not in service"}</span>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
        {canEdit && (
          <form
            className="grid gap-2 sm:grid-cols-[1fr_1fr_auto] sm:items-end"
            onSubmit={(e) => {
              e.preventDefault();
              actions.addNumber.mutate(
                { number, employee_id: employee || null },
                {
                  onSuccess: () => {
                    setNumber("");
                    toast.success("Number added");
                  },
                  onError: toastError,
                },
              );
            }}
          >
            <Field label="Number" htmlFor={`${id}-num`}>
              <Input
                id={`${id}-num`}
                placeholder="+1 555 010 0142"
                value={number}
                onChange={(e) => setNumber(e.target.value)}
              />
            </Field>
            <Field label="Answered by" htmlFor={`${id}-emp`}>
              <select
                id={`${id}-emp`}
                className={selectCls}
                value={employee}
                onChange={(e) => setEmployee(e.target.value)}
              >
                <option value="">Nobody yet</option>
                {employees.data?.map((e) => (
                  <option key={e.id} value={e.id}>
                    {e.name}
                  </option>
                ))}
              </select>
            </Field>
            <Button type="submit" disabled={number.replace(/\D/g, "").length < 7 || actions.addNumber.isPending}>
              {actions.addNumber.isPending && <Spinner />} Add number
            </Button>
          </form>
        )}
      </CardContent>
    </Card>
  );
}

// -- trunk ----------------------------------------------------------------------------------
function TrunkSettings() {
  const ws = useCurrentWorkspace();
  const q = useTrunk(ws.slug, true);
  if (q.isPending) return <Skeleton className="h-72" />;
  return <TrunkForm key={q.data ? "edit" : "new"} trunk={q.data ?? null} />;
}

function TrunkStatus({ t }: { t: Trunk }) {
  const ws = useCurrentWorkspace();
  if (t.apply_error) return <p className="text-sm text-destructive">{t.apply_error}</p>;
  if (!t.applied_at)
    return (
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <Spinner /> Applying to the phone system…
      </p>
    );
  return (
    <p className="text-sm text-muted-foreground">
      {t.active ? "Live" : "Off"} since {formatDateTime(t.applied_at, ws.timezone)} · endpoint{" "}
      <code className="text-xs">{t.endpoint}</code>
    </p>
  );
}

function TrunkForm({ trunk }: { trunk: Trunk | null }) {
  const ws = useCurrentWorkspace();
  const id = useId();
  const actions = useTelephonyActions(ws.slug);
  const [v, setV] = useState<TrunkIn>({
    host: trunk?.host ?? "",
    port: trunk?.port ?? 5060,
    transport: (trunk?.transport as TrunkIn["transport"]) ?? "udp",
    username: trunk?.username ?? "",
    password: "",
    register: trunk?.register ?? true,
    caller_id: trunk?.caller_id ?? "",
    active: trunk?.active ?? true,
  });
  const set = (patch: Partial<TrunkIn>) => setV((cur) => ({ ...cur, ...patch }));
  const ready = v.host && v.username && (trunk || v.password);
  return (
    <Card>
      <CardHeader>
        <CardTitle>SIP trunk</CardTitle>
        <CardDescription>
          Your carrier account, for calls to your numbers and for transfers to outside numbers. The password is
          encrypted and never shown again.
        </CardDescription>
      </CardHeader>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          actions.saveTrunk.mutate(
            {
              ...v,
              password: v.password || null,
              caller_id: v.caller_id || null,
            },
            {
              onSuccess: () => {
                set({ password: "" });
                toast.success("Trunk saved");
              },
              onError: toastError,
            },
          );
        }}
      >
        <CardContent className="grid gap-4">
          {trunk && <TrunkStatus t={trunk} />}
          <div className="grid gap-4 sm:grid-cols-[1fr_7rem_7rem]">
            <Field label="Host" htmlFor={`${id}-host`}>
              <Input
                id={`${id}-host`}
                placeholder="sip.carrier.com"
                value={v.host}
                onChange={(e) => set({ host: e.target.value })}
              />
            </Field>
            <Field label="Port" htmlFor={`${id}-port`}>
              <Input
                id={`${id}-port`}
                type="number"
                min={1}
                max={65535}
                value={v.port}
                onChange={(e) => set({ port: Number(e.target.value) || 5060 })}
              />
            </Field>
            <Field label="Transport" htmlFor={`${id}-tr`}>
              <select
                id={`${id}-tr`}
                className={selectCls}
                value={v.transport}
                onChange={(e) => set({ transport: e.target.value as TrunkIn["transport"] })}
              >
                <option value="udp">UDP</option>
                <option value="tcp">TCP</option>
              </select>
            </Field>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Username" htmlFor={`${id}-user`}>
              <Input
                id={`${id}-user`}
                autoComplete="off"
                value={v.username}
                onChange={(e) => set({ username: e.target.value })}
              />
            </Field>
            <Field
              label="Password"
              htmlFor={`${id}-pw`}
              hint={trunk ? "Leave empty to keep the current one." : undefined}
            >
              <Input
                id={`${id}-pw`}
                type="password"
                autoComplete="new-password"
                placeholder={trunk ? "••••••••" : ""}
                value={v.password ?? ""}
                onChange={(e) => set({ password: e.target.value })}
              />
            </Field>
            <Field
              label="Outbound caller ID"
              htmlFor={`${id}-cid`}
              hint="The number transfers show, if your carrier needs one."
            >
              <Input
                id={`${id}-cid`}
                placeholder="+1 555 010 0100"
                value={v.caller_id ?? ""}
                onChange={(e) => set({ caller_id: e.target.value })}
              />
            </Field>
          </div>
          <div className="flex flex-wrap gap-6 text-sm">
            <label className="flex items-center gap-2">
              <Switch
                aria-label="Register with the carrier"
                checked={v.register}
                onCheckedChange={(register) => set({ register })}
              />
              Register with the carrier
            </label>
            <label className="flex items-center gap-2">
              <Switch aria-label="Trunk on" checked={v.active} onCheckedChange={(active) => set({ active })} />
              On
            </label>
          </div>
        </CardContent>
        <CardFooter className="justify-end gap-2">
          {trunk && (
            <Button
              type="button"
              variant="ghost"
              className="text-destructive"
              onClick={() =>
                actions.deleteTrunk.mutate(undefined, {
                  onSuccess: () => toast.success("Trunk removed"),
                  onError: toastError,
                })
              }
            >
              Remove trunk
            </Button>
          )}
          <Button type="submit" disabled={!ready || actions.saveTrunk.isPending}>
            {actions.saveTrunk.isPending && <Spinner />} Save trunk
          </Button>
        </CardFooter>
      </form>
    </Card>
  );
}
