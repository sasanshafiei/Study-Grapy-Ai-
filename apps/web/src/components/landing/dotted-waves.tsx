"use client";

import { useEffect, useRef } from "react";

const COLUMNS = 90;
const ROWS = 34;

/** A floor of dots rolling in waves towards the viewer, with crests picking up the source colours. */
export function DottedWaves({ paused }: { paused: boolean }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const pausedRef = useRef(paused);

  useEffect(() => {
    pausedRef.current = paused;
  }, [paused]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;

    const style = getComputedStyle(canvas);
    const token = (name: string) => style.getPropertyValue(name).trim();
    const base = token("--hero-line");
    const crests = [token("--hero-external"), token("--hero-class"), token("--hero-web")];
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    let width = 0;
    let height = 0;
    let time = 0;
    let frame = 0;
    let last = performance.now();
    let visible = true;

    const draw = () => {
      ctx.clearRect(0, 0, width, height);
      for (let row = 0; row < ROWS; row++) {
        // 0 is the far edge, 1 is nearest the viewer.
        const near = row / (ROWS - 1);
        const spread = width * (0.9 + near * 1.1);
        const floor = height * (0.18 + near * near * 0.82);
        for (let col = 0; col < COLUMNS; col++) {
          const u = col / (COLUMNS - 1) - 0.5;
          const wave = Math.sin(u * 11 + time + row * 0.22) * 0.6 + Math.sin(u * 5 - time * 0.7 + row * 0.41) * 0.4;
          const x = width / 2 + u * spread;
          if (x < -4 || x > width + 4) continue;
          const y = floor - wave * (8 + near * 34);
          const lift = Math.max(0, wave - 0.45) / 0.55;
          ctx.globalAlpha = Math.min(1, 0.12 + near * 0.5 + lift * 0.35);
          ctx.fillStyle = lift > 0.25 ? crests[Math.floor((u + 0.5) * 2.999)] : base;
          ctx.beginPath();
          ctx.arc(x, y, 0.6 + near * 1.5 + lift * 0.8, 0, Math.PI * 2);
          ctx.fill();
        }
      }
      ctx.globalAlpha = 1;
    };

    const tick = (now: number) => {
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      if (!pausedRef.current) {
        time += dt * 0.9;
        draw();
      }
      frame = visible ? requestAnimationFrame(tick) : 0;
    };

    const resize = new ResizeObserver(() => {
      width = canvas.clientWidth;
      height = canvas.clientHeight;
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      draw();
    });
    resize.observe(canvas);

    const seen = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      if (visible && !frame && !reduced) {
        last = performance.now();
        frame = requestAnimationFrame(tick);
      }
    });
    seen.observe(canvas);

    return () => {
      cancelAnimationFrame(frame);
      resize.disconnect();
      seen.disconnect();
    };
  }, []);

  return <canvas ref={canvasRef} className="lp-waves" aria-hidden />;
}
