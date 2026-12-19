// Kill-switch display logic (Step 6). Pure helpers so the banner
// wording is unit-tested; the backend is the source of truth.

export interface SafetyStatus {
  kill_switch: boolean;
  kill_switch_source: "env" | "ui" | null;
  kill_switch_env_forced: boolean;
  kill_switch_ui: boolean;
}

export function killSwitchBanner(status: SafetyStatus | null): string | null {
  if (!status || !status.kill_switch) return null;
  const where =
    status.kill_switch_source === "env"
      ? "forced on by the server (TRADING_KILL_SWITCH)"
      : "switched on in the app";
  return (
    `STOP TRADING — kill switch ${where}. No new entries; ` +
    "open-trade management (hold / move stop / exit) still works."
  );
}

export function killSwitchToggleLabel(status: SafetyStatus | null): string {
  if (status?.kill_switch_env_forced) {
    return "Kill switch forced ON by server — UI cannot turn it off";
  }
  return status?.kill_switch_ui
    ? "Turn kill switch OFF (allow new entries)"
    : "Turn kill switch ON (stop new entries)";
}
