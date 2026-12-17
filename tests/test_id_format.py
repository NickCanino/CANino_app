"""TODO 14.4 - View -> CAN ID format (hex / decimal) and the Add ID input rule.

Run from the repo root:  python -m unittest discover -s tests -v
"""

import csv
import io
import json
import os
import tempfile
import unittest

import qt_harness as h  # noqa: F401  (must come before src imports)

from PySide6.QtCore import Qt  # noqa: E402

import src.can_interface as ci  # noqa: E402
import src.gui as gui  # noqa: E402
import src.tx_model as tx_model  # noqa: E402
import src.tx_panel as tx_panel  # noqa: E402
from src.received_frames_class import ReceivedFramesWindow  # noqa: E402
from src.utils import format_can_id, parse_can_id  # noqa: E402
from src.workspace import WORKSPACE_VERSION, migrate  # noqa: E402

EXT = 0x18DAF110  # = 417001744


class ParseCanIdTests(unittest.TestCase):
    def test_0x_is_hex(self):
        self.assertEqual(parse_can_id("0x7ff"), 0x7FF)
        self.assertEqual(parse_can_id("0X7FF"), 0x7FF)
        self.assertEqual(parse_can_id("0x00000123"), 0x123)

    def test_digits_only_are_decimal(self):
        self.assertEqual(parse_can_id("291"), 291)
        self.assertEqual(parse_can_id(" 291 "), 291)
        self.assertEqual(parse_can_id("0"), 0)
        self.assertEqual(parse_can_id("0291"), 291)
        self.assertEqual(parse_can_id("123"), 123)  # not 0x123 any more

    def test_anything_else_raises(self):
        for text in ("", "  ", "1A", "0x", "-5", "e-291", "1_0", "0x1g", "１２", None):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_can_id(text)


class FormatCanIdTests(unittest.TestCase):
    def test_hex_is_unchanged(self):
        self.assertEqual(format_can_id(0x123), "0x123")
        self.assertEqual(format_can_id(0x123, True), "0x00000123")

    def test_decimal_marks_extended_ids(self):
        self.assertEqual(format_can_id(0x123, False, "dec"), "291")
        self.assertEqual(format_can_id(0x123, True, "dec"), "e-291")
        self.assertEqual(format_can_id(0x1FFFFFFF, True, "dec"), "e-536870911")


class Base(unittest.TestCase):
    def setUp(self):
        h.DIALOGS.clear()
        self._orig_scan = ci.CANInterface.get_available_channels
        ci.CANInterface.get_available_channels = staticmethod(lambda: [])
        self._orig_exec = tx_panel.AddIdDialog.exec
        self.mw = gui.MainWindow()
        self.std = self.mw._add_tx_row(0x123, "STD")
        self.ext = self.mw._add_tx_row(EXT, "EXT", is_ext=True)
        self.mw._dirty = False

    def tearDown(self):
        tx_panel.AddIdDialog.exec = self._orig_exec
        self.mw._dirty = False  # don't trip the close confirm
        ci.CANInterface.get_available_channels = self._orig_scan
        h.dispose(self.mw)

    def choose(self, fmt):
        """The user picks View -> CAN ID format -> fmt."""
        self.mw.id_format_actions[fmt].trigger()

    def push_rx(self):
        rx = self.mw.rx_window
        rx.push_frame(0x123, bytes(8), 8, False, None, False)
        rx.push_frame(EXT, bytes(8), 8, False, None, True)
        rx.drain()

    def rx_ids(self):
        return [r[0] for r in h.rx_view_rows(self.mw.rx_window)]


class ViewMenuTests(Base):
    def test_hex_by_default(self):
        self.assertEqual(self.mw.id_format, "hex")
        self.assertTrue(self.mw.id_format_actions["hex"].isChecked())
        self.assertFalse(self.mw.id_format_actions["dec"].isChecked())
        self.assertEqual(h.tx_view_ids(self.mw), ["0x123", "0x18DAF110"])

    def test_decimal_view_of_the_tx_table(self):
        self.choose("dec")
        self.assertTrue(self.mw.id_format_actions["dec"].isChecked())
        self.assertFalse(self.mw.id_format_actions["hex"].isChecked())
        # Same numeric order: standard IDs first
        self.assertEqual(h.tx_view_ids(self.mw), ["291", "e-417001744"])
        self.choose("hex")
        self.assertEqual(h.tx_view_ids(self.mw), ["0x123", "0x18DAF110"])

    def test_decimal_view_of_the_rx_table(self):
        self.push_rx()
        self.assertEqual(self.rx_ids(), ["0x123", "0x18DAF110"])
        self.choose("dec")
        self.assertEqual(self.rx_ids(), ["291", "e-417001744"])
        self.push_rx()  # rows updated after the switch keep the format
        self.assertEqual(self.rx_ids(), ["291", "e-417001744"])

    def test_tooltips_show_both_bases(self):
        self.choose("dec")
        tip = h.tx_cell(
            self.mw, self.ext, tx_model.TX_COL_2_id, Qt.ItemDataRole.ToolTipRole
        )
        self.assertEqual(tip, "29-bit extended ID: 0x18DAF110 = 417001744")
        self.push_rx()
        proxy = self.mw.rx_window.table.model()
        self.assertEqual(
            proxy.index(0, 0).data(Qt.ItemDataRole.ToolTipRole),
            "11-bit standard ID: 0x123 = 291",
        )

    def test_a_change_marks_the_workspace_unsaved(self):
        self.choose("hex")  # already hex: nothing changes
        self.assertFalse(self.mw._dirty)
        self.choose("dec")
        self.assertTrue(self.mw._dirty)
        self.assertTrue(self.mw.windowTitle().endswith("*"))

    def test_ids_outside_the_tables_stay_hex(self):
        """Files, logs and messages read entry.id_text / RxRow.id_text."""
        self.choose("dec")
        self.assertEqual(self.std.id_text, "0x123")
        self.assertEqual(self.ext.id_text, "0x18DAF110")
        self.push_rx()
        row = self.mw.rx_window.model.rows()[0]
        out = io.StringIO()
        ReceivedFramesWindow._log_row(csv.writer(out), row, 0.0)
        self.assertEqual(out.getvalue().split(",")[1], "0x123")  # CSV ID column


class FilterTests(Base):
    def filter(self, text):
        self.mw.rx_window.filter_edit.setText(text)
        return self.rx_ids()

    def test_substring_matches_the_ids_as_shown(self):
        self.push_rx()
        self.assertEqual(self.filter("0x123"), ["0x123"])
        self.choose("dec")  # the active filter follows the new view
        self.assertEqual(self.rx_ids(), [])
        self.assertEqual(self.filter("291"), ["291"])
        self.assertEqual(self.filter("e-"), ["e-417001744"])

    def test_id_mask_reads_0x_as_hex_digits_as_decimal(self):
        self.push_rx()
        self.assertEqual(self.filter("0x123/0x7FF"), ["0x123"])
        self.assertEqual(self.filter("291/2047"), ["0x123"])
        self.assertEqual(self.filter("123/7FF"), [])  # not an id/mask: substring


class FormTests(Base):
    def dialog(self, entry=None, fmt="hex"):
        keys = {e.key for e in self.mw._tx_entries() if e is not entry}
        dlg = tx_panel.AddIdDialog(None, keys, entry=entry, id_format=fmt)
        self.addCleanup(dlg.deleteLater)
        return dlg

    def test_digits_only_are_decimal(self):
        """The behaviour change: 123 used to be 0x123."""
        dlg = self.dialog()
        dlg.ed_id.setText("123")
        values, error = dlg.parse()
        self.assertIsNone(error)
        self.assertEqual(values["frame_id"], 123)
        self.assertEqual(values["name"], "ID_7B")  # automatic names stay hex

    def test_0x_is_hex(self):
        dlg = self.dialog()
        dlg.ed_id.setText("0x7FF")
        self.assertEqual(dlg.parse()[0]["frame_id"], 0x7FF)

    def test_not_an_id(self):
        dlg = self.dialog()
        for text in ("1A", "0x", "abc", "-1"):
            dlg.ed_id.setText(text)
            values, error = dlg.parse()
            self.assertIsNone(values)
            self.assertIn("decimal", error)

    def test_hint_shows_both_bases(self):
        dlg = self.dialog()
        self.assertEqual(dlg.lbl_id_value.text(), "")
        dlg.ed_id.setText("123")
        self.assertEqual(dlg.lbl_id_value.text(), "= 0x7B = 123")
        dlg.ed_id.setText("0x123")
        self.assertEqual(dlg.lbl_id_value.text(), "= 0x123 = 291")
        dlg.ed_id.setText("1A")
        self.assertIn("not an ID", dlg.lbl_id_value.text())
        dlg.ed_id.clear()
        self.assertEqual(dlg.lbl_id_value.text(), "")

    def test_range_error_in_both_bases(self):
        dlg = self.dialog()
        dlg.ed_id.setText("2048")
        self.assertEqual(
            dlg.parse()[1], "A standard ID must be in 0 - 2047 (0x0 - 0x7FF)."
        )
        dlg.cb_ext.setChecked(True)
        self.assertIsNone(dlg.parse()[1])

    def test_e_prefix_is_an_extended_decimal_id(self):
        dlg = self.dialog()
        dlg.ed_id.setText("e-291")
        self.assertTrue(dlg.cb_ext.isChecked())  # ticked by the marker
        values, error = dlg.parse()
        self.assertIsNone(error)
        self.assertEqual((values["frame_id"], values["is_ext"]), (291, True))
        dlg.cb_ext.setChecked(False)
        self.assertIn("e- marks an extended ID", dlg.parse()[1])
        dlg.ed_id.setText("e-0x123")  # e- belongs to the decimal view
        self.assertIn("decimal", dlg.parse()[1])

    def test_duplicate_message_in_the_view_format(self):
        dlg = self.dialog(fmt="dec")
        dlg.ed_id.setText("0x123")
        self.assertEqual(dlg.parse()[1], "291 is already in the TX table.")

    def test_edit_properties_filled_in_the_view_format(self):
        for fmt, std, ext in (
            ("hex", "0x123", "0x18DAF110"),
            ("dec", "291", "e-417001744"),
        ):
            with self.subTest(fmt=fmt):
                dlg = self.dialog(self.std, fmt)
                self.assertEqual(dlg.ed_id.text(), std)
                self.assertEqual(dlg.windowTitle(), f"Edit Properties - {std} STD")
                dlg = self.dialog(self.ext, fmt)
                self.assertEqual(dlg.ed_id.text(), ext)
                values = dlg.parse()[0]  # the filled-in form reads back the same ID
                self.assertEqual((values["frame_id"], values["is_ext"]), (EXT, True))

    def test_main_window_passes_its_format(self):
        """Edit Properties from the row menu, decimal view: OK unchanged = no edit."""
        self.choose("dec")
        self.mw._dirty = False
        seen = []

        def fake_exec(dlg):
            seen.append(dlg.ed_id.text())
            dlg.accept()
            return dlg.result()

        tx_panel.AddIdDialog.exec = fake_exec
        self.mw.edit_tx_row(self.ext)
        self.assertEqual(seen, ["e-417001744"])
        self.assertIs(self.mw.tx_model.entries()[1], self.ext)  # same frame kept
        self.assertFalse(self.mw._dirty)

        def add_exec(dlg):
            dlg.ed_id.setText("100")
            dlg.accept()
            return dlg.result()

        tx_panel.AddIdDialog.exec = add_exec
        self.mw.add_manual_id()
        self.assertIsNotNone(self.mw._find_entry(100, False))  # decimal 100


class WorkspaceTests(Base):
    def setUp(self):
        super().setUp()
        self.proj = tempfile.mkdtemp(prefix="canino_idfmt_")

    def save(self, name="w.json"):
        path = os.path.join(self.proj, name)
        self.assertTrue(self.mw._save_config_to_file(path))
        with open(path, encoding="utf-8") as f:
            return path, json.load(f)

    def load(self, path):
        self.mw.CONFIG_FILE = path
        self.mw.load_config(auto=True)

    def test_saved_and_loaded(self):
        self.choose("dec")
        path, cfg = self.save()
        self.assertEqual(cfg["id_format"], "dec")
        # id_format bumped nothing (decided); 4 comes from the ECUs (TODO 8.13)
        self.assertEqual(cfg["version"], WORKSPACE_VERSION)
        # The IDs in the file stay hex whatever the view
        self.assertEqual([s["id"] for s in cfg["signals"]], ["0x123", "0x18DAF110"])

        self.choose("hex")
        self.load(path)
        self.assertEqual(self.mw.id_format, "dec")
        self.assertTrue(self.mw.id_format_actions["dec"].isChecked())
        self.assertEqual(h.tx_view_ids(self.mw), ["291", "e-417001744"])
        self.assertFalse(self.mw._dirty)  # the loaded view is the file's

    def test_file_without_the_key_is_hex(self):
        path, cfg = self.save()
        del cfg["id_format"]  # a 1.7.2 file
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        self.choose("dec")
        self.load(path)
        self.assertEqual(self.mw.id_format, "hex")
        self.assertEqual(h.tx_view_ids(self.mw), ["0x123", "0x18DAF110"])

    def test_migrate_keeps_known_formats_and_drops_unknown_ones(self):
        v = WORKSPACE_VERSION
        cfg, notes = migrate({"version": v, "id_format": "dec"})
        self.assertEqual((cfg["id_format"], notes), ("dec", []))
        cfg, notes = migrate({"version": v})
        self.assertEqual((cfg["id_format"], notes), ("hex", []))
        cfg, notes = migrate({"version": v, "id_format": "octal"})
        self.assertEqual(cfg["id_format"], "hex")
        self.assertIn("Unknown CAN ID format 'octal'", notes[0])


if __name__ == "__main__":
    unittest.main()
