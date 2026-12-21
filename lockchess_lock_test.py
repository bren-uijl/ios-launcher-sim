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


def last_token(text, key):
    values = re.findall(r"\b" + re.escape(key) + r"\s*=\s*([A-Za-z0-9_]+)", text)
    return values[-1] if values else None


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

        policy = captured["window-policy"] + "\n" + captured["window"] + "\n" + captured["activities"]
        power = captured["power"]
        display = captured["display"]
        window = captured["window"]
        activities = captured["activities"]
        controller_match = re.search(
            r"KeyguardController:\s*\n(.*?)(?=\n\s*LockTaskController|\Z)",
            activities,
            re.DOTALL,
        )
        controller = controller_match.group(1) if controller_match else ""
        controller_showing = last_bool(controller, "mKeyguardShowing")
        going_away = last_bool(controller, "mKeyguardGoingAway")
        dismissal_requested = last_bool(controller, "mDismissalRequested")
        controller_occluded = last_bool(controller, "Occluded")
        locked = (
            None
            if controller_showing is None or going_away is None
            else controller_showing and not going_away
        )
        delegate_match = re.search(
            r"KeyguardServiceDelegate\s*\n(.*?)(?=\n\s*KeyguardStateMonitor|\Z)",
            policy,
            re.DOTALL,
        )
        delegate = delegate_match.group(1) if delegate_match else ""
        showing = last_bool(delegate, "showing")
        if showing is None:
            showing = last_bool(policy, "mKeyguardShowing")
        if showing is None:
            showing = last_bool(policy, "isKeyguardShowing")
        delegate_occluded = last_bool(delegate, "occluded")
        occluded = controller_occluded
        if occluded is None:
            occluded = delegate_occluded
        if occluded is None:
            occluded = last_bool(policy, "mKeyguardOccluded")
        secure = last_bool(delegate, "secure")
        if secure is None:
            secure = last_bool(policy, "mKeyguardSecure")
        screen_state = last_token(delegate, "screenState")
        interactive_state = last_token(delegate, "interactiveState")

        screen_on = last_bool(power, "mScreenOn")
        suspend_blocker = last_bool(power, "mHoldingDisplaySuspendBlocker")
        window_awake = last_bool(window, "mAwake")
        screen_fully = last_bool(window, "mScreenOnFully")
        display_state = (
            last_token(display, "mScreenState")
            or last_token(display, "mActualState")
            or last_token(display, "Display State")
        )
        display_states = [
            value.upper()
            for value in re.findall(
                r"(?i)\b[a-z0-9_]*state\s*=\s*(ON|OFF|DOZE|DOZE_SUSPEND|UNKNOWN)\b",
                display + "\n" + window,
            )
        ]
        if screen_on is not None:
            display_on = screen_on
        elif screen_state is not None:
            display_on = screen_state == "SCREEN_STATE_ON" and interactive_state in (
                None,
                "INTERACTIVE_STATE_AWAKE",
            )
        elif window_awake is not None or screen_fully is not None:
            display_on = window_awake is True and screen_fully is True
        elif display_state is not None:
            display_on = display_state == "ON"
        elif display_states:
            display_on = display_states[-1] == "ON"
        else:
            display_on = suspend_blocker is True
        summary = (
            f"{label}: display_on={display_on}, mScreenOn={screen_on}, "
            f"screenState={screen_state}, interactiveState={interactive_state}, "
            f"displayState={display_state}, display_states={display_states}, "
            f"window_awake={window_awake}, screen_fully={screen_fully}, "
            f"suspend_blocker={suspend_blocker}, keyguard_visible={showing}, "
            f"keyguard_locked={locked}, controller_showing={controller_showing}, "
            f"keyguard_going_away={going_away}, dismissal_requested={dismissal_requested}, "
            f"keyguard_occluded={occluded}, delegate_occluded={delegate_occluded}, "
            f"keyguard_secure={secure}"
        )
        self.summaries.append(summary)
        (self.results / "keyguard-summary.txt").write_text("\n".join(self.summaries) + "\n", encoding="utf-8")
        print(summary, flush=True)
        return {
            **captured,
            "display_on": display_on,
            "keyguard_visible": showing,
            "keyguard_locked": locked,
            "keyguard_going_away": going_away,
            "dismissal_requested": dismissal_requested,
            "keyguard_occluded": occluded,
            "keyguard_secure": secure,
            "summary": summary,
        }

    def assert_locked_and_on(self, captured):
        if not captured["display_on"]:
            raise AssertionError("Display is not verifiably ON: " + captured["summary"])
        if captured["keyguard_locked"] is not True:
            raise AssertionError("KeyguardController does not verify a locked keyguard: " + captured["summary"])
        if captured["keyguard_occluded"] is not True:
            raise AssertionError("MainActivity is not verifiably occluding the locked keyguard: " + captured["summary"])
        if captured["dismissal_requested"] is not False:
            raise AssertionError("Keyguard dismissal was requested: " + captured["summary"])
        if captured["keyguard_secure"] is not True:
            raise AssertionError("The disposable emulator did not have a secure keyguard: " + captured["summary"])

    def assert_main_activity_resumed(self, captured):
        lines = captured["activities"].splitlines()
        if not any("resumed" in line.lower() and "mainactivity" in line.lower() for line in lines):
            raise AssertionError("MainActivity is not the resumed activity in dumpsys activity activities")
        if "MainActivity" not in captured["window"]:
            raise AssertionError("MainActivity is absent from dumpsys window")

    def activate_admin(self):
        activated = self.ui.shell("dpm", "set-active-admin", ADMIN, timeout=35, check=False)
        policy = self.ui.shell("dumpsys", "device_policy", timeout=35, check=False)
        policy_text = policy.stdout + policy.stderr
        text = (
            "set-active-admin:\n" + activated.stdout + activated.stderr
            + "\ndevice_policy:\n" + policy_text
        )
        (self.results / "device-admin.txt").write_text(text, encoding="utf-8")
        enabled = re.search(
            r"Enabled Device Admins[^\n]*:\n(.*?)(?=\n\s*mPasswordOwner|\Z)",
            policy_text,
            re.DOTALL,
        )
        enabled_text = enabled.group(1) if enabled else ""
        admin_active = (
            "org.uijl.lockchess/.lock.LockDeviceAdminReceiver:" in enabled_text
            and re.search(r"\bforce-lock\b", enabled_text) is not None
        )
        if not admin_active:
            raise AssertionError("Device admin with force-lock is absent from Enabled Device Admins; see device-admin.txt")
        self.ui.record("Device admin with force-lock is confirmed in dumpsys device_policy")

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
        before = self.evidence("00-before-lock")
        if before["keyguard_locked"] is not False:
            raise AssertionError("The emulator did not start unlocked: " + before["summary"])
        if before["keyguard_secure"] is not True:
            raise AssertionError("The secure emulator keyguard was not configured: " + before["summary"])
        self.ui.record("Secure emulator keyguard is configured and the device starts unlocked")

        self.ui.click_text("Vergrendel")
        first = self.evidence("01-just-locked")
        time.sleep(5)
        second = self.evidence("02-after-5s")
        self.assert_locked_and_on(first)
        self.assert_locked_and_on(second)
        self.assert_main_activity_resumed(second)
        self.ui.record("Display stays ON immediately and five seconds after Vergrendel")
        self.ui.record("Secure keyguard stays locked while MainActivity occludes it and remains resumed")

        self.ui.wait_text("LockChess", timeout=20)
        self.ui.scroll_top()
        self.ui.dump("03-locked-app")
        self.ui.screenshot("03-locked-app")
        self.ui.tap_cell(6, 4)
        self.ui.tap_cell(4, 4)
        self.ui.wait_message("Zet gespeeld: e4")
        self.ui.wait_san(["e4"])
        final = self.evidence("04-after-locked-move")
        self.assert_locked_and_on(final)
        self.assert_main_activity_resumed(final)
        self.ui.record("A legal move and SAN update work while the secure keyguard remains locked and occluded")
        self.ui.record(
            "Emulator evidence only; keyguard_secure="
            + str(final["keyguard_secure"])
            + "; physical-device behavior is not claimed"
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
