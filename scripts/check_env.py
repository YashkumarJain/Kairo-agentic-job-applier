"""Report whether every pinned package is installed at its pinned version, before running the tests.
A missing package shows up here by name instead of as a confusing test error. Exit code 1 if anything differs.
Usage: python scripts/check_env.py [requirements-train.txt]"""
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

root = Path(__file__).resolve().parents[1]
files = [root / (sys.argv[1] if len(sys.argv) > 1 else "requirements-train.txt")]
pins = {}
while files:
    f = files.pop()
    for line in f.read_text().splitlines():
        line = line.split("#")[0].strip()
        if line.startswith("-r "):
            files.append(f.parent / line[3:].strip())
        elif "==" in line:
            n, v = line.split("==", 1)
            pins[n.strip()] = v.strip()
bad = 0
print(f"Python {sys.version.split()[0]} (pins verified on 3.13)")
for n, v in sorted(pins.items()):
    try:
        got = version(n.split("[")[0])
    except PackageNotFoundError:
        got = None
    if got != v:
        bad += 1
    print(f"  {'ok     ' if got == v else 'MISSING' if got is None else 'DIFFERS'} {n}=={v}" + ("" if got in (v, None) else f" (installed {got})"))
print(f"{len(pins) - bad}/{len(pins)} pins match" + ("" if not bad else " - install with: pip install -r requirements-train.txt"))
sys.exit(1 if bad else 0)
