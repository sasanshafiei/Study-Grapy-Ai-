import { Redirect, type Href } from "expo-router";

import { HOME, useSession } from "@/lib/session";

/** Sends people to their own section, or to sign in. */
export default function Home() {
  const session = useSession();
  return (
    <Redirect
      href={(session ? HOME[session.user.role] : "/login") as Href}
    />
  );
}
