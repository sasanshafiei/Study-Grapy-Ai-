import { Text as RNText, type ColorValue } from "react-native";

import { useTheme } from "@/hooks/use-theme";

/** A simple text glyph used in the tab bar, with no icon font dependency. */
export function TabGlyph({ glyph, color }: { glyph: string; color: ColorValue }) {
  return <RNText style={{ fontSize: 19, lineHeight: 22, color }}>{glyph}</RNText>;
}

/** Shared styling for the app's tab bars, in both themes. */
export function useTabScreenOptions() {
  const p = useTheme();
  return {
    headerShown: false,
    tabBarActiveTintColor: p.ink,
    tabBarInactiveTintColor: p.ink3,
    tabBarStyle: {
      backgroundColor: p.surface,
      borderTopColor: p.rule,
    },
    tabBarLabelStyle: { fontSize: 11, fontWeight: "600" as const },
  };
}
