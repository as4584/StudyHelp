"use client";

import { useState } from "react";

import { Button, ErrorText, Field, inputCls, useAction } from "@/components/ui";
import { supabase } from "@/lib/supabase";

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
          const { error } = await supabase().auth.updateUser({ password });
          if (error) throw error;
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
