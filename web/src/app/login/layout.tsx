import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Sign in — StudyHelp",
  description: "Sign in to your StudyHelp account.",
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
