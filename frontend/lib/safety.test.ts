import { test } from "node:test";
import assert from "node:assert/strict";

import { killSwitchBanner, killSwitchToggleLabel } from "./safety.ts";

test("banner only when kill switch is on, naming the source", () => {
  assert.equal(killSwitchBanner(null), null);
  assert.equal(
    killSwitchBanner({
      kill_switch: false, kill_switch_source: null,
      kill_switch_env_forced: false, kill_switch_ui: false,
    }),
    null,
  );
  const env = killSwitchBanner({
    kill_switch: true, kill_switch_source: "env",
    kill_switch_env_forced: true, kill_switch_ui: false,
  });
  assert.match(env ?? "", /STOP TRADING/);
  assert.match(env ?? "", /TRADING_KILL_SWITCH/);
  assert.match(env ?? "", /management/);
});

test("toggle label is honest when env-forced", () => {
  assert.match(
    killSwitchToggleLabel({
      kill_switch: true, kill_switch_source: "env",
      kill_switch_env_forced: true, kill_switch_ui: false,
    }),
    /cannot turn it off/,
  );
  assert.match(
    killSwitchToggleLabel({
      kill_switch: false, kill_switch_source: null,
      kill_switch_env_forced: false, kill_switch_ui: false,
    }),
    /Turn kill switch ON/,
  );
});
