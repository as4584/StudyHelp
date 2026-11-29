"use client";

import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { holidayActive } from "@/lib/holiday";

/**
 * Turns the winter theme on (a data attribute the stylesheet keys off) and draws a light snowfall
 * behind the page. Decorative only: fixed, behind content, ignored by pointer and screen readers, so
 * it never shifts layout. Snow is skipped for reduced motion and pauses while the tab is hidden.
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

  return on ? <Snowfall /> : null;
}

type Flake = { x: number; y: number; r: number; speed: number; drift: number; phase: number };

function Snowfall() {
  const ref = useRef<HTMLCanvasElement>(null);
  const [motionOk, setMotionOk] = useState(false);

  useEffect(() => {
    const query = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setMotionOk(!query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);

  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext("2d");
    if (!motionOk || !canvas || !ctx) return;
    let width = 0;
    let height = 0;
    let flakes: Flake[] = [];
    let frame = 0;
    let last = 0;

    const resize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = window.innerWidth;
      height = window.innerHeight;
      canvas.width = width * dpr;
      canvas.height = height * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      // Sparse on purpose: about one flake per 18,000 px², capped for big screens.
      const count = Math.min(70, Math.round((width * height) / 18000));
      flakes = Array.from({ length: count }, () => ({
        x: Math.random() * width,
        y: Math.random() * height,
        r: 0.8 + Math.random() * 1.8,
        speed: 12 + Math.random() * 22,
        drift: 6 + Math.random() * 10,
        phase: Math.random() * Math.PI * 2,
      }));
    };

    const draw = (t: number) => {
      const dt = last ? Math.min((t - last) / 1000, 0.05) : 0;
      last = t;
      ctx.clearRect(0, 0, width, height);
      ctx.fillStyle = "rgba(120, 140, 170, 0.35)";
      ctx.beginPath();
      for (const f of flakes) {
        f.y += f.speed * dt;
        f.phase += dt * 0.8;
        const x = f.x + Math.sin(f.phase) * f.drift;
        if (f.y - f.r > height) {
          f.y = -f.r;
          f.x = Math.random() * width;
        }
        ctx.moveTo(x + f.r, f.y);
        ctx.arc(x, f.y, f.r, 0, Math.PI * 2);
      }
      ctx.fill();
      frame = requestAnimationFrame(draw);
    };

    const start = () => {
      cancelAnimationFrame(frame);
      last = 0;
      if (!document.hidden) frame = requestAnimationFrame(draw);
    };
    resize();
    start();
    window.addEventListener("resize", resize);
    document.addEventListener("visibilitychange", start);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("resize", resize);
      document.removeEventListener("visibilitychange", start);
    };
  }, [motionOk]);

  if (!motionOk) return null;
  return (
    <canvas
      ref={ref}
      data-testid="holiday-snow"
      aria-hidden
      className="pointer-events-none fixed inset-0 -z-10 h-full w-full"
    />
  );
}
