"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, unwrap, type Schemas } from "@/lib/api/client";

export type Trunk = Schemas["TrunkOut"];
export type TrunkIn = Schemas["TrunkIn"];
export type PhoneNumber = Schemas["NumberOut"];

const tkeys = {
  trunk: (slug: string) => ["ws", slug, "sip-trunk"] as const,
  numbers: (slug: string) => ["ws", slug, "phone-numbers"] as const,
};
const p = (slug: string) => ({ params: { path: { slug } } });

export function useTrunk(slug: string, enabled: boolean) {
  return useQuery({
    queryKey: tkeys.trunk(slug),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/sip-trunk", p(slug))),
    enabled,
    // Applying to Asterisk happens in the background; poll briefly until it lands.
    refetchInterval: (q) => (q.state.data && !q.state.data.applied_at && !q.state.data.apply_error ? 2000 : false),
  });
}

export function usePhoneNumbers(slug: string) {
  return useQuery({
    queryKey: tkeys.numbers(slug),
    queryFn: () => unwrap(api.GET("/api/w/{slug}/phone-numbers", p(slug))),
  });
}

export function useTelephonyActions(slug: string) {
  const qc = useQueryClient();
  const inv = (key: readonly unknown[]) => () => qc.invalidateQueries({ queryKey: key });
  return {
    saveTrunk: useMutation({
      mutationFn: (body: TrunkIn) => unwrap(api.PUT("/api/w/{slug}/sip-trunk", { ...p(slug), body })),
      onSuccess: (t) => qc.setQueryData(tkeys.trunk(slug), t),
    }),
    deleteTrunk: useMutation({
      mutationFn: () => unwrap(api.DELETE("/api/w/{slug}/sip-trunk", p(slug))),
      onSuccess: () => qc.setQueryData(tkeys.trunk(slug), null),
    }),
    addNumber: useMutation({
      mutationFn: (body: Schemas["NumberIn"]) => unwrap(api.POST("/api/w/{slug}/phone-numbers", { ...p(slug), body })),
      onSuccess: inv(tkeys.numbers(slug)),
    }),
    assignNumber: useMutation({
      mutationFn: (v: { id: string; employee_id: string | null }) =>
        unwrap(
          api.PATCH("/api/w/{slug}/phone-numbers/{number_id}", {
            params: { path: { slug, number_id: v.id } },
            body: { employee_id: v.employee_id },
          }),
        ),
      onSuccess: inv(tkeys.numbers(slug)),
    }),
    removeNumber: useMutation({
      mutationFn: (id: string) =>
        unwrap(
          api.DELETE("/api/w/{slug}/phone-numbers/{number_id}", {
            params: { path: { slug, number_id: id } },
          }),
        ),
      onSuccess: inv(tkeys.numbers(slug)),
    }),
  };
}
