"""A stand-in for arduino-cli in the VAGILETTA tests (TODO 8.12, PLAN section 20).

Run as `python fake_arduino_cli.py <arduino-cli arguments>`. What it answers
comes from a JSON scenario file named by the FAKE_ARDUINO_CLI environment
variable (every key optional):

    {
      "log": "calls.jsonl",          every call's argv appended as a JSON line
      "board_list": {...},           `board list --format json` output
      "board_list_error": "text",    ... or this on stderr, exit 1
      "watch": [{event}, ...],       `board list --watch`: printed indented,
      "watch_exit": false,           then kept running until killed (true: exit 0)
      "core_installed": true,        `core list --format json`
      "steps": {                     compile / upload / core update-index / core install
        "compile": {"code": 0, "out": "text", "sleep": 0.0},
        "upload COM8": {...}         upload to one port (else "upload")
      }
    }

`compile` (exit 0) writes <build-path>/<sketch>.ino.hex; `upload` fails (exit 1)
without that file in --input-dir, like the real one: a flash must upload what
its compile built.

`sketch new` behaves like arduino-cli 1.3.0 (checked 2026-12-17): it refuses
invalid names and an existing <name>.ino (exit 1) and writes the clean sketch.
Output wording differs from the real (localised) CLI: CANino never parses it.
"""

import json
import os
import sys
import time

try:
    import msvcrt
except ImportError:  # not Windows
    msvcrt = None

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))  # the repo root, for src

from src.vagiletta_model import CLEAN_SKETCH, valid_sketch_name  # noqa: E402


def load_scenario():
    path = os.environ.get("FAKE_ARDUINO_CLI")
    if not path:
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def log_call(scenario, argv):
    """One JSON line per call. The VAGILETTA window runs a watch and a scan at
    once: two processes appending interleaved their lines, so each append
    holds a lock on the file's first byte."""
    if not scenario.get("log"):
        return
    line = (json.dumps(argv) + "\n").encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)
    fd = os.open(scenario["log"], flags)
    try:
        if msvcrt is not None:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)  # retries for 10 s
        try:
            os.write(fd, line)  # O_APPEND: at the end whatever the position
        finally:
            if msvcrt is not None:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)


def say(text, stream=sys.stdout):
    stream.write(text)
    stream.flush()


def sketch_new(path):
    name = os.path.basename(os.path.normpath(path))
    if not valid_sketch_name(name):
        say(f"Error creating sketch: invalid sketch name {name!r}\n", sys.stderr)
        return 1
    main = os.path.join(path, name + ".ino")
    if os.path.exists(main):
        say("Error creating sketch: .ino file already exists\n", sys.stderr)
        return 1
    os.makedirs(path, exist_ok=True)
    with open(main, "w", encoding="utf-8", newline="\n") as f:
        f.write(CLEAN_SKETCH)
    say(f"Sketch created in: {os.path.abspath(path)}\n")
    return 0


def hex_file(folder, argv):
    """<folder>/<sketch name>.ino.hex; the sketch folder is the last argument."""
    name = os.path.basename(os.path.normpath(argv[-1]))
    return os.path.join(folder, name + ".ino.hex")


def step(scenario, name):
    spec = (scenario.get("steps") or {}).get(name) or {}
    for line in str(spec.get("out", f"{name} ok\n")).splitlines(keepends=True):
        say(line)
        time.sleep(float(spec.get("line_sleep", 0)))
    time.sleep(float(spec.get("sleep", 0)))
    return int(spec.get("code", 0))


def main(argv):
    scenario = load_scenario()
    log_call(scenario, argv)
    words = [a for a in argv if not a.startswith("-")]
    if words[:1] == ["version"]:
        say("arduino-cli  Version: fake\n")
        return 0
    if words[:2] == ["board", "list"]:
        if "--watch" in argv:
            for event in scenario.get("watch", []):
                say(json.dumps(event, indent=2) + "\n")
            if scenario.get("watch_exit"):
                return 0
            while True:  # like the real one: runs until killed
                time.sleep(0.1)
        if scenario.get("board_list_error"):
            say(scenario["board_list_error"] + "\n", sys.stderr)
            return 1
        say(json.dumps(scenario.get("board_list", {"detected_ports": []}), indent=2))
        return 0
    if words[:2] == ["core", "list"]:
        installed = scenario.get("core_installed", True)
        platforms = [{"id": "arduino:avr", "installed_version": "1.8.8"}]
        say(json.dumps({"platforms": platforms if installed else []}))
        return 0
    if words[:2] == ["sketch", "new"] and len(words) == 3:
        return sketch_new(words[2])
    if words[:1] == ["compile"]:
        code = step(scenario, "compile")
        if code == 0 and "--build-path" in argv:
            build = argv[argv.index("--build-path") + 1]
            os.makedirs(build, exist_ok=True)
            with open(hex_file(build, argv), "w", encoding="utf-8") as f:
                f.write(":00000001FF\n")
        return code
    if words[:1] == ["upload"]:
        if "--input-dir" in argv:
            hex_path = hex_file(argv[argv.index("--input-dir") + 1], argv)
            if not os.path.isfile(hex_path):
                say(f"Error: {hex_path} not found\n", sys.stderr)
                return 1
        port = argv[argv.index("-p") + 1] if "-p" in argv else ""
        steps = scenario.get("steps") or {}
        return step(
            scenario, f"upload {port}" if f"upload {port}" in steps else "upload"
        )
    if words[:2] in (["core", "update-index"], ["core", "install"]):
        return step(scenario, " ".join(words[:2]))
    say(f"fake arduino-cli: unknown command {argv}\n", sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
