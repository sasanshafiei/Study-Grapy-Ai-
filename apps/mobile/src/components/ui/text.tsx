import { Text as RNText, type TextProps as RNTextProps, type TextStyle } from "react-native";

import { useTheme } from "@/hooks/use-theme";

export type TextTone =
  | "ink"
  | "ink2"
  | "ink3"
  | "actionInk"
  | "coverInk"
  | "coverMuted"
  | "goodInk"
  | "warnInk"
  | "critInk";

export type TextVariant =
  | "display"
  | "title"
  | "subtitle"
  | "body"
  | "small"
  | "label"
  | "tiny"
  | "metric"
  | "mono";

const VARIANTS: Record<TextVariant, TextStyle> = {
  display: { fontSize: 28, lineHeight: 34, fontWeight: "700", letterSpacing: -0.3 },
  title: { fontSize: 20, lineHeight: 26, fontWeight: "700", letterSpacing: -0.2 },
  subtitle: { fontSize: 17, lineHeight: 24, fontWeight: "700" },
  body: { fontSize: 16, lineHeight: 24 },
  small: { fontSize: 14, lineHeight: 20 },
  label: { fontSize: 14, lineHeight: 20, fontWeight: "600" },
  tiny: { fontSize: 12, lineHeight: 16 },
  metric: { fontSize: 26, lineHeight: 30, fontWeight: "700", letterSpacing: -0.3 },
  mono: { fontSize: 13, lineHeight: 18, fontFamily: "monospace" },
};

export interface TextProps extends RNTextProps {
  variant?: TextVariant;
  tone?: TextTone;
  center?: boolean;
  /** Extra weight, e.g. "700" for a value inside otherwise small text. */
  weight?: TextStyle["fontWeight"];
}

/** Text with the app's type scale and colour tokens. */
export function Text({
  variant = "body",
  tone = "ink",
  center = false,
  weight,
  style,
  ...rest
}: TextProps) {
  const palette = useTheme();
  return (
    <RNText
      style={[
        VARIANTS[variant],
        { color: palette[tone] },
        center && { textAlign: "center" },
        weight && { fontWeight: weight },
        style,
      ]}
      {...rest}
    />
  );
}
