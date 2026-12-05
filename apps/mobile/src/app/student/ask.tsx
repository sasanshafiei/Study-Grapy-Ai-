import { useRef, useState, type ComponentRef } from "react";
import { ScrollView, StyleSheet, View } from "react-native";

import {
  AnswerText,
  NotGroundedNote,
  OriginKey,
  SourceCard,
} from "@/components/answer";
import { useCourse } from "@/components/shell/course";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/field";
import { ErrorNote } from "@/components/ui/feedback";
import { PageHeader } from "@/components/ui/page";
import { Screen } from "@/components/ui/screen";
import { Text } from "@/components/ui/text";
import { useTheme } from "@/hooks/use-theme";
import { api, type ChatMessage, type Scope } from "@/lib/api";
import { SUGGESTED_QUESTIONS } from "@/lib/api/mock-data";
import { plural } from "@/lib/format";

const SCOPES: { value: Scope; label: string; help: string }[] = [
  {
    value: "class_only",
    label: "Class only",
    help: "Answers come from this course's uploaded materials and nothing else.",
  },
  {
    value: "class_plus_external",
    label: "Class and sources",
    help: "Adds the open sources StudyGraph fetched for this course's topics.",
  },
  {
    value: "class_plus_web",
    label: "Add web search",
    help: "Also searches the web live. Slower, and the results are not reviewed by your professor.",
  },
];

function ScopePicker({ value, onChange }: { value: Scope; onChange: (next: Scope) => void }) {
  const p = useTheme();
  const help = SCOPES.find((scope) => scope.value === value)?.help;

  return (
    <View>
      <View style={[styles.scopeRow, { backgroundColor: p.sunken }]}>
        {SCOPES.map((scope) => {
          const active = scope.value === value;
          return (
            <Text
              key={scope.value}
              variant="small"
              weight="600"
              tone={active ? "ink" : "ink2"}
              accessibilityRole="button"
              accessibilityState={{ selected: active }}
              onPress={() => onChange(scope.value)}
              style={[
                styles.scope,
                { backgroundColor: active ? p.surface : "transparent" },
              ]}
            >
              {scope.value === "class_plus_web" ? "◎ " : ""}
              {scope.label}
            </Text>
          );
        })}
      </View>
      <Text variant="tiny" tone="ink3" style={{ marginTop: 5 }}>
        {help}
      </Text>
    </View>
  );
}

function Answer({ message }: { message: ChatMessage }) {
  const p = useTheme();
  return (
    <View
      style={{
        borderRadius: 10,
        borderWidth: 1,
        borderColor: p.rule,
        backgroundColor: p.surface,
        padding: 16,
        gap: 12,
      }}
    >
      {message.grounded ? (
        <AnswerText text={message.text} citations={message.citations} />
      ) : (
        <NotGroundedNote>{message.text}</NotGroundedNote>
      )}

      {message.citations.length > 0 ? (
        <View style={{ borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: p.rule, paddingTop: 12, gap: 8 }}>
          <Text variant="label">{plural(message.citations.length, "source")}</Text>
          {message.citations.map((citation) => (
            <SourceCard key={citation.marker} citation={citation} />
          ))}
        </View>
      ) : null}
    </View>
  );
}

export default function AskScreen() {
  const course = useCourse();
  const p = useTheme();
  const [scope, setScope] = useState<Scope>("class_plus_external");
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [streaming, setStreaming] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const scrollRef = useRef<ComponentRef<typeof ScrollView>>(null);
  const nextId = useRef(0);

  function scrollToEnd() {
    scrollRef.current?.scrollToEnd({ animated: true });
  }

  async function ask(text: string) {
    const trimmed = text.trim();
    if (!trimmed || asking) return;

    setAsking(true);
    setError(null);
    setQuestion("");
    setStreaming("");
    nextId.current += 1;
    const asked: ChatMessage = {
      id: `q-${nextId.current}`,
      role: "user",
      text: trimmed,
      citations: [],
      grounded: true,
      usedWeb: false,
      scope,
      createdAt: new Date().toISOString(),
    };
    setMessages((list) => [...list, asked]);

    try {
      const answer = await api.ask(course.id, trimmed, scope, setStreaming);
      setMessages((list) => [...list, answer]);
    } catch (reason) {
      setError(reason);
    } finally {
      setStreaming(null);
      setAsking(false);
      setTimeout(scrollToEnd, 60);
    }
  }

  return (
    <Screen scroll={false} keyboard contentStyle={{ padding: 0 }}>
      <View style={{ flex: 1 }}>
        <ScrollView
          ref={scrollRef}
          style={{ flex: 1 }}
          contentContainerStyle={styles.thread}
          keyboardShouldPersistTaps="handled"
          onContentSizeChange={scrollToEnd}
        >
          <PageHeader
            title="Ask"
            description="Answers are built from this course's materials. Every sentence is highlighted in the colour of the source it came from."
          />

          <View style={{ marginBottom: 16 }}>
            <OriginKey />
          </View>

          {messages.length === 0 && !streaming ? (
            <View
              style={{
                borderRadius: 10,
                borderWidth: 1,
                borderStyle: "dashed",
                borderColor: p.ruleStrong,
                padding: 16,
              }}
            >
              <Text variant="label">Ask anything from {course.code}</Text>
              <Text variant="small" tone="ink2" style={{ marginTop: 2 }}>
                Or start with one of these:
              </Text>
              <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8, marginTop: 10 }}>
                {SUGGESTED_QUESTIONS.map((suggestion) => (
                  <Text
                    key={suggestion}
                    variant="small"
                    accessibilityRole="button"
                    onPress={() => void ask(suggestion)}
                    style={{
                      borderWidth: 1,
                      borderColor: p.ruleStrong,
                      backgroundColor: p.surface,
                      borderRadius: 999,
                      paddingHorizontal: 12,
                      paddingVertical: 7,
                      color: p.ink,
                    }}
                  >
                    {suggestion}
                  </Text>
                ))}
              </View>
            </View>
          ) : null}

          <View style={{ gap: 14 }}>
            {messages.map((message) =>
              message.role === "user" ? (
                <View
                  key={message.id}
                  style={{
                    alignSelf: "flex-end",
                    maxWidth: "92%",
                    borderRadius: 10,
                    backgroundColor: p.action,
                    paddingHorizontal: 14,
                    paddingVertical: 10,
                  }}
                >
                  <Text variant="body" weight="600" tone="actionInk">
                    {message.text}
                  </Text>
                </View>
              ) : (
                <Answer key={message.id} message={message} />
              ),
            )}

            {streaming !== null ? (
              <View
                style={{
                  borderRadius: 10,
                  borderWidth: 1,
                  borderColor: p.rule,
                  backgroundColor: p.surface,
                  padding: 16,
                }}
              >
                {streaming === "" ? (
                  <Text variant="body" tone="ink2">
                    ◌ Searching this course’s materials
                  </Text>
                ) : (
                  <AnswerText text={streaming} citations={[]} />
                )}
              </View>
            ) : null}

            {error ? <ErrorNote error={error} /> : null}
          </View>
        </ScrollView>

        <View
          style={{
            borderTopWidth: 1,
            borderTopColor: p.rule,
            backgroundColor: p.page,
            paddingHorizontal: 16,
            paddingTop: 10,
            paddingBottom: 12,
          }}
        >
          <ScopePicker value={scope} onChange={setScope} />
          <View style={{ flexDirection: "row", alignItems: "flex-end", gap: 8, marginTop: 10 }}>
            <Textarea
              value={question}
              onChangeText={setQuestion}
              placeholder={`Ask about ${course.name}`}
              accessibilityLabel="Your question"
              style={{ flex: 1, minHeight: 62, maxHeight: 120 }}
            />
            <Button
              variant="primary"
              busy={asking}
              disabled={!question.trim()}
              onPress={() => void ask(question)}
            >
              Ask
            </Button>
          </View>
          <Text variant="tiny" tone="ink3" style={{ marginTop: 5 }}>
            Answers can be wrong, so check the sources.
          </Text>
        </View>
      </View>
    </Screen>
  );
}

const styles = StyleSheet.create({
  thread: {
    paddingHorizontal: 16,
    paddingTop: 14,
    paddingBottom: 24,
  },
  scopeRow: {
    flexDirection: "row",
    flexWrap: "wrap",
    borderRadius: 8,
    padding: 4,
    gap: 2,
  },
  scope: {
    paddingHorizontal: 10,
    paddingVertical: 7,
    borderRadius: 6,
  },
});
