# bench/cli.py
"""bench: manage benchmark result bundles. Run from the repository root.

  bench dataset-add   register a dataset's truth + scoring parameters
  bench save          save a finished run as an immutable bundle
  bench rescore       recompute scores for every bundle (--check: report only)
  bench import-legacy import existing runs from an explicit mapping file
"""
from __future__ import annotations

import argparse
import datetime
import subprocess
import sys
import tomllib
from pathlib import Path

from bench.bundle import save_bundle
from bench.datasets import register_dataset
from bench.io import BenchError
from bench.manifest import TIERS
from bench.rescore import rescore
from lib.config import load_config

REPO_ROOT = Path(".")


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def _git_rev(repo_root=REPO_ROOT) -> str:
    r = subprocess.run(["git", "-C", str(repo_root), "rev-parse", "HEAD"],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else "unknown"


def _git_dirty(repo_root=REPO_ROOT) -> bool | None:
    """True if tracked files of the benchmark repo are modified; None if git fails."""
    r = subprocess.run(["git", "-C", str(repo_root), "status", "--porcelain",
                        "--untracked-files=no"], capture_output=True, text=True)
    return bool(r.stdout.strip()) if r.returncode == 0 else None


def _log(msg: str) -> None:
    print(f"[{_now()}] {msg}")


def cmd_dataset_add(a) -> int:
    _log(f"dataset-add dataset={a.dataset} config={a.config} source_root={a.source_root}")
    status = register_dataset(load_config(a.config), a.dataset, a.results_root, a.source_root)
    _log(f"dataset {a.dataset}: {status}")
    return 0


def cmd_save(a) -> int:
    _log(f"save dataset={a.dataset} caller={a.caller} version={a.version} tier={a.tier} "
         f"dirty={a.dirty} caller_git_rev={a.caller_git_rev} run_date={a.run_date} "
         f"config={a.config} source_root={a.source_root}")
    bid = save_bundle(cfg=load_config(a.config), dataset=a.dataset, caller=a.caller,
                      results_root=a.results_root, source_root=a.source_root,
                      version=a.version, tier=a.tier,
                      dirty=a.dirty, caller_git_rev=a.caller_git_rev, notes=a.notes,
                      provenance={"source_config": a.config}, run_date=a.run_date,
                      benchmark_git_rev=_git_rev(), benchmark_dirty=_git_dirty(),
                      created=_now(), dry_run=a.dry_run)
    _log(("would save " if a.dry_run else "saved ") + bid)
    return 0


def cmd_rescore(a) -> int:
    _log(f"rescore results_root={a.results_root} check={a.check}")
    stale = rescore(a.results_root, check=a.check)
    for bid in stale:
        print(("STALE " if a.check else "rescored ") + bid, file=sys.stderr if a.check else sys.stdout)
    if a.check and stale:
        print(f"ERROR: {len(stale)} bundle(s) have stale scores; run: bench rescore",
              file=sys.stderr)
        return 1
    _log(f"{len(stale)} bundle(s) {'stale' if a.check else 'rescored'}")
    return 0


def cmd_import_legacy(a) -> int:
    from bench.legacy import import_legacy  # added in Task 9
    _log(f"import-legacy mapping={a.mapping} source_root={a.source_root} dry_run={a.dry_run}")
    for line in import_legacy(a.mapping, results_root=a.results_root,
                              source_root=a.source_root, repo_root=REPO_ROOT,
                              benchmark_git_rev=_git_rev(), benchmark_dirty=_git_dirty(),
                              created=_now(),
                              dry_run=a.dry_run):
        print(line)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bench", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--results-root", default="results")
    sub = p.add_subparsers(dest="command", required=True)

    def source_args(sp):
        sp.add_argument("--config", default="config/benchmark.toml")
        sp.add_argument("--source-root", default=".",
                        help="checkout holding runs/, truth/ and reports/ (default: .)")

    sp = sub.add_parser("dataset-add", help="register a dataset")
    source_args(sp)
    sp.add_argument("--dataset", required=True)
    sp.set_defaults(func=cmd_dataset_add)

    sp = sub.add_parser("save", help="save a finished run as a bundle")
    source_args(sp)
    sp.add_argument("--dataset", required=True)
    sp.add_argument("--caller", required=True)
    sp.add_argument("--version", help="required when the run recorded no caller version")
    sp.add_argument("--tier", choices=TIERS, default="full")
    state = sp.add_mutually_exclusive_group()
    state.add_argument("--dirty", dest="dirty", action="store_const", const=True,
                       help="mark the caller source as modified")
    state.add_argument("--clean", dest="dirty", action="store_const", const=False,
                       help="mark the caller source as unmodified (needed for a full-tier "
                            "run with no recorded caller_version.json)")
    sp.add_argument("--caller-git-rev", help="caller source git revision (must agree with "
                                             "a recorded one)")
    sp.add_argument("--run-date", help="YYYY-MM-DD the run was made, when no "
                                       "caller_version.json recorded it")
    sp.add_argument("--notes", default="")
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(func=cmd_save)

    sp = sub.add_parser("rescore", help="recompute scores for every bundle")
    sp.add_argument("--check", action="store_true", help="report stale bundles; write nothing")
    sp.set_defaults(func=cmd_rescore)

    sp = sub.add_parser("import-legacy", help="import existing runs from a mapping file")
    sp.add_argument("--mapping", default="config/legacy_import.toml")
    sp.add_argument("--source-root", default=".")
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(func=cmd_import_legacy)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except BenchError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except FileNotFoundError as exc:
        print(f"ERROR: file not found: {exc.filename}", file=sys.stderr)
        return 1
    except tomllib.TOMLDecodeError as exc:
        print(f"ERROR: invalid TOML in {getattr(args, 'config', '?')}: {exc}", file=sys.stderr)
        return 1
