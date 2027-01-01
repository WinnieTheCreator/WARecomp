#!/usr/bin/env python3
"""One-command WARecomp setup, build, and serve driver.

Designed to be launched by run.bat (or directly with the project venv):

    run.bat                     auto-detect inputs/tools, build if needed, serve
    run.bat --rebuild           regenerate and rebuild before serving
    run.bat "C:\\path\\wa.iso"   use a specific ISO for the one-time extraction

Environment variables WA_ISO, WA_UPDATE, GHIDRA_HOME, EMSDK, PORT, JOBS and
OPEN_BROWSER are honoured as overrides. Missing files/tools are searched for in
the project folder and common local folders, then prompted for interactively.
"""

from __future__ import annotations

import argparse
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
SITE_WASM = BUILD / "web" / "site" / "ArmageddonRecomp.wasm"
TABLE_C = BUILD / "recomp" / "gen" / "table.c"
ORIGINAL_EXE = ROOT / "original" / "WA.exe"
LISTINGS_TSV = ROOT / "analysis" / "WA.exe" / "functions.tsv"
BUILD_LOG_TAIL = 25


class SetupError(RuntimeError):
    """A setup step failed with an actionable message."""


def _clean_path(value: str | os.PathLike[str] | None) -> Path | None:
    if value is None:
        return None
    text = os.fspath(value).strip().strip('"').strip("'")
    return Path(text).expanduser() if text else None


def _home_bases() -> list[Path]:
    home = Path.home()
    bases = [ROOT, ROOT.parent, home, home / "Desktop", home / "Downloads"]
    onedrive = Path(os.environ.get("OneDrive", "")) if os.environ.get("OneDrive") else None
    if onedrive is not None:
        bases += [onedrive / "Desktop", onedrive / "Downloads"]
        bases.append(onedrive)
    seen: list[Path] = []
    for base in bases:
        if base not in seen and base.is_dir():
            seen.append(base)
    return seen


def _glob_paths(bases: list[Path], patterns: list[str], want_dir: bool = False) -> list[Path]:
    found: list[Path] = []
    seen: set[Path] = set()
    for base in bases:
        for pattern in patterns:
            try:
                matches = sorted(base.glob(pattern), key=lambda p: str(p).lower())
            except OSError:
                continue
            for match in matches:
                if want_dir and match.is_dir():
                    chosen = match
                elif not want_dir and match.is_file():
                    chosen = match
                else:
                    continue
                if chosen not in seen:
                    seen.add(chosen)
                    found.append(chosen)
    return found


def _is_ghidra(path: Path | None) -> bool:
    return bool(path and path.is_dir() and (
        (path / "support" / "analyzeHeadless.bat").is_file()
        or (path / "support" / "analyzeHeadless").is_file()))


def _is_emsdk(path: Path | None) -> bool:
    return bool(path and path.is_dir() and (
        (path / "emsdk_env.bat").is_file() or (path / "emsdk_env.sh").is_file()))


def _pick_path(title: str, kind: str, filetypes: list[tuple[str, str]] | None = None) -> Path | None:
    """Ask for a file/folder with a native dialog, falling back to console input."""
    if not sys.stdin.isatty():
        return None
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except tk.TclError:
            pass
        if kind == "dir":
            selected = filedialog.askdirectory(title=title)
        else:
            selected = filedialog.askopenfilename(title=title, filetypes=filetypes or [("All files", "*.*")])
        root.destroy()
        if selected:
            return Path(selected)
    except Exception:
        pass

    while True:
        hint = "Drag the file into this window or paste its path (leave blank to cancel):"
        if kind == "dir":
            hint = "Paste the folder path (leave blank to cancel):"
        try:
            answer = input(f"{title}\n{hint}\n> ").strip()
        except EOFError:
            return None
        if not answer:
            return None
        path = _clean_path(answer)
        if path and ((kind == "dir" and path.is_dir()) or (kind == "file" and path.is_file())):
            return path
        print(f"Not found: {answer}")


def find_iso(explicit: Path | None) -> Path | None:
    for candidate in (explicit, _clean_path(os.environ.get("WA_ISO"))):
        if candidate and candidate.is_file():
            return candidate.resolve()
    bases = _home_bases()
    wool_dirs = [b / "WormsArmageddon" for b in bases if (b / "WormsArmageddon").is_dir()]
    glob_bases = bases + wool_dirs + [d / "local" / "retail" for d in wool_dirs]
    matches = _glob_paths(glob_bases, ["*.iso", "*.ISO"])
    if matches:
        return matches[0]
    return _pick_path("Select your Worms Armageddon ISO", "file", [("Disc images", "*.iso"), ("All files", "*.*")])


def find_update(explicit: Path | None) -> Path | None:
    for candidate in (explicit, _clean_path(os.environ.get("WA_UPDATE"))):
        if candidate and candidate.is_file():
            return candidate.resolve()
    bases = _home_bases()
    wool_dirs = [b / "WormsArmageddon" for b in bases if (b / "WormsArmageddon").is_dir()]
    glob_bases = (
        bases
        + wool_dirs
        + [d / "local" / "retail" / "wa_381_update" for d in wool_dirs]
        + [d / "local" / "retail" for d in wool_dirs]
    )
    matches = _glob_paths(glob_bases, ["WA_update*.exe", "wa_update*.exe", "*381*Installer*.exe"])
    if matches:
        return matches[0]
    return _pick_path(
        "Select the official WA v3.8.1 CD update installer (Cancel to skip)",
        "file",
        [("Installers", "*.exe"), ("All files", "*.*")],
    )


def find_ghidra(explicit: Path | None) -> Path | None:
    for candidate in (
        explicit,
        _clean_path(os.environ.get("GHIDRA_HOME")),
        _clean_path(os.environ.get("GHIDRA_INSTALL_DIR")),
    ):
        if _is_ghidra(candidate):
            return candidate.resolve()
    bases = _home_bases()
    wool_dirs = [b / "WormsArmageddon" for b in bases if (b / "WormsArmageddon").is_dir()]
    candidates = _glob_paths(
        [ROOT, *wool_dirs], ["ghidra*", "tools/ghidra*", "local/tools/ghidra*"], want_dir=True
    )
    candidates += _glob_paths(bases, ["ghidra*", "*/local/tools/ghidra*"], want_dir=True)
    drive_roots = [Path(p) for p in ("C:/", "C:/tools", "C:/Program Files") if Path(p).is_dir()]
    candidates += _glob_paths(drive_roots, ["ghidra*"], want_dir=True)
    for candidate in candidates:
        if _is_ghidra(candidate):
            return candidate.resolve()
    picked = _pick_path("Select your Ghidra folder (contains support/analyzeHeadless)", "dir")
    if _is_ghidra(picked):
        return picked.resolve()
    if picked is not None:
        raise SetupError(f"{picked} does not look like a Ghidra folder (missing support/analyzeHeadless).")
    return None


def find_emsdk(explicit: Path | None) -> Path | None:
    for candidate in (explicit, _clean_path(os.environ.get("EMSDK"))):
        if _is_emsdk(candidate):
            return candidate.resolve()
    bases = _home_bases()
    wool_dirs = [b / "WormsArmageddon" for b in bases if (b / "WormsArmageddon").is_dir()]
    candidates = _glob_paths(
        [ROOT, *wool_dirs], ["emsdk", "emsdk*", "tools/emsdk", "local/tools/emsdk"], want_dir=True
    )
    candidates += _glob_paths(bases, ["emsdk", "emsdk*", "*/local/tools/emsdk"], want_dir=True)
    drive_roots = [Path(p) for p in ("C:/", "C:/tools", "C:/Program Files") if Path(p).is_dir()]
    candidates += _glob_paths(drive_roots, ["emsdk", "emsdk*"], want_dir=True)
    for candidate in candidates:
        if _is_emsdk(candidate):
            return candidate.resolve()
    picked = _pick_path("Select your Emscripten SDK folder (contains emsdk_env)", "dir")
    if _is_emsdk(picked):
        return picked.resolve()
    if picked is not None:
        raise SetupError(f"{picked} does not look like an emsdk folder (missing emsdk_env.bat/sh).")
    return None


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _run_streamed(command: list[str], cwd: Path = ROOT, env: dict[str, str] | None = None) -> None:
    print("  " + " ".join(f'"{c}"' if " " in c else c for c in command), flush=True)
    result = subprocess.run(command, cwd=cwd, env=env)
    if result.returncode != 0:
        raise SetupError(f"Command failed with exit code {result.returncode}.")


def ensure_game_files(iso_arg: Path | None, update_arg: Path | None) -> None:
    if ORIGINAL_EXE.is_file():
        return
    print("[setup] Extracting the game files (one time)...", flush=True)
    iso = find_iso(iso_arg)
    if iso is None:
        raise SetupError(
            "No Worms Armageddon ISO was found. Put your .iso in the project folder, "
            "pass it as the first argument, or set WA_ISO."
        )
    print(f"  ISO:    {iso}", flush=True)
    update = find_update(update_arg)
    if update:
        print(f"  Update: {update}", flush=True)
    else:
        print("  Update: not found (continuing with the ISO only)", flush=True)
    command = [sys.executable, "-u", str(ROOT / "tools" / "setup_iso.py"), "--iso", str(iso)]
    if update:
        command += ["--update", str(update)]
    _run_streamed(command)
    if not ORIGINAL_EXE.is_file():
        raise SetupError("original/WA.exe is still missing after extraction.")


def ensure_listings(ghidra_arg: Path | None) -> None:
    if LISTINGS_TSV.is_file():
        return
    print("[setup] Exporting Ghidra listings for WA.exe (one time, a few minutes)...", flush=True)
    ghidra = find_ghidra(ghidra_arg)
    if ghidra is None:
        raise SetupError(
            "Ghidra was not found. Install Ghidra 12+, then set GHIDRA_HOME or pass --ghidra PATH."
        )
    print(f"  Ghidra: {ghidra}", flush=True)
    headless = ghidra / "support" / ("analyzeHeadless.bat" if os.name == "nt" else "analyzeHeadless")
    analysis = ROOT / "analysis"
    (analysis / "ghidra").mkdir(parents=True, exist_ok=True)
    _run_streamed([
        str(headless),
        str(analysis / "ghidra"),
        "ArmageddonRecomp",
        "-import", str(ORIGINAL_EXE),
        "-overwrite",
        "-scriptPath", str(ROOT / "tools"),
        "-postScript", "ExportAsmFast.java", str(analysis),
    ])
    if not LISTINGS_TSV.is_file():
        raise SetupError("Ghidra finished but analysis/WA.exe/functions.tsv was not produced.")


def emscripten_env(emsdk: Path, base: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if base is None else base)
    if os.name == "nt":
        script = emsdk / "emsdk_env.bat"
        if not script.is_file():
            raise SetupError(f"{emsdk} has no emsdk_env.bat")
        result = subprocess.run(
            f'call "{script}" >nul && set',
            shell=True,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode != 0:
            raise SetupError(f"Could not activate Emscripten at {emsdk}.")
        for line in result.stdout.splitlines():
            key, sep, value = line.partition("=")
            if sep and key:
                env[key] = value
    else:
        script = emsdk / "emsdk_env.sh"
        if not script.is_file():
            raise SetupError(f"{emsdk} has no emsdk_env.sh")
        result = subprocess.run(
            ["bash", "-c", f'source "{script}" >/dev/null 2>&1 && env -0'],
            cwd=ROOT,
            capture_output=True,
        )
        if result.returncode != 0:
            raise SetupError(f"Could not activate Emscripten at {emsdk}.")
        for entry in result.stdout.decode("utf-8", "replace").split("\0"):
            key, sep, value = entry.partition("=")
            if sep and key:
                env[key] = value
    env["EMSDK"] = str(emsdk)
    return env


def _progress_line(bar: str, elapsed: int, phase: str, last: str) -> str:
    minutes, seconds = divmod(elapsed, 60)
    if last:
        last = last.strip().replace("\r", " ").replace("\n", " ")
        if len(last) > 84:
            last = last[:81] + "..."
    return f"[5/5] Build [{bar}] {minutes:02d}:{seconds:02d} {phase} | {last or '...'}"


def build_web(jobs: int, regenerate: bool, emsdk_arg: Path | None = None) -> None:
    emsdk = find_emsdk(emsdk_arg)
    if emsdk is None:
        raise SetupError(
            "Emscripten was not found. Install the emsdk, then set EMSDK or pass --emsdk PATH."
        )
    print(f"[5/5] Building WebAssembly runtime (Emscripten: {emsdk})...", flush=True)
    env = emscripten_env(emsdk)
    command = [
        sys.executable, "-u", str(ROOT / "tools" / "build.py"),
        "--target", "web", "--jobs", str(jobs),
    ]
    if regenerate:
        command.insert(4, "--regenerate")

    proc = subprocess.Popen(
        command,
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    lines: list[str] = []
    messages: queue.Queue[str | None] = queue.Queue()

    def reader() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            messages.put(line.rstrip("\r\n"))
        messages.put(None)

    threading.Thread(target=reader, daemon=True).start()

    interactive = sys.stdout.isatty()
    start = time.monotonic()
    last = ""
    phase = "preparing"
    compile_current = compile_total = 0
    last_render = 0.0
    last_plain = 0.0
    finished = False
    compile_re = re.compile(r"\[\s*(\d+)\s*/\s*(\d+)\]")
    width = 0

    while not finished:
        while True:
            try:
                item = messages.get_nowait()
            except queue.Empty:
                break
            if item is None:
                finished = True
                break
            lines.append(item)
            if item:
                last = item
            match = compile_re.search(item)
            if match:
                compile_current, compile_total = int(match.group(1)), int(match.group(2))
                phase = "compiling"
            elif "Staged WA-only" in item:
                phase = "staging web site"
            elif "Web site in " in item:
                phase = "finishing"
            elif "entry_points:" in item and phase == "preparing":
                phase = "translating WA.exe (first run can take ~40 min)"

        now = time.monotonic()
        elapsed = int(now - start)
        if interactive and now - last_render >= 0.25:
            if compile_total and phase == "compiling":
                fraction = min(max(compile_current / compile_total, 0.0), 1.0)
                filled = int(fraction * 20)
                bar = "#" * filled + "." * (20 - filled)
                phase_text = f"compiling {compile_current}/{compile_total}"
            else:
                slot = int((now - start) * 1.5) % 21
                bar = "#" * slot + "." * (20 - slot)
                phase_text = phase
            text = _progress_line(bar, elapsed, phase_text, last)
            padded = text.ljust(width)
            width = max(width, len(text))
            sys.stdout.write("\r" + padded)
            sys.stdout.flush()
            last_render = now
        elif not interactive and now - last_plain >= 30.0:
            bar = "." * 20
            print(_progress_line(bar, elapsed, phase, last), flush=True)
            last_plain = now
        if not finished:
            time.sleep(0.05)

    if interactive:
        sys.stdout.write("\r" + " " * width + "\r")
        sys.stdout.flush()
    returncode = proc.wait()
    if returncode != 0:
        print(f"[5/5] Build FAILED (exit code {returncode}). Last lines:", flush=True)
        print()
        for line in lines[-BUILD_LOG_TAIL:]:
            print(line)
        raise SetupError(f"WebAssembly build failed (exit code {returncode}).")
    print("[5/5] Build complete.", flush=True)


def port_already_serving(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            pass
    except OSError:
        return False
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1.5) as response:
            return response.status == 200
    except Exception:
        return False


def serve(port: int, open_browser: bool) -> int:
    url = f"http://127.0.0.1:{port}/"
    if port_already_serving(port):
        print(f"Server already running at {url}", flush=True)
        if open_browser:
            webbrowser.open(url)
        return 0
    print()
    print(f"Starting server at {url}", flush=True)
    proc = subprocess.Popen(
        [sys.executable, "-u", str(ROOT / "tools" / "serve_web.py"), "--serve", str(port)],
        cwd=ROOT,
    )
    if open_browser:
        def open_when_ready() -> None:
            deadline = time.monotonic() + 15.0
            while proc.poll() is None and time.monotonic() < deadline:
                if port_already_serving(port):
                    webbrowser.open(url)
                    return
                time.sleep(0.2)

        threading.Thread(target=open_when_ready, daemon=True).start()
    return proc.wait()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("iso", nargs="?", type=Path, help="Worms Armageddon ISO (first run only)")
    parser.add_argument("update", nargs="?", type=Path, help="official v3.8.1 update installer (optional)")
    parser.add_argument("--rebuild", action="store_true", help="force translation regeneration and rebuild")
    parser.add_argument("--iso", dest="iso_opt", type=Path, help="ISO path override")
    parser.add_argument("--update", dest="update_opt", type=Path, help="update installer path override")
    parser.add_argument("--ghidra", type=Path, help="Ghidra folder override")
    parser.add_argument("--emsdk", type=Path, help="Emscripten SDK folder override")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8080")))
    parser.add_argument("--jobs", type=int, default=int(os.environ.get("JOBS", "0") or 0))
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser automatically")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    iso = args.iso_opt or args.iso
    update = args.update_opt or args.update
    jobs = args.jobs if args.jobs > 0 else min(os.cpu_count() or 2, 6)
    open_browser = not args.no_browser and os.environ.get("OPEN_BROWSER", "1") != "0"

    print("=" * 60)
    print(" WARecomp quick start")
    print(f" Project: {ROOT}")
    print("=" * 60, flush=True)
    try:
        needs_build = args.rebuild or not SITE_WASM.is_file()
        regenerate = args.rebuild or not TABLE_C.is_file()
        if regenerate or needs_build:
            # A regeneration reads WA.exe and its listings; a plain build only needs Emscripten.
            if regenerate:
                ensure_game_files(iso, update)
                ensure_listings(args.ghidra)
            build_web(jobs, regenerate, args.emsdk)
        return serve(args.port, open_browser)
    except SetupError as error:
        print()
        print(f"[ERROR] {error}", flush=True)
        return 1
    except KeyboardInterrupt:
        print()
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
