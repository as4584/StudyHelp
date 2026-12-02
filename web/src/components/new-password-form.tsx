"use client";

import { useState } from "react";

import { Button, ErrorText, Field, inputCls, useAction } from "@/components/ui";
import { supabase } from "@/lib/supabase";

/** How long to wait for the sign-in service before telling the person what we know (and don't). */
export const PASSWORD_SAVE_TIMEOUT_MS = 20_000;

/** Plain-language reason for a refused or unanswered password change (never the raw service text). */
export function passwordErrorMessage(error: unknown): string {
  const e = error as { code?: string; status?: number; message?: string } | null;
  switch (e?.code) {
    case "same_password":
      return "That is already your current password. If you just tried to change it, the change went through.";
    case "weak_password":
      return "That password is too easy to guess or has appeared in a data breach. Choose a longer, less common one.";
    case "reauthentication_needed":
    case "session_expired":
    case "session_not_found":
      return "For your security, please sign in again, then change your password.";
    case "over_request_rate_limit":
      return "Too many tries. Wait a few minutes and try again.";
    case "save_timeout":
      return "We didn't get an answer in time, so we can't tell if your password changed. Check your connection, reload, and try again. If it says that is already your current password, the change went through.";
  }
  if (e?.status === 422) return "That password was refused. Try a longer, less common one.";
  return e?.message || "Your password could not be changed. Try again.";
}

/** Rejects (code "save_timeout") if the promise has not settled in time. The request itself is not cancelled. */
function withTimeout<T>(p: PromiseLike<T>, ms: number): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const t = setTimeout(() => reject({ code: "save_timeout" }), ms);
    p.then(
      (v) => (clearTimeout(t), resolve(v)),
      (e) => (clearTimeout(t), reject(e)),
    );
  });
}

/** Sets a new password for the signed-in session (a normal sign-in or a reset link). */
export function NewPasswordForm({ onDone }: { onDone: () => void }) {
  const { pending, error, run } = useAction();
  const [mismatch, setMismatch] = useState(false);
  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        const password = String(form.get("password") ?? "");
        const confirm = String(form.get("confirm") ?? "");
        setMismatch(password !== confirm);
        if (password !== confirm) return;
        void run(async () => {
          try {
            const { error } = await withTimeout(supabase().auth.updateUser({ password }), PASSWORD_SAVE_TIMEOUT_MS);
            if (error) throw error;
          } catch (e) {
            throw new Error(passwordErrorMessage(e));
          }
          onDone();
        });
      }}
    >
      <Field label="New password" hint="At least 8 characters.">
        <input
          className={inputCls}
          type="password"
          autoComplete="new-password"
          minLength={8}
          name="password"
          required
        />
      </Field>
      <Field label="Type it again">
        <input className={inputCls} type="password" autoComplete="new-password" minLength={8} name="confirm" required />
      </Field>
      {mismatch && <ErrorText error="The two passwords don't match." />}
      <ErrorText error={error} />
      <Button type="submit" disabled={pending} loading={pending} className="w-full">
        {pending ? "Saving…" : "Save new password"}
      </Button>
    </form>
  );
}
