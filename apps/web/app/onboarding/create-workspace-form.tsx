"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { use, useId, useState } from "react";
import { browser } from "react-dom";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, NativeSelect } from "@/components/ui/input";
import { Spinner } from "@/components/ui/misc";
import { api, unwrap } from "@/lib/api/client";
import { allTimezones, browserTimezone, INDUSTRIES } from "@/lib/constants";
import { keys, useMe } from "@/lib/queries";

const schema = z.object({
  name: z.string().trim().min(1, "Enter your business name").max(120),
  industry: z.string(),
  timezone: z.string(),
  website: z.string().trim().max(300),
});
type Values = z.infer<typeof schema>;

export function CreateWorkspaceForm() {
  const router = useRouter();
  const qc = useQueryClient();
  const me = useMe();
  const uid = useId();
  // Defaults come from the browser (its time zone), so skip prerendering.
  use(browser("Defaults to the browser's time zone."));
  const [zones] = useState(allTimezones);
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { name: "", industry: "dental", timezone: browserTimezone(), website: "" },
  });
  const { errors, isSubmitting } = form.formState;

  async function onSubmit(v: Values) {
    try {
      const { website, ...body } = v;
      const ws = await unwrap(api.POST("/api/workspaces", { body }));
      await qc.invalidateQueries({ queryKey: keys.me });
      if (website) {
        // Read the site and draft the profile; the business page shows progress.
        try {
          await unwrap(
            api.POST("/api/w/{slug}/knowledge/sources", {
              params: { path: { slug: ws.slug } },
              body: { kind: "website", url: website, draft_profile: true },
            }),
          );
          router.push(`/w/${ws.slug}/business`);
          return;
        } catch (e) {
          toast.error(`Couldn't read ${website}: ${e instanceof Error ? e.message : "unknown error"}`);
        }
      }
      router.push(`/w/${ws.slug}`);
    } catch (e) {
      form.setError("root", { message: e instanceof Error ? e.message : "Something went wrong" });
    }
  }

  const first = me.data && me.data.workspaces.length === 0;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">{first ? `Welcome, ${me.data?.user.name}` : "New workspace"}</CardTitle>
        <CardDescription>
          A workspace is one business. Your virtual employees, knowledge and calls live inside it.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form className="grid gap-4" onSubmit={form.handleSubmit(onSubmit)} noValidate>
          <Field label="Business name" htmlFor={`${uid}-name`} error={errors.name?.message}>
            <Input id={`${uid}-name`} placeholder="Maple Grove Dental" aria-invalid={!!errors.name} {...form.register("name")} />
          </Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Industry" htmlFor={`${uid}-industry`}>
              <NativeSelect id={`${uid}-industry`} {...form.register("industry")}>
                {INDUSTRIES.map((i) => (
                  <option key={i.value} value={i.value}>
                    {i.label}
                  </option>
                ))}
              </NativeSelect>
            </Field>
            <Field label="Time zone" htmlFor={`${uid}-timezone`} hint="Used for opening hours and bookings.">
              <NativeSelect id={`${uid}-timezone`} {...form.register("timezone")}>
                {zones.map((z) => (
                  <option key={z} value={z}>
                    {z}
                  </option>
                ))}
              </NativeSelect>
            </Field>
          </div>
          <Field
            label="Website (optional)"
            htmlFor={`${uid}-website`}
            hint="We'll read it and draft your hours, services and FAQs for you to review."
          >
            <Input id={`${uid}-website`} placeholder="www.example.com" {...form.register("website")} />
          </Field>
          {errors.root && (
            <p className="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive" role="alert">
              {errors.root.message}
            </p>
          )}
          <div className="flex justify-end gap-2">
            {!first && (
              <Button type="button" variant="ghost" onClick={() => router.back()}>
                Cancel
              </Button>
            )}
            <Button type="submit" disabled={isSubmitting}>
              {isSubmitting && <Spinner />}
              Create workspace
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
