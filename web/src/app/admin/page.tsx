"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { useRequireRole } from "@/components/auth";
import {
  Avatar,
  Badge,
  Button,
  EmptyState,
  ErrorText,
  PageHeader,
  Section,
  LoadError,
  Skeleton,
  inputCls,
  useAction,
} from "@/components/ui";
import { SessionRecordings } from "@/components/recordings";
import { useToast } from "@/components/toast";
import { TrustAdmin } from "@/components/trust-admin";
import { api, money, type Schemas } from "@/lib/api";

type Revenue = Schemas["RevenueOut"];
type Tutor = Schemas["PublicTutorOut"];
type Dispute = Schemas["DisputeOut"];
type Payment = Schemas["PaymentOut"];
type User = Schemas["AdminUserOut"];
type Audit = Schemas["AuditOut"];
type Acceptance = Schemas["PolicyAcceptanceOut"];
type Stats = Schemas["AdminStatsOut"];

export default function OperationsPage() {
  const { me } = useRequireRole("admin");
  const [rev, setRev] = useState<Revenue | null>(null);
  const [pending, setPending] = useState<Tutor[]>([]);
  const [disputes, setDisputes] = useState<Dispute[]>([]);
  const [payments, setPayments] = useState<Payment[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [audit, setAudit] = useState<Audit[]>([]);
  const a = useAction();
  const [loadError, setLoadError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoadError(null);
    const all = Promise.all([
      api<Revenue>("/admin/revenue"),
      api<Tutor[]>("/admin/tutors?status=pending"),
      api<Dispute[]>("/admin/disputes"),
      api<Payment[]>("/admin/payments"),
      api<User[]>("/admin/users"),
      api<Audit[]>("/admin/audit"),
    ]);
    let r: Revenue, t: Tutor[], d: Dispute[], p: Payment[], u: User[], l: Audit[];
    try {
      [r, t, d, p, u, l] = await all;
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : String(e));
      return;
    }
    setRev(r);
    setPending(t);
    setDisputes(d);
    setPayments(p);
    setUsers(u);
    setAudit(l);
  }, []);
  useEffect(() => {
    if (me) void load();
  }, [me, load]);
  const toast = useToast();
  const act = (fn: () => Promise<unknown>, ok?: string) =>
    a.run(async () => {
      await fn();
      await load();
      if (ok) toast(ok);
    });

  if (!me) return <Skeleton lines={5} />;
  if (!rev) return loadError ? <LoadError error={loadError} onRetry={() => void load()} /> : <Skeleton lines={5} />;
  const openDisputes = disputes.filter((d) => d.status === "open");

  return (
    <div>
      <PageHeader
        title="Operations"
        lede={`Commission ${rev.fee_bps / 100}% · ${rev.payments_count} ${rev.payments_count === 1 ? "payment" : "payments"} · ${pending.length} ${pending.length === 1 ? "application" : "applications"} waiting`}
      />
      <ErrorText error={a.error} />

      <PlatformStats />

      {/* Revenue: one headline figure, the rest as a quiet ledger line. */}
      <section className="mb-12 grid gap-8 border-b border-rule pb-10 lg:grid-cols-[1fr_2fr]">
        <div>
          <div className="text-[13px] font-semibold text-muted">Platform fees earned</div>
          <div
            className={`tnum mt-1 font-serif text-[3rem] leading-none font-medium tracking-[-0.02em] ${rev.platform_fees_earned_cents ? "text-mastery" : "text-muted"}`}
            data-testid="stat-fees-earned"
          >
            {money(rev.platform_fees_earned_cents)}
          </div>
          <p className="mt-2 text-[13px] text-muted">From released sessions only.</p>
        </div>
        <dl className="tnum grid grid-cols-2 gap-x-8 gap-y-5 self-end sm:grid-cols-3">
          <Stat id="fees-pending" label="Fees on held payments" cents={rev.platform_fees_pending_cents} />
          <Stat id="held" label="Currently held" cents={rev.gross_held_cents} />
          <Stat id="payouts" label="Paid out to tutors" cents={rev.tutor_payouts_cents} />
          <Stat id="tips" label="Tips (to tutors)" cents={rev.tips_cents} />
          <Stat id="refunded" label="Refunded" cents={rev.refunded_cents} />
        </dl>
      </section>

      <div className="grid gap-12 lg:grid-cols-2 lg:gap-14">
        <Section title={`Tutor applications · ${pending.length}`}>
          {pending.length === 0 ? (
            <EmptyState>Every application has been reviewed.</EmptyState>
          ) : (
            <ul className="divide-y divide-rule" data-testid="tutor-applications">
              {pending.map((t) => (
                <li key={t.user_id} className="py-4">
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex min-w-0 items-center gap-2.5">
                      <Avatar name={t.display_name} />
                      <div className="min-w-0">
                        <div className="truncate font-semibold text-ink">{t.display_name}</div>
                        <div className="tnum text-[13px] text-muted">
                          {t.subjects.join(", ")} · {money(t.hourly_rate_cents)}/hr
                          {t.years_experience != null && ` · ${t.years_experience} yrs experience`}
                        </div>
                      </div>
                    </div>
                    <div className="flex shrink-0 gap-2">
                      <Button
                        disabled={a.pending}
                        onClick={() =>
                          act(
                            () => api(`/admin/tutors/${t.user_id}/approve`, { body: {} }),
                            `${t.display_name} approved`,
                          )
                        }
                      >
                        Approve
                      </Button>
                      <Button
                        variant="secondary"
                        disabled={a.pending}
                        onClick={() =>
                          act(() => api(`/admin/tutors/${t.user_id}/reject`, { body: {} }), "Application rejected")
                        }
                      >
                        Reject
                      </Button>
                    </div>
                  </div>
                  {t.bio && <p className="mt-2 pl-[38px] font-serif text-[15px] leading-relaxed text-ink-2">{t.bio}</p>}
                  <ApplicantDocuments tutorId={t.user_id} />
                </li>
              ))}
            </ul>
          )}
        </Section>

        <Section title={`Disputes · ${openDisputes.length} open`}>
          {disputes.length === 0 ? (
            <EmptyState>No disputes. Sessions are going smoothly.</EmptyState>
          ) : (
            <ul className="divide-y divide-rule">
              {disputes.map((d) => (
                <DisputeRow key={d.id} d={d} act={act} busy={a.pending} />
              ))}
            </ul>
          )}
        </Section>

        <TrustAdmin />

        <Section title="Payments" className="lg:col-span-2">
          {payments.length === 0 ? (
            <EmptyState>Payments appear here once students pay for sessions.</EmptyState>
          ) : (
            <div className="-mx-1 overflow-x-auto" tabIndex={0} role="region" aria-label="Payments table">
              <table className="tnum w-full min-w-[34rem] text-left text-[14px]">
                <thead className="text-[13px] text-muted">
                  <tr>
                    <th className="px-1 py-2 font-semibold">Session</th>
                    <th className="px-1 py-2 text-right font-semibold">Paid</th>
                    <th className="px-1 py-2 text-right font-semibold">Fee</th>
                    <th className="px-1 py-2 text-right font-semibold">Tutor</th>
                    <th className="px-1 py-2 pl-6 font-semibold">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-rule border-t border-rule">
                  {payments.map((p) => (
                    <tr key={p.id}>
                      <td className="px-1 py-2.5">
                        <Link
                          className="font-semibold text-tutor underline-offset-4 hover:underline"
                          href={`/tasks/${p.task_id}`}
                        >
                          {p.task_id.slice(0, 8)}
                        </Link>
                      </td>
                      <td className="px-1 py-2.5 text-right">{money(p.amount_cents)}</td>
                      <td className="px-1 py-2.5 text-right text-ink-2">{money(p.platform_fee_cents)}</td>
                      <td className="px-1 py-2.5 text-right text-ink-2">{money(p.tutor_net_cents)}</td>
                      <td className="px-1 py-2.5 pl-6">
                        <Badge status={p.status} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Section>

        <Section title={`People · ${users.length}`}>
          <ul className="divide-y divide-rule">
            {users.map((u) => (
              <li key={u.id} className="flex items-center justify-between gap-3 py-2.5">
                <span className="flex min-w-0 items-center gap-2.5">
                  <Avatar name={u.display_name} tone={u.role === "tutor" ? "tutor" : "muted"} />
                  <span className="min-w-0">
                    <span className="block truncate text-[15px] font-semibold text-ink">{u.display_name}</span>
                    <span className="text-[13px] text-muted capitalize">
                      {u.role}
                      {!u.is_active && <span className="text-danger"> · suspended</span>}
                    </span>
                  </span>
                </span>
                {u.id !== me.profile.id && (
                  <button
                    disabled={a.pending}
                    className={`shrink-0 rounded-[6px] px-2.5 py-1.5 text-[13px] font-semibold transition-colors ${
                      u.is_active
                        ? "text-muted hover:bg-danger-soft hover:text-danger"
                        : "text-tutor hover:bg-tutor-soft"
                    }`}
                    onClick={() =>
                      act(
                        () => api(`/admin/users/${u.id}/${u.is_active ? "suspend" : "reactivate"}`, { body: {} }),
                        u.is_active ? `${u.display_name} suspended` : `${u.display_name} reactivated`,
                      )
                    }
                  >
                    {u.is_active ? "Suspend" : "Reactivate"}
                  </button>
                )}
              </li>
            ))}
          </ul>
        </Section>

        <PolicyAcceptances />

        <Section title="Audit log">
          {audit.length === 0 ? (
            <EmptyState>Privileged actions are recorded here.</EmptyState>
          ) : (
            <ul className="divide-y divide-rule text-[14px]">
              {audit.map((l) => (
                <li key={l.id} className="flex items-baseline justify-between gap-3 py-2">
                  <span className="text-ink">{l.action}</span>
                  <time className="tnum shrink-0 text-[13px] text-muted">
                    {new Date(l.created_at).toLocaleString([], {
                      month: "short",
                      day: "numeric",
                      hour: "numeric",
                      minute: "2-digit",
                    })}
                  </time>
                </li>
              ))}
            </ul>
          )}
        </Section>
      </div>
    </div>
  );
}

function Stat({ id, label, cents }: { id: string; label: string; cents: number }) {
  return (
    <div>
      <dt className="text-[13px] text-muted">{label}</dt>
      <dd
        className={`mt-0.5 text-[1.25rem] font-semibold ${cents === 0 ? "text-muted" : "text-ink"}`}
        data-testid={`stat-${id}`}
      >
        {money(cents)}
      </dd>
    </div>
  );
}

function DisputeRow({
  d,
  act,
  busy,
}: {
  d: Dispute;
  act: (fn: () => Promise<unknown>) => Promise<unknown>;
  busy: boolean;
}) {
  const [note, setNote] = useState("");
  return (
    <li className="py-4 text-[14px]">
      <div className="flex items-center justify-between gap-3">
        <Link className="font-semibold text-tutor underline-offset-4 hover:underline" href={`/tasks/${d.task_id}`}>
          Session {d.task_id.slice(0, 8)}
        </Link>
        <Badge
          status={d.status === "open" ? "disputed" : "completed"}
          label={d.status === "open" ? "Open" : d.status.replace("resolved_", "Resolved · ")}
        />
      </div>
      <p className="mt-1.5 font-serif text-[16px] leading-relaxed text-ink">{d.reason}</p>
      <SessionRecordings taskId={d.task_id} />
      {d.status === "open" ? (
        <div className="mt-3 space-y-2">
          <input
            className={inputCls}
            placeholder="Resolution note"
            aria-label="Resolution note"
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <div className="flex flex-wrap gap-2">
            <Button
              disabled={busy || !note}
              onClick={() => act(() => api(`/admin/disputes/${d.id}/resolve`, { body: { outcome: "release", note } }))}
            >
              Release to tutor
            </Button>
            <Button
              variant="danger"
              disabled={busy || !note}
              onClick={() => act(() => api(`/admin/disputes/${d.id}/resolve`, { body: { outcome: "refund", note } }))}
            >
              Refund student
            </Button>
          </div>
        </div>
      ) : (
        <p className="mt-1 text-muted">{d.resolution_note}</p>
      )}
    </li>
  );
}

const DOC_LABEL: Record<string, string> = { resume: "Resume", qualification: "Qualification" };

/** The applicant's private uploads (resume, qualifications); each opens a short-lived link. */
function ApplicantDocuments({ tutorId }: { tutorId: string }) {
  const [docs, setDocs] = useState<Schemas["FileOut"][] | null>(null);
  const a = useAction();
  useEffect(() => {
    api<Schemas["FileOut"][]>(`/tutors/${tutorId}/documents`).then(setDocs, () => setDocs([]));
  }, [tutorId]);
  if (!docs) return null;
  return (
    <div className="mt-2 pl-[38px] text-[13px]" data-testid="applicant-documents">
      {docs.length === 0 ? (
        <span className="text-muted">No resume or documents uploaded</span>
      ) : (
        <ul className="flex flex-wrap gap-x-4 gap-y-1">
          {docs.map((d) => (
            <li key={d.id}>
              <button
                type="button"
                className="font-semibold text-tutor underline-offset-2 hover:underline"
                disabled={a.pending}
                onClick={() => {
                  // Open the tab during the click so pop-up blockers allow it, then point it at the link.
                  const tab = window.open("", "_blank");
                  void a.run(async () => {
                    try {
                      const { url } = await api<{ url: string }>(`/tutor-documents/${d.id}/download`);
                      if (tab) tab.location.href = url;
                      else window.location.href = url;
                    } catch (e) {
                      tab?.close();
                      throw e;
                    }
                  });
                }}
              >
                {DOC_LABEL[d.kind] ?? d.kind}: {d.filename}
              </button>
            </li>
          ))}
        </ul>
      )}
      <ErrorText error={a.error} />
    </div>
  );
}

const GUARDIAN_STATUS: Record<string, string> = {
  pending: "Waiting for the guardian to approve",
  verified: "Approved by the guardian from their own account",
  declined: "Declined by the guardian",
};

const POLICY_NAMES: Record<string, string> = {
  tutor_agreement: "Tutor Policy and Contractor Agreement",
  student_policy: "Student and Parent Policy",
};

const ACCEPTANCES_LIMIT = 5000; // matches GET /admin/policy-acceptances

/** A spreadsheet cell: quoted, and never read as a formula (names are user-typed). */
function csvCell(v: string) {
  const safe = /^\s*[=+\-@]|^[\t\r]/.test(v) ? `'${v}` : v;
  return `"${safe.replace(/"/g, '""')}"`;
}

/** Every policy acceptance on record (who, which policy and version, when), exportable as CSV. */
function PolicyAcceptances() {
  const [rows, setRows] = useState<Acceptance[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api<Acceptance[]>("/admin/policy-acceptances").then(setRows, (e: Error) => setError(e.message));
  }, []);

  const download = () => {
    const head = [
      "Accepted at (UTC)",
      "Full name",
      "Email",
      "Policy",
      "Version",
      "Accepted by",
      "Account",
      "Role",
      "Guardian approval",
      "Guardian decided at (UTC)",
      "Guardian account id",
    ];
    const lines = (rows ?? []).map((r) =>
      [
        r.accepted_at,
        r.full_name,
        r.email,
        POLICY_NAMES[r.policy] ?? r.policy,
        r.policy_version,
        r.accepted_by === "guardian" ? "Parent/guardian" : "Account holder",
        r.account_name,
        r.role,
        r.guardian_status ?? "",
        r.guardian_verified_at ?? "",
        r.guardian_verified_by ?? "",
      ]
        .map(csvCell)
        .join(","),
    );
    const csv = "\uFEFF" + [head.map(csvCell).join(","), ...lines].join("\r\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `policy-acceptances-${new Date().toISOString().slice(0, 10)}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <Section title={`Policy acceptances · ${rows?.length ?? "…"}`} className="lg:col-span-2">
      <div data-testid="policy-acceptances">
        {error ? (
          <ErrorText error={`Couldn't load policy acceptances: ${error}`} />
        ) : rows === null ? (
          <Skeleton lines={2} />
        ) : rows.length === 0 ? (
          <EmptyState>Every signed policy is recorded here.</EmptyState>
        ) : (
          <>
            <Button variant="secondary" onClick={download}>
              Download CSV
            </Button>
            <div className="mt-4 overflow-x-auto" tabIndex={0} role="region" aria-label="Policy acceptances table">
              <table className="w-full min-w-[40rem] text-left text-[14px]">
                <thead className="micro text-muted">
                  <tr>
                    <th className="py-2 pr-4 font-semibold">Name</th>
                    <th className="py-2 pr-4 font-semibold">Policy</th>
                    <th className="py-2 pr-4 font-semibold">Accepted by</th>
                    <th className="py-2 font-semibold">When</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-rule">
                  {rows.slice(0, 10).map((r) => (
                    <tr key={r.id}>
                      <td className="py-2 pr-4">
                        <span className="block font-semibold text-ink">{r.full_name}</span>
                        <span className="text-[13px] text-muted">{r.email}</span>
                      </td>
                      <td className="py-2 pr-4 text-ink-2">{POLICY_NAMES[r.policy] ?? r.policy}</td>
                      <td className="py-2 pr-4 text-ink-2">
                        {r.accepted_by === "guardian" ? `Parent/guardian of ${r.account_name}` : "Account holder"}
                        {r.guardian_status && (
                          <span className="block text-[13px] text-muted" data-testid="guardian-status">
                            {GUARDIAN_STATUS[r.guardian_status]}
                          </span>
                        )}
                      </td>
                      <td className="tnum py-2 text-[13px] whitespace-nowrap text-muted">
                        {new Date(r.accepted_at).toLocaleString([], {
                          year: "numeric",
                          month: "short",
                          day: "numeric",
                          hour: "numeric",
                          minute: "2-digit",
                        })}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {rows.length > 10 && (
              <p className="mt-3 text-[13px] text-muted">
                Showing the latest 10. The CSV has all {rows.length}
                {rows.length >= ACCEPTANCES_LIMIT
                  ? " (the most recent; ask for a full export if you need older ones)"
                  : ""}
                .
              </p>
            )}
          </>
        )}
      </div>
    </Section>
  );
}

/** Activity over the last 7 or 30 days. Read-only numbers from the API. */
function PlatformStats() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [days, setDays] = useState(7);
  const load = useCallback(async () => {
    setError(null);
    try {
      setStats(await api<Stats>("/admin/stats"));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  if (error) return <LoadError error={error} onRetry={() => void load()} />;
  if (!stats) return <Skeleton lines={2} />;
  const w = stats.windows.find((x) => x.days === days) ?? stats.windows[0];
  const signups = Object.values(w.signups).reduce((n, v) => n + v, 0);
  const items: [string, string, string, string?][] = [
    ["signups", "Sign-ups", String(signups), `${w.signups.student ?? 0} students · ${w.signups.tutor ?? 0} tutors`],
    ["tasks-posted", "Requests posted", String(w.tasks_posted)],
    ["sessions-completed", "Sessions completed", String(w.sessions_completed)],
    ["gross-paid", "Paid by students", money(w.gross_paid_cents)],
    ["window-fees", "Fees earned", money(w.platform_fees_cents)],
    ["window-refunded", "Refunded", money(w.refunded_cents)],
    [
      "disputes",
      "Disputes",
      `${w.disputes_opened} opened · ${w.disputes_resolved} resolved`,
      `${stats.disputes_open_now} open right now`,
    ],
  ];
  return (
    <section
      aria-labelledby="activity-heading"
      className="mb-12 border-b border-rule pb-10"
      data-testid="platform-stats"
    >
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <h2 id="activity-heading" className="text-[17px] font-semibold text-ink">
          Activity
        </h2>
        <div role="group" aria-label="Time window" className="flex rounded-[8px] border border-rule-strong p-0.5">
          {[7, 30].map((d) => (
            <button
              key={d}
              type="button"
              aria-pressed={days === d}
              onClick={() => setDays(d)}
              className={`min-h-10 rounded-[6px] px-3 text-[14px] font-semibold ${days === d ? "bg-ink text-white" : "text-muted hover:text-ink"}`}
            >
              Last {d} days
            </button>
          ))}
        </div>
      </div>
      <dl className="tnum grid grid-cols-2 gap-x-8 gap-y-5 sm:grid-cols-3 lg:grid-cols-4">
        {items.map(([id, label, value, hint]) => (
          <div key={id} className="min-w-0">
            <dt className="text-[13px] text-muted">{label}</dt>
            <dd className="mt-0.5 text-[18px] font-semibold text-ink" data-testid={`activity-${id}`}>
              {value}
            </dd>
            {hint && <dd className="text-[12px] text-muted">{hint}</dd>}
          </div>
        ))}
      </dl>
    </section>
  );
}
