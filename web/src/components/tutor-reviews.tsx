"use client";

import { useState } from "react";

import { Stars } from "@/components/ui";
import { api, type Schemas } from "@/lib/api";

type Review = Schemas["PublicReviewOut"];

/** Recent reviews on a tutor card: loaded only when the student opens them. */
export function TutorReviews({ tutorId, count }: { tutorId: string; count: number }) {
  const [reviews, setReviews] = useState<Review[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  if (count === 0) return null;

  const load = async () => {
    if (reviews) return;
    try {
      setReviews(await api<Review[]>(`/tutors/${tutorId}/reviews?limit=5`));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't load reviews");
    }
  };

  return (
    <details className="mt-3 text-[14px]" onToggle={(e) => e.currentTarget.open && void load()}>
      <summary className="cursor-pointer py-1 font-semibold text-tutor">
        Read {count === 1 ? "1 review" : `${count} reviews`}
      </summary>
      {error ? (
        <p className="mt-2 text-muted">{error}</p>
      ) : reviews === null ? (
        <p className="mt-2 text-muted">Loading…</p>
      ) : (
        <ul className="mt-2 space-y-3" aria-label="Recent reviews">
          {reviews.map((r) => (
            <li key={r.id} className="border-l-2 border-rule pl-3">
              <div className="flex items-center gap-2 text-[13px] text-muted">
                <Stars value={r.rating} />
                <span>{r.student_first_name || "A student"}</span>
                <span>{new Date(r.created_at).toLocaleDateString()}</span>
              </div>
              {r.comment && <p className="mt-1 text-ink-2 [overflow-wrap:anywhere]">{r.comment}</p>}
            </li>
          ))}
        </ul>
      )}
    </details>
  );
}
