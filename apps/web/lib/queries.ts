"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { api, unwrap, type Schemas } from "@/lib/api/client";

export type Me = Schemas["MeOut"];
export type MyWorkspace = Schemas["MyWorkspaceOut"];
export type Role = Schemas["Role"];

export const keys = {
  me: ["me"] as const,
  ws: (slug: string) => ["ws", slug] as const,
  members: (slug: string) => ["ws", slug, "members"] as const,
  invitations: (slug: string) => ["ws", slug, "invitations"] as const,
  audit: (slug: string) => ["ws", slug, "audit"] as const,
};

const RANK: Record<Role, number> = { viewer: 0, editor: 1, admin: 2, owner: 3 };
export const atLeast = (role: Role | undefined, min: Role) => !!role && RANK[role] >= RANK[min];

export function useMe() {
  return useQuery({ queryKey: keys.me, queryFn: () => unwrap(api.GET("/api/auth/me")) });
}

export function useWorkspace(slug: string) {
  return useQuery({
    queryKey: keys.ws(slug),
    queryFn: () => unwrap(api.GET("/api/w/{slug}", { params: { path: { slug } } })),
  });
}

export function useLogout() {
  const qc = useQueryClient();
  const router = useRouter();
  return useMutation({
    mutationFn: () => unwrap(api.POST("/api/auth/logout")),
    onSuccess: () => {
      qc.clear();
      router.replace("/login");
    },
  });
}

export function toastError(err: unknown) {
  toast.error(err instanceof Error ? err.message : "Something went wrong");
}
