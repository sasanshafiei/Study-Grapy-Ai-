import type { ReactNode } from "react";
import { Linking, Pressable, StyleSheet, View } from "react-native";

import { useTheme } from "@/hooks/use-theme";
import type { Citation } from "@/lib/api/types";

import { ORIGIN, OriginTag } from "@/components/ui/status";
import { Text } from "@/components/ui/text";

/**
 * How an answer is shown.
 *
 * Every sentence that came from a source is highlighted in that source's
 * colour and carries a numbered marker. The same colours repeat in the source
 * list below, so a reader can see at a glance how much of an answer rests on
 * class material and how much on something fetched from outside.
 */

interface Segment {
  text: string;
  marker: number | null;
}

/** Splits "A sentence. [1] Another. [2]" into runs tagged with their marker. */
export function splitByCitations(text: string): Segment[] {
  const segments: Segment[] = [];
  const pattern = /\s*\[(\d+)\]/g;
  let cursor = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(text)) !== null) {
    segments.push({ text: text.slice(cursor, match.index), marker: Number(match[1]) });
    cursor = match.index + match[0].length;
  }
  const tail = text.slice(cursor).trim();
  if (tail) segments.push({ text: tail, marker: null });
  return segments;
}

export function AnswerText({
  text,
  citations,
}: {
  text: string;
  citations: Citation[];
}) {
  const p = useTheme();
  const byMarker = new Map(citations.map((citation) => [citation.marker, citation]));

  return (
    <Text variant="body" style={{ lineHeight: 25 }}>
      {splitByCitations(text).map((segment, i) => {
        const citation = segment.marker === null ? null : byMarker.get(segment.marker);
        const body = segment.text.trim();
        if (!citation) return <Text key={i}>{body} </Text>;
        const origin = ORIGIN[citation.origin];
        return (
          <Text key={i}>
            <Text style={{ backgroundColor: p[origin.wash], color: p.ink }}>{body}</Text>
            <Text
              variant="tiny"
              weight="700"
              tone="ink2"
              style={{ textDecorationLine: "underline" }}
            >
              {" "}
              {citation.marker}{" "}
            </Text>
          </Text>
        );
      })}
    </Text>
  );
}

/** One source behind an answer: where it is, and what it said. */
export function SourceCard({ citation }: { citation: Citation }) {
  const p = useTheme();
  const origin = ORIGIN[citation.origin];

  return (
    <View
      style={[styles.source, { borderColor: p.rule, backgroundColor: p.surface }]}
    >
      <View style={[styles.marker, { backgroundColor: p[origin.mark] }]}>
        <Text variant="tiny" weight="700" style={{ color: p.actionInk }}>
          {citation.marker}
        </Text>
      </View>
      <View style={{ flex: 1, minWidth: 0 }}>
        <View style={styles.metaRow}>
          <OriginTag origin={citation.origin} />
          <Text variant="tiny" tone="ink3">
            {citation.locator}
          </Text>
        </View>
        <Text variant="label" style={{ marginTop: 4 }}>
          {citation.title}
        </Text>
        <Text variant="small" tone="ink2" style={{ marginTop: 3 }}>
          {citation.snippet}
        </Text>
        {citation.url ? (
          <Text
            variant="label"
            accessibilityRole="link"
            onPress={() => void Linking.openURL(citation.url as string)}
            style={{ marginTop: 6, textDecorationLine: "underline" }}
          >
            Open the source ↗
          </Text>
        ) : null}
      </View>
    </View>
  );
}

/** Shown when an answer has nothing to stand on. */
export function NotGroundedNote({ children }: { children: ReactNode }) {
  const p = useTheme();
  return (
    <View
      style={{
        flexDirection: "row",
        gap: 10,
        borderRadius: 8,
        borderWidth: 1,
        borderColor: p.warn,
        backgroundColor: p.warnWash,
        paddingHorizontal: 14,
        paddingVertical: 12,
      }}
    >
      <Text variant="label" style={{ color: p.warnInk }}>
        !
      </Text>
      <Text variant="body" style={{ color: p.warnInk, flex: 1 }}>
        {children}
      </Text>
    </View>
  );
}

/** The colour key, so the highlighting is readable without guessing. */
export function OriginKey() {
  const p = useTheme();
  return (
    <View style={{ gap: 6 }}>
      <Text variant="label">Highlight colours</Text>
      {(["class", "external", "web"] as const).map((origin) => (
        <View key={origin} style={{ flexDirection: "row", alignItems: "center", gap: 7 }}>
          <View
            style={{
              width: 12,
              height: 12,
              borderRadius: 3,
              backgroundColor: p[ORIGIN[origin].mark],
            }}
          />
          <Text variant="small" tone="ink2" style={{ flex: 1 }}>
            {ORIGIN[origin].long}
          </Text>
        </View>
      ))}
    </View>
  );
}

/** A compact pressable citation marker for inline use. */
export function CitationLink({ marker, onPress }: { marker: number; onPress?: () => void }) {
  const p = useTheme();
  return (
    <Pressable onPress={onPress} hitSlop={8}>
      <Text variant="tiny" weight="700" style={{ color: p.ink2 }}>
        [{marker}]
      </Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  source: {
    flexDirection: "row",
    gap: 12,
    borderRadius: 8,
    borderWidth: 1,
    padding: 12,
  },
  marker: {
    width: 24,
    height: 24,
    borderRadius: 12,
    alignItems: "center",
    justifyContent: "center",
    marginTop: 2,
  },
  metaRow: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: 8 },
});
