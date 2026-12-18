"""1.8.0 / sub-tasks 3-4 — TODO 8.14, 8.15, 8.16, 8.20: the VAGILETTA window.

ECUs as boxes (Add / Remove, A to Z, at most 26), Link INO / New INO / Open in
the Arduino IDE, the IDE lookup; the connected boards (live list, per-ECU
combo, kept while unplugged, found again on another port). No Arduino, no
real arduino-cli, no IDE started: the file dialogs and the IDE launch are
patched, arduino-cli is tests/fake_arduino_cli.py (the harness). Earlier
VAGILETTA tests (TODO 8.3-8.9) covered the 2x4 node dialog this window
replaces; the flash tests come back with the flash job (TODO 8.17).

Run from the repo root:  python -m unittest discover -s tests -v
"""

import ctypes
import json
import os
import tempfile
import time
import unittest

import qt_harness as h  # noqa: F401  (must come before src imports)

from PySide6.QtCore import QCoreApplication, QProcess, Qt  # noqa: E402
from PySide6.QtWidgets import QFileDialog, QMessageBox  # noqa: E402

import src.arduino_cli as cli  # noqa: E402
import src.can_interface as ci  # noqa: E402
import src.gui as gui  # noqa: E402
import src.vagiletta_programmer_class as vag  # noqa: E402
from src.vagiletta_model import (  # noqa: E402
    CLEAN_SKETCH,
    ECU_NAMES,
    BoardRef,
    Ecu,
    board_from_entry,
)
from test_vagiletta_model import (  # noqa: E402
    UNO2_SN,
    UNO_SN,
    clone_entry,
    mega_entry,
    uno_entry,
)

UNO_REF = BoardRef(port="COM7", serial="85736323838351F0B1C1", name="Arduino UNO")


def add(entry):
    return {"eventType": "add", **entry}


def remove(port):
    """As arduino-cli 1.3.0 printed it on the bench (2026-12-18): no serial number,
    the port only - the tracker drops the board by port."""
    return {
        "eventType": "remove",
        "port": {"address": port, "protocol": "serial", "properties": {}},
    }


def pump_until(condition, timeout=20.0):
    """Run the event loop (QProcess output, timers) until `condition()`."""
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    return condition()


def pid_alive(pid) -> bool:
    k32 = ctypes.WinDLL("kernel32")
    k32.OpenProcess.restype = ctypes.c_void_p
    handle = k32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    code = ctypes.c_ulong()
    try:
        k32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
    finally:
        k32.CloseHandle(ctypes.c_void_p(handle))
    return code.value == 259  # STILL_ACTIVE


UNO = board_from_entry(uno_entry("COM7"))
UNO2 = board_from_entry(uno_entry("COM8", UNO2_SN))


def make_sketch(root, folder, filename=None):
    os.makedirs(os.path.join(root, folder), exist_ok=True)
    path = os.path.join(root, folder, filename or folder + ".ino")
    with open(path, "w", encoding="utf-8") as f:
        f.write(CLEAN_SKETCH)
    return path


class ArduinoCliTests(unittest.TestCase):
    def test_core_installed(self):
        """8.6: arduino:avr counts only with an installed version."""
        installed = {"platforms": [{"id": "arduino:avr", "installed_version": "1.8.8"}]}
        indexed_only = {"platforms": [{"id": "arduino:avr", "latest_version": "1.8.8"}]}
        self.assertTrue(cli.core_installed(json.dumps(installed)))
        self.assertFalse(cli.core_installed(json.dumps(indexed_only)))
        self.assertFalse(cli.core_installed(json.dumps({"platforms": []})))
        self.assertFalse(cli.core_installed("{}"))

    def test_build_dir_outside_the_cwd(self):
        """8.8: builds go to %LOCALAPPDATA%\\CANinoApp, not ./arduino_build in OneDrive."""
        mine = os.environ.pop(cli.BUILD_DIR_ENV)
        try:
            self.assertTrue(cli.build_dir().startswith(os.environ["LOCALAPPDATA"]))
        finally:
            os.environ[cli.BUILD_DIR_ENV] = mine
        self.assertTrue(cli.build_dir().startswith(h.WORKDIR))  # the tests' own

    def test_cli_path_is_absolute(self):
        """8.1: CreateProcess rejects a relative tools/arduino-cli.exe."""
        self.assertTrue(os.path.isabs(cli.ARDUINO_CLI))
        prefix, cli.CLI_PREFIX = cli.CLI_PREFIX, None
        try:
            self.assertEqual(cli.cli_command("version"), [cli.ARDUINO_CLI, "version"])
        finally:
            cli.CLI_PREFIX = prefix

    def test_tests_never_run_the_real_arduino_cli(self):
        """The window starts a board watch: in the suite it is the fake one."""
        self.assertEqual(cli.cli_command("version")[1], h.FAKE_CLI)

    def test_ide_lookup_prefers_the_users_choice_then_ide_2(self):
        env = {
            "ProgramFiles": r"C:\PF",
            "ProgramFiles(x86)": r"C:\PF86",
            "LOCALAPPDATA": r"C:\LA",
        }
        ide2 = os.path.join(r"C:\PF", "Arduino IDE", "Arduino IDE.exe")
        ide2_user = os.path.join(r"C:\LA", "Programs", "Arduino IDE", "Arduino IDE.exe")
        ide1 = os.path.join(r"C:\PF86", "Arduino", "arduino.exe")

        def find(present, saved=None):
            return cli.find_arduino_ide(saved, env, exists=lambda p: p in present)

        # The bench PC: 2.3.10 and 1.8.19 both installed -> IDE 2
        self.assertEqual(find({ide2, ide1}), ide2)
        self.assertEqual(find({ide2_user, ide1}), ide2_user)
        self.assertEqual(find({ide1}), ide1)
        self.assertIsNone(find(set()))
        self.assertEqual(
            find({ide2, r"C:\my\ide.exe"}, r"C:\my\ide.exe"), r"C:\my\ide.exe"
        )
        self.assertEqual(find({ide2}, r"C:\gone\ide.exe"), ide2)  # stale choice

    def test_open_in_ide_starts_the_ide_with_the_sketch(self):
        started = []
        orig = cli.launch_detached
        cli.launch_detached = lambda prog, args: started.append((prog, args)) or True
        try:
            ok, used = cli.open_in_ide(r"C:\s\A\A.ino", ide=r"C:\ide.exe")
        finally:
            cli.launch_detached = orig
        self.assertEqual((ok, used), (True, r"C:\ide.exe"))
        self.assertEqual(started, [(r"C:\ide.exe", [r"C:\s\A\A.ino"])])

    def test_no_ide_falls_back_to_the_file_association(self):
        opened = []
        orig_find, orig_start = cli.find_arduino_ide, os.startfile
        cli.find_arduino_ide = lambda *a, **k: None
        os.startfile = opened.append
        try:
            ok, used = cli.open_in_ide(r"C:\s\A\A.ino")
        finally:
            cli.find_arduino_ide, os.startfile = orig_find, orig_start
        self.assertTrue(ok)
        self.assertEqual(opened, [r"C:\s\A\A.ino"])
        self.assertIn("association", used)

    def test_tests_never_touch_the_users_settings(self):
        """The suite filled the real Recent workspaces list before (2026-12-17)."""
        from src.utils import app_settings

        where = os.path.normcase(os.path.normpath(app_settings().fileName()))
        self.assertTrue(where.startswith(os.path.normcase(h.WORKDIR)), where)

    def test_ide_choice_is_a_machine_setting(self):
        cli.save_ide(r"C:\x\Arduino IDE.exe")
        try:
            self.assertEqual(cli.saved_ide(), r"C:\x\Arduino IDE.exe")
        finally:
            cli.save_ide(None)
        self.assertIsNone(cli.saved_ide())


class Base(unittest.TestCase):
    scenario = None  # a fake arduino-cli scenario for the window's watch

    def setUp(self):
        h.DIALOGS.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        if self.scenario is not None:
            self.use_scenario(self.scenario)
        self._orig_scan = ci.CANInterface.get_available_channels
        ci.CANInterface.get_available_channels = staticmethod(lambda: [])
        self.mw = gui.MainWindow()
        self.launched = []
        self._orig_launch = cli.launch_detached
        cli.launch_detached = lambda prog, args: self.launched.append(args) or True
        self._orig_find = cli.find_arduino_ide
        cli.find_arduino_ide = lambda *a, **k: r"C:\IDE\Arduino IDE.exe"
        self.patched = []
        self.mw.open_vagiletta_window()
        self.win = self.mw.vagiletta_window

    def tearDown(self):
        for owner, name, value in reversed(self.patched):
            setattr(owner, name, value)
        cli.launch_detached = self._orig_launch
        cli.find_arduino_ide = self._orig_find
        ci.CANInterface.get_available_channels = self._orig_scan
        if self.mw.vagiletta_window is not None:
            h.dispose(self.mw.vagiletta_window)
        h.dispose(self.mw)
        os.environ.pop("FAKE_ARDUINO_CLI", None)
        self.tmp.cleanup()

    def use_scenario(self, scenario):
        """Script the fake arduino-cli; every call is logged to self.cli_log."""
        self.cli_log = os.path.join(self.dir, "cli_log.jsonl")
        path = os.path.join(self.dir, "scenario.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"log": self.cli_log, **scenario}, f)
        os.environ["FAKE_ARDUINO_CLI"] = path

    def cli_calls(self):
        if not os.path.exists(self.cli_log):
            return []
        with open(self.cli_log, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def reopen(self):
        """A new window (a new watch), e.g. after use_scenario."""
        h.dispose(self.win)
        QCoreApplication.processEvents()
        self.mw.open_vagiletta_window()
        self.win = self.mw.vagiletta_window

    def patch(self, owner, name, value):
        self.patched.append((owner, name, getattr(owner, name)))
        setattr(owner, name, staticmethod(value) if isinstance(owner, type) else value)

    def pick_open(self, path):
        self.patch(QFileDialog, "getOpenFileName", lambda *a, **k: (path, ""))

    def pick_save(self, path):
        self.patch(QFileDialog, "getSaveFileName", lambda *a, **k: (path, ""))

    def answer(self, button):
        self.patch(QMessageBox, "question", lambda *a, **k: button)

    def names(self):
        return [ecu.name for ecu in self.mw.ecus]

    def box(self, name):
        return self.win.boxes[name]


class WindowTests(Base):
    def test_opens_empty_on_a_clean_workspace(self):
        self.assertEqual(self.win.boxes, {})
        self.assertTrue(self.win.lbl_empty.isVisibleTo(self.win))
        self.assertEqual(self.win.lbl_count.text(), "0 / 26")
        self.assertFalse(self.win.isModal())

    def test_one_window_raised_again(self):
        self.mw.open_vagiletta_window()
        self.assertIs(self.mw.vagiletta_window, self.win)

    def test_add_names_a_to_z_and_stops_at_26(self):
        self.win.add_ecu()
        self.assertEqual(self.names(), ["ECU-A"])
        self.assertTrue(self.mw._dirty)
        self.assertFalse(self.win.lbl_empty.isVisibleTo(self.win))
        for _ in range(30):
            self.win.add_ecu()
        self.assertEqual(self.names(), list(ECU_NAMES))
        self.assertEqual(self.win.lbl_count.text(), "26 / 26")
        self.assertFalse(self.win.btn_add.isEnabled())
        self.assertIn("ECU-Z", self.win.btn_add.toolTip())

    def test_boxes_four_per_row_in_order(self):
        for _ in range(6):
            self.win.add_ecu()
        positions = {
            name: self.win.grid.getItemPosition(self.win.grid.indexOf(box))[:2]
            for name, box in self.win.boxes.items()
        }
        self.assertEqual(positions["ECU-A"], (0, 0))
        self.assertEqual(positions["ECU-D"], (0, 3))
        self.assertEqual(positions["ECU-E"], (1, 0))

    def test_remove_frees_the_letter(self):
        for _ in range(3):
            self.win.add_ecu()
        box_b = self.box("ECU-B")
        self.win.remove_ecu("ECU-B")  # empty: no question
        self.assertTrue(box_b.isHidden())  # gone from view before deleteLater runs
        self.assertEqual(self.names(), ["ECU-A", "ECU-C"])
        self.assertEqual(h.DIALOGS, [])
        self.win.add_ecu()
        self.assertEqual(self.names(), ["ECU-A", "ECU-B", "ECU-C"])
        pos = self.win.grid.getItemPosition(self.win.grid.indexOf(self.box("ECU-B")))
        self.assertEqual(pos[:2], (0, 1))  # back in its place

    def test_remove_asks_when_something_is_linked(self):
        self.mw.set_ecus([Ecu("ECU-A", board=UNO_REF)])
        self.answer(QMessageBox.StandardButton.No)
        self.win.remove_ecu("ECU-A")
        self.assertEqual(self.names(), ["ECU-A"])
        self.answer(QMessageBox.StandardButton.Yes)
        self.win.remove_ecu("ECU-A")
        self.assertEqual(self.names(), [])

    def test_follows_load_and_new_workspace(self):
        ino = make_sketch(self.dir, "ECU-A")
        self.mw.set_ecus([Ecu("ECU-A", ino_path=ino), Ecu("ECU-C")])
        path = os.path.join(self.dir, "ws.json")
        self.mw._save_config_to_file(path)
        self.mw.new_workspace()
        self.assertEqual(self.win.boxes, {})
        self.mw.load_config(path=path)
        self.assertEqual(sorted(self.win.boxes), ["ECU-A", "ECU-C"])
        self.assertEqual(self.box("ECU-A").lbl_sketch.text(), "ECU-A.ino")

    def test_closing_keeps_the_ecus(self):
        self.win.add_ecu()
        h.dispose(self.win)
        QCoreApplication.processEvents()
        self.assertIsNone(self.mw.vagiletta_window)
        self.assertEqual(self.names(), ["ECU-A"])
        self.mw.open_vagiletta_window()
        self.win = self.mw.vagiletta_window
        self.assertEqual(list(self.win.boxes), ["ECU-A"])

    def test_main_window_close_closes_it(self):
        self.mw.close()
        QCoreApplication.processEvents()
        self.assertIsNone(self.mw.vagiletta_window)

    def test_saved_with_the_window_closed(self):
        self.win.add_ecu()
        h.dispose(self.win)
        path = os.path.join(self.dir, "ws.json")
        self.mw._save_config_to_file(path)
        with open(path, encoding="utf-8") as f:
            ecus = json.load(f)["vagiletta"]["ecus"]
        self.assertEqual([e["name"] for e in ecus], ["ECU-A"])


class SketchTests(Base):
    def setUp(self):
        super().setUp()
        self.win.add_ecu()
        self.mw._mark_clean()

    def test_link_a_good_sketch(self):
        ino = make_sketch(self.dir, "Engine")
        self.pick_open(ino)
        self.win.link_ino("ECU-A")
        self.assertEqual(self.mw.ecus[0].ino_path, ino)
        self.assertTrue(self.mw._dirty)
        box = self.box("ECU-A")
        self.assertEqual(box.lbl_sketch.text(), "Engine.ino")
        self.assertEqual(box.lbl_sketch.toolTip(), ino)
        self.assertTrue(box.btn_open.isEnabled())
        self.assertIn("No board assigned", box.lbl_state.text())

    def test_link_refuses_a_misnamed_sketch(self):
        self.pick_open(make_sketch(self.dir, "folder", "other.ino"))
        self.win.link_ino("ECU-A")
        self.assertIsNone(self.mw.ecus[0].ino_path)
        kind, _, text = h.DIALOGS[-1]
        self.assertEqual(kind, "warning")
        self.assertIn("rename the folder 'folder' to 'other'", text)
        self.assertFalse(self.mw._dirty)

    def test_link_cancelled(self):
        self.pick_open("")
        self.win.link_ino("ECU-A")
        self.assertIsNone(self.mw.ecus[0].ino_path)

    def test_new_ino_creates_links_and_opens(self):
        self.pick_save(os.path.join(self.dir, "ECU-A"))
        self.win.new_ino("ECU-A")
        target = os.path.join(self.dir, "ECU-A", "ECU-A.ino")
        with open(target, encoding="utf-8", newline="") as f:
            self.assertEqual(f.read(), CLEAN_SKETCH)  # what arduino-cli writes
        self.assertEqual(self.mw.ecus[0].ino_path, target)
        self.assertEqual(self.launched, [[target]])
        self.assertTrue(self.mw._dirty)

    def test_new_ino_with_another_name(self):
        self.pick_save(os.path.join(self.dir, "Gearbox_v2.ino"))
        self.win.new_ino("ECU-A")
        target = os.path.join(self.dir, "Gearbox_v2", "Gearbox_v2.ino")
        self.assertTrue(os.path.isfile(target))
        self.assertEqual(self.mw.ecus[0].ino_path, target)

    def test_new_ino_on_an_existing_sketch_offers_to_link_it(self):
        existing = make_sketch(self.dir, "ECU-A")
        with open(existing, "a", encoding="utf-8") as f:
            f.write("// mine\n")
        # The save dialog walks into the folder: the main file comes back
        self.pick_save(existing)
        self.answer(QMessageBox.StandardButton.No)
        self.win.new_ino("ECU-A")
        self.assertIsNone(self.mw.ecus[0].ino_path)
        self.answer(QMessageBox.StandardButton.Yes)
        self.win.new_ino("ECU-A")
        self.assertEqual(self.mw.ecus[0].ino_path, existing)
        with open(existing, encoding="utf-8") as f:
            self.assertIn("// mine", f.read())  # never overwritten

    def test_new_ino_refuses_a_bad_name(self):
        self.pick_save(os.path.join(self.dir, "my sketch"))
        self.win.new_ino("ECU-A")
        self.assertIsNone(self.mw.ecus[0].ino_path)
        self.assertIn("not a valid sketch name", h.DIALOGS[-1][2])
        self.assertFalse(os.path.exists(os.path.join(self.dir, "my sketch")))

    def test_open_and_unlink(self):
        ino = make_sketch(self.dir, "ECU-A")
        self.mw.set_ecus([Ecu("ECU-A", ino_path=ino)])
        self.win.open_ino("ECU-A")
        self.assertEqual(self.launched, [[ino]])
        self.win.unlink_ino("ECU-A")
        self.assertIsNone(self.mw.ecus[0].ino_path)
        self.assertEqual(self.box("ECU-A").lbl_sketch.text(), "(no sketch)")
        self.assertFalse(self.box("ECU-A").btn_open.isEnabled())

    def test_missing_sketch_shown_red_and_not_opened(self):
        gone = os.path.join(self.dir, "Gone", "Gone.ino")
        self.mw.set_ecus([Ecu("ECU-A", ino_path=gone)])
        box = self.box("ECU-A")
        self.assertIn(vag.BAD_COLOUR, box.lbl_sketch.styleSheet())
        # Short in the box (a path cannot wrap), all of it in the tooltip
        self.assertEqual(box.lbl_state.text(), "Sketch not found.")
        self.assertIn(gone, box.lbl_state.toolTip())
        self.assertFalse(box.btn_open.isEnabled())
        self.win.open_ino("ECU-A")
        self.assertEqual(self.launched, [])

    def test_context_menu(self):
        menu = self.box("ECU-A").menu()
        texts = [a.text() for a in menu.actions() if a.text()]
        self.assertEqual(
            texts,
            [
                "Link INO...",
                "New INO...",
                "Open in Arduino IDE",
                "Unlink sketch",
                "Remove ECU-A",
            ],
        )
        enabled = {a.text(): a.isEnabled() for a in menu.actions()}
        self.assertFalse(enabled["Unlink sketch"])
        self.assertFalse(enabled["Open in Arduino IDE"])
        menu.deleteLater()

    def test_dialogs_start_where_the_last_sketch_went(self):
        self.pick_save(os.path.join(self.dir, "ECU-A"))
        self.win.new_ino("ECU-A")
        self.assertEqual(self.win.start_dir(), self.dir)


class BoardTests(Base):
    """8.16: the list and the combos, fed with watch events directly."""

    def setUp(self):
        super().setUp()
        self.win.add_ecu()
        self.win.add_ecu()
        self.mw._mark_clean()

    def feed(self, *events):
        self.win.watcher._apply(list(events))

    def items(self, name):
        return [(text, enabled) for text, _, enabled, _ in self.box(name).board_items()]

    def pick(self, name, text):
        combo = self.box(name).cb_board
        index = combo.findText(text)
        self.assertGreaterEqual(index, 0, text)
        combo.setCurrentIndex(index)
        combo.activated.emit(index)  # what a user's click emits

    def rows(self):
        table = self.win.tbl_boards
        return [
            tuple(table.item(r, c).text() for c in range(table.columnCount()))
            for r in range(table.rowCount())
        ]

    def test_list_and_combos_follow_the_watch(self):
        self.feed(add(uno_entry("COM7")), add(uno_entry("COM8", UNO2_SN)))
        self.feed(add(clone_entry("COM9")))
        self.assertEqual(
            self.rows(),
            [
                ("COM7", "Arduino UNO", "…F0B1C1", "-"),
                ("COM8", "Arduino UNO", "…80E1D0", "-"),
            ],
        )
        self.assertEqual(
            self.win.lbl_boards.text(),
            "2 boards connected. 1 other serial port hidden (Show unidentified).",
        )
        self.assertEqual(
            self.items("ECU-A"),
            [
                ("No board", True),
                ("COM7 - SN …F0B1C1", True),
                ("COM8 - SN …80E1D0", True),
            ],
        )
        self.feed(remove("COM8"))
        self.assertEqual([r[0] for r in self.rows()], ["COM7"])
        self.assertEqual(len(self.items("ECU-B")), 2)

    def test_pick_assigns_one_board_to_one_ecu(self):
        self.feed(add(uno_entry("COM7")), add(uno_entry("COM8", UNO2_SN)))
        self.pick("ECU-A", "COM7 - SN …F0B1C1")
        self.assertEqual(self.mw.ecus[0].board, UNO.ref())
        self.assertEqual(self.mw.ecus[0].board.serial, UNO_SN)
        self.assertTrue(self.mw._dirty)
        self.assertEqual(self.rows()[0][3], "ECU-A")
        self.assertEqual(
            self.box("ECU-A").img.toolTip(), f"Board connected: {UNO.label()}"
        )
        # ECU-B sees it, taken
        self.assertIn(("COM7 - SN …F0B1C1 (ECU-A)", False), self.items("ECU-B"))
        self.win.pick_board("ECU-B", UNO)  # even past the combo: refused
        self.assertIsNone(self.mw.ecus[1].board)
        self.pick("ECU-B", "COM8 - SN …80E1D0")
        self.assertEqual(self.mw.ecus[1].board.serial, UNO2_SN)
        self.pick("ECU-A", "No board")
        self.assertIsNone(self.mw.ecus[0].board)
        self.assertEqual(self.rows()[0][3], "-")

    def test_ready_when_sketch_and_board(self):
        ino = make_sketch(self.dir, "Engine")
        self.mw.set_ecus([Ecu("ECU-A", ino_path=ino, board=UNO.ref())])
        self.assertEqual(
            self.box("ECU-A").lbl_state.text(), f"{UNO.ref().label()}: not connected."
        )
        self.feed(add(uno_entry("COM7")))
        self.assertEqual(self.box("ECU-A").lbl_state.text(), "Ready: COM7.")

    def test_unplugged_board_stays_assigned(self):
        self.feed(add(uno_entry("COM7")))
        self.pick("ECU-A", "COM7 - SN …F0B1C1")
        self.mw._mark_clean()
        self.feed(remove("COM7"))
        self.assertEqual(self.mw.ecus[0].board, UNO.ref())
        self.assertFalse(self.mw._dirty)
        box = self.box("ECU-A")
        self.assertEqual(box.cb_board.currentText(), "SN …F0B1C1 (not connected)")
        self.assertEqual(box.img.toolTip(), "No board connected.")
        self.assertEqual(self.win.lbl_boards.text(), "No Arduino connected.")
        # Picking the not-connected entry again changes nothing
        self.pick("ECU-A", "SN …F0B1C1 (not connected)")
        self.assertFalse(self.mw._dirty)

    def test_found_again_on_another_port(self):
        self.feed(add(uno_entry("COM7")))
        self.pick("ECU-A", "COM7 - SN …F0B1C1")
        self.mw._mark_clean()
        self.feed(remove("COM7"))
        self.feed(add(uno_entry("COM12")))
        self.assertEqual(self.mw.ecus[0].board.port, "COM12")  # followed
        self.assertEqual(self.mw.ecus[0].board.serial, UNO_SN)
        self.assertFalse(self.mw._dirty)  # not the user's edit
        self.assertEqual(self.box("ECU-A").cb_board.currentText(), "COM12 - SN …F0B1C1")

    def test_restored_from_the_workspace(self):
        self.mw.set_ecus([Ecu("ECU-A", board=UNO.ref())])
        path = os.path.join(self.dir, "ws.json")
        self.mw._save_config_to_file(path)
        self.mw.new_workspace()
        self.mw.load_config(path=path)
        self.assertEqual(
            self.box("ECU-A").cb_board.currentText(),
            "SN …F0B1C1 (not connected)",
        )
        self.feed(add(uno_entry("COM3")))
        self.assertEqual(self.box("ECU-A").cb_board.currentText(), "COM3 - SN …F0B1C1")

    def test_unidentified_boards_on_request_by_port_only(self):
        self.feed(add(clone_entry("COM9")))
        self.assertEqual(self.rows(), [])
        self.win.chk_unidentified.setChecked(True)
        self.assertEqual(self.rows(), [("COM9", "unidentified", "-", "-")])
        _, _, enabled, tip = self.box("ECU-A").board_items()[1]
        self.assertTrue(enabled)
        self.assertIn("finds it on COM9 only", tip)
        self.pick("ECU-A", "COM9 - unidentified")
        ref = self.mw.ecus[0].board
        self.assertEqual((ref.port, ref.serial), ("COM9", None))
        self.assertEqual(ref.label(), "COM9 (port only)")
        self.assertEqual(self.box("ECU-A").lbl_state.text(), "No sketch linked.")
        # Hidden again, the ECU still shows its own board
        self.win.chk_unidentified.setChecked(False)
        self.assertEqual(
            self.box("ECU-A").cb_board.currentText(), "COM9 - unidentified"
        )

    def test_show_unidentified_is_remembered(self):
        self.win.chk_unidentified.setChecked(True)
        self.reopen()
        self.assertTrue(self.win.chk_unidentified.isChecked())
        self.win.chk_unidentified.setChecked(False)

    def test_other_board_types_are_not_pickable(self):
        self.feed(add(mega_entry("COM10")))
        self.assertIn(
            ("COM10 - SN …51A0C1 (not an Uno)", False),
            self.items("ECU-A"),
        )

    def test_status_before_and_after_the_first_ports(self):
        self.assertEqual(self.win.lbl_boards.text(), "Looking for boards...")
        self.win._settle()
        self.assertEqual(self.win.lbl_boards.text(), "No Arduino connected.")
        self.feed(add(uno_entry("COM7")))
        self.assertEqual(self.win.lbl_boards.text(), "1 board connected.")


class LiveWatchTests(Base):
    """8.16 end to end: the window's watch is a real process (the fake CLI)."""

    scenario = {"watch": [add(uno_entry("COM7"))]}

    def test_watch_process_fills_the_list(self):
        self.assertTrue(pump_until(lambda: self.win.boards == [UNO]))
        self.assertEqual(self.win.tbl_boards.item(0, 0).text(), "COM7")
        calls = self.cli_calls()
        self.assertIn(["board", "list", "--watch", "--format", "json"], calls)

    def test_closing_the_window_kills_the_watch(self):
        proc = self.win.watcher._watch
        self.assertTrue(
            pump_until(lambda: proc.state() == QProcess.ProcessState.Running)
        )
        pid = proc.processId()
        self.assertTrue(pid_alive(pid))
        h.dispose(self.win)
        self.assertFalse(pid_alive(pid))

    def test_refresh_scans(self):
        self.use_scenario(
            {"watch": [], "board_list": {"detected_ports": [uno_entry("COM5")]}}
        )
        self.reopen()
        self.win.refresh_boards()
        self.assertEqual(self.win.lbl_boards.text(), "Looking for boards...")
        self.assertTrue(pump_until(lambda: not self.win.watcher.scanning))
        self.assertEqual([b.port for b in self.win.boards], ["COM5"])
        self.assertIn(["board", "list", "--format", "json"], self.cli_calls())

    def test_scan_failure_is_shown(self):
        self.use_scenario({"watch": [], "board_list_error": "boom"})
        self.reopen()
        self.win.refresh_boards()
        self.assertTrue(pump_until(lambda: not self.win.watcher.scanning))
        self.assertIn("boom", self.win.lbl_boards.toolTip())

    def test_watch_restarts_once_then_stops(self):
        self.patch(cli.BoardWatcher, "RESTART_MS", 50)
        self.use_scenario({"watch": [add(uno_entry("COM7"))], "watch_exit": True})
        failed = []
        self.reopen()
        self.win.watcher.failed.connect(failed.append)
        self.assertTrue(pump_until(lambda: self.win.watcher.error is not None))
        watches = [c for c in self.cli_calls() if "--watch" in c]
        self.assertEqual(len(watches), 2)  # the first run and one restart
        self.assertIn(["board", "list", "--format", "json"], self.cli_calls())
        self.assertEqual(failed, [self.win.watcher.error])
        self.assertIn("exit code 0", self.win.watcher.error)
        self.assertEqual(
            self.win.lbl_boards.text(), "Live list stopped. Press Refresh to try again."
        )
        # Refresh starts it again
        self.win.refresh_boards()
        self.assertIsNone(self.win.watcher.error)
        self.assertTrue(self.win.watcher.running)

    def test_missing_arduino_cli(self):
        self.patch(cli, "CLI_PREFIX", [os.path.join(self.dir, "no-such-cli.exe")])
        self.reopen()
        self.assertIn("Cannot start arduino-cli", self.win.watcher.error or "")
        self.assertFalse(self.win.watcher.running)
        self.assertEqual(
            self.win.lbl_boards.text(), "Live list stopped. Press Refresh to try again."
        )


class ProcessJobTests(unittest.TestCase):
    def test_closing_the_job_kills_the_run(self):
        """What Cancel (8.17) and a crash rely on: arduino-cli ignores its parent's end."""
        os.environ.pop("FAKE_ARDUINO_CLI", None)
        proc = QProcess()
        job = cli.start_process(proc, ("board", "list", "--watch", "--format", "json"))
        try:
            self.assertTrue(proc.waitForStarted(10000))
            self.assertTrue(job.handle)
            pid = proc.processId()
            self.assertTrue(pid_alive(pid))
            job.close()
            self.assertTrue(proc.waitForFinished(10000))
            self.assertFalse(pid_alive(pid))
        finally:
            cli.stop_process(proc, job)


class FlashTests(Base):
    """8.17 / 8.19 end to end: FlashJob runs the fake arduino-cli process."""

    scenario = {"watch": []}

    def setUp(self):
        super().setUp()
        self.sketches = {}

    def with_scenario(self, **scenario):
        self.use_scenario({"watch": [], **scenario})

    def ecu(self, name, board=None):
        ino = self.sketches.setdefault(name, make_sketch(self.dir, name))
        return Ecu(name, ino_path=ino, board=board.ref() if board else None)

    def setup_ecus(self, *ecus, boards=()):
        self.mw.set_ecus(list(ecus))
        self.win.watcher._apply([add(e) for e in boards])
        self.mw._mark_clean()

    def run_job(self, action, *names):
        if names:
            self.win.set_target(names[0])
        action()
        self.assertTrue(pump_until(lambda: not self.win.busy, 60), "job still running")

    def result(self, name):
        return self.win.results[name]

    def calls(self, verb=None):
        """The job's arduino-cli calls (not the window's board watch)."""
        return [
            c
            for c in self.cli_calls()
            if c[0] != "board" and (verb is None or c[0] == verb)
        ]

    def build_path(self, name):
        from src.vagiletta_model import build_key

        return os.path.join(
            cli.build_dir(), build_key(self.sketches[name], "arduino:avr:uno")
        )

    def output(self):
        return self.win.txt_output.toPlainText()

    def test_verify_compiles_into_the_ecus_build_cache(self):
        self.setup_ecus(self.ecu("ECU-A"))
        self.run_job(self.win.verify, "ECU-A")
        sketch_dir = os.path.dirname(self.sketches["ECU-A"])
        self.assertEqual(
            self.calls(),
            [
                ["core", "list", "--format", "json"],
                [
                    "compile",
                    "--fqbn",
                    "arduino:avr:uno",
                    "--build-path",
                    self.build_path("ECU-A"),
                    sketch_dir,
                ],
            ],
        )
        result = self.result("ECU-A")
        self.assertTrue(result.ok)
        self.assertEqual(result.short, "Compiled.")
        self.assertTrue(self.box("ECU-A").lbl_result.text().endswith("Compiled."))
        self.assertIn("> arduino-cli compile", self.output())
        self.assertIn("compile ok", self.output())
        self.assertFalse(self.win.btn_output.isChecked())  # nothing to look at
        self.assertTrue(self.win.btn_verify.isEnabled())
        self.assertFalse(self.win.progress.isVisibleTo(self.win))

    def test_flash_uploads_what_it_built(self):
        self.setup_ecus(self.ecu("ECU-A", UNO), boards=[uno_entry("COM7")])
        self.run_job(self.win.flash, "ECU-A")
        self.assertEqual(
            self.calls("upload"),
            [
                [
                    "upload",
                    "-p",
                    "COM7",
                    "--fqbn",
                    "arduino:avr:uno",
                    "--input-dir",
                    self.build_path("ECU-A"),
                    os.path.dirname(self.sketches["ECU-A"]),
                ]
            ],
        )
        self.assertEqual(self.result("ECU-A").short, "Flashed to COM7.")
        self.assertFalse(self.mw._dirty)  # a flash is no workspace edit

    def test_compile_error_opens_the_output(self):
        self.with_scenario(
            steps={
                "compile": {
                    "code": 1,
                    "out": "In file included from ...\n" * 60
                    + "ECU-A.ino:3:1: error: 'x' was not declared\n",
                }
            }
        )
        self.setup_ecus(self.ecu("ECU-A", UNO), boards=[uno_entry("COM7")])
        self.run_job(self.win.flash, "ECU-A")
        self.assertEqual(self.calls("upload"), [])
        result = self.result("ECU-A")
        self.assertFalse(result.ok)
        self.assertEqual(result.short, "Compile failed.")
        self.assertTrue(self.win.btn_output.isChecked())
        self.assertIn("error: 'x' was not declared", self.output())
        # Opened on the failure: scrolled to the end, where the reason is
        for _ in range(3):
            QCoreApplication.processEvents()
        bar = self.win.txt_output.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.assertEqual(bar.value(), bar.maximum())
        self.assertIn(vag.BAD_COLOUR, self.box("ECU-A").lbl_result.styleSheet())

    def test_upload_error_names_the_serial_monitor(self):
        self.with_scenario(steps={"upload": {"code": 1, "out": "cannot open port\n"}})
        self.setup_ecus(self.ecu("ECU-A", UNO), boards=[uno_entry("COM7")])
        self.run_job(self.win.flash, "ECU-A")
        result = self.result("ECU-A")
        self.assertEqual(result.short, "Upload to COM7 failed.")
        self.assertIn("Serial Monitor", result.message)

    def test_missing_core_is_installed_first(self):
        self.with_scenario(core_installed=False)
        self.setup_ecus(self.ecu("ECU-A"))
        self.run_job(self.win.verify, "ECU-A")
        self.assertEqual(
            [c[:2] for c in self.calls()],
            [
                ["core", "list"],
                ["core", "update-index"],
                ["core", "install"],
                ["compile", "--fqbn"],
            ],
        )
        self.assertEqual(self.calls("core")[2], ["core", "install", "arduino:avr"])

    def test_board_unplugged_during_the_build_is_not_flashed(self):
        self.with_scenario(steps={"compile": {"sleep": 1.5}})
        self.setup_ecus(self.ecu("ECU-A", UNO), boards=[uno_entry("COM7")])
        self.win.set_target("ECU-A")
        self.win.flash()
        self.assertTrue(pump_until(lambda: self.win.job_step == "Compiling"))
        self.win.watcher._apply([remove("COM7")])
        self.assertTrue(pump_until(lambda: not self.win.busy))
        self.assertEqual(self.calls("upload"), [])
        result = self.result("ECU-A")
        self.assertEqual(result.short, "Not flashed: board gone.")
        self.assertIn("not connected", result.message)

    def test_board_moved_during_the_build_is_flashed_on_its_new_port(self):
        self.with_scenario(steps={"compile": {"sleep": 1.5}})
        self.setup_ecus(self.ecu("ECU-A", UNO), boards=[uno_entry("COM7")])
        self.win.set_target("ECU-A")
        self.win.flash()
        self.assertTrue(pump_until(lambda: self.win.job_step == "Compiling"))
        self.win.watcher._apply([remove("COM7"), add(uno_entry("COM12"))])
        self.assertTrue(pump_until(lambda: not self.win.busy))
        self.assertEqual([c[2] for c in self.calls("upload")], ["COM12"])

    def wait_for_step(self, prefix):
        self.assertTrue(
            pump_until(
                lambda: self.win.job_step.startswith(prefix)
                and self.win.job._proc is not None
                and self.win.job._proc.state() == QProcess.ProcessState.Running
            )
        )
        return self.win.job._proc.processId()

    def test_cancel_kills_the_build(self):
        self.with_scenario(steps={"compile": {"sleep": 60}})
        self.setup_ecus(self.ecu("ECU-A", UNO), boards=[uno_entry("COM7")])
        self.win.set_target("ECU-A")
        self.win.flash()
        pid = self.wait_for_step("Compiling")
        started = time.monotonic()
        self.win.cancel_job()
        self.assertLess(time.monotonic() - started, 5)
        self.assertFalse(self.win.busy)
        self.assertFalse(pid_alive(pid))
        result = self.result("ECU-A")
        self.assertTrue(result.cancelled)
        self.assertEqual(result.short, "Cancelled.")
        self.assertIn(vag.CANCELLED_COLOUR, self.box("ECU-A").lbl_result.styleSheet())
        self.assertEqual(self.calls("upload"), [])

    def test_cancel_during_the_upload_warns(self):
        self.with_scenario(steps={"upload": {"sleep": 60}})
        self.setup_ecus(self.ecu("ECU-A", UNO), boards=[uno_entry("COM7")])
        self.win.set_target("ECU-A")
        self.win.flash()
        self.wait_for_step("Uploading to COM7")
        self.win.cancel_job()
        self.assertIn("half-written sketch", self.result("ECU-A").message)

    def test_buttons_say_what_is_missing(self):
        self.setup_ecus(Ecu("ECU-A"), self.ecu("ECU-B"))
        self.win.set_target(None)
        self.assertFalse(self.win.btn_verify.isEnabled())
        self.assertEqual(self.win.btn_verify.toolTip(), vag.NO_TARGET)
        self.win.set_target("ECU-A")
        self.assertEqual(self.win.btn_verify.toolTip(), "ECU-A: No sketch linked.")
        self.win.set_target("ECU-B")
        self.assertTrue(self.win.btn_verify.isEnabled())
        self.assertFalse(self.win.btn_flash.isEnabled())
        self.assertEqual(self.win.btn_flash.toolTip(), "ECU-B: No board assigned.")
        self.assertFalse(self.win.btn_flash_all.isEnabled())
        self.assertIn("No ECU is ready", self.win.btn_flash_all.toolTip())
        self.assertFalse(self.win.btn_cancel.isEnabled())
        self.assertEqual(
            self.win.lbl_target.text(), "Target: ECU-B - ECU-B.ino -> no board"
        )

    def test_target_follows_click_add_use_and_plug(self):
        from PySide6.QtTest import QTest

        self.setup_ecus(self.ecu("ECU-A"), self.ecu("ECU-B", UNO2))
        self.win.set_target(None)
        QTest.mouseClick(self.box("ECU-A").lbl_sketch, Qt.MouseButton.LeftButton)
        self.assertEqual(self.win.target, "ECU-A")  # a label passes the click on
        self.assertTrue(self.box("ECU-A").targeted)
        self.win.unlink_ino("ECU-B")
        self.assertEqual(self.win.target, "ECU-B")
        self.win.add_ecu()
        self.assertEqual(self.win.target, "ECU-C")
        self.win.watcher._apply([add(uno_entry("COM8", UNO2_SN))])
        self.assertEqual(self.win.target, "ECU-B")  # its board was plugged in
        self.win.remove_ecu("ECU-B")
        self.assertIsNone(self.win.target)

    def test_a_job_locks_its_ecu(self):
        self.with_scenario(steps={"compile": {"sleep": 60}})
        self.setup_ecus(
            self.ecu("ECU-A", UNO), self.ecu("ECU-B"), boards=[uno_entry("COM7")]
        )
        self.win.set_target("ECU-A")
        self.win.flash()
        self.wait_for_step("Compiling")
        box = self.box("ECU-A")
        self.assertFalse(box.btn_link.isEnabled())
        self.assertFalse(box.cb_board.isEnabled())
        self.assertFalse(self.win.btn_verify.isEnabled())
        self.assertTrue(self.win.btn_cancel.isEnabled())
        self.assertEqual(box.lbl_result.text(), "Compiling...")
        self.win.remove_ecu("ECU-A")
        self.win.pick_board("ECU-A", None)
        self.win.unlink_ino("ECU-A")
        self.assertEqual(self.mw.ecus[0].board, UNO.ref())
        self.assertIsNotNone(self.mw.ecus[0].ino_path)
        self.win.unlink_ino("ECU-B")  # the others stay editable
        self.assertIsNone(self.mw.ecus[1].ino_path)
        self.win.cancel_job()
        self.assertTrue(box.btn_link.isEnabled())

    def test_flash_all_goes_on_after_a_failure_and_sums_up(self):
        self.with_scenario(steps={"upload COM7": {"code": 1}})
        self.setup_ecus(
            self.ecu("ECU-A", UNO),
            self.ecu("ECU-B", UNO2),
            self.ecu("ECU-C"),
            boards=[uno_entry("COM7"), uno_entry("COM8", UNO2_SN)],
        )
        self.assertIn("ECU-A -> COM7\nECU-B -> COM8", self.win.btn_flash_all.toolTip())
        h.DIALOGS.clear()
        self.run_job(self.win.flash_all)
        self.assertEqual([c[2] for c in self.calls("upload")], ["COM7", "COM8"])
        self.assertFalse(self.result("ECU-A").ok)
        self.assertTrue(self.result("ECU-B").ok)
        kind, _, text = h.DIALOGS[-1]
        self.assertEqual(kind, "warning")
        self.assertIn("1 of 2 flashed", text)
        self.assertIn("ECU-A: Upload to COM7 failed", text)
        self.assertIn("ECU-B: Flashed to COM8", text)
        self.assertIn("ECU-C: not flashed - No board assigned.", text)

    def test_cancel_stops_the_whole_batch(self):
        self.with_scenario(steps={"compile": {"sleep": 60}})
        self.setup_ecus(
            self.ecu("ECU-A", UNO),
            self.ecu("ECU-B", UNO2),
            boards=[uno_entry("COM7"), uno_entry("COM8", UNO2_SN)],
        )
        self.win.flash_all()
        self.wait_for_step("Compiling")
        self.win.cancel_job()
        self.assertFalse(self.win.busy)
        self.assertNotIn("ECU-B", self.win.results)
        self.assertIn("0 of 1 flashed", h.DIALOGS[-1][2])

    def test_port_only_board_asks_first(self):
        self.setup_ecus(
            self.ecu("ECU-A", board_from_entry(clone_entry("COM9"))),
            boards=[clone_entry("COM9")],
        )
        self.answer(QMessageBox.StandardButton.No)
        self.win.set_target("ECU-A")
        self.win.flash()
        self.assertFalse(self.win.busy)
        self.assertEqual(self.calls(), [])
        self.answer(QMessageBox.StandardButton.Yes)
        self.run_job(self.win.flash, "ECU-A")
        self.assertEqual([c[2] for c in self.calls("upload")], ["COM9"])

    def test_new_workspace_during_a_job_asks_to_stop_it(self):
        self.with_scenario(steps={"compile": {"sleep": 60}})
        self.setup_ecus(self.ecu("ECU-A"))
        self.win.set_target("ECU-A")
        self.win.verify()
        pid = self.wait_for_step("Compiling")
        self.answer(QMessageBox.StandardButton.No)
        self.mw.new_workspace()
        self.assertTrue(self.win.busy)
        self.assertEqual(len(self.mw.ecus), 1)
        self.answer(QMessageBox.StandardButton.Yes)
        self.mw.new_workspace()
        self.assertFalse(self.win.busy)
        self.assertFalse(pid_alive(pid))
        self.assertEqual(self.mw.ecus, [])

    def test_closing_the_window_during_a_job_asks(self):
        self.with_scenario(steps={"compile": {"sleep": 60}})
        self.setup_ecus(self.ecu("ECU-A"))
        self.win.set_target("ECU-A")
        self.win.verify()
        pid = self.wait_for_step("Compiling")
        self.answer(QMessageBox.StandardButton.No)
        self.assertFalse(self.win.close())
        self.assertTrue(self.win.busy)
        self.answer(QMessageBox.StandardButton.Yes)
        h.dispose(self.win)
        QCoreApplication.processEvents()
        self.assertFalse(pid_alive(pid))
        self.assertIsNone(self.mw.vagiletta_window)

    def test_missing_arduino_cli_fails_the_job(self):
        self.patch(cli, "CLI_PREFIX", [os.path.join(self.dir, "no-such-cli.exe")])
        self.setup_ecus(self.ecu("ECU-A"))
        self.run_job(self.win.verify, "ECU-A")
        result = self.result("ECU-A")
        self.assertEqual(result.short, "arduino-cli did not start.")
        self.assertIn("Cannot start arduino-cli", result.message)


if __name__ == "__main__":
    unittest.main()
