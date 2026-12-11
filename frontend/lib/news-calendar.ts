// News-calendar display helpers (Step 3).
//
// Event times arrive from the backend in UTC
// (`starts_at_utc`); the UI renders them in Africa/Lagos
// (WAT, UTC+1, no DST). Pure functions — tested in
// news-calendar.test.ts with plain node.

export type NewsStatus =
  | "ok"
  | "blackout"
  | "unconfigured"
  | "provider_down"
  | "unmappable"
  | "off";

export function formatLagosTime(isoUtc: string): string {
  const date = new Date(isoUtc);
  if (Number.isNaN(date.getTime())) return isoUtc;
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Africa/Lagos",
    weekday: "short",
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(date) + " WAT";
}

/** Human label per status — unconfigured vs provider-down are
 * deliberately distinct (Step 3 fail-safe requirement). */
export function newsStatusLabel(status: NewsStatus): string {
  switch (status) {
    case "ok":
      return "News calendar available — no blackout now";
    case "blackout":
      return "News blackout — new entries blocked (WAIT)";
    case "unconfigured":
      return "News data unavailable — calendar not configured (no CALENDAR_API_KEY on the backend). New entries are blocked unless the plan sets news_filter=off.";
    case "provider_down":
      return "News data unavailable — calendar provider is down or the plan has no calendar access. New entries are blocked unless the plan sets news_filter=off.";
    case "unmappable":
      return "News data unavailable — this instrument cannot be mapped to currencies. New entries are blocked unless the plan sets news_filter=off.";
    case "off":
      return "News filter is off on this plan — no blackout guard";
  }
}

export function isNewsUnavailable(status: NewsStatus): boolean {
  return (
    status === "unconfigured" ||
    status === "provider_down" ||
    status === "unmappable"
  );
}
