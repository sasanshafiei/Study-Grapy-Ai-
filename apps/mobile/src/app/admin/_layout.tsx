import { Redirect, Tabs, type Href } from "expo-router";

import { TabGlyph, useTabScreenOptions } from "@/components/shell/tabs";
import { HOME, useSession } from "@/lib/session";

export default function AdminLayout() {
  const session = useSession();
  const screenOptions = useTabScreenOptions();

  if (!session) return <Redirect href="/login" />;
  if (session.user.role !== "admin") {
    return <Redirect href={HOME[session.user.role] as Href} />;
  }

  return (
    <Tabs screenOptions={screenOptions}>
      <Tabs.Screen
        name="index"
        options={{
          title: "Overview",
          tabBarIcon: ({ color }) => <TabGlyph glyph="▤" color={color} />,
        }}
      />
      <Tabs.Screen
        name="users"
        options={{
          title: "Users",
          tabBarIcon: ({ color }) => <TabGlyph glyph="◍" color={color} />,
        }}
      />
      <Tabs.Screen
        name="sources"
        options={{
          title: "Sources",
          tabBarIcon: ({ color }) => <TabGlyph glyph="◈" color={color} />,
        }}
      />
    </Tabs>
  );
}
