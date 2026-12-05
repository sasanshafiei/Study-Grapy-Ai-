import { View } from "react-native";

import { useTheme } from "@/hooks/use-theme";

import { Text } from "@/components/ui/text";

/** The StudyGraph mark: three linked points, like nodes on a graph. */
export function Wordmark({ light = false }: { light?: boolean }) {
  const p = useTheme();
  const ink = light ? p.coverInk : p.ink;

  return (
    <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
      <View style={{ width: 26, height: 26 }}>
        <View style={dot(p.hlWeb, 13, 3)} />
        <View style={dot(p.hlClass, 2, 15)} />
        <View style={dot(p.hlExternal, 17, 17)} />
      </View>
      <Text variant="title" style={{ color: ink }}>
        StudyGraph
      </Text>
    </View>
  );
}

function dot(color: string, left: number, top: number) {
  return {
    position: "absolute" as const,
    left,
    top,
    width: 9,
    height: 9,
    borderRadius: 5,
    borderWidth: 1.5,
    borderColor: color,
    backgroundColor: color,
  };
}
