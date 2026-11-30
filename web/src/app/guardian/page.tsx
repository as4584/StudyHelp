"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { useRequireRole } from "@/components/auth";
import { RecapView } from "@/components/recap";
import { Badge, Button, EmptyState, ErrorText, LoadError, Section, Skeleton, useAction } from "@/components/ui";
import { POLICIES, policyHref } from "@/content/policies";
import { api, LEVELS, money, type Schemas } from "@/lib/api";

type Child = Schemas["GuardianChildOut"];
type Invite = Schemas["GuardianInviteOut"];
type ConsentRequest = Schemas["GuardianConsentRequestOut"];
type Session = Schemas["GuardianSessionOut"];

const day = (iso: string) => new Date(iso).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });

/** A parent's read-only view of their linked children's sessions: status, spending, recaps. */
export default function GuardianDesk() {
  const { me } = useRequireRole("guardian");
  const [invites, setInvites] = useState<Invite[] | null>(null);
  const [consents, setConsents] = useState<ConsentRequest[] | null>(null);
  const [children, setChildren] = useState<Child[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const { pending, error, run } = useAction();

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      const [i, c, k] = await Promise.all([
        api<Invite[]>("/guardian/invites"),
        api<Child[]>("/guardian/children"),
        api<ConsentRequest[]>("/guardian/consents"),
      ]);
      setInvites(i);
      setConsents(k);
      setChildren(c);
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : String(e));
    }
  }, []);
  useEffect(() => {
    if (me) void load();
  }, [me, load]);

  if (!me) return <Skeleton lines={4} />;

  return (
    <div className="max-w-[48rem]">
      <header className="mb-8">
        <div className="micro text-muted">Family</div>
        <h1 className="mt-1 font-serif text-[2rem] leading-tight font-medium tracking-[-0.02em] text-ink">
          Your student&apos;s sessions
        </h1>
        <p className="mt-2 max-w-[60ch] text-[15px] text-muted">
          See when sessions happen, how they went and what they cost. Messages between your student and their tutor stay
          private.
        </p>
      </header>

      {loadError ? (
        <LoadError error={loadError} onRetry={() => void load()} />
      ) : invites === null || children === null || consents === null ? (
        <Skeleton lines={4} />
      ) : (
        <div className="space-y-10">
          {consents.length > 0 && (
            <Section title="Approval needed">
              <ul className="space-y-3" data-testid="consent-requests">
                {consents.map((c) => (
                  <ConsentCard key={c.student_id} request={c} onDone={load} />
                ))}
              </ul>
            </Section>
          )}
          {invites.length > 0 && (
            <Section title="Invitations">
              <ul className="space-y-3">
                {invites.map((i) => (
                  <li
                    key={i.id}
                    className="flex flex-wrap items-center justify-between gap-3 rounded-[10px] border border-rule bg-sheet p-4"
                  >
                    <span className="min-w-0 text-[15px] text-ink">
                      <span className="font-semibold">{i.student_name}</span> invited you to follow their sessions.
                    </span>
                    <Button
                      loading={pending}
                      onClick={() =>
                        run(async () => {
                          await api(`/guardian/invites/${i.id}/accept`, { body: {} });
                          await load();
                        })
                      }
                    >
                      Accept
                    </Button>
                  </li>
                ))}
              </ul>
              <ErrorText error={error} />
            </Section>
          )}

          {children.length === 0 && invites.length === 0 && consents.length === 0 ? (
            <EmptyState>
              No students linked yet. Ask your student to invite you from their study desk, using this email address.
            </EmptyState>
          ) : (
            children.map((c) => <ChildSessions key={c.student_id} child={c} />)
          )}
        </div>
      )}
    </div>
  );
}

/** A student under 18 asked this parent to approve. Only this signed-in account can. */
function ConsentCard({ request, onDone }: { request: ConsentRequest; onDone: () => Promise<void> }) {
  const { pending, error, run } = useAction();
  const decide = (verb: "approve" | "decline") =>
    run(async () => {
      await api(`/guardian/consents/${request.student_id}/${verb}`, { body: {} });
      await onDone();
    });
  return (
    <li className="rounded-[10px] border border-attention/40 bg-attention-soft/60 p-5" data-testid="consent-card">
      <p className="text-[15px] text-ink">
        <span className="font-semibold">{request.student_name}</span> says you are their parent or guardian and wants to
        book tutoring sessions. Students under 18 need your approval first.
      </p>
      <p className="mt-2 text-[14px] text-ink-2">
        Please read the{" "}
        <Link
          href={policyHref("student")}
          target="_blank"
          className="font-semibold text-tutor underline underline-offset-4"
        >
          {POLICIES.student.shortTitle}
        </Link>
        . If you approve, you accept it for them and accept responsibility for payments on their account. If you
        don&apos;t know this student, choose Decline.
      </p>
      {request.status === "declined" && (
        <p className="mt-2 text-[14px] text-muted">
          You declined this. You can still approve it if you change your mind.
        </p>
      )}
      <div className="mt-4 flex flex-wrap gap-3">
        <Button loading={pending} onClick={() => decide("approve")}>
          Approve
        </Button>
        {request.status === "pending" && (
          <Button variant="secondary" loading={pending} onClick={() => decide("decline")}>
            Decline
          </Button>
        )}
      </div>
      <ErrorText error={error} />
    </li>
  );
}

function ChildSessions({ child }: { child: Child }) {
  const [sessions, setSessions] = useState<Session[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = useCallback(() => {
    setErr(null);
    api<Session[]>(`/guardian/children/${child.student_id}/sessions`)
      .then(setSessions)
      .catch((e) => setErr(e instanceof Error ? e.message : String(e)));
  }, [child.student_id]);
  useEffect(load, [load]);

  return (
    <Section
      title={child.display_name}
      action={
        <span className="tnum text-[13px] text-muted">
          {child.sessions} {child.sessions === 1 ? "session" : "sessions"} · {money(child.spent_cents)} spent
        </span>
      }
    >
      {err ? (
        <LoadError error={err} onRetry={load} />
      ) : sessions === null ? (
        <Skeleton lines={3} />
      ) : sessions.length === 0 ? (
        <p className="text-[14px] text-muted">No sessions yet.</p>
      ) : (
        <ul className="space-y-4" data-testid="guardian-sessions">
          {sessions.map((s) => (
            <li key={s.task_id} className="rounded-[10px] border border-rule bg-sheet p-5">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-muted">
                <span className="font-semibold text-ink-2">{s.subject}</span>
                <span>{LEVELS[s.level] ?? s.level}</span>
                <span>Requested {day(s.created_at)}</span>
                <Badge status={s.status} />
              </div>
              <h3 className="mt-2 font-serif text-[1.25rem] leading-snug font-medium break-words text-ink">
                {s.title}
              </h3>
              <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[14px] text-ink-2">
                {s.tutor_name && <span>With {s.tutor_name}</span>}
                <span className="tnum">Paid {money(s.paid_cents)}</span>
                {s.tip_cents > 0 && <span className="tnum">Tips {money(s.tip_cents)}</span>}
                <span>Updated {day(s.updated_at)}</span>
              </div>
              {s.recap && (
                <div className="mt-4 border-t border-rule pt-4">
                  <div className="micro mb-3 text-muted">Session recap</div>
                  <RecapView recap={s.recap} />
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}
