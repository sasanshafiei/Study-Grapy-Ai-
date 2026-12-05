import { Redirect, Tabs, type Href } from "expo-router";

import { CourseProvider } from "@/components/shell/course";
import { TabGlyph, useTabScreenOptions } from "@/components/shell/tabs";
import { HOME, useSession } from "@/lib/session";

export default function StudentLayout() {
  const session = useSession();
  const screenOptions = useTabScreenOptions();

  if (!session) return <Redirect href="/login" />;
  if (session.user.role !== "student") {
    return <Redirect href={HOME[session.user.role] as Href} />;
  }

  return (
    <CourseProvider>
      <Tabs screenOptions={screenOptions}>
        <Tabs.Screen
          name="index"
          options={{
            title: "Today",
            tabBarIcon: ({ color }) => <TabGlyph glyph="◎" color={color} />,
          }}
        />
        <Tabs.Screen
          name="ask"
          options={{
            title: "Ask",
            tabBarIcon: ({ color }) => <TabGlyph glyph="✦" color={color} />,
          }}
        />
        <Tabs.Screen
          name="practice"
          options={{
            title: "Practice",
            tabBarIcon: ({ color }) => <TabGlyph glyph="☑" color={color} />,
          }}
        />
        <Tabs.Screen
          name="materials"
          options={{
            title: "Materials",
            tabBarIcon: ({ color }) => <TabGlyph glyph="▤" color={color} />,
          }}
        />
      </Tabs>
    </CourseProvider>
  );
}
