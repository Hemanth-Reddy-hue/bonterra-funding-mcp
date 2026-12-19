"""First-run setup. Only the standard library is required before installation."""

import hashlib
import os
import subprocess
import sys
import tempfile
import venv
import xml.etree.ElementTree as ET
from importlib import metadata
from pathlib import Path

from assistance import ROOT

ENV = ROOT / ".venv"
PYTHON = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
PINS = ROOT / "config" / "requirements.txt"
STAMP = ENV / ".demo-verified"


def enter_environment():
    if sys.version_info < (3, 11):  # noqa: UP036 - launcher also runs outside the venv
        raise RuntimeError("Use Python 3.11 or newer to launch demo.py.")
    if not PYTHON.is_file():
        print("Creating the project virtual environment (.venv)...", flush=True)
        venv.create(ENV, with_pip=True)
    if not (ENV / "pyvenv.cfg").is_file():
        raise RuntimeError("The project .venv is not a valid virtual environment.")
    if Path(sys.prefix).resolve() != ENV.resolve():
        result = subprocess.run(
            [str(PYTHON), str(ROOT / "demo.py"), *sys.argv[1:]], check=False
        )
        raise SystemExit(result.returncode)


def missing_pins():
    try:
        from packaging.requirements import Requirement
    except ImportError:
        return ["packaging"]
    missing = []
    for line in PINS.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        req = Requirement(line)
        if req.marker and not req.marker.evaluate():
            continue
        try:
            if metadata.version(req.name) in req.specifier:
                continue
        except metadata.PackageNotFoundError:
            pass
        missing.append(req.name)
    return missing


def fingerprint():
    digest = hashlib.sha256(sys.version.encode())
    paths = [PINS, ROOT / "demo.py"]
    for directory in ("assistance", "tests"):
        paths.extend(sorted((ROOT / directory).rglob("*.py")))
    for path in paths:
        digest.update(path.relative_to(ROOT).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def verify():
    print("Running automated tests on temporary databases...", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "results.xml"
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "tests",
                "-q",
                "--tb=short",
                "--junitxml",
                str(report),
            ],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            check=False,
            env={
                **os.environ,
                "FUND_DB": str(Path(tmp) / "isolated.sqlite3"),
                "PYTEST_ADDOPTS": "",
            },
        )
        if not report.exists():
            raise RuntimeError("Tests stopped before producing a report.")
        suites = ET.parse(report).findall("testsuite")
        total, failed, errors, skipped = [
            sum(int(s.get(key, 0)) for s in suites)
            for key in ("tests", "failures", "errors", "skipped")
        ]
        passed = total - failed - errors - skipped
        print(
            f"Passed: {passed} | Failed: {failed} | Errors: {errors} | Skipped: {skipped}",
            flush=True,
        )
        if result.returncode or not total or failed or errors or skipped:
            raise RuntimeError(
                "Verification incomplete. Fix the reported issue and run demo.py again."
            )


def setup(force=False):
    enter_environment()
    key = fingerprint()
    missing = missing_pins()
    if not force and not missing and STAMP.exists() and STAMP.read_text() == key:
        return
    STAMP.unlink(missing_ok=True)
    if missing:
        print(
            "Installing pinned dependencies from config/requirements.txt...", flush=True
        )
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "-q",
                "-r",
                str(PINS),
            ],
            check=True,
        )
        if missing_pins():
            raise RuntimeError("Installed packages do not match requirements.txt.")
    subprocess.run([sys.executable, "-m", "pip", "check"], check=True)
    verify()
    if fingerprint() != key:
        raise RuntimeError(
            "Files changed during verification. Please relaunch demo.py."
        )
    STAMP.write_text(key)


def initialize_default_database():
    """Publish a complete first-run database without replacing an existing file."""
    from assistance import funding

    if funding.DB.exists() or "FUND_DB" in os.environ:
        return
    funding.DB.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=funding.DB.parent) as tmp:
        fresh = Path(tmp) / "funding.sqlite3"
        funding.reset(fresh)
        try:
            os.link(fresh, funding.DB)
        except FileExistsError:
            return
    print("Created the local sample database.")
