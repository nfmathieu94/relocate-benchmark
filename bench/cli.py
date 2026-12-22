# bench/cli.py
"""bench: manage benchmark result bundles. Run from the repository root.

  bench dataset-add   register a dataset's truth + scoring parameters
  bench run new       create a run record (results/runs/<id>/run.md + run.toml)
  bench run add-job   list a SLURM job id in a run record
  bench run link      list existing bundles in a run record
  bench run show      print a run record and its bundles
  bench save          save a finished run as an immutable bundle (--run <id>)
  bench check         check that every bundle is listed in exactly one run record
  bench prune         delete a run's verified sample intermediates (dry run unless --yes)
  bench rescore       recompute scores for every bundle (--check: report only)
  bench import-legacy import existing runs from an explicit mapping file
  bench concordance   real-line concordance from stored bundle calls
"""
from __future__ import annotations

import argparse
import datetime
import subprocess
import sys
import tomllib
from pathlib import Path

from bench.bundle import read_failed_samples, save_bundle
from bench.datasets import register_dataset
from bench.io import BenchError
from bench.manifest import TIERS
from bench.rescore import rescore
from bench import prune, runs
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
    _log(f"save run={a.run} dataset={a.dataset} caller={a.caller} version={a.version} tier={a.tier} "
         f"dirty={a.dirty} caller_git_rev={a.caller_git_rev} run_date={a.run_date} "
         f"config={a.config} source_root={a.source_root}")
    bid = save_bundle(cfg=load_config(a.config), dataset=a.dataset, caller=a.caller,
                      results_root=a.results_root, source_root=a.source_root,
                      version=a.version, tier=a.tier,
                      dirty=a.dirty, caller_git_rev=a.caller_git_rev, notes=a.notes,
                      provenance={"source_config": a.config}, run_date=a.run_date,
                      benchmark_git_rev=_git_rev(), benchmark_dirty=_git_dirty(),
                      created=_now(), dry_run=a.dry_run,
                      run_id=a.run, config_path=a.config, repo_root=REPO_ROOT,
                      failed_samples=(read_failed_samples(a.failed_samples)
                                      if a.failed_samples else None))
    _log(("would save " if a.dry_run else "saved ") + bid
         + ("" if a.dry_run else f" (listed in run {a.run})"))
    return 0


def cmd_run_new(a) -> int:
    path = runs.new_run(a.results_root, a.run_id, title=a.title, created=_now())
    _log(f"created run record {path}; fill in \"Why this run\" in {path / 'run.md'} "
         "before saving results into it")
    return 0


def cmd_run_add_job(a) -> int:
    added = runs.add_job(a.results_root, a.run_id, a.job_id, note=a.note)
    _log(f"run {a.run_id}: job {a.job_id} " + ("added" if added else "already listed"))
    return 0


def cmd_run_link(a) -> int:
    for line in runs.link_bundles(a.results_root, a.run_id, a.bundle_ids,
                                  config_path=a.config):
        print(line)
    return 0


def cmd_run_show(a) -> int:
    print("\n".join(runs.show_run(a.results_root, a.run_id)))
    return 0


def cmd_check(a) -> int:
    errors = runs.check_runs(a.results_root)
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if errors:
        return 1
    _log("run records and bundles are consistent")
    return 0


def cmd_prune(a) -> int:
    protected = REPO_ROOT / prune.PROTECTED_CONFIG
    _log(f"prune run={a.run} source_root={a.source_root} results_root={a.results_root} "
         f"yes={a.yes} allow_calls_only={a.allow_calls_only} "
         f"no_slurm_check={a.no_slurm_check} allow_incomplete_keep={a.allow_incomplete_keep} "
         f"datasets={a.dataset} protected_config={protected}")
    results = prune.prune_run(a.results_root, a.run, source_root=a.source_root,
                              protected_config=protected, yes=a.yes,
                              allow_calls_only=a.allow_calls_only,
                              no_slurm_check=a.no_slurm_check,
                              allow_incomplete_keep=a.allow_incomplete_keep,
                              datasets=a.dataset, out=print)
    code = prune.exit_code(results)
    _log("prune finished" + ("" if a.yes else " (dry run: nothing changed)")
         + (" with skipped or failed samples (exit 2)" if code else ""))
    return code


def cmd_rescore(a) -> int:
    _log(f"rescore results_root={a.results_root} check={a.check}")
    stale = rescore(a.results_root, check=a.check,
                    skipped=lambda bid: print(f"no scores (truthless dataset) {bid}"))
    for bid in stale:
        print(("STALE " if a.check else "rescored ") + bid, file=sys.stderr if a.check else sys.stdout)
    if a.check and stale:
        print(f"ERROR: {len(stale)} bundle(s) have stale scores; run: bench rescore",
              file=sys.stderr)
        return 1
    _log(f"{len(stale)} bundle(s) {'stale' if a.check else 'rescored'}")
    return 0


def _int_list(text: str) -> list[int]:
    try:
        return [int(w) for w in text.split(",")]
    except ValueError:
        raise BenchError(f"--windows must be comma-separated integers (bp), not {text!r}") from None


def cmd_concordance(a) -> int:
    from bench.concordance import run_concordance
    controls = [c for c in a.control.split(",") if c] if a.control else []
    _log(f"concordance long={a.long} short={a.short} relocate2={a.relocate2} "
         f"windows={a.windows} control={controls} out={a.out}")
    out, status = run_concordance(a.results_root, long=a.long, short=a.short,
                                  relocate2=a.relocate2, windows=_int_list(a.windows),
                                  control_lines=controls, out=a.out)
    _log(f"concordance {status}: {out}")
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

    sp = sub.add_parser("run", help="run records (results/runs/<id>/)")
    run_sub = sp.add_subparsers(dest="run_command", required=True)
    rp = run_sub.add_parser("new", help="create a run record")
    rp.add_argument("run_id", help="YYYY-MM-DD-slug")
    rp.add_argument("--title", required=True)
    rp.set_defaults(func=cmd_run_new)
    rp = run_sub.add_parser("add-job", help="list a SLURM job id in a run record")
    rp.add_argument("run_id")
    rp.add_argument("job_id")
    rp.add_argument("--note", default="")
    rp.set_defaults(func=cmd_run_add_job)
    rp = run_sub.add_parser("link", help="list existing bundles in a run record "
                                         "(the bundles are not modified)")
    rp.add_argument("run_id")
    rp.add_argument("bundle_ids", nargs="+", metavar="bundle-id",
                    help="<dataset>/<caller>/<version>")
    rp.add_argument("--config", help="config path the bundles were run with "
                                     "(added to run.toml configs)")
    rp.set_defaults(func=cmd_run_link)
    rp = run_sub.add_parser("show", help="print a run record and its bundles")
    rp.add_argument("run_id")
    rp.set_defaults(func=cmd_run_show)

    sp = sub.add_parser("check", help="check run records against bundles")
    sp.set_defaults(func=cmd_check)

    sp = sub.add_parser("save", help="save a finished run as a bundle")
    source_args(sp)
    sp.add_argument("--run", required=True,
                    help="run record id (bench run new); its 'Why this run' must be filled in")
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
    sp.add_argument("--run-date", help="YYYY-MM-DD (UTC) the run was made, when no "
                                       "caller_version.json recorded it")
    sp.add_argument("--notes", default="")
    sp.add_argument("--failed-samples", metavar="TSV",
                    help="samples that failed within the tool's documented limits (pre-"
                         "declared failure rule): TSV with columns sample, cause_class "
                         "(tool_crash|time_limit), cause, log. They are saved as zero calls, "
                         "scored, and the bundle is marked incomplete")
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(func=cmd_save)

    sp = sub.add_parser("prune", help="delete a run's verified sample intermediates "
                                      "(dry run unless --yes)")
    sp.add_argument("--run", required=True, help="run record id whose bundles are checked")
    sp.add_argument("--source-root", default=".",
                    help="checkout holding the run dirs; every pruned dir must resolve "
                         "inside it (default: .)")
    sp.add_argument("--yes", action="store_true",
                    help="delete (default: dry run, report bytes that would be freed)")
    sp.add_argument("--allow-calls-only", action="store_true",
                    help="also prune samples whose bundle keeps no native outputs "
                         "(saved without a keep list, e.g. imported bundles)")
    sp.add_argument("--allow-incomplete-keep", action="store_true",
                    help="also prune samples where a required keep glob matched nothing "
                         "when the bundle was saved (below full tier)")
    sp.add_argument("--no-slurm-check", action="store_true",
                    help="allow pruning where squeue is not available (when squeue exists "
                         "the run's SLURM jobs are always checked)")
    sp.add_argument("--dataset", action="append", default=None, metavar="DATASET",
                    help="only bundles of this dataset (repeatable; default: every bundle "
                         "of the run); a dataset with no bundle in the run refuses")
    sp.set_defaults(func=cmd_prune)

    sp = sub.add_parser("rescore", help="recompute scores for every bundle")
    sp.add_argument("--check", action="store_true", help="report stale bundles; write nothing")
    sp.set_defaults(func=cmd_rescore)

    sp = sub.add_parser("concordance", help="real-line concordance from stored bundle calls")
    sp.add_argument("--long", required=True, metavar="BUNDLE", help="long-read bundle id "
                    "(samples = lines)")
    sp.add_argument("--short", required=True, metavar="BUNDLE", help="short-read bundle id "
                    "(samples = libraries, line = text before the first '_')")
    sp.add_argument("--relocate2", metavar="BUNDLE", help="RelocaTE2 bundle id on the short "
                    "bundle's dataset")
    sp.add_argument("--windows", required=True, help="match windows in bp, e.g. 10,100")
    sp.add_argument("--control", default="", help="control lines, e.g. NB (comma-separated)")
    sp.add_argument("--out", help="output dir (default: results/runs/<run of the long "
                    "bundle>/concordance/<long caller>/)")
    sp.set_defaults(func=cmd_concordance)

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
