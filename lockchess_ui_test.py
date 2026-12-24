#!/usr/bin/env python3
import argparse
import re
import subprocess
import sys
import time
import traceback
import xml.etree.ElementTree as ET
from collections import Counter
from itertools import combinations
from pathlib import Path

BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
CLOCK = re.compile(r"^(\d+):(\d{2})$")
CHESS_PIECES = frozenset("♔♕♖♗♘♙♚♛♜♝♞♟")


def bounds(node):
    match = BOUNDS.fullmatch(node.attrib.get("bounds", ""))
    if not match:
        return None
    x1, y1, x2, y2 = (int(value) for value in match.groups())
    return x1, y1, x2, y2


def center(box):
    return (box[0] + box[2]) // 2, (box[1] + box[3]) // 2


def node_text(node):
    return node.attrib.get("text") or node.attrib.get("content-desc") or ""


def contains_piece(text):
    return any(character in CHESS_PIECES for character in text)


class LockChessUI:
    def __init__(self, serial, results):
        self.adb = ["adb", "-s", serial]
        self.results = Path(results)
        self.results.mkdir(parents=True, exist_ok=True)
        self.checks = []
        self.latest_root = None
        self.width, self.height = self.screen_size()

    def run(self, arguments, timeout=40, check=True, text=True):
        return subprocess.run(
            self.adb + arguments,
            capture_output=True,
            text=text,
            errors="replace" if text else None,
            timeout=timeout,
            check=check,
        )

    def shell(self, *arguments, timeout=40, check=True):
        return self.run(["shell", *arguments], timeout=timeout, check=check)

    def screen_size(self):
        result = subprocess.run(
            ["adb", "-s", self.adb[-1], "shell", "wm", "size"],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        sizes = re.findall(r"(\d+)x(\d+)", result.stdout)
        if not sizes:
            raise RuntimeError("Could not determine emulator screen size: " + result.stdout)
        return int(sizes[-1][0]), int(sizes[-1][1])

    def record(self, message):
        line = "PASS: " + message
        self.checks.append(line)
        print(line, flush=True)
        (self.results / "results.txt").write_text("\n".join(self.checks) + "\n", encoding="utf-8")

    def dump(self, label=None):
        last_error = None
        for _ in range(4):
            result = self.shell("uiautomator", "dump", "/data/local/tmp/lockchess-window.xml", check=False)
            if result.returncode == 0:
                xml = self.shell("cat", "/data/local/tmp/lockchess-window.xml", check=False).stdout
                try:
                    root = ET.fromstring(xml)
                    self.latest_root = root
                    if label:
                        (self.results / (label + ".xml")).write_text(xml, encoding="utf-8")
                    return root
                except ET.ParseError as error:
                    last_error = error
            else:
                last_error = RuntimeError(result.stdout + result.stderr)
            time.sleep(1)
        raise RuntimeError("Could not dump Android UI: " + str(last_error))

    def screenshot(self, label):
        destination = self.results / (label + ".png")
        with destination.open("wb") as handle:
            subprocess.run(
                self.adb + ["exec-out", "screencap", "-p"],
                stdout=handle,
                stderr=subprocess.PIPE,
                timeout=40,
                check=True,
            )

    def nodes(self, root):
        return list(root.iter("node"))

    def texts(self, root):
        return [node_text(node) for node in self.nodes(root) if node_text(node)]

    def wait_for(self, predicate, description, timeout=25):
        deadline = time.monotonic() + timeout
        last_error = None
        while time.monotonic() < deadline:
            try:
                root = self.dump()
                if predicate(root):
                    return root
            except Exception as error:
                last_error = error
            time.sleep(1)
        if self.latest_root is not None:
            (self.results / "wait-failure.xml").write_text(
                ET.tostring(self.latest_root, encoding="unicode"), encoding="utf-8"
            )
        raise AssertionError("Timed out waiting for " + description + ": " + str(last_error))

    def wait_text(self, text, timeout=25):
        return self.wait_for(lambda root: any(text in value for value in self.texts(root)), repr(text), timeout)

    def wait_message(self, text, timeout=25):
        # Compose removes off-screen semantics from the hierarchy. Return to
        # the top before asserting the status message below the app bar.
        self.scroll_top()
        return self.wait_text(text, timeout)

    def swipe(self, toward_bottom):
        x = self.width // 2
        if toward_bottom:
            start_y, end_y = int(self.height * 0.80), int(self.height * 0.25)
        else:
            start_y, end_y = int(self.height * 0.25), int(self.height * 0.80)
        self.shell("input", "swipe", str(x), str(start_y), str(x), str(end_y), "250")
        time.sleep(0.6)

    def scroll_top(self):
        for _ in range(4):
            self.swipe(toward_bottom=False)

    def visible_bounds(self, node, parent):
        box = bounds(node)
        if box is None:
            return None
        visible = [box[0], box[1], box[2], box[3]]
        current = node
        while current is not None:
            ancestor_box = bounds(current)
            if ancestor_box is not None:
                visible[0] = max(visible[0], ancestor_box[0])
                visible[1] = max(visible[1], ancestor_box[1])
                visible[2] = min(visible[2], ancestor_box[2])
                visible[3] = min(visible[3], ancestor_box[3])
            current = parent.get(current)
        visible[0] = max(visible[0], 0)
        visible[1] = max(visible[1], 70)
        visible[2] = min(visible[2], self.width)
        visible[3] = min(visible[3], self.height - 20)
        if visible[2] - visible[0] < 8 or visible[3] - visible[1] < 8:
            return None
        return tuple(visible)

    def click_text(self, text):
        for attempt in range(7):
            root = self.dump()
            parent = {child: node for node in root.iter() for child in node}
            candidates = [node for node in self.nodes(root) if node_text(node) == text]
            for candidate in candidates:
                current = candidate
                while current is not None:
                    box = bounds(current)
                    if (
                        current.attrib.get("clickable") == "true"
                        and current.attrib.get("enabled") != "false"
                        and box is not None
                    ):
                        visible = self.visible_bounds(current, parent)
                        if visible is not None:
                            x, y = center(visible)
                            self.shell("input", "tap", str(x), str(y))
                            time.sleep(0.8)
                            return
                        _, y = center(box)
                        self.swipe(toward_bottom=y >= self.height / 2)
                        break
                    current = parent.get(current)
                else:
                    continue
                break
            else:
                self.swipe(toward_bottom=attempt % 2 == 0)
                continue
            if attempt % 2 == 1:
                self.swipe(toward_bottom=False)
        if self.latest_root is not None:
            (self.results / "click-failure.xml").write_text(
                ET.tostring(self.latest_root, encoding="unicode"), encoding="utf-8"
            )
        raise AssertionError("Could not click visible control: " + text)

    def board_grid(self, root):
        candidates = {}
        for node in self.nodes(root):
            if node.attrib.get("clickable") != "true" or node.attrib.get("enabled") == "false":
                continue
            box = bounds(node)
            if box is None:
                continue
            width, height = box[2] - box[0], box[3] - box[1]
            # Compose distributes rounding leftovers to the last row/column,
            # so edge cells can be 96 px while the other cells are 84 px.
            if 40 <= width <= 250 and 40 <= height <= 250 and abs(width - height) <= 24:
                candidates[box] = node
        by_origin = {(box[0], box[1]): box for box in candidates}
        x_counts = Counter(box[0] for box in candidates)
        y_counts = Counter(box[1] for box in candidates)
        xs = sorted(x for x, count in x_counts.items() if count >= 8)
        ys = sorted(y for y, count in y_counts.items() if count >= 8)
        for x_choice in combinations(xs, 8):
            for y_choice in combinations(ys, 8):
                if all((x, y) in by_origin for x in x_choice for y in y_choice):
                    return [by_origin[(x, y)] for y in y_choice for x in x_choice]
        summary = [
            {"bounds": box, "text": node_text(node)}
            for box, node in list(candidates.items())[:100]
        ]
        (self.results / "board-candidates.txt").write_text(repr(summary), encoding="utf-8")
        raise AssertionError("Could not identify the 8x8 clickable chess board; candidates: " + repr(summary[:12]))

    def tap_cell(self, row, col):
        root = self.dump()
        grid = self.board_grid(root)
        box = grid[row * 8 + col]
        x, y = center(box)
        if not (0 <= x < self.width and 0 <= y < self.height):
            self.scroll_top()
            root = self.dump()
            grid = self.board_grid(root)
            box = grid[row * 8 + col]
            x, y = center(box)
        self.shell("input", "tap", str(x), str(y))
        time.sleep(0.7)

    def assert_piece(self, row, col, expected, description):
        root = self.dump()
        grid = self.board_grid(root)
        box = grid[row * 8 + col]
        found = []
        for node in self.nodes(root):
            text = node_text(node)
            node_box = bounds(node)
            if not text or not contains_piece(text) or node_box is None:
                continue
            x, y = center(node_box)
            if box[0] <= x <= box[2] and box[1] <= y <= box[3]:
                found.append(text)
        if expected and not found:
            raise AssertionError("Expected a chess piece at " + description + ", cell " + str((row, col)))
        if not expected and found:
            raise AssertionError("Expected an empty cell at " + description + ", found " + repr(found))

    def san_text(self, root):
        return "\n".join(value for value in self.texts(root) if re.match(r"^\d+\.", value))

    def san_matches(self, root, expected, unexpected=()):
        value = self.san_text(root)
        for move in expected:
            if not re.search(r"(?<![A-Za-z0-9])" + re.escape(move) + r"(?![A-Za-z0-9])", value):
                return False
        for move in unexpected:
            if re.search(r"(?<![A-Za-z0-9])" + re.escape(move) + r"(?![A-Za-z0-9])", value):
                return False
        return True

    def wait_san(self, expected, unexpected=()):
        state = "SAN " + repr(expected) + " without " + repr(unexpected) if expected else "visible empty SAN list"
        description = state + " after scrolling it into view"
        last_error = None
        # SAN sits below the board. The added lock status can move it just
        # outside the Activity viewport, so use real user swipes to reveal it.
        self.scroll_top()
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            try:
                root = self.dump()
                if expected:
                    matches = self.san_matches(root, expected, unexpected)
                else:
                    matches = "Nog geen zetten" in self.texts(root) and not self.san_text(root)
                if matches:
                    return root
            except Exception as error:
                last_error = error
            self.swipe(toward_bottom=True)
        if self.latest_root is not None:
            (self.results / "wait-failure.xml").write_text(
                ET.tostring(self.latest_root, encoding="unicode"), encoding="utf-8"
            )
        raise AssertionError("Timed out waiting for " + description + ": " + str(last_error))

    def control_enabled(self, candidate, parent):
        current = candidate
        while current is not None:
            if current.attrib.get("enabled") == "false":
                return False
            if current.attrib.get("clickable") == "true":
                return current.attrib.get("enabled") != "false"
            current = parent.get(current)
        return False

    def run_tests(self):
        self.wait_text("Wit is aan zet", timeout=35)
        self.scroll_top()
        self.dump("01-start")
        self.screenshot("01-start")
        self.assert_piece(6, 4, True, "initial e2")
        self.assert_piece(4, 4, False, "initial e4")
        self.record("Fresh untimed game renders all 64 squares in white orientation")

        self.tap_cell(6, 4)
        self.screenshot("02-e2-selected")
        self.tap_cell(4, 4)
        self.wait_message("Zet gespeeld: e4")
        self.wait_san(["e4"])
        self.dump("03-e4-san")
        self.screenshot("03-e4-san")
        self.scroll_top()
        self.screenshot("03-e4")
        self.assert_piece(3, 3, True, "e4 after automatic black flip")
        self.assert_piece(1, 3, False, "old e2 after automatic black flip")
        self.record("Legal tap-to-move updates SAN and automatically flips the board")

        self.click_text("Zet terug")
        self.wait_message("Laatste halve zet teruggezet")
        self.wait_san([])
        self.scroll_top()
        self.assert_piece(6, 4, True, "e2 restored by undo")
        self.assert_piece(4, 4, False, "e4 cleared by undo")
        self.record("One-ply undo restores the board and white orientation")

        self.tap_cell(6, 4)
        self.tap_cell(4, 4)
        self.wait_message("Zet gespeeld: e4")
        self.tap_cell(6, 3)
        self.screenshot("04-e7-selected")
        self.tap_cell(4, 3)
        self.wait_message("Zet gespeeld: e5")
        self.wait_san(["e4", "e5"])
        self.screenshot("05-e4-e5")
        self.record("Two human players can make consecutive pass-and-play moves")

        self.click_text("Zet terug")
        self.wait_message("Laatste halve zet teruggezet")
        self.wait_san(["e4"], ["e5"])
        self.scroll_top()
        self.assert_piece(3, 3, True, "e4 retained after one-ply undo")
        self.assert_piece(6, 3, True, "e7 restored after one-ply undo")
        self.assert_piece(4, 3, False, "e5 cleared after one-ply undo")
        self.record("Undo removes exactly one half-move, not the whole move pair")

        self.click_text("Zet terug")
        self.wait_message("Laatste halve zet teruggezet")
        self.wait_san([])
        self.click_text("1 min")
        self.wait_message("Nieuw spel gestart")
        time.sleep(3.2)
        root = self.dump("06-clock")
        clock_values = []
        for value in self.texts(root):
            match = CLOCK.fullmatch(value)
            if match:
                clock_values.append(int(match.group(1)) * 60 + int(match.group(2)))
        if not any(0 < value <= 59 for value in clock_values):
            raise AssertionError("The one-minute clock did not count down: " + repr(clock_values))
        self.screenshot("06-clock")
        self.record("The one-minute preset starts a fresh game and counts down")

        self.scroll_top()
        self.tap_cell(6, 4)
        self.tap_cell(4, 4)
        self.wait_message("Zet gespeeld: e4")
        self.click_text("Opslaan")
        self.wait_message("Spel opgeslagen")
        self.click_text("Herstellen")
        self.wait_message("Spel hersteld; alle zetten en SAN zijn geverifieerd")
        self.wait_san(["e4"])
        self.screenshot("07-restored")
        self.record("Save and verified restore preserve the released game state")

        self.click_text("Opgeven")
        self.wait_text("Welke speler geeft op?")
        self.click_text("Wit")
        self.wait_message("Wit geeft op")
        root = self.dump("08-resigned")
        parent = {child: node for node in root.iter() for child in node}
        undo_nodes = [node for node in self.nodes(root) if node_text(node) == "Zet terug"]
        if not undo_nodes or any(self.control_enabled(node, parent) for node in undo_nodes):
            raise AssertionError("Undo remained enabled after resignation")
        self.screenshot("08-resigned")
        self.record("Resignation ends the game and disables undo")

        self.click_text("Zonder klok")
        self.wait_message("Nieuw spel gestart")
        self.wait_text("∞")
        self.record("The untimed preset starts another fresh offline game")
        self.record("ALL LOCKCHESS SIMULATOR TESTS PASSED")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--serial", default="localhost:5555")
    parser.add_argument("--results", default="test-results")
    args = parser.parse_args()
    ui = LockChessUI(args.serial, args.results)
    try:
        ui.run_tests()
    except Exception as error:
        failure = traceback.format_exc()
        (ui.results / "failure.txt").write_text(failure, encoding="utf-8")
        try:
            ui.dump("99-failure")
            ui.screenshot("99-failure")
        except Exception:
            pass
        print(failure, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
