import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "ModelArena",
  description: "AI Challenge Platform with Meta-Learning Agent",
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body className="antialiased min-h-screen">{children}</body>
    </html>
  );
}
