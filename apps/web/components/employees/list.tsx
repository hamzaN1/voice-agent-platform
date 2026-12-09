"use client";

import { Phone, Plus, Users } from "lucide-react";
import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState, Skeleton } from "@/components/ui/misc";
import { useCurrentWorkspace } from "@/components/workspace/context";
import { PageHeader } from "@/components/workspace/shell";
import { STATUS_LABEL, STATUS_VARIANT, useEmployees, useRoles } from "@/lib/employees";
import { atLeast } from "@/lib/queries";

export function EmployeesView() {
  const ws = useCurrentWorkspace();
  const employees = useEmployees(ws.slug);
  const roles = useRoles();
  const canEdit = atLeast(ws.role, "editor");
  const roleName = (key: string) => roles.data?.find((r) => r.key === key)?.name ?? key;
  const newButton = canEdit && (
    <Button asChild>
      <Link href={`/w/${ws.slug}/employees/new`}>
        <Plus /> New employee
      </Link>
    </Button>
  );

  return (
    <>
      <PageHeader
        title="Employees"
        description="Virtual employees answer your calls, each with its own role, skills and number."
        actions={newButton}
      />
      {employees.isPending ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-32" />
          ))}
        </div>
      ) : employees.data?.length ? (
        <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {employees.data.map((e) => (
            <li key={e.id}>
              <Link href={`/w/${ws.slug}/employees/${e.id}`} className="block h-full">
                <Card className="grid h-full gap-3 p-5 transition-colors hover:border-primary/50 hover:bg-accent/30">
                  <div className="flex items-start gap-3">
                    <span className="grid size-10 shrink-0 place-items-center rounded-full bg-primary/15 font-semibold text-primary">
                      {e.name.slice(0, 1).toUpperCase()}
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="truncate font-semibold">{e.name}</div>
                      <div className="truncate text-sm text-muted-foreground">{roleName(e.role)}</div>
                    </div>
                    <Badge variant={STATUS_VARIANT[e.status]}>{STATUS_LABEL[e.status]}</Badge>
                  </div>
                  <div className="mt-auto flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
                    {e.extension && (
                      <span className="inline-flex items-center gap-1">
                        <Phone className="size-3.5" /> Ext {e.extension}
                      </span>
                    )}
                    <span>{e.published_version ? `Version ${e.published_version}` : "Never published"}</span>
                    {e.published_version && e.has_unpublished_changes && (
                      <span className="inline-flex items-center gap-1.5 text-foreground">
                        <span className="size-1.5 rounded-full bg-warning" /> Unpublished changes
                      </span>
                    )}
                  </div>
                </Card>
              </Link>
            </li>
          ))}
        </ul>
      ) : (
        <EmptyState icon={<Users />} title="No employees yet" action={newButton}>
          Start from a role like Receptionist or Appointment Setter. You can test it in the browser
          before it takes a single real call.
        </EmptyState>
      )}
    </>
  );
}
