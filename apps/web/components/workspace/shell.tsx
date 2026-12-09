"use client";

import { BookOpen, Building2, Check, ChevronsUpDown, Home, Inbox, LogOut, MessagesSquare, Plus, Settings, Users } from "lucide-react";
import Link from "next/link";
import { useParams, usePathname, useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";
import { rememberWorkspace } from "@/app/home-redirect";
import { Logo } from "@/components/logo";
import { Button } from "@/components/ui/button";
import {
  EmptyState,
  Menu,
  MenuContent,
  MenuItem,
  MenuLabel,
  MenuSeparator,
  MenuTrigger,
} from "@/components/ui/misc";
import { ApiError } from "@/lib/api/client";
import { useLogout, useMe, useWorkspace } from "@/lib/queries";
import { cn } from "@/lib/utils";
import { WorkspaceCtx } from "./context";

const NAV = [
  { href: "", label: "Overview", icon: Home },
  { href: "/employees", label: "Employees", icon: Users },
  { href: "/conversations", label: "Conversations", icon: MessagesSquare },
  { href: "/inbox", label: "Inbox", icon: Inbox },
  { href: "/business", label: "Business profile", icon: Building2 },
  { href: "/knowledge", label: "Knowledge", icon: BookOpen },
  { href: "/settings", label: "Settings", icon: Settings },
];

export function WorkspaceShell({ children }: { children: ReactNode }) {
  const { slug } = useParams<{ slug: string }>();
  const pathname = usePathname();
  const router = useRouter();
  const me = useMe();
  const ws = useWorkspace(slug);
  const logout = useLogout();

  useEffect(() => {
    if (ws.data) rememberWorkspace(ws.data.slug);
  }, [ws.data]);

  if (ws.error instanceof ApiError && ws.error.status === 404) {
    return (
      <main className="grid flex-1 place-items-center p-6">
        <EmptyState
          title="Workspace not found"
          action={<Button onClick={() => router.push("/")}>Go to my workspaces</Button>}
        >
          It doesn&apos;t exist or you&apos;re not a member.
        </EmptyState>
      </main>
    );
  }

  const base = `/w/${slug}`;
  return (
    <div className="flex min-h-screen flex-1">
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col border-r bg-sidebar md:flex">
        <div className="px-4 pb-2 pt-4">
          <Link href={base}>
            <Logo />
          </Link>
        </div>
        <div className="px-3 py-2">
          <Menu>
            <MenuTrigger asChild>
              <button className="flex w-full items-center gap-2 rounded-lg border bg-card px-3 py-2 text-left text-sm hover:bg-accent">
                <span className="grid size-6 place-items-center rounded-md bg-secondary text-xs font-semibold text-secondary-foreground">
                  {ws.data?.name.slice(0, 1).toUpperCase() ?? "·"}
                </span>
                <span className="flex-1 truncate font-medium">{ws.data?.name ?? "…"}</span>
                <ChevronsUpDown className="size-4 text-muted-foreground" />
              </button>
            </MenuTrigger>
            <MenuContent align="start" className="w-56">
              <MenuLabel>Workspaces</MenuLabel>
              {me.data?.workspaces.map((w) => (
                <MenuItem key={w.id} onSelect={() => router.push(`/w/${w.slug}`)}>
                  <span className="flex-1 truncate">{w.name}</span>
                  {w.slug === slug && <Check className="text-primary" />}
                </MenuItem>
              ))}
              <MenuSeparator />
              <MenuItem onSelect={() => router.push("/onboarding")}>
                <Plus /> New workspace
              </MenuItem>
            </MenuContent>
          </Menu>
        </div>
        <nav className="grid gap-0.5 px-3 py-2">
          {NAV.map((item) => {
            const href = base + item.href;
            const active = item.href ? pathname.startsWith(href) : pathname === base;
            return (
              <Link
                key={item.label}
                href={href}
                className={cn(
                  "flex items-center gap-2.5 rounded-md px-2.5 py-1.5 text-sm text-muted-foreground hover:bg-accent hover:text-foreground",
                  active && "bg-accent font-medium text-foreground",
                )}
              >
                <item.icon className="size-4" />
                {item.label}
              </Link>
            );
          })}
        </nav>
        <div className="mt-auto border-t p-3">
          <Menu>
            <MenuTrigger asChild>
              <button className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-accent">
                <span className="grid size-7 place-items-center rounded-full bg-primary/15 text-xs font-semibold text-primary">
                  {me.data?.user.name.slice(0, 1).toUpperCase()}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">{me.data?.user.name}</span>
                  <span className="block truncate text-xs text-muted-foreground">{me.data?.user.email}</span>
                </span>
              </button>
            </MenuTrigger>
            <MenuContent align="end" side="top">
              <MenuItem onSelect={() => logout.mutate()}>
                <LogOut /> Sign out
              </MenuItem>
            </MenuContent>
          </Menu>
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-3 border-b px-4 py-3 md:hidden">
          <Logo compact />
          <span className="truncate font-medium">{ws.data?.name}</span>
          <nav className="ml-auto flex gap-1">
            {NAV.map((item) => (
              <Button key={item.label} variant="ghost" size="icon" asChild>
                <Link href={base + item.href} aria-label={item.label}>
                  <item.icon />
                </Link>
              </Button>
            ))}
          </nav>
        </header>
        <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 md:px-8 md:py-8">
          <WorkspaceCtx value={ws.data ?? null}>{children}</WorkspaceCtx>
        </main>
      </div>
    </div>
  );
}

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
      <div className="grid gap-1">
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {description && <p className="text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  );
}
