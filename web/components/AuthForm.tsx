"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";
import { post } from "@/lib/api";
import { Wordmark } from "./brand";
import { Button, ErrorText, Field, inputClass } from "./ui";

export function AuthForm({ mode }: { mode: "sign-in" | "sign-up" }) {
  const [error, setError] = useState<unknown>();
  const [busy, setBusy] = useState(false);
  const signUp = mode === "sign-up";

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = Object.fromEntries(new FormData(event.currentTarget));
    setBusy(true);
    setError(undefined);
    try {
      await post(`/auth/${mode}`, {
        ...form,
        ...(signUp ? { timezone: Intl.DateTimeFormat().resolvedOptions().timeZone } : {}),
      });
      const next = new URLSearchParams(window.location.search).get("next");
      window.location.assign(next?.startsWith("/") ? next : "/dashboard");
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  }

  return (
    <main className="mx-auto flex min-h-dvh max-w-sm flex-col justify-center px-4 py-10">
      <Link href="/" className="mb-8 self-start"><Wordmark /></Link>
      <h1 className="text-[28px] font-semibold tracking-tight">{signUp ? "Create your account" : "Welcome back"}</h1>
      <p className="mt-1 text-muted">{signUp ? "Then add one person you trust." : "Sign in to your account."}</p>
      <form onSubmit={submit} className="mt-6 space-y-4">
        {signUp && (
          <Field label="Your name">
            <input name="display_name" required autoComplete="name" className={inputClass} />
          </Field>
        )}
        <Field label="Email">
          <input name="email" type="email" required autoComplete="email" className={inputClass} />
        </Field>
        <Field label="Password" hint={signUp ? "At least 8 characters." : undefined}>
          <input
            name="password"
            type="password"
            required
            minLength={signUp ? 8 : undefined}
            autoComplete={signUp ? "new-password" : "current-password"}
            className={inputClass}
          />
        </Field>
        <ErrorText error={error} />
        <Button type="submit" size="lg" disabled={busy} className="w-full">
          {signUp ? "Create account" : "Sign in"}
        </Button>
      </form>
      <p className="mt-5 text-muted">
        {signUp ? "Already have an account? " : "New here? "}
        <Link className="font-medium text-accent" href={signUp ? "/sign-in" : "/sign-up"}>
          {signUp ? "Sign in" : "Create an account"}
        </Link>
      </p>
      <p className="mt-10 text-center text-[13px] text-subtle">In immediate danger? <a href="tel:112" className="underline">Call 112</a>.</p>
    </main>
  );
}
