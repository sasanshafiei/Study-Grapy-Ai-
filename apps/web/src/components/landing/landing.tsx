"use client";

import Link from "next/link";
import { useState, useSyncExternalStore } from "react";
import DecryptedText from "@/components/bits/DecryptedText";
import RotatingText from "@/components/bits/RotatingText";
import StarBorder from "@/components/bits/StarBorder";
import { Wordmark } from "@/components/shell/wordmark";
import { useToken } from "@/lib/use-token";
import { DottedWaves } from "./dotted-waves";
import { KnowledgeGlobe } from "./knowledge-globe";
import "./landing.css";

const REDUCED = "(prefers-reduced-motion: reduce)";

function watchMotion(notify: () => void) {
  const query = window.matchMedia(REDUCED);
  query.addEventListener("change", notify);
  return () => query.removeEventListener("change", notify);
}

const SOURCES = [
  {
    id: "class",
    title: "Lecture 07 · Equilibrium",
    kind: "Class material · slide 18",
    quote: "Raising the temperature favours the reverse reaction.",
  },
  {
    id: "external",
    title: "OpenStax Chemistry 2e",
    kind: "External source · section 13.3",
    quote: "For an exothermic reaction, K decreases as temperature rises.",
  },
  {
    id: "web",
    title: "Live web result",
    kind: "Planned · demo only",
    quote: "Plants run at a compromise temperature.",
  },
];

export function Landing() {
  const reduced = useSyncExternalStore(watchMotion, () => window.matchMedia(REDUCED).matches, () => true);
  const [paused, setPaused] = useState(false);
  const [source, setSource] = useState(0);
  const marker = useToken("--hero-class");
  const buttonInk = useToken("--hero-ink-on-mark");

  return (
    <div className="lp" data-theme="dark">
      <div className="lp-glow lp-glow-a" aria-hidden />
      <div className="lp-glow lp-glow-b" aria-hidden />

      <header className="lp-nav">
        <Wordmark />
      </header>

      <main>
        <div className="lp-first">
        <DottedWaves paused={paused} />
        <div className="lp-hero">
          <section className="lp-head">
            <p className="lp-pill">
              <DecryptedText text="Built for CHEM 101" animateOn="view" sequential speed={28} />
            </p>
            <h1>
              Every sentence
              <br />
              <span className="lp-line">
                has a
                <RotatingText
                  texts={["source.", "slide.", "page."]}
                  mainClassName="lp-mark"
                  highlight
                  highlightColor={marker}
                  auto={!reduced}
                  pauseOnHover
                  staggerDuration={0.025}
                  rotationInterval={2600}
                />
              </span>
            </h1>
            <p className="lp-sub">
              Ask your course anything. StudyGraph answers from your professor’s materials and open sources, and highlights
              where each line came from.
            </p>
            <StarBorder
              as={Link}
              href="/login"
              className="lp-cta"
              color={buttonInk}
              backgroundColor="var(--hero-class)"
              textColor="var(--hero-ink-on-mark)"
              borderColor="transparent"
              radius={999}
              thickness={2}
              duration={5}
            >
              Sign in <span aria-hidden>→</span>
            </StarBorder>
          </section>
          <div className="lp-orbit">
              <KnowledgeGlobe paused={paused} onPulse={setSource} />
              {/* Follows the pulse: the source it started from, and the line it supports. */}
              <div key={source} className={`lp-live lp-live-${SOURCES[source].id}`}>
                <strong>{SOURCES[source].title}</strong>
                <small>{SOURCES[source].kind}</small>
                <span className="reading">“{SOURCES[source].quote}”</span>
              </div>
            </div>
          </div>
          <div className="lp-foot">
            <button type="button" className="lp-quiet" aria-pressed={paused} onClick={() => setPaused(!paused)}>
              {paused ? "Play motion" : "Pause motion"}
            </button>
          </div>
        </div>

      </main>
    </div>
  );
}
