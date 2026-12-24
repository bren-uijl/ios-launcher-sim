#!/usr/bin/env python3
import argparse
import hashlib
import re
import struct
import sys
import time
import traceback
import xml.etree.ElementTree as ET
from pathlib import Path

from lockchess_ui_test import LockChessUI, bounds, center, contains_piece, node_text

ACTIVITY = "org.uijl.lockchess/.ui.MainActivity"
ADMIN = "org.uijl.lockchess/org.uijl.lockchess.lock.LockDeviceAdminReceiver"
SERVICE = "org.uijl.lockchess/org.uijl.lockchess.overlay.LockChessOverlayService"
SERVICE_SHORT = "org.uijl.lockchess/.overlay.LockChessOverlayService"
PACKAGE = "org.uijl.lockchess"
TEST_RUNNER = "org.uijl.lockchess.test/androidx.test.runner.AndroidJUnitRunner"
TEST_CLASS = "org.uijl.lockchess.overlay.LockChessOverlayInstrumentedTest"
OVERLAY_TITLE = "LockChess overlay"
LOCK_CONFIRMED = "Vergrendeld bevestigd; je vergrendeling blijft actief."
LOCK_IDLE = "Nog niet vergrendeld. Tik op Vergrendel."
STALE_IDLE = "Nog niet vergrendeld; je vergrendeling blijft actief."
REMOVED_CONTROLS = {"Overlay toon", "Overlay uit", "Ontgrendel via systeem"}
WINDOW_START = re.compile(r"(?m)^\s*Window #\d+ Window\{[^\n]*\}:\s*$")
COMMANDS = {
    "power": ("dumpsys", "power"),
    "display": ("dumpsys", "display"),
    "window": ("dumpsys", "window"),
    "window-policy": ("dumpsys", "window", "policy"),
    "activities": ("dumpsys", "activity", "activities"),
    "accessibility": ("dumpsys", "accessibility"),
    "surfaceflinger": ("dumpsys", "SurfaceFlinger", "--list"),
}


def last_bool(text, key):
    values = re.findall(r"\b" + re.escape(key) + r"\s*=\s*(true|false)", text)
    return values[-1] == "true" if values else None


def last_token(text, key):
    values = re.findall(r"\b" + re.escape(key) + r"\s*=\s*([A-Za-z0-9_]+)", text)
    return values[-1] if values else None


def window_blocks(text):
    matches = list(WINDOW_START.finditer(text))
    return [
        text[match.start():(matches[index + 1].start() if index + 1 < len(matches) else len(text))]
        for index, match in enumerate(matches)
    ]


def overlay_status(window_text):
    title_blocks = [block for block in window_blocks(window_text) if OVERLAY_TITLE in block.splitlines()[0]]
    candidates = []
    for block in title_blocks:
        package = re.search(r"\bpackage=org\.uijl\.lockchess\b", block)
        accessibility_type = (
            re.search(r"\bty=(?:ACCESSIBILITY_OVERLAY|2032)\b", block)
            or re.search(r"\btype=(?:TYPE_ACCESSIBILITY_OVERLAY|2032)\b", block)
        )
        if package and accessibility_type:
            candidates.append(block)
    visible = any(
        re.search(r"\bmHasSurface=true\b", block)
        and re.search(r"\bisReadyForDisplay\(\)=true\b", block)
        and re.search(r"\bSurface:\s*shown=true\b", block)
        and re.search(r"\bisOnScreen=true\b", block)
        and re.search(r"\bisVisible=true\b", block)
        for block in candidates
    )
    focused = any(
        re.search(r"\bmCurrentFocus=Window\{[^\n]*" + re.escape(OVERLAY_TITLE), window_text)
        for _ in [0]
    )
    return {
        "overlay_title_present": bool(title_blocks),
        "overlay_present": bool(candidates),
        "overlay_visible": visible,
        "overlay_focused": focused,
        "overlay_blocks": candidates,
        "overlay_title_blocks": title_blocks,
    }


def validate_locked_and_on(captured):
    if captured["display_on"] is not True:
        raise AssertionError("Display is not verifiably ON: " + captured["summary"])
    if captured["keyguard_locked"] is not True:
        raise AssertionError("KeyguardController does not verify a locked keyguard: " + captured["summary"])
    if captured["keyguard_going_away"] is not False:
        raise AssertionError("Keyguard is going away: " + captured["summary"])
    if captured["dismissal_requested"] is not False:
        raise AssertionError("Keyguard dismissal was requested: " + captured["summary"])
    if captured["keyguard_secure"] is not True:
        raise AssertionError("The disposable emulator did not have a secure keyguard: " + captured["summary"])
    if captured["overlay_present"] is not True:
        raise AssertionError("No LockChess TYPE_ACCESSIBILITY_OVERLAY window was found: " + captured["summary"])
    if captured["overlay_visible"] is not True:
        raise AssertionError("The LockChess accessibility overlay is not verifiably visible: " + captured["summary"])


class LockScreenTest:
    def __init__(self, serial, results):
        self.ui = LockChessUI(serial, results)
        self.results = Path(results)
        self.results.mkdir(parents=True, exist_ok=True)
        self.summaries = []
        self.screenshot_hashes = {}
        self.instrumentation_returncode = None

    def interpret(self, captured, label):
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

        overlay = overlay_status(window)
        overlay_file = self.results / f"{label}-overlay-window.txt"
        blocks = overlay["overlay_title_blocks"]
        overlay_file.write_text(
            "\n".join(blocks) if blocks else "No window titled LockChess overlay was found\n",
            encoding="utf-8",
        )
        summary = (
            f"{label}: display_on={display_on}, mScreenOn={screen_on}, "
            f"screenState={screen_state}, interactiveState={interactive_state}, "
            f"displayState={display_state}, display_states={display_states}, "
            f"window_awake={window_awake}, screen_fully={screen_fully}, "
            f"suspend_blocker={suspend_blocker}, keyguard_visible={showing}, "
            f"keyguard_locked={locked}, controller_showing={controller_showing}, "
            f"keyguard_going_away={going_away}, dismissal_requested={dismissal_requested}, "
            f"keyguard_occluded={occluded}, delegate_occluded={delegate_occluded}, "
            f"keyguard_secure={secure}, overlay_title={overlay['overlay_title_present']}, "
            f"overlay_present={overlay['overlay_present']}, overlay_visible={overlay['overlay_visible']}, "
            f"overlay_focused={overlay['overlay_focused']}"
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
            "overlay_title_present": overlay["overlay_title_present"],
            "overlay_present": overlay["overlay_present"],
            "overlay_visible": overlay["overlay_visible"],
            "overlay_focused": overlay["overlay_focused"],
            "summary": summary,
        }

    def evidence(self, label):
        """Capture diagnostics without uiautomator, which suppresses the service."""
        captured = {}
        for name, arguments in COMMANDS.items():
            result = self.ui.shell(*arguments, timeout=35, check=False)
            text = result.stdout + result.stderr
            captured[name] = text
            (self.results / f"{label}-{name}.txt").write_text(text, encoding="utf-8")
        try:
            self.ui.screenshot(label)
        except Exception as error:
            (self.results / f"{label}-screenshot-error.txt").write_text(str(error), encoding="utf-8")
        return self.interpret(captured, label)

    def validate_saved(self, label):
        captured = {}
        for name in COMMANDS:
            path = self.results / f"{label}-{name}.txt"
            if not path.is_file():
                raise AssertionError("Missing independently pulled evidence file: " + str(path))
            captured[name] = path.read_text(encoding="utf-8", errors="replace")
        interpreted = self.interpret(captured, label)
        self.validate_saved_ui(label)
        surface_has_overlay = "LockChess overlay" in captured["surfaceflinger"]
        if label == "00-before-lock" and surface_has_overlay:
            raise AssertionError("SurfaceFlinger contained LockChess before the explicit lock action")
        if label != "00-before-lock" and not surface_has_overlay:
            raise AssertionError("SurfaceFlinger has no LockChess overlay layer for " + label)
        png = (self.results / f"{label}.png").read_bytes()
        self.screenshot_hashes[label] = hashlib.sha256(png).hexdigest()
        return interpreted

    def assert_saved_piece(self, root, row, column, expected, description):
        grid = self.ui.board_grid(root)
        cell = grid[row * 8 + column]
        found = []
        for node in self.ui.nodes(root):
            text = node_text(node)
            node_box = bounds(node)
            if (
                not text
                or not contains_piece(text)
                or node_box is None
                or node.attrib.get("visible") != "true"
            ):
                continue
            x, y = center(node_box)
            if cell[0] <= x <= cell[2] and cell[1] <= y <= cell[3]:
                found.append(text)
        if expected and not found:
            raise AssertionError("Expected a saved chess piece at " + description)
        if not expected and found:
            raise AssertionError("Expected a saved empty cell at " + description + ": " + repr(found))

    def validate_saved_ui(self, label):
        xml_path = self.results / f"{label}.xml"
        png_path = self.results / f"{label}.png"
        if not xml_path.is_file() or not png_path.is_file():
            raise AssertionError("Missing pulled UI XML or screenshot for " + label)
        root = ET.parse(xml_path).getroot()
        windows = list(root.iter("window"))
        overlays = [
            window for window in windows
            if window.attrib.get("type") == "4"
            and window.attrib.get("title") == OVERLAY_TITLE
            and window.attrib.get("package") == PACKAGE
        ]
        if label == "00-before-lock":
            if overlays:
                raise AssertionError("The interactive window list contained an overlay before Vergrendel")
            app_activities = [
                window for window in windows
                if window.attrib.get("type") == "1" and window.attrib.get("package") == PACKAGE
            ]
            if len(app_activities) != 1:
                raise AssertionError("Expected exactly one interactive LockChess Activity before Vergrendel")
            ui_root = app_activities[0]
        else:
            if len(overlays) != 1:
                raise AssertionError("Expected exactly one interactive titled LockChess overlay in " + label)
            ui_root = overlays[0]
            overlay_nodes = list(ui_root.iter("node"))
            if not any(
                "LockChess" in node.attrib.get("text", "")
                and node.attrib.get("visible") == "true"
                for node in overlay_nodes
            ):
                raise AssertionError("The interactive overlay hierarchy has no visible LockChess title")
        all_texts = self.ui.texts(ui_root)
        if all_texts.count("Vergrendel") != 1:
            raise AssertionError("Expected exactly one Vergrendel action in " + label)
        if not any(
            node.attrib.get("text") == "Vergrendel" and node.attrib.get("visible") == "true"
            for node in ui_root.iter("node")
        ):
            raise AssertionError("The primary Vergrendel action is not visible in " + label)
        remaining = REMOVED_CONTROLS.intersection(all_texts)
        if remaining:
            raise AssertionError("Redundant lock controls remain in " + label + ": " + repr(remaining))
        if STALE_IDLE in all_texts:
            raise AssertionError("Contradictory idle lock status remains in " + label)
        expected_status = LOCK_IDLE if label == "00-before-lock" else LOCK_CONFIRMED
        unexpected_status = LOCK_CONFIRMED if label == "00-before-lock" else LOCK_IDLE
        if all_texts.count(expected_status) != 1:
            raise AssertionError("Expected exactly one honest lock status in " + label)
        if unexpected_status in all_texts:
            raise AssertionError("Unexpected lock status in " + label + ": " + unexpected_status)
        if not any(
            node.attrib.get("text") == expected_status and node.attrib.get("visible") == "true"
            for node in ui_root.iter("node")
        ):
            raise AssertionError("The honest lock status is not visible in " + label)
        grid = self.ui.board_grid(ui_root)
        if len(grid) != 64:
            raise AssertionError("The saved hierarchy does not contain all 64 board cells")
        if label == "04-after-locked-move":
            self.assert_saved_piece(ui_root, 3, 3, True, "saved e4 after automatic black flip")
            self.assert_saved_piece(ui_root, 1, 3, False, "saved old e2 after automatic black flip")
            if not self.ui.san_matches(ui_root, ["e4"]):
                raise AssertionError("The saved interactive hierarchy has no SAN e4")
            if not any("Zet gespeeld: e4" in value for value in self.ui.texts(ui_root)):
                raise AssertionError("The saved interactive hierarchy has no honest e4 status")
        else:
            self.assert_saved_piece(ui_root, 6, 4, True, "saved initial e2 in " + label)
            self.assert_saved_piece(ui_root, 4, 4, False, "saved initial e4 in " + label)
        png = png_path.read_bytes()
        if len(png) < 1_000 or png[:8] != b"\x89PNG\r\n\x1a\n" or png[12:16] != b"IHDR":
            raise AssertionError("Invalid PNG screenshot for " + label)
        width, height = struct.unpack(">II", png[16:24])
        if (width, height) != (self.ui.width, self.ui.height):
            raise AssertionError("Unexpected screenshot dimensions for " + label + ": " + repr((width, height)))

    def assert_locked_and_on(self, captured):
        validate_locked_and_on(captured)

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

    def enable_accessibility(self):
        current_result = self.ui.shell("settings", "get", "secure", "enabled_accessibility_services", timeout=25, check=False)
        current = current_result.stdout.strip()
        services = [] if current in ("", "null") else [value for value in current.split(":") if value]
        if SERVICE not in services and SERVICE_SHORT not in services:
            services.append(SERVICE)
        enabled_value = ":".join(services)
        outputs = [
            "previous enabled_accessibility_services=" + current,
            "requested enabled_accessibility_services=" + enabled_value,
        ]
        for arguments in (
            ("settings", "put", "secure", "enabled_accessibility_services", enabled_value),
            ("settings", "put", "secure", "accessibility_enabled", "1"),
        ):
            result = self.ui.shell(*arguments, timeout=25, check=False)
            outputs.append(" ".join(arguments) + "\n" + result.stdout + result.stderr)
            if result.returncode != 0:
                (self.results / "accessibility-setup.txt").write_text("\n".join(outputs), encoding="utf-8")
                raise AssertionError("Could not enable the LockChess accessibility service in secure settings")
        deadline = time.monotonic() + 20
        confirmed = ""
        while time.monotonic() < deadline:
            enabled = self.ui.shell("settings", "get", "secure", "enabled_accessibility_services", timeout=25, check=False)
            flag = self.ui.shell("settings", "get", "secure", "accessibility_enabled", timeout=25, check=False)
            enabled_text = enabled.stdout.strip()
            flag_text = flag.stdout.strip()
            if flag_text == "1" and (SERVICE in enabled_text.split(":") or SERVICE_SHORT in enabled_text.split(":")):
                confirmed = enabled_text
                break
            time.sleep(1)
        accessibility = self.ui.shell("dumpsys", "accessibility", timeout=35, check=False)
        outputs.extend([
            "confirmed enabled_accessibility_services=" + confirmed,
            "accessibility_enabled=" + flag_text,
            "dumpsys accessibility:\n" + accessibility.stdout + accessibility.stderr,
        ])
        (self.results / "accessibility-setup.txt").write_text("\n".join(outputs), encoding="utf-8")
        if not confirmed:
            raise AssertionError("The accessibility service did not appear in enabled_accessibility_services")
        self.ui.record("The LockChess accessibility service component is enabled in the isolated emulator")

    def run_instrumentation(self):
        result = self.ui.run(
            [
                "shell", "am", "instrument", "-w", "-r",
                "-e", "class", TEST_CLASS,
                TEST_RUNNER,
            ],
            timeout=240,
            check=False,
        )
        self.instrumentation_returncode = result.returncode
        output = result.stdout + result.stderr
        (self.results / "instrumentation.txt").write_text(output, encoding="utf-8")
        print(output, flush=True)

    def pull_evidence(self):
        manifest = self.ui.run(
            ["exec-out", "run-as", PACKAGE, "cat", "files/lock-screen/manifest.txt"],
            timeout=30,
            check=False,
        )
        manifest_text = manifest.stdout + manifest.stderr
        (self.results / "pull-manifest-result.txt").write_text(manifest_text, encoding="utf-8")
        if manifest.returncode != 0:
            raise AssertionError("Could not read the instrumentation evidence manifest: " + manifest_text)
        names = [value.strip() for value in manifest.stdout.splitlines() if value.strip()]
        if not names:
            raise AssertionError("The instrumentation evidence manifest is empty")
        failures = []
        warnings = []
        for name in names:
            if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
                raise AssertionError("Unsafe evidence filename: " + repr(name))
            result = self.ui.run(
                ["exec-out", "run-as", PACKAGE, "cat", "files/lock-screen/" + name],
                timeout=40,
                check=False,
                text=False,
            )
            if result.returncode != 0:
                failures.append(name + ": " + result.stderr.decode("utf-8", "replace"))
                continue
            (self.results / name).write_bytes(result.stdout)
            if result.stderr:
                warnings.append(name + " stderr: " + result.stderr.decode("utf-8", "replace"))
        (self.results / "pull-stderr.txt").write_text("\n".join(failures + warnings), encoding="utf-8")
        if failures:
            raise AssertionError("Could not pull all instrumentation evidence: " + repr(failures))

    def run(self):
        self.activate_admin()
        self.enable_accessibility()
        self.ui.shell("am", "start", "-W", "-n", ACTIVITY, timeout=40)
        self.run_instrumentation()
        self.pull_evidence()
        actions_path = self.results / "instrumentation-results.txt"
        actions = actions_path.read_text(encoding="utf-8") if actions_path.is_file() else ""
        if self.instrumentation_returncode != 0 or "ACTION COMPLETE" not in actions:
            failure = (self.results / "failure.txt").read_text(encoding="utf-8", errors="replace") if (self.results / "failure.txt").is_file() else ""
            raise AssertionError(
                "Instrumentation did not complete all actions; returncode="
                + str(self.instrumentation_returncode) + "\n" + actions + "\n" + failure
            )
        for marker in (
            "ACTION: fresh game and initial board verified without an overlay",
            "ACTION: honest idle status visible before locking",
            "ACTION: honest secure-lock confirmation visible in the overlay",
            "ACTION: overlay visible immediately and after five seconds",
            "ACTION: legal e4 touch move and SAN verified above the locked keyguard",
        ):
            if marker not in actions:
                raise AssertionError("Missing instrumentation action marker: " + marker)
        rebind_path = self.results / "accessibility-rebind.txt"
        rebind = rebind_path.read_text(encoding="utf-8", errors="replace") if rebind_path.is_file() else ""
        if SERVICE not in rebind or "Bound services:{Service[label=LockChess-overlay" not in rebind:
            raise AssertionError("No independent evidence that the accessibility service re-bound after instrumentation start")
        self.ui.record("The enabled LockChess accessibility service verifiably re-bound after instrumentation force-stopped the package")

        before = self.validate_saved("00-before-lock")
        if before["keyguard_locked"] is not False:
            raise AssertionError("The emulator did not start unlocked: " + before["summary"])
        if before["keyguard_secure"] is not True:
            raise AssertionError("The secure emulator keyguard was not configured: " + before["summary"])
        if before["overlay_present"]:
            raise AssertionError("The overlay existed before the explicit Vergrendel action: " + before["summary"])
        self.ui.record("Secure emulator keyguard starts unlocked and no LockChess overlay exists yet")

        first = self.validate_saved("01-just-locked")
        second = self.validate_saved("02-after-5s")
        self.assert_locked_and_on(first)
        self.assert_locked_and_on(second)
        self.ui.record("Display stays ON immediately and five seconds after Vergrendel")
        self.ui.record("Secure keyguard stays locked without dismissal while a visible TYPE_ACCESSIBILITY_OVERLAY belongs to LockChess")

        final = self.validate_saved("04-after-locked-move")
        self.assert_locked_and_on(final)
        if self.screenshot_hashes["00-before-lock"] == self.screenshot_hashes["01-just-locked"]:
            raise AssertionError("Locking did not change the screenshot")
        if self.screenshot_hashes["04-after-locked-move"] in {
            self.screenshot_hashes["01-just-locked"],
            self.screenshot_hashes["02-after-5s"],
        }:
            raise AssertionError("The legal locked move did not change the screenshot")
        hash_lines = [f"{label} {digest}" for label, digest in self.screenshot_hashes.items()]
        (self.results / "screenshot-hashes.txt").write_text("\n".join(hash_lines) + "\n", encoding="utf-8")
        self.ui.record("A legal touch-driven move and SAN update work in the accessibility overlay while the secure keyguard remains locked")
        self.ui.record(
            "Emulator evidence only for the interactive accessibility overlay; physical-device behavior is not claimed; keyguard_secure="
            + str(final["keyguard_secure"])
        )
        self.ui.record("ALL LOCKCHESS ACCESSIBILITY-OVERLAY EMULATOR TESTS PASSED")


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
        (test.results / "validator-failure.txt").write_text(failure, encoding="utf-8")
        try:
            test.evidence("99-validator-failure")
        except Exception:
            pass
        print(failure, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
