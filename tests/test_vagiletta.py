"""1.8.0 / sub-task 3 — TODO 8.14, 8.15, 8.20: the VAGILETTA window.

ECUs as boxes (Add / Remove, A to Z, at most 26), Link INO / New INO / Open in
the Arduino IDE, the IDE lookup. No Arduino, no arduino-cli, no IDE started:
the file dialogs and the IDE launch are patched. Earlier VAGILETTA tests
(TODO 8.3-8.9) covered the 2x4 node dialog this window replaces; the flash
tests come back with the flash job (TODO 8.17).

Run from the repo root:  python -m unittest discover -s tests -v
"""

import json
import os
import tempfile
import unittest

import qt_harness as h  # noqa: F401  (must come before src imports)

from PySide6.QtCore import QCoreApplication  # noqa: E402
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
)

UNO_REF = BoardRef(port="COM7", serial="85736323838351F0B1C1", name="Arduino Uno")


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
        self.assertTrue(cli.build_dir().startswith(os.environ["LOCALAPPDATA"]))

    def test_cli_path_is_absolute(self):
        """8.1: CreateProcess rejects a relative tools/arduino-cli.exe."""
        self.assertTrue(os.path.isabs(cli.ARDUINO_CLI))
        self.assertEqual(cli.cli_command("version"), [cli.ARDUINO_CLI, "version"])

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
    def setUp(self):
        h.DIALOGS.clear()
        self._orig_scan = ci.CANInterface.get_available_channels
        ci.CANInterface.get_available_channels = staticmethod(lambda: [])
        self.mw = gui.MainWindow()
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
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
        self.tmp.cleanup()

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


if __name__ == "__main__":
    unittest.main()
