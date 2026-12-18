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

"""VAGILETTA model: ECUs, their sketches and their boards - no Qt (TODO 8.12).

An ECU is a named slot, ECU-A ... ECU-Z, that links an Arduino sketch and the
board the sketch is flashed onto. Boards come and go on USB, so an ECU keeps
its board (BoardRef) while it is unplugged and finds it again in the live list
of connected boards (ConnectedBoard) by its USB serial number.

The COM port is not an identity: a board without a serial number (CH340
clones) gets a Windows instance ID built from the USB socket, so two such
boards plugged into the same socket get the same port. Those boards can only
be matched by port ("port-only"); the window says so and asks before a flash.

Design and evidence: PLAN.md section 20.
"""

import enum
import hashlib
import json
import os
import re
import string
from dataclasses import dataclass, field, replace

MAX_ECUS = 26
ECU_PREFIX = "ECU-"
ECU_NAMES = tuple(ECU_PREFIX + letter for letter in string.ascii_uppercase)
UNO_FQBN = "arduino:avr:uno"
DEFAULT_FQBN = UNO_FQBN  # Uno only for now (decided 2026-12-17)
SKETCH_EXT = ".ino"
# arduino-cli `sketch new`: first character alphanumeric or "_", then also "-"
# and "."; not ending with "." (checked on arduino-cli 1.3.0); at most 63
SKETCH_NAME_MAX = 63
_SKETCH_NAME = re.compile(r"[0-9A-Za-z_](?:[0-9A-Za-z_.-]*[0-9A-Za-z_-])?")
# What `arduino-cli sketch new` writes (1.3.0): the IDE's clean sketch
CLEAN_SKETCH = "\nvoid setup() {\n}\n\nvoid loop() {\n}\n"
SERIAL_TAIL = 6  # Arduino serial numbers share long prefixes: show the end


# --- ECU names ----------------------------------------------------------------


def is_ecu_name(name) -> bool:
    return name in ECU_NAMES


def next_ecu_name(taken):
    """The first free name, ECU-A first; None when all 26 are taken.

    Removing ECU-B of A, B, C frees "ECU-B" for the next Add.
    """
    taken = set(taken)
    return next((name for name in ECU_NAMES if name not in taken), None)


# --- sketches -----------------------------------------------------------------


def valid_sketch_name(name) -> bool:
    return (
        isinstance(name, str)
        and len(name) <= SKETCH_NAME_MAX
        and _SKETCH_NAME.fullmatch(name) is not None
    )


def sketch_path(parent, name) -> str:
    """Where `arduino-cli sketch new <parent>/<name>` puts the main file."""
    return os.path.join(parent, name, name + SKETCH_EXT)


def sketch_issue(path):
    """None if `path` is the main file of a sketch arduino-cli can build, else
    (short reason for an ECU box, full explanation).

    An Arduino sketch is a folder whose main file has the folder's name, case
    included: arduino-cli refuses `CaseT/caset.ino` even on Windows.
    """
    if not path:
        return "No sketch linked.", "No sketch linked."
    folder, filename = os.path.split(os.path.normpath(path))
    stem, ext = os.path.splitext(filename)
    if ext != SKETCH_EXT:
        return (
            f"Not a {SKETCH_EXT} file.",
            f"{filename} is not an Arduino sketch ({SKETCH_EXT} file).",
        )
    if not os.path.isfile(path):
        return "Sketch not found.", f"Sketch not found: {path}"
    folder_name = os.path.basename(folder)
    if stem != folder_name:
        return (
            "File and folder names differ.",
            "The main file of an Arduino sketch must have its folder's name, "
            f"case included: rename the folder '{folder_name}' to '{stem}', "
            f"or the file to '{folder_name}{SKETCH_EXT}'.",
        )
    return None


def check_sketch(path):
    """None if the sketch is usable, else the full reason (for messages)."""
    issue = sketch_issue(path)
    return issue[1] if issue else None


# --- boards -------------------------------------------------------------------


def serial_is_unique(serial) -> bool:
    """A real USB serial number. Windows makes one up from the USB socket for
    devices without it (CH340 clones); those IDs contain "&"."""
    return bool(serial) and "&" not in serial


def short_serial(serial) -> str:
    if not serial:
        return ""
    return serial if len(serial) <= SERIAL_TAIL + 2 else "…" + serial[-SERIAL_TAIL:]


def port_key(port):
    """Natural order: COM3 before COM10."""
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", port)]


def _hex_id(value):
    if value is None or value == "":
        return None
    return str(value).lower()


@dataclass(frozen=True)
class ConnectedBoard:
    """One serial port in the live list, with the board arduino-cli sees on it."""

    port: str
    name: str = None  # None: no board recognised on this port
    fqbn: str = None
    serial: str = None
    vid: str = None
    pid: str = None

    @property
    def identified(self) -> bool:
        return self.fqbn is not None

    @property
    def unique(self) -> bool:
        return serial_is_unique(self.serial)

    def label(self) -> str:
        what = self.name or "unidentified"
        sn = f", SN {short_serial(self.serial)}" if self.unique else ""
        return f"{self.port} - {what}{sn}"

    def ref(self) -> "BoardRef":
        """What an ECU stores when this board is picked for it."""
        return BoardRef(
            port=self.port,
            serial=self.serial if self.unique else None,
            vid=self.vid,
            pid=self.pid,
            name=self.name,
        )


@dataclass(frozen=True)
class BoardRef:
    """The board assigned to an ECU, kept while it is unplugged.

    With a serial number it is found again on any port; without one it is
    "port-only": whatever board without a serial number sits on that port.
    """

    port: str = None
    serial: str = None
    vid: str = None
    pid: str = None
    name: str = None

    @property
    def unique(self) -> bool:
        return serial_is_unique(self.serial)

    def label(self) -> str:
        if self.unique:
            return f"{self.name or 'Arduino'} SN {short_serial(self.serial)}"
        return f"{self.port} (port only)"

    def matches(self, board: ConnectedBoard) -> bool:
        if self.unique:
            return board.serial == self.serial
        if board.unique or board.port != self.port:
            return False  # a board with a serial number is never a port-only one
        return all(
            mine is None or theirs is None or mine == theirs
            for mine, theirs in ((self.vid, board.vid), (self.pid, board.pid))
        )

    def with_port(self, port) -> "BoardRef":
        return replace(self, port=port)

    def to_json(self) -> dict:
        return {
            "serial": self.serial,
            "port": self.port,
            "vid": self.vid,
            "pid": self.pid,
            "name": self.name,
        }

    @classmethod
    def from_json(cls, data):
        if not isinstance(data, dict):
            return None
        ref = cls(
            port=data.get("port") or None,
            serial=data.get("serial") or None,
            vid=_hex_id(data.get("vid")),
            pid=_hex_id(data.get("pid")),
            name=data.get("name") or None,
        )
        return ref if ref.unique or ref.port else None


def board_from_entry(entry):
    """ConnectedBoard of one `board list` entry or `--watch` event; None if not serial."""
    if not isinstance(entry, dict):
        return None
    port = entry.get("port") or {}
    address = port.get("address")
    if not address or port.get("protocol") != "serial":
        return None
    props = port.get("properties") or {}
    boards = entry.get("matching_boards") or entry.get("boards") or []
    match = next(
        (b for b in boards if b.get("fqbn") == UNO_FQBN), boards[0] if boards else None
    )
    return ConnectedBoard(
        port=address,
        name=(match.get("name") or None) if match else None,
        fqbn=(match.get("fqbn") or None) if match else None,
        serial=props.get("serialNumber") or port.get("hardware_id") or None,
        vid=_hex_id(props.get("vid")),
        pid=_hex_id(props.get("pid")),
    )


def parse_board_list(text):
    """Every serial port of `board list --format json`, in port order."""
    data = json.loads(text or "{}")
    # arduino-cli >= 1.0: {"detected_ports": [...]}; older versions: a bare list
    entries = (data.get("detected_ports") or []) if isinstance(data, dict) else data
    boards = [b for b in map(board_from_entry, entries) if b is not None]
    return sorted(boards, key=lambda b: port_key(b.port))


def visible_boards(boards, show_unidentified=False):
    """What the list shows: recognised boards; the others only on request
    (unidentified Uno clones, but also Bluetooth and other COM ports)."""
    return [b for b in boards if b.identified or show_unidentified]


class WatchParser:
    """JSON objects out of `board list --watch --format json`, fed in chunks.

    arduino-cli prints one indented object per event, over several lines, and a
    read can stop anywhere: objects are cut out by brace depth (strings and
    escapes respected), then decoded. Text between objects is skipped.
    """

    def __init__(self):
        self._chars = []
        self._depth = 0
        self._in_string = False
        self._escape = False
        self.errors = []

    def feed(self, text):
        objects = []
        for ch in text:
            if self._depth == 0 and ch != "{":
                continue
            self._chars.append(ch)
            if self._in_string:
                if self._escape:
                    self._escape = False
                elif ch == "\\":
                    self._escape = True
                elif ch == '"':
                    self._in_string = False
                continue
            if ch == '"':
                self._in_string = True
            elif ch in "{[":
                self._depth += 1
            elif ch in "}]":
                self._depth -= 1
                if self._depth == 0:
                    raw, self._chars = "".join(self._chars), []
                    try:
                        obj = json.loads(raw)
                    except ValueError as e:
                        self.errors.append(f"unreadable arduino-cli output: {e}")
                        continue
                    if isinstance(obj, dict):
                        objects.append(obj)
        return objects


@dataclass
class BoardChanges:
    added: list = field(default_factory=list)  # ConnectedBoard
    removed: list = field(default_factory=list)  # port names
    errors: list = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.added or self.removed)


class BoardTracker:
    """The connected boards, kept up to date by `--watch` events or a full scan."""

    def __init__(self):
        self._by_port = {}

    @property
    def boards(self):
        return sorted(self._by_port.values(), key=lambda b: port_key(b.port))

    def apply(self, events) -> BoardChanges:
        changes = BoardChanges()
        for event in events:
            kind = event.get("eventType")
            if kind == "add":
                board = board_from_entry(event)
                if board is not None and self._by_port.get(board.port) != board:
                    self._by_port[board.port] = board
                    changes.added.append(board)
            elif kind == "remove":
                port = (event.get("port") or {}).get("address")
                if port in self._by_port:
                    del self._by_port[port]
                    changes.removed.append(port)
            elif kind == "error" or event.get("error"):
                changes.errors.append(str(event.get("error") or "watch error"))
        return changes

    def replace(self, boards) -> BoardChanges:
        """A full scan (Refresh): what is new counts as added."""
        old, self._by_port = self._by_port, {b.port: b for b in boards}
        return BoardChanges(
            added=[b for b in self.boards if old.get(b.port) != b],
            removed=[p for p in old if p not in self._by_port],
        )


# --- ECUs ---------------------------------------------------------------------


@dataclass
class Ecu:
    name: str
    ino_path: str = None  # absolute in memory; relative to the workspace on disk
    fqbn: str = DEFAULT_FQBN
    board: BoardRef = None

    def to_json(self, to_path) -> dict:
        """`to_path(absolute)` -> the path as stored (the workspace's own helper)."""
        return {
            "name": self.name,
            "ino": to_path(self.ino_path) if self.ino_path else None,
            "fqbn": self.fqbn,
            "board": self.board.to_json() if self.board else None,
        }

    @classmethod
    def from_json(cls, data, from_path) -> "Ecu":
        """`data` already checked by the workspace migration."""
        return cls(
            name=data["name"],
            ino_path=from_path(data["ino"]) if data.get("ino") else None,
            fqbn=data.get("fqbn") or DEFAULT_FQBN,
            board=BoardRef.from_json(data.get("board")),
        )


def resolve(ref, boards):
    """The connected board that is `ref` now, or None (unplugged, or never set)."""
    if ref is None:
        return None
    return next((b for b in boards if ref.matches(b)), None)


def holder(board, ecus, skip=None):
    """The ECU that owns `board` by serial number: one board = one ECU.

    Port-only boards have no owner: two clones plugged into the same socket at
    different times are two ECUs on one port, told apart by the user.
    """
    if not board.unique:
        return None
    return next(
        (
            ecu
            for ecu in ecus
            if ecu is not skip
            and ecu.board is not None
            and ecu.board.unique
            and ecu.board.serial == board.serial
        ),
        None,
    )


def ecus_on(board, ecus):
    """Every ECU that takes `board` as its own (several only for port-only refs)."""
    return [e for e in ecus if e.board is not None and e.board.matches(board)]


def assignable(board, ecu, ecus) -> bool:
    """`board` may be picked for `ecu`: the right type (or unidentified) and free."""
    return board.fqbn in (None, ecu.fqbn) and holder(board, ecus, skip=ecu) is None


class EcuState(enum.Enum):
    NO_SKETCH = "no sketch"
    BAD_SKETCH = "sketch problem"
    NO_BOARD = "no board"
    NOT_CONNECTED = "board not connected"
    WRONG_BOARD = "wrong board type"
    READY = "ready"


def ecu_state(ecu, boards):
    """(EcuState, short text for the box, the connected board or None).

    The sketch is checked first: Verify needs only the sketch, Flash both.
    The full sketch reason is check_sketch(ecu.ino_path).
    """
    issue = sketch_issue(ecu.ino_path)
    if not ecu.ino_path:
        state = (EcuState.NO_SKETCH, issue[0])
    elif issue:
        state = (EcuState.BAD_SKETCH, issue[0])
    else:
        state = None
    board = resolve(ecu.board, boards)
    if state is None:
        if ecu.board is None:
            state = (EcuState.NO_BOARD, "No board assigned.")
        elif board is None:
            state = (EcuState.NOT_CONNECTED, f"{ecu.board.label()}: not connected.")
        elif board.identified and board.fqbn != ecu.fqbn:
            state = (
                EcuState.WRONG_BOARD,
                f"{board.label()} is a {board.name}, not a {ecu.fqbn} board.",
            )
        else:
            port_only = "" if board.unique else " (port only)"
            state = (EcuState.READY, f"Ready: {board.port}{port_only}.")
    return state[0], state[1], board


def ready_ecus(ecus, boards):
    """Flash all connected: the ready ECUs, A to Z."""
    return [
        e
        for e in sorted(ecus, key=lambda e: e.name)
        if ecu_state(e, boards)[0] is EcuState.READY
    ]


# --- build and flash (TODO 8.17 / 8.19) -------------------------------------------


def platform_of(fqbn) -> str:
    """The core a board type needs: arduino:avr:uno -> arduino:avr."""
    return fqbn.rsplit(":", 1)[0]


def build_key(ino_path, fqbn) -> str:
    """The build cache folder of one sketch for one board type.

    One folder per sketch and type keeps builds incremental (a rebuild took
    2.2 s instead of 4.8 s on the bench); nothing is written next to the
    sketch, which may sit in OneDrive.
    """
    text = os.path.normcase(os.path.abspath(ino_path)) + "|" + fqbn
    return hashlib.md5(text.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


def verify_problem(ecu):
    """Why Verify (compile only) cannot run on `ecu`: short text, or None."""
    issue = sketch_issue(ecu.ino_path)
    return issue[0] if issue else None


def flash_problem(ecu, boards):
    """Why Compile & Flash cannot run on `ecu` now: short text, or None."""
    state, text, _ = ecu_state(ecu, boards)
    return None if state is EcuState.READY else text


def flash_batch(ecus, boards):
    """Flash all connected: ([(ecu, board)] to flash, A to Z; [(ecu, reason)] not).

    Two ECUs may hold the same port-only board (clones plugged into one socket
    at different times): which sketch is meant cannot be told, so neither is
    flashed in a batch.
    """
    ready, skipped = [], []
    for ecu in sorted(ecus, key=lambda e: e.name):
        state, text, board = ecu_state(ecu, boards)
        if state is EcuState.READY:
            ready.append((ecu, board))
        else:
            skipped.append((ecu, text))
    by_port = {}
    for ecu, board in ready:
        by_port.setdefault(board.port, []).append(ecu.name)
    batch = []
    for ecu, board in ready:
        sharing = [n for n in by_port[board.port] if n != ecu.name]
        if sharing:
            skipped.append(
                (
                    ecu,
                    f"{board.port} is also the board of {', '.join(sharing)} "
                    "(port only): flash them one at a time.",
                )
            )
        else:
            batch.append((ecu, board))
    skipped.sort(key=lambda item: item[0].name)
    return batch, skipped
