"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, unwrap, type Schemas } from "@/lib/api/client";
import { ekeys } from "@/lib/employees";

export type Source = Schemas["SourceOut"];
export type Hit = Schemas["HitOut"];
export type ProfileDraft = Schemas["DraftOut"];

export const kkeys = {
  sources: (slug: string) => ["ws", slug, "knowledge", "sources"] as const,
  documents: (slug: string, id: string) => ["ws", slug, "knowledge", "sources", id, "documents"] as const,
  draft: (slug: string) => ["ws", slug, "profile", "draft"] as const,
};

const busy = (s: { status: string }) => s.status === "pending" || s.status === "syncing";

export function useSources(slug: string) {
  return useQuery({
    queryKey: kkeys.sources(slug),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/knowledge/sources", { params: { path: { slug } } })),
    // Poll while anything is syncing.
    refetchInterval: (q) => (q.state.data?.some(busy) ? 2000 : false),
  });
}

export function useDocuments(slug: string, id: string | null) {
  return useQuery({
    queryKey: kkeys.documents(slug, id ?? ""),
    queryFn: () =>
      unwrap(
        api.GET("/api/w/{slug}/knowledge/sources/{source_id}/documents", {
          params: { path: { slug, source_id: id ?? "" } },
        }),
      ),
    enabled: !!id,
  });
}

export function useProfileDraft(slug: string) {
  return useQuery({
    queryKey: kkeys.draft(slug),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/profile/draft", { params: { path: { slug } } })),
    refetchInterval: (q) => (q.state.data?.status === "pending" ? 2000 : false),
  });
}

export function useKnowledgeActions(slug: string) {
  const qc = useQueryClient();
  const refresh = () => {
    qc.invalidateQueries({ queryKey: kkeys.sources(slug) });
    qc.invalidateQueries({ queryKey: kkeys.draft(slug) });
  };
  const path = { params: { path: { slug } } };
  return {
    addWebsite: useMutation({
      mutationFn: (v: { url: string; draft_profile: boolean }) =>
        unwrap(api.POST("/api/w/{slug}/knowledge/sources", { ...path, body: { kind: "website", ...v } })),
      onSuccess: refresh,
    }),
    addText: useMutation({
      mutationFn: (v: { name: string; text: string }) =>
        unwrap(api.POST("/api/w/{slug}/knowledge/sources", { ...path, body: { kind: "text", draft_profile: false, ...v } })),
      onSuccess: refresh,
    }),
    upload: useMutation({
      mutationFn: async (file: File) => {
        const form = new FormData();
        form.append("file", file);
        const res = await fetch(`/api/w/${slug}/knowledge/files`, {
          method: "POST",
          body: form,
          headers: { "X-Requested-With": "vap" },
          credentials: "same-origin",
        });
        const body = await res.json().catch(() => ({}));
        if (!res.ok) throw new ApiError(res.status, typeof body.detail === "string" ? body.detail : "Upload failed");
        return body as Source;
      },
      onSuccess: refresh,
    }),
    resync: useMutation({
      mutationFn: (id: string) =>
        unwrap(
          api.POST("/api/w/{slug}/knowledge/sources/{source_id}/sync", {
            params: { path: { slug, source_id: id } },
          }),
        ),
      onSuccess: refresh,
    }),
    remove: useMutation({
      mutationFn: (id: string) =>
        unwrap(
          api.DELETE("/api/w/{slug}/knowledge/sources/{source_id}", { params: { path: { slug, source_id: id } } }),
        ),
      onSuccess: refresh,
    }),
    search: useMutation({
      mutationFn: (query: string) =>
        unwrap(api.POST("/api/w/{slug}/knowledge/search", { ...path, body: { query, k: 5 } })),
    }),
    redraft: useMutation({
      mutationFn: (source_id: string) =>
        unwrap(api.POST("/api/w/{slug}/profile/drafts", { ...path, body: { source_id } })),
      onSuccess: refresh,
    }),
    applyDraft: useMutation({
      mutationFn: (v: { id: string; sections: Schemas["ApplyIn"]["sections"] }) =>
        unwrap(
          api.POST("/api/w/{slug}/profile/drafts/{draft_id}/apply", {
            params: { path: { slug, draft_id: v.id } },
            body: { sections: v.sections },
          }),
        ),
      onSuccess: () => {
        refresh();
        qc.invalidateQueries({ queryKey: ekeys.profile(slug) });
        qc.invalidateQueries({ queryKey: ekeys.employees(slug) });
      },
    }),
    dismissDraft: useMutation({
      mutationFn: (id: string) =>
        unwrap(
          api.POST("/api/w/{slug}/profile/drafts/{draft_id}/dismiss", { params: { path: { slug, draft_id: id } } }),
        ),
      onSuccess: refresh,
    }),
  };
}
