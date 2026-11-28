"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { useToast } from "@/components/toast";
import { BADGE_LABELS, Button, EmptyState, ErrorText, Section, Stars, useAction } from "@/components/ui";
import { api, type Schemas } from "@/lib/api";

type Tutor = Schemas["PublicTutorOut"];
type Review = Schemas["AdminReviewOut"];

/** Admin: verification badges for approved tutors, and hiding abusive reviews. */
export function TrustAdmin() {
  const [tutors, setTutors] = useState<Tutor[] | null>(null);
  const [reviews, setReviews] = useState<Review[] | null>(null);
  const a = useAction();
  const toast = useToast();

  const load = useCallback(async () => {
    const [t, r] = await Promise.all([api<Tutor[]>("/admin/tutors?status=approved"), api<Review[]>("/admin/reviews")]);
    setTutors(t);
    setReviews(r);
  }, []);
  useEffect(() => {
    load().catch((e) => a.setError(e instanceof Error ? e.message : String(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load]);

  const names = new Map((tutors ?? []).map((t) => [t.user_id, t.display_name]));

  const toggle = (t: Tutor, badge: string) =>
    a.run(async () => {
      const current = t.badges ?? [];
      const next = current.includes(badge) ? current.filter((b) => b !== badge) : [...current, badge];
      await api(`/admin/tutors/${t.user_id}/badges`, { method: "PUT", body: { badges: next } });
      await load();
      toast(`${t.display_name}: badges updated`);
    });

  return (
    <>
      <Section title="Verification badges">
        <ErrorText error={a.error} />
        {tutors === null ? null : tutors.length === 0 ? (
          <EmptyState>No approved tutors yet.</EmptyState>
        ) : (
          <ul className="divide-y divide-rule" data-testid="badge-admin">
            {tutors.map((t) => (
              <li key={t.user_id} className="py-3">
                <div className="font-semibold text-ink">{t.display_name}</div>
                <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1">
                  {Object.entries(BADGE_LABELS).map(([key, label]) => (
                    <label key={key} className="flex min-h-11 items-center gap-2 text-[14px] text-ink-2">
                      <input
                        type="checkbox"
                        className="size-4"
                        checked={(t.badges ?? []).includes(key)}
                        disabled={a.pending}
                        onChange={() => void toggle(t, key)}
                      />
                      {label}
                    </label>
                  ))}
                </div>
              </li>
            ))}
          </ul>
        )}
        <p className="mt-3 text-[13px] text-muted">
          Background checked matters most for tutors who teach students under 18.
        </p>
      </Section>

      <Section title="Reviews">
        {reviews === null ? null : reviews.length === 0 ? (
          <EmptyState>No reviews yet.</EmptyState>
        ) : (
          <ul className="divide-y divide-rule" data-testid="review-admin">
            {reviews.map((r) => (
              <li key={r.id} className="py-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2 text-[13px] text-muted">
                      <Stars value={r.rating} />
                      <span>for {names.get(r.tutor_id) ?? "a tutor"}</span>
                      <Link className="text-tutor underline-offset-4 hover:underline" href={`/tasks/${r.task_id}`}>
                        session
                      </Link>
                      {r.hidden_at && <span className="font-semibold text-attention">Hidden</span>}
                    </div>
                    {r.comment && <p className="mt-1 text-[14px] text-ink-2 [overflow-wrap:anywhere]">{r.comment}</p>}
                  </div>
                  <Button
                    variant="secondary"
                    className="shrink-0"
                    disabled={a.pending}
                    onClick={() =>
                      a.run(async () => {
                        await api(`/admin/reviews/${r.id}/${r.hidden_at ? "unhide" : "hide"}`, { body: {} });
                        await load();
                        toast(r.hidden_at ? "Review shown again" : "Review hidden");
                      })
                    }
                  >
                    {r.hidden_at ? "Show" : "Hide"}
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Section>
    </>
  );
}
