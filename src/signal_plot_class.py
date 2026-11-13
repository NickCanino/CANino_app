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
"""Signal time plots (TODO 7.7): a scrolling line chart of DBC signals.

A separate window, like XMetro. Each added signal is a QtCharts line series fed
with every received and transmitted frame that carries it (TODO 7.10), each
value at its own frame time; the X axis is time in seconds, kept to the last
`window` seconds. QtCharts ships with PySide6, so no extra dependency is added.

The X axis is labelled with the computer's local clock (hh:mm:ss): it starts at
the first sample's time and has a label on every multiple of 5 s of the clock
(a wider multiple when 5 s labels would overlap), drawn as a solid grid line.
Between them a thin dashed line marks every second (a wider sub-step when 1 s
lines would crowd), the same dashed pen as the Y grid. Internally X stays in
seconds since that first sample, so the values keep their precision.

The line is drawn from time buckets (M4 decimation): the window is split into
PLOT_BUCKETS slots and each slot draws its first, lowest, highest and last
sample. A polyline through those covers the same pixels as one through every
sample, so no spike is lost, while Qt holds at most ~4 points per slot at any
frame rate (redrawing every point of a 1 ms signal costs tens of ms a refresh).

Anomaly intervals (TODO 7.11): a TX script may label its frames (TODO 3.17);
each run of equally labelled frames of a plotted frame ID is an interval, from
its first to its last labelled sample, painted over the plot area as a red band
with a line at the onset and the label at the top.

The Clear button (TODO 7.14) empties the traces and restarts the time axis at
the next sample; the plotted signals stay selected.

One line per source (TODO 7.15): a frame ID can be both transmitted by CANino
and received from another node. Its TX and RX samples are separate lines in
the signal's colour, TX thick and RX thin and lighter, each created at its
source's first sample; one line through both zig-zagged between the two sources (their
clocks differ by tens of ms) and filled the plot as a solid band. Clicking a
legend entry hides or shows that line.
"""

import math
import os
import time
from bisect import bisect_left
from datetime import datetime

from PySide6.QtCharts import (
    QCategoryAxis,
    QChart,
    QChartView,
    QLegend,
    QLineSeries,
    QValueAxis,
)
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from src.dbc_loader import decode_signal
from src.utils import format_can_id, resource_path

# Time slots across the window (about one per pixel of a full-HD plot)
PLOT_BUCKETS = 1500
# Raw samples kept per series, to re-bucket when the window changes: a memory cap
MAX_SAMPLES = 200_000

# Anomaly bands (TODO 7.11): fill, onset line + label, narrowest band (px)
ANOMALY_FILL = QColor(229, 57, 53, 70)
ANOMALY_LINE = QColor(239, 83, 80)
ANOMALY_MIN_PX = 2.0

# Clock labels on the X axis: every 5 s, or the first wider step whose labels
# are at least TICK_MIN_GAP_PX apart beyond their own width
TICK_STEPS_S = (5, 10, 15, 30, 60, 120, 300, 600)
TICK_MIN_GAP_PX = 16
TIME_TITLE = "Time (hh:mm:ss)"
# Dashed sub-grid between the clock labels (every second, or the first wider
# sub-step that divides the label step and keeps the lines MINOR_MIN_PX apart);
# the Y grid lines use the same pen
MINOR_STEPS_S = (1, 2, 5, 10, 30, 60, 120)
MINOR_MIN_PX = 20
MINOR_GRID_COLOR = QColor(134, 135, 140, 110)  # the dark theme's grid, dimmed
MINOR_GRID_DASH = [3, 4]  # dash, gap (in pen widths)

# Where a sample comes from (TODO 7.15): each source is its own line
SOURCE_TX = "TX"  # sent by CANino: TX table, Send Now, replay
SOURCE_RX = "RX"  # received from another node (never our own echoes)
# The dark theme's series colours, in its order: a signal's lines share one
SERIES_COLORS = tuple(
    QColor(c) for c in ("#38ad6b", "#3c84a7", "#eb8817", "#7b7f8c", "#bf593e")
)
# TX line: the signal's colour; RX line: thinner, in a lighter tint. Not a
# dashed RX pen: Qt strokes every dash, so a noisy or densely decimated line
# (a vertical stroke per pixel column) took ~1 s per redraw at 2,000 points
# against ~12 ms solid (offscreen, 1600 x 800); a smooth one stays cheap.
LINE_WIDTH = 2.0
RX_LINE_WIDTH = 1.0
RX_LIGHTER = 140  # QColor.lighter() factor (%)
HIDDEN_ALPHA = 0.35  # legend text of a hidden line


def minor_grid_pen():
    pen = QPen(MINOR_GRID_COLOR, 1)
    pen.setCosmetic(True)
    pen.setDashPattern(MINOR_GRID_DASH)
    return pen


def tick_times(t_lo, t_hi, step):
    """Clock times (epoch s) of the multiples of `step` in [t_lo, t_hi]."""
    k = math.ceil(t_lo / step)
    ticks = []
    while k * step <= t_hi:
        ticks.append(k * step)
        k += 1
    return ticks


def clock_label(t):
    """Local time of an epoch timestamp as hh:mm:ss."""
    return datetime.fromtimestamp(t).strftime("%H:%M:%S")


class Bucket:
    """One time slot of a series, reduced to the samples that draw it."""

    __slots__ = ("idx", "first", "low", "high", "last", "n_pts")

    def __init__(self, idx, x, y):
        self.idx = idx  # slot number: int(x // slot width)
        self.first = self.low = self.high = self.last = (x, y)
        self.n_pts = 0  # points of this slot now in the QLineSeries

    def add(self, x, y):
        self.last = (x, y)
        if y < self.low[1]:
            self.low = (x, y)
        elif y > self.high[1]:
            self.high = (x, y)

    def points(self):
        """First, lowest, highest and last sample in time order, each once."""
        return [
            QPointF(x, y)
            for x, y in sorted({self.first, self.low, self.high, self.last})
        ]


class Anomaly:
    """One labelled interval of a frame: its first..last labelled sample (plot s)."""

    __slots__ = ("start", "end", "label", "open")

    def __init__(self, t, label):
        self.start = self.end = t
        self.label = label
        self.open = True  # the latest sample of the frame carried this label


class AnomalyChartView(QChartView):
    """A QChartView that paints the anomaly intervals over the plot area, and
    the dashed sub-grid between the clock labels under everything else.

    Painted by the view rather than as chart series: no legend entries, no
    effect on the axes, and the bands scroll with the X axis for free. Band
    and onset line go in drawBackground, under the curves (a one-frame spike
    sits exactly on its onset line); the chart's own background is moved to
    the view so it does not cover them. The label goes on top.
    """

    def __init__(self, chart, axis_x, bands, minor_xs=lambda: []):
        super().__init__(chart)
        self._axis_x = axis_x
        self._bands = bands  # () -> [(start, end, text)] in plot seconds
        self._minor_xs = minor_xs  # () -> [x] of the dashed sub-grid lines
        self._minor_pen = minor_grid_pen()
        self.setBackgroundBrush(chart.backgroundBrush())
        chart.setBackgroundVisible(False)

    def _plot_frame(self):
        """(plot area in scene coordinates, X at its left edge, px per second)
        or None while the chart is not laid out."""
        chart = self.chart()
        area = chart.mapRectToScene(chart.plotArea())
        lo, hi = self._axis_x.min(), self._axis_x.max()
        if hi <= lo or area.width() <= 0:
            return None
        return area, lo, area.width() / (hi - lo)

    def _layout(self):
        """(bands, plot area, X at its left edge, px per second) or None."""
        bands = self._bands()
        frame = self._plot_frame() if bands else None
        return None if frame is None else (bands, *frame)

    def drawBackground(self, painter, rect):
        super().drawBackground(painter, rect)
        frame = self._plot_frame()
        if frame is None:
            return
        area, lo, scale = frame
        painter.save()
        painter.setClipRect(area)
        painter.setPen(self._minor_pen)
        for x in self._minor_xs():
            px = area.left() + (x - lo) * scale
            painter.drawLine(QPointF(px, area.top()), QPointF(px, area.bottom()))
        bands = self._bands()
        painter.setPen(QPen(ANOMALY_LINE, 1.5))
        for start, end, _ in bands:
            x0 = area.left() + (start - lo) * scale
            width = max((end - start) * scale, ANOMALY_MIN_PX)
            painter.fillRect(QRectF(x0, area.top(), width, area.height()), ANOMALY_FILL)
            painter.drawLine(QPointF(x0, area.top()), QPointF(x0, area.bottom()))
        painter.restore()

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        layout = self._layout()
        if layout is None:
            return
        bands, area, lo, scale = layout
        painter.save()
        painter.setClipRect(area)
        painter.setPen(ANOMALY_LINE)
        for start, _, text in bands:
            x0 = area.left() + (start - lo) * scale
            painter.drawText(QPointF(x0 + 4, area.top() + 14), text)
        painter.restore()


class PlottedSignal:
    """One signal the user added: the (frame_id, is_ext) it reads, its colour,
    and its lines by source (TODO 7.15), each made at its first sample."""

    __slots__ = ("frame_id", "is_ext", "signal", "label", "color", "lines")

    def __init__(self, frame_id, is_ext, signal, label, color):
        self.frame_id = frame_id
        self.is_ext = is_ext
        self.signal = signal
        self.label = label
        self.color = color
        self.lines = {}  # SOURCE_TX / SOURCE_RX -> PlotSeries

    def key(self):
        return (self.frame_id, self.is_ext)


class PlotSeries:
    """One drawn line: the samples of a plotted signal from one source.

    `xs`/`ys` hold every sample in the window (raw, up to MAX_SAMPLES); the
    series holds the points of `buckets`, `count` of them, so trimming and the
    Y range never read the points back from Qt. One source's samples come in
    time order, which the slots and the trim rely on.
    """

    __slots__ = ("series", "owner", "source", "xs", "ys", "buckets", "count")

    def __init__(self, series, owner, source):
        self.series = series
        self.owner = owner  # the PlottedSignal
        self.source = source
        self.xs = []
        self.ys = []
        self.buckets = []
        self.count = 0


class SignalPlotWindow(QWidget):
    # The set of plotted frames changed: the RX drain and the TX thread collect
    # every sample of these frames only (keys())
    keys_changed = Signal()

    def __init__(self, dbc_loader):
        super().__init__()
        name = os.path.basename(getattr(dbc_loader, "dbc_filename", "") or "")
        self.setWindowTitle(f"Signal Plot - {name}" if name else "Signal Plot")
        self.setWindowIcon(QIcon(resource_path("resources/figures/app_logo.ico")))
        self.setMinimumSize(700, 450)

        self.dbc = dbc_loader
        self.plotted = []  # list[PlottedSignal], in the order added
        self.lines = []  # list[PlotSeries] of every plotted signal, as made
        self._t0 = None  # frame time of the first fed sample: X = 0
        self._ticks = None  # (step, tick times) now on the X axis
        self._minor_step = None  # s between the dashed sub-grid lines, or None
        self._t_last = 0.0  # X of the newest sample: the axis ends there
        # (frame_id, is_ext) -> [Anomaly] in time order (TODO 7.11)
        self.anomalies = {}

        layout = QVBoxLayout(self)

        # --- controls ---
        controls = QHBoxLayout()
        self.cb_messages = QComboBox()
        self.cb_messages.setToolTip("DBC message whose frames carry the signal.")
        self.cb_signals = QComboBox()
        self.cb_signals.setToolTip("Signal to plot over time.")
        self.btn_add = QPushButton("Add")
        self.btn_add.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogApplyButton)
        )
        self.btn_add.setToolTip("Plot the selected signal.")
        self.btn_add.clicked.connect(self.add_selected)
        self.cb_active = QComboBox()
        self.cb_active.setMinimumWidth(220)
        self.cb_active.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.cb_active.setToolTip("Plotted signals.")
        self.btn_remove = QPushButton("Remove")
        self.btn_remove.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_TrashIcon)
        )
        self.btn_remove.setToolTip("Stop plotting the selected signal.")
        self.btn_remove.clicked.connect(self.remove_selected)
        self.btn_clear = QPushButton("Clear")
        self.btn_clear.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogResetButton)
        )
        self.btn_clear.setToolTip(
            "Clear the plotted traces. The selected signals stay in the plot."
        )
        self.btn_clear.clicked.connect(self.clear_traces)
        self.sp_window = QSpinBox()
        self.sp_window.setRange(2, 600)
        self.sp_window.setValue(30)
        self.sp_window.setSuffix(" s")
        self.sp_window.setToolTip("How many seconds of history to keep on screen.")
        controls.addWidget(QLabel("Message:"))
        controls.addWidget(self.cb_messages)
        controls.addWidget(QLabel("Signal:"))
        controls.addWidget(self.cb_signals)
        controls.addWidget(self.btn_add)
        controls.addStretch(1)
        controls.addWidget(QLabel("Window:"))
        controls.addWidget(self.sp_window)
        controls.addWidget(self.cb_active)
        controls.addWidget(self.btn_remove)
        controls.addWidget(self.btn_clear)
        layout.addLayout(controls)

        # --- chart ---
        self.chart = QChart()
        self.chart.setTheme(QChart.ChartTheme.ChartThemeDark)
        legend = self.chart.legend()
        legend.setVisible(True)
        # A short stroke in the line's pen: thick TX, thin and lighter RX
        legend.setMarkerShape(QLegend.MarkerShape.MarkerShapeFromSeries)
        # A category axis = labels at chosen values: the clock ticks
        self.axis_x = QCategoryAxis()
        self.axis_x.setLabelsPosition(
            QCategoryAxis.AxisLabelsPosition.AxisLabelsPositionOnValue
        )
        self.axis_x.setTitleText(TIME_TITLE)
        self.axis_y = QValueAxis()
        self.axis_y.setTitleText("Value")
        self.chart.addAxis(self.axis_x, Qt.AlignmentFlag.AlignBottom)
        self.chart.addAxis(self.axis_y, Qt.AlignmentFlag.AlignLeft)
        self.axis_y.setGridLinePen(minor_grid_pen())  # after addAxis: the theme
        self.axis_x.setRange(0, self.sp_window.value())
        self.axis_y.setRange(0, 1)
        self.view = AnomalyChartView(
            self.chart, self.axis_x, self.anomaly_bands, self.minor_grid_xs
        )
        # The clock-label step depends on the plot width
        self.chart.plotAreaChanged.connect(self._update_ticks)
        self.view.setRenderHint(QPainter.RenderHint.Antialiasing)
        layout.addWidget(self.view)

        self._fill_messages()
        self.cb_messages.currentIndexChanged.connect(self._fill_signals)
        self._fill_signals()
        self._bucket_w = self.sp_window.value() / PLOT_BUCKETS  # slot width (s)
        self.sp_window.valueChanged.connect(self._window_changed)

    # --- DBC combos ---

    def _messages(self):
        return [m for m in getattr(self.dbc, "messages", []) if m.signals]

    def _fill_messages(self):
        self.cb_messages.blockSignals(True)
        self.cb_messages.clear()
        for msg in self._messages():
            label = f"{msg.name} ({format_can_id(msg.frame_id, msg.is_extended_frame)})"
            self.cb_messages.addItem(label, (msg.frame_id, msg.is_extended_frame))
        self.cb_messages.blockSignals(False)

    def _fill_signals(self):
        self.cb_signals.clear()
        msg = self._current_message()
        for sig in msg.signals if msg else []:
            self.cb_signals.addItem(sig.name)

    def _current_message(self):
        idx = self.cb_messages.currentIndex()
        msgs = self._messages()
        return msgs[idx] if 0 <= idx < len(msgs) else None

    # --- series ---

    def add_selected(self):
        msg = self._current_message()
        if msg is None:
            return
        sig_name = self.cb_signals.currentText()
        sig = next((s for s in msg.signals if s.name == sig_name), None)
        if sig is None:
            return
        label = f"{sig.name} @ {format_can_id(msg.frame_id, msg.is_extended_frame)}"
        if any(p.label == label for p in self.plotted):
            return  # already plotted
        plotted = PlottedSignal(
            msg.frame_id, bool(msg.is_extended_frame), sig, label, self._next_color()
        )
        self.plotted.append(plotted)
        self.cb_active.addItem(label)
        self.keys_changed.emit()

    def _next_color(self):
        """The first theme colour no plotted signal uses (they repeat past 5)."""
        used = {p.color.rgb() for p in self.plotted}
        free = [c for c in SERIES_COLORS if c.rgb() not in used]
        return (
            free[0] if free else SERIES_COLORS[len(self.plotted) % len(SERIES_COLORS)]
        )

    def _add_line(self, plotted, source):
        """The line of `plotted` for `source`, made at that source's first sample:
        the signal's colour for TX, thinner and lighter for RX (TODO 7.15)."""
        series = QLineSeries()
        series.setName(f"{plotted.label} · {source}")
        self.chart.addSeries(series)
        series.attachAxis(self.axis_x)
        series.attachAxis(self.axis_y)
        if source == SOURCE_RX:
            pen = QPen(plotted.color.lighter(RX_LIGHTER), RX_LINE_WIDTH)
        else:
            pen = QPen(plotted.color, LINE_WIDTH)
        series.setPen(pen)  # after addSeries: the theme sets its own
        line = PlotSeries(series, plotted, source)
        plotted.lines[source] = line
        self.lines.append(line)
        for marker in self.chart.legend().markers(series):
            marker.clicked.connect(lambda line=line: self.toggle_line(line))
        return line

    def toggle_line(self, line):
        """Hide or show one line (a click on its legend entry); Y fits the
        visible lines. Its legend entry stays, struck out and dimmed."""
        visible = not line.series.isVisible()
        line.series.setVisible(visible)
        for marker in self.chart.legend().markers(line.series):
            marker.setVisible(True)  # Qt hides the entry with its series
            font = marker.font()
            font.setStrikeOut(not visible)
            marker.setFont(font)
            color = QColor(marker.labelBrush().color())
            color.setAlphaF(1.0 if visible else HIDDEN_ALPHA)
            marker.setLabelBrush(QBrush(color))
        self._rescale(self._t_last)

    def _drop_lines(self, plotted):
        for line in plotted.lines.values():
            self.chart.removeSeries(line.series)
            self.lines.remove(line)
        plotted.lines.clear()

    def remove_selected(self):
        label = self.cb_active.currentText()
        plotted = next((p for p in self.plotted if p.label == label), None)
        if plotted is None:
            return
        self._drop_lines(plotted)
        self.plotted.remove(plotted)
        self.cb_active.removeItem(self.cb_active.currentIndex())
        keys = self.keys()
        self.anomalies = {k: v for k, v in self.anomalies.items() if k in keys}
        self.view.viewport().update()
        self.keys_changed.emit()

    def clear(self):
        for plotted in self.plotted:
            self._drop_lines(plotted)
        self.plotted.clear()
        self.cb_active.clear()
        self.anomalies = {}
        self.view.viewport().update()
        self.keys_changed.emit()

    def clear_traces(self):
        """Empty the traces and anomaly bands, keep the signals (TODO 7.14): the
        next sample starts the time axis again, as in a new window. The lines
        stay too, hidden or shown as they were."""
        for line in self.lines:
            line.xs = []
            line.ys = []
            line.buckets = []
            line.count = 0
            line.series.clear()
        self.anomalies = {}
        self._t0 = None
        self._t_last = 0.0
        self._ticks = None
        self._minor_step = None
        for label in self.axis_x.categoriesLabels():
            self.axis_x.remove(label)
        self.axis_x.setStartValue(0)
        # A category axis without categories keeps its last lines on screen
        self.axis_x.setLineVisible(False)
        self.axis_x.setGridLineVisible(False)
        self.axis_x.setTitleText(TIME_TITLE)
        self.axis_x.setRange(0, self.sp_window.value())
        self.axis_y.setRange(0, 1)
        self.view.viewport().update()  # bands and sub-grid are not in the scene

    def keys(self):
        """The (frame_id, is_ext) of every plotted signal."""
        return {p.key() for p in self.plotted}

    def set_dbc(self, dbc_loader):
        """Follow a DBC change (TODO 7.8 parallel): drop series, refill combos."""
        self.clear()
        self.dbc = dbc_loader
        name = os.path.basename(getattr(dbc_loader, "dbc_filename", "") or "")
        self.setWindowTitle(f"Signal Plot - {name}" if name else "Signal Plot")
        self._fill_messages()
        self._fill_signals()

    # --- feed (GUI thread) ---

    def feed(self, frame_id, is_ext, data, timestamp=None, source=SOURCE_RX):
        """One frame (now, unless `timestamp` is given); see feed_samples."""
        ts = time.time() if timestamp is None else timestamp
        self.feed_samples([(frame_id, is_ext, data, ts)], source)

    def feed_samples(self, samples, source=SOURCE_RX):
        """Append every sample of a plotted frame (TODO 7.10).

        `samples` = [(frame_id, is_ext, data, timestamp[, label])] from one
        `source` (SOURCE_RX: the RX drain; SOURCE_TX: sent frames), in time
        order; they go to that source's line of each signal (TODO 7.15).
        Timestamps are seconds on the time.time() scale (PCAN hardware time is
        an offset from it). Each value is placed at its own time, so none is
        lost between two refreshes; the axes are rescaled once per batch.
        `label` (TX samples only) = the script's anomaly label or None: it
        opens, extends or closes the frame's anomaly interval (TODO 7.11).
        """
        if not self.plotted:
            return
        by_key = {}
        for plotted in self.plotted:
            by_key.setdefault(plotted.key(), []).append(plotted)
        new = {}  # id(line) -> (line, [(t, value)] of this batch)
        t_last = None
        for frame_id, is_ext, data, ts, *label in samples:
            key = (frame_id, bool(is_ext))
            matched = by_key.get(key)
            if not matched:
                continue
            if self._t0 is None:
                self._t0 = ts
            t = ts - self._t0
            t_last = t if t_last is None else max(t_last, t)
            if label:
                self._mark(key, t, label[0])
            payload = bytes(data)
            for plotted in matched:
                try:
                    value = float(decode_signal(payload, plotted.signal))
                except Exception:
                    continue
                line = plotted.lines.get(source) or self._add_line(plotted, source)
                new.setdefault(id(line), (line, []))[1].append((t, value))
        if t_last is None:
            return
        changed = set()
        for line, batch in new.values():
            line.xs.extend(t for t, _ in batch)
            line.ys.extend(v for _, v in batch)
            excess = len(line.xs) - MAX_SAMPLES
            if excess > 0:
                del line.xs[:excess]
                del line.ys[:excess]
            self._bucket(line, batch)
            changed.add(id(line))
        self._t_last = max(self._t_last, t_last)
        self._rescale(self._t_last, changed)
        if self.anomalies:
            self.view.viewport().update()  # bands are not part of the scene

    def _mark(self, key, t, label):
        """One TX sample of a frame: extend, close or open its anomaly interval."""
        intervals = self.anomalies.get(key)
        cur = intervals[-1] if intervals and intervals[-1].open else None
        if cur is not None and label == cur.label:
            cur.end = t
            return
        if cur is not None:
            cur.open = False  # ends at its last labelled sample
        if label:
            self.anomalies.setdefault(key, []).append(Anomaly(t, label))

    def anomaly_bands(self):
        """[(start, end, text)] of the intervals still in view. The text names
        the frame when more than one frame is plotted."""
        lo = self.axis_x.min()
        many = len(self.keys()) > 1
        bands = []
        for (frame_id, is_ext), intervals in self.anomalies.items():
            name = f" @ {format_can_id(frame_id, is_ext)}" if many else ""
            bands.extend(
                (a.start, a.end, a.label + name) for a in intervals if a.end >= lo
            )
        return bands

    def _bucket(self, line, samples):
        """Fold samples (time order) into the line's slots and replace, silently,
        the series points of every slot they touched (the last one and new ones).

        QtCharts rebuilds the whole line on every point signal, so the points
        change with signals blocked and _rescale redraws once per batch.
        """
        w = self._bucket_w
        buckets = line.buckets
        last = buckets[-1] if buckets else None
        first = len(buckets)  # first slot whose points change
        if last is not None and int(samples[0][0] // w) <= last.idx:
            first -= 1
        for x, y in samples:
            idx = int(x // w)
            if last is not None and idx <= last.idx:  # same slot (or late sample)
                last.add(x, y)
            else:
                last = Bucket(idx, x, y)
                buckets.append(last)
        old = 0
        points = []
        for b in buckets[first:]:
            old += b.n_pts
            pts = b.points()
            b.n_pts = len(pts)
            points.extend(pts)
        series = line.series
        series.blockSignals(True)
        if old:
            series.removePoints(line.count - old, old)
        series.append(points)
        series.blockSignals(False)
        line.count += len(points) - old

    def _rebuild(self, line):
        """Re-slot every kept sample: the slot width changed with the window."""
        line.buckets = []
        line.count = 0
        line.series.blockSignals(True)
        line.series.clear()
        line.series.blockSignals(False)
        if line.xs:
            self._bucket(line, list(zip(line.xs, line.ys)))

    def _window_changed(self):
        self._bucket_w = self.sp_window.value() / PLOT_BUCKETS
        for line in self.lines:
            self._rebuild(line)
        self._rescale(self._t_last, {id(line) for line in self.lines})

    def _rescale(self, t, changed=()):
        """Scroll X to end at `t`, trim what left the window, fit Y to the
        visible lines.

        `changed` = ids of the lines whose points were changed silently: an
        axis change redraws every series, otherwise they are redrawn here.
        """
        changed = set(changed)
        window = self.sp_window.value()
        x_lo = t - window
        # Trim samples, slots and anomaly intervals older than the window, find
        # the Y extent
        for key, intervals in list(self.anomalies.items()):
            keep = [a for a in intervals if a.end >= x_lo]
            if keep:
                self.anomalies[key] = keep
            else:
                del self.anomalies[key]
        lo = hi = None
        for line in self.lines:
            drop = bisect_left(line.xs, x_lo)
            if drop:
                del line.xs[:drop]
                del line.ys[:drop]
            n = pts = 0
            for b in line.buckets:
                if b.last[0] >= x_lo:
                    break
                n += 1
                pts += b.n_pts
            if n:
                del line.buckets[:n]
                line.series.blockSignals(True)
                line.series.removePoints(0, pts)
                line.series.blockSignals(False)
                line.count -= pts
                changed.add(id(line))
            if line.buckets and line.series.isVisible():
                p_lo = min(b.low[1] for b in line.buckets)
                p_hi = max(b.high[1] for b in line.buckets)
                lo = p_lo if lo is None else min(lo, p_lo)
                hi = p_hi if hi is None else max(hi, p_hi)
        # X starts at 0 for the first window, or at a sample stamped before the
        # first one fed: the TX refresh and the RX drain deliver up to ~100 ms
        # apart, so the other source's first samples can be X < 0 (TODO 7.15)
        first = min((line.xs[0] for line in self.lines if line.xs), default=0.0)
        before = self._ranges()
        self.axis_x.setRange(min(max(0.0, x_lo), first), max(window, t))
        self._update_ticks()
        if lo is not None:
            if lo == hi:
                lo, hi = lo - 1, hi + 1
            margin = (hi - lo) * 0.05
            self.axis_y.setRange(lo - margin, hi + margin)
        if self._ranges() != before:
            self.view.viewport().update()  # the sub-grid is not part of the scene
        elif changed:
            for line in self.lines:
                if id(line) in changed:
                    line.series.pointsReplaced.emit()  # one redraw from all points

    def _update_ticks(self, *_):
        """Put a clock label on every step-multiple of the local time in view.

        Rebuilt only when the step or the set of ticks in view changes (a tick
        entered or left the window), not on every scroll: the category values
        are in plot seconds, so they move with the axis by themselves.
        """
        axis = self.axis_x
        if self._t0 is None:
            return
        lo, hi = self._t0 + axis.min(), self._t0 + axis.max()
        width = self.chart.plotArea().width()  # 0 until the chart is laid out
        label_px = QFontMetrics(axis.labelsFont()).horizontalAdvance("00:00:00")
        step = TICK_STEPS_S[0] if width <= 0 else TICK_STEPS_S[-1]
        for s in TICK_STEPS_S if width > 0 else ():
            if (hi - lo) / s * (label_px + TICK_MIN_GAP_PX) <= width:
                step = s
                break
        span_px = width / (hi - lo) if width > 0 else 0.0  # px per second
        self._minor_step = next(
            (
                m
                for m in MINOR_STEPS_S
                if m < step and step % m == 0 and m * span_px >= MINOR_MIN_PX
            ),
            None,
        )
        ticks = tick_times(lo, hi, step)
        if self._ticks == (step, ticks):
            return
        self._ticks = (step, ticks)
        for label in axis.categoriesLabels():
            axis.remove(label)
        axis.setStartValue(axis.min() - 1.0)  # below every tick, out of view
        for t in ticks:
            axis.append(clock_label(t), t - self._t0)
        axis.setLineVisible(True)  # hidden by clear_traces
        axis.setGridLineVisible(True)
        start = datetime.fromtimestamp(self._t0).strftime("%H:%M:%S.%f")[:-3]
        axis.setTitleText(f"{TIME_TITLE} - first sample {start}")

    def minor_grid_xs(self):
        """X (plot s) of the dashed sub-grid lines in view: every multiple of
        the sub-step of the clock that is not a labelled tick."""
        if self._t0 is None or self._ticks is None or self._minor_step is None:
            return []
        step = self._ticks[0]
        lo, hi = self._t0 + self.axis_x.min(), self._t0 + self.axis_x.max()
        return [t - self._t0 for t in tick_times(lo, hi, self._minor_step) if t % step]

    def _ranges(self):
        return (
            self.axis_x.min(),
            self.axis_x.max(),
            self.axis_y.min(),
            self.axis_y.max(),
        )
