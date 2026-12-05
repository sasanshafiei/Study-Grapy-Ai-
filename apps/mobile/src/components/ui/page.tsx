import type { ReactNode } from "react";
import { StyleSheet, View, type StyleProp, type ViewStyle } from "react-native";

import { Radius } from "@/constants/theme";
import { useTheme } from "@/hooks/use-theme";

import { Text } from "./text";

/** The title block at the top of every screen. */
export function PageHeader({
  title,
  description,
  actions,
  onBack,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  onBack?: () => void;
}) {
  return (
    <View style={styles.header}>
      {onBack ? (
        <Text
          variant="label"
          tone="ink2"
          accessibilityRole="button"
          onPress={onBack}
          style={{ marginBottom: 8 }}
        >
          ‹ Back
        </Text>
      ) : null}
      <Text variant="display">{title}</Text>
      {description ? (
        <Text variant="body" tone="ink2" style={{ marginTop: 6, maxWidth: 640 }}>
          {description}
        </Text>
      ) : null}
      {actions ? <View style={styles.actions}>{actions}</View> : null}
    </View>
  );
}

/** A titled block of a screen, on a white sheet. */
export function Panel({
  title,
  description,
  actions,
  children,
  flush = false,
  style,
}: {
  title?: string;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  flush?: boolean;
  style?: StyleProp<ViewStyle>;
}) {
  const p = useTheme();
  return (
    <View
      style={[
        styles.panel,
        { backgroundColor: p.surface, borderColor: p.rule },
        style,
      ]}
    >
      {title ? (
        <View style={styles.panelHead}>
          <View style={{ flex: 1 }}>
            <Text variant="subtitle">{title}</Text>
            {description ? (
              <Text variant="small" tone="ink2" style={{ marginTop: 2 }}>
                {description}
              </Text>
            ) : null}
          </View>
          {actions ? <View style={styles.actionsInline}>{actions}</View> : null}
        </View>
      ) : null}
      <View style={flush ? undefined : { paddingHorizontal: 16, paddingBottom: 16, paddingTop: title ? 0 : 16 }}>
        {children}
      </View>
    </View>
  );
}

/** A single headline number with its label. */
export function StatTile({
  label,
  value,
  note,
}: {
  label: string;
  value: string;
  note?: string;
}) {
  return (
    <View style={{ flexGrow: 1, flexBasis: "42%", minWidth: 130 }}>
      <Text variant="small" tone="ink2">
        {label}
      </Text>
      <Text variant="metric" style={{ marginTop: 4 }}>
        {value}
      </Text>
      {note ? (
        <Text variant="small" tone="ink3" style={{ marginTop: 4 }}>
          {note}
        </Text>
      ) : null}
    </View>
  );
}

export function StatRow({ children }: { children: ReactNode }) {
  const p = useTheme();
  return (
    <View
      style={[
        styles.statRow,
        { backgroundColor: p.surface, borderColor: p.rule },
      ]}
    >
      {children}
    </View>
  );
}

/** A short section heading inside a screen. */
export function SectionTitle({ title, description }: { title: string; description?: string }) {
  return (
    <View style={{ marginBottom: 10 }}>
      <Text variant="subtitle">{title}</Text>
      {description ? (
        <Text variant="small" tone="ink2" style={{ marginTop: 2 }}>
          {description}
        </Text>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  header: { marginBottom: 20 },
  actions: { flexDirection: "row", flexWrap: "wrap", gap: 8, marginTop: 14 },
  actionsInline: { flexDirection: "row", alignItems: "center", gap: 8 },
  panel: { borderRadius: Radius.lg, borderWidth: 1 },
  panelHead: {
    flexDirection: "row",
    alignItems: "flex-start",
    gap: 12,
    paddingHorizontal: 16,
    paddingTop: 14,
    paddingBottom: 10,
  },
  statRow: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 20,
    borderRadius: Radius.lg,
    borderWidth: 1,
    paddingHorizontal: 16,
    paddingVertical: 16,
  },
});
