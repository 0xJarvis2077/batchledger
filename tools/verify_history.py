"""Audit contiguous Git milestones and replay offline CLI acceptance scenarios.

Run from any directory with Python 3.11+. This uses Git and the Python standard
library only. Historical snapshots are unpacked into temporary directories;
neither the active checkout nor the caller's application workspace is modified.
"""

import argparse
import ast
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BOUNDARIES = (
    "baseline",
    "m1-catalog",
    "m2-intake",
    "m3-quality",
    "m4-transform",
    "m5-pipeline",
    "m6-delivery",
)
FEATURES = ("store", "ingest", "quality", "transform", "pipeline-submit", "export")


def git(*arguments: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(ROOT), *arguments],
        capture_output=True,
        check=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout.strip()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def inventory() -> dict:
    refs = {tag: git("rev-parse", f"{tag}^{{commit}}") for tag in BOUNDARIES}
    files = git("ls-tree", "-r", "--name-only", refs[BOUNDARIES[-1]]).splitlines()
    code = [name for name in files if name.endswith(".py")]
    git("merge-base", "--is-ancestor", refs[BOUNDARIES[-1]], "HEAD")
    commits = int(git("rev-list", "--count", refs[BOUNDARIES[-1]]))
    require(commits > 30, "repository must contain more than 30 commits")
    require(len(code) >= 100, "repository must contain at least 100 code files")
    for name in code:
        ast.parse(git("show", f"{refs[BOUNDARIES[-1]]}:{name}"), filename=name)
    stages = []
    for number, (start, end) in enumerate(zip(BOUNDARIES, BOUNDARIES[1:]), 1):
        git("merge-base", "--is-ancestor", refs[start], refs[end])
        rows = git(
            "diff", "--numstat", refs[start], refs[end], "--", "*.py"
        ).splitlines()
        added = removed = 0
        paths = []
        for row in rows:
            plus, minus, name = row.split("\t", 2)
            require(plus.isdigit() and minus.isdigit(), f"binary Python file: {name}")
            added += int(plus)
            removed += int(minus)
            paths.append(name)
        require(len(paths) >= 10, f"stage {number} changed fewer than 10 code files")
        require(
            added + removed > 2000, f"stage {number} changed at most 2000 code lines"
        )
        stages.append(
            {
                "stage": number,
                "start_tag": start,
                "end_tag": end,
                "start_commit": refs[start],
                "end_commit": refs[end],
                "code_files": len(paths),
                "lines_added": added,
                "lines_removed": removed,
                "runtime_files": sum(name.startswith("batchledger/") for name in paths),
                "test_files": sum(name.startswith("tests/") for name in paths),
            }
        )
    return {
        "head": git("rev-parse", "HEAD"),
        "commit_count": commits,
        "commit_count_ref": BOUNDARIES[-1],
        "code_files": len(code),
        "runtime_files": sum(name.startswith("batchledger/") for name in code),
        "test_files": sum(name.startswith("tests/") for name in code),
        "counting_rule": "Tracked .py files; changed lines = additions + deletions; tests included and reported separately",
        "stages": stages,
    }


def unpack(commit: str, destination: Path) -> None:
    result = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=zip", commit],
        check=True,
        capture_output=True,
    )
    with zipfile.ZipFile(io.BytesIO(result.stdout)) as archive:
        for member in archive.infolist():
            target = (destination / member.filename).resolve()
            require(target.is_relative_to(destination.resolve()), "unsafe archive path")
            require(
                (member.external_attr >> 16) & 0o170000 != 0o120000,
                "symlink in snapshot",
            )
        archive.extractall(destination)


def run(arguments: list[str], directory: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        arguments,
        cwd=directory,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=600,
    )


def successful(result: subprocess.CompletedProcess) -> str:
    require(
        result.returncode == 0,
        f"command failed: {result.args}\n{result.stderr}\n{result.stdout}",
    )
    return result.stdout


def probe(snapshot: Path, stage: int, expected: bool) -> dict:
    with tempfile.TemporaryDirectory(prefix="batchledger-probe-") as temporary:
        folder = Path(temporary)
        workspace = folder / "workspace"
        executable = snapshot / "dist" / "batchledger.pyz"

        def invoke(*arguments: str) -> subprocess.CompletedProcess:
            return run(
                [
                    sys.executable,
                    "-S",
                    str(executable),
                    "--workspace",
                    str(workspace),
                    *arguments,
                ],
                snapshot,
            )

        def value(*arguments: str) -> dict:
            return json.loads(successful(invoke(*arguments)))

        source = folder / "records.json"
        source.write_text('[{"id":"a","qty":"2"}]', encoding="utf-8")
        csv = folder / "records.csv"
        csv.write_text("id,qty\na,2\n", encoding="utf-8")
        spec = folder / "quality.json"
        spec.write_text(
            '{"rules":[{"id":"ids","kind":"unique","fields":["id"]}],"max_errors":0}',
            encoding="utf-8",
        )
        plan = folder / "transform.json"
        plan.write_text(
            '{"operations":[{"op":"cast","field":"qty","to":"integer"}]}',
            encoding="utf-8",
        )
        pipeline = folder / "pipeline.json"
        pipeline.write_text(
            json.dumps(
                {
                    "version": 1,
                    "steps": [
                        {
                            "id": "read",
                            "kind": "ingest",
                            "config": {"name": "raw", "path": "records.csv"},
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        if stage == 1 and not expected:
            result = invoke("init")
        else:
            value("init")
            source_id = value("store", "raw", str(source))["id"] if stage >= 3 else ""
            arguments = {
                1: ("store", "raw", str(source)),
                2: ("ingest", "raw", str(csv)),
                3: ("quality", source_id, "checked", str(spec)),
                4: ("transform", source_id, "typed", str(plan)),
                5: ("pipeline-submit", str(pipeline), "--key", "acceptance"),
                6: ("export", source_id, str(folder / "bundle.zip"), "--csv"),
            }[stage]
            result = invoke(*arguments)
        if not expected:
            require(
                result.returncode == 2,
                f"stage {stage} feature unexpectedly available at start",
            )
            require(
                "unrecognized arguments" in result.stderr
                or "invalid choice" in result.stderr,
                "start failure must be an unsupported CLI command",
            )
            return {"available": False, "exit_status": result.returncode}
        payload = json.loads(successful(result))
        if stage in (1, 2):
            require(
                value("rows", payload["id"])["records"] == [{"id": "a", "qty": "2"}],
                "imported records differ",
            )
        elif stage == 3:
            require(payload["passed"] and payload["dataset_id"], "quality did not pass")
        elif stage == 4:
            require(
                value("rows", payload["dataset_id"])["records"]
                == [{"id": "a", "qty": 2}],
                "transformation did not change the type",
            )
            require(
                value("replay-transform", payload["dataset_id"])["replayed"],
                "replay failed",
            )
        elif stage == 5:
            require(
                value("worker")["jobs"][0]["state"] == "succeeded",
                "worker did not complete",
            )
            require(
                value("checkpoints", payload["id"])["steps"]["read"]["dataset_id"],
                "missing durable checkpoint",
            )
        else:
            require(
                value("verify-bundle", str(folder / "bundle.zip"))["verified"],
                "bundle verification failed",
            )
            equal = value("diff", source_id, source_id, "--key", "id")
            require(equal["counts"]["unchanged"] == 1, "version comparison differs")
        return {"available": True, "exit_status": 0, "scenario": FEATURES[stage - 1]}


def replay(report: dict, skip_tests: bool) -> None:
    for index, tag in enumerate(BOUNDARIES):
        print(
            f"Checking {tag}: offline build, history probes"
            + ("" if skip_tests else ", tests"),
            file=sys.stderr,
            flush=True,
        )
        with tempfile.TemporaryDirectory(prefix="batchledger-history-") as folder:
            snapshot = Path(folder)
            unpack(git("rev-parse", tag), snapshot)
            successful(run([sys.executable, "-S", "tools/build.py"], snapshot))
            successful(
                run(
                    [sys.executable, "-S", "dist/batchledger.pyz", "--version"],
                    snapshot,
                )
            )
            if not skip_tests:
                successful(
                    run(
                        [
                            sys.executable,
                            "-S",
                            "-m",
                            "unittest",
                            "discover",
                            "-s",
                            "tests",
                            "-q",
                        ],
                        snapshot,
                    )
                )
            if index:
                report["stages"][index - 1]["end_probe"] = probe(snapshot, index, True)
            if index < 6:
                report["stages"][index]["start_probe"] = probe(
                    snapshot, index + 1, False
                )
    report["offline_builds"] = "passed at all seven boundaries"
    report["historical_tests"] = (
        "skipped" if skip_tests else "passed at all seven boundaries"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="write the measured JSON evidence")
    parser.add_argument("--structure-only", action="store_true")
    parser.add_argument(
        "--skip-tests",
        action="store_true",
        help="still replay builds and before/after probes",
    )
    args = parser.parse_args()
    try:
        report = inventory()
        if not args.structure_only:
            replay(report, args.skip_tests)
        rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(rendered, encoding="utf-8")
        print(rendered, end="")
        return 0
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
        print(f"History verification failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
