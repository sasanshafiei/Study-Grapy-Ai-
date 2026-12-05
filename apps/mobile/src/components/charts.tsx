import { useState, type ReactNode } from "react";
import {
  Pressable,
  StyleSheet,
  View,
  type LayoutChangeEvent,
} from "react-native";

import { Radius } from "@/constants/theme";
import { useTheme } from "@/hooks/use-theme";

import { Button } from "@/components/ui/button";
import { Text } from "@/components/ui/text";

export interface ChartPoint {
  label: string;
  longLabel: string;
  value: number | null;
  detail?: string;
}

const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n));

function niceMax(value: number): number {
  if (value <= 0) return 1;
  const power = Math.pow(10, Math.floor(Math.log10(value)));
  const fraction = value / power;
  const nice = fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 5 ? 5 : 10;
  return nice * power;
}

function useWidth() {
  const [width, setWidth] = useState(0);
  const onLayout = (event: LayoutChangeEvent) =>
    setWidth(Math.floor(event.nativeEvent.layout.width));
  return { width, onLayout };
}

function axisLabelIndexes(count: number): number[] {
  if (count <= 1) return [0];
  if (count <= 5) return Array.from({ length: count }, (_, i) => i);
  return [0, Math.floor((count - 1) / 2), count - 1];
}

// --- Line: change over time ---------------------------------------------------

export function TrendLine({
  points,
  format,
  max = 1,
  emptyValue = "No data",
  height = 190,
}: {
  points: ChartPoint[];
  format: (value: number) => string;
  max?: number;
  emptyValue?: string;
  height?: number;
}) {
  const p = useTheme();
  const { width, onLayout } = useWidth();
  const [active, setActive] = useState<number | null>(null);

  const M = { top: 30, right: 14, bottom: 24, left: 40 };
  const plotW = Math.max(0, width - M.left - M.right);
  const plotH = height - M.top - M.bottom;
  const count = points.length;
  const x = (i: number) => M.left + (count > 1 ? (i / (count - 1)) * plotW : plotW / 2);
  const y = (v: number) => M.top + plotH * (1 - v / max);
  const baseline = M.top + plotH;
  const activePoint = active === null ? null : points[active];

  const segments: { key: number; left: number; top: number; length: number; angle: number }[] = [];
  for (let i = 1; i < count; i += 1) {
    const a = points[i - 1].value;
    const b = points[i].value;
    if (a === null || b === null) continue;
    const x1 = x(i - 1);
    const y1 = y(a);
    const x2 = x(i);
    const y2 = y(b);
    const length = Math.hypot(x2 - x1, y2 - y1);
    segments.push({
      key: i,
      left: (x1 + x2) / 2 - length / 2,
      top: (y1 + y2) / 2 - 1,
      length,
      angle: (Math.atan2(y2 - y1, x2 - x1) * 180) / Math.PI,
    });
  }

  return (
    <View style={{ height }} onLayout={onLayout}>
      {width > 0 ? (
        <>
          {[0, max / 2, max].map((t) => (
            <View
              key={t}
              style={{
                position: "absolute",
                left: M.left,
                width: plotW,
                top: y(t),
                height: StyleSheet.hairlineWidth,
                backgroundColor: t === 0 ? p.axis : p.grid,
              }}
            />
          ))}
          {[0, max / 2, max].map((t) => (
            <Text
              key={`l${t}`}
              variant="tiny"
              tone="ink3"
              style={{ position: "absolute", left: 0, width: M.left - 6, top: y(t) - 8, textAlign: "right" }}
            >
              {format(t)}
            </Text>
          ))}

          {axisLabelIndexes(count).map((i) => (
            <Text
              key={`x${i}`}
              variant="tiny"
              tone="ink3"
              style={{
                position: "absolute",
                left: x(i) - 30,
                width: 60,
                top: baseline + 5,
                textAlign: "center",
              }}
            >
              {points[i].label}
            </Text>
          ))}

          {segments.map((s) => (
            <View
              key={s.key}
              style={{
                position: "absolute",
                left: s.left,
                top: s.top,
                width: s.length,
                height: 2,
                borderRadius: 1,
                backgroundColor: p.series,
                transform: [{ rotate: `${s.angle}deg` }],
              }}
            />
          ))}

          {points.map((point, i) =>
            point.value === null ? null : (
              <View
                key={`d${i}`}
                style={{
                  position: "absolute",
                  left: x(i) - 4,
                  top: y(point.value) - 4,
                  width: 8,
                  height: 8,
                  borderRadius: 4,
                  backgroundColor: p.series,
                  borderWidth: 1.5,
                  borderColor: p.surface,
                }}
              />
            ),
          )}

          <Pressable
            accessibilityLabel="Chart. Tap to read a value."
            style={{ position: "absolute", left: M.left, top: M.top, width: plotW, height: plotH }}
            onPress={(event) => {
              const ratio = plotW > 0 ? event.nativeEvent.locationX / plotW : 0;
              const next = clamp(Math.round(ratio * (count - 1)), 0, count - 1);
              setActive((current) => (current === next ? null : next));
            }}
          />

          {active !== null && activePoint ? (
            <View
              pointerEvents="none"
              style={[
                styles.tooltip,
                {
                  backgroundColor: p.surface,
                  borderColor: p.rule,
                  left: clamp(x(active) - 70, 0, Math.max(0, width - 140)),
                },
              ]}
            >
              <Text variant="label" center>
                {activePoint.value === null ? emptyValue : format(activePoint.value)}
              </Text>
              <Text variant="tiny" tone="ink2" center>
                {activePoint.longLabel}
              </Text>
              {activePoint.detail ? (
                <Text variant="tiny" tone="ink3" center>
                  {activePoint.detail}
                </Text>
              ) : null}
            </View>
          ) : null}
        </>
      ) : null}
    </View>
  );
}

// --- Columns: amount per day --------------------------------------------------

export function Columns({
  points,
  format,
  height = 190,
}: {
  points: ChartPoint[];
  format: (value: number) => string;
  height?: number;
}) {
  const p = useTheme();
  const { width, onLayout } = useWidth();
  const [active, setActive] = useState<number | null>(null);

  const M = { top: 30, right: 6, bottom: 24, left: 40 };
  const plotW = Math.max(0, width - M.left - M.right);
  const plotH = height - M.top - M.bottom;
  const count = points.length;
  const values = points.map((point) => point.value ?? 0);
  const top = niceMax(Math.max(...values, 0));
  const band = count > 0 ? plotW / count : 0;
  const barW = clamp(band - 3, 2, 22);
  const y = (v: number) => M.top + plotH * (1 - v / top);
  const activePoint = active === null ? null : points[active];

  return (
    <View style={{ height }} onLayout={onLayout}>
      {width > 0 ? (
        <>
          {[0, top / 2, top].map((t) => (
            <View
              key={t}
              style={{
                position: "absolute",
                left: M.left,
                width: plotW,
                top: y(t),
                height: StyleSheet.hairlineWidth,
                backgroundColor: t === 0 ? p.axis : p.grid,
              }}
            />
          ))}
          {[0, top / 2, top].map((t) => (
            <Text
              key={`l${t}`}
              variant="tiny"
              tone="ink3"
              style={{ position: "absolute", left: 0, width: M.left - 6, top: y(t) - 8, textAlign: "right" }}
            >
              {format(t)}
            </Text>
          ))}

          {axisLabelIndexes(count).map((i) => (
            <Text
              key={`x${i}`}
              variant="tiny"
              tone="ink3"
              style={{
                position: "absolute",
                left: M.left + band * i - 26,
                width: 52,
                top: M.top + plotH + 5,
                textAlign: "center",
              }}
            >
              {points[i].label}
            </Text>
          ))}

          <View
            style={{
              position: "absolute",
              left: M.left,
              top: M.top,
              width: plotW,
              height: plotH,
              flexDirection: "row",
              alignItems: "flex-end",
            }}
          >
            {points.map((point, i) => {
              const v = point.value ?? 0;
              const h = Math.max(0, baselineHeight(v, top, plotH));
              const dim = active !== null && active !== i;
              return (
                <Pressable
                  key={i}
                  accessibilityLabel={`${point.longLabel}: ${format(v)}`}
                  style={{ flex: 1, height: plotH, alignItems: "center", justifyContent: "flex-end" }}
                  onPress={() => setActive((current) => (current === i ? null : i))}
                >
                  {h > 0 ? (
                    <View
                      style={{
                        width: barW,
                        height: h,
                        borderTopLeftRadius: 3,
                        borderTopRightRadius: 3,
                        backgroundColor: p.series,
                        opacity: dim ? 0.45 : 1,
                      }}
                    />
                  ) : null}
                </Pressable>
              );
            })}
          </View>

          {active !== null && activePoint ? (
            <View
              pointerEvents="none"
              style={[
                styles.tooltip,
                {
                  backgroundColor: p.surface,
                  borderColor: p.rule,
                  left: clamp(M.left + band * (active + 0.5) - 70, 0, Math.max(0, width - 140)),
                },
              ]}
            >
              <Text variant="label" center>
                {format(activePoint.value ?? 0)}
              </Text>
              <Text variant="tiny" tone="ink2" center>
                {activePoint.longLabel}
              </Text>
              {activePoint.detail ? (
                <Text variant="tiny" tone="ink3" center>
                  {activePoint.detail}
                </Text>
              ) : null}
            </View>
          ) : null}
        </>
      ) : null}
    </View>
  );
}

function baselineHeight(value: number, top: number, plotH: number): number {
  return (value / top) * plotH;
}

// --- A chart inside a panel, with its table twin ------------------------------

export function ChartPanel({
  title,
  description,
  points,
  valueHeading,
  format,
  emptyValue = "No data",
  children,
}: {
  title: string;
  description?: string;
  points: ChartPoint[];
  valueHeading: string;
  format: (value: number) => string;
  emptyValue?: string;
  children: ReactNode;
}) {
  const p = useTheme();
  const [asTable, setAsTable] = useState(false);

  return (
    <View style={[styles.panel, { backgroundColor: p.surface, borderColor: p.rule }]}>
      <View style={styles.panelHead}>
        <View style={{ flex: 1 }}>
          <Text variant="subtitle">{title}</Text>
          {description ? (
            <Text variant="small" tone="ink2" style={{ marginTop: 2 }}>
              {description}
            </Text>
          ) : null}
        </View>
        <Button size="sm" variant="quiet" onPress={() => setAsTable((v) => !v)}>
          {asTable ? "Chart" : "List"}
        </Button>
      </View>
      <View style={{ paddingHorizontal: 16, paddingBottom: 14 }}>
        {asTable ? (
          <View>
            <View style={[styles.tableRow, { borderBottomColor: p.rule }]}>
              <Text variant="tiny" tone="ink2" style={{ flex: 1 }}>
                Day
              </Text>
              <Text variant="tiny" tone="ink2" style={{ width: 72, textAlign: "right" }}>
                {valueHeading}
              </Text>
            </View>
            {points.map((point) => (
              <View key={point.longLabel} style={[styles.tableRow, { borderBottomColor: p.rule }]}>
                <Text variant="small" style={{ flex: 1 }}>
                  {point.longLabel}
                </Text>
                <Text variant="small" weight="600" style={{ width: 72, textAlign: "right" }}>
                  {point.value === null ? emptyValue : format(point.value)}
                </Text>
              </View>
            ))}
          </View>
        ) : (
          children
        )}
      </View>
    </View>
  );
}

// --- Meter list: one ratio per named row ---------------------------------------

export interface MeterRow {
  id: string;
  name: string;
  /** 0 to 1. */
  value: number;
  note?: string;
  flag?: ReactNode;
}

export function MeterList({ rows, valueName }: { rows: MeterRow[]; valueName: string }) {
  const p = useTheme();
  return (
    <View>
      {rows.map((row, index) => (
        <View
          key={row.id}
          style={{
            paddingVertical: 12,
            borderTopWidth: index === 0 ? 0 : StyleSheet.hairlineWidth,
            borderTopColor: p.rule,
          }}
        >
          <View style={{ flexDirection: "row", alignItems: "flex-start", gap: 12 }}>
            <Text variant="label" style={{ flex: 1 }}>
              {row.name}
            </Text>
            <Text variant="label">{Math.round(row.value * 100)}%</Text>
          </View>
          <View
            accessibilityLabel={`${row.name}: ${valueName}`}
            style={{
              height: 8,
              borderRadius: 4,
              backgroundColor: p.seriesTrack,
              marginTop: 7,
              overflow: "hidden",
            }}
          >
            <View
              style={{
                height: "100%",
                width: `${Math.round(row.value * 100)}%`,
                borderRadius: 4,
                backgroundColor: p.series,
              }}
            />
          </View>
          {row.flag || row.note ? (
            <View
              style={{
                flexDirection: "row",
                flexWrap: "wrap",
                alignItems: "center",
                gap: 6,
                marginTop: 5,
              }}
            >
              {row.flag}
              {row.note ? (
                <Text variant="tiny" tone="ink3" style={{ flexShrink: 1 }}>
                  {row.note}
                </Text>
              ) : null}
            </View>
          ) : null}
        </View>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  panel: { borderRadius: Radius.lg, borderWidth: 1 },
  panelHead: {
    flexDirection: "row",
    alignItems: "flex-start",
    gap: 12,
    paddingHorizontal: 16,
    paddingTop: 14,
    paddingBottom: 6,
  },
  tooltip: {
    position: "absolute",
    top: 0,
    width: 140,
    borderWidth: 1,
    borderRadius: Radius.md,
    paddingHorizontal: 8,
    paddingVertical: 5,
    shadowColor: "#000",
    shadowOpacity: 0.12,
    shadowRadius: 6,
    shadowOffset: { width: 0, height: 2 },
    elevation: 2,
  },
  tableRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    paddingVertical: 6,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
});
