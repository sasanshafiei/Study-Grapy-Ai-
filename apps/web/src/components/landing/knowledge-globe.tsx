"use client";

import { useEffect, useRef } from "react";

const COUNT = 110;
const TOPIC_COUNT = 8;
const LINKS = 3;
const PULSE_SECONDS = 4.2;
const HOPS_PER_SECOND = 4.5;
const SOURCES = [
  { token: "--hero-class", label: "Lecture slides" },
  { token: "--hero-external", label: "OpenStax" },
  { token: "--hero-web", label: "Live web (planned)" },
];

type Point = [number, number, number];

/** Evenly spread points on a sphere, each linked to its nearest neighbours. */
function buildGraph() {
  const points: Point[] = Array.from({ length: COUNT }, (_, i) => {
    const y = 1 - (2 * (i + 0.5)) / COUNT;
    const r = Math.sqrt(1 - y * y);
    const a = i * Math.PI * (3 - Math.sqrt(5));
    return [Math.cos(a) * r, y, Math.sin(a) * r];
  });
  const near: Set<number>[] = points.map(() => new Set());
  points.forEach((p, i) => {
    points
      .map((q, j) => ({ j, d: Math.hypot(p[0] - q[0], p[1] - q[1], p[2] - q[2]) }))
      .sort((a, b) => a.d - b.d)
      .slice(1, LINKS + 1)
      .forEach(({ j }) => {
        near[i].add(j);
        near[j].add(i);
      });
  });
  const edges = near.flatMap((set, i) => [...set].filter((j) => j > i).map((j) => [i, j] as const));
  // Topic nodes, where pulses start, sit away from the poles.
  const topics = Array.from({ length: TOPIC_COUNT }, (_, i) => Math.round(COUNT * (0.18 + (0.64 * i) / (TOPIC_COUNT - 1))));
  return { points, near, edges, topics };
}

/** Number of links between the origin and every node. */
function hopsFrom(near: Set<number>[], origin: number) {
  const hops = near.map(() => Infinity);
  hops[origin] = 0;
  const queue = [origin];
  for (let head = 0; head < queue.length; head++) {
    const i = queue[head];
    near[i].forEach((j) => {
      if (hops[j] !== Infinity) return;
      hops[j] = hops[i] + 1;
      queue.push(j);
    });
  }
  return hops;
}

export function KnowledgeGlobe({ paused, onPulse }: { paused: boolean; onPulse: (source: number) => void }) {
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
    const ink = token("--hero-ink");
    const line = token("--hero-line");
    const onMark = token("--hero-ink-on-mark");
    const colours = SOURCES.map((s) => token(s.token));
    const { points, near, edges, topics } = buildGraph();
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    let size = 0;
    let frame = 0;
    let last = performance.now();
    let spin = 0.6;
    // Reduced motion shows one still frame with the pulse part-way across.
    let age = reduced ? 1.1 : 0;
    let pulse = 0;
    let origin = topics[6];
    let hops = hopsFrom(near, origin);
    let visible = true;
    const pointer = { x: 0, y: 0 };
    const lean = { x: 0, y: 0 };

    const label = (text: string, x: number, y: number, fill: string, color: string, alpha: number) => {
      ctx.globalAlpha = alpha;
      const width = ctx.measureText(text).width + 18;
      const left = Math.min(Math.max(x - width / 2, 2), size - width - 2);
      ctx.fillStyle = fill;
      ctx.beginPath();
      ctx.roundRect(left, y - 34, width, 24, 12);
      ctx.fill();
      ctx.fillStyle = color;
      ctx.fillText(text, left + 9, y - 21);
    };

    const draw = () => {
      ctx.clearRect(0, 0, size, size);
      const radius = size * 0.4;
      const tilt = 0.38 + lean.y * 0.25;
      const turn = spin + lean.x * 0.5;
      const screen = points.map(([x, y, z]) => {
        const rx = x * Math.cos(turn) + z * Math.sin(turn);
        const rz = z * Math.cos(turn) - x * Math.sin(turn);
        const ry = y * Math.cos(tilt) - rz * Math.sin(tilt);
        const depth = rz * Math.cos(tilt) + y * Math.sin(tilt);
        const scale = 1 + depth * 0.14;
        return { x: size / 2 + rx * radius * scale, y: size / 2 - ry * radius * scale, depth };
      });
      const front = age * HOPS_PER_SECOND;
      const fade = Math.min(1, (PULSE_SECONDS - age) / 0.8);
      const heat = hops.map((h) => (front >= h ? Math.exp(-(front - h) / 2.4) * fade : 0));
      const colour = colours[pulse % colours.length];

      ctx.lineCap = "round";
      edges.forEach(([a, b]) => {
        const near01 = (screen[a].depth + screen[b].depth + 2) / 4;
        const lit = Math.min(heat[a], heat[b]);
        ctx.beginPath();
        ctx.moveTo(screen[a].x, screen[a].y);
        ctx.lineTo(screen[b].x, screen[b].y);
        ctx.globalAlpha = 0.2 + near01 * 0.8;
        ctx.strokeStyle = line;
        ctx.lineWidth = 0.8 + near01 * 0.6;
        ctx.stroke();
        if (lit > 0.03) {
          ctx.globalAlpha = lit * (0.25 + near01 * 0.75);
          ctx.strokeStyle = colour;
          ctx.lineWidth = 1 + lit * 1.6;
          ctx.stroke();
        }
      });

      screen.forEach((p, i) => {
        const near01 = (p.depth + 1) / 2;
        const topic = topics.includes(i);
        ctx.globalAlpha = 0.35 + near01 * 0.65;
        ctx.fillStyle = heat[i] > 0.12 ? colour : ink;
        ctx.shadowColor = colour;
        ctx.shadowBlur = heat[i] * 18;
        ctx.beginPath();
        ctx.arc(p.x, p.y, (topic ? 5 : 2.2) * (0.7 + near01 * 0.5) + heat[i] * 2.5, 0, Math.PI * 2);
        ctx.fill();
        ctx.shadowBlur = 0;
      });

      ctx.font = `700 12px ${style.fontFamily}`;
      ctx.textBaseline = "middle";
      const o = screen[origin];
      if (o.depth > -0.1) label(SOURCES[pulse % SOURCES.length].label, o.x, o.y, colour, onMark, Math.min(1, fade * (o.depth + 0.1) * 3));
      ctx.globalAlpha = 1;
    };

    const nextPulse = () => {
      pulse += 1;
      onPulse(pulse % SOURCES.length);
      age = 0;
      // Start the next wave on whichever topic faces the viewer most.
      const facing = (i: number) => points[i][2] * Math.cos(spin + 0.5) - points[i][0] * Math.sin(spin + 0.5);
      origin = topics.reduce((best, i) => (facing(i) > facing(best) ? i : best), topics[0]);
      hops = hopsFrom(near, origin);
    };

    const tick = (now: number) => {
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      if (!pausedRef.current) {
        spin += dt * 0.16;
        age += dt;
        if (age >= PULSE_SECONDS) nextPulse();
        lean.x += (pointer.x - lean.x) * 0.05;
        lean.y += (pointer.y - lean.y) * 0.05;
        draw();
      }
      frame = visible ? requestAnimationFrame(tick) : 0;
    };

    const resize = new ResizeObserver(() => {
      size = canvas.clientWidth;
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = canvas.height = Math.round(size * ratio);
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

    const move = (event: PointerEvent) => {
      pointer.x = event.clientX / window.innerWidth - 0.5;
      pointer.y = event.clientY / window.innerHeight - 0.5;
    };
    if (!reduced) window.addEventListener("pointermove", move, { passive: true });

    return () => {
      cancelAnimationFrame(frame);
      resize.disconnect();
      seen.disconnect();
      window.removeEventListener("pointermove", move);
    };
  }, [onPulse]);

  return (
    <figure className="lp-globe">
      <canvas
        ref={canvasRef}
        role="img"
        aria-label="A globe of linked points standing for course topics. A pulse spreads from one source at a time through the links."
      />
    </figure>
  );
}
