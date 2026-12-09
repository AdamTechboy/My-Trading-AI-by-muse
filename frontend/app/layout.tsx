import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Muse AI — Trading Intelligence",
  description:
    "A personal AI trading workspace for chart analysis, strategy rules, risk validation, trade management and performance review.",
  applicationName: "Muse AI",
  viewport: {
    width: "device-width",
    initialScale: 1,
  },
  themeColor: "#080f18",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
