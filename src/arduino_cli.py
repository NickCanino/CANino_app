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
"""

import json
import os
import subprocess
import tempfile

from PySide6.QtCore import QProcess

from src.utils import app_settings, resource_path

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
