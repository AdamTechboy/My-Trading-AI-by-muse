"use client";

// Settings (Phase R5): data sources/health/spend/kill switch,
// read-only account, self-test, notifications, log out.

import BrokerTab from "../../../components/BrokerTab";
import NotificationsPanel from "../../../components/NotificationsPanel";
import SettingsPanel from "../../../components/SettingsPanel";

export default function SettingsPage() {
  return (
    <div>
      <SettingsPanel />
      <BrokerTab />
      <NotificationsPanel />
    </div>
  );
}
