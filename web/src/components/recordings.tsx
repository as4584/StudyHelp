"use client";

import { Video } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui";
import { api, ApiError, type Schemas } from "@/lib/api";

type Recording = Schemas["RecordingOut"];
type Link = Schemas["RecordingLinkOut"];

const minutes = (s: number | null | undefined) => (s == null ? "" : ` · ${Math.max(1, Math.round(s / 60))} min`);

/**
 * A session's call recordings. The API decides who may see them (the parties, a linked guardian
 * and admins) and hands out a playback link that works for five minutes.
 */
export function SessionRecordings({ taskId }: { taskId: string }) {
  const [items, setItems] = useState<Recording[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = async () => {
    setBusy(true);
    setError(null);
    try {
      setItems(await api<Recording[]>(`/tasks/${encodeURIComponent(taskId)}/recordings`));
    } catch (e) {
      setError(e instanceof ApiError && e.status === 404 ? "No recordings available." : "Couldn't load recordings.");
    } finally {
      setBusy(false);
    }
  };
  const watch = async (r: Recording) => {
    // Open the tab first (inside the click) so pop-up blockers allow it, then point it at the link.
    const tab = window.open("about:blank", "_blank");
    try {
      const l = await api<Link>(`/tasks/${encodeURIComponent(taskId)}/recordings/${encodeURIComponent(r.id)}/link`, {
        method: "POST",
      });
      if (tab) {
        tab.opener = null;
        tab.location.href = l.url;
      } else window.location.href = l.url;
    } catch {
      tab?.close();
      setError("Couldn't open the recording. Try again.");
    }
  };

  if (items === null) {
    return (
      <div className="mt-2">
        <Button variant="secondary" onClick={load} loading={busy}>
          <Video size={16} aria-hidden /> Session recordings
        </Button>
        {error && <p className="mt-1 text-[13px] text-muted">{error}</p>}
      </div>
    );
  }
  const ready = items.filter((r) => r.status === "complete");
  return (
    <div className="mt-2 text-[14px]" data-testid="session-recordings">
      {ready.length === 0 ? (
        <p className="text-muted">No recordings for this session.</p>
      ) : (
        <ul className="space-y-1.5">
          {ready.map((r) => (
            <li key={r.id} className="flex items-center justify-between gap-3">
              <span className="text-ink-2">
                {new Date(r.started_at).toLocaleString()}
                {minutes(r.duration_s)}
              </span>
              <Button variant="secondary" onClick={() => watch(r)}>
                Watch
              </Button>
            </li>
          ))}
        </ul>
      )}
      {error && <p className="mt-1 text-[13px] text-muted">{error}</p>}
    </div>
  );
}
