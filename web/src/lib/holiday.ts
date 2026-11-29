/**
 * Seasonal winter theme. On by default, but only between December 1 and January 6 (local time),
 * so it switches itself off after the holidays. Set NEXT_PUBLIC_HOLIDAY_THEME=off (or "0"/"false")
 * at build time to turn it off entirely.
 */
export function holidayFlagOn(flag: string | undefined = process.env.NEXT_PUBLIC_HOLIDAY_THEME): boolean {
  return !["off", "0", "false", "no"].includes((flag ?? "on").trim().toLowerCase());
}

export function inHolidayWindow(now: Date): boolean {
  const month = now.getMonth(); // 0 = January
  return month === 11 || (month === 0 && now.getDate() <= 6);
}

/** Pages that must stay visually clean (the live call, its video and whiteboard). */
const EXCLUDED = /^\/tasks\/[^/]+\/call/;

export function holidayActive(now: Date, path: string, flag?: string): boolean {
  return holidayFlagOn(flag) && inHolidayWindow(now) && !EXCLUDED.test(path);
}
