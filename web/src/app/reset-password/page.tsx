"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { AuthFrame } from "@/components/auth-frame";
import { NewPasswordForm } from "@/components/new-password-form";
import { supabase } from "@/lib/supabase";

/** Landing page for the emailed reset link, and "change password" for anyone signed in. */
export default function ResetPasswordPage() {
  const router = useRouter();
  const [state, setState] = useState<"checking" | "ready" | "expired" | "done">("checking");

  useEffect(() => {
    let alive = true;
    void (async () => {
      const code = new URLSearchParams(window.location.search).get("code");
      if (code)
        await supabase()
          .auth.exchangeCodeForSession(code)
          .catch(() => undefined);
      const { data } = await supabase().auth.getSession();
      if (alive) setState(data.session ? "ready" : "expired");
    })();
    return () => {
      alive = false;
    };
  }, []);

  return (
    <AuthFrame title="Choose a new password" lede="Use one you don't use anywhere else.">
      {state === "checking" && <p role="status">Checking your link…</p>}
      {state === "expired" && (
        <p role="alert" data-testid="reset-expired">
          This link has expired or was already used.{" "}
          <Link className="font-semibold text-tutor underline" href="/forgot-password">
            Send a new one
          </Link>
          .
        </p>
      )}
      {state === "ready" && <NewPasswordForm onDone={() => setState("done")} />}
      {state === "done" && (
        <p role="status" data-testid="reset-done">
          Your password is changed.{" "}
          <button
            className="font-semibold text-tutor underline"
            type="button"
            onClick={() => router.push("/dashboard")}
          >
            Continue
          </button>
        </p>
      )}
    </AuthFrame>
  );
}
