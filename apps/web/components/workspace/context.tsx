"use client";

import { createContext, useContext, type ReactNode } from "react";
import { Skeleton } from "@/components/ui/misc";
import type { MyWorkspace } from "@/lib/queries";

export const WorkspaceCtx = createContext<MyWorkspace | null>(null);

export function useCurrentWorkspace(): MyWorkspace {
  const ws = useContext(WorkspaceCtx);
  if (!ws) throw new Error("useCurrentWorkspace outside <WorkspaceReady>");
  return ws;
}

/** Renders its children once the workspace has loaded (skeleton until then).
 * Pages wrap themselves in this so the layout can always render {children},
 * which Next.js needs to validate instant navigation for every segment. */
export function WorkspaceReady({ children }: { children: ReactNode }) {
  const ws = useContext(WorkspaceCtx);
  if (!ws) {
    return (
      <div className="grid gap-4">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-40" />
      </div>
    );
  }
  return children;
}
