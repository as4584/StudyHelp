"use client";

import { FileSignature } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { useAuth } from "@/components/auth";
import { PolicyFields, policyBody, policyComplete, policyValuesFrom } from "@/components/policy-fields";
import { Button, ErrorText, Field, inputCls, useAction } from "@/components/ui";
import { POLICIES, policyHref } from "@/content/policies";
import { api } from "@/lib/api";

/**
 * Shown on a desk while the account's policy isn't fully on record: accounts created before the
 * policy existed, a new policy version, or a student under 18 waiting for a parent's approval.
 * Only the parent can approve, signed in to their own account with the email given here.
 * The API enforces the same rules (no offers / no booking); this is how the user fixes it.
 */
export function PolicyGate() {
  const { me, refresh } = useAuth();
  const role = me?.profile.role;
  const status = me?.policy;
  const [value, setValue] = useState(() => policyValuesFrom(status));
  const a = useAction();
  if ((role !== "student" && role !== "tutor") || !status || status.ready) return null;

  const needsGuardian = status.accepted && status.minor && !status.guardian_consent;
  const declined = status.guardian_consent_status === "declined";
  const title = needsGuardian
    ? declined
      ? "Your parent or guardian said no"
      : "Waiting for your parent or guardian to approve"
    : role === "tutor"
      ? "Sign the Tutor Policy and Contractor Agreement"
      : "Accept the Student and Parent Policy";
  const lede = needsGuardian
    ? declined
      ? "You can't book sessions unless they approve. Talk to them, then send the request again or change who it goes to."
      : `We emailed ${status.guardian_email ?? "your parent or guardian"}. They need to sign in with that email address and approve. You can't book sessions until they do.`
    : role === "tutor"
      ? "You can't send offers to students until your signed agreement is on record."
      : "You need to accept it before you can book a session.";

  return (
    <section
      data-testid="policy-gate"
      className="mb-10 rounded-[12px] border border-attention/40 bg-attention-soft/60 p-5 sm:p-6"
    >
      <h2 className="flex items-center gap-2 text-[17px] font-semibold text-ink">
        <FileSignature size={18} strokeWidth={1.75} className="text-attention" aria-hidden />
        {title}
      </h2>
      <p className="mt-1.5 max-w-[60ch] text-[14px] text-ink-2">{lede}</p>
      {needsGuardian ? (
        <GuardianRequest
          name={status.guardian_name ?? ""}
          email={status.guardian_email ?? ""}
          canResend={status.guardian_consent_status === "pending"}
          onDone={refresh}
        />
      ) : (
        <form
          className="mt-5 max-w-[30rem] space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            void a.run(async () => {
              await api("/me/policy", { body: policyBody(role, value) });
              await refresh();
            });
          }}
        >
          <PolicyFields role={role} value={value} onChange={setValue} lockDob={!!status.date_of_birth} />
          <ErrorText error={a.error} />
          <Button type="submit" disabled={!policyComplete(role, value)} loading={a.pending}>
            {role === "tutor" ? "Sign agreement" : "Accept policy"}
          </Button>
        </form>
      )}
    </section>
  );
}

/** The student's side: resend the request, or send it to a different parent/guardian. The
 * parent approves on their own account; nothing here counts as their consent. */
function GuardianRequest({
  name,
  email,
  canResend,
  onDone,
}: {
  name: string;
  email: string;
  canResend: boolean;
  onDone: () => Promise<void>;
}) {
  const [guardianName, setGuardianName] = useState(name);
  const [guardianEmail, setGuardianEmail] = useState(email);
  const [editing, setEditing] = useState(!email);
  const [sent, setSent] = useState(false);
  const a = useAction();
  const resend = useAction();
  return (
    <div className="mt-5 max-w-[30rem] space-y-4" data-testid="guardian-request">
      {!editing && (
        <div className="flex flex-wrap items-center gap-3">
          {canResend && (
            <Button
              variant="secondary"
              loading={resend.pending}
              onClick={() =>
                void resend.run(async () => {
                  await api("/me/policy/guardian/resend", { body: {} });
                  setSent(true);
                  await onDone();
                })
              }
            >
              Send the email again
            </Button>
          )}
          <Button variant="secondary" onClick={() => setEditing(true)}>
            Change parent or guardian
          </Button>
        </div>
      )}
      {sent && <p className="text-[14px] text-ink-2">Sent. Ask them to check their inbox and spam folder.</p>}
      <ErrorText error={resend.error} />
      {editing && (
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            void a.run(async () => {
              await api("/me/policy/guardian", {
                body: { consent: true, guardian_name: guardianName.trim(), guardian_email: guardianEmail.trim() },
              });
              setEditing(false);
              await onDone();
            });
          }}
        >
          <Field label="Parent or guardian's full name">
            <input
              className={inputCls}
              required
              minLength={2}
              maxLength={120}
              value={guardianName}
              onChange={(e) => setGuardianName(e.target.value)}
            />
          </Field>
          <Field label="Parent or guardian's email">
            <input
              className={inputCls}
              type="email"
              required
              value={guardianEmail}
              onChange={(e) => setGuardianEmail(e.target.value)}
            />
          </Field>
          <p className="text-[13px] text-muted">
            We&apos;ll email them a request. They read the{" "}
            <Link
              href={policyHref("student")}
              target="_blank"
              className="font-semibold text-tutor underline underline-offset-4"
            >
              {POLICIES.student.shortTitle}
            </Link>{" "}
            and approve it from their own account.
          </p>
          <ErrorText error={a.error} />
          <Button type="submit" disabled={guardianName.trim().length < 2 || !guardianEmail.trim()} loading={a.pending}>
            Send request
          </Button>
        </form>
      )}
    </div>
  );
}
