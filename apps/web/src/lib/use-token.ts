"use client";

import { useSyncExternalStore } from "react";

const never = () => () => {};

/** Canvas effects cannot read CSS variables, so hand them the token's value. */
export function useToken(name: string) {
  return useSyncExternalStore(
    never,
    () => getComputedStyle(document.documentElement).getPropertyValue(name).trim() || undefined,
    () => undefined,
  );
}
