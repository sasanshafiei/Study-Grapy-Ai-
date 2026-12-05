/**
 * Learn more about light and dark modes:
 * https://docs.expo.dev/guides/color-schemes/
 */

import { Colors, type Palette } from "@/constants/theme";
import { useColorScheme } from "@/hooks/use-color-scheme";

export type { Palette };

export function useTheme(): Palette {
  const scheme = useColorScheme();
  const theme = scheme === "dark" ? "dark" : "light";

  return Colors[theme];
}
