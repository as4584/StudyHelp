"use client";

import { LifeBuoy } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { useRequireRole } from "@/components/auth";
import { Button, EmptyState, ErrorText, Skeleton, useAction } from "@/components/ui";
import { api } from "@/lib/api";

type Row = { id: string; subject: string; preview: string; questions: number; last_asked_at: string };

/** "My questions": the student's own past conversations with the study assistant. */
export default function QuestionHistoryPage() {
  const { me } = useRequireRole("student");
  const router = useRouter();
  const [rows, setRows] = useState<Row[] | null>(null);
  const [failed, setFailed] = useState(false);
  const act = useAction();

  const load = useCallback(() => {
    setFailed(false);
    api<Row[]>("/ai/chats").then(setRows, () => setFailed(true));
  }, []);
  // Load once the student is known. Depending on `me` itself would reload (and wipe a shown error)
  // every time the sign-in object is refreshed.
  const ready = !!me;
  useEffect(() => {
    if (ready) load();
  }, [ready, load]);

  const askTutor = (id: string) =>
    act.run(async () => {
      const d = await api<{ subject: string; title: string; description: string }>(`/ai/chats/${id}/escalate`, {
        body: {},
      });
      router.push(`/student/tasks/new?${new URLSearchParams(d).toString()}`);
    });

  if (!me) return <Skeleton lines={4} />;
  return (
    <div className="mx-auto max-w-[44rem]">
      <div className="flex items-baseline justify-between gap-3">
        <h1 className="font-serif text-[2rem] font-medium tracking-[-0.02em]">My questions</h1>
        <Link className="tap font-semibold text-tutor underline-offset-4 hover:underline" href="/assistant">
          Ask something new
        </Link>
      </div>
      <p className="mt-2 text-[15px] text-ink-2">Pick up where you left off, or ask a live tutor about one.</p>
      <ErrorText error={act.error} />
      <div className="mt-6" data-testid="question-history">
        {failed ? (
          <EmptyState action={<Button onClick={load}>Try again</Button>}>
            We couldn&apos;t load your questions.
          </EmptyState>
        ) : rows === null ? (
          <Skeleton lines={4} />
        ) : rows.length === 0 ? (
          <EmptyState
            action={
              <Link className="tap font-semibold text-tutor underline" href="/assistant">
                Ask your first question
              </Link>
            }
          >
            Nothing here yet. Questions you ask the study assistant will show up here.
          </EmptyState>
        ) : (
          <ul className="divide-y divide-rule border-y border-rule">
            {rows.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center justify-between gap-3 py-4">
                <Link
                  className="min-w-0 flex-1"
                  href={`/assistant?chat=${r.id}&subject=${encodeURIComponent(r.subject)}`}
                >
                  <span className="micro text-muted">
                    {r.subject || "General"} · {new Date(r.last_asked_at).toLocaleDateString()}
                    {r.questions > 1 ? ` · ${r.questions} questions` : ""}
                  </span>
                  <span className="mt-1 block font-serif text-[1.15rem] leading-snug text-ink">{r.preview}</span>
                </Link>
                <Button variant="secondary" disabled={act.pending} onClick={() => askTutor(r.id)}>
                  <LifeBuoy size={16} strokeWidth={1.9} aria-hidden /> Ask a tutor
                </Button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
