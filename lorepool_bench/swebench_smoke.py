"""Run one SWE-bench task with its gold patch and check that it resolves.

This calls the official Docker harness (``python -m swebench.harness.run_evaluation``)
on a single instance. It does not reimplement evaluation. The instance
``sympy__sympy-20590`` is the one the SWE-bench quickstart uses to check that
gold patches resolve, and ``SWE-bench/SWE-bench_Lite`` is the harness default
dataset:

https://github.com/SWE-bench/SWE-bench/blob/main/docs/guides/quickstart.md
https://github.com/SWE-bench/SWE-bench/blob/main/docs/reference/harness.md

The SWE-bench README recommends an x86_64 machine with at least 120GB of free
storage, 16GB of RAM, and 8 CPU cores for evaluation. One instance needs a
Docker daemon and enough disk for that instance's image. This module does not
measure the image size.

Success means the harness report lists the instance in ``resolved_ids``.
SWE-bench 5.0.2 (the PyPI release this script was checked against) writes that
summary to ``gold.<run_id>.json`` in the working directory, because ``--predictions_path
gold`` sets the model name to ``gold`` and ``--report_dir`` defaults to ``.``.
Per-instance logs go to ``logs/run_evaluation/<run_id>/gold/<instance_id>/``.
A newer checkout of the harness writes ``logs/evaluation/<run_id>/results.json``
instead. This script accepts either summary, and the per-instance ``report.json``
if the summary is absent.

The default test suite does not run this script. An environment without Docker
cannot produce a SWE-bench result; ``main`` exits 2 in that case and does not
treat the skip as a pass.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

DEFAULT_DATASET = "SWE-bench/SWE-bench_Lite"
DEFAULT_SPLIT = "test"
DEFAULT_INSTANCE_ID = "sympy__sympy-20590"
DEFAULT_RUN_ID = "lorepool-gold-smoke"
DEFAULT_TIMEOUT = 1800
HARNESS_MODULE = "swebench.harness.run_evaluation"

DISK_GUIDANCE = (
    "SWE-bench's README recommends an x86_64 machine with at least 120GB of free "
    "storage, 16GB of RAM, and 8 CPU cores for evaluation. A single instance still "
    "needs Docker and room for that instance's image; this script does not know "
    "the image size in advance."
)


def harness_command(
    *,
    python: str,
    dataset: str,
    split: str,
    instance_id: str,
    run_id: str,
    timeout: int,
) -> list[str]:
    """Argv for the official harness, applying the dataset's gold patch."""
    return [
        python,
        "-m",
        HARNESS_MODULE,
        "--dataset_name",
        dataset,
        "--split",
        split,
        "--predictions_path",
        "gold",
        "--instance_ids",
        instance_id,
        "--max_workers",
        "1",
        "--timeout",
        str(timeout),
        "--run_id",
        run_id,
    ]


def summary_report_candidates(workdir: Path, run_id: str) -> list[Path]:
    """Summary files written by SWE-bench 5.0.2 and by later harness checkouts."""
    return [
        workdir / f"gold.{run_id}.json",
        workdir / "logs" / "evaluation" / run_id / "results.json",
    ]


def instance_report_candidates(workdir: Path, run_id: str, instance_id: str) -> list[Path]:
    """Per-instance ``report.json`` paths for SWE-bench 5.0.2 and later checkouts."""
    return [
        workdir / "logs" / "run_evaluation" / run_id / "gold" / instance_id / "report.json",
        workdir / "logs" / "evaluation" / run_id / "gold" / instance_id / "report.json",
    ]


def find_summary_report(workdir: Path, run_id: str) -> Path | None:
    for path in summary_report_candidates(workdir, run_id):
        if path.is_file():
            return path
    matches = sorted(path for path in workdir.glob(f"*.{run_id}.json") if path.is_file())
    return matches[0] if matches else None


def find_instance_report(workdir: Path, run_id: str, instance_id: str) -> Path | None:
    for path in instance_report_candidates(workdir, run_id, instance_id):
        if path.is_file():
            return path
    return None


def instance_report_resolved(report: Mapping[str, Any], instance_id: str) -> bool:
    """True when one instance's ``report.json`` marks that instance resolved."""
    entry = report.get(instance_id)
    if not isinstance(entry, Mapping) or "resolved" not in entry:
        raise ValueError(f"report.json has no resolved flag for {instance_id}")
    return bool(entry["resolved"])


def instance_resolved(results: Mapping[str, Any], instance_id: str) -> bool:
    """True when the harness report lists ``instance_id`` as resolved.

    Raises ``ValueError`` when the report does not have a ``resolved_ids`` list,
    so a malformed file cannot be read as a pass.
    """
    resolved_ids = results.get("resolved_ids")
    if not isinstance(resolved_ids, list):
        raise ValueError("results.json has no resolved_ids list")
    return instance_id in resolved_ids


def docker_problem() -> str | None:
    """Return an error string when Docker cannot run, else None."""
    if shutil.which("docker") is None:
        return (
            "Docker is not available: the docker command was not found on PATH, "
            "and there is no Docker daemon to run the SWE-bench harness. "
            "This smoke test was not run."
        )
    try:
        completed = subprocess.run(
            ["docker", "info"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return (
            f"Docker is not available: `docker info` could not be run ({exc}). "
            "This smoke test was not run."
        )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        message = (
            "Docker is not available: `docker info` exited "
            f"{completed.returncode}. This smoke test was not run."
        )
        if detail:
            message = f"{message}\n{detail}"
        return message
    return None


def swebench_problem() -> str | None:
    """Return an error string when the official harness is not installed."""
    try:
        import swebench.harness.run_evaluation  # noqa: F401
    except ImportError as exc:
        return (
            "The official SWE-bench harness is not installed "
            f"({exc}). Install it with: uv sync --extra swebench. "
            "This smoke test was not run."
        )
    return None


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run one SWE-bench Lite instance with its gold patch and require it to resolve."
        )
    )
    parser.add_argument("--dataset", default=DEFAULT_DATASET)
    parser.add_argument("--split", default=DEFAULT_SPLIT)
    parser.add_argument("--instance-id", default=DEFAULT_INSTANCE_ID)
    parser.add_argument("--run-id", default=DEFAULT_RUN_ID)
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    parser.add_argument(
        "--workdir",
        type=Path,
        default=Path.cwd(),
        help="Directory the harness writes logs/ into. Default: current directory.",
    )
    parser.add_argument(
        "--python",
        default=sys.executable,
        help="Python used to launch the harness. Default: this interpreter.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    workdir = args.workdir.resolve()
    workdir.mkdir(parents=True, exist_ok=True)

    print(DISK_GUIDANCE, file=sys.stderr)
    docker_error = docker_problem()
    if docker_error:
        print(docker_error, file=sys.stderr)
        return 2
    package_error = swebench_problem()
    if package_error:
        print(package_error, file=sys.stderr)
        return 2

    command = harness_command(
        python=args.python,
        dataset=args.dataset,
        split=args.split,
        instance_id=args.instance_id,
        run_id=args.run_id,
        timeout=args.timeout,
    )
    print("Running:", " ".join(command), file=sys.stderr)
    completed = subprocess.run(command, cwd=workdir, check=False)
    summary_path = find_summary_report(workdir, args.run_id)
    instance_path = find_instance_report(workdir, args.run_id, args.instance_id)
    summary_resolved: bool | None = None
    instance_resolved_flag: bool | None = None
    summary: dict[str, Any] | None = None
    try:
        if summary_path is not None:
            summary = json.loads(summary_path.read_text())
            summary_resolved = instance_resolved(summary, args.instance_id)
        if instance_path is not None:
            instance_report = json.loads(instance_path.read_text())
            instance_resolved_flag = instance_report_resolved(instance_report, args.instance_id)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"Could not read a SWE-bench report: {exc}", file=sys.stderr)
        return 1

    if summary_path is None and instance_path is None:
        print(
            f"Harness exited {completed.returncode} and wrote no summary report or "
            f"per-instance report for {args.instance_id}. No SWE-bench result was produced.",
            file=sys.stderr,
        )
        return 1 if completed.returncode == 0 else completed.returncode or 1
    if (
        summary_resolved is not None
        and instance_resolved_flag is not None
        and summary_resolved != instance_resolved_flag
    ):
        print(
            "The summary report and the instance report disagree: "
            f"summary resolved={summary_resolved}, instance resolved={instance_resolved_flag}.",
            file=sys.stderr,
        )
        return 1

    resolved = summary_resolved if summary_resolved is not None else instance_resolved_flag
    print(f"summary_report: {summary_path}")
    print(f"instance_report: {instance_path}")
    print(f"instance_id: {args.instance_id}")
    print(f"resolved: {resolved}")
    if summary is not None:
        print(f"resolved_instances: {summary.get('resolved_instances')}")
        print(f"unresolved_instances: {summary.get('unresolved_instances')}")
        print(f"error_instances: {summary.get('error_instances')}")
    if completed.returncode != 0:
        print(f"Harness exited {completed.returncode}.", file=sys.stderr)
        return completed.returncode
    if not resolved:
        print(f"{args.instance_id} did not resolve. The gold patch did not pass.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
