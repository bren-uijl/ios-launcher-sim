#!/usr/bin/env python3
import argparse
import re
import sys
import time
import traceback
from pathlib import Path

from lockchess_ui_test import LockChessUI

ACTIVITY = "org.uijl.lockchess/.ui.MainActivity"
ADMIN = "org.uijl.lockchess/org.uijl.lockchess.lock.LockDeviceAdminReceiver"


def last_bool(text, key):
    values = re.findall(r"\b" + re.escape(key) + r"\s*=\s*(true|false)", text)
    return values[-1] == "true" if values else None


class LockScreenTest:
    def __init__(self, serial, results):
        self.ui = LockChessUI(serial, results)
        self.results = Path(results)
        self.results.mkdir(parents=True, exist_ok=True)
        self.summaries = []

    def evidence(self, label):
        commands = {
            "power": ("dumpsys", "power"),
            "display": ("dumpsys", "display"),
            "window": ("dumpsys", "window"),
            "window-policy": ("dumpsys", "window", "policy"),
            "activities": ("dumpsys", "activity", "activities"),
        }
        captured = {}
        for name, arguments in commands.items():
            result = self.ui.shell(*arguments, timeout=35, check=False)
            text = result.stdout + result.stderr
            captured[name] = text
            (self.results / f"{label}-{name}.txt").write_text(text, encoding="utf-8")
        try:
            self.ui.screenshot(label)
        except Exception as error:
            (self.results / f"{label}-screenshot-error.txt").write_text(str(error), encoding="utf-8")

        policy = captured["window-policy"] + "\n" + captured["window"]
        power = captured["power"]
        display = captured["display"]
        screen_on = last_bool(power, "mScreenOn")
        suspend_blocker = last_bool(power, "mHoldingDisplaySuspendBlocker")
        display_states = re.findall(r"\bstate=(ON|OFF|DOZE|DOZE_SUSPEND|UNKNOWN)\b", display)
        if screen_on is not None:
            display_on = screen_on
        elif display_states:
            display_on = display_states[-1] == "ON"
        else:
            display_on = suspend_blocker is True
        showing = last_bool(policy, "mKeyguardShowing")
        occluded = last_bool(policy, "mKeyguardOccluded")
        secure = last_bool(policy, "mKeyguardSecure")
        summary = (
            f"{label}: display_on={display_on}, mScreenOn={screen_on}, "
            f"display_states={display_states}, suspend_blocker={suspend_blocker}, "
            f"keyguard_showing={showing}, keyguard_occluded={occluded}, keyguard_secure={secure}"
        )
        self.summaries.append(summary)
        (self.results / "keyguard-summary.txt").write_text("\n".join(self.summaries) + "\n", encoding="utf-8")
        print(summary, flush=True)
        return {
            **captured,
            "display_on": display_on,
            "keyguard_showing": showing,
            "keyguard_occluded": occluded,
            "keyguard_secure": secure,
            "summary": summary,
        }

    def assert_locked_and_on(self, captured):
        if not captured["display_on"]:
            raise AssertionError("Display is not verifiably ON: " + captured["summary"])
        if captured["keyguard_showing"] is not True or captured["keyguard_occluded"] is not True:
            raise AssertionError("Keyguard is not both showing and occluded: " + captured["summary"])

    def assert_main_activity_resumed(self, captured):
        lines = captured["activities"].splitlines()
        if not any("resumed" in line.lower() and "mainactivity" in line.lower() for line in lines):
            raise AssertionError("MainActivity is not the resumed activity in dumpsys activity activities")
        if "MainActivity" not in captured["window"]:
            raise AssertionError("MainActivity is absent from dumpsys window")

    def activate_admin(self):
        activated = self.ui.shell("dpm", "set-active-admin", ADMIN, timeout=35, check=False)
        active = self.ui.shell("dpm", "is-admin-active", ADMIN, timeout=35, check=False)
        policy = self.ui.shell("dumpsys", "device_policy", timeout=35, check=False)
        text = (
            "set-active-admin:\n" + activated.stdout + activated.stderr
            + "\nis-admin-active:\n" + active.stdout + active.stderr
            + "\ndevice_policy:\n" + policy.stdout + policy.stderr
        )
        (self.results / "device-admin.txt").write_text(text, encoding="utf-8")
        if "true" not in active.stdout.lower():
            raise AssertionError("Device admin did not become active; see device-admin.txt")
        self.ui.record("Device admin is active for the explicit user-initiated lock test")

    def run(self):
        self.activate_admin()
        self.ui.shell("am", "start", "-W", "-n", ACTIVITY, timeout=40)
        self.ui.wait_text("LockChess", timeout=35)
        self.ui.click_text("Zonder klok")
        self.ui.wait_message("Nieuw spel gestart")
        self.ui.scroll_top()
        self.ui.assert_piece(6, 4, True, "e2 before explicit lock")
        self.ui.assert_piece(4, 4, False, "e4 before explicit lock")
        self.ui.dump("00-before-lock")
        self.ui.screenshot("00-before-lock")

        self.ui.click_text("Vergrendel")
        first = self.evidence("01-just-locked")
        time.sleep(5)
        second = self.evidence("02-after-5s")
        self.assert_locked_and_on(first)
        self.assert_locked_and_on(second)
        self.assert_main_activity_resumed(second)
        self.ui.record("Display stays ON immediately and five seconds after Vergrendel")
        self.ui.record("Keyguard stays showing while MainActivity occludes it and remains resumed")

        self.ui.wait_text("LockChess", timeout=20)
        self.ui.dump("03-locked-app")
        self.ui.screenshot("03-locked-app")
        self.ui.tap_cell(6, 4)
        self.ui.tap_cell(4, 4)
        self.ui.wait_message("Zet gespeeld: e4")
        self.ui.wait_san(["e4"])
        final = self.evidence("04-after-locked-move")
        self.assert_locked_and_on(final)
        self.assert_main_activity_resumed(final)
        self.ui.record("A legal move and SAN update work while the keyguard remains showing and occluded")
        self.ui.record(
            "Emulator evidence only; keyguard_secure="
            + str(final["keyguard_secure"])
            + "; physical secure-keyguard behavior is not claimed"
        )
        self.ui.record("ALL LOCKCHESS LOCK-SCREEN EMULATOR TESTS PASSED")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--serial", default="localhost:5555")
    parser.add_argument("--results", default="test-results/lock-screen")
    args = parser.parse_args()
    test = LockScreenTest(args.serial, args.results)
    try:
        test.run()
    except Exception:
        failure = traceback.format_exc()
        (test.results / "failure.txt").write_text(failure, encoding="utf-8")
        try:
            test.evidence("99-failure")
            test.ui.dump("99-failure-ui")
        except Exception:
            pass
        print(failure, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
