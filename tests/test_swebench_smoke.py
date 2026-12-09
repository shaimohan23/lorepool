import json
from pathlib import Path

import pytest
from lorepool_bench import swebench_smoke
from lorepool_bench.swebench_smoke import (
    DEFAULT_DATASET,
    DEFAULT_INSTANCE_ID,
    DISK_GUIDANCE,
    find_summary_report,
    harness_command,
    instance_report_resolved,
    instance_resolved,
    summary_report_candidates,
)


def test_harness_command_uses_the_gold_patch_on_one_lite_instance() -> None:
    command = harness_command(
        python="python",
        dataset=DEFAULT_DATASET,
        split="test",
        instance_id=DEFAULT_INSTANCE_ID,
        run_id="lorepool-gold-smoke",
        timeout=1800,
    )
    assert command[1:3] == ["-m", "swebench.harness.run_evaluation"]
    assert "--predictions_path" in command
    assert command[command.index("--predictions_path") + 1] == "gold"
    assert command[command.index("--dataset_name") + 1] == "SWE-bench/SWE-bench_Lite"
    assert command[command.index("--instance_ids") + 1] == "sympy__sympy-20590"
    assert command[command.index("--max_workers") + 1] == "1"
    assert "120GB" in DISK_GUIDANCE


def test_instance_resolved_requires_the_id_and_rejects_a_bad_report() -> None:
    assert instance_resolved({"resolved_ids": ["sympy__sympy-20590"]}, "sympy__sympy-20590")
    assert not instance_resolved({"resolved_ids": []}, "sympy__sympy-20590")
    with pytest.raises(ValueError, match="resolved_ids"):
        instance_resolved({"resolved": True}, "sympy__sympy-20590")


def test_summary_candidates_cover_swebench_5_and_later_layouts() -> None:
    candidates = summary_report_candidates(Path("/work"), "run-1")
    assert candidates[0] == Path("/work/gold.run-1.json")
    assert candidates[1] == Path("/work/logs/evaluation/run-1/results.json")


def test_instance_report_requires_the_resolved_flag() -> None:
    assert instance_report_resolved({"sympy__sympy-20590": {"resolved": True}}, DEFAULT_INSTANCE_ID)
    with pytest.raises(ValueError, match="resolved"):
        instance_report_resolved({"sympy__sympy-20590": {}}, DEFAULT_INSTANCE_ID)


def test_main_does_not_pass_when_docker_is_missing(monkeypatch, capsys, tmp_path: Path) -> None:
    monkeypatch.setattr(
        swebench_smoke,
        "docker_problem",
        lambda: "Docker is not available: test double. This smoke test was not run.",
    )

    code = swebench_smoke.main(["--workdir", str(tmp_path)])

    captured = capsys.readouterr()
    assert code == 2
    assert "not run" in captured.err
    assert "resolved: True" not in captured.out
    assert not (tmp_path / "logs").exists()


def test_main_reads_a_harness_report_without_calling_docker(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(swebench_smoke, "docker_problem", lambda: None)
    monkeypatch.setattr(swebench_smoke, "swebench_problem", lambda: None)
    monkeypatch.setattr(swebench_smoke, "harness_command", lambda **kwargs: ["true"])

    def fake_run(command, cwd, check):  # type: ignore[no-untyped-def]
        report = Path(cwd) / "gold.lorepool-gold-smoke.json"
        report.write_text(
            json.dumps(
                {
                    "resolved_ids": [DEFAULT_INSTANCE_ID],
                    "resolved_instances": 1,
                    "unresolved_instances": 0,
                    "error_instances": 0,
                }
            )
        )

        class Completed:
            returncode = 0

        return Completed()

    monkeypatch.setattr(swebench_smoke.subprocess, "run", fake_run)

    code = swebench_smoke.main(["--workdir", str(tmp_path)])

    assert find_summary_report(tmp_path, "lorepool-gold-smoke") == (
        tmp_path / "gold.lorepool-gold-smoke.json"
    )
    assert code == 0
