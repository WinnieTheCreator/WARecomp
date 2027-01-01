# WARecomp

Static x86 binary recompilation of **Worms Armageddon (`WA.exe` v3.8.1)** to **WebAssembly + WebGPU** using [`recomp-kit`](https://github.com/dogukanduran/recomp-kit).

---

## Requirements

- Your own *Worms Armageddon* CD-ROM ISO image (any filename) + official v3.8.1 CD update
- **7-Zip** (`7z`) for extracting Joliet long filenames
- **Ghidra 12+** + **JDK 21+** (headless disassembly export)
- **CMake**, **Ninja**, **Python 3**, and **Emscripten** (`emcc`)

---

## Build & Run

```bash
git clone --recurse-submodules https://github.com/WinnieTheCreator/WARecomp && cd WARecomp
python3 -m venv .venv && .venv/bin/pip install -r kit/requirements-dev.txt

# 1. Extract your own Worms Armageddon ISO (any filename) into git-ignored game/ and original/
.venv/bin/python tools/setup_iso.py --iso "/path/to/your-worms-iso.iso" --update "/path/to/WA_update-3.8.1_[CD]_Installer.exe"

# 2. Export disassembly listings from your local WA.exe
GHIDRA_HOME=/path/to/ghidra tools/export_listings.sh

# 3. Activate Emscripten and build the WebAssembly runtime
source /path/to/emsdk/emsdk_env.sh
.venv/bin/python tools/build.py --target web --jobs 3

# 4. Serve locally
.venv/bin/python -u tools/serve_web.py --serve 8080
```

### Providing Your ISO in the Browser

When served without a pre-packed `assets.pak`, the launcher prompts you to **Select ISO…** or drag and drop **any `.iso` file** directly into the page. The browser worker parses ISO 9660 + Joliet long filenames locally and stores the extracted assets in Origin Private File System (OPFS) — nothing is uploaded to any server.

---

## Verification

```bash
node tests/stream-buffer.test.cjs
python3 tools/check_kit.py
python3 tools/check_publication.py
```

## License

Handwritten files in this repository are [MIT-licensed](LICENSE). `kit/` carries its own license. *Worms Armageddon* and all of its content belong to their respective owners; see [NOTICE](NOTICE).

---

> **Legal Notice:** This repository contains **zero** copyrighted *Worms Armageddon* binaries, game assets, or lifted code. You must supply your own legally owned copy of *Worms Armageddon* (ISO disc image — any filename).
