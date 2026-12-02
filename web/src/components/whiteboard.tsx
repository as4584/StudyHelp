"use client";

import "@excalidraw/excalidraw/index.css";

import type { ExcalidrawElement } from "@excalidraw/excalidraw/element/types";
import type { BinaryFiles, ExcalidrawImperativeAPI } from "@excalidraw/excalidraw/types";
import { Download, PenLine, X } from "lucide-react";
import type { RemoteParticipant, Room } from "livekit-client";
import dynamic from "next/dynamic";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { Button } from "@/components/ui";
import { api, ApiError, sendOnUnload, type Schemas } from "@/lib/api";
import { supabase } from "@/lib/supabase";

type Board = Schemas["WhiteboardOut"];
type Elements = readonly ExcalidrawElement[];
type Scene = { elements?: Elements; files?: BinaryFiles };

// Excalidraw touches window/canvas on import: browser only.
const Excalidraw = dynamic(async () => (await import("@excalidraw/excalidraw")).Excalidraw, {
  ssr: false,
  loading: () => <p className="p-6 text-[14px] text-muted">Loading the whiteboard…</p>,
});

const TOPIC = "whiteboard";
const SAVE_DELAY_MS = 1200;
// Checks are cheap (the API leaves the scene out when nothing changed), so poll briskly while the
// tab is visible; this is how changes arrive outside a call, and how big images arrive in one.
const POLL_MS = 2000;
const RETRY_MS = 5000;
const MAX_LIVE_BYTES = 60_000; // bigger changes reach the other side through the saved copy

type LiveMsg = { elements?: Elements; files?: BinaryFiles; saved?: number };

/** File ids that image elements in this list point at. */
const fileIdsOf = (els: Elements) => els.flatMap((e) => (e.type === "image" && e.fileId ? [e.fileId as string] : []));

/** Union by element id; the higher Excalidraw `version` wins (ties keep ours). */
function merge(ours: Elements, theirs: Elements): ExcalidrawElement[] {
  const byId = new Map(ours.map((e) => [e.id, e]));
  for (const e of theirs) {
    const mine = byId.get(e.id);
    if (!mine || e.version > mine.version) byId.set(e.id, e);
  }
  return [...byId.values()];
}

const signature = (els: Elements) => els.map((e) => `${e.id}:${e.version}`).join(",");

/**
 * The shared board itself, as a full-screen dialog. In a call, strokes go straight to the other
 * person over the LiveKit data channel; the scene is also saved to the API (optimistic version
 * check) so it survives reloads and works outside a call, where we poll for the other side's saves.
 */
export function WhiteboardDialog({
  taskId,
  room,
  onClose,
}: {
  taskId: string;
  room?: Room | null;
  onClose: () => void;
}) {
  const [initial, setInitial] = useState<Scene | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<"saved" | "saving" | "offline">("saved");
  const [readOnly, setReadOnly] = useState(false);
  const frozen = useRef(false);
  const excal = useRef<ExcalidrawImperativeAPI | null>(null);
  const version = useRef(0);
  const lastSig = useRef("");
  const sent = useRef(new Map<string, number>()); // element id -> version already broadcast
  const sentFiles = useRef(new Set<string>()); // image file ids the other side already has
  const urgent = useRef(false); // a new image is waiting: save now and tell the other side
  const dirty = useRef(false);
  const applying = useRef(false);
  const failed = useRef(false); // last save didn't reach the API (offline, server blip)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const received = useRef(new Set<string>()); // image file ids that arrived from the other side
  const roomRef = useRef(room); // read inside save() without re-creating it when the call starts
  useEffect(() => {
    roomRef.current = room;
  }, [room]);

  const apply = useCallback((theirs: Elements, files?: BinaryFiles) => {
    const ex = excal.current;
    if (!ex) return;
    if (files) {
      ex.addFiles(Object.values(files));
      for (const id of Object.keys(files)) {
        sentFiles.current.add(id);
        received.current.add(id);
      }
      // For tests and debugging: how many images have arrived from the other side.
      dialogRef.current?.setAttribute("data-received-images", String(received.current.size));
    }
    const next = merge(ex.getSceneElementsIncludingDeleted(), theirs);
    for (const e of theirs) sent.current.set(e.id, e.version);
    applying.current = true;
    ex.updateScene({ elements: next });
    lastSig.current = signature(next);
    applying.current = false;
  }, []);

  const save = useCallback(async (): Promise<void> => {
    const ex = excal.current;
    if (!ex || frozen.current) return;
    dirty.current = false;
    setStatus("saving");
    const scene = { elements: ex.getSceneElementsIncludingDeleted(), files: ex.getFiles() };
    try {
      const b = await api<Board>(`/tasks/${taskId}/whiteboard`, {
        method: "PUT",
        body: { scene, base_version: version.current },
      });
      version.current = b.version;
      failed.current = false;
      setError(null);
      if (urgent.current) {
        // An image too big for the data channel just saved: tell the other side to fetch it now
        // instead of waiting for their next check.
        urgent.current = false;
        const ping = new TextEncoder().encode(JSON.stringify({ saved: b.version } satisfies LiveMsg));
        roomRef.current?.localParticipant.publishData(ping, { reliable: true, topic: TOPIC }).catch(() => undefined);
      }
      setStatus(dirty.current ? "saving" : "saved");
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.code !== "version_conflict") {
        // The session changed state (e.g. a dispute was opened): the board is now read-only.
        frozen.current = true;
        dirty.current = false;
        setReadOnly(true);
        setStatus("saved");
        return;
      }
      if (e instanceof ApiError && e.status === 409) {
        // The other person saved first: take their changes in, then save the union.
        const b = await api<Board>(`/tasks/${taskId}/whiteboard`).catch(() => null);
        if (b) {
          const s = (b.scene ?? {}) as Scene;
          apply(s.elements ?? [], s.files);
          version.current = b.version;
          return save();
        }
      }
      dirty.current = true;
      setStatus("offline");
      if (e instanceof ApiError && e.status === 413) setError("The board is too big to save. Remove some images.");
      // Too big won't fix itself: wait for the next edit. Anything else is retried below.
      else failed.current = true;
    }
  }, [taskId, apply]);

  // Fetch the saved board if it is newer than ours (the scene only comes back when it is).
  const pull = useCallback(async () => {
    if (dirty.current) return;
    const b = await api<Board>(`/tasks/${taskId}/whiteboard?since=${version.current}`).catch(() => null);
    if (!b) return;
    frozen.current = !!b.read_only;
    setReadOnly(!!b.read_only);
    if (b.version > version.current && b.scene && !dirty.current) {
      const s = b.scene as Scene;
      apply(s.elements ?? [], s.files);
      version.current = b.version;
    }
  }, [taskId, apply]);

  // Load the saved scene before mounting the canvas.
  useEffect(() => {
    let live = true;
    api<Board>(`/tasks/${taskId}/whiteboard`)
      .then((b) => {
        if (!live) return;
        version.current = b.version;
        frozen.current = !!b.read_only;
        setReadOnly(!!b.read_only);
        const s = (b.scene ?? {}) as Scene;
        lastSig.current = signature(s.elements ?? []);
        for (const e of s.elements ?? []) sent.current.set(e.id, e.version);
        for (const id of Object.keys(s.files ?? {})) sentFiles.current.add(id);
        setInitial(s);
      })
      .catch(() => live && setError("This whiteboard isn't available to you."));
    return () => {
      live = false;
    };
  }, [taskId]);

  // Live strokes from the other person in the call.
  useEffect(() => {
    if (!room) return;
    const onData = (payload: Uint8Array, _p?: RemoteParticipant, _k?: unknown, topic?: string) => {
      if (topic !== TOPIC) return;
      try {
        const msg = JSON.parse(new TextDecoder().decode(payload)) as LiveMsg;
        if (Array.isArray(msg.elements)) apply(msg.elements, msg.files);
        if (typeof msg.saved === "number" && msg.saved > version.current) void pull();
      } catch {
        // Not ours or truncated: the saved copy will catch us up.
      }
    };
    room.on("dataReceived", onData);
    return () => {
      room.off("dataReceived", onData);
    };
  }, [room, apply, pull]);

  // Pick up the other side's saves (outside a call this is the only way they arrive).
  useEffect(() => {
    if (!initial) return;
    let busy = false;
    const tick = async () => {
      if (busy || document.hidden) return;
      busy = true;
      await pull();
      busy = false;
    };
    const t = setInterval(tick, POLL_MS);
    document.addEventListener("visibilitychange", tick);
    return () => {
      clearInterval(t);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [initial, pull]);

  // Reload or tab close inside the save delay: React never unmounts, so the close-time flush
  // doesn't run. Send the pending scene with a keepalive request (needs the token in hand).
  const token = useRef<string | undefined>(undefined);
  useEffect(() => {
    const sb = supabase();
    void sb.auth.getSession().then(({ data }) => (token.current = data.session?.access_token));
    const { data } = sb.auth.onAuthStateChange((_e, s) => (token.current = s?.access_token));
    const flush = () => {
      const ex = excal.current;
      if (!dirty.current || !ex) return;
      if (timer.current) clearTimeout(timer.current);
      const scene = { elements: ex.getSceneElementsIncludingDeleted(), files: ex.getFiles() };
      if (sendOnUnload(`/tasks/${taskId}/whiteboard`, "PUT", { scene, base_version: version.current }, token.current))
        dirty.current = false;
    };
    window.addEventListener("pagehide", flush);
    return () => {
      window.removeEventListener("pagehide", flush);
      data.subscription.unsubscribe();
    };
  }, [taskId]);

  // A save that failed (offline, blip) is retried when the connection returns and on each poll,
  // so the board saves without the person having to draw again.
  useEffect(() => {
    const retry = () => {
      if (failed.current && dirty.current && navigator.onLine) void save();
    };
    window.addEventListener("online", retry);
    const t = setInterval(retry, RETRY_MS);
    return () => {
      window.removeEventListener("online", retry);
      clearInterval(t);
    };
  }, [save]);

  // Flush a pending save on close; lock page scroll while open.
  useEffect(() => {
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    closeRef.current?.focus();
    return () => {
      document.body.style.overflow = prev;
      if (timer.current) clearTimeout(timer.current);
      if (dirty.current) void save();
    };
  }, [save]);

  const onChange = (els: Elements) => {
    if (applying.current) return;
    const sig = signature(els);
    if (sig === lastSig.current) return; // selection, scroll, zoom: nothing to share
    lastSig.current = sig;
    const changed = els.filter((e) => sent.current.get(e.id) !== e.version);
    for (const e of changed) sent.current.set(e.id, e.version);
    // Images: send the file with the element that shows it. Excalidraw may add the element a
    // moment before its file; it bumps the element again once the file is in, so we retry then.
    const all = excal.current?.getFiles() ?? {};
    const newFiles: BinaryFiles = {};
    for (const id of fileIdsOf(changed)) if (!sentFiles.current.has(id) && all[id]) newFiles[id] = all[id];
    const hasNewFiles = Object.keys(newFiles).length > 0;
    let delivered = false;
    if (room && changed.length) {
      const msg: LiveMsg = hasNewFiles ? { elements: changed, files: newFiles } : { elements: changed };
      let bytes = new TextEncoder().encode(JSON.stringify(msg));
      if (bytes.length > MAX_LIVE_BYTES && hasNewFiles) {
        // Too big to go live: send the strokes now, the image through an immediate save.
        bytes = new TextEncoder().encode(JSON.stringify({ elements: changed }));
      } else delivered = hasNewFiles;
      if (bytes.length <= MAX_LIVE_BYTES) {
        room.localParticipant.publishData(bytes, { reliable: true, topic: TOPIC }).catch(() => undefined);
      }
    }
    for (const id of Object.keys(newFiles)) sentFiles.current.add(id);
    dirty.current = true;
    setStatus("saving");
    if (timer.current) clearTimeout(timer.current);
    if (hasNewFiles && !delivered) {
      // The other side only gets this image from the saved copy: save straight away.
      urgent.current = true;
      void save();
    } else timer.current = setTimeout(() => void save(), SAVE_DELAY_MS);
  };

  const exportPng = async () => {
    const ex = excal.current;
    if (!ex) return;
    const { exportToBlob } = await import("@excalidraw/excalidraw");
    const blob = await exportToBlob({
      elements: ex.getSceneElements(),
      appState: { ...ex.getAppState(), exportBackground: true },
      files: ex.getFiles(),
      mimeType: "image/png",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `whiteboard-${new Date().toISOString().slice(0, 10)}.png`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  // Portal to <body>: the December theme blurs page sections, and a blur makes "fixed" children
  // size to that section instead of the screen (board spilled sideways and strokes missed).
  return createPortal(
    <div
      ref={dialogRef}
      role="dialog"
      aria-modal="true"
      aria-label="Shared whiteboard"
      className="fixed inset-0 z-50 flex flex-col overflow-hidden bg-white"
      data-testid="whiteboard"
    >
      <div
        className="flex flex-wrap items-center justify-between gap-2 border-b border-rule bg-sheet px-3 py-2"
        onKeyDown={(e) => e.key === "Escape" && onClose()}
      >
        <div className="flex min-w-0 items-center gap-2">
          <span className="font-semibold text-ink">Whiteboard</span>
          <span className="text-[13px] text-muted" role="status" data-testid="whiteboard-status">
            {readOnly
              ? "View only while the dispute is reviewed"
              : status === "saved"
                ? "Saved"
                : status === "saving"
                  ? "Saving…"
                  : "Not saved yet"}
          </span>
        </div>
        <div className="flex gap-2">
          <Button variant="secondary" onClick={exportPng} disabled={!initial} aria-label="Save as image">
            <Download size={17} aria-hidden />
            <span className="hidden sm:inline">Save as image</span>
          </Button>
          <Button ref={closeRef} variant="secondary" onClick={onClose} aria-label="Close whiteboard">
            <X size={17} aria-hidden />
            <span className="hidden sm:inline">Close</span>
          </Button>
        </div>
      </div>
      {error && <p className="px-4 py-3 text-[14px] text-danger">{error}</p>}
      <div className="relative min-h-0 w-full flex-1">
        {initial && (
          <Excalidraw
            excalidrawAPI={(a) => {
              excal.current = a;
            }}
            initialData={{
              elements: initial.elements ?? [],
              files: initial.files,
              appState: { viewBackgroundColor: "#ffffff" },
            }}
            viewModeEnabled={readOnly}
            onChange={(els) => onChange(els)}
            UIOptions={{ canvasActions: { loadScene: false, saveToActiveFile: false, export: false } }}
          />
        )}
      </div>
    </div>,
    document.body,
  );
}

/** A "Whiteboard" button that opens the shared board, and returns focus to itself on close. */
export function WhiteboardButton({
  taskId,
  room,
  variant = "secondary",
  onOpen,
}: {
  taskId: string;
  room?: Room | null;
  variant?: "primary" | "secondary";
  /** Called as the board opens (the call page hides its chat sheet on phones). */
  onOpen?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const btn = useRef<HTMLButtonElement>(null);
  const wasOpen = useRef(false);
  const openerId = useId();
  // Return focus once the board is really gone (after React has removed it), not on a timer that
  // can fire before the board's own teardown and lose the race to it.
  useEffect(() => {
    if (open) {
      wasOpen.current = true;
      return;
    }
    if (!wasOpen.current) return;
    wasOpen.current = false;
    // The drawing library can still move focus while it tears down, so try again a few times, but
    // only while focus has nowhere useful to be (never pull it off something the person chose).
    // The page can re-render and replace the button while the board is open, so look it up again
    // rather than trusting a reference to a button that may no longer be on the page.
    const target = () =>
      btn.current?.isConnected
        ? btn.current
        : document.querySelector<HTMLButtonElement>(`[data-whiteboard-opener="${openerId}"]`);
    const back = () => {
      const a = document.activeElement;
      const b = target();
      if (b && (!a || a === document.body || a === b)) b.focus();
    };
    target()?.focus();
    // On a slow device the library can take seconds to finish; keep checking for a while.
    const tick = window.setInterval(back, 100);
    const stop = window.setTimeout(() => window.clearInterval(tick), 5000);
    return () => {
      window.clearInterval(tick);
      window.clearTimeout(stop);
    };
  }, [open]);
  return (
    <>
      <Button
        ref={btn}
        data-whiteboard-opener={openerId}
        variant={variant}
        onClick={() => {
          onOpen?.();
          setOpen(true);
        }}
      >
        <PenLine size={17} aria-hidden /> Whiteboard
      </Button>
      {open && <WhiteboardDialog taskId={taskId} room={room} onClose={() => setOpen(false)} />}
    </>
  );
}

/**
 * The saved board as a still picture (read-only): no canvas, no editing, nothing sent back.
 * Shown as an <img> (scripts in an image never run). Renders nothing when the board was never
 * used or isn't available to the viewer.
 */
export function WhiteboardSnapshot({ taskId }: { taskId: string }) {
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    let url: string | null = null;
    void (async () => {
      try {
        const b = await api<Board>(`/tasks/${taskId}/whiteboard`);
        const s = (b.scene ?? {}) as Scene;
        const elements = (s.elements ?? []).filter((e) => !e.isDeleted);
        if (!elements.length) return;
        const { exportToSvg } = await import("@excalidraw/excalidraw");
        const svg = await exportToSvg({
          elements,
          appState: { exportBackground: true, viewBackgroundColor: "#ffffff" },
          files: s.files ?? null,
        });
        url = URL.createObjectURL(new Blob([svg.outerHTML], { type: "image/svg+xml" }));
        if (live) setSrc(url);
      } catch {
        // No board for this viewer, or it couldn't be drawn: the recap stands on its own.
      }
    })();
    return () => {
      live = false;
      if (url) URL.revokeObjectURL(url);
    };
  }, [taskId]);
  if (!src) return null;
  return (
    <figure className="mt-5 border-t border-rule pt-4" data-testid="whiteboard-snapshot">
      <figcaption className="micro mb-2 text-muted">From the whiteboard</figcaption>
      {/* eslint-disable-next-line @next/next/no-img-element -- a local blob, not an optimizable asset */}
      <img
        src={src}
        alt="Saved whiteboard from this session"
        className="max-h-[360px] w-full rounded-[8px] border border-rule bg-white object-contain"
      />
    </figure>
  );
}

// Matches the API: the board opens once the session is paid and stays available afterwards.
const OPEN = new Set(["paid", "delivered", "completed", "disputed"]);

/** Task-page entry point for the hired student and tutor. */
export function WhiteboardCard({ taskId, status }: { taskId: string; status: string }) {
  if (!OPEN.has(status)) return null;
  return (
    <div className="flex flex-wrap items-center justify-between gap-4 rounded-[10px] border border-rule bg-sheet p-5">
      <div className="min-w-0">
        <div className="font-semibold text-ink">Shared whiteboard</div>
        <p className="mt-1 text-[14px] text-muted">Sketch and work problems out together, live.</p>
      </div>
      <WhiteboardButton taskId={taskId} />
    </div>
  );
}
