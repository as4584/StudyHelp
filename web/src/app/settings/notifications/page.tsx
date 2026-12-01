"use client";

import { useCallback, useEffect, useState } from "react";

import { useRequireRole } from "@/components/auth";
import { useToast } from "@/components/toast";
import { EmptyState, LoadError, PageHeader, Sheet, Skeleton } from "@/components/ui";
import { api, type Schemas } from "@/lib/api";

type Prefs = Schemas["NotificationPrefsOut"];
type Kind = Schemas["NotificationPrefOut"]["kind"];

const LABELS: Record<Kind, { title: string; hint: string }> = {
  offer_received: { title: "New offers", hint: "A tutor offers to help with one of your requests." },
  hired: { title: "You were hired", hint: "A student accepts your offer." },
  payment_received: { title: "Payments", hint: "A student pays for a session, so you can start." },
  new_message: {
    title: "Chat messages",
    hint: "Someone writes to you while you're away. At most one email per chat every half hour.",
  },
  task_delivered: { title: "Deliveries", hint: "Your tutor delivers the work for a request." },
  dispute_opened: { title: "Disputes opened", hint: "Someone opens a dispute on one of your sessions." },
  dispute_resolved: { title: "Disputes resolved", hint: "Our team settles a dispute you're part of." },
  session_reminder: { title: "Session reminders", hint: "15 minutes before a scheduled session starts." },
  chargeback: { title: "Chargebacks", hint: "When a card dispute opens or closes on a session payment or tip." },
};

/** Which emails each person gets when they're not on the site. Saved as soon as a box changes. */
export default function NotificationSettings() {
  const { me } = useRequireRole();
  const toast = useToast();
  const [prefs, setPrefs] = useState<Prefs | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState<Kind | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setPrefs(await api<Prefs>("/me/notifications"));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't load your email settings");
    }
  }, []);

  useEffect(() => {
    if (me) void load();
  }, [me, load]);

  async function toggle(kind: Kind, enabled: boolean) {
    setSaving(kind);
    try {
      setPrefs(await api<Prefs>("/me/notifications", { method: "PUT", body: { enabled: { [kind]: enabled } } }));
      toast(enabled ? `${LABELS[kind].title} emails are on.` : `${LABELS[kind].title} emails are off.`);
    } catch (e) {
      toast(e instanceof Error ? e.message : "Couldn't save that. Please try again.");
    } finally {
      setSaving(null);
    }
  }

  return (
    <div>
      <PageHeader
        title="Email settings"
        lede="We'll email you about these when you're not on StudyHelp. Turn off anything you don't want."
      />
      {error ? (
        <LoadError error={error} onRetry={load} />
      ) : !prefs ? (
        <Skeleton lines={4} />
      ) : prefs.items.length === 0 ? (
        <EmptyState>There are no emails to set up for your account.</EmptyState>
      ) : (
        <Sheet className="max-w-[40rem]">
          <ul className="divide-y divide-rule" data-testid="email-prefs">
            {prefs.items.map((p) => (
              <li key={p.kind}>
                <label className="flex cursor-pointer items-start gap-3 py-4">
                  <input
                    type="checkbox"
                    className="mt-1 size-5 shrink-0 accent-tutor"
                    checked={p.enabled}
                    disabled={saving !== null}
                    onChange={(e) => void toggle(p.kind, e.target.checked)}
                  />
                  <span className="min-w-0">
                    <span className="block text-[15px] font-semibold text-ink">{LABELS[p.kind].title}</span>
                    <span className="block text-[14px] leading-snug text-muted">{LABELS[p.kind].hint}</span>
                  </span>
                </label>
              </li>
            ))}
          </ul>
        </Sheet>
      )}
    </div>
  );
}
