import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Study assistant — StudyHelp",
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
