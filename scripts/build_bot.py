"""Build the Python bot into one exe that the desktop app embeds.

usage:  py -3 scripts/build_bot.py
output: desktop/src-tauri/bin/banner-bot.exe
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "build" / "bot"
OUT = ROOT / "desktop" / "src-tauri" / "bin"
# not used by the bot; PyInstaller would pull them in from the environment
EXCLUDE = ["textual", "rich", "pygments", "tkinter", "PIL", "numpy", "pydantic", "IPython", "pytest"]


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    entry = WORK / "entry.py"
    entry.write_text("import sys\nfrom banner_bot.__main__ import main\nsys.exit(main())\n")
    subprocess.run(
        [
            sys.executable, "-m", "PyInstaller", str(entry),
            "--onefile", "--console", "--noconfirm", "--clean",
            "--python-option", "X utf8", "--python-option", "u",
            "--name", "banner-bot",
            "--paths", str(ROOT),
            "--collect-submodules", "banner_bot",
            *[a for m in EXCLUDE for a in ("--exclude-module", m)],
            "--distpath", str(WORK / "dist"),
            "--workpath", str(WORK / "tmp"),
            "--specpath", str(WORK),
        ],
        check=True,
    )
    OUT.mkdir(parents=True, exist_ok=True)
    shutil.copy2(WORK / "dist" / "banner-bot.exe", OUT / "banner-bot.exe")
    print(OUT / "banner-bot.exe")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
