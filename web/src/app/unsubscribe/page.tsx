"use client";

import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { Button, ErrorText, LinkButton, PageHeader } from "@/components/ui";
import { api, type Schemas } from "@/lib/api";

type Done = Schemas["UnsubscribeOut"];

/**
 * The link at the bottom of every email. It asks before turning anything off, so a mail
 * scanner opening the link can't unsubscribe someone by accident. No sign-in needed.
 */
function Unsubscribe() {
  const token = useSearchParams().get("token") ?? "";
  const [done, setDone] = useState<Done | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function confirm() {
    setError(null);
    try {
      setDone(await api<Done>("/notifications/unsubscribe", { body: { token } }));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong. Please try again.");
    }
  }

  if (done) {
    return (
      <div className="max-w-[36rem] pt-10">
        <PageHeader
          title="You're unsubscribed."
          lede={
            done.kind === "all"
              ? "We won't send you any more of these emails."
              : "We won't send you this kind of email any more. You can turn it back on anytime."
          }
        />
        <LinkButton href="/settings/notifications" variant="secondary">
          Choose which emails you get
        </LinkButton>
      </div>
    );
  }
  return (
    <div className="max-w-[36rem] pt-10">
      <PageHeader title="Stop these emails?" lede="Turn off this kind of email from StudyHelp." />
      {token ? (
        <Button onClick={confirm}>Unsubscribe</Button>
      ) : (
        <p className="text-[15px] text-ink-2">This link is missing its code. Sign in to change your emails.</p>
      )}
      <ErrorText error={error} />
    </div>
  );
}

export default function UnsubscribePage() {
  return (
    <Suspense>
      <Unsubscribe />
    </Suspense>
  );
}
