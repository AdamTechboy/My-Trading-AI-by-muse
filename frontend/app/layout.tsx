import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Trading AI",
  description:
    "Personal AI trading assistant. Analyses charts against your own saved plan. Not financial advice.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body style={{ margin: 0, fontFamily: "system-ui, sans-serif" }}>
        {children}
      </body>
    </html>
  );
}
