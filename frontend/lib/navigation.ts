// Phase R5 information architecture (20 Dec 2026).
// Pure helpers so nav/redirect behaviour is unit-tested without a DOM.

export interface NavItem {
  href: string;
  label: string;
  icon: string; // SVG path, 24x24 stroke icons
}

export const NAV_ITEMS: NavItem[] = [
  { href: "/cockpit", label: "Cockpit", icon: "M3 12h4l3-8 4 16 3-8h4" },
  {
    href: "/plans",
    label: "Plans",
    icon: "m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5M3 16l9 5 9-5",
  },
  {
    href: "/journal",
    label: "Journal",
    icon: "M6 3h9l4 4v14H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Zm8 1v4h4M8 12h8m-8 4h8",
  },
  {
    href: "/review",
    label: "Review",
    icon: "M4 19V5m0 14h17M7 15l4-5 3 2 5-7",
  },
  {
    href: "/settings",
    label: "Settings",
    icon: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm7.4 3a2 2 0 0 1-2.9.6l-1.7-1a8 8 0 0 1-1.7 1l-.3 2a2 2 0 0 1-3.6 0l-.3-2a8 8 0 0 1-1.7-1l-1.7 1a2 2 0 0 1-2.9-.6l1-1.7a8 8 0 0 1-1-1.7l-2-.3a2 2 0 0 1 0-3.6l2-.3a8 8 0 0 1 1-1.7l-1-1.7a2 2 0 0 1 2.9-.6l1.7 1a8 8 0 0 1 1.7-1l.3-2a2 2 0 0 1 3.6 0l.3 2a8 8 0 0 1 1.7 1l1.7-1a2 2 0 0 1 2.9.6l-1 1.7a8 8 0 0 1 1 1.7l2 .3a2 2 0 0 1 0 3.6l-2 .3a8 8 0 0 1-1 1.7l1 1.7Z",
  },
];

export function activeNavHref(pathname: string): string | null {
  if (pathname === "/tools/risk") return "/cockpit";
  const match = NAV_ITEMS.filter(
    (item) => pathname === item.href || pathname.startsWith(item.href + "/"),
  ).sort((a, b) => b.href.length - a.href.length)[0];
  return match ? match.href : null;
}

export function pageTitle(pathname: string): string {
  if (pathname.startsWith("/plans/")) return "Plan";
  if (pathname.startsWith("/journal/")) return "Trade";
  if (pathname === "/tools/risk") return "Risk";
  const active = activeNavHref(pathname);
  return NAV_ITEMS.find((item) => item.href === active)?.label ?? "Cockpit";
}

// Old single-page tab state (?tab=Strategy etc.) -> real route.
const LEGACY_TABS: Record<string, string> = {
  analyse: "/cockpit",
  monitoring: "/cockpit?view=live",
  voice: "/cockpit?view=voice",
  strategy: "/plans",
  "trade plans": "/plans?view=setups",
  "trade-plans": "/plans?view=setups",
  "risk calc": "/tools/risk",
  "risk-calc": "/tools/risk",
  broker: "/settings",
  journal: "/journal",
  performance: "/review?view=performance",
  scorecard: "/review?view=scorecard",
  backtest: "/review?view=backtest",
};

export function legacyTabRedirect(tab: string | null): string {
  if (!tab) return "/cockpit";
  return LEGACY_TABS[tab.trim().toLowerCase()] ?? "/cockpit";
}
