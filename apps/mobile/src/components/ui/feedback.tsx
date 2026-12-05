import { useEffect, useState, type ReactNode } from "react";
import { Animated, StyleSheet, View } from "react-native";

import { Radius } from "@/constants/theme";
import { useTheme } from "@/hooks/use-theme";
import { errorMessage } from "@/lib/format";

import { Button } from "./button";
import { Text } from "./text";

/** Shown when a list has nothing in it yet. Says what to do next. */
export function EmptyState({
  title,
  children,
  action,
}: {
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  const p = useTheme();
  return (
    <View style={[styles.empty, { borderColor: p.ruleStrong }]}>
      <Text variant="body" weight="600" center>
        {title}
      </Text>
      {children ? (
        <Text variant="small" tone="ink2" center style={{ marginTop: 4 }}>
          {children}
        </Text>
      ) : null}
      {action ? <View style={{ marginTop: 16, alignItems: "center" }}>{action}</View> : null}
    </View>
  );
}

/** A failed load or action, with what went wrong and a way to try again. */
export function ErrorNote({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const p = useTheme();
  return (
    <View style={[styles.error, { backgroundColor: p.critWash, borderColor: p.crit }]}>
      <Text variant="body" tone="critInk" style={{ flex: 1 }}>
        {errorMessage(error)}
      </Text>
      {onRetry ? (
        <Button size="sm" onPress={onRetry}>
          Try again
        </Button>
      ) : null}
    </View>
  );
}

/** Placeholder lines for a first load. Reloads keep the old content instead. */
export function LoadingLines({ lines = 4 }: { lines?: number }) {
  const p = useTheme();
  const [pulse] = useState(() => new Animated.Value(0.45));

  useEffect(() => {
    const loop = Animated.loop(
      Animated.sequence([
        Animated.timing(pulse, { toValue: 1, duration: 700, useNativeDriver: true }),
        Animated.timing(pulse, { toValue: 0.45, duration: 700, useNativeDriver: true }),
      ]),
    );
    loop.start();
    return () => loop.stop();
  }, [pulse]);

  return (
    <View accessibilityLabel="Loading" style={{ gap: 10, paddingVertical: 8 }}>
      {Array.from({ length: lines }, (_, i) => (
        <Animated.View
          key={i}
          style={{
            height: 14,
            borderRadius: 4,
            backgroundColor: p.sunken,
            opacity: pulse,
            width: `${92 - ((i * 17) % 40)}%`,
          }}
        />
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  empty: {
    borderWidth: 1,
    borderStyle: "dashed",
    borderRadius: Radius.lg,
    paddingHorizontal: 20,
    paddingVertical: 32,
  },
  error: {
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
    borderRadius: Radius.lg,
    borderWidth: 1,
    paddingHorizontal: 14,
    paddingVertical: 12,
  },
});
