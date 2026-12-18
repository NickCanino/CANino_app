# Changelog

All notable changes to CANino App. Versions from 1.4.0 on are PySide6 builds;
1.3.x and earlier were PyQt6.

## 1.8.0 — VAGILETTA: ECUs with their own sketches

Added
- **VAGILETTA rebuilt.** ECU-A … ECU-Z (up to 26; none in a clean workspace),
  each linking **your own sketch** (`Link INO`, `New INO` = a clean sketch
  opened in the Arduino IDE 2, `Open`) and an Arduino Uno R3. The old 2×4
  placeholder-sketch flasher is gone.
- **Connected boards**: a live list (arduino-cli `board list --watch`), a
  board menu per ECU, one board per ECU. An ECU keeps its board while it is
  unplugged; a genuine Uno is found again by its USB serial number; boards
  without one (clones) are matched by COM port and asked about before a flash.
- **Verify / Compile & Flash / Flash all connected** on the target ECU, with a
  streamed Output pane, Cancel (kills arduino-cli, avrdude and their children)
  and a per-ECU result. Incremental builds in
  `%LOCALAPPDATA%\CANinoApp\arduino_build`.
- Workspace **version 4** stores the ECUs (`vagiletta`); older files load
  with none. 1.7.x cannot open version 4 files.
- **File → New workspace** (`Ctrl+N`).

Fixed
- The test suite no longer writes the user's settings (it had filled
  *Recent workspaces* with temporary files).
- arduino-cli processes no longer outlive CANino after a crash.

## 1.7.4 — Window tweaks

Changed
- **Add Slider** is one dialog: pick the message, then one of its signals.
  The Signal list is enabled once a message is picked and refilled when the
  message changes; OK needs both. Messages are sorted by ID (standard first);
  signals that already have a slider are greyed out.
- **XMetro** opens as big as one gauge. Adding gauges no longer needs a
  bigger window: scroll bars appear when a gauge is out of view (there are no
  scroll bars until then). A gauge dragged past the window edge is scrolled
  into view when dropped.

Fixed
- **RX row numbers** count 1, 2, 3… from the top whatever the sort or
  filter; they used to follow the rows in arrival order.

## 1.7.3 — App tweaks

Added
- **TX row menu**: right-click a TX row for Edit Properties, Disable/Enable,
  Send Now, Link/Unlink Script and Delete.
- **Edit Properties** opens the Add ID form filled in with the row: ID,
  29-bit, CAN FD, RTR, DLC, period and name can change without deleting the
  row; it keeps its place, enable state, script and payload bytes.
- **Signal Plot Clear button**: empties the plotted traces and anomaly bands;
  the selected signals stay, and the time axis restarts at the next sample.
- **View → CAN ID format**: the TX and RX tables show IDs in hexadecimal
  (`0x123`, extended `0x00000123`) or decimal (`291`, extended `e-291`); the
  ID tooltip shows both. Saved in the workspace as `id_format` (optional:
  older 1.7.x versions ignore it). Files, CSV, traces and logs stay hex.

Changed
- **Add ID / Edit Properties ID field**: `0x` + hex digits = hexadecimal,
  digits only = **decimal** — `123` is now 0x7B, no longer 0x123. The typed
  value is shown in both bases under the field; `e-291` ticks the 29-bit box.
- **RX filter `id/mask`** follows the same rule: `0x100/0x700` or
  `256/1792`; `100/700` is now decimal.
- TX and RX ID columns 10 px wider (decimal extended IDs, `e-536870911`).
- **Signal Plot time axis** shows the computer's clock (hh:mm:ss) instead of
  seconds from the first sample: it starts at the first sample's time (shown
  with milliseconds in the axis title) and has a label on every multiple of
  5 s of the clock (10 s, 15 s, 30 s, … when 5 s labels would overlap, e.g.
  a 600 s window).
- **Signal Plot grid**: a thin dashed line every second between the 5 s
  labels (every 2, 5, … s when 1 s lines would crowd a long window); the
  horizontal Y grid lines use the same dashed style.
- **Signal Plot: one line per source.** Transmitted and received frames of a
  signal are separate lines, `· TX` (thick) and `· RX` (thin, lighter), in
  the signal's colour. An ID both sent and received used to be one line
  jumping between the two (their clocks differ by tens of ms), drawn as a
  solid band. Clicking a legend entry hides or shows a line; Y fits the
  visible ones.

Fixed
- **Signal Plot**: frames of one source stamped just before the first plotted
  frame of the other (up to ~100 ms at the start) were dropped; the axis now
  starts at the earliest one.

## 1.7.2 — Signal Plot: every value, anomaly intervals

Added
- **Signal Plot shows every value**: every received and transmitted frame of a
  plotted signal is drawn at its own frame time (before: the newest value per
  frame every 100 ms, so a 10 ms signal showed 1 sample in 10 and a one-frame
  spike could be missing). At high rates each pixel column draws its first,
  lowest, highest and last value: no spike is lost and redraw cost stays flat
  (≈ 25 ms per refresh for 4 signals at 1 ms).
- **Anomaly labels in payload scripts**: `get_payload` may return
  `(payload, label)`; a non-empty `str` marks that frame as anomalous. Plain
  `bytes` / `None` returns work as before.
- **Anomaly intervals in the Signal Plot**: each run of equally labelled TX
  frames gets a red band (first to last labelled frame), a red onset line and
  the label; one-frame anomalies show as a line.

Changed
- **Replay**: idle gaps longer than 10 s (was 1 s) are compressed, and
  Tools → "Replay: Compress Idle Gaps > 10 s" turns it off (recorded timing);
  Stop interrupts a long gap.
- **TX buttons**: Start TX with a play icon, Stop TX red, Replay amber while
  running, Mute/Unmute All; the status bar reads "BusLoad: x% [n fr/s]".
- **TX table**: the payload column stretches; the script column fits the
  linked names.
- **DBC Decoded Signals panel**: every column can be resized by dragging,
  and the columns always fill the panel (an inner edge moves like a splitter,
  the right wall stays put). Defaults: Unit as wide as its header, Value
  80 px, Signal the rest.
- **Templates**: only five payload templates are tracked and shipped in the
  exe (GLO_TPS_random/sawtooth, TPS_random/sawtooth/sine).

Fixed
- **TPS_sine template** keeps the script contract: exactly `dlc` bytes at any
  DLC (zeros when the signal does not fit, instead of `None`), the
  `get_payload` signature in its header, English comments. Its output at the
  DLCs that fit is unchanged.

## 1.7.1 — UI polish

Changed
- **Main window reorganised**: XMetro, Signal Plot and VAGILETTA under a
  **Tools** menu; a **View** menu shows/hides the Sliders and decoded-signal
  panels; Load DBC only in File (no top-bar button). Connection settings in
  one top bar; bus state, BusLoad, the linked **DBC** and the logos in a
  **status bar** (the footer is gone).
- **DBC Signal Sliders (TX)** and **DBC Decoded Signals (RX)** are side docks: hide, float or move
  them left/right; sharing a side, Sliders stay on top. Sliders have an orange
  border, Decoded a purple one.
- **TX toolbar** on one row, packed left: four groups (Add ID / Delete All,
  Enable All / Start TX, Burst + Send Now + Replay Trace, global script),
  separated.
- **RX**: Clear RX, filter and the log controls on one row, packed left and
  separated; Start/Pause/Stop are icon buttons (the tooltip says what a
  click does).
- **Link Log** shows the linked file's name (green), like the script
  buttons. Help → About shows the logos.
- **Signal Plot**: wider plotted-signals box; icons on Add and Remove.

## 1.7.0 — Phase 3 (add-ons)

Added
- **Standard traces**: log to `.trc` (PEAK TRC 2.1), `.asc`/`.blf` (Vector) or
  `.log` (candump) — every frame on the wire, received and transmitted, with
  hardware timestamps. `Link Log` picks the format by extension.
- **Attack modes** (`src/attacks.py`): flood, fuzzing, spoofing, replay and
  suspension, built on the TX engine with reproducible, seeded payloads — for
  CAN-IDS datasets.
- **Labelled capture**: attack start/stop written into the trace and a sidecar
  `<trace>.labels.csv`, so attack windows are reproducible.
- **Frames/s** in the bus-load readout; **script hot-reload** (edit a linked
  script while transmitting); **Scripts → New script from template**.
- **RX filter** (ID/name/payload or `id/mask`) and a **decoded-signal panel**
  for the selected RX row.
- **Trace replay**: play a `.trc`/`.asc`/`.blf`/`.log` back onto the bus in
  recorded time.
- **Send Now / burst** and **remote frames (RTR)** in the TX table.
- **Signal Plot**: live QtCharts time plots of DBC signals.
- **Virtual interface**: an in-process loopback bus for demos and tests, no
  hardware; an Interface selector chooses PCAN-USB or Virtual.
- **Enum signals** are a combo box instead of a slider.
- **Recent workspaces**, `Ctrl+S` / `Ctrl+O`, an unsaved-changes prompt, and a
  **Help → About** dialog (version, libraries, license).

Changed
- Workspace format version 3: each TX row gains `rtr`. Older files load
  unchanged (a missing `rtr` is a normal data frame).

Fixed
- Test-suite segfault: windows are now disposed in test teardown instead of
  being left for the garbage collector (surfaced an existing VAGILETTA teardown
  race).

## 1.6.0 — Phase 2 (architecture)

- RX and TX moved to Qt Model/View; a dedicated TX scheduler thread with
  absolute deadlines (no timer drift, no catch-up bursts).
- Exact bit-level bus-load (stuff bits, real CRC, FD data phase).
- Workspace format version 2 (JSON booleans, portable paths, slider values).
- `gui.py` split into `tx_panel` / `slider_panel` / `workspace` / `tx_scheduler`
  / `busload`; unused Qt modules dropped from the exe (70 → 47 MB).

## 1.5.0 — Phase 1 (robustness)

- Bus status in the UI, TX-queue-full / bus-off handling, listen-only connect.
- RX pipeline rewrite (RX thread only enqueues; the GUI drains): fixes the
  sorted-table and dictionary-race bugs and the CSV off-by-one / timestamps.
- Per-user log directory with rotation; many silent failures now reported.

## 1.4.0 — Phase 0 (first PySide6 release)

- Baudrate and CAN FD actually applied to the adapter; 29-bit IDs; the Add ID
  regression fixed; per-ID scripts run as independent instances; template and
  replay-file fixes.
