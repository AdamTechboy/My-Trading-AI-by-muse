import type { Metadata, Viewport } from "next";
import "./globals.css";
import PwaManager from "../components/PwaManager";
import { PWA_DESCRIPTION, PWA_NAME, PWA_SHORT_NAME, PWA_THEME } from "../lib/pwa";
import { THEME_INIT_SCRIPT } from "../lib/theme";

export const metadata: Metadata = {
  title: PWA_NAME,
  description: PWA_DESCRIPTION,
  applicationName: PWA_SHORT_NAME,
  // app/manifest.ts is served at /manifest.webmanifest and linked
  // automatically; naming it here keeps the link explicit.
  manifest: "/manifest.webmanifest",
  icons: {
    icon: [{ url: "/icons/192", sizes: "192x192", type: "image/png" }],
    apple: [{ url: "/icons/180", sizes: "180x180", type: "image/png" }],
  },
  appleWebApp: {
    capable: true,
    title: PWA_SHORT_NAME,
    statusBarStyle: "black-translucent",
  },
  other: {
    "mobile-web-app-capable": "yes",
    "apple-mobile-web-app-capable": "yes",
  },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: PWA_THEME,
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" data-theme="dark" suppressHydrationWarning>
      <head>
        {/* Pre-paint theme: stored choice > phone system > dark.
            Runs before body renders, so no flash of wrong theme. */}
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body>
        <PwaManager />
        {children}
      </body>
    </html>
  );
}
