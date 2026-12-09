"use client";

import { PageHeader } from "./shell";
import { useCurrentWorkspace } from "./context";

export function Overview() {
  const ws = useCurrentWorkspace();
  return <PageHeader title={ws.name} description="Overview" />;
}
