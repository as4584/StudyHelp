"use client";

import { ArrowRight, MessageCircle, Wallet } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { useRequireRole } from "@/components/auth";
import { AvailabilityEditor, UpcomingSessions } from "@/components/scheduling";
import { PolicyGate } from "@/components/policy-gate";
import { ProfilePhoto } from "@/components/profile-photo";
import { PathLine, sessionStages } from "@/components/path-line";
import {
  Badge,
  Button,
  EmptyState,
  ErrorText,
  Field,
  FileButton,
  LinkButton,
  Section,
  Sheet,
  LoadError,
  Skeleton,
  Stars,
  UnreadCount,
  firstName,
  inputCls,
  useAction,
} from "@/components/ui";
import { api, LANGUAGES, LEVELS, money, type PaymentState, type Schemas, type Task } from "@/lib/api";
import { useOnUnreadChange } from "@/lib/unread";
import { accentFor } from "@/lib/subjects";
import { uploadToSignedUrl } from "@/lib/upload";
import { useToast } from "@/components/toast";

/*
 * Tutor desk — the professional counterpart of the student Study desk. One headline sentence about
 * what needs the tutor, editorial earnings computed from real payment records, then the two working
 * lists: requests to answer and sessions in progress (on the study path).
 */
export default function TutorDesk() {
  const { me, refresh } = useRequireRole("tutor");
  const [open, setOpen] = useState<Task[] | null>(null);
  const [mine, setMine] = useState<Task[] | null>(null);
  const [payState, setPayState] = useState<Record<string, PaymentState>>({});
  const tutor = me?.tutor ?? null;

  const [loadError, setLoadError] = useState<string | null>(null);
  const load = useCallback(async () => {
    setLoadError(null);
    let o: Task[], m: Task[];
    try {
      [o, m] = await Promise.all([api<Task[]>("/tasks?scope=open"), api<Task[]>("/tasks?scope=mine")]);
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : String(e));
      return;
    }
    setOpen(o);
    setMine(m);
    // Earnings are secondary: one failed lookup leaves that task out instead of breaking the desk.
    const states = await Promise.all(
      m
        .filter((t) => t.status !== "hired")
        .map((t) =>
          api<PaymentState>(`/tasks/${t.id}/payment`).then(
            (p) => [t.id, p] as const,
            () => null,
          ),
        ),
    );
    setPayState(Object.fromEntries(states.filter((s) => s !== null)));
  }, []);
  useEffect(() => {
    if (me) void load();
  }, [me, load]);
  // New messages: refresh just your sessions so each card's unread count catches up.
  useOnUnreadChange(() => {
    api<Task[]>("/tasks?scope=mine").then(setMine, () => {});
  });

  const earnings = useMemo(() => {
    const ps = Object.values(payState);
    const earned = ps.reduce(
      (n, p) => n + (p.transfer?.status === "created" ? p.transfer.amount_cents : 0) + p.tips_cents,
      0,
    );
    const held = ps.reduce((n, p) => n + (p.payment?.status === "held" ? p.payment.tutor_net_cents : 0), 0);
    return { earned, held, completed: (mine ?? []).filter((t) => t.status === "completed").length };
  }, [payState, mine]);

  if (!me) return <Skeleton lines={4} />;
  const approved = tutor?.status === "approved";
  const active = (mine ?? []).filter((t) => !["completed", "refunded", "cancelled"].includes(t.status));
  const today = new Date().toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" });
  const waiting = open?.length ?? 0;
  let headline = "You're all caught up.";
  if (!tutor) headline = "Teach students around the world.";
  else if (!approved) headline = "Your application is in.";
  else if (waiting > 0) headline = `${waiting} ${waiting === 1 ? "student is" : "students are"} waiting for an offer.`;
  else if (active.length > 0)
    headline = `${active.length} ${active.length === 1 ? "session" : "sessions"} in progress.`;

  let statusLabel = "Application not approved";
  if (tutor?.status === "pending") statusLabel = "Application under review";
  if (tutor?.status === "approved")
    statusLabel = tutor.payouts_enabled ? "Accepting sessions" : "Approved · payouts not set up";

  return (
    <div>
      <header className="mb-12">
        <div className="micro text-muted">Tutor desk · {today}</div>
        <h1 className="mt-3 max-w-[20ch] font-serif text-[2.4rem] leading-[1.04] font-medium tracking-[-0.03em] sm:text-[3.25rem]">
          {headline}
        </h1>
        {tutor && (
          <div className="mt-5 flex flex-wrap items-center gap-x-5 gap-y-2 text-[14px]">
            <Badge status={tutor.status} label={statusLabel} />
            <Stars value={Number(tutor.rating_avg)} count={tutor.rating_count} />
            <span className="tnum text-ink-2">{money(tutor.hourly_rate_cents)}/hr</span>
            <span className="flex flex-wrap gap-x-3">
              {tutor.subjects.map((s) => (
                <span key={s} className="flex items-center gap-1.5 font-semibold" style={{ color: accentFor(s).ink }}>
                  <span className="size-1.5 rounded-full" style={{ background: accentFor(s).mark }} />
                  {s}
                </span>
              ))}
            </span>
          </div>
        )}
      </header>

      <PolicyGate />

      {approved && <UpcomingSessions />}
      {approved && <NewHires tasks={mine} />}

      {tutor?.status === "pending" && (
        <p className="mb-10 max-w-[60ch] font-serif text-[18px] leading-relaxed text-ink-2">
          You&apos;ll be able to send offers as soon as an admin approves your application.
        </p>
      )}

      {approved && (
        <dl className="mb-14 grid grid-cols-3 gap-6 border-y border-rule py-7 sm:gap-10">
          <Metric
            label="Earned · released + tips"
            value={money(earnings.earned)}
            strong={earnings.earned > 0}
            muted={!earnings.earned}
          />
          <Metric label="Held for you · in sessions" value={money(earnings.held)} muted={!earnings.held} />
          <Metric label="Sessions completed" value={String(earnings.completed)} muted={!earnings.completed} />
        </dl>
      )}

      <div className="grid gap-12 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)] lg:gap-14">
        <div className="min-w-0 space-y-12">
          {approved && (
            <>
              <Requests tasks={open} error={loadError} onRetry={() => void load()} />
              <Sessions tasks={mine} />
            </>
          )}
          {!approved && <Application existing={tutor} onSaved={refresh} startOpen={!tutor} />}
        </div>
        <aside className="min-w-0 space-y-10">
          {approved && <AvailabilityEditor />}
          {approved && <Payouts enabled={tutor.payouts_enabled} />}
          {approved && <Application existing={tutor} onSaved={refresh} startOpen={false} />}
        </aside>
      </div>
    </div>
  );
}

function Metric({ label, value, strong, muted }: { label: string; value: string; strong?: boolean; muted?: boolean }) {
  return (
    <div className="min-w-0">
      <dd
        className={`tnum font-serif text-[2rem] leading-none font-medium tracking-[-0.03em] sm:text-[3.25rem] ${
          strong ? "text-mastery" : muted ? "text-muted" : "text-ink"
        }`}
      >
        {value}
      </dd>
      <dt className="micro mt-2 leading-snug text-muted">{label}</dt>
    </div>
  );
}

function Requests({ tasks, error, onRetry }: { tasks: Task[] | null; error: string | null; onRetry: () => void }) {
  return (
    <section aria-labelledby="req-h">
      <h2 id="req-h" className="font-serif text-[1.75rem] leading-tight font-medium tracking-[-0.02em]">
        Open requests
      </h2>
      {tasks === null ? (
        <div className="mt-4">{error ? <LoadError error={error} onRetry={onRetry} /> : <Skeleton />}</div>
      ) : tasks.length === 0 ? (
        <EmptyState>No open requests at the levels you teach right now.</EmptyState>
      ) : (
        <ul className="mt-4 divide-y divide-rule border-y border-rule">
          {tasks.map((t) => {
            const a = accentFor(t.subject);
            return (
              <li key={t.id}>
                <Link href={`/tasks/${t.id}`} className="group grid grid-cols-[1fr_auto] items-center gap-x-6 py-5">
                  <span className="min-w-0">
                    <span className="micro flex items-center gap-1.5" style={{ color: a.ink }}>
                      <span className="size-1.5 rounded-full" style={{ background: a.mark }} />
                      {t.subject}
                      {t.invited_tutor_id && (
                        <span className="ml-1 rounded-full bg-tutor px-2 py-0.5 text-[11px] font-semibold text-white normal-case">
                          Booked you again
                        </span>
                      )}
                    </span>
                    <span className="mt-1.5 block font-serif text-[1.25rem] leading-snug text-ink transition-colors group-hover:text-tutor">
                      {t.title}
                    </span>
                    <span className="mt-1 block text-[13px] text-muted">
                      {LEVELS[t.level] ?? t.level} · {LANGUAGES[t.language] ?? t.language}
                    </span>
                  </span>
                  <span className="text-right">
                    <span className="tnum block font-serif text-[1.5rem] leading-none font-medium text-ink">
                      {money(t.budget_cents)}
                    </span>
                    <span className="mt-1.5 inline-flex items-center gap-1 text-[13px] font-semibold text-tutor">
                      Make an offer
                      <ArrowRight
                        size={14}
                        strokeWidth={2}
                        className="transition-transform group-hover:translate-x-0.5"
                        aria-hidden
                      />
                    </span>
                  </span>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

/** Sessions the tutor was just hired for and hasn't opened the chat of yet: say hello first. */
function NewHires({ tasks }: { tasks: Task[] | null }) {
  const fresh = (tasks ?? []).filter((t) => ["hired", "paid"].includes(t.status) && !t.chat_opened);
  if (fresh.length === 0) return null;
  return (
    <ul className="mb-10 space-y-3" aria-label="New hires">
      {fresh.map((t) => {
        const name = firstName(t.counterpart_name, "your student");
        return (
          <li
            key={t.id}
            data-testid="new-hire"
            className="enter flex flex-wrap items-center justify-between gap-4 rounded-[12px] border border-tutor/30 bg-tutor-soft px-5 py-4 sm:px-6"
          >
            <span className="min-w-0">
              <span className="micro block text-tutor">New session</span>
              <span className="mt-1 block font-serif text-[1.25rem] leading-snug text-ink">
                You were hired — message {name}
              </span>
              <span className="mt-0.5 block truncate text-[13px] text-muted">{t.title}</span>
            </span>
            <LinkButton href={`/tasks/${t.id}#chat`} className="w-full sm:w-auto">
              <MessageCircle size={16} strokeWidth={2} aria-hidden /> Message {name}
            </LinkButton>
          </li>
        );
      })}
    </ul>
  );
}

function Sessions({ tasks }: { tasks: Task[] | null }) {
  return (
    <section aria-labelledby="ses-h">
      <h2 id="ses-h" className="font-serif text-[1.75rem] leading-tight font-medium tracking-[-0.02em]">
        Your sessions
      </h2>
      {tasks === null ? (
        <div className="mt-4">
          <Skeleton />
        </div>
      ) : tasks.length === 0 ? (
        <EmptyState>When a student hires you, the session lands here.</EmptyState>
      ) : (
        <ul className="mt-4 divide-y divide-rule border-y border-rule">
          {tasks.map((t) => (
            <li key={t.id}>
              <Link href={`/tasks/${t.id}`} className="group block py-5">
                <span className="flex items-baseline justify-between gap-4">
                  <span className="min-w-0 truncate font-serif text-[1.125rem] text-ink group-hover:text-tutor">
                    {t.title}
                  </span>
                  <span className="flex shrink-0 items-center gap-3">
                    <UnreadCount count={t.unread_count} />
                    <Badge status={t.status} />
                  </span>
                </span>
                <span className="mt-4 block max-w-[28rem]">
                  <PathLine stages={sessionStages(t.status, t.status === "hired" || t.status === "delivered")} dense />
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Application({
  existing,
  onSaved,
  startOpen,
}: {
  existing: Schemas["TutorOut"] | null;
  onSaved: () => Promise<void>;
  startOpen: boolean;
}) {
  const [bio, setBio] = useState(existing?.bio ?? "");
  const [subjects, setSubjects] = useState(existing?.subjects.join(", ") ?? "");
  const [main, setMain] = useState(existing?.main_subject ?? "");
  const [years, setYears] = useState(existing?.years_experience == null ? "" : String(existing.years_experience));
  const [levels, setLevels] = useState<string[]>(existing?.levels ?? ["high_school", "college"]);
  const [rate, setRate] = useState(String((existing?.hourly_rate_cents ?? 2000) / 100));
  const [doc, setDoc] = useState<File | null>(null);
  const [resume, setResume] = useState<File | null>(null);
  const a = useAction();
  const toast = useToast();
  const [open, setOpen] = useState(startOpen);

  const subjectList = subjects
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  const mainSubject = subjectList.includes(main) ? main : subjectList[0];

  if (!open) {
    return (
      <Section title="Your profile">
        <p className="text-[15px] text-ink-2">
          {existing?.main_subject && <span className="font-semibold text-ink">{existing.main_subject}</span>}
          {(existing?.subjects ?? []).slice(1).map((s) => ` · ${s}`)}
        </p>
        {existing?.years_experience != null && (
          <p className="mt-1 text-[14px] text-muted">
            {existing.years_experience} {existing.years_experience === 1 ? "year" : "years"} of teaching experience
          </p>
        )}
        <p className="mt-1 text-[14px] text-muted">
          Teaches {(existing?.levels ?? []).map((l) => LEVELS[l] ?? l).join(" and ")}
        </p>
        {existing?.bio && <p className="mt-2 font-serif text-[16px] leading-relaxed text-ink-2">{existing.bio}</p>}
        <Button variant="secondary" className="mt-4" onClick={() => setOpen(true)}>
          Edit application
        </Button>
      </Section>
    );
  }
  return (
    <Sheet className="p-5 sm:p-7">
      <h2 className="mb-1 font-serif text-[1.375rem] font-medium">
        {existing ? "Your application" : "Apply to tutor"}
      </h2>
      <p className="mb-5 text-[14px] text-muted">An admin reviews every application before you can send offers.</p>
      <form
        className="space-y-5"
        onSubmit={(e) => {
          e.preventDefault();
          void a.run(async () => {
            await api("/tutors/me/application", {
              method: "PUT",
              body: {
                bio,
                subjects: subjectList,
                main_subject: mainSubject ?? null,
                years_experience: years === "" ? null : Number(years),
                levels: levels as ("high_school" | "college")[],
                hourly_rate_cents: Math.round(Number(rate) * 100),
              },
            });
            if (doc) await uploadToSignedUrl("/tutors/me/documents", doc, "qualification");
            if (resume) await uploadToSignedUrl("/tutors/me/documents", resume, "resume");
            await onSaved();
            setOpen(false);
            toast(existing ? "Application saved" : "Application submitted — we'll review it soon");
          });
        }}
      >
        <Field label="Subjects" hint="Comma separated, e.g. Calculus, Physics">
          <input className={inputCls} required value={subjects} onChange={(e) => setSubjects(e.target.value)} />
        </Field>
        {subjectList.length > 1 && (
          <Field label="Main subject" hint="Shown first on your profile once you're approved.">
            <select className={inputCls} value={mainSubject} onChange={(e) => setMain(e.target.value)}>
              {subjectList.map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </Field>
        )}
        <Field label="Years of teaching or tutoring experience">
          <input
            className={`${inputCls} tnum`}
            type="number"
            min={0}
            max={60}
            required
            value={years}
            onChange={(e) => setYears(e.target.value)}
          />
        </Field>
        <Field label="Levels you teach" hint="You'll only see requests at these levels.">
          <div className="flex flex-wrap gap-2" role="group" aria-label="Levels you teach">
            {Object.entries(LEVELS).map(([k, v]) => {
              const on = levels.includes(k);
              return (
                <button
                  key={k}
                  type="button"
                  aria-pressed={on}
                  disabled={on && levels.length === 1}
                  onClick={() => setLevels(on ? levels.filter((l) => l !== k) : [...levels, k])}
                  className={`h-9 rounded-full border px-3.5 text-[14px] font-semibold transition-colors ${
                    on ? "border-tutor bg-tutor-soft text-tutor" : "border-rule-strong text-ink-2 hover:border-ink-2/40"
                  }`}
                >
                  {v}
                </button>
              );
            })}
          </div>
        </Field>
        <Field label="Your hourly rate (USD)" hint="You set your own rate. Each session offer is $15–$25.">
          <input
            className={`${inputCls} tnum`}
            type="number"
            min={1}
            value={rate}
            onChange={(e) => setRate(e.target.value)}
          />
        </Field>
        <Field label="About you">
          <textarea
            className={`${inputCls} min-h-28`}
            value={bio}
            maxLength={2000}
            onChange={(e) => setBio(e.target.value)}
          />
        </Field>
        <FileButton
          label="Resume or CV"
          accept="image/*,.pdf,.doc,.docx"
          onFile={setResume}
          hint="PDF or Word. Private — only admins can view it."
        />
        <FileButton
          label="Qualification document"
          accept="image/*,.pdf"
          onFile={setDoc}
          hint="Degree, transcript or certificate. Private — only admins can view it."
        />
        <div className="flex items-center gap-3 text-[14px] text-ink-2">
          <ProfilePhoto />
          <span>Profile photo: tap to add or change it. Students see it next to your offers.</span>
        </div>
        <p className="text-[13px] leading-relaxed text-muted">
          Tutors are independent contractors: you set your own rate, choose which requests to take and decide when you
          work.
        </p>
        <ErrorText error={a.error} />
        <Button type="submit" disabled={a.pending} loading={a.pending} className="w-full">
          {existing ? "Save" : "Submit application"}
        </Button>
      </form>
    </Sheet>
  );
}

function Payouts({ enabled }: { enabled: boolean }) {
  const a = useAction();
  return (
    <Section title="Payouts">
      {enabled ? (
        <p className="flex items-start gap-2.5 text-[15px] text-ink-2">
          <Wallet size={18} strokeWidth={1.75} className="mt-0.5 shrink-0 text-mastery" aria-hidden />
          Your payout account is connected. Released payments and tips are transferred to it.
        </p>
      ) : (
        <div className="space-y-3">
          <p className="flex items-start gap-2.5 text-[15px] text-ink-2">
            <Wallet size={18} strokeWidth={1.75} className="mt-0.5 shrink-0 text-attention" aria-hidden />
            Connect a payout account (Stripe Express) so released payments can reach you.
          </p>
          <ErrorText error={a.error} />
          <Button
            variant="attention"
            disabled={a.pending}
            onClick={() =>
              a.run(async () => {
                const { url } = await api<{ url: string }>("/tutors/me/connect", { body: {} });
                window.location.href = url;
              })
            }
          >
            Set up payouts
          </Button>
        </div>
      )}
    </Section>
  );
}
