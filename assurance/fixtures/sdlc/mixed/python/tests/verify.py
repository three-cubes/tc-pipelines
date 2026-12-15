import re
import tomllib
from pathlib import Path

import idna

root = Path(__file__).resolve().parents[1]
pins = [
    m.group(1)
    for d in tomllib.loads((root.parent / "pyproject.toml").read_text())["project"]["dependencies"]
    if (m := re.fullmatch(r"idna==([\d.]+)", d))
]
if len(pins) != 1:
    raise SystemExit("pyproject.toml must pin idna exactly once")
pinned = pins[0]
if idna.__version__ != pinned or (root / "generated/value.txt").read_text() != f"{pinned}:xn--fa-hia.de\n":
    raise SystemExit("prepared mixed Python service output does not match its input")
