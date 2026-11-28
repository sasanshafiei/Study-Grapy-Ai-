"use client";

import { Search, UserPlus } from "lucide-react";
import { useState, type FormEvent } from "react";
import { api, type Role, type User } from "@/lib/api";
import { errorMessage, relativeDay } from "@/lib/format";
import { useQuery } from "@/lib/use-query";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input, Select } from "@/components/ui/field";
import { EmptyState, ErrorNote, LoadingLines } from "@/components/ui/feedback";
import { PageHeader } from "@/components/ui/page";
import { Status } from "@/components/ui/status";
import { useToast } from "@/components/ui/toast";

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

  async function submit(event: FormEvent) {
    event.preventDefault();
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
      <form onSubmit={submit} className="space-y-4" noValidate>
        <Field label="Full name" htmlFor="new-name">
          <Input
            id="new-name"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            autoComplete="off"
            required
          />
        </Field>
        <Field
          label="Email"
          htmlFor="new-email"
          hint="They set their own password the first time they sign in."
        >
          <Input
            id="new-email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="name@university.edu"
            autoComplete="off"
            required
          />
        </Field>
        <Field label="Role" htmlFor="new-role">
          <Select id="new-role" value={role} onChange={(e) => setRole(e.target.value as Role)}>
            {ROLES.map((r) => (
              <option key={r} value={r}>
                {ROLE_LABEL[r]}
              </option>
            ))}
          </Select>
        </Field>

        {error ? (
          <p role="alert" className="rounded-md bg-crit-wash px-3 py-2 text-sm text-crit-ink">
            {error}
          </p>
        ) : null}

        <div className="flex justify-end gap-2 pt-1">
          <Button
            onClick={() => {
              reset();
              onClose();
            }}
          >
            Cancel
          </Button>
          <Button type="submit" variant="brand" busy={busy}>
            Add account
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export default function UsersPage() {
  const toast = useToast();
  const { data, error, reload, setData } = useQuery("users", () => api.listUsers());
  const [adding, setAdding] = useState(false);
  const [working, setWorking] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const term = search.trim().toLowerCase();
  const shown = (data ?? []).filter((u) => `${u.displayName} ${u.email}`.toLowerCase().includes(term));

  async function patch(user: User, change: Partial<Pick<User, "role" | "status">>, note: string) {
    setWorking(user.id);
    try {
      const updated = await api.updateUser(user.id, change);
      setData((data ?? []).map((u) => (u.id === updated.id ? updated : u)));
      toast(note);
    } catch (reason) {
      toast(errorMessage(reason), "error");
    } finally {
      setWorking(null);
    }
  }

  if (error) return <ErrorNote error={error} onRetry={reload} />;

  return (
    <>
      <PageHeader
        title="Users"
        description="Who can sign in, and what they are allowed to do."
        actions={
          <Button
            variant="brand"
            icon={<UserPlus className="size-4" aria-hidden />}
            onClick={() => setAdding(true)}
          >
            Add an account
          </Button>
        }
      />

      {data ? (
        <>
          <dl className="mb-5 grid gap-4 sm:grid-cols-3">
            {ROLES.map((role) => (
              <div key={role} className="card p-5">
                <dt className="text-sm font-semibold text-ink-2">{ROLE_LABEL[role]}s</dt>
                <dd className="mt-1 text-[32px] leading-none font-extrabold text-ink">
                  {data.filter((u) => u.role === role).length}
                </dd>
              </div>
            ))}
          </dl>
          <label className="relative mb-4 flex max-w-sm items-center">
            <Search className="pointer-events-none absolute left-4 size-4 text-ink-3" aria-hidden />
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search by name or email"
              aria-label="Search accounts"
              className="h-12 w-full rounded-full border border-rule-strong bg-surface pr-4 pl-11 text-[15px] text-ink placeholder:text-ink-3"
            />
          </label>
        </>
      ) : null}

      {!data ? (
        <div className="card p-5">
          <LoadingLines label="Loading accounts" />
        </div>
      ) : shown.length === 0 ? (
        <div className="card p-5">
          <EmptyState title={term ? "No accounts match your search" : "No accounts yet"}>
            {term ? "Try part of a name or email address." : "Add the first one to get started."}
          </EmptyState>
        </div>
      ) : (
        <ul aria-label="Accounts" className="space-y-3">
          {shown.map((user) => (
            <li
              key={user.id}
              className={`card flex flex-wrap items-center gap-x-5 gap-y-3 p-4 sm:px-5 ${working === user.id ? "opacity-60" : ""}`}
            >
              <span aria-hidden className="flex size-11 shrink-0 items-center justify-center rounded-full bg-cover font-extrabold text-cover-ink">
                {user.displayName
                  .split(" ")
                  .map((word) => word[0])
                  .slice(0, 2)
                  .join("")}
              </span>
              <div className="min-w-0 flex-1 basis-52">
                <p className="font-bold text-ink">{user.displayName}</p>
                <p className="text-sm break-all text-ink-3">{user.email}</p>
              </div>
              <p className="w-36 text-sm text-ink-2">
                <span className="block text-ink-3">Last active</span>
                {user.lastActiveAt ? relativeDay(user.lastActiveAt) : "Never signed in"}
              </p>
              <span className="w-24">
                {user.status === "active" ? (
                  <Status tone="good">Active</Status>
                ) : (
                  <Status tone="neutral">Disabled</Status>
                )}
              </span>
              <Select
                aria-label={`Role for ${user.displayName}`}
                value={user.role}
                disabled={working === user.id}
                onChange={(e) =>
                  void patch(
                    user,
                    { role: e.target.value as Role },
                    `${user.displayName} is now a ${ROLE_LABEL[e.target.value as Role].toLowerCase()}.`,
                  )
                }
                className="!w-36 !rounded-xl text-sm"
              >
                {ROLES.map((r) => (
                  <option key={r} value={r}>
                    {ROLE_LABEL[r]}
                  </option>
                ))}
              </Select>
              <Button
                size="sm"
                className="w-20"
                variant={user.status === "active" ? "danger" : "secondary"}
                disabled={working === user.id}
                onClick={() =>
                  void patch(
                    user,
                    { status: user.status === "active" ? "disabled" : "active" },
                    user.status === "active"
                      ? `${user.displayName} can no longer sign in.`
                      : `${user.displayName} can sign in again.`,
                  )
                }
              >
                {user.status === "active" ? "Disable" : "Enable"}
              </Button>
            </li>
          ))}
        </ul>
      )}

      <AddUserDialog
        open={adding}
        onClose={() => setAdding(false)}
        onAdded={(user) => {
          setData([...(data ?? []), user]);
          toast(`${user.displayName} can now sign in.`);
        }}
      />
    </>
  );
}
