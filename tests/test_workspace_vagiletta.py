"""1.8.0 / sub-task 2 — TODO 8.13 (workspace v4: VAGILETTA ECUs) and 6.10 (New workspace).

Run from the repo root:  python -m unittest discover -s tests -v
"""

import json
import os
import tempfile
import unittest

import qt_harness as h  # noqa: F401  (must come before src imports)

from PySide6.QtWidgets import QFileDialog, QMessageBox  # noqa: E402

import src.can_interface as ci  # noqa: E402
import src.gui as gui  # noqa: E402
from src.vagiletta_model import (  # noqa: E402
    CLEAN_SKETCH,
    UNO_FQBN,
    BoardRef,
    Ecu,
)
from src.workspace import WORKSPACE_VERSION, WorkspaceError, migrate  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
UNO_REF = BoardRef(
    port="COM7",
    serial="85736323838351F0B1C1",
    vid="0x2341",
    pid="0x0043",
    name="Arduino Uno",
)
CLONE_REF = BoardRef(port="COM9", vid="0x1a86", pid="0x7523")


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as f:
        return json.load(f)


def make_sketch(root, name):
    folder = os.path.join(root, "arduino", name)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name + ".ino")
    with open(path, "w", encoding="utf-8") as f:
        f.write(CLEAN_SKETCH)
    return path


class MigrateTests(unittest.TestCase):
    def test_version_4(self):
        self.assertEqual(WORKSPACE_VERSION, 4)

    def test_v3_file_has_no_ecus(self):
        out, notes = migrate({"version": 3, "signals": []})
        self.assertEqual(out["vagiletta"], {"ecus": []})
        self.assertIn("Converted from workspace version 3 to 4", " ".join(notes))

    def test_v4_fixture_sorted_and_unchanged(self):
        out, notes = migrate(fixture("workspace_v4_vagiletta.json"))
        self.assertEqual(notes, [])
        ecus = out["vagiletta"]["ecus"]
        self.assertEqual([e["name"] for e in ecus], ["ECU-A", "ECU-B", "ECU-C"])
        self.assertEqual(ecus[0]["board"], UNO_REF.to_json())
        self.assertEqual(ecus[1]["board"], CLONE_REF.to_json())  # port-only
        self.assertIsNone(ecus[2]["board"])
        self.assertEqual(migrate(out), (out, []))  # stable

    def test_bad_entries_skipped_and_listed(self):
        cfg = {
            "version": 4,
            "vagiletta": {
                "ecus": [
                    {"name": "ECU-A", "ino": "a\\ECU-A\\ECU-A.ino"},
                    {"name": "ECU-A"},  # duplicate
                    {"name": "ECU-AA"},
                    {"name": "Node 1"},
                    "garbage",
                    {"name": "ECU-Z", "fqbn": 7, "board": {"name": "Arduino Uno"}},
                ]
            },
        }
        out, notes = migrate(cfg)
        ecus = out["vagiletta"]["ecus"]
        self.assertEqual([e["name"] for e in ecus], ["ECU-A", "ECU-Z"])
        self.assertEqual(ecus[0]["ino"], "a/ECU-A/ECU-A.ino")
        self.assertEqual(ecus[0]["fqbn"], UNO_FQBN)  # missing -> Uno
        self.assertEqual((ecus[1]["fqbn"], ecus[1]["board"]), (UNO_FQBN, None))
        text = " ".join(notes)
        for expected in (
            "ECU 2: ECU-A appears twice",
            "ECU 3: name 'ECU-AA'",
            "ECU 4: name 'Node 1'",
            "ECU 5: name None",
            "ECU-Z: unreadable board entry",
            "1 path(s) converted",
        ):
            self.assertIn(expected, text)

    def test_refused(self):
        for bad in ([], "x", {"ecus": {}}, {"ecus": "ECU-A"}):
            with self.subTest(vagiletta=bad):
                with self.assertRaises(WorkspaceError) as ctx:
                    migrate({"version": 4, "vagiletta": bad})
                self.assertIn("'ecus' list", str(ctx.exception))

    def test_null_vagiletta_is_empty(self):
        for value in (None, {}, {"ecus": None}):
            out, _ = migrate({"version": 4, "vagiletta": value})
            self.assertEqual(out["vagiletta"], {"ecus": []})


class Base(unittest.TestCase):
    def setUp(self):
        h.DIALOGS.clear()
        self._orig_scan = ci.CANInterface.get_available_channels
        ci.CANInterface.get_available_channels = staticmethod(lambda: [])
        self.mw = gui.MainWindow()
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        ci.CANInterface.get_available_channels = self._orig_scan
        h.dispose(self.mw)
        self.tmp.cleanup()

    def save(self, name="ws.json"):
        path = os.path.join(self.dir, name)
        self.assertTrue(self.mw._save_config_to_file(path))
        with open(path, encoding="utf-8") as f:
            return path, json.load(f)

    def load(self, path):
        self.mw.load_config(path=path)


class LoadSaveTests(Base):
    def test_clean_start_has_no_ecus(self):
        self.assertEqual(self.mw.ecus, [])

    def test_saved_relative_and_restored_absolute(self):
        ino_a = make_sketch(self.dir, "ECU-A")
        self.mw.set_ecus(
            [Ecu("ECU-B", board=CLONE_REF), Ecu("ECU-A", ino_path=ino_a, board=UNO_REF)]
        )
        path, cfg = self.save()
        self.assertEqual(cfg["version"], WORKSPACE_VERSION)
        ecus = cfg["vagiletta"]["ecus"]
        self.assertEqual([e["name"] for e in ecus], ["ECU-A", "ECU-B"])  # A to Z
        self.assertEqual(ecus[0]["ino"], "arduino/ECU-A/ECU-A.ino")
        self.assertEqual(ecus[0]["board"]["serial"], UNO_REF.serial)
        self.assertIsNone(ecus[1]["ino"])

        self.mw.set_ecus([])
        self.load(path)
        self.assertEqual(
            self.mw.ecus,
            [
                Ecu("ECU-A", ino_path=ino_a, board=UNO_REF),
                Ecu("ECU-B", board=CLONE_REF),
            ],
        )
        self.assertFalse(self.mw._dirty)

    def test_load_replaces_the_ecus(self):
        _, cfg = self.save()  # no ECUs
        path = os.path.join(self.dir, "empty.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        self.mw.set_ecus([Ecu("ECU-D")])
        self.load(path)
        self.assertEqual(self.mw.ecus, [])

    def test_v3_file_loads_without_ecus(self):
        _, cfg = self.save()
        cfg["version"] = 3
        del cfg["vagiletta"]
        path = os.path.join(self.dir, "v3.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        self.mw.set_ecus([Ecu("ECU-A")])
        self.load(path)
        self.assertEqual(self.mw.ecus, [])
        self.assertIn("Converted from workspace version 3", h.DIALOGS[-1][2])

    def test_missing_sketch_kept_and_reported(self):
        cfg = fixture("workspace_v4_vagiletta.json")  # sketches do not exist here
        path = os.path.join(self.dir, "ws.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        self.load(path)
        a, b, c = self.mw.ecus
        self.assertEqual(
            a.ino_path, os.path.join(self.dir, "arduino", "ECU-A", "ECU-A.ino")
        )
        self.assertEqual(b.board, CLONE_REF)
        kind, _, text = h.DIALOGS[-1]
        self.assertEqual(kind, "information")
        self.assertIn("Sketch(es) not usable: ECU-A", text)
        self.assertIn("ECU-C", text)


class NewWorkspaceTests(Base):
    def fill(self):
        self.mw._add_tx_row(0x123, "A")
        self.mw.set_ecus([Ecu("ECU-A", board=UNO_REF)])
        self.mw.set_id_format("dec")

    def test_menu_entry_with_ctrl_n(self):
        file_menu = self.mw.menuBar().actions()[0].menu()
        first = file_menu.actions()[0]
        self.assertEqual(first.text(), "New workspace")
        self.assertEqual(first.shortcut().toString(), "Ctrl+N")

    def test_empties_everything_and_forgets_the_file(self):
        self.fill()
        path, _ = self.save()
        self.mw.new_workspace()
        self.assertEqual(self.mw._tx_entries(), [])
        self.assertEqual(self.mw.ecus, [])
        self.assertIsNone(self.mw.dbc)
        self.assertIsNone(self.mw.workspace_path)
        self.assertEqual(self.mw.id_format, "hex")
        self.assertFalse(self.mw._dirty)
        self.assertFalse(self.mw.btn_delete_all_ids.isEnabled())
        self.assertNotIn("ws.json", self.mw.windowTitle())
        self.assertIn(path, self.mw._recent_files())  # Recent keeps it

    def test_save_after_new_asks_for_a_file(self):
        self.fill()
        path, _ = self.save()
        self.mw.new_workspace()
        self.mw._add_tx_row(0x456, "B")
        asked = []
        orig = QFileDialog.getSaveFileName
        QFileDialog.getSaveFileName = staticmethod(
            lambda *a, **k: asked.append(a) or ("", "")
        )
        try:
            self.mw.save_config()
        finally:
            QFileDialog.getSaveFileName = orig
        self.assertEqual(len(asked), 1)  # Save As, not the old file
        with open(path, encoding="utf-8") as f:
            self.assertEqual([s["id"] for s in json.load(f)["signals"]], ["0x123"])

    def test_cancel_keeps_unsaved_work(self):
        self.fill()  # dirty
        orig = QMessageBox.question
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Cancel
        )
        try:
            self.mw.new_workspace()
        finally:
            QMessageBox.question = orig
        self.assertEqual([e.id_text for e in self.mw._tx_entries()], ["0x123"])
        self.assertEqual(len(self.mw.ecus), 1)
        self.assertTrue(self.mw._dirty)

    def test_stops_tx(self):
        self.mw._add_tx_row(0x123, "A")
        self.mw.can_if = FakeIf()
        try:
            self.mw.start_stop_transmission()
            self.assertTrue(self.mw.tx_running)
            self.mw.new_workspace()
            self.assertFalse(self.mw.tx_running)
        finally:
            self.mw.can_if = None


class FakeIf:
    """Just enough of CANInterface for Start / Stop TX."""

    is_fd = False
    bus = None

    def send_frame(self, *args, **kwargs):
        return True

    def flush_tx(self):
        return True

    def close(self):
        pass


if __name__ == "__main__":
    unittest.main()
