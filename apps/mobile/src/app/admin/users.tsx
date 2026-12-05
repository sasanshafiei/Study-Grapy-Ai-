import { useState } from "react";
import { View } from "react-native";

import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input, Select } from "@/components/ui/field";
import { EmptyState, ErrorNote, LoadingLines } from "@/components/ui/feedback";
import { PageHeader, Panel } from "@/components/ui/page";
import { Screen } from "@/components/ui/screen";
import { Status } from "@/components/ui/status";
import { Text } from "@/components/ui/text";
import { useToast } from "@/components/ui/toast";
import { useTheme } from "@/hooks/use-theme";
import { api, type Role, type User } from "@/lib/api";
import { errorMessage, relativeDay } from "@/lib/format";
import { useQuery } from "@/lib/use-query";

const ROLES: Role[] = ["student", "professor", "admin"];
const ROLE_LABEL: Record<Role, string> = {
  student: "Student",
  professor: "Professor",
  admin: "Admin",
};

function AddUserDialog({
  open,
  onClose,
  onAdded,
}: {
  open: boolean;
  onClose: () => void;
  onAdded: (user: User) => void;
}) {
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("student");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function reset() {
    setDisplayName("");
    setEmail("");
    setRole("student");
    setError(null);
  }

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      const user = await api.createUser({ displayName, email, role });
      onAdded(user);
      reset();
      onClose();
    } catch (reason) {
      setError(errorMessage(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      open={open}
      onClose={() => {
        reset();
        onClose();
      }}
      title="Add an account"
    >
      <View style={{ gap: 14 }}>
        <Field label="Full name">
          <Input
            value={displayName}
            onChangeText={setDisplayName}
            autoCapitalize="words"
            autoComplete="off"
          />
        </Field>
        <Field
          label="Email"
          hint="They set their own password the first time they sign in."
        >
          <Input
            value={email}
            onChangeText={setEmail}
            keyboardType="email-address"
            autoCapitalize="none"
            autoCorrect={false}
            autoComplete="off"
            placeholder="name@university.edu"
          />
        </Field>
        <Field label="Role">
          <Select
            title="Role"
            value={role}
            onChange={(value) => setRole(value as Role)}
            options={ROLES.map((r) => ({ value: r, label: ROLE_LABEL[r] }))}
          />
        </Field>

        {error ? (
          <View style={{ backgroundColor: "transparent" }}>
            <Text variant="small" tone="critInk">
              {error}
            </Text>
          </View>
        ) : null}

        <View style={{ flexDirection: "row", justifyContent: "flex-end", gap: 8 }}>
          <Button
            onPress={() => {
              reset();
              onClose();
            }}
          >
            Cancel
          </Button>
          <Button
            variant="primary"
            busy={busy}
            disabled={!displayName.trim() || !email.trim()}
            onPress={() => void submit()}
          >
            Add account
          </Button>
        </View>
      </View>
    </Dialog>
  );
}

function UserCard({
  user,
  working,
  onPatch,
}: {
  user: User;
  working: boolean;
  onPatch: (
    change: Partial<Pick<User, "role" | "status">>,
    note: string,
  ) => void;
}) {
  const p = useTheme();

  return (
    <View
      style={{
        paddingVertical: 14,
        borderTopWidth: 1,
        borderTopColor: p.rule,
        gap: 10,
        opacity: working ? 0.6 : 1,
      }}
    >
      <View style={{ flexDirection: "row", alignItems: "flex-start", gap: 10 }}>
        <View style={{ flex: 1 }}>
          <Text variant="label">{user.displayName}</Text>
          <Text variant="small" tone="ink3" style={{ marginTop: 2 }}>
            {user.email}
          </Text>
        </View>
        {user.status === "active" ? (
          <Status tone="good">Active</Status>
        ) : (
          <Status tone="neutral">Disabled</Status>
        )}
      </View>

      <Text variant="tiny" tone="ink3">
        {user.lastActiveAt ? `Last active ${relativeDay(user.lastActiveAt).toLowerCase()}` : "Never signed in"}
      </Text>

      <View style={{ flexDirection: "row", alignItems: "flex-end", gap: 8 }}>
        <View style={{ flex: 1 }}>
          <Text variant="tiny" tone="ink2" style={{ marginBottom: 5 }}>
            Role
          </Text>
          <Select
            title={`Role for ${user.displayName}`}
            value={user.role}
            disabled={working}
            onChange={(value) =>
              onPatch(
                { role: value as Role },
                `${user.displayName} is now a ${ROLE_LABEL[value as Role].toLowerCase()}.`,
              )
            }
            options={ROLES.map((role) => ({ value: role, label: ROLE_LABEL[role] }))}
          />
        </View>
        <Button
          size="sm"
          variant={user.status === "active" ? "danger" : "secondary"}
          disabled={working}
          onPress={() =>
            onPatch(
              { status: user.status === "active" ? "disabled" : "active" },
              user.status === "active"
                ? `${user.displayName} can no longer sign in.`
                : `${user.displayName} can sign in again.`,
            )
          }
        >
          {user.status === "active" ? "Disable" : "Enable"}
        </Button>
      </View>
    </View>
  );
}

export default function UsersScreen() {
  const toast = useToast();
  const { data, error, reload, setData } = useQuery("users", () => api.listUsers());
  const [adding, setAdding] = useState(false);
  const [working, setWorking] = useState<string | null>(null);

  async function patch(
    user: User,
    change: Partial<Pick<User, "role" | "status">>,
    note: string,
  ) {
    setWorking(user.id);
    try {
      const updated = await api.updateUser(user.id, change);
      setData((data ?? []).map((item) => (item.id === updated.id ? updated : item)));
      toast(note);
    } catch (reason) {
      toast(errorMessage(reason), "error");
    } finally {
      setWorking(null);
    }
  }

  if (error) {
    return (
      <Screen>
        <ErrorNote error={error} onRetry={reload} />
      </Screen>
    );
  }

  return (
    <Screen refreshing={!data} onRefresh={reload}>
      <PageHeader
        title="Users"
        description="Who can sign in, and what they are allowed to do."
        actions={
          <Button variant="primary" onPress={() => setAdding(true)}>
            Add an account
          </Button>
        }
      />

      <Panel flush>
        {!data ? (
          <View style={{ padding: 16 }}>
            <LoadingLines />
          </View>
        ) : data.length === 0 ? (
          <View style={{ padding: 16 }}>
            <EmptyState title="No accounts yet">
              Add the first one to get started.
            </EmptyState>
          </View>
        ) : (
          <View style={{ paddingHorizontal: 16 }}>
            {data.map((user) => (
              <UserCard
                key={user.id}
                user={user}
                working={working === user.id}
                onPatch={(change, note) => void patch(user, change, note)}
              />
            ))}
          </View>
        )}
      </Panel>

      <AddUserDialog
        open={adding}
        onClose={() => setAdding(false)}
        onAdded={(user) => {
          setData([...(data ?? []), user]);
          toast(`${user.displayName} can now sign in.`);
        }}
      />
    </Screen>
  );
}
