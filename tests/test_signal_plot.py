"""Phase 3 / sub-task 7 — TODO 7.7: signal time plots (QtCharts).
v1.7.2 / sub-task 1 — TODO 7.10: every RX/TX value of a plotted signal.
v1.7.3 — TODO 7.14: Clear button; TODO 7.15: one line per source (TX / RX).

Run from the repo root:  python -m unittest discover -s tests -v
"""

import json
import os
import time
import unittest

import qt_harness as h  # noqa: F401  (must come before src imports)

import can  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402

import src.can_interface as ci  # noqa: E402
import src.dbc_loader as dbc_loader  # noqa: E402
import src.gui as gui  # noqa: E402
import src.signal_plot_class as signal_plot_class  # noqa: E402
from src.signal_plot_class import (  # noqa: E402
    SOURCE_RX,
    SOURCE_TX,
    SignalPlotWindow,
)

DBC = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 256 MSG_A: 8 ECU
 SG_ SIG_X : 0|8@1+ (2,0) [0|510] "rpm" ECU
BO_ 288 MSG_B: 8 ECU
 SG_ SIG_Y : 0|8@1+ (1,0) [0|255] "" ECU
"""


def make_dbc(name="plot.dbc"):
    path = os.path.join(h.WORKDIR, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(DBC)
    return dbc_loader.load_dbc(path)


def plot_signal(w, msg_name, sig_name):
    """Pick a message and a signal in the combos and press Add."""
    w.cb_messages.setCurrentIndex(
        next(
            i
            for i in range(w.cb_messages.count())
            if msg_name in w.cb_messages.itemText(i)
        )
    )
    w._fill_signals()
    w.cb_signals.setCurrentIndex(w.cb_signals.findText(sig_name))
    w.add_selected()


def frame(value):
    return bytes([value, 0, 0, 0, 0, 0, 0, 0])


def ys(plot):
    return [p.y() for p in plot.series.points()]


def xs(plot):
    return [p.x() for p in plot.series.points()]


def line(w, i=0, source=SOURCE_RX):
    """The `source` line of the i-th plotted signal (made at its first sample)."""
    return w.plotted[i].lines[source]


class PlotWindowTests(unittest.TestCase):
    def setUp(self):
        self.w = SignalPlotWindow(make_dbc())

    def tearDown(self):
        h.dispose(self.w)

    def add(self, msg_name, sig_name):
        plot_signal(self.w, msg_name, sig_name)

    def test_add_creates_a_series(self):
        """7.15: the line comes with the first sample of its source."""
        self.add("MSG_A", "SIG_X")
        self.assertEqual(len(self.w.plotted), 1)
        self.assertEqual(self.chart_series(), [])
        self.w.feed(0x100, False, frame(1))
        self.assertEqual(
            [s.name() for s in self.chart_series()], ["SIG_X @ 0x100 · RX"]
        )

    def chart_series(self):
        return self.w.chart.series()

    def test_feed_appends_decoded_points(self):
        self.add("MSG_A", "SIG_X")
        self.w.feed(0x100, False, bytes([10, 0, 0, 0, 0, 0, 0, 0]))
        self.w.feed(0x100, False, bytes([20, 0, 0, 0, 0, 0, 0, 0]))
        self.assertEqual(ys(line(self.w)), [20.0, 40.0])  # factor 2

    def test_feed_ignores_other_frames(self):
        self.add("MSG_A", "SIG_X")
        self.w.feed(0x200, False, bytes(8))  # different ID
        self.assertEqual(self.w.plotted[0].lines, {})
        self.assertEqual(self.chart_series(), [])

    def test_two_signals_two_series(self):
        self.add("MSG_A", "SIG_X")
        self.add("MSG_B", "SIG_Y")
        self.assertEqual(len(self.w.plotted), 2)
        self.w.feed(0x100, False, bytes([1, 0, 0, 0, 0, 0, 0, 0]))
        self.w.feed(0x120, False, bytes([7, 0, 0, 0, 0, 0, 0, 0]))
        self.assertEqual(line(self.w, 0).series.count(), 1)
        self.assertEqual(line(self.w, 1).series.count(), 1)

    def test_duplicate_add_is_ignored(self):
        self.add("MSG_A", "SIG_X")
        self.add("MSG_A", "SIG_X")
        self.assertEqual(len(self.w.plotted), 1)

    def test_remove_drops_the_series(self):
        """7.15: Remove drops both lines of the signal."""
        self.add("MSG_A", "SIG_X")
        self.w.feed(0x100, False, frame(1), 100.0)
        self.w.feed(0x100, False, frame(2), 100.0, SOURCE_TX)
        self.assertEqual(len(self.chart_series()), 2)
        self.w.cb_active.setCurrentIndex(0)
        self.w.remove_selected()
        self.assertEqual(len(self.w.plotted), 0)
        self.assertEqual(self.w.lines, [])
        self.assertEqual(len(self.chart_series()), 0)

    def test_clear_button_keeps_the_signals(self):
        """7.14: the traces go, the selected signals and the feed stay."""
        self.add("MSG_A", "SIG_X")
        self.add("MSG_B", "SIG_Y")
        keys_changes = []
        self.w.keys_changed.connect(lambda: keys_changes.append(1))
        self.w.feed_samples(
            [
                (0x100, False, frame(1), 100.0),
                (0x120, False, frame(2), 101.0),
            ]
        )
        self.w.btn_clear.click()
        self.assertEqual(len(self.w.plotted), 2)
        self.assertEqual(len(self.chart_series()), 2)
        self.assertEqual(self.w.cb_active.count(), 2)
        self.assertEqual(keys_changes, [])  # the RX/TX collection keeps its frames
        for p in self.w.lines:
            self.assertEqual(p.series.count(), 0)
            self.assertEqual(p.xs, [])
            self.assertEqual(p.ys, [])
            self.assert_consistent(p)

    def test_clear_restarts_the_time_axis(self):
        """7.14: the next sample is the new X = 0, as in a new window."""
        self.add("MSG_A", "SIG_X")
        self.w.feed_samples([(0x100, False, frame(i), 100.0 + i) for i in range(50)])
        self.assertGreater(self.w.axis_x.max(), 30.0)
        self.w.clear_traces()
        self.assertEqual((self.w.axis_x.min(), self.w.axis_x.max()), (0.0, 30.0))
        self.assertEqual((self.w.axis_y.min(), self.w.axis_y.max()), (0.0, 1.0))
        self.assertEqual(self.w.axis_x.categoriesLabels(), [])
        self.assertEqual(self.w.axis_x.startValue(), 0.0)
        self.assertFalse(self.w.axis_x.isGridLineVisible())  # no stale line left
        self.assertEqual(self.w.axis_x.titleText(), signal_plot_class.TIME_TITLE)
        self.assertEqual(self.w.minor_grid_xs(), [])
        self.w.feed_samples(
            [(0x100, False, frame(5), 500.0), (0x100, False, frame(6), 501.0)]
        )
        p = line(self.w)
        self.assertEqual(xs(p), [0.0, 1.0])
        self.assertEqual(ys(p), [10.0, 12.0])
        self.assertEqual((self.w.axis_x.min(), self.w.axis_x.max()), (0.0, 30.0))
        self.assertIn("first sample", self.w.axis_x.titleText())
        self.assertTrue(self.w.axis_x.isGridLineVisible())
        self.assertTrue(self.w.axis_x.isLineVisible())
        self.assert_consistent(p)

    def test_clear_on_an_empty_plot_is_harmless(self):
        self.w.clear_traces()  # no signals at all
        self.add("MSG_A", "SIG_X")
        self.w.clear_traces()  # a signal, no samples
        self.w.feed_samples([(0x100, False, frame(1), 100.0)])
        self.assertEqual(ys(line(self.w)), [2.0])

    def test_clear_drops_the_anomaly_bands(self):
        """7.14: an interval still open at Clear restarts at the next labelled
        sample, not at its old onset."""
        self.add("MSG_A", "SIG_X")
        self.w.feed_samples(
            [
                (0x100, False, frame(1), 100.0, "spike"),
                (0x100, False, frame(2), 101.0, "spike"),
            ]
        )
        self.assertEqual(len(self.w.anomaly_bands()), 1)
        self.w.clear_traces()
        self.assertEqual(self.w.anomaly_bands(), [])
        self.w.feed_samples([(0x100, False, frame(3), 102.0, "spike")])
        self.assertEqual(self.w.anomaly_bands(), [(0.0, 0.0, "spike")])

    def test_window_trims_old_points(self):
        self.add("MSG_A", "SIG_X")
        self.w.sp_window.setValue(5)
        # One sample per second over 0..10 s: only the last 5 s remain
        self.w.feed_samples([(0x100, False, frame(i), 50.0 + i) for i in range(11)])
        p = line(self.w)
        self.assertEqual(xs(p), [5.0, 6.0, 7.0, 8.0, 9.0, 10.0])
        self.assertEqual(p.xs, xs(p))  # one sample per slot: series = raw samples
        self.assertEqual(p.ys, ys(p))
        self.assert_consistent(p)

    def test_every_sample_at_its_own_time(self):
        """7.10: a batch keeps every value, each at its frame time."""
        self.add("MSG_A", "SIG_X")
        batch = [(0x100, False, frame(i), 100.0 + i * 0.01) for i in range(1, 6)]
        self.w.feed_samples(batch)
        p = line(self.w)
        self.assertEqual(p.ys, [2.0, 4.0, 6.0, 8.0, 10.0])
        for got, want in zip(p.xs, [0.0, 0.01, 0.02, 0.03, 0.04]):
            self.assertAlmostEqual(got, want, places=9)
        self.assertAlmostEqual(self.w.axis_x.max(), 30.0)  # window not yet full
        self.assert_consistent(p)

    def test_x_axis_shows_the_clock_every_5_s(self):
        """7.12: X labels = local hh:mm:ss on every multiple of 5 s of the clock."""
        self.w.resize(1100, 500)
        self.add("MSG_A", "SIG_X")
        t0 = 1_800_000_002.4  # epoch s, not on a 5 s boundary
        self.w.feed_samples([(0x100, False, frame(1), t0 + i) for i in range(41)])
        lo, hi = t0 + self.w.axis_x.min(), t0 + self.w.axis_x.max()  # last 30 s
        want = signal_plot_class.tick_times(lo, hi, 5)
        self.assertEqual(len(want), 6)
        self.assertTrue(all(t % 5 == 0 for t in want))
        self.assertEqual(
            self.w.axis_x.categoriesLabels(),
            [signal_plot_class.clock_label(t) for t in want],
        )
        for label, t in zip(self.w.axis_x.categoriesLabels(), want):
            self.assertAlmostEqual(self.w.axis_x.endValue(label), t - t0)
        self.assertRegex(self.w.axis_x.categoriesLabels()[0], r"^\d\d:\d\d:\d\d$")
        self.assertIn(
            signal_plot_class.clock_label(t0), self.w.axis_x.titleText()
        )  # the first sample's time

    def test_x_axis_wider_step_when_5_s_labels_overlap(self):
        self.w.resize(1100, 500)
        self.w.show()
        h.app.processEvents()  # lay the chart out: the step needs its width
        self.add("MSG_A", "SIG_X")
        self.w.sp_window.setValue(600)
        self.w.feed_samples(
            [(0x100, False, frame(1), 1_800_000_000.0 + i) for i in range(700)]
        )
        step, ticks = self.w._ticks
        self.assertGreater(step, 5)
        self.assertEqual(len(self.w.axis_x.categoriesLabels()), len(ticks))

    def test_dashed_sub_grid_every_second(self):
        """7.13: a dashed line every 1 s between the 5 s labels; dashed Y grid."""
        self.w.resize(1100, 500)
        self.w.show()
        h.app.processEvents()  # lay the chart out: the sub-step needs its width
        self.add("MSG_A", "SIG_X")
        t0 = 1_800_000_002.4
        self.w.feed_samples([(0x100, False, frame(1), t0 + i) for i in range(41)])
        self.assertEqual(self.w._minor_step, 1)
        minor = [round(x + t0) for x in self.w.minor_grid_xs()]
        self.assertEqual(len(minor), 24)  # 30 s, minus the 6 labelled ticks
        self.assertTrue(all(t % 5 for t in minor))  # never on a label
        self.assertEqual(
            self.w.axis_y.gridLinePen().style(),
            signal_plot_class.Qt.PenStyle.CustomDashLine,
        )
        self.w.sp_window.setValue(600)  # 1 s lines would crowd: wider sub-step
        self.assertNotEqual(self.w._minor_step, 1)

    def assert_consistent(self, p):
        """The series holds exactly the points of the plot's slots, in time order."""
        self.assertEqual(p.series.count(), p.count)
        self.assertEqual(p.count, sum(b.n_pts for b in p.buckets))
        want = [pt for b in p.buckets for pt in b.points()]
        self.assertEqual([(q.x(), q.y()) for q in want], list(zip(xs(p), ys(p))))
        self.assertEqual(xs(p), sorted(xs(p)))

    def test_spikes_survive_decimation(self):
        """7.10: 1 kHz into 20 ms slots: far fewer points, every extreme kept."""
        self.add("MSG_A", "SIG_X")
        values = [10] * 2000
        values[700] = 200  # one-frame spike up
        values[1300] = 0  # one-frame spike down
        self.w.feed_samples(
            [(0x100, False, frame(v), 5.0 + i * 0.001) for i, v in enumerate(values)]
        )
        p = line(self.w)
        self.assertEqual(len(p.ys), 2000)  # every raw value kept
        self.assertLess(p.series.count(), 400)  # 100 slots, <= 4 points each
        self.assertIn(400.0, ys(p))  # factor 2
        self.assertIn(0.0, ys(p))
        self.assertAlmostEqual(self.w.axis_y.max(), 420.0)  # 5 % margin
        self.assert_consistent(p)

    def test_batches_extend_the_last_slot(self):
        """Samples split over many feeds land as if fed at once."""
        self.add("MSG_A", "SIG_X")
        samples = [(0x100, False, frame(i % 50), 1.0 + i * 0.003) for i in range(600)]
        for k in range(0, 600, 7):
            self.w.feed_samples(samples[k : k + 7])
        p = line(self.w)
        split = (xs(p), ys(p))
        self.assert_consistent(p)
        self.w.clear()
        self.add("MSG_A", "SIG_X")
        self.w._t0 = None
        self.w.feed_samples(samples)
        self.assertEqual((xs(line(self.w)), ys(line(self.w))), split)

    def test_window_change_reslots(self):
        self.add("MSG_A", "SIG_X")
        self.w.feed_samples(
            [(0x100, False, frame(i % 7), 1.0 + i * 0.001) for i in range(1000)]
        )
        p = line(self.w)
        coarse = p.series.count()
        self.w.sp_window.setValue(2)  # 20 ms -> 1.3 ms slots
        self.assertGreater(p.series.count(), coarse)
        self.assertEqual(len(p.ys), 1000)
        self.assert_consistent(p)

    def test_batch_feeds_only_matching_series(self):
        self.add("MSG_A", "SIG_X")
        self.add("MSG_B", "SIG_Y")
        self.w.feed_samples(
            [
                (0x100, False, frame(1), 1.0),
                (0x120, False, frame(7), 1.1),
                (0x100, False, frame(2), 1.2),
                (0x100, True, frame(9), 1.3),  # extended 0x00000100: other frame
            ]
        )
        self.assertEqual(ys(line(self.w, 0)), [2.0, 4.0])
        self.assertEqual(ys(line(self.w, 1)), [7.0])

    def test_sample_cap_drops_the_oldest(self):
        self.add("MSG_A", "SIG_X")
        orig = signal_plot_class.MAX_SAMPLES
        signal_plot_class.MAX_SAMPLES = 50
        try:
            self.w.feed_samples(
                [(0x100, False, frame(i), 1.0 + i * 0.001) for i in range(80)]
            )
        finally:
            signal_plot_class.MAX_SAMPLES = orig
        p = line(self.w)
        self.assertEqual(len(p.xs), 50)
        self.assertEqual(p.ys[0], 60.0)  # samples 30..79 kept (factor 2)

    def test_keys_follow_the_series(self):
        changes = []
        self.w.keys_changed.connect(lambda: changes.append(self.w.keys()))
        self.add("MSG_A", "SIG_X")
        self.add("MSG_B", "SIG_Y")
        self.assertEqual(changes[-1], {(0x100, False), (0x120, False)})
        self.w.cb_active.setCurrentIndex(0)
        self.w.remove_selected()
        self.assertEqual(changes[-1], {(0x120, False)})
        self.w.clear()
        self.assertEqual(changes[-1], set())

    def test_set_dbc_clears_and_refills(self):
        self.add("MSG_A", "SIG_X")
        other = """VERSION ""
NS_ :
BS_:
BU_: ECU
BO_ 512 OTHER: 8 ECU
 SG_ OSIG : 0|8@1+ (1,0) [0|255] "" ECU
"""
        p = os.path.join(h.WORKDIR, "other_plot.dbc")
        with open(p, "w", encoding="utf-8") as f:
            f.write(other)
        self.w.set_dbc(dbc_loader.load_dbc(p))
        self.assertEqual(len(self.w.plotted), 0)
        names = [
            self.w.cb_messages.itemText(i) for i in range(self.w.cb_messages.count())
        ]
        self.assertTrue(any("OTHER" in n for n in names))


class PlotSourceTests(unittest.TestCase):
    """7.15: the TX and RX samples of one signal are two lines, not one."""

    def setUp(self):
        self.w = SignalPlotWindow(make_dbc())
        plot_signal(self.w, "MSG_A", "SIG_X")  # 0x100, factor 2

    def tearDown(self):
        h.dispose(self.w)

    def assert_consistent(self, p):
        PlotWindowTests.assert_consistent(self, p)

    def feed_both(self, n=20, t0=100.0, offset=0.03):
        """n TX frames every 10 ms (value 1) and the frames received from the
        other node `offset` s later on its clock (value 2), in alternating
        batches as the TX refresh and the RX drain deliver them."""
        for k in range(0, n, 5):
            self.w.feed_samples(
                [(0x100, False, frame(1), t0 + i * 0.01) for i in range(k, k + 5)],
                SOURCE_TX,
            )
            self.w.feed_samples(
                [
                    (0x100, False, frame(2), t0 + offset + i * 0.01)
                    for i in range(k, k + 5)
                ],
                SOURCE_RX,
            )

    def test_tx_and_rx_are_two_lines(self):
        self.feed_both()
        tx, rx = line(self.w, 0, SOURCE_TX), line(self.w, 0, SOURCE_RX)
        self.assertEqual(tx.ys, [2.0] * 20)
        self.assertEqual(rx.ys, [4.0] * 20)
        for got, want in zip(rx.xs, [0.03 + i * 0.01 for i in range(20)]):
            self.assertAlmostEqual(got, want, places=9)
        self.assertEqual(
            [s.name() for s in self.w.chart.series()],
            ["SIG_X @ 0x100 · TX", "SIG_X @ 0x100 · RX"],
        )
        for p in self.w.lines:  # each line alone is in time order
            self.assert_consistent(p)
        self.assertEqual(self.w.keys(), {(0x100, False)})  # one frame collected

    def test_rx_only_signal_has_no_tx_line(self):
        self.w.feed(0x100, False, frame(1), 100.0)
        self.assertEqual(list(self.w.plotted[0].lines), [SOURCE_RX])
        self.assertEqual(len(self.w.chart.series()), 1)

    def test_one_colour_per_signal_rx_thin_and_lighter(self):
        plot_signal(self.w, "MSG_B", "SIG_Y")  # 0x120
        self.feed_both()
        self.w.feed(0x120, False, frame(3), 100.0, SOURCE_TX)
        tx, rx = line(self.w, 0, SOURCE_TX), line(self.w, 0, SOURCE_RX)
        colors = signal_plot_class.SERIES_COLORS
        lighter = colors[0].lighter(signal_plot_class.RX_LIGHTER)
        self.assertEqual(tx.series.pen().color(), colors[0])
        self.assertEqual(rx.series.pen().color(), lighter)
        self.assertEqual(tx.series.pen().widthF(), 2.0)
        self.assertEqual(rx.series.pen().widthF(), 1.0)
        for p in (tx, rx):  # never dashed: Qt strokes each dash (slow)
            self.assertEqual(p.series.pen().style(), Qt.PenStyle.SolidLine)
        self.assertEqual(line(self.w, 1, SOURCE_TX).series.pen().color(), colors[1])

    def test_a_removed_signal_frees_its_colour(self):
        plot_signal(self.w, "MSG_B", "SIG_Y")
        self.w.cb_active.setCurrentIndex(0)  # SIG_X: the first colour
        self.w.remove_selected()
        plot_signal(self.w, "MSG_A", "SIG_X")
        colors = signal_plot_class.SERIES_COLORS
        self.assertEqual([p.color for p in self.w.plotted], [colors[1], colors[0]])

    def test_legend_click_hides_and_shows_a_line(self):
        self.w.resize(900, 450)
        self.w.show()  # a legend marker is visible only once laid out
        self.feed_both()
        h.app.processEvents()
        tx = line(self.w, 0, SOURCE_TX)
        marker = self.w.chart.legend().markers(tx.series)[0]
        self.assertAlmostEqual(self.w.axis_y.min(), 1.9)  # 2..4, 5 % margin
        marker.clicked.emit()
        h.app.processEvents()
        self.assertFalse(tx.series.isVisible())
        self.assertTrue(marker.isVisible())  # the entry stays, to click it back
        self.assertTrue(marker.font().strikeOut())
        # Y fits the visible RX line only: a flat 4 -> 3..5, plus the margin
        self.assertAlmostEqual(self.w.axis_y.min(), 2.9)
        self.assertAlmostEqual(self.w.axis_y.max(), 5.1)
        self.feed_both(t0=100.2)  # a hidden line keeps its samples
        self.assertEqual(len(tx.ys), 40)
        marker.clicked.emit()
        self.assertTrue(tx.series.isVisible())
        self.assertFalse(marker.font().strikeOut())
        self.assertAlmostEqual(self.w.axis_y.min(), 1.9)

    def test_clear_keeps_the_lines_and_their_state(self):
        self.feed_both()
        tx = line(self.w, 0, SOURCE_TX)
        self.w.toggle_line(tx)
        self.w.clear_traces()
        self.assertEqual(len(self.w.chart.series()), 2)
        self.assertFalse(tx.series.isVisible())
        self.w.feed(0x100, False, frame(5), 200.0, SOURCE_TX)
        self.assertEqual(tx.ys, [10.0])
        self.assertEqual(tx.xs, [0.0])  # the axis restarted

    def test_other_source_before_the_first_sample_stays(self):
        """The RX drain feeds first; TX frames sent 50 ms before it follow."""
        self.w.feed(0x100, False, frame(2), 100.0, SOURCE_RX)
        self.w.feed_samples(
            [(0x100, False, frame(1), 99.95 + i * 0.01) for i in range(5)], SOURCE_TX
        )
        tx = line(self.w, 0, SOURCE_TX)
        self.assertEqual(len(tx.xs), 5)
        self.assertAlmostEqual(tx.xs[0], -0.05)
        self.assertAlmostEqual(self.w.axis_x.min(), -0.05)
        self.assertEqual(self.w.axis_x.max(), 30.0)
        self.w.feed(0x100, False, frame(2), 131.0, SOURCE_RX)  # past the window
        self.assertEqual(tx.xs, [])
        self.assertAlmostEqual(self.w.axis_x.min(), 1.0)

    def test_window_trims_each_line(self):
        """Merged in one line, interleaved TX/RX batches were not in time
        order, which the trim (bisect) and the slots assume."""
        self.w.sp_window.setValue(2)
        for k in range(10):  # 5 s in 0.5 s rounds
            self.feed_both(n=50, t0=100.0 + k * 0.5)
        lo = self.w.axis_x.min()
        self.assertAlmostEqual(lo, 3.02, places=6)  # newest RX sample - 2 s
        for p in self.w.lines:
            self.assertGreaterEqual(p.xs[0], lo)
            self.assert_consistent(p)


COUNTER_SCRIPT = """counter = 0


def get_payload(dlc, id):
    global counter
    counter += 1
    return bytes([counter]) + bytes(dlc - 1)
"""


class FakeIf:
    is_fd = False
    bus = None

    def __init__(self):
        self.sent = []

    def send_frame(
        self, frame_id, data, dlc=None, is_fd=False, is_ext=False, is_rtr=False
    ):
        self.sent.append((frame_id, bytes(data)))
        return True

    def flush_tx(self):
        return True

    def close(self):
        pass


def tx_row(fid, script):
    return {
        "enabled": True,
        "id": f"0x{fid:03X}",
        "fd": "n",
        "name": f"M{fid:X}",
        "period": 100,
        "payload": "00 00 00 00 00 00 00 00",
        "dlc": 8,
        "script_path": script,
    }


class PlotEveryValueTests(unittest.TestCase):
    """7.10: every RX and TX value of a plotted frame reaches the plot, not
    only the newest one per 100 ms refresh."""

    def setUp(self):
        self._orig = ci.CANInterface.get_available_channels
        ci.CANInterface.get_available_channels = staticmethod(lambda: [])
        with open("counter.py", "w", encoding="utf-8") as f:
            f.write(COUNTER_SCRIPT)
        with open("ws_plot.json", "w", encoding="utf-8") as f:
            json.dump(
                {
                    "dbc_file": None,
                    "global_script": None,
                    "sliders": [],
                    "signals": [
                        tx_row(0x100, "counter.py"),
                        tx_row(0x120, "counter.py"),
                    ],
                },
                f,
            )
        self.mw = gui.MainWindow()
        self.mw.CONFIG_FILE = "ws_plot.json"
        self.mw.load_config(auto=True)
        self.mw._apply_dbc(make_dbc())
        self.mw.can_if = FakeIf()
        self.mw.open_signal_plot_window()
        self.w = self.mw.signal_plot_windows[-1]
        plot_signal(self.w, "MSG_A", "SIG_X")  # 0x100 only

    def tearDown(self):
        self.mw.stop_tx()
        self.mw.can_if = None
        ci.CANInterface.get_available_channels = self._orig
        h.dispose(self.mw)

    def test_plotted_keys_reach_rx_and_tx(self):
        self.assertEqual(self.mw.rx_window.sample_keys, {(0x100, False)})
        self.assertEqual(self.mw._plot_tx_keys, {(0x100, False)})

    def test_every_rx_frame_is_plotted(self):
        rx = self.mw.rx_window
        for i in range(1, 6):
            rx.push_frame(0x100, frame(i), 8, False, timestamp=10.0 + i * 0.01)
            rx.push_frame(0x120, frame(i), 8, False, timestamp=10.0 + i * 0.01)
        rx.drain()  # one drain, five frames of 0x100
        p = line(self.w, 0, SOURCE_RX)
        self.assertEqual(p.ys, [2.0, 4.0, 6.0, 8.0, 10.0])
        for got, want in zip(p.xs, [0.0, 0.01, 0.02, 0.03, 0.04]):
            self.assertAlmostEqual(got, want, places=9)

    def test_rx_echoes_are_not_plotted(self):
        rx = self.mw.rx_window
        rx.push_frame(0x100, frame(3), 8, False, timestamp=1.0, is_echo=True)
        rx.drain()
        self.assertEqual(self.w.plotted[0].lines, {})

    def test_every_tx_frame_is_plotted(self):
        self.mw.start_stop_transmission()
        for _ in range(4):
            self.mw.tx_scheduler.fire_all()
        # Only the plotted row is queued; four ticks = four samples
        self.assertEqual([s[:2] for s in self.mw._tx_samples], [(0x100, False)] * 4)
        self.mw._tx_refresh()
        self.assertEqual(list(self.w.plotted[0].lines), [SOURCE_TX])
        self.assertEqual(line(self.w, 0, SOURCE_TX).ys, [2.0, 4.0, 6.0, 8.0])
        self.assertEqual(len(self.mw._tx_samples), 0)

    def test_an_id_sent_and_received_draws_two_lines(self):
        """7.15: the TX refresh and the RX drain feed their own line."""
        self.mw.start_stop_transmission()
        for _ in range(3):
            self.mw.tx_scheduler.fire_all()  # counter 1..3
        rx = self.mw.rx_window
        rx.push_frame(0x100, frame(9), 8, False, timestamp=time.time())
        rx.drain()  # another node sending 0x100
        self.mw._tx_refresh()
        lines = self.w.plotted[0].lines
        self.assertEqual(lines[SOURCE_TX].ys, [2.0, 4.0, 6.0])
        self.assertEqual(lines[SOURCE_RX].ys, [18.0])
        # The RX drain came first: the TX frames sent before it are X < 0, and
        # stay in view
        self.assertLess(lines[SOURCE_TX].xs[0], 0.0)
        self.assertEqual(self.w.axis_x.min(), lines[SOURCE_TX].xs[0])

    def test_replayed_frames_are_plotted(self):
        def msg(fid):
            return can.Message(arbitration_id=fid, data=frame(9), is_extended_id=False)

        self.mw._replay_send(msg(0x100))
        self.mw._replay_send(msg(0x120))
        self.mw._tx_refresh()
        self.assertEqual(ys(line(self.w, 0, SOURCE_TX)), [18.0])  # replay = TX

    def test_closing_the_plot_stops_collecting(self):
        h.dispose(self.w)
        self.assertEqual(self.mw.signal_plot_windows, [])
        self.assertEqual(self.mw.rx_window.sample_keys, frozenset())
        self.assertEqual(self.mw._plot_tx_keys, frozenset())


class PlotGuiTests(unittest.TestCase):
    def setUp(self):
        self._orig = ci.CANInterface.get_available_channels
        ci.CANInterface.get_available_channels = staticmethod(lambda: [])
        self.mw = gui.MainWindow()

    def tearDown(self):
        ci.CANInterface.get_available_channels = self._orig
        h.dispose(self.mw)

    def test_open_requires_dbc(self):
        h.DIALOGS.clear()
        self.mw.dbc = None
        self.mw.open_signal_plot_window()
        self.assertEqual(self.mw.signal_plot_windows, [])
        self.assertEqual([d[0] for d in h.DIALOGS][-1], "warning")

    def test_rx_frames_reach_an_open_plot(self):
        self.mw._apply_dbc(make_dbc())
        self.mw.open_signal_plot_window()
        w = self.mw.signal_plot_windows[-1]
        w.cb_messages.setCurrentIndex(0)
        w._fill_signals()
        w.cb_signals.setCurrentIndex(0)
        w.add_selected()
        # Feed through the RX window -> _feed_latest -> plot
        self.mw.rx_window.push_frame(0x100, bytes([30, 0, 0, 0, 0, 0, 0, 0]), 8, False)
        self.mw.rx_window.drain()
        self.assertEqual(ys(line(w, 0, SOURCE_RX)), [60.0])

    def test_dbc_change_reaches_open_plot(self):
        self.mw._apply_dbc(make_dbc("a.dbc"))
        self.mw.open_signal_plot_window()
        w = self.mw.signal_plot_windows[-1]
        w.cb_messages.setCurrentIndex(0)
        w._fill_signals()
        w.cb_signals.setCurrentIndex(0)
        w.add_selected()
        self.assertEqual(len(w.plotted), 1)
        self.mw._apply_dbc(None)
        self.assertEqual(len(w.plotted), 0)  # DBC gone -> series cleared


if __name__ == "__main__":
    unittest.main()
