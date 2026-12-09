"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton, Spinner } from "@/components/ui/misc";
import { api, ApiError, unwrap } from "@/lib/api/client";
import { keys } from "@/lib/queries";

export function AcceptInvite() {
  const { token } = useParams<{ token: string }>();
  const router = useRouter();
  const qc = useQueryClient();
  const preview = useQuery({
    queryKey: ["invitation", token],
    queryFn: () => unwrap(api.GET("/api/invitations/{token}", { params: { path: { token } } })),
  });
  // Is someone signed in? (401 is expected when not; don't redirect from here.)
  const me = useQuery({
    queryKey: ["me-optional"],
    queryFn: async () => {
      const { data, response } = await api.GET("/api/auth/me");
      return response.ok ? data! : null;
    },
  });
  const accept = useMutation({
    mutationFn: () => unwrap(api.POST("/api/invitations/{token}/accept", { params: { path: { token } } })),
    onSuccess: async (ws) => {
      await qc.invalidateQueries({ queryKey: keys.me });
      router.push(`/w/${ws.slug}`);
    },
  });

  if (preview.isPending || me.isPending) return <Skeleton className="h-48" />;
  if (preview.isError || preview.data.expired) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Invitation not available</CardTitle>
          <CardDescription>
            This invitation has expired, was revoked or was already used. Ask the workspace admin for a new one.
          </CardDescription>
        </CardHeader>
      </Card>
    );
  }
  const inv = preview.data;
  const here = `/invite/${token}`;
  const qs = new URLSearchParams({ next: here, email: inv.email });
  const wrongUser = me.data && me.data.user.email.toLowerCase() !== inv.email.toLowerCase();
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">Join {inv.workspace_name}</CardTitle>
        <CardDescription>
          You&apos;ve been invited as <b>{inv.role}</b> ({inv.email}).
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3">
        {!me.data ? (
          <>
            <Button asChild>
              <Link href={`/signup?${qs}`}>Create an account to join</Link>
            </Button>
            <Button asChild variant="outline">
              <Link href={`/login?${qs}`}>I already have an account</Link>
            </Button>
          </>
        ) : wrongUser ? (
          <p className="text-sm text-muted-foreground">
            You&apos;re signed in as {me.data.user.email}. Sign in as {inv.email} to accept.
          </p>
        ) : (
          <Button onClick={() => accept.mutate()} disabled={accept.isPending}>
            {accept.isPending && <Spinner />}
            Accept invitation
          </Button>
        )}
        {accept.error && (
          <p className="text-sm text-destructive">
            {accept.error instanceof ApiError ? accept.error.message : "Could not accept"}
          </p>
        )}
      </CardContent>
    </Card>
  );
}
