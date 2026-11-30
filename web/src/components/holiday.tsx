"use client";

import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { holidayActive, sceneLayout } from "@/lib/holiday";

/**
 * December theme: an original pixel-art study room (fireplace, tree, snowy window) behind the
 * page. Art lives in /public/holiday (see LICENSES.md) and loads only while the theme is on.
 * Decorative only: fixed, behind content, hidden from pointer and screen readers, so it never
 * shifts layout. ~12 fps, stops while the tab is hidden, one still frame for reduced motion.
 */
export function HolidayTheme() {
  const path = usePathname();
  const [on, setOn] = useState(false);

  useEffect(() => {
    // Tests pin the date here instead of faking the whole clock (which would expire sign-in tokens).
    const pinned = (window as { __HOLIDAY_NOW__?: string }).__HOLIDAY_NOW__;
    const active = holidayActive(pinned ? new Date(pinned) : new Date(), path);
    setOn(active);
    const root = document.documentElement;
    if (active) root.dataset.holiday = "on";
    else delete root.dataset.holiday;
    return () => {
      delete root.dataset.holiday;
    };
  }, [path]);

  return on ? <HolidayScene /> : null;
}

type Scene = {
  width: number;
  height: number;
  focusX: number;
  fire: { x: number; y: number; w: number; h: number; frames: number };
  window: { x0: number; y0: number; x1: number; y1: number };
  stringLights: [number, number][];
  treeLights: [number, number][];
};

const FRAME_MS = 83; // ~12 fps: plenty for pixel art, light on the CPU
const STRING_COLORS = ["#ff5a5a", "#ffd25a", "#5ad2ff", "#7ae07a", "#ff9ad2"];
const TREE_COLORS = ["#fff4c0", "#ffd25a", "#ffb04a"];

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = reject;
    img.src = src;
  });
}

function HolidayScene() {
  const ref = useRef<HTMLCanvasElement>(null);
  const [box, setBox] = useState<{ s: number; left: number; top: number } | null>(null);
  const [animated, setAnimated] = useState(false);

  useEffect(() => {
    const place = () => setBox(sceneLayout(window.innerWidth, window.innerHeight));
    place();
    window.addEventListener("resize", place);
    return () => window.removeEventListener("resize", place);
  }, []);

  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    let cancelled = false;
    let timer = 0;
    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let cleanup = () => {};

    (async () => {
      const [scene, room, fire, glow] = await Promise.all([
        fetch("/holiday/scene.json").then((r) => r.json() as Promise<Scene>),
        loadImage("/holiday/room.png"),
        loadImage("/holiday/fire.png"),
        loadImage("/holiday/glow.png"),
      ]).catch(() => [null, null, null, null] as const);
      if (cancelled || !scene || !room || !fire || !glow) return;
      ctx.imageSmoothingEnabled = false;

      const win = scene.window;
      const flakes = Array.from({ length: 34 }, () => ({
        x: win.x0 + Math.random() * (win.x1 - win.x0),
        y: win.y0 + Math.random() * (win.y1 - win.y0),
        v: 4 + Math.random() * 7,
        p: Math.random() * 6.28,
      }));

      const draw = (t: number, still: boolean) => {
        ctx.drawImage(room, 0, 0);
        const f = scene.fire;
        const frame = still ? 0 : Math.floor(t / FRAME_MS) % f.frames;
        ctx.drawImage(fire, frame * f.w, 0, f.w, f.h, f.x, f.y, f.w, f.h);
        const flicker = still ? 0 : 0.12 * Math.sin(t / 650) + 0.06 * Math.sin(t / 170);
        ctx.globalAlpha = 0.85 + flicker;
        ctx.drawImage(glow, 0, 0);
        ctx.globalAlpha = 1;

        // Snow outside the window.
        ctx.fillStyle = "#eef3fb";
        for (const fl of flakes) {
          if (!still) {
            fl.y += fl.v * (FRAME_MS / 1000);
            fl.p += 0.05;
            if (fl.y > win.y1) {
              fl.y = win.y0;
              fl.x = win.x0 + Math.random() * (win.x1 - win.x0);
            }
          }
          const x = Math.round(fl.x + Math.sin(fl.p) * 1.5);
          if (x >= win.x0 && x <= win.x1) ctx.fillRect(x, Math.round(fl.y), 1, 1);
        }

        const bulb = (x: number, y: number, color: string, lit: boolean) => {
          ctx.fillStyle = color;
          ctx.globalAlpha = lit ? 1 : 0.35;
          ctx.fillRect(x, y, 1, 1);
          if (lit) {
            ctx.globalAlpha = 0.3;
            ctx.fillRect(x - 1, y, 1, 1);
            ctx.fillRect(x + 1, y, 1, 1);
            ctx.fillRect(x, y - 1, 1, 1);
            ctx.fillRect(x, y + 1, 1, 1);
          }
          ctx.globalAlpha = 1;
        };
        scene.stringLights.forEach(([x, y], i) =>
          bulb(x, y, STRING_COLORS[i % STRING_COLORS.length], still || Math.sin(t / 700 + i * 1.9) > -0.35),
        );
        scene.treeLights.forEach(([x, y], i) =>
          bulb(x, y, TREE_COLORS[i % TREE_COLORS.length], still || Math.sin(t / 430 + i * 2.7) > -0.2),
        );
      };

      const tick = () => {
        draw(performance.now(), false);
        timer = window.setTimeout(tick, FRAME_MS);
      };
      const run = () => {
        window.clearTimeout(timer);
        const still = motion.matches;
        setAnimated(!still);
        if (still) draw(0, true);
        else if (!document.hidden) tick();
      };
      run();
      document.addEventListener("visibilitychange", run);
      motion.addEventListener("change", run);
      cleanup = () => {
        document.removeEventListener("visibilitychange", run);
        motion.removeEventListener("change", run);
      };
    })();

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      cleanup();
    };
  }, []);

  return (
    <div
      aria-hidden
      data-testid="holiday-scene"
      data-animated={animated ? "true" : "false"}
      className="holiday-scene pointer-events-none fixed inset-0 -z-10 overflow-hidden"
    >
      <canvas
        ref={ref}
        width={320}
        height={180}
        className="absolute"
        style={
          box ? { left: box.left, top: box.top, width: 320 * box.s, height: 180 * box.s } : { visibility: "hidden" }
        }
      />
    </div>
  );
}
