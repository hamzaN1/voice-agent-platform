"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useId } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/misc";
import { api, unwrap } from "@/lib/api/client";

const loginSchema = z.object({
  email: z.email("Enter a valid email"),
  password: z.string().min(1, "Enter your password"),
});
const signupSchema = loginSchema.extend({
  name: z.string().trim().min(1, "Enter your name").max(120),
  password: z.string().min(10, "Use at least 10 characters").max(200),
});
type Values = z.infer<typeof signupSchema>;

/** Only allow same-site relative redirects after login. */
export function safeNext(next: string | null): string {
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/";
}

export function AuthForm({ mode }: { mode: "login" | "signup" }) {
  const params = useSearchParams();
  const router = useRouter();
  const qc = useQueryClient();
  const uid = useId();
  const next = safeNext(params.get("next"));
  const form = useForm<Values>({
    resolver: zodResolver(mode === "signup" ? signupSchema : (loginSchema as typeof signupSchema)),
    defaultValues: { name: "", email: params.get("email") ?? "", password: "" },
  });
  const { errors, isSubmitting } = form.formState;

  async function onSubmit(v: Values) {
    try {
      if (mode === "signup") {
        await unwrap(api.POST("/api/auth/signup", { body: v }));
      } else {
        await unwrap(api.POST("/api/auth/login", { body: { email: v.email, password: v.password } }));
      }
      qc.clear(); // nothing cached while signed out may survive signing in
      router.replace(next);
    } catch (e) {
      form.setError("root", { message: e instanceof Error ? e.message : "Something went wrong" });
    }
  }

  const other = new URLSearchParams(params);
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">{mode === "signup" ? "Create your account" : "Welcome back"}</CardTitle>
        <CardDescription>
          {mode === "signup"
            ? "Set up AI staff that answer your phone in minutes."
            : "Sign in to manage your virtual employees."}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form className="grid gap-4" onSubmit={form.handleSubmit(onSubmit)} noValidate>
          {mode === "signup" && (
            <Field label="Your name" htmlFor={`${uid}-name`} error={errors.name?.message}>
              <Input id={`${uid}-name`} autoComplete="name" aria-invalid={!!errors.name} {...form.register("name")} />
            </Field>
          )}
          <Field label="Email" htmlFor={`${uid}-email`} error={errors.email?.message}>
            <Input id={`${uid}-email`} type="email" autoComplete="email" aria-invalid={!!errors.email} {...form.register("email")} />
          </Field>
          <Field
            label="Password"
            htmlFor={`${uid}-password`}
            error={errors.password?.message}
            hint={mode === "signup" ? "At least 10 characters." : undefined}
          >
            <Input
              id={`${uid}-password`}
              type="password"
              autoComplete={mode === "signup" ? "new-password" : "current-password"}
              aria-invalid={!!errors.password}
              {...form.register("password")}
            />
          </Field>
          {errors.root && (
            <p className="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive" role="alert">
              {errors.root.message}
            </p>
          )}
          <Button type="submit" disabled={isSubmitting}>
            {isSubmitting && <Spinner />}
            {mode === "signup" ? "Create account" : "Sign in"}
          </Button>
        </form>
        <p className="mt-4 text-center text-sm text-muted-foreground">
          {mode === "signup" ? "Already have an account? " : "New here? "}
          <Link
            className="font-medium text-primary hover:underline"
            href={`/${mode === "signup" ? "login" : "signup"}${other.size ? `?${other}` : ""}`}
          >
            {mode === "signup" ? "Sign in" : "Create an account"}
          </Link>
        </p>
      </CardContent>
    </Card>
  );
}
