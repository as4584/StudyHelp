"use client";

import Link from "next/link";
import { useState } from "react";

import { AuthFrame } from "@/components/auth-frame";
import { BotCheck, useBotCheck } from "@/components/bot-check";
import { Button, ErrorText, Field, inputCls, useAction } from "@/components/ui";
import { supabase } from "@/lib/supabase";

/** Sends a password-reset link. Always shows the same message so it can't reveal who has an account. */
export default function ForgotPasswordPage() {
  const { pending, error, run } = useAction();
  const bot = useBotCheck();
  const [sent, setSent] = useState(false);
  return (
    <AuthFrame
      title="Reset your password"
      lede="We'll email you a link to choose a new one."
      footer={
        <Link className="tap font-semibold text-tutor underline-offset-4 hover:underline" href="/login">
          Back to sign in
        </Link>
      }
    >
      {sent ? (
        <p role="status" data-testid="reset-sent">
          If an account uses that email, a reset link is on its way. It works once and expires in an hour. Check your
          spam folder too.
        </p>
      ) : (
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            const email = String(new FormData(e.currentTarget).get("email") ?? "").trim();
            void run(async () => {
              const { error } = await supabase().auth.resetPasswordForEmail(email, {
                redirectTo: `${window.location.origin}/reset-password`,
                captchaToken: await bot.take(),
              });
              if (error && error.status !== 400 && error.status !== 404) throw error;
              setSent(true);
            });
          }}
        >
          <Field label="Email">
            <input className={inputCls} type="email" autoComplete="email" name="email" required />
          </Field>
          <BotCheck key={bot.key} action="reset" onToken={bot.onToken} />
          <ErrorText error={error} />
          <Button type="submit" disabled={pending} loading={pending} className="w-full">
            {pending ? "Sending…" : "Email me a reset link"}
          </Button>
        </form>
      )}
    </AuthFrame>
  );
}
