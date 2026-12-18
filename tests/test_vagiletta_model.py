"""1.8.0 / sub-task 1 — TODO 8.12: the VAGILETTA model (ECUs, sketches, boards).

Qt-free. The fake arduino-cli used by the later window tests is checked here too,
against what the real arduino-cli 1.3.0 did on the bench PC (PLAN.md section 20).

Run from the repo root:  python -m unittest discover -s tests -v
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

from src.vagiletta_model import (
    CLEAN_SKETCH,
    ECU_NAMES,
    MAX_ECUS,
    UNO_FQBN,
    BoardRef,
    BoardTracker,
    ConnectedBoard,
    Ecu,
    EcuState,
    WatchParser,
    assignable,
    board_from_entry,
    build_key,
    check_sketch,
    ecu_state,
    ecus_on,
    flash_batch,
    flash_problem,
    holder,
    next_ecu_name,
    parse_board_list,
    platform_of,
    port_key,
    ready_ecus,
    resolve,
    serial_is_unique,
    short_serial,
    sketch_issue,
    sketch_path,
    valid_sketch_name,
    verify_problem,
    visible_boards,
)

FAKE_CLI = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "fake_arduino_cli.py"
)

UNO_SN = "85736323838351F0B1C1"
UNO2_SN = "8573632383835180E1D0"
CH340_ID = "5&2A2B3C4D&0&2"  # a Windows instance ID: no real serial number

# `board list --watch --format json`, arduino-cli 1.3.0 on the bench PC, no
# Arduino attached (2026-12-17): two indented objects, one per COM port
REAL_WATCH_NO_BOARD = (
    "{\n"
    '  "eventType": "add",\n'
    '  "port": {\n'
    '    "address": "COM15",\n'
    '    "label": "COM15",\n'
    '    "protocol": "serial",\n'
    '    "protocol_label": "Serial Port",\n'
    '    "properties": {}\n'
    "  }\n"
    "}\n"
    "{\n"
    '  "eventType": "add",\n'
    '  "port": {\n'
    '    "address": "COM14",\n'
    '    "label": "COM14",\n'
    '    "protocol": "serial",\n'
    '    "protocol_label": "Serial Port",\n'
    '    "properties": {}\n'
    "  }\n"
    "}\n"
)


def uno_entry(port, serial=UNO_SN):
    """A genuine Uno R3, laid out as arduino-cli 1.3.0 printed the two bench
    Unos (2026-12-18); the serial numbers here are made up."""
    return {
        "matching_boards": [{"name": "Arduino UNO", "fqbn": UNO_FQBN}],
        "port": {
            "address": port,
            "label": port,
            "protocol": "serial",
            "protocol_label": "Serial Port (USB)",
            "properties": {
                "configuration": "",
                "manufacturer": "Arduino (www.arduino.cc)",
                "pid": "0x0043",
                "product": "",
                "serialNumber": serial,
                "vid": "0x2341",
            },
            "hardware_id": serial,
        },
    }


def clone_entry(port, instance=CH340_ID):
    """A CH340 clone: no board recognised, a Windows-made serial number."""
    return {
        "port": {
            "address": port,
            "label": port,
            "protocol": "serial",
            "protocol_label": "Serial Port (USB)",
            "properties": {"pid": "0x7523", "serialNumber": instance, "vid": "0x1A86"},
        }
    }


def mega_entry(port):
    entry = uno_entry(port, serial="5573932393735151A0C1")
    entry["matching_boards"] = [{"name": "Arduino Mega", "fqbn": "arduino:avr:mega"}]
    return entry


UNO = board_from_entry(uno_entry("COM7"))
UNO2 = board_from_entry(uno_entry("COM8", UNO2_SN))
CLONE = board_from_entry(clone_entry("COM9"))
MEGA = board_from_entry(mega_entry("COM10"))


def make_sketch(root, folder, filename=None):
    os.makedirs(os.path.join(root, folder), exist_ok=True)
    path = os.path.join(root, folder, filename or folder + ".ino")
    with open(path, "w", encoding="utf-8") as f:
        f.write(CLEAN_SKETCH)
    return path


class EcuNameTests(unittest.TestCase):
    def test_26_names_a_to_z(self):
        self.assertEqual(MAX_ECUS, 26)
        self.assertEqual(ECU_NAMES[0], "ECU-A")
        self.assertEqual(ECU_NAMES[-1], "ECU-Z")
        self.assertEqual(len(set(ECU_NAMES)), 26)

    def test_first_free_letter(self):
        self.assertEqual(next_ecu_name([]), "ECU-A")
        self.assertEqual(next_ecu_name(["ECU-A", "ECU-B"]), "ECU-C")
        # ECU-B removed from A, B, C: the next Add makes ECU-B again
        self.assertEqual(next_ecu_name(["ECU-A", "ECU-C"]), "ECU-B")

    def test_none_after_z(self):
        self.assertIsNone(next_ecu_name(ECU_NAMES))
        self.assertEqual(next_ecu_name(ECU_NAMES[:-1]), "ECU-Z")


class SketchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_sketch_names_like_arduino_cli(self):
        for name in ("ECU-A", "ok.v1-x_y", "_x", "9lives", "a" * 63):
            self.assertTrue(valid_sketch_name(name), name)
        for name in ("", "bad name", "-dash", ".dot", "end.", "a" * 64, "è", None):
            self.assertFalse(valid_sketch_name(name), name)

    def test_sketch_path_is_folder_slash_name(self):
        self.assertEqual(
            sketch_path(self.root, "ECU-A"),
            os.path.join(self.root, "ECU-A", "ECU-A.ino"),
        )

    def test_good_sketch(self):
        self.assertIsNone(check_sketch(make_sketch(self.root, "ECU-A")))

    def test_no_sketch(self):
        self.assertEqual(check_sketch(None), "No sketch linked.")

    def test_missing_file(self):
        path = os.path.join(self.root, "Gone", "Gone.ino")
        self.assertIn("not found", check_sketch(path))

    def test_not_an_ino(self):
        self.assertIn("not an Arduino sketch", check_sketch(self.root + "/x/x.cpp"))

    def test_name_differs_from_folder(self):
        reason = check_sketch(make_sketch(self.root, "folder", "other.ino"))
        self.assertIn("rename the folder 'folder' to 'other'", reason)
        self.assertIn("'folder.ino'", reason)

    def test_short_reasons_for_the_boxes(self):
        missing = os.path.join(self.root, "Gone", "Gone.ino")
        misnamed = make_sketch(self.root, "folder", "other.ino")
        self.assertEqual(sketch_issue(missing)[0], "Sketch not found.")
        self.assertEqual(sketch_issue(misnamed)[0], "File and folder names differ.")
        self.assertEqual(sketch_issue("x/y.txt")[0], "Not a .ino file.")
        self.assertIsNone(sketch_issue(make_sketch(self.root, "Fine")))
        self.assertEqual(
            ecu_state(Ecu("ECU-A", ino_path=missing), [])[1], "Sketch not found."
        )

    def test_case_counts(self):
        # arduino-cli 1.3.0 refused CaseT/caset.ino on Windows (2026-12-17)
        self.assertIsNotNone(check_sketch(make_sketch(self.root, "CaseT", "caset.ino")))


class BoardParseTests(unittest.TestCase):
    def test_genuine_uno(self):
        self.assertEqual(UNO.port, "COM7")
        self.assertEqual(UNO.name, "Arduino UNO")
        self.assertEqual(UNO.fqbn, UNO_FQBN)
        self.assertEqual(UNO.serial, UNO_SN)
        self.assertEqual((UNO.vid, UNO.pid), ("0x2341", "0x0043"))
        self.assertTrue(UNO.identified)
        self.assertTrue(UNO.unique)

    def test_clone_is_unidentified_without_serial(self):
        self.assertFalse(CLONE.identified)
        self.assertFalse(CLONE.unique)
        self.assertEqual((CLONE.vid, CLONE.pid), ("0x1a86", "0x7523"))
        self.assertEqual(CLONE.label(), "COM9 - unidentified")

    def test_label_shows_the_serial_tail(self):
        # Two Unos share "857363238383": the end tells them apart
        self.assertEqual(UNO.label(), "COM7 - Arduino UNO, SN …F0B1C1")
        self.assertEqual(short_serial("ABC"), "ABC")

    def test_windows_instance_ids_are_not_serials(self):
        self.assertTrue(serial_is_unique(UNO_SN))
        for value in (CH340_ID, "", None):
            self.assertFalse(serial_is_unique(value))

    def test_board_list_keeps_serial_ports_in_order(self):
        text = json.dumps(
            {
                "detected_ports": [
                    uno_entry("COM10", UNO2_SN),
                    clone_entry("COM9"),
                    uno_entry("COM3"),
                    {"port": {"address": "192.168.1.7", "protocol": "network"}},
                ]
            }
        )
        boards = parse_board_list(text)
        self.assertEqual([b.port for b in boards], ["COM3", "COM9", "COM10"])
        self.assertEqual([b.port for b in visible_boards(boards)], ["COM3", "COM10"])
        self.assertEqual(len(visible_boards(boards, show_unidentified=True)), 3)

    def test_real_output_without_arduino(self):
        events = WatchParser().feed(REAL_WATCH_NO_BOARD)
        boards = [board_from_entry(e) for e in events]
        self.assertEqual([b.port for b in boards], ["COM15", "COM14"])
        self.assertFalse(any(b.identified or b.serial for b in boards))

    def test_pre_1_0_bare_list(self):
        old = [
            {
                "boards": [{"name": "Arduino Uno", "fqbn": UNO_FQBN}],
                "port": {"address": "COM3", "protocol": "serial"},
            }
        ]
        self.assertEqual(parse_board_list(json.dumps(old))[0].name, "Arduino Uno")

    def test_uno_preferred_among_matches(self):
        entry = uno_entry("COM7")
        entry["matching_boards"].insert(0, {"name": "Other", "fqbn": "x:y:z"})
        self.assertEqual(board_from_entry(entry).fqbn, UNO_FQBN)

    def test_port_order_is_natural(self):
        self.assertLess(port_key("COM3"), port_key("COM10"))


class WatchParserTests(unittest.TestCase):
    def test_objects_cut_anywhere(self):
        events = [
            {"eventType": "add", **uno_entry("COM7")},
            {"eventType": "remove", "port": {"address": "COM7", "protocol": "serial"}},
        ]
        text = "".join(json.dumps(e, indent=2) + "\n" for e in events)
        for size in (1, 2, 3, 7, 64, len(text)):
            parser, out = WatchParser(), []
            for i in range(0, len(text), size):
                out += parser.feed(text[i : i + size])
            self.assertEqual(out, events, f"chunk size {size}")

    def test_braces_and_quotes_inside_strings(self):
        tricky = {"eventType": "error", "error": 'bad "port" {x} [y] \\ end'}
        self.assertEqual(WatchParser().feed(json.dumps(tricky)), [tricky])

    def test_text_between_objects_is_skipped(self):
        text = 'warning: something\n{"eventType": "add"}\nmore\n'
        self.assertEqual(WatchParser().feed(text), [{"eventType": "add"}])

    def test_broken_object_reported_and_skipped(self):
        parser = WatchParser()
        self.assertEqual(parser.feed('{"a": tru}{"b": 1}'), [{"b": 1}])
        self.assertEqual(len(parser.errors), 1)


class TrackerTests(unittest.TestCase):
    def test_add_and_remove_events(self):
        tracker = BoardTracker()
        changes = tracker.apply(
            [
                {"eventType": "add", **uno_entry("COM7")},
                {"eventType": "add", **clone_entry("COM9")},
            ]
        )
        self.assertEqual([b.port for b in changes.added], ["COM7", "COM9"])
        self.assertEqual([b.port for b in tracker.boards], ["COM7", "COM9"])
        changes = tracker.apply(
            [{"eventType": "remove", "port": {"address": "COM7", "protocol": "serial"}}]
        )
        self.assertEqual(changes.removed, ["COM7"])
        self.assertEqual([b.port for b in tracker.boards], ["COM9"])

    def test_repeated_add_is_no_change(self):
        tracker = BoardTracker()
        event = {"eventType": "add", **uno_entry("COM7")}
        tracker.apply([event])
        self.assertFalse(tracker.apply([event]).changed)

    def test_unknown_remove_and_errors(self):
        tracker = BoardTracker()
        changes = tracker.apply(
            [
                {"eventType": "remove", "port": {"address": "COM5"}},
                {"eventType": "error", "error": "discovery died"},
            ]
        )
        self.assertFalse(changes.changed)
        self.assertEqual(changes.errors, ["discovery died"])

    def test_full_scan_replaces(self):
        tracker = BoardTracker()
        tracker.replace([UNO, CLONE])
        changes = tracker.replace([CLONE, UNO2])
        self.assertEqual([b.port for b in changes.added], ["COM8"])
        self.assertEqual(changes.removed, ["COM7"])


class BoardRefTests(unittest.TestCase):
    def test_found_by_serial_on_another_port(self):
        ref = UNO.ref()
        moved = board_from_entry(uno_entry("COM12"))
        self.assertIs(resolve(ref, [CLONE, moved]), moved)
        self.assertEqual(ref.with_port("COM12").port, "COM12")

    def test_unplugged(self):
        self.assertIsNone(resolve(UNO.ref(), [CLONE, UNO2]))
        self.assertIsNone(resolve(None, [UNO]))

    def test_port_only_ref(self):
        ref = CLONE.ref()
        self.assertIsNone(ref.serial)  # the Windows instance ID is not kept
        self.assertFalse(ref.unique)
        self.assertEqual(ref.label(), "COM9 (port only)")
        # Another clone in the same socket is the same port: taken as this ECU
        other = board_from_entry(clone_entry("COM9", "5&99&0&2"))
        self.assertIs(resolve(ref, [other]), other)

    def test_port_only_never_takes_a_board_with_a_serial(self):
        uno_on_9 = board_from_entry(uno_entry("COM9"))
        self.assertIsNone(resolve(CLONE.ref(), [uno_on_9]))

    def test_port_only_checks_vid_pid(self):
        ftdi = ConnectedBoard(port="COM9", vid="0x0403", pid="0x6001")
        self.assertIsNone(resolve(CLONE.ref(), [ftdi]))

    def test_json_round_trip(self):
        for ref in (UNO.ref(), CLONE.ref()):
            self.assertEqual(
                BoardRef.from_json(json.loads(json.dumps(ref.to_json()))), ref
            )

    def test_json_without_serial_or_port_is_no_board(self):
        for data in (None, {}, {"name": "Arduino Uno"}, "COM7"):
            self.assertIsNone(BoardRef.from_json(data))


class AssignmentTests(unittest.TestCase):
    def test_one_board_one_ecu(self):
        a = Ecu("ECU-A", board=UNO.ref())
        b = Ecu("ECU-B")
        self.assertIs(holder(UNO, [a, b]), a)
        self.assertIsNone(holder(UNO, [a, b], skip=a))
        self.assertFalse(assignable(UNO, b, [a, b]))
        self.assertTrue(assignable(UNO, a, [a, b]))  # its own board
        self.assertTrue(assignable(UNO2, b, [a, b]))

    def test_port_only_boards_have_no_owner(self):
        a = Ecu("ECU-A", board=CLONE.ref())
        b = Ecu("ECU-B", board=CLONE.ref())
        self.assertIsNone(holder(CLONE, [a, b]))
        self.assertEqual(ecus_on(CLONE, [a, b]), [a, b])

    def test_uno_only(self):
        ecu = Ecu("ECU-A")
        self.assertFalse(assignable(MEGA, ecu, [ecu]))
        self.assertTrue(assignable(CLONE, ecu, [ecu]))  # unidentified: maybe an Uno


class EcuStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ino = make_sketch(self.tmp.name, "ECU-A")

    def tearDown(self):
        self.tmp.cleanup()

    def state(self, ecu, boards):
        return ecu_state(ecu, boards)[0]

    def test_states_in_order(self):
        self.assertIs(self.state(Ecu("ECU-A"), [UNO]), EcuState.NO_SKETCH)
        bad = Ecu("ECU-A", ino_path=self.tmp.name + "/x/y.ino", board=UNO.ref())
        self.assertIs(self.state(bad, [UNO]), EcuState.BAD_SKETCH)
        self.assertIs(
            self.state(Ecu("ECU-A", ino_path=self.ino), [UNO]), EcuState.NO_BOARD
        )
        ecu = Ecu("ECU-A", ino_path=self.ino, board=UNO.ref())
        self.assertIs(self.state(ecu, [UNO2]), EcuState.NOT_CONNECTED)
        state, text, board = ecu_state(ecu, [UNO2, UNO])
        self.assertEqual((state, text, board), (EcuState.READY, "Ready: COM7.", UNO))

    def test_port_only_ready_says_so(self):
        ecu = Ecu("ECU-A", ino_path=self.ino, board=CLONE.ref())
        self.assertEqual(ecu_state(ecu, [CLONE])[1], "Ready: COM9 (port only).")

    def test_wrong_board_type(self):
        ecu = Ecu("ECU-A", ino_path=self.ino, board=MEGA.ref())
        self.assertIs(self.state(ecu, [MEGA]), EcuState.WRONG_BOARD)

    def test_ready_ecus_a_to_z(self):
        ino_c = make_sketch(self.tmp.name, "ECU-C")
        c = Ecu("ECU-C", ino_path=ino_c, board=UNO2.ref())
        a = Ecu("ECU-A", ino_path=self.ino, board=UNO.ref())
        b = Ecu("ECU-B", ino_path=self.ino)  # no board
        self.assertEqual(ready_ecus([c, b, a], [UNO, UNO2]), [a, c])
        self.assertEqual(ready_ecus([c, b, a], [UNO2]), [c])


class EcuJsonTests(unittest.TestCase):
    def test_round_trip_through_path_helpers(self):
        ecu = Ecu("ECU-B", ino_path="C:/w/arduino/ECU-B/ECU-B.ino", board=UNO.ref())
        data = ecu.to_json(lambda p: p.replace("C:/w/", ""))
        self.assertEqual(data["ino"], "arduino/ECU-B/ECU-B.ino")
        self.assertEqual(data["fqbn"], UNO_FQBN)
        back = Ecu.from_json(json.loads(json.dumps(data)), lambda p: "C:/w/" + p)
        self.assertEqual(back, ecu)

    def test_empty_ecu(self):
        data = Ecu("ECU-A").to_json(lambda p: p)
        self.assertEqual(
            data, {"name": "ECU-A", "ino": None, "fqbn": UNO_FQBN, "board": None}
        )
        self.assertEqual(Ecu.from_json(data, lambda p: p), Ecu("ECU-A"))


class FlashRuleTests(unittest.TestCase):
    """8.17 / 8.19: what Verify, Compile & Flash and Flash all may run on."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def ecu(self, name, board=None, sketch=True):
        ino = make_sketch(self.root, name) if sketch else None
        return Ecu(name, ino_path=ino, board=board)

    def test_build_key_per_sketch_and_board_type(self):
        ino = make_sketch(self.root, "Engine")
        key = build_key(ino, UNO_FQBN)
        self.assertEqual(key, build_key(ino, UNO_FQBN))
        self.assertEqual(len(key), 16)
        self.assertNotEqual(key, build_key(ino, "arduino:avr:mega"))
        self.assertNotEqual(key, build_key(make_sketch(self.root, "Gear"), UNO_FQBN))
        # Windows paths ignore case: one cache for one file
        self.assertEqual(key, build_key(ino.upper(), UNO_FQBN))
        self.assertEqual(platform_of(UNO_FQBN), "arduino:avr")

    def test_verify_needs_a_sketch_flash_also_the_board(self):
        ecu = self.ecu("ECU-A")
        self.assertIsNone(verify_problem(ecu))
        self.assertEqual(flash_problem(ecu, [UNO]), "No board assigned.")
        ecu.board = UNO.ref()
        self.assertIsNone(flash_problem(ecu, [UNO]))
        self.assertIn("not connected", flash_problem(ecu, []))
        self.assertEqual(verify_problem(Ecu("ECU-B")), "No sketch linked.")

    def test_flash_batch_a_to_z_with_reasons(self):
        ecus = [
            self.ecu("ECU-C", UNO2.ref()),
            self.ecu("ECU-A", UNO.ref()),
            self.ecu("ECU-B", BoardRef(serial="1234567890ABCDEF")),
            self.ecu("ECU-D", sketch=False),
        ]
        batch, skipped = flash_batch(ecus, [UNO, UNO2])
        self.assertEqual(
            [(e.name, b.port) for e, b in batch], [("ECU-A", "COM7"), ("ECU-C", "COM8")]
        )
        self.assertEqual(
            [(e.name, why) for e, why in skipped],
            [
                ("ECU-B", "Arduino SN …ABCDEF: not connected."),
                ("ECU-D", "No sketch linked."),
            ],
        )

    def test_flash_batch_skips_ecus_sharing_a_port_only_board(self):
        """Two clones used in one USB socket: which sketch is meant is unknown."""
        port_only = CLONE.ref()
        ecus = [
            self.ecu("ECU-A", port_only),
            self.ecu("ECU-B", port_only),
            self.ecu("ECU-C", UNO.ref()),
        ]
        batch, skipped = flash_batch(ecus, [CLONE, UNO])
        self.assertEqual([e.name for e, _ in batch], ["ECU-C"])
        self.assertEqual([e.name for e, _ in skipped], ["ECU-A", "ECU-B"])
        self.assertIn("COM9 is also the board of ECU-B", skipped[0][1])


class FakeCliTests(unittest.TestCase):
    """The stand-in must behave like the real arduino-cli where CANino depends on it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = os.path.join(self.tmp.name, "calls.jsonl")
        self.scenario = {"log": self.log}

    def tearDown(self):
        self.tmp.cleanup()

    def env(self):
        path = os.path.join(self.tmp.name, "scenario.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.scenario, f)
        return {**os.environ, "FAKE_ARDUINO_CLI": path}

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, FAKE_CLI, *args],
            capture_output=True,
            text=True,
            env=self.env(),
            timeout=30,
        )

    def test_sketch_new_like_the_real_one(self):
        target = os.path.join(self.tmp.name, "ECU-A")
        self.assertEqual(self.run_cli("sketch", "new", target).returncode, 0)
        main = os.path.join(target, "ECU-A.ino")
        with open(main, encoding="utf-8", newline="") as f:
            self.assertEqual(f.read(), CLEAN_SKETCH)
        self.assertIsNone(check_sketch(main))
        # An existing .ino is refused, and so is an invalid name
        self.assertEqual(self.run_cli("sketch", "new", target).returncode, 1)
        bad = os.path.join(self.tmp.name, "bad name")
        self.assertEqual(self.run_cli("sketch", "new", bad).returncode, 1)
        self.assertFalse(os.path.exists(bad))

    def test_board_list_and_calls_logged(self):
        self.scenario["board_list"] = {"detected_ports": [uno_entry("COM7")]}
        res = self.run_cli("board", "list", "--format", "json")
        self.assertEqual(parse_board_list(res.stdout), [UNO])
        with open(self.log, encoding="utf-8") as f:
            self.assertEqual(
                json.loads(f.readline()), ["board", "list", "--format", "json"]
            )

    def test_steps_exit_codes_and_output(self):
        self.scenario["steps"] = {"compile": {"code": 1, "out": "error: x\n"}}
        res = self.run_cli("compile", "--fqbn", UNO_FQBN, "sk")
        self.assertEqual((res.returncode, res.stdout), (1, "error: x\n"))
        self.assertEqual(self.run_cli("upload", "-p", "COM7", "sk").returncode, 0)

    def test_watch_stream_runs_until_killed(self):
        self.scenario["watch"] = [{"eventType": "add", **uno_entry("COM7")}]
        proc = subprocess.Popen(
            [sys.executable, FAKE_CLI, "board", "list", "--watch", "--format", "json"],
            stdout=subprocess.PIPE,
            text=True,
            env=self.env(),
        )
        try:
            parser, events = WatchParser(), []
            deadline = time.time() + 20
            while not events and time.time() < deadline:
                events += parser.feed(proc.stdout.readline())
            tracker = BoardTracker()
            tracker.apply(events)
            self.assertEqual(tracker.boards, [UNO])
            self.assertIsNone(proc.poll())  # still running
        finally:
            proc.kill()
            proc.wait(10)
            proc.stdout.close()


if __name__ == "__main__":
    unittest.main()
