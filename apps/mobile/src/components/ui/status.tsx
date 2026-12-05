import { StyleSheet, View } from "react-native";

import { Radius } from "@/constants/theme";
import { useTheme, type Palette } from "@/hooks/use-theme";
import type { Origin } from "@/lib/api/types";

import { Text } from "./text";

export type Tone = "good" | "warn" | "crit" | "busy" | "waiting" | "neutral";

const TONE: Record<Tone, { glyph: string; wash: keyof Palette; ink: keyof Palette }> = {
  good: { glyph: "✓", wash: "goodWash", ink: "goodInk" },
  warn: { glyph: "!", wash: "warnWash", ink: "warnInk" },
  crit: { glyph: "✕", wash: "critWash", ink: "critInk" },
  busy: { glyph: "◌", wash: "sunken", ink: "ink2" },
  waiting: { glyph: "◷", wash: "sunken", ink: "ink2" },
  neutral: { glyph: "–", wash: "sunken", ink: "ink2" },
};

/** A state, always shown as a symbol plus a word so it never depends on colour. */
export function Status({ tone, children }: { tone: Tone; children: string }) {
  const p = useTheme();
  const t = TONE[tone];
  return (
    <View style={[styles.pill, { backgroundColor: p[t.wash] }]}>
      <Text variant="tiny" weight="600" style={{ color: p[t.ink] }}>
        {t.glyph} {children}
      </Text>
    </View>
  );
}

export const ORIGIN: Record<
  Origin,
  { label: string; long: string; wash: keyof Palette; mark: keyof Palette; glyph: string }
> = {
  class: {
    label: "Class",
    long: "From your class materials",
    wash: "hlClass",
    mark: "markClass",
    glyph: "▤",
  },
  external: {
    label: "External",
    long: "From an external source fetched for this course",
    wash: "hlExternal",
    mark: "markExternal",
    glyph: "◇",
  },
  web: {
    label: "Web",
    long: "From a live web search",
    wash: "hlWeb",
    mark: "markWeb",
    glyph: "◎",
  },
};

/** Where something came from, in that origin's highlighter colour. */
export function OriginTag({ origin }: { origin: Origin }) {
  const p = useTheme();
  const o = ORIGIN[origin];
  return (
    <View style={[styles.pill, { backgroundColor: p[o.wash] }]}>
      <Text variant="tiny" weight="600">
        {o.glyph} {o.label}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  pill: {
    alignSelf: "flex-start",
    borderRadius: Radius.pill,
    paddingHorizontal: 8,
    paddingVertical: 3,
  },
});
