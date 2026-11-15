import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Splicer.ai — self-transfer flight savings",
  description:
    "Find cheaper routes by splicing two separate tickets through a waypoint airport, with the connection risk scored up front.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen font-sans">{children}</body>
    </html>
  );
}
