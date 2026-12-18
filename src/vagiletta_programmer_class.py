# -----------------------------------------------------------------------------
#  Project: CANinoApp
#  Author: Nicasio Canino <nicasio.canino@phd.unipi.it>
#  Organization: Department of Information Engineering (DII), University of Pisa
#  Collaborators: Sergio Saponara <sergio.saponara@unipi.it>, Daniele Rossi <daniele.rossi1@unipi.it>
#  Copyright 2025 Nicasio Canino
#
#  Licensed under the Apache License, Version 2.0 (the "License");
#  you may not use this file except in compliance with the License.
#  You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software
#  distributed under the License is distributed on an "AS IS" BASIS,
#  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#  See the License for the specific language governing permissions and
#  limitations under the License.
# -----------------------------------------------------------------------------

"""VAGILETTA: ECU-A ... ECU-Z, each with its Arduino sketch and board (1.8.0).

The ECUs are part of the workspace: they live in `MainWindow.ecus` and this
window only shows and edits them, so closing it loses nothing and Save works
with it closed. Each edit goes through `MainWindow.set_ecus` (which refreshes
the window) and marks the workspace unsaved. Design: PLAN.md section 20.

The connected boards come from a BoardWatcher (`arduino-cli board list
--watch`) that runs while the window is open (TODO 8.16). An ECU keeps its
board while it is unplugged; a board with a serial number is found again on
any port, and one board belongs to one ECU.
"""

import os
from dataclasses import replace

from PySide6.QtCore import QStandardPaths, Qt, QTimer
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from src import arduino_cli
from src.exceptions_logger import log_exception
from src.utils import resource_path
from src.vagiletta_model import (
    CLEAN_SKETCH,
    MAX_ECUS,
    SKETCH_EXT,
    SKETCH_NAME_MAX,
    UNO_FQBN,
    BoardRef,
    ConnectedBoard,
    Ecu,
    EcuState,
    check_sketch,
    ecu_state,
    ecus_on,
    holder,
    next_ecu_name,
    resolve,
    short_serial,
    sketch_path,
    valid_sketch_name,
    visible_boards,
)

TITLE = "VAGILETTA"
INO_IMG_PATH = resource_path("resources/figures/arduino_uno.png")
APP_LOGO_PATH = resource_path("resources/figures/app_logo.ico")
COLUMNS = 4
BOX_WIDTH = 270
IMG_PX = 90
STATE_COLOURS = {
    EcuState.READY: "#2e7d32",
    EcuState.NO_SKETCH: "#757575",
    EcuState.NO_BOARD: "#757575",
    EcuState.NOT_CONNECTED: "#ef6c00",
    EcuState.BAD_SKETCH: "#c62828",
    EcuState.WRONG_BOARD: "#c62828",
}
OK_COLOUR = "#2e7d32"
BAD_COLOUR = "#c62828"
NONE_COLOUR = "#757575"
SKETCH_NAME_RULE = (
    "A sketch name starts with a letter, a digit or '_', may then also hold "
    f"'-' and '.', does not end with '.', and has at most {SKETCH_NAME_MAX} "
    "characters."
)
NO_BOARD_TEXT = "No board"
SHOW_UNIDENTIFIED_SETTING = "vagiletta/show_unidentified"
SETTLE_MS = 3000  # no port reported by then: there is none
BOARD_COLS = ("Port", "Board", "Serial number", "ECU")
BOARD_ROWS_SHOWN = 4
UNIDENTIFIED_TIP = (
    "Also list the serial ports where no board was recognised: Uno clones\n"
    "with a CH340 chip, but also Bluetooth and other COM ports. A board\n"
    "without a serial number is found by its port only."
)


def greyed(pixmap):
    return QPixmap.fromImage(
        pixmap.toImage().convertToFormat(QImage.Format.Format_Grayscale8)
    )


def board_text(board: ConnectedBoard) -> str:
    """A board in an ECU's combo: short, the box is narrow (name in the tooltip)."""
    if board.unique:
        return f"{board.port} - SN {short_serial(board.serial)}"
    return f"{board.port} - {board.name or 'unidentified'}"


def ref_text(ref: BoardRef) -> str:
    """An ECU's board while unplugged, in its combo."""
    what = f"SN {short_serial(ref.serial)}" if ref.unique else f"{ref.port}, port only"
    return f"{what} (not connected)"


def board_tooltip(board: ConnectedBoard) -> str:
    lines = [f"{board.port}: {board.name or 'no board recognised'}"]
    if board.fqbn:
        lines.append(f"FQBN: {board.fqbn}")
    if board.unique:
        lines.append(f"Serial number: {board.serial}")
    if board.vid or board.pid:
        lines.append(f"USB VID:PID {board.vid or '?'}:{board.pid or '?'}")
    return "\n".join(lines)


class EcuBox(QFrame):
    """One ECU: picture, sketch, buttons, state. Shows an Ecu; edits go to the window."""

    def __init__(self, vag, name):
        super().__init__()
        self.vag = vag  # not self.window: that is QWidget.window()
        self.name = name
        self.setObjectName("EcuBox")
        self.setFixedWidth(BOX_WIDTH)
        self.setStyleSheet("#EcuBox { border: 2px solid #2196F3; border-radius: 8px; }")
        layout = QVBoxLayout(self)

        header = QHBoxLayout()
        self.lbl_name = QLabel(name)
        self.lbl_name.setStyleSheet("font-weight: bold; font-size: 11pt;")
        self.btn_remove = QToolButton()
        self.btn_remove.setText("✕")
        self.btn_remove.setAutoRaise(True)
        self.btn_remove.setToolTip(f"Remove {name} (no file is deleted).")
        self.btn_remove.clicked.connect(lambda: vag.remove_ecu(name))
        header.addWidget(self.lbl_name)
        header.addStretch(1)
        header.addWidget(self.btn_remove)
        layout.addLayout(header)

        self.img = QLabel()
        self.img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.img)

        self.lbl_sketch = QLabel()
        self.lbl_sketch.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.lbl_sketch)

        buttons = QHBoxLayout()
        self.btn_link = QPushButton("Link INO")
        self.btn_link.setToolTip(f"Link an existing Arduino sketch (.ino) to {name}.")
        self.btn_link.clicked.connect(lambda: vag.link_ino(name))
        self.btn_new = QPushButton("New INO")
        self.btn_new.setToolTip(
            f"Create a clean sketch for {name} in a folder you choose,\n"
            "link it and open it in the Arduino IDE."
        )
        self.btn_new.clicked.connect(lambda: vag.new_ino(name))
        self.btn_open = QPushButton("Open")
        self.btn_open.setToolTip(f"Open {name}'s sketch in the Arduino IDE.")
        self.btn_open.clicked.connect(lambda: vag.open_ino(name))
        for btn in (self.btn_link, self.btn_new, self.btn_open):
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            buttons.addWidget(btn)
        layout.addLayout(buttons)

        board_row = QHBoxLayout()
        board_row.addWidget(QLabel("Board:"))
        self.cb_board = QComboBox()
        self.cb_board.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.cb_board.setToolTip(
            f"The Arduino that is {name}. It stays assigned while unplugged;\n"
            "with a serial number it is found again on any USB socket."
        )
        # activated = a user's pick only, never a refill
        self.cb_board.activated.connect(self._board_picked)
        board_row.addWidget(self.cb_board, 1)
        layout.addLayout(board_row)

        self.lbl_state = QLabel()
        self.lbl_state.setWordWrap(True)
        self.lbl_state.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.lbl_state)

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)
        self.ecu = None

    def menu(self):
        """The right-click menu (also what the tests drive)."""
        menu = QMenu(self)
        vag, name = self.vag, self.name
        menu.addAction("Link INO...", lambda: vag.link_ino(name))
        menu.addAction("New INO...", lambda: vag.new_ino(name))
        act_open = menu.addAction("Open in Arduino IDE", lambda: vag.open_ino(name))
        act_open.setEnabled(self.btn_open.isEnabled())
        act_unlink = menu.addAction("Unlink sketch", lambda: vag.unlink_ino(name))
        act_unlink.setEnabled(bool(self.ecu and self.ecu.ino_path))
        menu.addSeparator()
        menu.addAction(f"Remove {name}", lambda: vag.remove_ecu(name))
        return menu

    def _context_menu(self, pos):
        self.menu().exec(self.mapToGlobal(pos))

    def _board_picked(self, index):
        self.vag.pick_board(self.name, self.cb_board.itemData(index))

    def board_items(self):
        """(text, data, enabled, tooltip) of the combo, as fill_boards makes them."""
        model = self.cb_board.model()
        return [
            (
                self.cb_board.itemText(i),
                self.cb_board.itemData(i),
                model.item(i).isEnabled(),
                self.cb_board.itemData(i, Qt.ItemDataRole.ToolTipRole),
            )
            for i in range(self.cb_board.count())
        ]

    def fill_boards(self, ecu, boards, listed):
        """No board, the ECU's own board when unplugged, then the listed boards:
        one held by another ECU or of another type is shown but not pickable."""
        combo = self.cb_board
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(NO_BOARD_TEXT, None)
        current = 0
        mine = resolve(ecu.board, boards)
        if ecu.board is not None and mine is None:
            combo.addItem(ref_text(ecu.board), ecu.board)
            combo.setItemData(
                1,
                f"{ecu.board.label()}: assigned to {self.name}, not connected now.",
                Qt.ItemDataRole.ToolTipRole,
            )
            current = 1
        shown = list(listed)
        if mine is not None and mine not in shown:
            shown.append(mine)  # its own board, even if the list hides it
        for board in shown:
            text, tip, enabled = board_text(board), board_tooltip(board), True
            owner = holder(board, self.vag.ecus, skip=ecu)
            if owner is not None:
                text, enabled = f"{text} ({owner.name})", False
                tip += f"\n\nAssigned to {owner.name}: one board, one ECU."
            elif board.fqbn not in (None, ecu.fqbn):
                kind = "an Uno" if ecu.fqbn == UNO_FQBN else ecu.fqbn
                text, enabled = f"{text} (not {kind})", False
            elif not board.unique:
                tip += (
                    f"\n\nNo serial number: {self.name} finds it on "
                    f"{board.port} only."
                )
            combo.addItem(text, board)
            index = combo.count() - 1
            combo.setItemData(index, tip, Qt.ItemDataRole.ToolTipRole)
            combo.model().item(index).setEnabled(enabled)
            if board == mine:
                current = index
        combo.setCurrentIndex(current)
        combo.blockSignals(False)

    def show_ecu(self, ecu, boards, listed=()):
        self.ecu = ecu
        self.fill_boards(ecu, boards, listed)
        state, text, board = ecu_state(ecu, boards)
        self.img.setPixmap(self.vag.pixmap if board else self.vag.pixmap_grey)
        self.img.setToolTip(
            f"Board connected: {board.label()}" if board else "No board connected."
        )

        problem = check_sketch(ecu.ino_path)
        if ecu.ino_path:
            name = os.path.basename(ecu.ino_path)
            colour = BAD_COLOUR if problem else OK_COLOUR
            tip = ecu.ino_path + (f"\n\n{problem}" if problem else "")
        else:
            name, colour, tip = "(no sketch)", NONE_COLOUR, "No sketch linked."
        metrics = self.lbl_sketch.fontMetrics()
        self.lbl_sketch.setText(
            metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, BOX_WIDTH - 30)
        )
        self.lbl_sketch.setStyleSheet(f"color: {colour}; font-weight: bold;")
        self.lbl_sketch.setToolTip(tip)
        self.btn_open.setEnabled(bool(ecu.ino_path) and problem is None)

        self.lbl_state.setText(text)
        self.lbl_state.setStyleSheet(f"color: {STATE_COLOURS[state]};")
        # A path has no spaces to wrap at: the box says it short, the tooltip all
        self.lbl_state.setToolTip(problem if state is EcuState.BAD_SKETCH else text)


class VagilettaWindow(QWidget):
    """The ECU editor: Add ECU, one box per ECU (A to Z, 4 per row)."""

    def __init__(self, mw):
        super().__init__()
        self.mw = mw
        self.boxes = {}  # ECU name -> EcuBox
        self.settled = False  # the first ports came in, or SETTLE_MS went by
        self.setWindowTitle(TITLE)
        self.setWindowIcon(QIcon(APP_LOGO_PATH))

        self.pixmap = QPixmap(INO_IMG_PATH).scaled(
            IMG_PX,
            IMG_PX,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.pixmap_grey = greyed(self.pixmap)

        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.btn_add = QPushButton("Add ECU")
        self.btn_add.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogNewFolder)
        )
        self.btn_add.clicked.connect(self.add_ecu)
        self.lbl_count = QLabel()
        self.btn_ide = QPushButton("Arduino IDE...")
        self.btn_ide.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)
        )
        self.btn_ide.clicked.connect(self.choose_ide)
        top.addWidget(self.btn_add)
        top.addWidget(self.lbl_count)
        top.addStretch(1)
        top.addWidget(self.btn_ide)
        layout.addLayout(top)
        layout.addWidget(self._build_boards_panel())

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        canvas = QWidget()
        canvas_layout = QVBoxLayout(canvas)
        self.lbl_empty = QLabel("No ECU in this workspace. Press Add ECU to add ECU-A.")
        self.lbl_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_empty.setStyleSheet(f"color: {NONE_COLOUR};")
        canvas_layout.addWidget(self.lbl_empty)
        self.grid = QGridLayout()
        self.grid.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        canvas_layout.addLayout(self.grid)
        canvas_layout.addStretch(1)
        self.scroll.setWidget(canvas)
        layout.addWidget(self.scroll, 1)

        self.resize(COLUMNS * (BOX_WIDTH + 12) + 60, 760)
        self._update_ide_tooltip()

        self.watcher = arduino_cli.BoardWatcher(self)
        self.watcher.changed.connect(self._boards_changed)
        self.watcher.failed.connect(lambda _why: self.refresh())
        self.watcher.start()
        QTimer.singleShot(SETTLE_MS, self, self._settle)
        self.refresh()

    def _build_boards_panel(self):
        box = QGroupBox("Connected boards")
        row = QHBoxLayout(box)
        left = QVBoxLayout()
        self.tbl_boards = QTableWidget(0, len(BOARD_COLS))
        self.tbl_boards.setHorizontalHeaderLabels(BOARD_COLS)
        self.tbl_boards.verticalHeader().setVisible(False)
        self.tbl_boards.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_boards.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.tbl_boards.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        header = self.tbl_boards.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        rows_px = self.tbl_boards.verticalHeader().defaultSectionSize()
        self.tbl_boards.setFixedHeight(
            header.sizeHint().height() + BOARD_ROWS_SHOWN * rows_px + 4
        )
        self.lbl_boards = QLabel()
        left.addWidget(self.tbl_boards)
        left.addWidget(self.lbl_boards)
        row.addLayout(left, 1)

        side = QVBoxLayout()
        self.btn_refresh = QPushButton("Refresh")
        self.btn_refresh.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_BrowserReload)
        )
        self.btn_refresh.setToolTip(
            "Ask arduino-cli for the connected boards now.\n"
            "The list follows plugging and unplugging by itself."
        )
        self.btn_refresh.clicked.connect(self.refresh_boards)
        self.chk_unidentified = QCheckBox("Show unidentified")
        self.chk_unidentified.setToolTip(UNIDENTIFIED_TIP)
        self.chk_unidentified.setChecked(
            str(
                arduino_cli.settings().value(SHOW_UNIDENTIFIED_SETTING, "false")
            ).lower()
            == "true"
        )
        self.chk_unidentified.toggled.connect(self._show_unidentified)
        side.addWidget(self.btn_refresh)
        side.addWidget(self.chk_unidentified)
        side.addStretch(1)
        row.addLayout(side)
        return box

    # --- view -----------------------------------------------------------------
    @property
    def ecus(self):
        return self.mw.ecus

    @property
    def boards(self):
        """Every serial port arduino-cli reports now (ConnectedBoard)."""
        return self.watcher.boards

    def listed_boards(self):
        """The boards the list and the combos offer."""
        return visible_boards(self.boards, self.chk_unidentified.isChecked())

    def find(self, name):
        return next((ecu for ecu in self.ecus if ecu.name == name), None)

    def refresh(self):
        """Boxes follow `mw.ecus`: Load, New workspace and every edit end here."""
        names = [ecu.name for ecu in self.ecus]
        for name in list(self.boxes):
            if name not in names:
                box = self.boxes.pop(name)
                self.grid.removeWidget(box)
                box.hide()  # deleteLater waits for the event loop: gone from view now
                box.deleteLater()
        for box in self.boxes.values():
            self.grid.removeWidget(box)
        boards, listed = self.boards, self.listed_boards()
        for i, ecu in enumerate(self.ecus):
            box = self.boxes.get(ecu.name)
            if box is None:
                box = self.boxes[ecu.name] = EcuBox(self, ecu.name)
            self.grid.addWidget(box, i // COLUMNS, i % COLUMNS)
            box.show_ecu(ecu, boards, listed)
        count = len(self.ecus)
        self.lbl_count.setText(f"{count} / {MAX_ECUS}")
        self.btn_add.setEnabled(count < MAX_ECUS)
        self.btn_add.setToolTip(
            f"Add {next_ecu_name(names)}."
            if count < MAX_ECUS
            else f"All {MAX_ECUS} ECUs (ECU-A ... ECU-Z) are in use."
        )
        self.lbl_empty.setVisible(count == 0)
        self._show_boards(listed)

    def _show_boards(self, listed):
        table = self.tbl_boards
        table.setRowCount(len(listed))
        for row, board in enumerate(listed):
            owners = ", ".join(e.name for e in ecus_on(board, self.ecus)) or "-"
            cells = (
                board.port,
                board.name or "unidentified",
                short_serial(board.serial) if board.unique else "-",
                owners,
            )
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(board_tooltip(board))
                table.setItem(row, col, item)
        self.lbl_boards.setText(self._boards_status(listed))
        error = self.watcher.error
        self.lbl_boards.setStyleSheet(f"color: {BAD_COLOUR};" if error else "")
        self.lbl_boards.setToolTip(error or "")

    def _boards_status(self, listed):
        if self.watcher.error:
            return "Live list stopped. Press Refresh to try again."
        if self.watcher.scanning:
            return "Looking for boards..."
        if not self.boards and not self.settled:
            return "Looking for boards..."
        hidden = len(self.boards) - len(listed)
        found = (
            f"{len(listed)} board{'s' if len(listed) != 1 else ''} connected."
            if listed
            else "No Arduino connected."
        )
        if hidden:
            found += (
                f" {hidden} other serial port{'s' if hidden != 1 else ''} hidden "
                "(Show unidentified)."
            )
        return found

    # --- boards -----------------------------------------------------------------
    def _settle(self):
        self.settled = True
        self.refresh()

    def _boards_changed(self, changes):
        """The watch or a scan changed the list (or a scan ended)."""
        if self.boards:
            self.settled = True
        self._follow_ports()
        self.refresh()
        if changes.errors:
            self.lbl_boards.setToolTip("\n".join(changes.errors))

    def _follow_ports(self):
        """A board found by its serial number on another port: the ECU keeps it
        and stores the new port. Not a user edit: the workspace stays saved."""
        moved = []
        for ecu in self.ecus:
            board = resolve(ecu.board, self.boards)
            if board is not None and ecu.board.unique and board.port != ecu.board.port:
                moved.append(replace(ecu, board=ecu.board.with_port(board.port)))
            else:
                moved.append(ecu)
        if any(a is not b for a, b in zip(moved, self.ecus)):
            self.mw.set_ecus(moved)

    def refresh_boards(self):
        self.watcher.refresh()
        self.refresh()

    def _show_unidentified(self, checked):
        arduino_cli.settings().setValue(SHOW_UNIDENTIFIED_SETTING, bool(checked))
        self.refresh()

    def pick_board(self, name, data):
        """The user's pick in ECU `name`'s combo: a ConnectedBoard, or None."""
        ecu = self.find(name)
        if ecu is None or isinstance(data, BoardRef):
            return  # the ECU's own unplugged board: nothing changes
        if data is None:
            if ecu.board is not None:
                self._update(name, board=None)
            return
        owner = holder(data, self.ecus, skip=ecu)
        if owner is not None:  # the combo greys it out; never two ECUs on one
            return
        ref = data.ref()
        if ref != ecu.board:
            self._update(name, board=ref)

    def closeEvent(self, event):
        self.watcher.stop()
        super().closeEvent(event)

    def _update_ide_tooltip(self):
        ide = arduino_cli.find_arduino_ide(arduino_cli.saved_ide())
        self.btn_ide.setToolTip(
            f"Sketches open with:\n{ide}\n\nClick to choose another Arduino IDE."
            if ide
            else "No Arduino IDE found: sketches open with the .ino file "
            "association.\nClick to choose the Arduino IDE."
        )

    # --- edits ----------------------------------------------------------------
    def _commit(self, ecus):
        self.mw.set_ecus(ecus)  # refreshes this window
        self.mw._mark_dirty()

    def _update(self, name, **changes):
        self._commit(
            [replace(e, **changes) if e.name == name else e for e in self.ecus]
        )

    def add_ecu(self):
        name = next_ecu_name(ecu.name for ecu in self.ecus)
        if name is None:
            return
        self._commit(self.ecus + [Ecu(name)])
        # The layout places the new box at the next event loop pass. `self` as
        # the context: closed before that, Qt drops the call (else it ran on a
        # deleted window - RuntimeError, found by test_closing_keeps_the_ecus)
        QTimer.singleShot(0, self, lambda: self._scroll_to(name))

    def _scroll_to(self, name):
        box = self.boxes.get(name)
        if box is not None:
            self.scroll.ensureWidgetVisible(box)

    def remove_ecu(self, name):
        ecu = self.find(name)
        if ecu is None:
            return
        if ecu.ino_path or ecu.board:
            answer = QMessageBox.question(
                self,
                TITLE,
                f"Remove {name}? Its sketch link and board assignment are "
                "dropped; no file is deleted.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._commit([e for e in self.ecus if e.name != name])

    def unlink_ino(self, name):
        if self.find(name) is not None:
            self._update(name, ino_path=None)

    # --- sketches -------------------------------------------------------------
    def start_dir(self):
        """Where the sketch dialogs open: the last folder used, the workspace's,
        the Arduino sketchbook, Documents."""
        last = arduino_cli.settings().value(arduino_cli.LAST_DIR_SETTING, "")
        if last and os.path.isdir(last):
            return last
        if self.mw.workspace_path:
            return os.path.dirname(self.mw.workspace_path)
        docs = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation
        )
        sketchbook = os.path.join(docs, "Arduino")
        return sketchbook if os.path.isdir(sketchbook) else docs

    @staticmethod
    def _remember_dir(ino_path):
        """The folder that holds the sketch folder: the next sketch goes beside it."""
        arduino_cli.settings().setValue(
            arduino_cli.LAST_DIR_SETTING, os.path.dirname(os.path.dirname(ino_path))
        )

    def link_ino(self, name):
        ecu = self.find(name)
        if ecu is None:
            return
        start = os.path.dirname(ecu.ino_path) if ecu.ino_path else self.start_dir()
        path, _ = QFileDialog.getOpenFileName(
            self, f"Link a sketch to {name}", start, f"Arduino sketch (*{SKETCH_EXT})"
        )
        if not path:
            return
        path = os.path.abspath(path)
        problem = check_sketch(path)
        if problem:
            QMessageBox.warning(self, TITLE, f"Not linked to {name}:\n\n{problem}")
            return
        self._remember_dir(path)
        if path != ecu.ino_path:
            self._update(name, ino_path=path)

    def new_ino(self, name):
        """A clean sketch where the user says, linked and opened in the IDE.

        One save dialog, like the IDE's "Save sketch as": the folder and the
        sketch name (default: the ECU's). <folder>/<name>/<name>.ino is written
        by CANino itself, byte for byte what `arduino-cli sketch new` writes.
        """
        if self.find(name) is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            f"New sketch for {name}: choose its folder and name",
            os.path.join(self.start_dir(), name),
            "Arduino sketch folder (*)",
            "",
            QFileDialog.Option.DontConfirmOverwrite,
        )
        if not path:
            return
        parent, sketch_name = os.path.split(os.path.abspath(path))
        stem, ext = os.path.splitext(sketch_name)
        if ext.lower() == SKETCH_EXT:  # NAME.ino typed, or a main file picked
            sketch_name = stem
            if os.path.basename(parent) == stem:  # .../NAME/NAME.ino
                parent = os.path.dirname(parent)
        if not valid_sketch_name(sketch_name):
            QMessageBox.warning(
                self,
                TITLE,
                f"'{sketch_name}' is not a valid sketch name.\n\n{SKETCH_NAME_RULE}",
            )
            return
        target = sketch_path(parent, sketch_name)
        if os.path.exists(target):
            answer = QMessageBox.question(
                self,
                TITLE,
                f"{target}\nalready exists. Link this sketch to {name} instead?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            problem = check_sketch(target)
            if problem:
                QMessageBox.warning(self, TITLE, f"Not linked to {name}:\n\n{problem}")
                return
        else:
            try:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "x", encoding="utf-8", newline="\n") as f:
                    f.write(CLEAN_SKETCH)
            except OSError as e:
                log_exception(e)
                QMessageBox.critical(
                    self, TITLE, f"Cannot create the sketch:\n{target}\n\n{e}"
                )
                return
        self._remember_dir(target)
        self._update(name, ino_path=target)
        self._open(target)

    def open_ino(self, name):
        ecu = self.find(name)
        if ecu is None:
            return
        problem = check_sketch(ecu.ino_path)
        if problem:
            QMessageBox.warning(self, TITLE, problem)
            return
        self._open(ecu.ino_path)

    def _open(self, ino_path):
        ok, info = arduino_cli.open_in_ide(ino_path)
        if not ok:
            QMessageBox.warning(
                self,
                TITLE,
                f"{info}\n\nThe sketch is:\n{ino_path}\n\n"
                "Use 'Arduino IDE...' to choose the IDE.",
            )

    def choose_ide(self):
        current = arduino_cli.find_arduino_ide(arduino_cli.saved_ide())
        start = (
            os.path.dirname(current) if current else os.environ.get("ProgramFiles", "")
        )
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose the Arduino IDE", start, "Programs (*.exe)"
        )
        if path:
            arduino_cli.save_ide(os.path.abspath(path))
            self._update_ide_tooltip()
