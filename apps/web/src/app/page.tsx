"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { HOME, useSession } from "@/lib/session";
import { Landing } from "@/components/landing/landing";
import { Wordmark } from "@/components/shell/wordmark";

/** Shows visitors the landing page; sends signed-in people to their own section. */
export default function Home() {
  const session = useSession();
  const router = useRouter();

  useEffect(() => {
    if (session) router.replace(HOME[session.user.role]);
  }, [session, router]);

  if (session === null) return <Landing />;

  return (
    <div className="grid min-h-dvh place-items-center px-6">
      <div className="text-center text-ink">
        <Wordmark />
        <p className="mt-3 text-ink-2">Loading</p>
      </div>
    </div>
  );
}
