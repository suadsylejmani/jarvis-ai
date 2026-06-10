import "./globals.css";
import type { ReactNode } from "react";

export const metadata = {
  title: "Jarvis",
  description: "Personal agentic platform — MVP 0",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
