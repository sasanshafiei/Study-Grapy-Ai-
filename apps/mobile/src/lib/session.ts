import { useSyncExternalStore } from "react";

import type { Role, Session } from "@/lib/api/types";

/**
 * The signed-in session.
 *
 * On web it is kept in localStorage so it survives a reload. On device it
 * lives in memory for the life of the app: a capstone demo does not need a
 * secure token store, and no native storage module is installed.
 *
 * `useSession()` returns null when nobody is signed in.
 */

const KEY = "sg-session";

function hasLocalStorage(): boolean {
  try {
    return typeof window !== "undefined" && !!window.localStorage;
  } catch {
    return false;
  }
}

let cached: Session | null | undefined;
const listeners = new Set<() => void>();

function read(): Session | null {
  if (cached !== undefined) return cached;
  try {
    const raw = hasLocalStorage() ? window.localStorage.getItem(KEY) : null;
    cached = raw ? (JSON.parse(raw) as Session) : null;
  } catch {
    cached = null;
  }
  return cached;
}

export function getSession(): Session | null {
  return read();
}

export function setSession(session: Session | null) {
  cached = session;
  try {
    if (hasLocalStorage()) {
      if (session) window.localStorage.setItem(KEY, JSON.stringify(session));
      else window.localStorage.removeItem(KEY);
    }
  } catch {
    // Storage unavailable: the session lasts for this app run only.
  }
  listeners.forEach((notify) => notify());
}

function subscribe(notify: () => void) {
  listeners.add(notify);
  return () => {
    listeners.delete(notify);
  };
}

export function useSession(): Session | null {
  return useSyncExternalStore(subscribe, read, () => null);
}

export const HOME: Record<Role, string> = {
  student: "/student",
  professor: "/professor",
  admin: "/admin",
};

export const ROLE_LABEL: Record<Role, string> = {
  student: "Student",
  professor: "Professor",
  admin: "Administrator",
};
