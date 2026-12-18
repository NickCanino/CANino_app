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

"""arduino-cli and the Arduino IDE, as VAGILETTA uses them (TODO 8.15, PLAN section 20).

The bundled arduino-cli has no config file, so it shares the Arduino IDE's data
folder (%LOCALAPPDATA%\\Arduino15: cores) and sketchbook (Documents\\Arduino:
libraries): a sketch that builds in the IDE builds here too.

Every arduino-cli run goes through QProcess (output in the GUI thread, no
console window: Qt adds CREATE_NO_WINDOW when CANino has no console) and a
ProcessJob, so it dies with CANino even when CANino crashes.
"""

import codecs
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from src.exceptions_logger import log_exception
from src.utils import app_settings, resource_path
from src.vagiletta_model import (
    BoardChanges,
    BoardTracker,
    WatchParser,
    parse_board_list,
)

# Absolute and normalised: CreateProcess rejects "tools/arduino-cli.exe"
ARDUINO_CLI = os.path.normpath(resource_path("tools/arduino-cli.exe"))
CORE = "arduino:avr"
# The windowed exe opened a console window for every arduino-cli call (TODO 8.7)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Tests run tests/fake_arduino_cli.py instead: [sys.executable, <fake>]
CLI_PREFIX = None

IDE_SETTING = (
    "vagiletta/arduino_ide"  # a machine setting (app_settings), not the workspace
)
LAST_DIR_SETTING = "vagiletta/last_dir"
# Where the installers put the IDE, newest first. On the bench PC both 2.3.10
# and 1.8.19 are installed and Explorer opens .ino files with 1.8.19, so the
# file association alone would start the old IDE (checked 2026-12-17).
IDE_CANDIDATES = (
    ("ProgramFiles", "Arduino IDE", "Arduino IDE.exe"),  # 2.x, all users
    ("LOCALAPPDATA", "Programs", "Arduino IDE", "Arduino IDE.exe"),  # 2.x, per user
    ("ProgramFiles(x86)", "Arduino", "arduino.exe"),  # 1.8.x
    ("ProgramFiles", "Arduino", "arduino.exe"),
)


def cli_command(*args):
    """The command line of one arduino-cli call."""
    prefix = CLI_PREFIX if CLI_PREFIX is not None else [ARDUINO_CLI]
    return [*prefix, *args]


def build_dir():
    """Build cache in the user's local app data, not in the CWD (TODO 8.8).

    ./arduino_build sat inside the OneDrive repo, whose sync locked it
    (PermissionError in the field logs).
    """
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return os.path.join(base, "CANinoApp", "arduino_build")


def core_installed(text) -> bool:
    """True if `core list --format json` lists arduino:avr as installed (TODO 8.6)."""
    data = json.loads(text or "{}")
    platforms = (data.get("platforms") or []) if isinstance(data, dict) else data
    return any(
        p.get("id") == CORE and (p.get("installed_version") or p.get("installed"))
        for p in platforms
    )


def settings():
    return app_settings()


def saved_ide():
    return settings().value(IDE_SETTING, "") or None


def save_ide(path):
    settings().setValue(IDE_SETTING, path or "")


def find_arduino_ide(saved=None, env=None, exists=os.path.isfile):
    """The Arduino IDE to open sketches with: the user's choice, else an install
    found in the usual places (IDE 2 first); None if there is none."""
    if saved and exists(saved):
        return saved
    env = os.environ if env is None else env
    for var, *rest in IDE_CANDIDATES:
        base = env.get(var)
        if base:
            path = os.path.join(base, *rest)
            if exists(path):
                return path
    return None


def launch_detached(program, args) -> bool:
    """Start a program that outlives CANino (the IDE); True if it started."""
    ok, _pid = QProcess.startDetached(program, list(args))
    return bool(ok)


def open_in_ide(ino_path, ide=None):
    """Open a sketch in the Arduino IDE. Returns (ok, what was used or why not).

    No IDE found: the file association, which may be another IDE.
    """
    ide = ide or find_arduino_ide(saved_ide())
    if ide:
        if launch_detached(ide, [ino_path]):
            return True, ide
        return False, f"Could not start {ide}."
    try:
        os.startfile(ino_path)  # Windows only; the .ino file association
    except (AttributeError, OSError) as e:
        return False, f"No Arduino IDE found ({e})."
    return True, "the .ino file association"


# --- child processes ------------------------------------------------------------


class _IoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in ("r", "w", "o", "rb", "wb", "ob")]


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimits),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


_JOB_EXTENDED_LIMITS = 9  # JobObjectExtendedLimitInformation
_KILL_ON_JOB_CLOSE = 0x2000
_PROCESS_SET_QUOTA_AND_TERMINATE = 0x0100 | 0x0001


def _kernel32():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = ctypes.c_void_p
    k32.CreateJobObjectW.restype = handle
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    k32.SetInformationJobObject.argtypes = [
        handle,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_uint32,
    ]
    k32.OpenProcess.restype = handle
    k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k32.AssignProcessToJobObject.argtypes = [handle, handle]
    k32.CloseHandle.argtypes = [handle]
    return k32


class ProcessJob:
    """A Windows job object: closing it kills every process in it.

    arduino-cli does not exit when its parent dies (bench, 2026-12-18: an
    orphaned `board list --watch` ran on with its discovery tools), so each
    run is put in a job with "kill on close": Windows closes the handle when
    CANino ends, however it ends. close() kills the whole tree at once (the
    compiler or avrdude under arduino-cli too). Elsewhere a no-op.
    """

    def __init__(self):
        self.handle = None
        if sys.platform != "win32":
            return
        try:
            k32 = _kernel32()
            job = k32.CreateJobObjectW(None, None)
            if not job:
                raise ctypes.WinError(ctypes.get_last_error())
            info = _ExtendedLimits()
            info.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
            if not k32.SetInformationJobObject(
                job, _JOB_EXTENDED_LIMITS, ctypes.byref(info), ctypes.sizeof(info)
            ):
                error = ctypes.WinError(ctypes.get_last_error())
                k32.CloseHandle(job)
                raise error
            self.handle = job
        except OSError as e:
            log_exception(e)  # the child then just is not tied to CANino

    def add(self, pid) -> bool:
        """Put a started process in the job. Call it right after start():
        what the process starts later is in the job too."""
        if not self.handle or not pid:
            return False
        k32 = _kernel32()
        proc = k32.OpenProcess(_PROCESS_SET_QUOTA_AND_TERMINATE, False, int(pid))
        if not proc:
            return False  # already gone
        try:
            return bool(k32.AssignProcessToJobObject(self.handle, proc))
        finally:
            k32.CloseHandle(proc)

    def close(self):
        """Kill everything in the job."""
        if self.handle:
            _kernel32().CloseHandle(self.handle)
            self.handle = None


def start_process(proc, args):
    """Start one arduino-cli run in `proc`; returns its ProcessJob."""
    command = cli_command(*args)
    proc.start(command[0], command[1:])
    job = ProcessJob()
    job.add(proc.processId())
    return job


def stop_process(proc, job):
    """Kill a run and its children, and wait for it (never by image name: the
    Arduino IDE runs arduino-cli too)."""
    if job is not None:
        job.close()
    if proc is not None and proc.state() != QProcess.ProcessState.NotRunning:
        proc.kill()
        proc.waitForFinished(2000)


# --- connected boards (TODO 8.16) ------------------------------------------------


class BoardWatcher(QObject):
    """The serial ports and the boards on them, kept live.

    `board list --watch --format json` prints an "add" event for every port
    present when it starts, then one per plug / unplug. If it stops, it is
    started again once, after RESTART_MS, with a full scan to drop what was
    unplugged meanwhile; stopping again (before STABLE_S of running) ends it:
    `error` and `failed` say why. scan() = one `board list` (Refresh).
    """

    changed = Signal(object)  # BoardChanges, already in `boards`
    failed = Signal(str)  # the live list stopped for good

    RESTART_MS = 2000
    STABLE_S = 30.0  # a watch that ran this long has its restart back
    ERROR_TAIL = 400  # characters of stderr kept for the message

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tracker = BoardTracker()
        self.error = None  # why the live list stopped; None while it runs
        self._watch = self._watch_job = None
        self._scan = self._scan_job = None
        self._parser = WatchParser()
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._stderr = ""
        self._restarted = False
        self._started_at = 0.0
        self._stopping = False

    @property
    def boards(self):
        return self.tracker.boards

    @property
    def running(self) -> bool:
        return self._watch is not None

    @property
    def scanning(self) -> bool:
        return self._scan is not None

    # --- the live watch -------------------------------------------------------
    def start(self):
        if self._watch is not None:
            return
        self._stopping = False
        self.error = None
        self._parser = WatchParser()
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._stderr = ""
        proc = self._watch = QProcess(self)
        proc.readyReadStandardOutput.connect(self._on_output)
        proc.readyReadStandardError.connect(self._on_stderr)
        proc.finished.connect(self._on_watch_finished)
        proc.errorOccurred.connect(self._on_watch_error)
        self._started_at = time.monotonic()
        job = start_process(proc, ("board", "list", "--watch", "--format", "json"))
        if self._watch is proc:
            self._watch_job = job
        else:  # failed to start: already dropped
            job.close()

    def _on_output(self):
        proc = self._watch
        if proc is None:
            return
        text = self._decoder.decode(bytes(proc.readAllStandardOutput()))
        self._apply(self._parser.feed(text))

    def _apply(self, events):
        """The watch's events into the tracker (also what the tests feed)."""
        changes = self.tracker.apply(events)
        changes.errors[:0] = self._parser.errors
        self._parser.errors = []
        if changes.changed or changes.errors:
            self.changed.emit(changes)

    def _on_stderr(self):
        if self._watch is not None:
            text = bytes(self._watch.readAllStandardError()).decode("utf-8", "replace")
            self._stderr = (self._stderr + text)[-self.ERROR_TAIL :]

    def _on_watch_error(self, error):
        if error != QProcess.ProcessError.FailedToStart or self._stopping:
            return  # a crash also ends in finished
        why = f"Cannot start arduino-cli ({cli_command()[0]}): {self._watch.errorString()}"
        self._drop_watch()
        self._fail(why)  # no restart: it would fail the same way

    def _on_watch_finished(self, code, status):
        if self._stopping or self._watch is None:
            return
        tail = " ".join(self._stderr.split())
        why = tail or f"arduino-cli stopped (exit code {code})."
        ran = time.monotonic() - self._started_at
        self._drop_watch()
        if not self._restarted or ran >= self.STABLE_S:
            self._restarted = True
            QTimer.singleShot(self.RESTART_MS, self, self._restart)
        else:
            self._fail(why)

    def _restart(self):
        if not self._stopping and self._watch is None and self.error is None:
            self.start()
            self.scan()  # ports unplugged while it was down send no event

    def _drop_watch(self):
        proc, self._watch = self._watch, None
        stop_process(proc, self._watch_job)
        self._watch_job = None
        if proc is not None:
            proc.deleteLater()

    def _fail(self, why):
        self.error = why
        self.failed.emit(why)

    # --- one scan ---------------------------------------------------------------
    def scan(self) -> bool:
        """A full `board list`: the answer replaces the list. False if one runs."""
        if self._scan is not None:
            return False
        proc = self._scan = QProcess(self)
        proc.finished.connect(self._on_scan_finished)
        proc.errorOccurred.connect(self._on_scan_error)
        job = start_process(proc, ("board", "list", "--format", "json"))
        if self._scan is proc:
            self._scan_job = job
        else:
            job.close()
        return True

    def refresh(self):
        """Refresh button: scan now, and start the live list again if it stopped."""
        if self._watch is None:
            self._restarted = False
            self.start()
        self.scan()

    def _on_scan_finished(self, code, status):
        proc = self._scan
        if self._stopping or proc is None:
            return
        out = bytes(proc.readAllStandardOutput()).decode("utf-8", "replace")
        err = " ".join(
            bytes(proc.readAllStandardError()).decode("utf-8", "replace").split()
        )
        self._drop_scan()
        changes = BoardChanges()
        if code == 0 and status == QProcess.ExitStatus.NormalExit:
            try:
                changes = self.tracker.replace(parse_board_list(out))
            except ValueError as e:
                changes.errors.append(f"unreadable arduino-cli output: {e}")
        else:
            changes.errors.append(
                err or f"arduino-cli board list failed (exit code {code})."
            )
        self.changed.emit(changes)  # even unchanged: the scan is over

    def _on_scan_error(self, error):
        if error != QProcess.ProcessError.FailedToStart or self._stopping:
            return
        why = (
            f"Cannot start arduino-cli ({cli_command()[0]}): {self._scan.errorString()}"
        )
        self._drop_scan()
        self.changed.emit(BoardChanges(errors=[why]))

    def _drop_scan(self):
        proc, self._scan = self._scan, None
        stop_process(proc, self._scan_job)
        self._scan_job = None
        if proc is not None:
            proc.deleteLater()

    def stop(self):
        """Kill both runs (window closed). Nothing is emitted afterwards."""
        self._stopping = True
        self._drop_watch()
        self._drop_scan()
