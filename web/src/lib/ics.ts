/** "Add to calendar": a standard .ics file built in the browser from the session's UTC times. */

type IcsSession = { task_id: string; starts_at: string; ends_at: string };

const stamp = (iso: string) =>
  new Date(iso)
    .toISOString()
    .replace(/[-:]/g, "")
    .replace(/\.\d{3}/, "");

/** Escape text per RFC 5545 (backslash, semicolon, comma, newline). */
const esc = (s: string) => s.replace(/[\\;,]/g, (c) => `\\${c}`).replace(/\r?\n/g, "\\n");

export function buildIcs(session: IcsSession, title: string, withName: string, origin: string): string {
  const url = `${origin}/tasks/${session.task_id}/call`;
  return [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//StudyHelp//Sessions//EN",
    "CALSCALE:GREGORIAN",
    "METHOD:PUBLISH",
    "BEGIN:VEVENT",
    `UID:session-${session.task_id}@studyhelp`,
    `DTSTAMP:${stamp(new Date().toISOString())}`,
    `DTSTART:${stamp(session.starts_at)}`,
    `DTEND:${stamp(session.ends_at)}`,
    `SUMMARY:${esc(`Tutoring session: ${title}`)}`,
    `DESCRIPTION:${esc(`With ${withName}. Join the call: ${url}`)}`,
    `URL:${url}`,
    "BEGIN:VALARM",
    "TRIGGER:-PT15M",
    "ACTION:DISPLAY",
    "DESCRIPTION:Tutoring session in 15 minutes",
    "END:VALARM",
    "END:VEVENT",
    "END:VCALENDAR",
    "",
  ].join("\r\n");
}

export function downloadIcs(session: IcsSession, title: string, withName: string) {
  const blob = new Blob([buildIcs(session, title, withName, window.location.origin)], {
    type: "text/calendar;charset=utf-8",
  });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "study-session.ics";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
