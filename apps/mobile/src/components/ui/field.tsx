import { useState, type ReactNode } from "react";
import {
  Pressable,
  StyleSheet,
  TextInput,
  View,
  type StyleProp,
  type TextInputProps,
  type ViewStyle,
} from "react-native";

import { Radius } from "@/constants/theme";
import { useTheme } from "@/hooks/use-theme";

import { Dialog } from "./dialog";
import { Text } from "./text";

export function Field({
  label,
  hint,
  error,
  children,
  style,
}: {
  label: string;
  hint?: string;
  error?: string | null;
  children: ReactNode;
  style?: StyleProp<ViewStyle>;
}) {
  return (
    <View style={style}>
      <Text variant="label" style={{ marginBottom: 6 }}>
        {label}
      </Text>
      {children}
      {hint && !error ? (
        <Text variant="small" tone="ink3" style={{ marginTop: 6 }}>
          {hint}
        </Text>
      ) : null}
      {error ? (
        <Text variant="small" tone="critInk" style={{ marginTop: 6 }}>
          {error}
        </Text>
      ) : null}
    </View>
  );
}

export function Input({ style, ...rest }: TextInputProps) {
  const p = useTheme();
  return (
    <TextInput
      style={[
        styles.control,
        {
          borderColor: p.ruleStrong,
          backgroundColor: p.surface,
          color: p.ink,
        },
        style,
      ]}
      placeholderTextColor={p.ink3}
      selectionColor={p.series}
      {...rest}
    />
  );
}

export function Textarea({ style, ...rest }: TextInputProps) {
  const p = useTheme();
  return (
    <TextInput
      multiline
      textAlignVertical="top"
      style={[
        styles.control,
        styles.textarea,
        {
          borderColor: p.ruleStrong,
          backgroundColor: p.surface,
          color: p.ink,
        },
        style,
      ]}
      placeholderTextColor={p.ink3}
      selectionColor={p.series}
      {...rest}
    />
  );
}

export interface SelectOption {
  value: string;
  label: string;
}

export function Select({
  value,
  options,
  onChange,
  disabled = false,
  title = "Choose",
  placeholder = "Choose",
  style,
}: {
  value: string;
  options: SelectOption[];
  onChange: (value: string) => void;
  disabled?: boolean;
  title?: string;
  placeholder?: string;
  style?: StyleProp<ViewStyle>;
}) {
  const p = useTheme();
  const [open, setOpen] = useState(false);
  const selected = options.find((o) => o.value === value);

  return (
    <View style={style}>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={title}
        accessibilityState={{ disabled, expanded: open }}
        disabled={disabled}
        onPress={() => setOpen(true)}
        style={({ pressed }) => [
          styles.control,
          styles.select,
          {
            borderColor: p.ruleStrong,
            backgroundColor: p.surface,
            opacity: disabled ? 0.6 : pressed ? 0.75 : 1,
          },
        ]}
      >
        <Text
          variant="body"
          tone={selected ? "ink" : "ink3"}
          numberOfLines={1}
          style={{ flex: 1 }}
        >
          {selected?.label ?? placeholder}
        </Text>
        <Text variant="small" tone="ink3">
          ▾
        </Text>
      </Pressable>

      <Dialog open={open} onClose={() => setOpen(false)} title={title}>
        <View style={{ gap: 4 }}>
          {options.map((option) => {
            const active = option.value === value;
            return (
              <Pressable
                key={option.value}
                accessibilityRole="button"
                accessibilityState={{ selected: active }}
                onPress={() => {
                  onChange(option.value);
                  setOpen(false);
                }}
                style={({ pressed }) => [
                  styles.option,
                  {
                    backgroundColor: active ? p.sunken : pressed ? p.sunken : "transparent",
                  },
                ]}
              >
                <Text variant="body" weight={active ? "600" : undefined} style={{ flex: 1 }}>
                  {option.label}
                </Text>
                {active ? (
                  <Text variant="body" tone="ink2">
                    ✓
                  </Text>
                ) : null}
              </Pressable>
            );
          })}
        </View>
      </Dialog>
    </View>
  );
}

const styles = StyleSheet.create({
  control: {
    minHeight: 44,
    borderRadius: Radius.md,
    borderWidth: 1,
    paddingHorizontal: 12,
    fontSize: 16,
  },
  textarea: {
    minHeight: 84,
    paddingTop: 10,
    paddingBottom: 10,
    lineHeight: 22,
  },
  select: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    paddingVertical: 10,
  },
  option: {
    minHeight: 46,
    paddingHorizontal: 12,
    borderRadius: Radius.md,
    flexDirection: "row",
    alignItems: "center",
  },
});
