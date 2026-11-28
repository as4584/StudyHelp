"use client";

import { CalendarClock, CalendarPlus, Plus, Trash2, Video } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { useAuth } from "@/components/auth";
import { useToast } from "@/components/toast";
import { Button, ErrorText, Field, inputCls, LinkButton, Section, Sheet, useAction } from "@/components/ui";
import { api, type Schemas } from "@/lib/api";
import { downloadIcs } from "@/lib/ics";
import { browserZone, formatDay, formatTime, formatWhen, timeZones, zonedToUtc } from "@/lib/time";

type Session = Schemas["SessionOut"];
type Slots = Schemas["SlotsOut"];
type Availability = Schemas["AvailabilityOut"];
type Range = Schemas["AvailabilityRange"];

/** The zone we show times in: the profile's if set, else this browser's. */
export function useTimeZone(): string {
  const { me } = useAuth();
  return me?.profile.time_zone || browserZone();
}

/** Re-renders every `ms` so countdowns stay current. */
function useNow(ms = 30_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(t);
  }, [ms]);
  return now;
}

const JOIN_EARLY_MS = 15 * 60_000;

function countdown(startMs: number, endMs: number, now: number): string {
  if (now >= endMs) return "This session has ended";
  if (now >= startMs) return "Happening now";
  const mins = Math.ceil((startMs - now) / 60_000);
  if (mins < 60) return `Starts in ${mins} min`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `Starts in ${hours} h ${mins % 60} min`;
  const days = Math.floor(hours / 24);
  return `Starts in ${days} day${days === 1 ? "" : "s"}${hours % 24 ? ` ${hours % 24} h` : ""}`;
}

/** Countdown plus a Join call button that turns prominent from 15 minutes before the start. */
export function SessionTiming({ session, compact = false }: { session: Session; compact?: boolean }) {
  const now = useNow();
  const start = Date.parse(session.starts_at);
  const end = Date.parse(session.ends_at);
  const live = now >= start - JOIN_EARLY_MS && now < end;
  return (
    <div className="flex flex-wrap items-center gap-3">
      <span data-testid="session-countdown" className={live ? "font-semibold text-tutor" : "text-[14px] text-ink-2"}>
        {countdown(start, end, now)}
      </span>
      {now < end && (
        <LinkButton
          href={`/tasks/${session.task_id}/call`}
          variant={live ? "primary" : "secondary"}
          className={live && !compact ? "animate-pulse" : ""}
        >
          <Video size={16} aria-hidden /> Join call
        </LinkButton>
      )}
    </div>
  );
}

/* ---------------------------------------------------------------- the task page card */

export function ScheduleCard({
  taskId,
  taskTitle,
  taskStatus,
  isStudent,
  otherName,
}: {
  taskId: string;
  taskTitle: string;
  taskStatus: string;
  isStudent: boolean;
  otherName: string;
}) {
  const zone = useTimeZone();
  const toast = useToast();
  const [session, setSession] = useState<Session | null | undefined>(undefined);
  const [changing, setChanging] = useState(false);
  const act = useAction();
  const bookable = taskStatus === "hired" || taskStatus === "paid";

  const load = useCallback(async () => {
    try {
      setSession(await api<Session | null>(`/tasks/${taskId}/session`));
    } catch {
      setSession(null);
    }
  }, [taskId]);
  useEffect(() => {
    void load();
  }, [load]);

  if (session === undefined) return null;
  if (!session && !bookable) return null;

  async function propose(startsAt: string) {
    const s = await act.run(() =>
      api<Session>(`/tasks/${taskId}/session`, { method: "PUT", body: { starts_at: startsAt } }),
    );
    if (s) {
      setSession(s);
      setChanging(false);
      toast(`Time sent. ${otherName} will confirm it.`);
    } else {
      void load();
    }
  }

  async function accept() {
    const s = await act.run(() => api<Session>(`/tasks/${taskId}/session/accept`, { method: "POST" }));
    if (s) {
      setSession(s);
      toast("Session confirmed.");
    }
  }

  const picker = isStudent ? (
    <SlotPicker taskId={taskId} zone={zone} onPick={propose} />
  ) : (
    <ProposeTime zone={zone} onPropose={propose} />
  );

  return (
    <Sheet className="p-5">
      <div className="flex items-center gap-2 font-semibold text-ink">
        <CalendarClock size={17} strokeWidth={2} aria-hidden /> Session time
      </div>
      {session ? (
        <div className="mt-2 space-y-3" data-testid="session-time">
          <p className="font-serif text-[19px] leading-snug text-ink">{formatWhen(session.starts_at, zone)}</p>
          <p className="text-[14px] text-muted">
            {session.status === "confirmed"
              ? "Confirmed by both of you."
              : session.can_accept
                ? `${otherName} suggested this time.`
                : `Waiting for ${otherName} to confirm.`}{" "}
            Times shown in {zone.replace(/_/g, " ")}.
          </p>
          {session.can_accept && (
            <Button onClick={() => accept()} loading={act.pending}>
              Accept this time
            </Button>
          )}
          <SessionTiming session={session} />
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" onClick={() => downloadIcs(session, taskTitle, otherName)}>
              <CalendarPlus size={16} aria-hidden /> Add to calendar
            </Button>
            {bookable && (
              <Button variant="quiet" onClick={() => setChanging((v) => !v)} aria-expanded={changing}>
                {changing ? "Keep this time" : "Suggest another time"}
              </Button>
            )}
          </div>
          {changing && picker}
        </div>
      ) : (
        <div className="mt-2 space-y-3">
          <p className="text-[14px] text-muted">
            {isStudent
              ? `Pick a time that suits you from ${otherName}'s open hours. Times are shown in ${zone.replace(/_/g, " ")}.`
              : `${otherName} hasn't picked a time yet. You can suggest one.`}
          </p>
          {picker}
        </div>
      )}
      <ErrorText error={act.error} />
    </Sheet>
  );
}

function SlotPicker({ taskId, zone, onPick }: { taskId: string; zone: string; onPick: (iso: string) => void }) {
  const [data, setData] = useState<Slots | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [chosen, setChosen] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    api<Slots>(`/tasks/${taskId}/slots`)
      .then((d) => live && setData(d))
      .catch((e) => live && setError(String(e.message ?? e)));
    return () => {
      live = false;
    };
  }, [taskId]);

  const days = useMemo(() => {
    const out = new Map<string, string[]>();
    for (const s of data?.slots ?? []) {
      const key = formatDay(s, zone);
      out.set(key, [...(out.get(key) ?? []), s]);
    }
    return [...out.entries()];
  }, [data, zone]);

  if (error) return <ErrorText error={error} />;
  if (!data) return <p className="text-[14px] text-muted">Loading open times…</p>;
  if (days.length === 0)
    return (
      <p className="text-[14px] text-muted">
        No open times in the next two weeks yet. Send a message in the chat to agree on one.
      </p>
    );
  return (
    <div className="space-y-4">
      <div className="max-h-80 space-y-4 overflow-y-auto pr-1" role="group" aria-label="Open times">
        {days.map(([day, slots]) => (
          <div key={day}>
            <div className="micro mb-2 text-muted">{day}</div>
            <div className="flex flex-wrap gap-2">
              {slots.map((s) => (
                <button
                  key={s}
                  type="button"
                  aria-pressed={chosen === s}
                  onClick={() => setChosen(s)}
                  className={`min-h-11 rounded-[7px] border px-3 text-[14px] font-semibold tnum sm:min-h-10 ${
                    chosen === s
                      ? "border-tutor bg-tutor text-white"
                      : "border-rule-strong bg-sheet text-ink hover:bg-paper"
                  }`}
                >
                  {formatTime(s, zone)}
                </button>
              ))}
            </div>
          </div>
        ))}
      </div>
      <Button disabled={!chosen} onClick={() => chosen && onPick(chosen)}>
        Request this time
      </Button>
    </div>
  );
}

function ProposeTime({ zone, onPropose }: { zone: string; onPropose: (iso: string) => void }) {
  const [value, setValue] = useState("");
  return (
    <form
      className="flex flex-wrap items-end gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (value) onPropose(zonedToUtc(value, zone).toISOString());
      }}
    >
      <div className="min-w-0 flex-1">
        <Field label="Suggest a time" hint={`In ${zone.replace(/_/g, " ")}. Sessions last one hour.`}>
          <input
            type="datetime-local"
            className={inputCls}
            value={value}
            required
            step={900}
            onChange={(e) => setValue(e.target.value)}
          />
        </Field>
      </div>
      <Button type="submit" variant="secondary" disabled={!value}>
        Suggest this time
      </Button>
    </form>
  );
}

/* ---------------------------------------------------------------- dashboards */

export function UpcomingSessions() {
  const zone = useTimeZone();
  const [list, setList] = useState<Session[] | null>(null);
  useEffect(() => {
    let live = true;
    api<Session[]>("/me/sessions")
      .then((l) => live && setList(l))
      .catch(() => live && setList([]));
    return () => {
      live = false;
    };
  }, []);
  if (!list || list.length === 0) return null;
  return (
    <Section title="Upcoming sessions" className="mb-10">
      <ul className="divide-y divide-rule" data-testid="upcoming-sessions">
        {list.map((s) => (
          <li key={s.task_id} className="flex flex-wrap items-center justify-between gap-3 py-3">
            <div className="min-w-0">
              <Link
                href={`/tasks/${s.task_id}`}
                className="inline-flex min-h-11 items-center font-semibold text-ink hover:underline"
              >
                {s.task_title}
              </Link>
              <div className="text-[14px] text-ink-2">
                {formatWhen(s.starts_at, zone)} · with {s.other_name}
                {s.status === "pending" && (
                  <span className="text-attention"> · {s.can_accept ? "needs your OK" : "awaiting confirmation"}</span>
                )}
              </div>
            </div>
            <SessionTiming session={s} compact />
          </li>
        ))}
      </ul>
    </Section>
  );
}

/* ---------------------------------------------------------------- tutor availability */

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

export function AvailabilityEditor() {
  const { me } = useAuth();
  const toast = useToast();
  const act = useAction();
  const [zone, setZone] = useState(me?.profile.time_zone || browserZone());
  const [ranges, setRanges] = useState<Range[] | null>(null);
  const [blocked, setBlocked] = useState<string[]>([]);
  const [newBlocked, setNewBlocked] = useState("");

  useEffect(() => {
    let live = true;
    api<Availability>("/me/availability")
      .then((a) => {
        if (!live) return;
        if (a.time_zone) setZone(a.time_zone);
        setRanges(a.ranges);
        setBlocked(a.blocked_dates);
      })
      .catch(() => live && setRanges([]));
    return () => {
      live = false;
    };
  }, []);

  if (ranges === null) return null;

  const update = (i: number, patch: Partial<Range>) =>
    setRanges(ranges.map((r, j) => (j === i ? { ...r, ...patch } : r)));

  async function save() {
    const out = await act.run(() =>
      api<Availability>("/me/availability", {
        method: "PUT",
        body: { time_zone: zone, ranges, blocked_dates: blocked },
      }),
    );
    if (out) {
      setRanges(out.ranges);
      setBlocked(out.blocked_dates);
      toast("Availability saved.");
    }
  }

  return (
    <Section title="Your weekly hours">
      <div className="space-y-5">
        <Field label="Time zone" hint="Students see your hours in their own time zone.">
          <select className={inputCls} value={zone} onChange={(e) => setZone(e.target.value)}>
            {timeZones(zone).map((z) => (
              <option key={z} value={z}>
                {z.replace(/_/g, " ")}
              </option>
            ))}
          </select>
        </Field>
        <ul className="space-y-3" aria-label="Weekly hours">
          {WEEKDAYS.map((name, day) => {
            const mine = ranges.map((r, i) => [r, i] as const).filter(([r]) => r.weekday === day);
            return (
              <li key={name} className="border-b border-rule pb-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[14px] font-semibold text-ink">{name}</span>
                  <Button
                    variant="quiet"
                    onClick={() => setRanges([...ranges, { weekday: day, start: "09:00", end: "17:00" }])}
                    aria-label={`Add hours on ${name}`}
                  >
                    <Plus size={15} aria-hidden /> Add hours
                  </Button>
                </div>
                {mine.length === 0 && <p className="text-[13px] text-muted">Unavailable</p>}
                {mine.map(([r, i]) => (
                  <div key={i} className="mt-2 flex flex-wrap items-center gap-2">
                    <input
                      type="time"
                      aria-label={`${name} from`}
                      className={`${inputCls} w-auto`}
                      value={r.start}
                      step={1800}
                      onChange={(e) => update(i, { start: e.target.value })}
                    />
                    <span className="text-[14px] text-muted">to</span>
                    <input
                      type="time"
                      aria-label={`${name} until`}
                      className={`${inputCls} w-auto`}
                      value={r.end === "24:00" ? "23:59" : r.end}
                      step={1800}
                      onChange={(e) => update(i, { end: e.target.value === "23:59" ? "24:00" : e.target.value })}
                    />
                    <Button
                      variant="quiet"
                      className="min-w-11"
                      aria-label={`Remove ${name} ${r.start} to ${r.end}`}
                      onClick={() => setRanges(ranges.filter((_, j) => j !== i))}
                    >
                      <Trash2 size={15} aria-hidden />
                    </Button>
                  </div>
                ))}
              </li>
            );
          })}
        </ul>
        <div>
          <div className="flex flex-wrap items-end gap-2">
            <div className="min-w-0 flex-1">
              <Field label="Days off" hint="No sessions can be booked on these dates.">
                <input
                  type="date"
                  className={inputCls}
                  value={newBlocked}
                  onChange={(e) => setNewBlocked(e.target.value)}
                />
              </Field>
            </div>
            <Button
              variant="secondary"
              disabled={!newBlocked}
              onClick={() => {
                if (!blocked.includes(newBlocked)) setBlocked([...blocked, newBlocked].sort());
                setNewBlocked("");
              }}
            >
              Add day off
            </Button>
          </div>
          {blocked.length > 0 && (
            <ul className="mt-3 flex flex-wrap gap-2" aria-label="Days off">
              {blocked.map((d) => (
                <li key={d} className="flex items-center gap-1 rounded-full border border-rule px-3 py-1 text-[13px]">
                  {d}
                  <button
                    type="button"
                    className="inline-flex min-h-11 min-w-11 items-center justify-center text-muted hover:text-danger"
                    aria-label={`Remove day off ${d}`}
                    onClick={() => setBlocked(blocked.filter((x) => x !== d))}
                  >
                    <Trash2 size={13} aria-hidden />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
        <Button onClick={() => save()} loading={act.pending}>
          Save hours
        </Button>
        <ErrorText error={act.error} />
      </div>
    </Section>
  );
}
