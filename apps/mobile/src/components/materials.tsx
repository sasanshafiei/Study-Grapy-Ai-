import { useState } from "react";
import { Linking, StyleSheet, View } from "react-native";

import { useTheme } from "@/hooks/use-theme";
import { api, type DocumentItem, type Origin } from "@/lib/api";
import { errorMessage, plural, relativeDay } from "@/lib/format";
import { usePolling, useQuery } from "@/lib/use-query";

import { useCourse } from "@/components/shell/course";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { EmptyState, ErrorNote, LoadingLines } from "@/components/ui/feedback";
import { Field, Input } from "@/components/ui/field";
import { PageHeader, Panel } from "@/components/ui/page";
import { Screen } from "@/components/ui/screen";
import { OriginTag, Status } from "@/components/ui/status";
import { Text } from "@/components/ui/text";
import { useToast } from "@/components/ui/toast";

const FILTERS: { value: Origin | "all"; label: string }[] = [
  { value: "all", label: "Everything" },
  { value: "class", label: "Class" },
  { value: "external", label: "Fetched" },
];

const SAMPLE_FILES = [
  "Lecture 09 - Redox Reactions.pdf",
  "Week 10 problem set.pdf",
  "Exam formula sheet.docx",
];

function statusCell(document: DocumentItem) {
  switch (document.status) {
    case "ready":
      return <Status tone="good">Ready</Status>;
    case "processing":
      return <Status tone="busy">Reading</Status>;
    case "queued":
      return <Status tone="waiting">Queued</Status>;
    case "failed":
      return <Status tone="crit">Failed</Status>;
  }
}

/**
 * The materials list, shared by the student and professor sections.
 *
 * `canManage` turns on uploading and removing. Students see the same list
 * read-only, so they can tell what the answers are drawing on.
 *
 * This build simulates choosing a file: the app has no document picker
 * installed, and adding one is blocked by the project's dependency policy.
 * The rest of the upload flow (validation, progress, polling) is real.
 */
export function Materials({ canManage }: { canManage: boolean }) {
  const course = useCourse();
  const p = useTheme();
  const toast = useToast();

  const { data, error, reload, setData } = useQuery(`documents:${course.id}`, () =>
    api.listDocuments(course.id),
  );
  const [filter, setFilter] = useState<Origin | "all">("all");
  const [adding, setAdding] = useState(false);
  const [fileName, setFileName] = useState("");
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [toRemove, setToRemove] = useState<DocumentItem | null>(null);
  const [removing, setRemoving] = useState(false);

  // While a file is being read, the list refreshes so the status moves on.
  const working = (data ?? []).some((d) => d.status === "queued" || d.status === "processing");
  usePolling(working, reload, 1500);

  async function upload() {
    const name = fileName.trim();
    if (!name) {
      setUploadError("Enter the file name you want to add.");
      return;
    }
    setUploading(true);
    setUploadError(null);
    try {
      await api.uploadDocument(course.id, {
        name,
        size: 2_400_000,
        mimeType: "application/pdf",
      });
      toast(`${name} uploaded. Reading it now.`);
      setAdding(false);
      setFileName("");
      reload();
    } catch (reason) {
      setUploadError(errorMessage(reason));
    } finally {
      setUploading(false);
    }
  }

  async function remove() {
    if (!toRemove) return;
    setRemoving(true);
    try {
      await api.deleteDocument(toRemove.id);
      setData((data ?? []).filter((d) => d.id !== toRemove.id));
      toast(`${toRemove.title} removed.`);
      setToRemove(null);
    } catch (reason) {
      toast(errorMessage(reason), "error");
    } finally {
      setRemoving(false);
    }
  }

  if (error) {
    return (
      <Screen>
        <ErrorNote error={error} onRetry={reload} />
      </Screen>
    );
  }

  const documents = data ?? [];
  const shown = filter === "all" ? documents : documents.filter((d) => d.origin === filter);
  const classCount = documents.filter((d) => d.origin === "class").length;
  const fetchedCount = documents.filter((d) => d.origin !== "class").length;

  return (
    <Screen refreshing={Boolean(data) && working} onRefresh={reload}>
      <PageHeader
        title="Materials"
        description={
          canManage
            ? "What this course can answer from. Add slides and notes; StudyGraph fetches open sources for the same topics on its own."
            : "What answers in this course are built from. Your professor adds the class material; StudyGraph fetches the open sources."
        }
        actions={
          canManage ? (
            <Button variant="primary" onPress={() => setAdding(true)}>
              Upload a file
            </Button>
          ) : undefined
        }
      />

      {canManage ? (
        <View
          style={{
            borderRadius: 8,
            borderWidth: 1,
            borderStyle: "dashed",
            borderColor: p.ruleStrong,
            paddingHorizontal: 16,
            paddingVertical: 18,
            marginBottom: 16,
          }}
        >
          <Text variant="body">
            Choose a PDF, PPTX, DOCX, TXT or MD file to add to this course.
          </Text>
          <Text variant="small" tone="ink3" style={{ marginTop: 3 }}>
            Up to 25 MB each. This demo build picks a file by name.
          </Text>
          <View style={{ marginTop: 10, alignItems: "flex-start" }}>
            <Button size="sm" onPress={() => setAdding(true)}>
              Choose a file
            </Button>
          </View>
        </View>
      ) : null}

      <View style={[styles.filters, { backgroundColor: p.sunken }]}>
        {FILTERS.map((option) => {
          const active = option.value === filter;
          const n =
            option.value === "all"
              ? documents.length
              : option.value === "class"
                ? classCount
                : fetchedCount;
          return (
            <Text
              key={option.value}
              variant="small"
              weight="600"
              tone={active ? "ink" : "ink2"}
              accessibilityRole="button"
              accessibilityState={{ selected: active }}
              onPress={() => setFilter(option.value)}
              style={[
                styles.filter,
                { backgroundColor: active ? p.surface : "transparent" },
              ]}
            >
              {option.label} ({n})
            </Text>
          );
        })}
      </View>

      {filter === "external" ? (
        <View style={{ backgroundColor: p.sunken, borderRadius: 8, padding: 12, marginBottom: 14 }}>
          <Text variant="small" tone="ink2">
            These were fetched automatically from allowed open sources, matched to this course’s
            topics. Nobody uploaded them. An admin controls which sources are used.
          </Text>
        </View>
      ) : null}

      <Panel flush>
        {!data ? (
          <View style={{ padding: 16 }}>
            <LoadingLines />
          </View>
        ) : shown.length === 0 ? (
          <View style={{ padding: 16 }}>
            <EmptyState title="Nothing here yet">
              {canManage
                ? "Upload a lecture PDF to get started. Fetched sources appear once a harvest has run."
                : "Your professor has not added materials for this filter yet."}
            </EmptyState>
          </View>
        ) : (
          <View>
            {shown.map((document, index) => (
              <View
                key={document.id}
                style={{
                  padding: 16,
                  borderTopWidth: index === 0 ? 0 : StyleSheet.hairlineWidth,
                  borderTopColor: p.rule,
                  gap: 8,
                }}
              >
                <View style={{ flexDirection: "row", gap: 10 }}>
                  <View style={{ flex: 1, minWidth: 0 }}>
                    <Text variant="label">{document.title}</Text>
                    {document.pages ? (
                      <Text variant="small" tone="ink3" style={{ marginTop: 2 }}>
                        {plural(document.pages, "page")}
                      </Text>
                    ) : null}
                    {document.error ? (
                      <Text variant="small" tone="critInk" style={{ marginTop: 3 }}>
                        {document.error}
                      </Text>
                    ) : null}
                  </View>
                  {statusCell(document)}
                </View>

                <View style={{ flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: 8 }}>
                  <OriginTag origin={document.origin} />
                  {document.sourceName ? (
                    <Text variant="small" tone="ink2">
                      {document.sourceName}
                    </Text>
                  ) : null}
                  {document.licence ? (
                    <Text variant="tiny" tone="ink3">
                      {document.licence}
                    </Text>
                  ) : null}
                </View>

                <View style={{ flexDirection: "row", alignItems: "center", gap: 10 }}>
                  <Text variant="tiny" tone="ink3" style={{ flex: 1 }}>
                    {relativeDay(document.addedAt)}
                    {document.addedBy ? ` · by ${document.addedBy}` : ""}
                  </Text>
                  {document.url ? (
                    <Text
                      variant="small"
                      weight="600"
                      accessibilityRole="link"
                      onPress={() => void Linking.openURL(document.url as string)}
                      style={{ textDecorationLine: "underline" }}
                    >
                      Open ↗
                    </Text>
                  ) : null}
                  {canManage && document.origin === "class" ? (
                    <Button size="sm" variant="danger" onPress={() => setToRemove(document)}>
                      Remove
                    </Button>
                  ) : null}
                </View>
              </View>
            ))}
          </View>
        )}
      </Panel>

      <Dialog open={adding} onClose={() => setAdding(false)} title="Add a file">
        <View style={{ gap: 14 }}>
          <View style={{ gap: 6 }}>
            <Text variant="small" tone="ink2">
              Try one of these, or type any supported file name:
            </Text>
            <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 6 }}>
              {SAMPLE_FILES.map((name) => (
                <Text
                  key={name}
                  variant="tiny"
                  accessibilityRole="button"
                  onPress={() => {
                    setFileName(name);
                    setUploadError(null);
                  }}
                  style={{
                    borderWidth: 1,
                    borderColor: p.ruleStrong,
                    borderRadius: 999,
                    paddingHorizontal: 10,
                    paddingVertical: 6,
                    backgroundColor: fileName === name ? p.sunken : p.surface,
                  }}
                >
                  {name}
                </Text>
              ))}
            </View>
          </View>
          <Field
            label="File name"
            hint="The mock backend only needs the name and size."
            error={uploadError}
          >
            <Input
              value={fileName}
              onChangeText={(value) => {
                setFileName(value);
                setUploadError(null);
              }}
              placeholder="Lecture 09 - Redox Reactions.pdf"
              autoCapitalize="none"
              autoCorrect={false}
            />
          </Field>
          <View style={{ flexDirection: "row", justifyContent: "flex-end", gap: 8 }}>
            <Button onPress={() => setAdding(false)}>Cancel</Button>
            <Button variant="primary" busy={uploading} onPress={() => void upload()}>
              Add to course
            </Button>
          </View>
        </View>
      </Dialog>

      <Dialog open={toRemove !== null} onClose={() => setToRemove(null)} title="Remove this file?">
        <Text variant="body" tone="ink2">
          <Text variant="body" weight="600">
            {toRemove?.title}
          </Text>{" "}
          will be removed from this course, and answers will stop citing it. This cannot be undone.
        </Text>
        <View style={{ flexDirection: "row", justifyContent: "flex-end", gap: 8, marginTop: 20 }}>
          <Button onPress={() => setToRemove(null)}>Keep it</Button>
          <Button variant="danger" busy={removing} onPress={() => void remove()}>
            Remove
          </Button>
        </View>
      </Dialog>
    </Screen>
  );
}

const styles = StyleSheet.create({
  filters: {
    flexDirection: "row",
    borderRadius: 8,
    padding: 4,
    marginBottom: 14,
    gap: 2,
  },
  filter: {
    flex: 1,
    textAlign: "center",
    paddingVertical: 8,
    borderRadius: 6,
  },
});
