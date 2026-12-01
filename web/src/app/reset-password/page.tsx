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
      // A link made without the browser's own sign-in handshake (for example one sent for you by
      // support) carries the session in the #fragment instead of ?code=.
      const frag = new URLSearchParams(window.location.hash.replace(/^#/, ""));
      const at = frag.get("access_token");
      const rt = frag.get("refresh_token");
      if (at && rt)
        await supabase()
          .auth.setSession({ access_token: at, refresh_token: rt })
          .catch(() => undefined);
      if (at || frag.get("error_code") || code)
        window.history.replaceState(window.history.state, "", window.location.pathname);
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
          This link has expired, was already used, or was opened somewhere other than where you asked for it (a
          different browser or phone). Links work once. Ask for a new one and open it in the same browser.{" "}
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
