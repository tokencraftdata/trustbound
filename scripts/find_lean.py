"""Find the pinned Lean 4.19.0 binary without a hand-typed path.

Order: an explicit path (``--lean``), then ``TRUSTBOUND_LEAN``, then
``elan which lean`` (run inside ``formal/``, so ``formal/lean-toolchain``
selects 4.19.0), then the elan toolchain directory, then ``lean`` on ``PATH``.
An explicit path or ``TRUSTBOUND_LEAN`` is used as given; it is never replaced
by another candidate. Every candidate is resolved to the real toolchain binary
(not the elan proxy), so child processes do not depend on ``PATH`` or on elan's
directory overrides.

Run as a script to print the path, e.g. ``LEAN="$(python scripts/find_lean.py)"``.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LEAN_VERSION = "4.19.0"
TOOLCHAIN = f"leanprover/lean4:v{LEAN_VERSION}"
TOOLCHAIN_DIR = f"leanprover--lean4---v{LEAN_VERSION}"
ENV_VAR = "TRUSTBOUND_LEAN"
INSTALL_HINT = f"""\
Install Lean {LEAN_VERSION} with elan (https://github.com/leanprover/elan):

  curl https://elan.lean-lang.org/elan-init.sh -sSf | sh -s -- -y --default-toolchain none
  source "$HOME/.elan/env"
  elan toolchain install {TOOLCHAIN}

`elan default` alone does not download a toolchain; `elan toolchain install` does.
Then rerun this command without --lean, or pass --lean /path/to/bin/lean
(or set {ENV_VAR}) to use a Lean {LEAN_VERSION} installed some other way."""


class LeanNotFound(SystemExit):
    """Raised with a message that says what was tried and how to install Lean."""


def _run(command: list[str], timeout: float = 60) -> str | None:
    try:
        result = subprocess.run(command, cwd=ROOT / "formal", capture_output=True,
                                text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def lean_version(lean: Path) -> str | None:
    """The ``lean --version`` line, or None if the binary does not run."""
    return _run([str(lean), "--version"])


def _real_binary(lean: Path) -> Path:
    """Map an elan proxy (or a symlink) to the toolchain's own ``bin/lean``."""
    prefix = _run([str(lean), "--print-prefix"])
    if prefix:
        real = Path(prefix) / "bin" / lean.name
        if real.is_file():
            return real.resolve()
    return lean.resolve()


def _elan() -> str | None:
    found = shutil.which("elan")
    if found:
        return found
    home = Path(os.environ.get("ELAN_HOME", Path.home() / ".elan"))
    candidate = home / "bin" / "elan"
    return str(candidate) if candidate.is_file() else None


def _candidates() -> tuple[list[tuple[str, Path]], list[str]]:
    found: list[tuple[str, Path]] = []
    notes: list[str] = []
    elan = _elan()
    if elan is None:
        notes.append("elan: not found on PATH or in ~/.elan/bin")
    else:
        which = _run([elan, "which", "lean"])
        if which:
            found.append(("elan which lean", Path(which)))
        else:
            notes.append(f"elan which lean: failed ({TOOLCHAIN} is probably not installed)")
    home = Path(os.environ.get("ELAN_HOME", Path.home() / ".elan"))
    found.append(("elan toolchain directory", home / "toolchains" / TOOLCHAIN_DIR / "bin" / "lean"))
    on_path = shutil.which("lean")
    if on_path:
        found.append(("lean on PATH", Path(on_path)))
    else:
        notes.append("lean on PATH: not found")
    return found, notes


def _check(source: str, lean: Path) -> tuple[Path, str] | str:
    """Return (binary, version) for a good candidate, else a one-line reason."""
    lean = lean.expanduser()
    if not lean.is_file():
        return f"{source}: {lean} does not exist"
    version = lean_version(lean)
    if version is None:
        return f"{source}: {lean} did not run `lean --version`"
    if f"version {LEAN_VERSION}," not in version:
        return f"{source}: {lean} is {version!r}, not Lean {LEAN_VERSION}"
    return _real_binary(lean), version


def find_lean(explicit: Path | str | None = None) -> tuple[Path, str]:
    """Return the Lean 4.19.0 binary and its version line, or exit with install steps."""
    if explicit is not None or os.environ.get(ENV_VAR):
        source = "--lean" if explicit is not None else ENV_VAR
        result = _check(source, Path(explicit if explicit is not None else os.environ[ENV_VAR]))
        if isinstance(result, str):
            raise LeanNotFound(f"Lean {LEAN_VERSION} not found.\n  {result}\n\n{INSTALL_HINT}")
        return result
    candidates, reasons = _candidates()
    for source, lean in candidates:
        result = _check(source, lean)
        if not isinstance(result, str):
            return result
        reasons.append(result)
    tried = "\n".join(f"  {reason}" for reason in reasons)
    raise LeanNotFound(f"Lean {LEAN_VERSION} not found. Tried:\n{tried}\n\n{INSTALL_HINT}")


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lean", type=Path, help=f"use this binary (must be Lean {LEAN_VERSION})")
    args = parser.parse_args()
    lean, version = find_lean(args.lean)
    print(version, file=sys.stderr)
    print(lean)


if __name__ == "__main__":
    main()
