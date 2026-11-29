"use client";

import { useEffect, useState } from "react";

import { useToast } from "@/components/toast";
import { Button, ErrorText, Stars, inputCls, useAction } from "@/components/ui";
import { api, type Schemas } from "@/lib/api";

type Review = Schemas["ReviewOut"];

const WORDS = ["", "Poor", "Fair", "Good", "Great", "Excellent"];
export const REVIEW_MAX = 1000;

/**
 * After a session is complete, the student rates their tutor (1-5 stars and an optional note).
 * The API decides who may review and whether it can still be edited (24 hours after posting).
 */
export function ReviewPrompt({
  taskId,
  reviewed,
  tutorName,
}: {
  taskId: string;
  reviewed: boolean;
  tutorName: string;
}) {
  const a = useAction();
  const toast = useToast();
  const [review, setReview] = useState<Review | null>(null);
  const [editing, setEditing] = useState(!reviewed);
  const [rating, setRating] = useState(0);
  const [comment, setComment] = useState("");

  useEffect(() => {
    if (!reviewed) return;
    api<Review>(`/tasks/${taskId}/review`)
      .then((r) => {
        setReview(r);
        setRating(r.rating);
        setComment(r.comment);
      })
      .catch(() => undefined);
  }, [reviewed, taskId]);

  const canEdit = !!review?.editable_until && new Date(review.editable_until) > new Date();

  if (review && !editing) {
    return (
      <div className="enter space-y-2" data-testid="my-review">
        <p className="flex flex-wrap items-center gap-2 text-[15px] text-ink-2">
          <Stars value={review.rating} /> You rated this session. Thank you.
        </p>
        {review.comment && (
          <p className="font-serif text-[15px] text-ink-2 [overflow-wrap:anywhere]">“{review.comment}”</p>
        )}
        {canEdit && (
          <button
            type="button"
            className="min-h-11 text-[14px] font-semibold text-tutor underline-offset-4 hover:underline"
            onClick={() => setEditing(true)}
          >
            Edit your review
          </button>
        )}
      </div>
    );
  }
  if (reviewed && !review) return <p className="text-[15px] text-ink-2">You rated this session. Thank you.</p>;

  return (
    <form
      className="space-y-3"
      aria-label="Review your tutor"
      onSubmit={(e) => {
        e.preventDefault();
        if (!rating) {
          a.setError("Pick a star rating first.");
          return;
        }
        void a.run(async () => {
          const saved = await api<Review>(`/tasks/${taskId}/review`, {
            method: review ? "PUT" : "POST",
            body: { rating, comment },
          });
          setReview(saved);
          setEditing(false);
          toast(review ? "Your review is updated" : "Thanks! Your review is saved");
        });
      }}
    >
      <fieldset>
        <legend className="mb-2 text-[15px] font-semibold text-ink">How was your session with {tutorName}?</legend>
        <div className="flex gap-1" role="radiogroup" aria-label="Star rating">
          {[1, 2, 3, 4, 5].map((n) => (
            <button
              key={n}
              type="button"
              role="radio"
              aria-checked={rating === n}
              aria-label={`${n} ${n === 1 ? "star" : "stars"}, ${WORDS[n]}`}
              className="flex size-11 items-center justify-center rounded-[8px] hover:bg-sunken"
              onClick={() => setRating(n)}
            >
              <svg
                viewBox="0 0 20 20"
                className={`size-7 ${n <= rating ? "fill-attention-mark" : "fill-none stroke-muted"}`}
                aria-hidden
              >
                <path d="M10 1.5l2.6 5.4 5.9.8-4.3 4.1 1 5.8L10 14.9l-5.2 2.7 1-5.8L1.5 7.7l5.9-.8z" />
              </svg>
            </button>
          ))}
        </div>
        {rating > 0 && <p className="mt-1 text-[13px] text-muted">{WORDS[rating]}</p>}
      </fieldset>
      <textarea
        className={inputCls}
        placeholder="What helped most? (optional)"
        aria-label="Review comment (optional)"
        maxLength={REVIEW_MAX}
        value={comment}
        onChange={(e) => setComment(e.target.value)}
      />
      <p className="text-right text-[12px] text-muted">
        {comment.length}/{REVIEW_MAX}
      </p>
      <ErrorText error={a.error} />
      <Button type="submit" variant="secondary" className="w-full" disabled={a.pending} loading={a.pending}>
        {review ? "Save changes" : "Submit review"}
      </Button>
      {!review && <p className="text-[12px] text-muted">You can edit your review for 24 hours after posting.</p>}
    </form>
  );
}
