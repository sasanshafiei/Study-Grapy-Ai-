import type { ReactNode } from "react";
import {
  ActivityIndicator,
  Pressable,
  StyleSheet,
  View,
  type StyleProp,
  type ViewStyle,
} from "react-native";

import { Radius } from "@/constants/theme";
import { useTheme } from "@/hooks/use-theme";

import { Text } from "./text";

export type ButtonVariant = "primary" | "secondary" | "quiet" | "danger";
export type ButtonSize = "md" | "sm";

interface ButtonProps {
  children: ReactNode;
  onPress?: () => void;
  variant?: ButtonVariant;
  size?: ButtonSize;
  /** Shows a spinner and blocks presses while work is in progress. */
  busy?: boolean;
  disabled?: boolean;
  icon?: ReactNode;
  /** Stretch to the width of its container. */
  block?: boolean;
  style?: StyleProp<ViewStyle>;
  accessibilityLabel?: string;
}

export function Button({
  children,
  onPress,
  variant = "secondary",
  size = "md",
  busy = false,
  disabled = false,
  icon,
  block = false,
  style,
  accessibilityLabel,
}: ButtonProps) {
  const p = useTheme();
  const blocked = disabled || busy;

  const background =
    variant === "primary" ? p.action : variant === "quiet" ? "transparent" : p.surface;
  const textTone =
    variant === "primary"
      ? "actionInk"
      : variant === "danger"
        ? "critInk"
        : variant === "quiet"
          ? "ink2"
          : "ink";

  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel}
      accessibilityState={{ disabled: blocked, busy }}
      onPress={blocked ? undefined : onPress}
      disabled={blocked}
      style={({ pressed }) => [
        styles.base,
        size === "md" ? styles.md : styles.sm,
        {
          backgroundColor: background,
          borderColor: variant === "quiet" ? "transparent" : p.ruleStrong,
          opacity: blocked ? 0.5 : pressed ? 0.75 : 1,
        },
        block && { alignSelf: "stretch" },
        style,
      ]}
    >
      <View style={styles.row}>
        {busy ? <ActivityIndicator size="small" color={p[textTone]} /> : icon}
        <Text variant={size === "md" ? "body" : "small"} tone={textTone} weight="600">
          {children}
        </Text>
      </View>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  base: {
    alignItems: "center",
    justifyContent: "center",
    borderRadius: Radius.md,
    borderWidth: 1,
  },
  md: { height: 44, paddingHorizontal: 16 },
  sm: { height: 34, paddingHorizontal: 12 },
  row: { flexDirection: "row", alignItems: "center", gap: 6 },
});
