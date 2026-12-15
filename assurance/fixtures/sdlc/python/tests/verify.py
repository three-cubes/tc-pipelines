import os
import re
import tomllib
from pathlib import Path

import idna

root = Path(__file__).resolve().parents[1]
pins = [
    m.group(1)
    for d in tomllib.loads((root / "pyproject.toml").read_text())["project"]["dependencies"]
    if (m := re.fullmatch(r"idna==([\d.]+)", d))
]
if len(pins) != 1:
    raise SystemExit("pyproject.toml must pin idna exactly once")
pinned = pins[0]
if idna.__version__ != pinned:
    raise SystemExit(f"expected locked idna {pinned}, got {idna.__version__}")
environment = Path(os.environ["VIRTUAL_ENV"]).resolve()
if not Path(idna.__file__).resolve().is_relative_to(environment):
    raise SystemExit("idna was not imported from the locked task environment")
expected = f"{pinned}:xn--fa-hia.de\n"
actual = (root / "generated/value.txt").read_text()
if actual != expected:
    raise SystemExit("prepared Python consumer output does not match its input")
