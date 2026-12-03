"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { useRequireRole } from "@/components/auth";
import { BotCheck, useBotCheck } from "@/components/bot-check";
import { GuardianAccess } from "@/components/guardian-access";
import { NewPasswordForm } from "@/components/new-password-form";
import { ProfilePhoto } from "@/components/profile-photo";
import { useToast } from "@/components/toast";
import { Button, ErrorText, Field, inputCls, PageHeader, Section, Skeleton, useAction } from "@/components/ui";
import { api, LANGUAGES } from "@/lib/api";
import { supabase } from "@/lib/supabase";

const card = "rounded-[10px] border border-rule bg-surface p-5 space-y-4";

/** One place for everything about your account. */
export default function SettingsPage() {
  const auth = useRequireRole();
  const { me, session } = auth;
  if (!me || !session) return <Skeleton lines={6} />;
  const email = session.user.email ?? "";
  return (
    <div className="mx-auto max-w-2xl space-y-10 py-8">
      <PageHeader title="Settings" />
      <ProfileSection />
      <SecuritySection email={email} />
      <Section title="Emails">
        <div className={card}>
          <p className="text-[14px] text-muted">Choose which emails we send you when you&apos;re away.</p>
          <Link className="font-semibold text-tutor underline-offset-4 hover:underline" href="/settings/notifications">
            Email settings
          </Link>
        </div>
      </Section>
      {me.profile.role === "student" && <GuardianAccess />}
      <DataSection email={email} />
      <p className="text-[14px] text-muted">
        Need a hand?{" "}
        <Link className="font-semibold text-tutor underline-offset-4 hover:underline" href="/help">
          Visit Help
        </Link>
      </p>
    </div>
  );
}

function ProfileSection() {
  const { me, refresh } = useRequireRole();
  const toast = useToast();
  const { pending, error, run } = useAction();
  const [name, setName] = useState("");
  const [lang, setLang] = useState("en");
  const [tz, setTz] = useState("");
  useEffect(() => {
    if (!me) return;
    setName(me.profile.display_name);
    setLang(me.profile.preferred_language);
    setTz(me.profile.time_zone ?? Intl.DateTimeFormat().resolvedOptions().timeZone);
  }, [me]);
  return (
    <Section title="Profile">
      <form
        className={card}
        data-testid="settings-profile"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            await api("/me", {
              method: "PATCH",
              body: { display_name: name.trim(), preferred_language: lang, time_zone: tz || null },
            });
            await refresh();
            toast("Profile saved.");
          });
        }}
      >
        <div className="flex items-center gap-3">
          <ProfilePhoto />
          <span className="text-[14px] text-muted">Tap your photo to change it.</span>
        </div>
        <Field label="Display name">
          <input
            className={inputCls}
            value={name}
            onChange={(e) => setName(e.target.value)}
            minLength={2}
            maxLength={80}
            required
          />
        </Field>
        <Field label="Preferred language" hint="Messages from others are translated into this language for you.">
          <select className={inputCls} value={lang} onChange={(e) => setLang(e.target.value)}>
            {Object.entries(LANGUAGES).map(([code, label]) => (
              <option key={code} value={code}>
                {label}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Time zone" hint="Session times are shown in this time zone.">
          <input
            className={inputCls}
            value={tz}
            onChange={(e) => setTz(e.target.value)}
            placeholder="America/New_York"
          />
        </Field>
        <ErrorText error={error} />
        <Button type="submit" disabled={pending} loading={pending}>
          {pending ? "Saving…" : "Save profile"}
        </Button>
      </form>
    </Section>
  );
}

function SecuritySection({ email }: { email: string }) {
  const toast = useToast();
  const router = useRouter();
  const [changing, setChanging] = useState(false);
  const emailAction = useAction();
  const [emailSent, setEmailSent] = useState(false);
  return (
    <Section title="Sign-in and security">
      <div className={card}>
        <p className="text-[14px]">
          Signed in as <strong data-testid="settings-email">{email}</strong>
        </p>
        {changing ? (
          <NewPasswordForm
            onDone={() => {
              setChanging(false);
              toast("Your password is changed.");
            }}
          />
        ) : (
          <Button variant="secondary" onClick={() => setChanging(true)}>
            Change password
          </Button>
        )}
      </div>
      <form
        className={`${card} mt-4`}
        onSubmit={(e) => {
          e.preventDefault();
          const next = String(new FormData(e.currentTarget).get("email") ?? "").trim();
          void emailAction.run(async () => {
            const { error } = await supabase().auth.updateUser(
              { email: next },
              { emailRedirectTo: `${window.location.origin}/settings` },
            );
            if (error) throw error;
            setEmailSent(true);
          });
        }}
      >
        <Field label="Change email" hint="We'll email both your old and new address. Click the link in each to finish.">
          <input className={inputCls} type="email" name="email" autoComplete="email" required />
        </Field>
        {emailSent && (
          <p role="status" className="text-[14px]">
            Check both inboxes and click the confirmation links. Your email changes once both are confirmed.
          </p>
        )}
        <ErrorText error={emailAction.error} />
        <Button type="submit" variant="secondary" disabled={emailAction.pending} loading={emailAction.pending}>
          Send confirmation links
        </Button>
      </form>
      <div className={`${card} mt-4`}>
        <p className="text-[14px] text-muted">
          Lost a phone or used a shared computer? Sign out everywhere, including here.
        </p>
        <Button
          variant="secondary"
          onClick={async () => {
            await supabase().auth.signOut({ scope: "global" });
            router.push("/login");
          }}
        >
          Sign out of all devices
        </Button>
      </div>
    </Section>
  );
}

function DataSection({ email }: { email: string }) {
  const router = useRouter();
  const download = useAction();
  const del = useAction();
  const bot = useBotCheck();
  const [confirm, setConfirm] = useState("");
  const [open, setOpen] = useState(false);
  return (
    <Section title="Privacy and your data">
      <div className={card}>
        <p className="text-[14px] text-muted">Download a copy of everything StudyHelp keeps about you.</p>
        <ErrorText error={download.error} />
        <Button
          variant="secondary"
          disabled={download.pending}
          loading={download.pending}
          onClick={() =>
            void download.run(async () => {
              const data = await api<unknown>("/me/export");
              const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
              const a = document.createElement("a");
              a.href = url;
              a.download = "studyhelp-my-data.json";
              a.click();
              URL.revokeObjectURL(url);
            })
          }
        >
          Download my data
        </Button>
      </div>
      <div className={`${card} mt-4 border-[color:var(--danger,#b42318)]`}>
        <p className="text-[14px]">
          <strong>Delete my account.</strong> Your profile, photo and files are removed and you can&apos;t sign in
          again. Payment records are kept because the law requires it.
        </p>
        {!open ? (
          <Button variant="secondary" onClick={() => setOpen(true)}>
            Delete my account…
          </Button>
        ) : (
          <form
            className="space-y-4"
            data-testid="delete-account"
            onSubmit={(e) => {
              e.preventDefault();
              const password = String(new FormData(e.currentTarget).get("password") ?? "");
              void del.run(async () => {
                if (confirm !== "DELETE") throw new Error("Type DELETE in capital letters to confirm.");
                // A fresh sign-in proves it's really you; the server refuses stale sessions.
                const { error } = await supabase().auth.signInWithPassword({
                  email,
                  password,
                  options: { captchaToken: await bot.take() },
                });
                if (error) throw new Error("That password isn't right.");
                await api("/me", { method: "DELETE" });
                await supabase().auth.signOut();
                router.push("/?deleted=1");
              });
            }}
          >
            <Field label="Your password">
              <input className={inputCls} type="password" name="password" autoComplete="current-password" required />
            </Field>
            <Field label="Type DELETE to confirm">
              <input className={inputCls} value={confirm} onChange={(e) => setConfirm(e.target.value)} />
            </Field>
            <BotCheck key={bot.key} action="delete-account" onToken={bot.onToken} />
            <ErrorText error={del.error} />
            <div className="flex gap-3">
              <Button type="submit" disabled={del.pending || confirm !== "DELETE"} loading={del.pending}>
                Permanently delete
              </Button>
              <Button variant="secondary" type="button" onClick={() => setOpen(false)}>
                Cancel
              </Button>
            </div>
          </form>
        )}
      </div>
    </Section>
  );
}
