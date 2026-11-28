"use client";

import { NotebookPen } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { Button, ErrorText, Field, inputCls, Section, useAction } from "@/components/ui";
import { WhiteboardSnapshot } from "@/components/whiteboard";
import { api, type Schemas } from "@/lib/api";

type Recap = Schemas["RecapOut"];

// Matches the API: a recap can be written once the session is paid.
const WRITABLE = new Set(["paid", "delivered", "completed"]);

/** Bullet lines ("- like this") as a list; anything else as a paragraph. */
export function RecapText({ text }: { text: string }) {
  const lines = text
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);
  if (lines.length && lines.every((l) => l.startsWith("- ") || l.startsWith("• "))) {
    return (
      <ul className="list-disc space-y-1 pl-5 text-[15px] leading-relaxed text-ink">
        {lines.map((l, i) => (
          <li key={i}>{l.slice(2)}</li>
        ))}
      </ul>
    );
  }
  return <p className="text-[15px] leading-relaxed whitespace-pre-wrap text-ink">{text}</p>;
}

export function RecapView({ recap }: { recap: Recap }) {
  return (
    <div className="space-y-4">
      <div>
        <div className="micro mb-1.5 text-mastery">What we covered</div>
        <RecapText text={recap.topics} />
      </div>
      <div>
        <div className="micro mb-1.5 text-tutor">Next steps</div>
        <RecapText text={recap.next_steps} />
      </div>
    </div>
  );
}

/**
 * Session recap on the task page. The hired tutor drafts, edits and shares it; the student sees
 * it once shared, with a read-only picture of the saved whiteboard.
 */
export function RecapCard({ taskId, status, isTutor }: { taskId: string; status: string; isTutor: boolean }) {
  const [recap, setRecap] = useState<Recap | null | undefined>(undefined);
  const [topics, setTopics] = useState("");
  const [steps, setSteps] = useState("");
  const { pending, error, run } = useAction();

  const show = useCallback((r: Recap | null) => {
    setRecap(r);
    setTopics(r?.topics ?? "");
    setSteps(r?.next_steps ?? "");
  }, []);

  useEffect(() => {
    let live = true;
    api<Recap | null>(`/tasks/${taskId}/recap`)
      .then((r) => live && show(r))
      .catch(() => live && setRecap(null));
    return () => {
      live = false;
    };
  }, [taskId, show]);

  if (recap === undefined) return null;
  const canWrite = isTutor && WRITABLE.has(status) && (!recap || recap.can_edit);
  if (!recap && !canWrite) return null;

  const draft = () => run(async () => show(await api<Recap>(`/tasks/${taskId}/recap/generate`, { body: {} })));
  const save = (share: boolean) =>
    run(async () =>
      show(
        await api<Recap>(`/tasks/${taskId}/recap`, {
          method: "PUT",
          body: { topics: topics.trim(), next_steps: steps.trim(), share },
        }),
      ),
    );
  const filled = topics.trim().length > 0 && steps.trim().length > 0;

  return (
    <Section title="Session recap">
      <div className="rounded-[10px] border border-rule bg-sheet p-5" data-testid="session-recap">
        {recap && !canWrite ? (
          <RecapView recap={recap} />
        ) : !recap ? (
          <div className="space-y-3">
            <p className="text-[14px] text-muted">
              Write a short recap of what you covered and what to practise next. We can draft it from your chat for you
              to check.
            </p>
            <ErrorText error={error} />
            <div className="flex flex-wrap gap-2">
              <Button onClick={draft} loading={pending}>
                <NotebookPen size={17} aria-hidden /> Draft recap
              </Button>
              <Button variant="secondary" onClick={() => show({ ...EMPTY })}>
                Write it myself
              </Button>
            </div>
          </div>
        ) : (
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              void save(true);
            }}
          >
            <p className="text-[14px] text-muted">
              Only you can see this draft. Check it, then share it with your student.
            </p>
            <Field label="What we covered">
              <textarea
                className={`${inputCls} min-h-28`}
                maxLength={2000}
                value={topics}
                onChange={(e) => setTopics(e.target.value)}
              />
            </Field>
            <Field label="Next steps">
              <textarea
                className={`${inputCls} min-h-24`}
                maxLength={2000}
                value={steps}
                onChange={(e) => setSteps(e.target.value)}
              />
            </Field>
            <ErrorText error={error} />
            <div className="flex flex-wrap gap-2">
              <Button type="submit" disabled={!filled} loading={pending}>
                Share with student
              </Button>
              <Button type="button" variant="secondary" disabled={!filled || pending} onClick={() => void save(false)}>
                Save draft
              </Button>
              {recap.generated_by !== "" || recap.topics === "" ? (
                <Button type="button" variant="quiet" disabled={pending} onClick={() => void draft()}>
                  Redraft
                </Button>
              ) : null}
            </div>
          </form>
        )}
        {recap && recap.status === "shared" && <WhiteboardSnapshot taskId={taskId} />}
      </div>
    </Section>
  );
}

const EMPTY: Recap = {
  topics: "",
  next_steps: "",
  status: "draft",
  generated_by: "",
  updated_at: new Date(0).toISOString(),
  shared_at: null,
  can_edit: true,
};
