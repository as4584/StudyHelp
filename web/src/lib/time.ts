/** Time zone helpers. The API stores and sends UTC; we only ever format for display here. */

export function browserZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

export function formatWhen(iso: string, zone: string): string {
  return new Intl.DateTimeFormat(undefined, {
    weekday: "long",
    day: "numeric",
    month: "long",
    hour: "numeric",
    minute: "2-digit",
    timeZone: zone,
    timeZoneName: "short",
  }).format(new Date(iso));
}

export function formatDay(iso: string, zone: string): string {
  return new Intl.DateTimeFormat(undefined, { weekday: "long", day: "numeric", month: "short", timeZone: zone }).format(
    new Date(iso),
  );
}

export function formatTime(iso: string, zone: string): string {
  return new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit", timeZone: zone }).format(
    new Date(iso),
  );
}

/** Offset of `zone` from UTC at instant `ms`, in milliseconds. */
function offsetAt(ms: number, zone: string): number {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: zone,
    hourCycle: "h23",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).formatToParts(new Date(ms));
  const n = (t: string) => Number(parts.find((p) => p.type === t)?.value);
  const asUtc = Date.UTC(n("year"), n("month") - 1, n("day"), n("hour"), n("minute"), n("second"));
  return asUtc - Math.floor(ms / 1000) * 1000;
}

/** A "YYYY-MM-DDTHH:mm" wall-clock value in `zone` to the real instant (DST-aware). */
export function zonedToUtc(local: string, zone: string): Date {
  const [d, t] = local.split("T");
  const [y, mo, da] = d.split("-").map(Number);
  const [h, mi] = t.split(":").map(Number);
  const guess = Date.UTC(y, mo - 1, da, h, mi);
  let ms = guess - offsetAt(guess, zone);
  ms = guess - offsetAt(ms, zone); // second pass settles times near a DST change
  return new Date(ms);
}

const COMMON = [
  "UTC",
  "America/New_York",
  "America/Chicago",
  "America/Denver",
  "America/Los_Angeles",
  "America/Sao_Paulo",
  "Europe/London",
  "Europe/Paris",
  "Africa/Lagos",
  "Africa/Nairobi",
  "Asia/Dubai",
  "Asia/Kolkata",
  "Asia/Manila",
  "Asia/Tokyo",
  "Australia/Sydney",
];

/** Every zone this browser knows, or a short common list; always includes `current`. */
export function timeZones(current: string): string[] {
  let all: string[] = COMMON;
  try {
    const fn = (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf;
    if (fn) all = fn("timeZone");
  } catch {
    /* older browser: the common list */
  }
  return all.includes(current) ? all : [current, ...all];
}
