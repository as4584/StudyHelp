"use client";

import { useCallback, useEffect, useState } from "react";

import { Button, ErrorText, Field, inputCls, Section, useAction } from "@/components/ui";
import { api, type Schemas } from "@/lib/api";

type Link = Schemas["GuardianLinkOut"];

/** Student desk: invite a parent or guardian to see sessions (read-only), or remove them. */
export function GuardianAccess() {
  const [links, setLinks] = useState<Link[] | null>(null);
  const [email, setEmail] = useState("");
  const { pending, error, run } = useAction();

  const load = useCallback(() => {
    api<Link[]>("/me/guardians")
      .then(setLinks)
      .catch(() => setLinks([]));
  }, []);
  useEffect(load, [load]);

  if (links === null) return null;
  return (
    <Section title="Parent or guardian access" className="mt-14">
      <p className="mb-4 max-w-[60ch] text-[14px] text-muted">
        A parent or guardian can see when your sessions are, what they cost and the recaps your tutors share. They never
        see your messages.
      </p>
      {links.length > 0 && (
        <ul className="mb-4 space-y-2" data-testid="guardian-links">
          {links.map((l) => (
            <li
              key={l.id}
              className="flex flex-wrap items-center justify-between gap-3 rounded-[8px] border border-rule bg-sheet px-4 py-3"
            >
              <span className="min-w-0 text-[14px] break-all text-ink">
                {l.guardian_email}{" "}
                <span className="text-muted">{l.status === "active" ? "· can see your sessions" : "· invited"}</span>
              </span>
              <Button
                variant="quiet"
                disabled={pending}
                onClick={() =>
                  run(async () => {
                    await api(`/me/guardians/${l.id}`, { method: "DELETE" });
                    load();
                  })
                }
              >
                Remove
              </Button>
            </li>
          ))}
        </ul>
      )}
      <form
        className="flex max-w-[32rem] flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            await api("/me/guardians", { body: { email: email.trim() } });
            setEmail("");
            load();
          });
        }}
      >
        <div className="min-w-0 flex-1 basis-56">
          <Field label="Their email">
            <input
              className={inputCls}
              type="email"
              required
              maxLength={254}
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </Field>
        </div>
        <Button type="submit" variant="secondary" loading={pending} disabled={!email.trim()}>
          Send invite
        </Button>
      </form>
      <ErrorText error={error} />
    </Section>
  );
}
