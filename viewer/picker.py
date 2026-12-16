"""Native folder dialog for the Browse button: osascript on macOS, zenity then tkinter elsewhere (tkinter also covers Windows)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

TITLE = "Choose a run folder"
_OSASCRIPT = 'POSIX path of (choose folder with prompt "Select a SynthPKG folder")'


class PickerUnavailable(RuntimeError):
    """No display, or no dialog program that works."""


def _has_display(env: Mapping[str, str], platform: str = sys.platform) -> bool:
    if platform in ("darwin", "win32"):   # the window system needs no environment variable
        return True
    return bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))


def _tkinter_importable() -> bool:
    try:
        import tkinter  # noqa: F401
    except ImportError:
        return False
    return True


def picker_available(env: Mapping[str, str] = os.environ, platform: str = sys.platform) -> bool:
    if platform == "darwin":
        return bool(shutil.which("osascript"))
    return _has_display(env, platform) and bool(shutil.which("zenity") or _tkinter_importable())


def _osascript(runner) -> Path | None:
    done = runner(["osascript", "-e", _OSASCRIPT], capture_output=True, text=True)
    if done.returncode == 0:
        return Path(done.stdout.strip())
    if "-128" in done.stderr:
        return None   # "User canceled."
    raise PickerUnavailable(done.stderr.strip() or f"osascript exited with {done.returncode}")


def _zenity(start: Path | None, runner) -> Path | None:
    cmd = ["zenity", "--file-selection", "--directory", "--title", TITLE]
    if start is not None:
        cmd += ["--filename", f"{start}/"]
    done = runner(cmd, capture_output=True, text=True)
    if done.returncode == 0:
        return Path(done.stdout.strip())
    if done.returncode == 1:
        return None   # cancelled
    raise PickerUnavailable(done.stderr.strip() or f"zenity exited with {done.returncode}")


def _tk(start: Path | None) -> Path | None:
    try:
        import tkinter
        from tkinter import filedialog
    except ImportError as exc:
        raise PickerUnavailable(str(exc)) from exc
    try:
        root = tkinter.Tk()
    except tkinter.TclError as exc:
        raise PickerUnavailable(str(exc)) from exc
    try:
        root.withdraw()
        chosen = filedialog.askdirectory(initialdir=str(start) if start else None, title=TITLE)
    finally:
        root.destroy()
    return Path(chosen) if chosen else None


def pick_folder(start: Path | None = None, env: Mapping[str, str] = os.environ,
                runner=subprocess.run, platform: str = sys.platform) -> Path | None:
    """The chosen folder, or None when the user cancelled. Raises PickerUnavailable when no dialog can open."""
    if platform == "darwin":
        try:
            return _osascript(runner)
        except FileNotFoundError as exc:
            raise PickerUnavailable("osascript not found") from exc
    if not _has_display(env, platform):
        raise PickerUnavailable("no display")
    try:
        return _zenity(start, runner)
    except FileNotFoundError:
        return _tk(start)
