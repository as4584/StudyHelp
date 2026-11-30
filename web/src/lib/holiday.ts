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

/**
 * Where the 320x180 pixel scene sits on a viewport: a whole-number scale (crisp pixels), large
 * enough to cover the screen but never so large that the fireplace and tree (about 150 scene px
 * around FOCUS_X) stop fitting side by side. Horizontally it centres on that focal point.
 */
export const SCENE_W = 320;
export const SCENE_H = 180;
const FOCUS_X = 222;
const FOCUS_SPAN = 150;

export function sceneLayout(vw: number, vh: number): { s: number; left: number; top: number } {
  const cover = Math.max(Math.ceil(vw / SCENE_W), Math.ceil(vh / SCENE_H), 1);
  const fit = Math.max(1, Math.floor(vw / FOCUS_SPAN));
  const s = Math.min(cover, fit);
  const w = SCENE_W * s;
  const h = SCENE_H * s;
  const left = Math.round(Math.min(0, Math.max(vw - w, vw / 2 - FOCUS_X * s)));
  const top = Math.round((vh - h) / 2);
  return { s, left, top };
}

export function holidayActive(now: Date, path: string, flag?: string): boolean {
  return holidayFlagOn(flag) && inHolidayWindow(now) && !EXCLUDED.test(path);
}
