"use client";

import { Eye, EyeOff, Lock, Mail } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError } from "@/lib/api";
import { DEMO_PASSWORD } from "@/lib/api/mock";
import { HOME, setSession, useSession } from "@/lib/session";
import { errorMessage } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/field";
import { Wordmark } from "@/components/shell/wordmark";
import { DottedWaves } from "@/components/landing/dotted-waves";
import { KnowledgeGlobe } from "@/components/landing/knowledge-globe";
import PixelCard from "@/components/bits/PixelCard";
import { useToken } from "@/lib/use-token";
import "./login.css";

const DEMO_ACCOUNTS = [
  { role: "Student", email: "student@studygraph.test", what: "Ask and practise", token: "--hero-class" },
  { role: "Professor", email: "professor@studygraph.test", what: "Build exams", token: "--hero-external" },
  { role: "Admin", email: "admin@studygraph.test", what: "Manage sources", token: "--hero-web" },
];

/** The artwork names each pulse on the globe itself, so nothing else needs to follow it. */
const ignorePulse = () => {};

function RoleCard({ account, busy, onPick }: { account: (typeof DEMO_ACCOUNTS)[number]; busy: boolean; onPick: () => void }) {
  const colour = useToken(account.token);
  return (
    <PixelCard className="auth-role" colors={colour ? [colour] : undefined} glowColor={colour} radius={16} gap={6} fade={0.8} noFocus>
      <button type="button" disabled={busy} onClick={onPick}>
        <span className="font-extrabold">{account.role}</span>
        <span className="text-[13px] text-ink-2">{account.what}</span>
      </button>
    </PixelCard>
  );
}

export default function LoginPage() {
  const session = useSession();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [shown, setShown] = useState(false);
  const [paused, setPaused] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (session) router.replace(HOME[session.user.role]);
  }, [session, router]);

  async function signIn(withEmail: string, withPassword: string) {
    setBusy(true);
    setError(null);
    try {
      const next = await api.login(withEmail, withPassword);
      setSession(next);
      router.replace(HOME[next.user.role]);
    } catch (reason) {
      setError(
        reason instanceof ApiError && reason.status === 0
          ? `${errorMessage(reason)} You can also run the app in mock mode to try it without a server.`
          : errorMessage(reason),
      );
      setBusy(false);
    }
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!email.trim() || !password) {
      setError("Enter your email and password.");
      return;
    }
    void signIn(email, password);
  }

  return (
    <div className="auth" data-theme="dark">
      <aside className="auth-art">
        <DottedWaves paused={paused} />
        <Link href="/" className="auth-home" aria-label="StudyGraph home">
          <Wordmark />
        </Link>
        <KnowledgeGlobe paused={paused} onPulse={ignorePulse} />
        <div className="auth-caption">
          <button type="button" aria-pressed={paused} onClick={() => setPaused(!paused)}>
            {paused ? "Play motion" : "Pause motion"}
          </button>
        </div>
      </aside>

      <main className="auth-side">
        <div className="auth-main">
          <Link href="/" className="auth-home auth-home-narrow" aria-label="StudyGraph home">
            <Wordmark />
          </Link>
          <h1>Welcome back</h1>
          <p className="mt-2 text-ink-2">Sign in with your university account.</p>

          <form onSubmit={onSubmit} className="mt-8 space-y-5" noValidate>
            <Field label="Email" htmlFor="email">
              <div className="auth-control">
                <Mail aria-hidden />
                <Input
                  id="email"
                  name="email"
                  type="email"
                  autoComplete="username"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@university.edu"
                  required
                />
              </div>
            </Field>
            <Field label="Password" htmlFor="password">
              <div className="auth-control">
                <Lock aria-hidden />
                <Input
                  id="password"
                  name="password"
                  type={shown ? "text" : "password"}
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Your password"
                  required
                />
                <button type="button" aria-label={shown ? "Hide password" : "Show password"} onClick={() => setShown(!shown)}>
                  {shown ? <EyeOff aria-hidden /> : <Eye aria-hidden />}
                </button>
              </div>
            </Field>

            {error ? (
              <p role="alert" className="rounded-md bg-crit-wash px-3 py-2 text-sm text-crit-ink">
                {error}
              </p>
            ) : null}

            <Button type="submit" variant="primary" busy={busy} className="auth-submit w-full">
              Sign in
            </Button>
          </form>

          {api.mode === "mock" ? (
            <section aria-labelledby="roles">
              <h2 id="roles" className="auth-or">
                or try a role
              </h2>
              <div className="auth-roles">
                {DEMO_ACCOUNTS.map((account) => (
                  <RoleCard key={account.email} account={account} busy={busy} onPick={() => void signIn(account.email, DEMO_PASSWORD)} />
                ))}
              </div>
              <p className="mt-3 text-center text-sm text-ink-2">Sample data only. Nothing is sent to a server.</p>
            </section>
          ) : null}
        </div>
      </main>
    </div>
  );
}
