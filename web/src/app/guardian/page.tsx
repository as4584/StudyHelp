"use client";

import { useCallback, useEffect, useState } from "react";

import { useRequireRole } from "@/components/auth";
import { RecapView } from "@/components/recap";
import { Badge, Button, EmptyState, ErrorText, LoadError, Section, Skeleton, useAction } from "@/components/ui";
import { api, LEVELS, money, type Schemas } from "@/lib/api";

type Child = Schemas["GuardianChildOut"];
type Invite = Schemas["GuardianInviteOut"];
type Session = Schemas["GuardianSessionOut"];

const day = (iso: string) => new Date(iso).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });

/** A parent's read-only view of their linked children's sessions: status, spending, recaps. */
export default function GuardianDesk() {
  const { me } = useRequireRole("guardian");
  const [invites, setInvites] = useState<Invite[] | null>(null);
  const [children, setChildren] = useState<Child[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const { pending, error, run } = useAction();

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      const [i, c] = await Promise.all([api<Invite[]>("/guardian/invites"), api<Child[]>("/guardian/children")]);
      setInvites(i);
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
      ) : invites === null || children === null ? (
        <Skeleton lines={4} />
      ) : (
        <div className="space-y-10">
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

          {children.length === 0 && invites.length === 0 ? (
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
