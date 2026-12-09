"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { Spinner } from "@/components/ui/misc";
import { useMe } from "@/lib/queries";

const LAST_WS = "vap:last-workspace";

export function rememberWorkspace(slug: string) {
  try {
    localStorage.setItem(LAST_WS, slug);
  } catch {}
}

/** Signed-in entry point: last-used workspace, else the first, else onboarding. */
export function HomeRedirect() {
  const router = useRouter();
  const me = useMe();
  useEffect(() => {
    if (!me.data) return;
    const slugs = me.data.workspaces.map((w) => w.slug);
    if (!slugs.length) return router.replace("/onboarding");
    let last: string | null = null;
    try {
      last = localStorage.getItem(LAST_WS);
    } catch {}
    router.replace(`/w/${last && slugs.includes(last) ? last : slugs[0]}`);
  }, [me.data, router]);
  return (
    <div className="grid flex-1 place-items-center">
      <Spinner className="text-muted-foreground" />
    </div>
  );
}
