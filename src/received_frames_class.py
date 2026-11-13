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

from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QHBoxLayout,
    QPushButton,
    QFileDialog,
    QStyle,
    QAbstractItemView,
    QMessageBox,
    QLabel,
    QLineEdit,
    QFrame,
    QHeaderView,
)
from PySide6.QtCore import QEvent, Qt, QTimer, Signal
import os
import time
import csv
from collections import deque
from datetime import datetime

from src.busload import frame_bits
from src.dbc_loader import decode_signal
from src.exceptions_logger import log_exception, log_throttled
from src.rx_model import (
    RxTableModel,
    RxFilterProxy,
    RX_COL_0_id,
    RX_COL_1_name,
    RX_COL_2_dlc,
    RX_COL_3_payload,
    RX_COL_4_count,
    RX_COL_5_period,
    RX_COL_6_min,
    RX_COL_7_max,
    RX_COL_8_dev_std,
    RX_COL_9_last_received,
)
from src.trace_log import TRACE_FORMATS, TraceLog

# The GUI thread drains the RX queue and refreshes the touched rows this often
RX_DRAIN_MS = 100
# Width of the filter box (px)
FILTER_WIDTH = 200
# Default width of the decoded panel's Value column (px)
DECODED_VALUE_WIDTH = 80

# File-dialog filters of Link Log: CANino's CSV first, then the traces (TODO 5.9)
LOG_FILTERS = ["RX statistics CSV (*.csv)"] + [
    f"{label} (*{ext})" for ext, label in TRACE_FORMATS.items()
]


class ReceivedFramesWindow(QWidget):
    # After each drain: {(frame_id, is_ext): latest payload} for the XMetro gauges
    frames_received = Signal(object)
    # After each drain: [(frame_id, is_ext, data, timestamp)], every received
    # frame of `sample_keys`, in arrival order, for the Signal Plots (TODO 7.10)
    samples_received = Signal(object)

    def __init__(self, dbc=None):
        super().__init__()
        self.dbc = dbc
        self._dbc_names = self._names_of(dbc)
        self._dbc_messages = self._messages_of(dbc)
        self.csv_path = None
        self.csv_file = None
        self.csv_writer = None
        # Trace file (.trc/.asc/.blf/.log): RX and own TX frames (TODO 5.9)
        self.trace = None
        self.log_active = False
        self.log_paused = False

        # Bits seen on the wire (received + own echoes) since the last
        # take_busload_bits(): at the nominal rate, at the CAN FD data rate
        self.busload_nominal_bits = 0
        self.busload_data_bits = 0
        # Frames seen since the last take_frame_counts(): received, own echoes
        self.frames_rx = 0
        self.frames_tx = 0
        # (frame_id, is_ext) of the frames a Signal Plot shows (set by MainWindow)
        self.sample_keys = frozenset()

        layout = QVBoxLayout()

        # --- Log button bar ---
        log_btn_layout = QHBoxLayout()
        # Link the log file: CSV statistics or a standard trace
        self.btn_link_csv = QPushButton("Link Log")
        self.btn_link_csv.setToolTip(
            "Link a log file:\n"
            ".csv - received frames with per-ID statistics\n"
            ".trc / .asc / .blf / .log - trace of every frame on the wire,\n"
            "received and transmitted, with hardware timestamps"
        )
        self.btn_link_csv.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DriveFDIcon)
        )
        self.btn_link_csv.setFixedSize(200, 30)
        self.btn_link_csv.setCheckable(True)

        # Start logging
        # Icon-only Start/Pause/Stop: the tooltip names what a click does now
        self.btn_start_log = QPushButton()
        self.btn_start_log.setToolTip("Start logging")
        self.btn_start_log.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay)
        )
        self.btn_start_log.setFixedSize(36, 30)

        # Pause logging
        self.btn_pause_log = QPushButton()
        self.btn_pause_log.setToolTip("Pause logging")
        self.btn_pause_log.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPause)
        )
        self.btn_pause_log.setFixedSize(36, 30)

        # Stop logging
        self.btn_stop_log = QPushButton()
        self.btn_stop_log.setToolTip("Stop logging")
        self.btn_stop_log.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_MediaStop)
        )
        self.btn_stop_log.setFixedSize(36, 30)

        # Clear the RX table
        self.btn_clear_table = QPushButton("Clear RX")
        self.btn_clear_table.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogResetButton)
        )
        self.btn_clear_table.setToolTip("Clear RX table")
        self.btn_clear_table.setFixedSize(95, 30)

        # Styles for buttons
        self.btn_start_log.setStyleSheet(
            """
            QPushButton {
                border: none; border-radius: 6px;
            }
            QPushButton:hover:enabled {
                background-color: #8C8C8C;
            }
            QPushButton:disabled {
                background-color: #3C3C3C; color: white; border: none; border-radius: 6px;
            }
        """
        )  # green border
        self.btn_pause_log.setStyleSheet(
            """
            QPushButton {
                border: none; border-radius: 6px;
            }
            QPushButton:hover:enabled {
                background-color: #8C8C8C;
            }
            QPushButton:disabled {
                background-color: #3C3C3C; color: white; border: none; border-radius: 6px;
            }
        """
        )  # blue border
        self.btn_stop_log.setStyleSheet(
            """
            QPushButton {
                border: none; border-radius: 6px;
            }
            QPushButton:hover:enabled {
                background-color: #8C8C8C;
            }
            QPushButton:disabled {
                background-color: #3C3C3C; color: white; border: none; border-radius: 6px;
            }
        """
        )  # red border

        self.btn_start_log.setEnabled(False)
        self.btn_pause_log.setEnabled(False)
        self.btn_stop_log.setEnabled(False)

        # Connect buttons
        self.btn_clear_table.clicked.connect(self.clear_rx_table)
        self.btn_link_csv.clicked.connect(self.link_csv_file)
        self.btn_start_log.clicked.connect(self.start_log)
        self.btn_pause_log.clicked.connect(self.pause_log)
        self.btn_stop_log.clicked.connect(self.stop_log)

        # --- Filter box: hides non-matching rows in the view only (TODO 5.12) ---
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText(
            "ID, name or payload substring - or id/mask, e.g. 0x100/0x700"
        )
        self.filter_edit.setToolTip(
            "Show only matching rows. Capture is not affected: the trace, the CSV "
            "and the statistics still see every frame.\n"
            "id/mask: 0x + hex digits = hexadecimal, digits only = decimal "
            "(0x100/0x700 = 256/1792)."
        )
        self.filter_edit.textChanged.connect(self._apply_filter)
        self.filter_edit.setFixedWidth(FILTER_WIDTH)

        # One control row, packed to the left: Clear RX | filter | log controls
        def separator():
            line = QFrame()
            line.setFrameShape(QFrame.Shape.VLine)
            line.setFrameShadow(QFrame.Shadow.Sunken)
            return line

        log_btn_layout.addWidget(self.btn_clear_table)
        log_btn_layout.addWidget(separator())
        log_btn_layout.addWidget(QLabel("Filter:"))
        log_btn_layout.addWidget(self.filter_edit)
        log_btn_layout.addWidget(separator())
        log_btn_layout.addWidget(self.btn_link_csv)
        log_btn_layout.addWidget(self.btn_start_log)
        log_btn_layout.addWidget(self.btn_pause_log)
        log_btn_layout.addWidget(self.btn_stop_log)
        log_btn_layout.addStretch(1)
        layout.addLayout(log_btn_layout)

        # --- RX table: model in arrival order, the proxy sorts + filters ---
        self.model = RxTableModel(self)
        self.model.set_names(self._dbc_names)
        self.proxy = RxFilterProxy(self)
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        # Column widths
        self.table.setColumnWidth(RX_COL_0_id, 100)  # e-536870911 fits (TODO 14.4)
        self.table.setColumnWidth(RX_COL_1_name, 100)
        self.table.setColumnWidth(RX_COL_2_dlc, 50)
        self.table.setColumnWidth(RX_COL_3_payload, 200)
        self.table.setColumnWidth(RX_COL_4_count, 70)
        self.table.setColumnWidth(RX_COL_5_period, 80)
        self.table.setColumnWidth(RX_COL_6_min, 80)
        self.table.setColumnWidth(RX_COL_7_max, 80)
        self.table.setColumnWidth(RX_COL_8_dev_std, 100)
        self.table.setColumnWidth(RX_COL_9_last_received, 140)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(RX_COL_0_id, Qt.SortOrder.AscendingOrder)

        # --- Decoded-signal panel: the selected row's DBC signals (TODO 5.11) ---
        self.decoded = QTableWidget(0, 3)
        self.decoded.setHorizontalHeaderLabels(["Signal", "Value", "Unit"])
        self.decoded.verticalHeader().setVisible(False)
        self.decoded.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        # Every column is user-resizable, but together they always fill the
        # panel exactly (no blank space, no scrolling): an inner edge moves like
        # a splitter, the right wall is fixed, Signal absorbs a panel resize.
        # Defaults: Unit fits its header text, Value is DECODED_VALUE_WIDTH
        header = self.decoded.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        margin = self.style().pixelMetric(QStyle.PixelMetric.PM_HeaderMargin)
        self._decoded_unit_width = (
            header.fontMetrics().horizontalAdvance("Unit") + 2 * margin
        )
        header.setMinimumSectionSize(
            min(header.minimumSectionSize(), self._decoded_unit_width)
        )
        self.decoded.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._decoded_fitting = False
        self.decoded.setColumnWidth(1, DECODED_VALUE_WIDTH)
        self.decoded.setColumnWidth(2, self._decoded_unit_width)
        header.sectionResized.connect(self._decoded_section_resized)
        self.decoded.viewport().installEventFilter(self)
        self._fit_decoded_columns()
        self.decoded.setToolTip(
            "DBC signals of the selected RX row, decoded from its latest payload. "
            "Load a DBC to populate it."
        )
        self.table.selectionModel().selectionChanged.connect(self._update_decoded)
        # Not in this layout: the main window shows it in a side dock

        layout.addWidget(self.table)
        self.setLayout(layout)

        # Filled by the RX thread, emptied by the GUI thread: deque append and
        # popleft are atomic, so the RX thread never waits on the GUI (TODO 1.8)
        self._queue = deque()

        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self.drain)
        self.refresh_timer.start(RX_DRAIN_MS)

    def take_busload_bits(self):
        """(nominal-rate bits, data-rate bits) since the last call; resets them."""
        self.drain()
        bits = (self.busload_nominal_bits, self.busload_data_bits)
        self.busload_nominal_bits = self.busload_data_bits = 0
        return bits

    def take_frame_counts(self):
        """(received, own-echo) frame counts since the last call; resets them."""
        counts = (self.frames_rx, self.frames_tx)
        self.frames_rx = self.frames_tx = 0
        return counts

    def clear_rx_table(self):
        self._queue.clear()
        self.model.clear()
        self.decoded.setRowCount(0)

    def write_label(self, timestamp, action, mode, label):
        """Tag an attack boundary in the active trace (TODO 13.2). A no-op
        unless a trace is open and logging (the CSV stats log is not tagged).
        Called from the GUI thread; drains first so the marker sits after the
        frames already captured."""
        if self.trace is None or not self.log_active or self.log_paused:
            return
        self.drain()
        try:
            self.trace.log_label(timestamp, action, mode, label)
        except Exception as e:
            log_throttled("Label", e)

    def push_frame(
        self,
        frame_id: int,
        data: bytes,
        dlc: int = None,
        is_fd: bool = False,
        timestamp: float = None,
        is_ext: bool = False,
        brs: bool = None,
        is_echo: bool = False,
    ):
        """RX-thread callback: queue the frame, nothing else (TODO 1.8).

        `timestamp` is the PCAN hardware time. Frames are keyed by (ID, is_ext):
        standard 0x123 and extended 0x00000123 are different frames (TODO 1.7).
        `is_echo` marks a frame this channel transmitted: it only counts for
        the busload. `brs` (bit-rate switch) defaults to `is_fd`.
        """
        self._queue.append(
            (
                frame_id,
                data,
                dlc,
                is_fd,
                time.time() if timestamp is None else timestamp,
                bool(is_ext),
                is_fd if brs is None else brs,
                is_echo,
            )
        )

    @property
    def log_open(self) -> bool:
        return self.csv_file is not None or self.trace is not None

    def drain(self):
        """GUI thread: statistics, busload, log file and the touched rows."""
        queue = self._queue
        n = len(queue)  # frames arriving meanwhile wait for the next drain
        if not n:
            return
        model = self.model
        logging_on = self.log_active and not self.log_paused
        writer = self.csv_writer if logging_on else None
        trace = self.trace if logging_on else None
        latest = {}
        sample_keys = self.sample_keys
        samples = []
        nominal_bits = data_bits = 0
        frames_rx = frames_tx = 0
        for _ in range(n):
            frame_id, data, dlc, is_fd, timestamp, is_ext, brs, is_echo = (
                queue.popleft()
            )
            data = bytes(data)
            nominal, data_rate = frame_bits(frame_id, data, is_fd, is_ext, brs)
            nominal_bits += nominal
            data_bits += data_rate
            if trace is not None:
                try:
                    trace.write(frame_id, data, is_fd, timestamp, is_ext, brs, is_echo)
                except Exception as e:
                    log_throttled("Trace", e)
            if is_echo:  # own frame on the wire: busload only
                frames_tx += 1
                continue
            frames_rx += 1
            dlc = max(0, min(int(len(data) if dlc is None else dlc), 64))
            row = model.row_for(frame_id, is_ext)
            row.add(data, dlc, timestamp)
            key = (frame_id, is_ext)
            latest[key] = data
            if sample_keys and key in sample_keys:
                samples.append((frame_id, is_ext, data, timestamp))
            if writer is not None:
                self._log_row(writer, row, timestamp)
        self.busload_nominal_bits += nominal_bits
        self.busload_data_bits += data_bits
        self.frames_rx += frames_rx
        self.frames_tx += frames_tx
        model.commit()
        if writer is not None:
            try:
                self.csv_file.flush()
            except Exception as e:
                log_throttled("CSV", e)
        if trace is not None:
            try:
                trace.flush()
            except Exception as e:
                log_throttled("Trace", e)
        if samples:
            self.samples_received.emit(samples)
        self.frames_received.emit(latest)
        # Refresh the decoded panel if the selected row just got a new payload
        if self._dbc_messages and self.decoded.rowCount():
            row = self._selected_row()
            if row is not None and (row.frame_id, row.is_ext) in latest:
                self._update_decoded()

    @staticmethod
    def _names_of(dbc):
        """(frame_id, is_ext) -> message name.

        cantools' get_message_by_frame_id() keeps one message per number, so a
        DBC with both std 0x123 and ext 0x123 would name one after the other.
        """
        db = getattr(dbc, "db", None)
        return {
            (m.frame_id, bool(m.is_extended_frame)): m.name
            for m in getattr(db, "messages", [])
        }

    @staticmethod
    def _messages_of(dbc):
        """(frame_id, is_ext) -> DBCMessage, for decoding the signal panel."""
        return {
            (m.frame_id, bool(m.is_extended_frame)): m
            for m in getattr(dbc, "messages", [])
        }

    def set_dbc(self, dbc):
        self.dbc = dbc
        self._dbc_names = self._names_of(dbc)
        self._dbc_messages = self._messages_of(dbc)
        self.model.set_names(self._dbc_names)  # rows already listed too (TODO 5.7)
        self._update_decoded()

    def _apply_filter(self, text):
        self.proxy.set_query(text)

    def set_id_format(self, fmt):
        """View -> CAN ID format (TODO 14.4): the ID column, and the substring
        filter, which matches the IDs as shown."""
        self.model.set_id_format(fmt)
        self.proxy.invalidateFilter()

    def _selected_row(self):
        """The source RxRow of the selected view row, or None."""
        indexes = self.table.selectionModel().selectedRows()
        if not indexes:
            return None
        src = self.proxy.mapToSource(indexes[0])
        return self.model.row_at(src.row())

    def _update_decoded(self, *args):
        """Fill the decoded panel from the selected row's latest payload (TODO 5.11)."""
        row = self._selected_row()
        msg = self._dbc_messages.get((row.frame_id, row.is_ext)) if row else None
        signals = msg.signals if msg else []
        self.decoded.setRowCount(len(signals))
        for i, sig in enumerate(signals):
            try:
                value = decode_signal(row.data, sig)
            except Exception:
                value = None
            label = (getattr(sig, "choices", None) or {}).get(
                int(value) if value is not None else None
            )
            shown = (
                label if label is not None else ("-" if value is None else f"{value:g}")
            )
            for col, text in enumerate((sig.name, shown, sig.unit or "")):
                self.decoded.setItem(i, col, QTableWidgetItem(text))

    def _set_decoded_widths(self, widths):
        """Apply decoded-panel column widths without re-entering the drag handler."""
        self._decoded_fitting = True
        try:
            for col, width in enumerate(widths):
                self.decoded.setColumnWidth(col, width)
        finally:
            self._decoded_fitting = False

    def _fit_decoded_columns(self):
        """Make the decoded-panel columns fill the viewport exactly: Signal takes
        the slack; a deficit beyond its minimum goes to Value, then Unit."""
        minimum = self.decoded.horizontalHeader().minimumSectionSize()
        widths = [self.decoded.columnWidth(col) for col in range(3)]
        slack = self.decoded.viewport().width() - sum(widths)
        for col in range(3):
            widths[col] = max(widths[col] + slack, minimum)
            slack = self.decoded.viewport().width() - sum(widths)
            if slack >= 0:
                break
        self._set_decoded_widths(widths)

    def _decoded_section_resized(self, col, old, new):
        """A column edge dragged by the user: the column to its right gives or
        takes the difference (splitter-like); the right wall does not move."""
        if self._decoded_fitting:
            return
        minimum = self.decoded.horizontalHeader().minimumSectionSize()
        widths = [self.decoded.columnWidth(c) for c in range(3)]
        if col < 2:
            # Do not squeeze the neighbour below the minimum
            room = widths[col + 1] - minimum
            grow = min(new - old, room)
            widths[col] = old + grow
            widths[col + 1] -= grow
        else:
            widths[col] = old
        self._set_decoded_widths(widths)
        self._fit_decoded_columns()

    def eventFilter(self, obj, event):
        """Keep the decoded-panel columns filling the panel while it is resized."""
        if obj is self.decoded.viewport() and event.type() == QEvent.Type.Resize:
            self._fit_decoded_columns()
        return super().eventFilter(obj, event)

    def _show_log_name(self, path):
        """Link Log button: the linked file's name (green), like a linked script."""
        btn = self.btn_link_csv
        btn.setStyleSheet("background-color: #4CAF50; color: white;")
        btn.setToolTip(f"Log file: {path}\nClick to link another file.")
        btn.setText(
            btn.fontMetrics().elidedText(
                os.path.basename(path), Qt.TextElideMode.ElideMiddle, btn.width() - 40
            )
        )

    def link_csv_file(self):
        path, selected = QFileDialog.getSaveFileName(
            self, "Select log file", "", ";;".join(LOG_FILTERS)
        )
        if path:
            if os.path.splitext(path)[1].lower() not in (".csv", *TRACE_FORMATS):
                # Typed without a known extension: take the selected filter's
                ext = selected.rsplit("*", 1)[-1].rstrip(")") if selected else ""
                path += ext if ext in (".csv", *TRACE_FORMATS) else ".csv"
            if self.log_open:
                self.stop_log()  # the previous file is finished first
            self.csv_path = path
            self._show_log_name(path)

            self.btn_start_log.setToolTip("Start logging")

            self.btn_start_log.setEnabled(True)
            self.btn_pause_log.setEnabled(False)
            self.btn_stop_log.setEnabled(False)

            self.btn_start_log.setStyleSheet(
                """
                QPushButton {
                    background-color: #3C3C3C; color: white; border: 2px solid #388E3C; border-radius: 6px;
                }
                QPushButton:hover:enabled {
                    background-color: #8C8C8C;
                }
            """
            )  # green border
            self.btn_pause_log.setStyleSheet(
                """
                QPushButton {
                    background-color: #3C3C3C; color: white; border: none; border-radius: 6px;
                }
            """
            )  # blue border
            self.btn_stop_log.setStyleSheet(
                """
                QPushButton {
                    background-color: #3C3C3C; color: white; border: none; border-radius: 6px;
                }
            """
            )  # red border

            self.log_active = False
            self.log_paused = False

    @staticmethod
    def _log_row(writer, row, timestamp):
        """One CSV line for the frame just added to `row`, with its own time
        (PCAN hardware clock, a constant offset from the PC clock; TODO 5.3/5.4)."""
        try:
            std_dev = row.std_dev()
            writer.writerow(
                [
                    datetime.fromtimestamp(timestamp).strftime("%Y-%m-%dT%H:%M:%S.%f"),
                    row.id_text,
                    row.name,
                    row.dlc,
                    row.payload_text(),
                    row.count,
                    f"{row.avg:.1f}" if row.avg else "-",
                    f"{std_dev:.1f}" if std_dev else "-",
                ]
            )
        except Exception as e:
            log_throttled("CSV", e)

    def start_log(self):  # start logging, open the log file
        if not self.csv_path:
            return
        # Frames queued before the click are not part of the log
        self.drain()
        # After a Stop the file starts over
        if TraceLog.is_trace(self.csv_path):
            if self.trace is None:
                try:
                    self.trace = TraceLog(self.csv_path)
                except Exception as e:
                    log_exception(e)
                    QMessageBox.warning(
                        self, "Log file", f"Cannot open {self.csv_path}:\n{e}"
                    )
                    return
        elif not self.log_active or not self.csv_file:
            self.csv_file = open(self.csv_path, "w", newline="", encoding="utf-8")
            self.csv_writer = csv.writer(self.csv_file)
            self.csv_writer.writerow(
                [
                    "Timestamp",
                    "ID",
                    "Name",
                    "DLC",
                    "Payload",
                    "Count",
                    "Period (ms)",
                    "Std.Dev (ms)",
                ]
            )

        self.log_active = True
        self.log_paused = False

        self.btn_start_log.setToolTip("Logging active")
        self.btn_pause_log.setToolTip("Pause logging")
        self.btn_stop_log.setToolTip("Stop logging")

        self.btn_start_log.setEnabled(False)
        self.btn_start_log.setStyleSheet(
            """
            QPushButton {
                background-color: #488E3C; color: white; border: 2px solid #388E3C; border-radius: 6px;
            }
        """
        )  # green border

        self.btn_pause_log.setEnabled(True)
        self.btn_pause_log.setStyleSheet(
            """
            QPushButton {
                background-color: #3C3C3C; color: white; border: 2px solid #1565C0; border-radius: 6px;
            }
            QPushButton:hover:enabled {
                background-color: #8C8C8C;
            }
        """
        )  # blue border

        self.btn_stop_log.setEnabled(True)
        self.btn_stop_log.setStyleSheet(
            """
            QPushButton {
                background-color: #3C3C3C; color: white; border: 2px solid #B71C1C; border-radius: 6px;
            }
            QPushButton:hover:enabled {
                background-color: #8C8C8C;
            }
        """
        )  # red border

    def pause_log(self):  # pause logging, keep the file open
        if self.log_active:
            self.drain()  # frames received before the click are logged
            self.log_paused = True

            self.btn_start_log.setToolTip("Resume logging")
            self.btn_pause_log.setToolTip("Logging paused")
            self.btn_stop_log.setToolTip("Stop logging")

            self.btn_start_log.setEnabled(True)
            self.btn_start_log.setStyleSheet(
                """
                QPushButton {
                    background-color: #3C3C3C; color: white; border: 2px solid #388E3C; border-radius: 6px;
                }
                QPushButton:hover:enabled {
                    background-color: #8C8C8C;
                }
            """
            )  # green border

            self.btn_pause_log.setEnabled(False)
            self.btn_pause_log.setStyleSheet(
                """
                QPushButton {
                    background-color: #1565C0; color: white; border: 2px solid #1565C0; border-radius: 6px;
                }
            """
            )  # blue border and fill

            self.btn_stop_log.setEnabled(True)
            self.btn_stop_log.setStyleSheet(
                """
                QPushButton {
                    background-color: #3C3C3C; color: white; border: 2px solid #B71C1C; border-radius: 6px;
                }
                QPushButton:hover:enabled {
                    background-color: #8C8C8C;
                }
            """
            )
            # The file stays open

    def stop_log(self):  # stop logging, close the file
        self.drain()  # frames received before the click are logged
        self.log_active = False
        self.log_paused = False

        self.btn_start_log.setToolTip("Restart logging (the file starts over)")
        self.btn_pause_log.setToolTip("Pause logging")
        self.btn_stop_log.setToolTip("Logging stopped")

        self.btn_start_log.setEnabled(True)
        self.btn_start_log.setStyleSheet(
            """
            QPushButton {
                background-color: #3C3C3C; color: white; border: 2px solid #388E3C; border-radius: 6px;
            }
            QPushButton:hover:enabled {
                background-color: #8C8C8C;
            }
        """
        )  # green border

        self.btn_pause_log.setEnabled(False)
        self.btn_pause_log.setStyleSheet(
            """
            QPushButton {
                background-color: #3C3C3C; color: white; border: none; border-radius: 6px;
            }
        """
        )  # blue border

        self.btn_stop_log.setEnabled(False)
        self.btn_stop_log.setStyleSheet(
            """
            QPushButton {
                background-color: #B71C1C; color: white; border: 2px solid #B71C1C; border-radius: 6px;
            }
        """
        )  # red border and fill

        if self.csv_file:
            self.csv_file.close()
            self.csv_file = None
            self.csv_writer = None
        if self.trace is not None:
            trace, self.trace = self.trace, None
            try:
                trace.close()
            except Exception as e:
                log_exception(e)
