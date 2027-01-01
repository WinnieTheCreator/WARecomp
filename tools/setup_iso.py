#!/usr/bin/env python3
"""Extract a user-supplied Worms Armageddon ISO (any filename) into git-ignored game/ and original/."""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def find_7z() -> str:
    for name in ("7z", "7zz", "7za"):
        found = shutil.which(name)
        if found:
            return found
    win_default = Path(r"C:\Program Files\7-Zip\7z.exe")
    if win_default.is_file():
        return str(win_default)
    raise SystemExit("7-Zip (7z) is required to extract the ISO with Joliet long filenames.")


def extract(seven_zip: str, archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    subprocess.run([seven_zip, "x", "-y", f"-o{dest}", str(archive)], check=True)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Stage a user-supplied Worms Armageddon ISO into git-ignored game/ and original/."
    )
    parser.add_argument("--iso", required=True, type=Path, help="Path to your Worms Armageddon ISO file (any filename).")
    parser.add_argument("--update", type=Path, help="Optional path to official Worms Armageddon v3.8.1 CD update installer.")
    args = parser.parse_args()

    iso_path = args.iso.expanduser().resolve()
    if not iso_path.is_file():
        raise SystemExit(f"ISO not found: {iso_path}")

    seven_zip = find_7z()
    game_dir = ROOT / "game"
    original_dir = ROOT / "original"
    original_dir.mkdir(parents=True, exist_ok=True)

    print(f"Extracting {iso_path.name} -> {game_dir}")
    extract(seven_zip, iso_path, game_dir)

    if args.update:
        upd_path = args.update.expanduser().resolve()
        if not upd_path.is_file():
            raise SystemExit(f"Update installer not found: {upd_path}")
        print(f"Applying update {upd_path.name} -> {game_dir}")
        extract(seven_zip, upd_path, game_dir)

    wa_exe = next((p for p in game_dir.iterdir() if p.name.lower() == "wa.exe"), None)
    if not wa_exe:
        raise SystemExit("WA.exe was not found in the extracted files. Provide the v3.8.1 CD update via --update if your ISO only contains an installer.")

    shutil.copy2(wa_exe, original_dir / "WA.exe")
    print(f"Staged {wa_exe} -> {original_dir / 'WA.exe'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
