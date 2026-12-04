import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Find a tutor — StudyHelp",
  description: "Browse vetted tutors and book a session.",
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
