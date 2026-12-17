import sys
import os
import re


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resource_path(relative_path):
    """Absolute path of a bundled resource, given relative to the repo root.

    Frozen (PyInstaller): relative to sys._MEIPASS. From source: relative to the
    repo root, not to src/ (resources/ and tools/ live at the top level).
    """
    base_path = getattr(sys, "_MEIPASS", REPO_ROOT)
    return os.path.join(base_path, relative_path)


ID_FORMATS = ("hex", "dec")  # View -> CAN ID format (TODO 14.4)
EXT_DEC_PREFIX = "e-"  # decimal view: marks a 29-bit ID, e.g. e-291
_HEX_ID = re.compile(r"0[xX][0-9a-fA-F]+")
_DEC_ID = re.compile(r"[0-9]+")  # ASCII digits only: int() also takes "1_0"


SETTINGS_ENV = "CANINO_SETTINGS_FILE"


def app_settings():
    """CANino's user settings: Recent workspaces, replay gaps, Arduino IDE.

    The registry key HKCU\\Software\\CANinoApp\\CANinoApp; an INI file when
    CANINO_SETTINGS_FILE is set. The tests set it: they wrote the user's real
    key before and filled the Recent workspaces menu with dead temp paths
    (found 2026-12-17). Every QSettings of CANino comes from here.
    """
    from PySide6.QtCore import QSettings

    path = os.environ.get(SETTINGS_ENV)
    if path:
        return QSettings(path, QSettings.Format.IniFormat)
    return QSettings("CANinoApp", "CANinoApp")


def format_can_id(frame_id: int, is_ext: bool = False, fmt: str = "hex") -> str:
    """0x123 for 11-bit IDs, 0x00000123 for 29-bit ones (PCAN-View style).

    The width alone tells a standard and an extended frame with the same
    number apart. With fmt="dec" (the decimal view of the tables, TODO 14.4):
    291 for 11-bit IDs, e-291 for 29-bit ones. Files (workspace, CSV, traces)
    and log messages always use hex.
    """
    if fmt == "dec":
        return f"{EXT_DEC_PREFIX}{frame_id}" if is_ext else str(frame_id)
    return f"0x{frame_id:08X}" if is_ext else f"0x{frame_id:03X}"


def id_tooltip(frame_id: int, is_ext: bool) -> str:
    """ID-cell tooltip of the TX/RX tables: ID format and both bases (TODO 14.4)."""
    kind = "29-bit extended" if is_ext else "11-bit standard"
    return f"{kind} ID: {format_can_id(frame_id, is_ext)} = {frame_id}"


def parse_can_id(text) -> int:
    """A typed ID: "0x" + hex digits = hexadecimal, digits only = decimal.

    "0x123" -> 291, "291" -> 291, "123" -> 123 (decimal, not 0x123).
    Raises ValueError for anything else (empty, "1A", "0x", "-5").
    """
    t = (text or "").strip()
    if _HEX_ID.fullmatch(t):
        return int(t[2:], 16)
    if _DEC_ID.fullmatch(t):
        return int(t)
    raise ValueError(f"not a CAN ID: {text!r}")
