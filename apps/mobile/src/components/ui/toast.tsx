import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { useTheme } from "@/hooks/use-theme";

import { Text } from "./text";

interface Toast {
  id: number;
  message: string;
  kind: "done" | "error";
}

type Notify = (message: string, kind?: Toast["kind"]) => void;

const ToastContext = createContext<Notify>(() => {});

/** Short confirmations ("Saved", "Removed") that appear and leave on their own. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const p = useTheme();
  const insets = useSafeAreaInsets();
  const [toasts, setToasts] = useState<Toast[]>([]);
  const nextId = useRef(1);

  const notify = useCallback<Notify>((message, kind = "done") => {
    const id = nextId.current;
    nextId.current += 1;
    setToasts((list) => [...list.slice(-2), { id, message, kind }]);
    setTimeout(
      () => setToasts((list) => list.filter((t) => t.id !== id)),
      kind === "error" ? 7000 : 4000,
    );
  }, []);

  const value = useMemo(() => notify, [notify]);

  return (
    <ToastContext.Provider value={value}>
      {children}
      <View
        pointerEvents="none"
        style={[styles.stack, { bottom: insets.bottom + 88 }]}
        accessibilityLiveRegion="polite"
      >
        {toasts.map((t) => (
          <View
            key={t.id}
            style={[
              styles.toast,
              { backgroundColor: t.kind === "error" ? p.crit : p.action },
            ]}
          >
            <Text variant="small" weight="600" tone={t.kind === "error" ? "actionInk" : "actionInk"}>
              {t.kind === "error" ? "! " : "✓ "}
              {t.message}
            </Text>
          </View>
        ))}
      </View>
    </ToastContext.Provider>
  );
}

export function useToast(): Notify {
  return useContext(ToastContext);
}

const styles = StyleSheet.create({
  stack: {
    position: "absolute",
    left: 16,
    right: 16,
    alignItems: "center",
    gap: 8,
    zIndex: 50,
  },
  toast: {
    maxWidth: 480,
    borderRadius: 8,
    paddingHorizontal: 16,
    paddingVertical: 10,
    shadowColor: "#000",
    shadowOpacity: 0.25,
    shadowRadius: 12,
    shadowOffset: { width: 0, height: 4 },
    elevation: 6,
  },
});
