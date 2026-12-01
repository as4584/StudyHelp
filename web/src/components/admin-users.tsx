"use client";

import { useCallback, useEffect, useState } from "react";

import { Avatar, Button, EmptyState, ErrorText, Section, inputCls, useAction } from "@/components/ui";
import { useToast } from "@/components/toast";
import { api, type Schemas } from "@/lib/api";

type User = Schemas["AdminUserOut"];
type Action = "suspend" | "reactivate" | "make-admin" | "remove-admin" | "send-password-reset" | "resend-confirmation";

const NEEDS_CONFIRM: Action[] = ["make-admin", "remove-admin"];

function label(a: Action) {
  return {
    suspend: "Suspend",
    reactivate: "Reactivate",
    "make-admin": "Make admin",
    "remove-admin": "Remove admin",
    "send-password-reset": "Send password reset",
    "resend-confirmation": "Resend confirmation",
  }[a];
}

function done(a: Action, name: string) {
  return {
    suspend: `${name} suspended`,
    reactivate: `${name} reactivated`,
    "make-admin": `${name} is now an admin`,
    "remove-admin": `${name} is no longer an admin`,
    "send-password-reset": `Password reset email sent to ${name}`,
    "resend-confirmation": `Confirmation email sent to ${name}`,
  }[a];
}

/** Admin "People": search by name or email, then manage one account at a time. */
export function AdminUsers({ meId }: { meId: string }) {
  const [q, setQ] = useState("");
  const [users, setUsers] = useState<User[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<{ id: string; action: Action } | null>(null);
  const a = useAction();
  const toast = useToast();

  const load = useCallback(async (term: string) => {
    const qs = term.trim() ? `?q=${encodeURIComponent(term.trim())}` : "";
    setUsers(await api<User[]>(`/admin/users${qs}`));
  }, []);

  useEffect(() => {
    const t = setTimeout(() => void load(q).catch(() => setUsers([])), 250);
    return () => clearTimeout(t);
  }, [q, load]);

  const run = (u: User, action: Action) =>
    a.run(async () => {
      await api(`/admin/users/${u.id}/${action}`, { body: {} });
      setConfirm(null);
      setOpen(null);
      await load(q);
      toast(done(action, u.display_name));
    });

  const actionsFor = (u: User): Action[] => {
    const list: Action[] = [];
    if (u.id !== meId && u.role !== "admin") list.push(u.is_active ? "suspend" : "reactivate");
    if (u.role === "admin") list.push("remove-admin");
    else if (u.is_active) list.push("make-admin");
    list.push("send-password-reset");
    if (u.email_confirmed === false) list.push("resend-confirmation");
    return list;
  };

  return (
    <Section title={`People${users ? ` · ${users.length}` : ""}`}>
      <label className="mb-3 block">
        <span className="sr-only">Search people</span>
        <input
          type="search"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Search by name or email"
          maxLength={100}
          className={inputCls}
          data-testid="admin-user-search"
        />
      </label>
      <ErrorText error={a.error} />
      {users === null ? null : users.length === 0 ? (
        <EmptyState>No one matches that search.</EmptyState>
      ) : (
        <ul className="divide-y divide-rule" data-testid="admin-users">
          {users.map((u) => (
            <li key={u.id} className="py-2.5" data-testid="admin-user">
              <div className="flex items-start justify-between gap-3">
                <span className="flex min-w-0 items-start gap-2.5">
                  <Avatar name={u.display_name} tone={u.role === "tutor" ? "tutor" : "muted"} />
                  <span className="min-w-0">
                    <span className="block truncate text-[15px] font-semibold text-ink">{u.display_name}</span>
                    {u.email && <span className="block text-[13px] break-all text-ink-2">{u.email}</span>}
                    <span className="block text-[13px] text-muted">
                      <span className="capitalize">{u.role}</span>
                      {!u.is_active && <span className="text-danger"> · suspended</span>}
                      {" · joined "}
                      {new Date(u.created_at).toLocaleDateString([], {
                        month: "short",
                        day: "numeric",
                        year: "numeric",
                      })}
                      {u.email_confirmed === true && <span className="text-tutor"> · confirmed</span>}
                      {u.email_confirmed === false && <span className="text-attention"> · not confirmed</span>}
                    </span>
                  </span>
                </span>
                <button
                  type="button"
                  aria-expanded={open === u.id}
                  className="min-h-11 shrink-0 rounded-[6px] px-2.5 text-[13px] font-semibold text-ink-2 hover:bg-sunken"
                  onClick={() => {
                    setConfirm(null);
                    setOpen(open === u.id ? null : u.id);
                  }}
                >
                  Actions<span className="sr-only"> for {u.display_name}</span>
                </button>
              </div>
              {open === u.id && (
                <div className="mt-2 flex flex-wrap gap-2 pl-0 sm:pl-10" data-testid="admin-user-actions">
                  {confirm?.id === u.id ? (
                    <>
                      <span className="w-full text-[13px] text-ink-2">
                        {confirm.action === "make-admin"
                          ? `Give ${u.display_name} full admin rights? Their role changes to admin.`
                          : `Take admin rights away from ${u.display_name}?`}
                      </span>
                      <Button variant="secondary" onClick={() => run(u, confirm.action)}>
                        Yes, {label(confirm.action).toLowerCase()}
                      </Button>
                      <Button variant="quiet" onClick={() => setConfirm(null)}>
                        Cancel
                      </Button>
                    </>
                  ) : (
                    actionsFor(u).map((act) => (
                      <Button
                        key={act}
                        variant="secondary"
                        onClick={() =>
                          NEEDS_CONFIRM.includes(act) ? setConfirm({ id: u.id, action: act }) : run(u, act)
                        }
                      >
                        {label(act)}
                      </Button>
                    ))
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}
