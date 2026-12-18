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
from dataclasses import dataclass

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from src.exceptions_logger import log_exception
from src.utils import app_settings, resource_path
from src.vagiletta_model import (
    BoardChanges,
    BoardTracker,
    WatchParser,
    build_key,
    parse_board_list,
    platform_of,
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


BUILD_DIR_ENV = "CANINO_BUILD_DIR"  # the tests' own build cache


def build_dir():
    """Build cache in the user's local app data, not in the CWD (TODO 8.8).

    ./arduino_build sat inside the OneDrive repo, whose sync locked it
    (PermissionError in the field logs). CANINO_BUILD_DIR overrides it.
    """
    if os.environ.get(BUILD_DIR_ENV):
        return os.environ[BUILD_DIR_ENV]
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return os.path.join(base, "CANinoApp", "arduino_build")


def core_installed(text, platform=CORE) -> bool:
    """True if `core list --format json` lists `platform` as installed (TODO 8.6)."""
    data = json.loads(text or "{}")
    platforms = (data.get("platforms") or []) if isinstance(data, dict) else data
    return any(
        p.get("id") == platform and (p.get("installed_version") or p.get("installed"))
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
    Arduino IDE runs arduino-cli too).

    arduino-cli is killed first: a process ended by closing its job exits with
    code 0 and Qt reports a NormalExit (bench, 2026-12-18) - a cancelled step
    would look like a success. Then the job takes avr-gcc / avrdude with it.
    """
    if proc is not None and proc.state() != QProcess.ProcessState.NotRunning:
        proc.kill()
        proc.waitForFinished(2000)
    if job is not None:
        job.close()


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


# --- Verify / Compile & Flash (TODO 8.17) ------------------------------------------


def command_text(args) -> str:
    """An arduino-cli call as the Output pane shows it."""
    return " ".join(["arduino-cli", *(f'"{a}"' if " " in a else a for a in args)])


class JobRefused(Exception):
    """A step cannot run: the board went away, ... (the message says why)."""

    def __init__(self, message, short="Not flashed."):
        super().__init__(message)
        self.short = short


@dataclass
class JobResult:
    ecu: str
    flash: bool
    ok: bool
    message: str  # the whole story: Output, Flash-all summary, box tooltip
    short: str = ""  # the ECU box line
    cancelled: bool = False
    port: str = None
    seconds: float = 0.0
    finished_at: float = 0.0  # time.time()


@dataclass
class _Step:
    label: str  # "Compiling"; the Output pane and the status line
    args: object  # a list, or a callable returning one (may raise JobRefused)
    capture: bool = False  # stdout is data (JSON), not shown
    after: object = None  # callable(stdout) once the step exited with 0


class FlashJob(QObject):
    """Verify (compile) or Compile & Flash one ECU's sketch with arduino-cli.

    The steps are QProcess runs chained through `finished` in the GUI thread
    (no worker thread, no lock): the core check (`core list`; installs the core
    when missing), `compile --build-path <cache>`, then for a flash `upload
    --input-dir <cache>` - what was just built, no second compile. The upload
    port comes from `upload_port()` right before the upload: the board may have
    been unplugged or moved during the build. arduino-cli's text is localised:
    it is shown, never parsed; a step succeeds on exit code 0.
    """

    output = Signal(str)  # text for the Output pane
    step_started = Signal(str)  # "Compiling", "Uploading to COM4"
    done = Signal(object)  # JobResult, exactly once

    def __init__(self, ecu, flash, upload_port=None, parent=None):
        super().__init__(parent)
        self.ecu = ecu
        self.flash = flash
        self.upload_port = upload_port  # () -> port; raises JobRefused
        self.sketch_dir = os.path.dirname(ecu.ino_path)
        self.build_path = os.path.join(build_dir(), build_key(ecu.ino_path, ecu.fqbn))
        self.platform = platform_of(ecu.fqbn)
        self.port = None
        self.step = None  # the running _Step
        self.cancelled = False
        self.finished = False
        self._proc = self._job = None
        self._decoder = None
        self._started = 0.0
        self._steps = [
            _Step(
                "Checking the board core",
                ["core", "list", "--format", "json"],
                capture=True,
                after=self._core_checked,
            ),
            _Step(
                "Compiling",
                [
                    "compile",
                    "--fqbn",
                    ecu.fqbn,
                    "--build-path",
                    self.build_path,
                    self.sketch_dir,
                ],
            ),
        ]
        if flash:
            self._steps.append(_Step("Uploading", self._upload_args))

    def start(self):
        self._started = time.monotonic()
        self._next()

    def cancel(self):
        """Kill the running step and its children; `done` says "cancelled"."""
        if self.finished:
            return
        self.cancelled = True
        step = self.step
        self._kill()
        if step is not None and step.label.startswith("Uploading"):
            message = (
                f"Cancelled during the upload to {self.port}: the board may hold a "
                "half-written sketch. Flash it again."
            )
            short = "Cancelled during the upload."
        else:
            message = short = "Cancelled."
        self.output.emit(f"\n{message}\n")
        self._finish(False, message, short, cancelled=True)

    # --- steps ------------------------------------------------------------------
    def _next(self):
        if self.cancelled or self.finished:
            return
        if not self._steps:
            self._succeeded()
            return
        step = self.step = self._steps.pop(0)
        try:
            args = step.args() if callable(step.args) else step.args
        except JobRefused as e:
            self._refused(e)
            return
        self.step_started.emit(step.label)
        self.output.emit(f"\n> {command_text(args)}\n")
        proc = self._proc = QProcess(self)
        if not step.capture:
            proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
            proc.readyReadStandardOutput.connect(self._on_output)
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        proc.finished.connect(self._on_finished)
        proc.errorOccurred.connect(self._on_error)
        job = start_process(proc, args)
        if self._proc is proc:
            self._job = job
        else:  # failed to start: already reported
            job.close()

    def _upload_args(self):
        self.port = self.upload_port() if self.upload_port else None
        if not self.port:
            raise JobRefused(f"{self.ecu.name}: no board to upload to. Not flashed.")
        self.step.label = f"Uploading to {self.port}"
        return [
            "upload",
            "-p",
            self.port,
            "--fqbn",
            self.ecu.fqbn,
            "--input-dir",
            self.build_path,
            self.sketch_dir,
        ]

    def _core_checked(self, out):
        try:
            installed = core_installed(out, self.platform)
        except ValueError as e:
            raise JobRefused(
                f"Unreadable arduino-cli output ({e}).",
                "arduino-cli output unreadable.",
            ) from e
        if installed:
            self.output.emit(f"{self.platform} is installed.\n")
            return
        self.output.emit(f"{self.platform} is not installed: installing it.\n")
        self._steps[:0] = [
            _Step("Updating the board index", ["core", "update-index"]),
            _Step(f"Installing {self.platform}", ["core", "install", self.platform]),
        ]

    def _on_output(self):
        if self._proc is not None:
            text = self._decoder.decode(bytes(self._proc.readAllStandardOutput()))
            if text:
                self.output.emit(text)

    def _on_error(self, error):
        if error != QProcess.ProcessError.FailedToStart or self.cancelled:
            return
        why = (
            f"Cannot start arduino-cli ({cli_command()[0]}): {self._proc.errorString()}"
        )
        self._kill()
        self.output.emit(f"\n{why}\n")
        self._finish(False, why, "arduino-cli did not start.")

    def _on_finished(self, code, status):
        proc, step = self._proc, self.step
        if self.cancelled or self.finished or proc is None:
            return  # cancel() reports it
        out = ""
        if step.capture:
            out = bytes(proc.readAllStandardOutput()).decode("utf-8", "replace")
            err = bytes(proc.readAllStandardError()).decode("utf-8", "replace")
            if code != 0 and err:
                self.output.emit(err)
        else:
            self._on_output()
            tail = self._decoder.decode(b"", final=True)
            if tail:
                self.output.emit(tail)
        self._kill()  # over: frees it and whatever it left running
        if status != QProcess.ExitStatus.NormalExit or code != 0:
            self.output.emit(f"\n{step.label} failed (exit code {code}).\n")
            self._finish(False, *self._failure(step))
            return
        if step.after is not None:
            try:
                step.after(out)
            except JobRefused as e:
                self._refused(e)
                return
        self._next()

    def _refused(self, e):
        self.output.emit(f"\n{e}\n")
        self._finish(False, str(e), getattr(e, "short", "Not run."))

    def _failure(self, step):
        """(message, short) of a step that exited with an error."""
        if step.label == "Compiling":
            return "Compile failed - see Output.", "Compile failed."
        if step.label.startswith("Uploading"):
            return (
                f"Upload to {self.port} failed - see Output. Is the port open in "
                "a Serial Monitor (Arduino IDE)?",
                f"Upload to {self.port} failed.",
            )
        if step.label.startswith(("Installing", "Updating")):
            return (
                f"{step.label} failed - see Output (it needs the internet).",
                f"{step.label} failed.",
            )
        return f"{step.label} failed - see Output.", f"{step.label} failed."

    def _succeeded(self):
        seconds = time.monotonic() - self._started
        if self.flash:
            message = f"Flashed to {self.port} ({seconds:.0f} s)."
            short = f"Flashed to {self.port}."
        else:
            message = f"Compiled ({seconds:.0f} s)."
            short = "Compiled."
        self.output.emit(f"\n{message}\n")
        self._finish(True, message, short)

    def _finish(self, ok, message, short, cancelled=False):
        if self.finished:
            return
        self.finished = True
        self.step = None
        self.done.emit(
            JobResult(
                ecu=self.ecu.name,
                flash=self.flash,
                ok=ok,
                message=message,
                short=short,
                cancelled=cancelled,
                port=self.port,
                seconds=time.monotonic() - self._started,
                finished_at=time.time(),
            )
        )

    def _kill(self):
        proc, job = self._proc, self._job
        self._proc = self._job = None
        stop_process(proc, job)
        if proc is not None:
            proc.deleteLater()
