import { Redirect, router, type Href } from "expo-router";
import { useEffect, useState } from "react";
import {
  KeyboardAvoidingView,
  Platform,
  ScrollView,
  StyleSheet,
  View,
} from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { Wordmark } from "@/components/shell/wordmark";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/field";
import { Text } from "@/components/ui/text";
import { useTheme } from "@/hooks/use-theme";
import { api, ApiError } from "@/lib/api";
import { DEMO_PASSWORD } from "@/lib/api/mock";
import { errorMessage } from "@/lib/format";
import { HOME, setSession, useSession } from "@/lib/session";

const DEMO_ACCOUNTS = [
  { role: "Student", email: "student@studygraph.test", what: "Ask, practise, track progress" },
  { role: "Professor", email: "professor@studygraph.test", what: "Build and approve exams" },
  { role: "Admin", email: "admin@studygraph.test", what: "Manage users and sources" },
];

const SAMPLE = [
  {
    wash: "hlClass",
    text: "The limiting reactant is used up first, so it sets how much product can form.",
  },
  {
    wash: "hlExternal",
    text: "Work out how much product each reactant could make; the one that makes less is limiting.",
  },
  {
    wash: "hlWeb",
    text: "Industrial plants pick conditions that trade yield against reaction rate.",
  },
] as const;

export default function LoginScreen() {
  const session = useSession();
  const p = useTheme();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (session) router.replace(HOME[session.user.role] as Href);
  }, [session]);

  async function signIn(withEmail: string, withPassword: string) {
    setBusy(true);
    setError(null);
    try {
      const next = await api.login(withEmail, withPassword);
      setSession(next);
      router.replace(HOME[next.user.role] as Href);
    } catch (reason) {
      setError(
        reason instanceof ApiError && reason.status === 0
          ? `${errorMessage(reason)} You can also run the app in mock mode to try it without a server.`
          : errorMessage(reason),
      );
      setBusy(false);
    }
  }

  function onSubmit() {
    if (!email.trim() || !password) {
      setError("Enter your email and password.");
      return;
    }
    void signIn(email, password);
  }

  if (session) return <Redirect href={HOME[session.user.role] as Href} />;

  return (
    <KeyboardAvoidingView
      style={{ flex: 1, backgroundColor: p.page }}
      behavior={Platform.OS === "ios" ? "padding" : undefined}
    >
      <ScrollView
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={{ flexGrow: 1 }}
      >
        <SafeAreaView edges={["top", "left", "right"]} style={{ backgroundColor: p.cover }}>
          <View style={styles.cover}>
            <Wordmark light />
            <Text variant="title" style={{ color: p.coverInk, marginTop: 22 }}>
              Every sentence shows where it came from.
            </Text>
            <Text variant="small" style={{ color: p.coverMuted, marginTop: 8 }}>
              StudyGraph answers from your course materials and from open sources it fetches on
              its own. The colour behind a sentence tells you which.
            </Text>

            <View
              style={{
                marginTop: 22,
                borderRadius: 10,
                backgroundColor: p.surface,
                padding: 16,
              }}
            >
              <Text variant="small" weight="600" tone="ink3">
                How do I find the limiting reactant?
              </Text>
              <Text variant="body" style={{ marginTop: 8, lineHeight: 26 }}>
                {SAMPLE.map((part, i) => (
                  <Text key={part.wash}>
                    <Text style={{ backgroundColor: p[part.wash], color: p.ink }}>
                      {part.text}
                    </Text>
                    <Text variant="tiny" weight="700" tone="ink2">
                      {" "}
                      {i + 1}{" "}
                    </Text>
                  </Text>
                ))}
              </Text>
              <View style={{ flexDirection: "row", gap: 10, marginTop: 12 }}>
                {SAMPLE.map((part, i) => (
                  <View
                    key={part.wash}
                    style={{ width: 20, height: 20, borderRadius: 10, backgroundColor: p[part.wash], alignItems: "center", justifyContent: "center" }}
                  >
                    <Text variant="tiny" weight="700">
                      {i + 1}
                    </Text>
                  </View>
                ))}
              </View>
            </View>
          </View>
        </SafeAreaView>

        <View style={[styles.form, { backgroundColor: p.page }]}>
          <Text variant="display">Sign in</Text>
          <Text variant="body" tone="ink2" style={{ marginTop: 4 }}>
            Use your university account.
          </Text>

          <View style={{ gap: 14, marginTop: 22 }}>
            <Field label="Email">
              <Input
                value={email}
                onChangeText={setEmail}
                keyboardType="email-address"
                autoCapitalize="none"
                autoCorrect={false}
                autoComplete="email"
                placeholder="you@university.edu"
              />
            </Field>
            <Field label="Password">
              <Input
                value={password}
                onChangeText={setPassword}
                secureTextEntry
                autoCapitalize="none"
                placeholder="Your password"
                onSubmitEditing={onSubmit}
              />
            </Field>

            {error ? (
              <View style={{ backgroundColor: p.critWash, borderRadius: 8, padding: 10 }}>
                <Text variant="small" tone="critInk">
                  {error}
                </Text>
              </View>
            ) : null}

            <Button variant="primary" busy={busy} block onPress={onSubmit}>
              Sign in
            </Button>
          </View>

          {api.mode === "mock" ? (
            <View
              style={{
                marginTop: 24,
                borderRadius: 10,
                borderWidth: 1,
                borderColor: p.rule,
                backgroundColor: p.surface,
                padding: 16,
              }}
            >
              <Text variant="label">Try a role</Text>
              <Text variant="small" tone="ink2" style={{ marginTop: 2 }}>
                Sample data only. Nothing is sent to a server.
              </Text>
              <View style={{ marginTop: 10 }}>
                {DEMO_ACCOUNTS.map((account, index) => (
                  <View
                    key={account.email}
                    style={{
                      borderTopWidth: index === 0 ? 0 : StyleSheet.hairlineWidth,
                      borderTopColor: p.rule,
                    }}
                  >
                    <Text
                      accessibilityRole="button"
                      onPress={() => void signIn(account.email, DEMO_PASSWORD)}
                      style={{ paddingVertical: 11 }}
                    >
                      <Text variant="body" weight="600">
                        {account.role}
                      </Text>
                      <Text variant="small" tone="ink3">
                        {"  "}
                        {account.what}
                      </Text>
                      <Text variant="body" tone="ink3">
                        {"  ›"}
                      </Text>
                    </Text>
                  </View>
                ))}
              </View>
            </View>
          ) : null}
        </View>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  cover: { paddingHorizontal: 20, paddingTop: 16, paddingBottom: 26 },
  form: { flex: 1, paddingHorizontal: 20, paddingTop: 24, paddingBottom: 40 },
});
