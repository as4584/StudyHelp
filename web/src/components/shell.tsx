"use client";

import { ProfilePhoto } from "@/components/profile-photo";
import { KeyRound, Bell, BookOpen, Inbox, LayoutDashboard, LogOut, Scale, Sparkles, Users } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { POLICIES, policyHref } from "@/content/policies";
import { api } from "@/lib/api";
import { UNREAD_EVENT, UNREAD_POLL_MS } from "@/lib/unread";
import { BUSINESS } from "@/content/site";

import { useAuth } from "./auth";
import { HolidayTheme } from "./holiday";
import { WebsiteLanguagePicker } from "./website-language";

type NavItem = { href: string; label: string; icon: LucideIcon; match?: RegExp };

const NAV: Record<string, NavItem[]> = {
  student: [
    { href: "/student", label: "Study desk", icon: LayoutDashboard, match: /^\/(student$|tasks\/)/ },
    { href: "/assistant", label: "AI tutor", icon: Sparkles },
    { href: "/student/tasks/new", label: "Ask a tutor", icon: BookOpen },
    { href: "/tutors", label: "Tutors", icon: Users },
  ],
  tutor: [{ href: "/tutor", label: "Tutor desk", icon: Inbox, match: /^\/(tutor|tasks\/)/ }],
  admin: [{ href: "/admin", label: "Operations", icon: Scale, match: /^\/(admin|tasks\/)/ }],
  guardian: [{ href: "/guardian", label: "Family", icon: Users }],
};

export function Mark({ className = "" }: { className?: string }) {
  return (
    <Link href="/" className={`tap group inline-flex items-center gap-2 ${className}`} aria-label="StudyHelp home">
      <svg viewBox="0 0 28 28" className="size-7" aria-hidden>
        <rect width="28" height="28" rx="7" className="fill-tutor" />
        {/* an open book whose spine is a rising line: study → understanding */}
        <path d="M7 9.5c2.6-.9 5-.6 7 1v9c-2-1.6-4.4-1.9-7-1z" fill="#fff" opacity=".95" />
        <path d="M21 9.5c-2.6-.9-5-.6-7 1v9c2-1.6 4.4-1.9 7-1z" fill="#fff" opacity=".7" />
      </svg>
      <span className="font-serif text-[19px] font-semibold tracking-[-0.01em] text-ink">StudyHelp</span>
    </Link>
  );
}

function useNav() {
  const { me } = useAuth();
  const path = usePathname();
  const items = (me && NAV[me.profile.role]) || [];
  const isActive = (i: NavItem) => (i.match ? i.match.test(path) : path === i.href);
  const unread = useUnread(!!me && me.profile.role !== "admin" && me.profile.role !== "guardian", path);
  // The desk (the item that owns /tasks/) carries the unread dot.
  const hasDot = (i: NavItem) => unread > 0 && !!i.match?.test("/tasks/x");
  return { items, isActive, unread, hasDot };
}

/**
 * Unread chat messages across the user's sessions. Checked on navigation, every few seconds while
 * the tab is visible, and straight away when the tab or window comes back into focus. Hidden tabs
 * don't poll, and only one check runs at a time, so a forgotten tab never hammers the API.
 */
function useUnread(enabled: boolean, path: string) {
  const [count, setCount] = useState(0);
  const last = useRef<number | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    let busy = false;
    const load = () => {
      if (busy || document.hidden) return;
      busy = true;
      api<{ count: number }>("/me/unread")
        .then(
          (r) => {
            if (!live) return;
            setCount(r.count);
            // Let an open desk refresh its per-session counts too.
            if (last.current !== null && last.current !== r.count) window.dispatchEvent(new Event(UNREAD_EVENT));
            last.current = r.count;
          },
          () => {}, // the dot is a hint; a failed check just leaves it as it was
        )
        .finally(() => (busy = false));
    };
    load();
    const t = setInterval(load, UNREAD_POLL_MS);
    document.addEventListener("visibilitychange", load);
    window.addEventListener("focus", load);
    return () => {
      live = false;
      clearInterval(t);
      document.removeEventListener("visibilitychange", load);
      window.removeEventListener("focus", load);
    };
  }, [enabled, path]);
  return enabled ? count : 0;
}

function UnreadDot({ count }: { count: number }) {
  return (
    <>
      <span
        data-testid="nav-unread-dot"
        aria-hidden
        className="ml-auto size-2 shrink-0 rounded-full bg-attention-mark"
      />
      <span className="sr-only">
        , {count} unread {count === 1 ? "message" : "messages"}
      </span>
    </>
  );
}

/** Public pages (landing, auth) render without the workspace chrome. */
const BARE = /^\/($|login|signup|onboard|policies\/|terms$|privacy$|help$|unsubscribe$)/;

export function AppShell({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const { session } = useAuth();
  if (BARE.test(path) || !session)
    return (
      <>
        <HolidayTheme />
        <PublicFrame signedIn={!!session}>{children}</PublicFrame>
      </>
    );
  return (
    <div className="lg:grid lg:min-h-dvh lg:grid-cols-[232px_1fr]">
      <HolidayTheme />
      <Sidebar />
      <MobileBar />
      <div className="min-w-0">
        <main
          id="main"
          tabIndex={-1}
          className="mx-auto w-full max-w-[1120px] px-5 pt-6 pb-20 outline-none sm:px-8 lg:px-10 lg:pt-12"
        >
          {children}
        </main>
        <SiteFooter className="px-5 sm:px-8 lg:px-10" />
      </div>
    </div>
  );
}

const footerLink = "font-semibold text-ink-2 hover:text-ink hover:underline";

/** On every page: how to reach the business, plus the terms and policies one click away. */
function SiteFooter({ className = "" }: { className?: string }) {
  return (
    <footer className={`mx-auto w-full max-w-[1120px] pb-10 ${className}`}>
      <div className="grid gap-y-4 border-t border-rule pt-6 text-[13px] text-muted">
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
          <span>StudyHelp · Global Study Help Tutor</span>
          <WebsiteLanguagePicker />
        </div>
        <address aria-label="Contact" className="flex flex-wrap gap-x-5 gap-y-2 not-italic" data-testid="site-contact">
          <a href={`mailto:${BUSINESS.email}`} className={`${footerLink} break-all`}>
            {BUSINESS.email}
          </a>
          <a href={`tel:${BUSINESS.tel}`} className={footerLink}>
            {BUSINESS.phone}
          </a>
        </address>
        <nav aria-label="Policies" className="flex flex-wrap gap-x-5 gap-y-2">
          <Link href="/help" className={footerLink}>
            Help
          </Link>
          <Link href="/terms" className={footerLink}>
            Terms
          </Link>
          <Link href="/privacy" className={footerLink}>
            Privacy
          </Link>
          {Object.values(POLICIES).map((p) => (
            <Link key={p.slug} href={policyHref(p.slug)} className={footerLink}>
              {p.shortTitle}
            </Link>
          ))}
        </nav>
      </div>
    </footer>
  );
}

function PublicFrame({ children, signedIn }: { children: React.ReactNode; signedIn: boolean }) {
  return (
    <div className="min-h-dvh">
      <header className="mx-auto flex h-16 max-w-[1120px] items-center justify-between px-5 sm:px-8">
        <Mark />
        <nav className="flex items-center gap-1 text-[15px]">
          {signedIn ? (
            <Link href="/dashboard" className="rounded-[6px] px-3 py-2 font-semibold text-ink hover:bg-sunken">
              Open your desk
            </Link>
          ) : (
            <>
              <Link href="/login" className="rounded-[6px] px-3 py-2 font-semibold text-ink-2 hover:text-ink">
                Sign in
              </Link>
              <Link href="/signup" className="rounded-[6px] bg-ink px-3.5 py-2 font-semibold text-white hover:bg-ink-2">
                Get started
              </Link>
            </>
          )}
        </nav>
      </header>
      <main id="main" tabIndex={-1} className="mx-auto w-full max-w-[1120px] px-5 pb-20 outline-none sm:px-8">
        {children}
      </main>
      <SiteFooter className="px-5 sm:px-8" />
    </div>
  );
}

function Account() {
  const { me, signOut } = useAuth();
  const router = useRouter();
  if (!me) return null;
  return (
    <div className="flex items-center gap-2.5">
      <ProfilePhoto />
      <div className="min-w-0 flex-1 leading-tight">
        <div data-testid="whoami" className="text-[14px] leading-snug font-semibold break-words text-ink">
          {me.profile.display_name}
        </div>
        <div className="text-[12px] text-muted capitalize">
          {me.profile.role}
          {me.premium ? " · Premium" : ""}
        </div>
      </div>
      <Link
        href="/reset-password"
        aria-label="Change password"
        title="Change password"
        className="rounded-[6px] p-2 text-muted transition-colors hover:bg-sunken hover:text-ink"
      >
        <KeyRound size={16} strokeWidth={1.75} aria-hidden />
      </Link>
      <Link
        href="/settings/notifications"
        aria-label="Email settings"
        title="Email settings"
        className="rounded-[6px] p-2 text-muted transition-colors hover:bg-sunken hover:text-ink"
      >
        <Bell size={16} strokeWidth={1.75} aria-hidden />
      </Link>
      <button
        aria-label="Sign out"
        title="Sign out"
        className="rounded-[6px] p-2 text-muted transition-colors hover:bg-sunken hover:text-ink"
        onClick={async () => {
          await signOut();
          router.push("/");
        }}
      >
        <LogOut size={16} strokeWidth={1.75} aria-hidden />
        <span className="sr-only">Sign out</span>
      </button>
    </div>
  );
}

function Sidebar() {
  const { items, isActive, unread, hasDot } = useNav();
  return (
    <aside className="sticky top-0 hidden h-dvh flex-col self-start border-r border-rule bg-paper px-4 py-6 lg:flex">
      <Mark className="px-2" />
      <nav className="mt-10 space-y-0.5" aria-label="Main">
        {items.map((i) => {
          const active = isActive(i);
          return (
            <Link
              key={i.href}
              href={i.href}
              aria-current={active ? "page" : undefined}
              className={`flex h-9 items-center gap-2.5 rounded-[6px] px-2.5 text-[14px] font-semibold transition-colors ${
                active ? "bg-tutor-soft text-tutor" : "text-ink-2 hover:bg-sunken hover:text-ink"
              }`}
            >
              <i.icon size={17} strokeWidth={1.75} aria-hidden />
              {i.label}
              {hasDot(i) && <UnreadDot count={unread} />}
            </Link>
          );
        })}
      </nav>
      <div className="mt-auto border-t border-rule pt-4">
        <Account />
      </div>
    </aside>
  );
}

function MobileBar() {
  const { items, isActive, unread, hasDot } = useNav();
  const solo = items.length === 1 ? items[0] : null; // tutors/admins: no tab row on phones
  return (
    <div className="relative z-20 border-b border-rule bg-paper lg:hidden">
      <div className="flex h-14 items-center justify-between px-5 sm:px-8">
        <Mark />
        <span className="flex items-center gap-1">
          {solo && hasDot(solo) && (
            <Link
              href={solo.href}
              className="tap relative inline-flex size-10 items-center justify-center rounded-[6px] text-ink-2 hover:bg-sunken"
            >
              <solo.icon size={18} strokeWidth={1.75} aria-hidden />
              <span className="sr-only">{solo.label}</span>
              <span className="absolute top-2 right-2 flex">
                <UnreadDot count={unread} />
              </span>
            </Link>
          )}
          <MobileAccount />
        </span>
      </div>
      {items.length > 1 && (
        // Every tab stays on screen: a 2-column grid on phones (a sideways scroller hid
        // "Tutors" past the edge), one row from sm up.
        <nav className="grid grid-cols-2 gap-1 px-4 pb-2 sm:flex sm:flex-wrap sm:px-7" aria-label="Main">
          {items.map((i) => {
            const active = isActive(i);
            return (
              <Link
                key={i.href}
                href={i.href}
                aria-current={active ? "page" : undefined}
                className={`flex h-9 min-w-0 items-center gap-2 rounded-[6px] px-3 text-[14px] font-semibold ${
                  active ? "bg-tutor-soft text-tutor" : "text-ink-2"
                }`}
              >
                <i.icon size={16} strokeWidth={1.75} aria-hidden />
                <span className="truncate">{i.label}</span>
                {hasDot(i) && <UnreadDot count={unread} />}
              </Link>
            );
          })}
        </nav>
      )}
    </div>
  );
}

function MobileAccount() {
  const { me, signOut } = useAuth();
  const router = useRouter();
  if (!me) return null;
  return (
    <div className="flex items-center gap-1">
      <ProfilePhoto />
      <Link
        href="/reset-password"
        aria-label="Change password"
        className="tap inline-flex size-10 items-center justify-center rounded-[6px] text-muted hover:bg-sunken hover:text-ink"
      >
        <KeyRound size={18} strokeWidth={1.75} aria-hidden />
      </Link>
      <Link
        href="/settings/notifications"
        aria-label="Email settings"
        className="tap inline-flex size-10 items-center justify-center rounded-[6px] text-muted hover:bg-sunken hover:text-ink"
      >
        <Bell size={18} strokeWidth={1.75} aria-hidden />
      </Link>
      <button
        className="rounded-[6px] px-2 py-2 text-[14px] font-semibold text-muted hover:text-ink"
        onClick={async () => {
          await signOut();
          router.push("/");
        }}
      >
        Sign out
      </button>
    </div>
  );
}
