"""Build the wheel and verify it from a clean virtual environment, outside this checkout.

Usage: python scripts/verify_release_wheel.py [--keep]

Offline only: no credential file is read and no server connects anywhere. The servers that need
credentials are started with every TESTLINK_*, REDMINE_* and QA_* variable removed, so they
must stop with their versioned "startup failed" line; qa-integration-agent-mcp must answer
`initialize` with the package version. Every check runs with a temporary working directory, so
a module imported from this checkout instead of the installed wheel is reported.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
ENTRYPOINTS = (
    "testlink-mcp",
    "redmine-mcp",
    "qa-integration-agent-mcp",
    "testlink-agent",
    "testlink-agent-mcp",
)
CREDENTIAL_SERVERS = ("testlink-mcp", "redmine-mcp")
PACKAGES = ("qa_mcp_contracts", "testlink_mcp", "redmine_mcp", "qa_integration_agent", "testlink_agent_core")
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "verify", "version": "0"}},
}


def package_version() -> str:
    sys.path.insert(0, str(ROOT))
    from qa_mcp_contracts.release import PACKAGE_VERSION

    return PACKAGE_VERSION


def offline_env() -> dict[str, str]:
    prefixes = ("TESTLINK_", "REDMINE_", "QA_", "PYTHONPATH")
    return {key: value for key, value in os.environ.items() if not key.upper().startswith(prefixes)}


def startup_failure_ok(name: str, version: str, stderr: str) -> bool:
    """A credential server without configuration must name itself and the version, then stop."""
    return f"{name} v{version} startup failed" in stderr


def executable(venv: Path, name: str) -> Path:
    scripts = venv / ("Scripts" if os.name == "nt" else "bin")
    return scripts / (name + (".exe" if os.name == "nt" else ""))


def run(cmd: list[str], *, cwd: Path, stdin: str = "", timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd, cwd=cwd, input=stdin, capture_output=True, text=True, encoding="utf-8", timeout=timeout, env=offline_env()
    )


def verify(work: Path, version: str) -> list[str]:
    problems: list[str] = []
    dist = work / "dist"
    built = run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-q", "-w", str(dist), str(ROOT)], cwd=work)
    wheels = sorted(dist.glob("testlink_agent-*.whl"))
    if built.returncode or len(wheels) != 1:
        return [f"wheel build failed: {built.stderr.strip()[-500:]}"]
    if not wheels[0].name.startswith(f"testlink_agent-{version}-"):
        problems.append(f"wheel {wheels[0].name} does not carry version {version}")

    venv = work / "venv"
    run([sys.executable, "-m", "venv", str(venv)], cwd=work)
    python = executable(venv, "python")
    installed = run([str(python), "-m", "pip", "install", "-q", str(wheels[0])], cwd=work)
    if installed.returncode:
        return problems + [f"wheel install failed: {installed.stderr.strip()[-500:]}"]

    probe = (
        "import importlib, importlib.metadata as m, json; "
        f"mods = {list(PACKAGES)!r}; "
        "print(json.dumps({'version': m.version('testlink-agent'), "
        "'files': {n: importlib.import_module(n).__file__ for n in mods}}))"
    )
    result = run([str(python), "-c", probe], cwd=work)
    if result.returncode:
        return problems + [f"import check failed: {result.stderr.strip()[-500:]}"]
    info = json.loads(result.stdout)
    if info["version"] != version:
        problems.append(f"installed metadata version {info['version']} != {version}")
    for module, path in info["files"].items():
        if not Path(path).resolve().is_relative_to(venv.resolve()):
            problems.append(f"{module} loaded from {path}, not from the installed wheel")

    for name in ENTRYPOINTS:
        if not executable(venv, name).is_file():
            problems.append(f"entrypoint {name} missing")
    for name in CREDENTIAL_SERVERS:
        result = run([str(executable(venv, name))], cwd=work, stdin=json.dumps(INITIALIZE) + "\n", timeout=60)
        if not startup_failure_ok(name, version, result.stderr):
            problems.append(f"{name} did not report 'v{version} startup failed' without configuration")
    result = run(
        [str(executable(venv, "qa-integration-agent-mcp"))], cwd=work, stdin=json.dumps(INITIALIZE) + "\n", timeout=60
    )
    try:
        server = json.loads(result.stdout.splitlines()[0])["result"]["serverInfo"]
    except (IndexError, KeyError, ValueError):
        server = None
    if not server or server.get("version") != version:
        problems.append(f"qa-integration-agent-mcp initialize returned {server!r}, expected version {version}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--keep", action="store_true", help="keep the temporary directory for inspection")
    args = parser.parse_args(argv)
    version = package_version()
    work = Path(tempfile.mkdtemp(prefix="verify-wheel-"))
    try:
        problems = verify(work, version)
    finally:
        if args.keep:
            print(f"kept {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)
    if problems:
        print(f"FAILED v{version}:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print(f"OK v{version}: wheel built, installed in a clean venv, {len(ENTRYPOINTS)} entrypoints verified outside the checkout")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
