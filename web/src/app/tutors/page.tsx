"use client";

import { ArrowRight, Languages, Search } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { useRequireRole } from "@/components/auth";
import { TutorReviews } from "@/components/tutor-reviews";
import {
  Avatar,
  EmptyState,
  LinkButton,
  LoadError,
  PageHeader,
  Skeleton,
  Stars,
  VerificationBadges,
  inputCls,
} from "@/components/ui";
import { api, LANGUAGES, LEVELS, money } from "@/lib/api";
import type { components } from "@/lib/api-types";

type Tutor = components["schemas"]["PublicTutorOut"];

const PAGE = 12;

const SORTS: Record<string, string> = {
  recommended: "Recommended",
  price_low: "Price: low to high",
  price_high: "Price: high to low",
  experience: "Most experience",
  newest: "Newest",
};

// Hourly price bands, in cents. The API does the filtering; these are just the choices.
const PRICES: Record<string, [number | null, number | null]> = {
  any: [null, null],
  "0-1500": [null, 1500],
  "1500-3000": [1500, 3000],
  "3000-5000": [3000, 5000],
  "5000+": [5000, null],
};
const PRICE_LABELS: Record<string, string> = {
  any: "Any price",
  "0-1500": "Up to $15/hr",
  "1500-3000": "$15–$30/hr",
  "3000-5000": "$30–$50/hr",
  "5000+": "$50+/hr",
};

type Filters = { subject: string; name: string; language: string; price: string; sort: string };
const EMPTY: Filters = { subject: "", name: "", language: "", price: "any", sort: "recommended" };

function query(f: Filters, offset: number): string {
  const p = new URLSearchParams({ limit: String(PAGE), offset: String(offset), sort: f.sort });
  if (f.subject) p.set("subject", f.subject);
  if (f.name) p.set("q", f.name);
  if (f.language) p.set("language", f.language);
  const [min, max] = PRICES[f.price] ?? [null, null];
  if (min != null) p.set("min_rate_cents", String(min));
  if (max != null) p.set("max_rate_cents", String(max));
  return `/tutors?${p}`;
}

const selectCls = `${inputCls} pr-8`;

/** Students browse approved tutors and filter by subject, language, price and name. */
export default function TutorDirectory() {
  useRequireRole("student");
  const [draft, setDraft] = useState({ subject: "", name: "" });
  const [filters, setFilters] = useState<Filters>(EMPTY);
  const [tutors, setTutors] = useState<Tutor[] | null>(null);
  const [more, setMore] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (f: Filters) => {
    setError(null);
    setTutors(null);
    try {
      const page = await api<Tutor[]>(query(f, 0));
      setTutors(page);
      setMore(page.length === PAGE);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't load tutors");
    }
  }, []);

  useEffect(() => {
    void load(filters);
  }, [load, filters]);

  const loadMore = async () => {
    if (!tutors) return;
    setLoadingMore(true);
    try {
      const page = await api<Tutor[]>(query(filters, tutors.length));
      setTutors([...tutors, ...page]);
      setMore(page.length === PAGE);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't load more tutors");
    } finally {
      setLoadingMore(false);
    }
  };

  const set = (patch: Partial<Filters>) => setFilters((f) => ({ ...f, ...patch }));
  const filtered = JSON.stringify(filters) !== JSON.stringify(EMPTY);
  const ask = (s: string | null) => (s ? `/student/tasks/new?subject=${encodeURIComponent(s)}` : "/student/tasks/new");

  return (
    <div>
      <PageHeader
        title="Tutors"
        lede="Browse the tutors on StudyHelp. Post a request and the tutors who teach that subject send you offers."
      />

      <section
        aria-labelledby="lang-heading"
        className="mb-6 flex items-start gap-3 rounded-[12px] border border-tutor/30 bg-tutor/5 p-4"
      >
        <Languages size={22} strokeWidth={1.8} className="mt-0.5 shrink-0 text-tutor" aria-hidden />
        <div className="min-w-0 flex-1">
          <h2 id="lang-heading" className="text-[15px] font-semibold text-ink">
            Learn in your language
          </h2>
          <p className="mt-0.5 text-[14px] text-ink-2">
            Every chat translates automatically, so you can work with any tutor. Prefer someone who speaks your
            language? Pick it here.
          </p>
          <label htmlFor="tutor-language" className="sr-only">
            Language spoken
          </label>
          <select
            id="tutor-language"
            className={`${selectCls} mt-3 max-w-[18rem]`}
            value={filters.language}
            onChange={(e) => set({ language: e.target.value })}
          >
            <option value="">Any language</option>
            {Object.entries(LANGUAGES).map(([code, label]) => (
              <option key={code} value={code}>
                {label}
              </option>
            ))}
          </select>
        </div>
      </section>

      <form
        role="search"
        className="mb-8 grid gap-3 sm:grid-cols-2 lg:grid-cols-4"
        onSubmit={(e) => {
          e.preventDefault();
          set({ subject: draft.subject.trim(), name: draft.name.trim() });
        }}
      >
        <div>
          <label htmlFor="tutor-subject" className="mb-1 block text-[13px] font-medium text-ink-2">
            Subject
          </label>
          <input
            id="tutor-subject"
            className={inputCls}
            placeholder="e.g. Math"
            value={draft.subject}
            onChange={(e) => setDraft((d) => ({ ...d, subject: e.target.value }))}
          />
        </div>
        <div>
          <label htmlFor="tutor-name" className="mb-1 block text-[13px] font-medium text-ink-2">
            Tutor name
          </label>
          <input
            id="tutor-name"
            className={inputCls}
            placeholder="Search by name"
            value={draft.name}
            onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))}
          />
        </div>
        <div>
          <label htmlFor="tutor-price" className="mb-1 block text-[13px] font-medium text-ink-2">
            Price
          </label>
          <select
            id="tutor-price"
            className={selectCls}
            value={filters.price}
            onChange={(e) => set({ price: e.target.value })}
          >
            {Object.entries(PRICE_LABELS).map(([k, label]) => (
              <option key={k} value={k}>
                {label}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="tutor-sort" className="mb-1 block text-[13px] font-medium text-ink-2">
            Sort by
          </label>
          <select
            id="tutor-sort"
            className={selectCls}
            value={filters.sort}
            onChange={(e) => set({ sort: e.target.value })}
          >
            {Object.entries(SORTS).map(([k, label]) => (
              <option key={k} value={k}>
                {label}
              </option>
            ))}
          </select>
        </div>
        <div className="flex gap-2 sm:col-span-2 lg:col-span-4">
          <button
            type="submit"
            className="inline-flex min-h-11 shrink-0 items-center gap-1.5 rounded-[8px] bg-ink px-4 text-[14px] font-semibold text-white hover:bg-ink-2"
          >
            <Search size={15} strokeWidth={2} aria-hidden /> Search
          </button>
          {filtered && (
            <button
              type="button"
              className="min-h-11 shrink-0 px-2 text-[14px] font-medium text-muted hover:text-ink"
              onClick={() => {
                setDraft({ subject: "", name: "" });
                setFilters(EMPTY);
              }}
            >
              Clear
            </button>
          )}
        </div>
      </form>

      {error ? (
        <LoadError error={error} onRetry={() => void load(filters)} />
      ) : tutors === null ? (
        <Skeleton lines={4} />
      ) : tutors.length === 0 ? (
        <EmptyState action={<LinkButton href={ask(filters.subject || null)}>Post a request anyway</LinkButton>}>
          {filters.subject
            ? `No tutors list “${filters.subject}” with these filters yet.`
            : filtered
              ? "No tutors match these filters yet."
              : "No tutors are listed yet."}{" "}
          Post a request and we&apos;ll match you as tutors join.
        </EmptyState>
      ) : (
        <>
          <ul className="grid gap-4 sm:grid-cols-2" aria-label="Tutors">
            {tutors.map((t) => (
              <li key={t.user_id} className="flex min-w-0 flex-col rounded-[12px] border border-rule bg-sheet p-5">
                <div className="flex items-center gap-3.5">
                  <Avatar name={t.display_name} tone="tutor" src={t.avatar_url} large />
                  <div className="min-w-0">
                    <h2 className="truncate text-[16px] font-semibold text-ink">{t.display_name}</h2>
                    <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-muted">
                      <Stars value={t.rating_avg} count={t.rating_count} />
                      {t.years_experience != null && (
                        <span>
                          {t.years_experience} {t.years_experience === 1 ? "year" : "years"} teaching
                        </span>
                      )}
                    </div>
                  </div>
                  <div className="tnum ml-auto shrink-0 text-right">
                    <div className="text-[16px] font-semibold text-ink">{money(t.hourly_rate_cents)}</div>
                    <div className="text-[12px] text-muted">per hour</div>
                  </div>
                </div>
                {(t.languages ?? []).length > 0 && (
                  <p className="mt-3 flex items-center gap-1.5 text-[13px] text-ink-2">
                    <Languages size={14} strokeWidth={2} className="text-tutor" aria-hidden />
                    <span>Speaks {(t.languages ?? []).map((l) => LANGUAGES[l] ?? l).join(", ")}</span>
                  </p>
                )}
                <ul className="mt-3 flex flex-wrap gap-1.5" aria-label="Subjects">
                  {t.subjects.map((s) => (
                    <li
                      key={s}
                      className={
                        s === t.main_subject
                          ? "rounded-full bg-tutor px-2.5 py-0.5 text-[12px] font-semibold text-white"
                          : "rounded-full bg-sunken px-2.5 py-0.5 text-[12px] font-medium text-ink-2"
                      }
                    >
                      {s}
                    </li>
                  ))}
                </ul>
                <p className="mt-2 text-[13px] text-muted">{t.levels.map((l) => LEVELS[l] ?? l).join(" · ")}</p>
                {t.badges && t.badges.length > 0 && (
                  <div className="mt-3">
                    <VerificationBadges badges={t.badges} />
                  </div>
                )}
                {t.bio && <p className="mt-3 line-clamp-3 text-[14px] text-ink-2">{t.bio}</p>}
                <TutorReviews tutorId={t.user_id} count={t.rating_count} />
                <div className="mt-auto pt-4">
                  <LinkButton href={ask(t.main_subject)} variant="secondary">
                    Request help <ArrowRight size={15} strokeWidth={2} aria-hidden />
                  </LinkButton>
                </div>
              </li>
            ))}
          </ul>
          {more && (
            <div className="mt-6 flex justify-center">
              <button
                type="button"
                disabled={loadingMore}
                onClick={() => void loadMore()}
                className="min-h-11 rounded-[8px] border border-rule-strong px-5 text-[14px] font-semibold text-ink hover:bg-sunken disabled:opacity-60"
              >
                {loadingMore ? "Loading…" : "Show more tutors"}
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
