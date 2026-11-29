"use client";

import { useEffect, useRef } from "react";

/** Fired on window when the user's total unread count changes (see the nav's unread check). */
export const UNREAD_EVENT = "gsht:unread-changed";

/** Poll interval for the unread check while the tab is visible; hidden tabs don't poll. */
export const UNREAD_POLL_MS = 8_000;

/** Run `cb` whenever the unread count changes, so per-task counts on a desk stay in step. */
export function useOnUnreadChange(cb: () => void) {
  const ref = useRef(cb);
  useEffect(() => {
    ref.current = cb;
  });
  useEffect(() => {
    const on = () => ref.current();
    window.addEventListener(UNREAD_EVENT, on);
    return () => window.removeEventListener(UNREAD_EVENT, on);
  }, []);
}
