import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Create your account — StudyHelp",
  description: "Join StudyHelp as a student, parent or tutor.",
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
