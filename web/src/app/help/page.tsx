import type { Metadata } from "next";
import Link from "next/link";

import { BUSINESS } from "@/content/site";
import { POLICIES, policyHref } from "@/content/policies";

export const metadata: Metadata = {
  title: "Help — StudyHelp",
  description: "Answers to common questions about StudyHelp for students, parents and tutors.",
};

const student = POLICIES.student;
const tutor = POLICIES.tutor;

/** Numbered clauses (e.g. "4.1.") quoted word for word from a policy, so help never drifts from it. */
function clauses(body: string, section: number): string[] {
  return body
    .split(/\n\s*\n/)
    .map((b) => b.trim())
    .filter((b) => b.startsWith(`${section}.`) && /^\d+\.\d+\./.test(b))
    .map((b) => b.replace(/^\d+\.\d+\.\s*/, ""));
}

const REFUNDS = clauses(student.body, 4);
const RECORDING = "Sessions may be recorded by the platform for safety and quality.";

type QA = { q: string; a: React.ReactNode };
type Topic = { id: string; title: string; items: QA[] };

const seeStudent = (
  <>
    See the <Link href={policyHref("student")}>{student.shortTitle}</Link>.
  </>
);

const TOPICS: Topic[] = [
  {
    id: "getting-started",
    title: "Getting started",
    items: [
      {
        q: "How do I sign up?",
        a: (
          <>
            Go to <Link href="/signup">Sign up</Link>, enter your name, email and a password, and pick whether you are a
            student or a tutor.
          </>
        ),
      },
      {
        q: "Why do I need to confirm my email?",
        a: "We send you an email with a link. Click it to confirm the address is yours. If it does not arrive, check your spam folder, or contact us and we can send it again.",
      },
      {
        q: "Should I pick student or tutor?",
        a: "Pick student if you want help with your schoolwork. Pick tutor if you want to teach. Tutors are checked and approved before they can teach.",
      },
    ],
  },
  {
    id: "students",
    title: "Students",
    items: [
      {
        q: "How do I ask for help?",
        a: "Post a request: choose the subject, say what you need help with, and set your budget. You can add a screenshot of the assignment or rubric.",
      },
      {
        q: "What are offers?",
        a: "Tutors who can help send you an offer with their price and a short message. Compare them and hire the tutor you like.",
      },
      {
        q: "How do I pay?",
        a: (
          <>
            You pay on the platform through Stripe after you hire a tutor. Never pay a tutor directly or off the
            platform. {seeStudent}
          </>
        ),
      },
      {
        q: "When is my money released to the tutor?",
        a: "Your payment is held by the platform and released to your tutor only when you confirm the session was delivered.",
      },
      {
        q: "Refunds and cancellations",
        a: (
          <>
            <ul className="list-disc space-y-1 pl-5" data-testid="help-refunds">
              {REFUNDS.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
            <p className="mt-2">{seeStudent}</p>
          </>
        ),
      },
    ],
  },
  {
    id: "parents",
    title: "Parents",
    items: [
      {
        q: "Does a parent need to approve a student under 18?",
        a: "Yes. A parent or legal guardian must approve the account before a student under 18 can book sessions. We email the parent a link to approve.",
      },
      {
        q: "What can parents see?",
        a: (
          <>
            Parents can ask to review information about their own child&apos;s sessions, such as scheduling, attendance,
            and session summaries, by writing to <a href={`mailto:${BUSINESS.email}`}>{BUSINESS.email}</a>.
          </>
        ),
      },
    ],
  },
  {
    id: "tutors",
    title: "Tutors",
    items: [
      {
        q: "How do I become a tutor?",
        a: "Sign up as a tutor and fill in your application: your subjects, levels, rate and a short bio. We review every application. You can make offers once you are approved.",
      },
      {
        q: "How do I set up payouts?",
        a: "Connect a Stripe account from your tutor desk. You need a connected Stripe account to receive pay.",
      },
      {
        q: "When do I get paid?",
        a: (
          <>
            Pay is sent through Stripe after the session is completed and the student&apos;s payment is released.
            Payouts may be held for up to 7 days after release before they reach you. See the{" "}
            <Link href={policyHref("tutor")}>{tutor.shortTitle}</Link>.
          </>
        ),
      },
      {
        q: "What about chargebacks?",
        a: "If a payment is reversed or charged back because of a tutor's fraud or rule-breaking, the amount is taken out of current or future payouts.",
      },
    ],
  },
  {
    id: "account",
    title: "Account",
    items: [
      {
        q: "I forgot my password",
        a: (
          <>
            Use <Link href="/forgot-password">Forgot password</Link> on the sign-in page. We email you a link to set a
            new one.
          </>
        ),
      },
      {
        q: "How do I change my password or email?",
        a: "Sign in and open Settings.",
      },
      {
        q: "How do I delete my account or download my data?",
        a: "Sign in and open Settings. If you need help, contact us.",
      },
    ],
  },
  {
    id: "safety",
    title: "Safety",
    items: [
      {
        q: "How do I report a problem?",
        a: (
          <>
            Email <a href={`mailto:${BUSINESS.email}`}>{BUSINESS.email}</a> or call{" "}
            <a href={`tel:${BUSINESS.tel}`}>{BUSINESS.phone}</a>. If you ever feel unsafe in a session, end it and tell
            us right away.
          </>
        ),
      },
      {
        q: "Can I pay or get paid outside the platform?",
        a: "No. All bookings, messages, sessions and payments stay on the platform. If someone asks you to pay or meet off the platform, tell us.",
      },
      {
        q: "Are sessions recorded?",
        a: (
          <>
            {RECORDING} {seeStudent}
          </>
        ),
      },
    ],
  },
];

export default function HelpPage() {
  const draft = !student.final || !tutor.final;
  return (
    <article className="mx-auto max-w-[68ch] pt-8 sm:pt-14">
      <h1 className="font-serif text-[2.1rem] leading-[1.1] font-medium tracking-[-0.025em] text-ink sm:text-[2.6rem]">
        Help
      </h1>
      {draft && (
        <p className="mt-3 text-[14px] text-muted" data-testid="help-draft-note">
          Policies are being finalized.
        </p>
      )}
      <nav aria-label="Help topics" className="mt-6 flex flex-wrap gap-x-4 gap-y-2 text-[14px]">
        {TOPICS.map((t) => (
          <a key={t.id} href={`#${t.id}`} className="font-semibold text-ink-2 hover:text-ink hover:underline">
            {t.title}
          </a>
        ))}
        <a href="#contact" className="font-semibold text-ink-2 hover:text-ink hover:underline">
          Contact
        </a>
      </nav>
      <div className="mt-8 [&_a]:font-semibold [&_a]:text-ink [&_a]:underline [&_a]:underline-offset-2 space-y-10 text-[16px] leading-[1.6] text-ink-2">
        {TOPICS.map((t) => (
          <section key={t.id} id={t.id} aria-labelledby={`${t.id}-h`} className="scroll-mt-20">
            <h2 id={`${t.id}-h`} className="font-sans text-[19px] font-semibold text-ink">
              {t.title}
            </h2>
            <div className="mt-3 divide-y divide-rule border-y border-rule">
              {t.items.map((i) => (
                <details key={i.q} className="group py-1">
                  <summary className="flex min-h-11 cursor-pointer items-center justify-between gap-3 font-semibold text-ink">
                    {i.q}
                    <span aria-hidden className="text-muted transition-transform group-open:rotate-45">
                      +
                    </span>
                  </summary>
                  <div className="pt-1 pb-3">{i.a}</div>
                </details>
              ))}
            </div>
          </section>
        ))}
        <section id="contact" aria-labelledby="contact-h" className="scroll-mt-20">
          <h2 id="contact-h" className="font-sans text-[19px] font-semibold text-ink">
            Contact
          </h2>
          <p className="mt-3" data-testid="help-support-paragraph">
            Need help? For help with the website, your account, or a booking - or for any payment question or dispute -
            email us at <a href={`mailto:${BUSINESS.email}`}>{BUSINESS.email}</a>. We reply to every message. You can
            also call us at <a href={`tel:${BUSINESS.tel}`}>{BUSINESS.phone}</a> and leave a voicemail with your name and
            email address, and we&apos;ll get back to you.
          </p>
          <address className="mt-3 flex flex-col gap-1 not-italic" data-testid="help-contact">
            <a href={`mailto:${BUSINESS.email}`} className="break-all">
              {BUSINESS.email}
            </a>
            <a href={`tel:${BUSINESS.tel}`}>{BUSINESS.phone}</a>
          </address>
        </section>
      </div>
    </article>
  );
}
