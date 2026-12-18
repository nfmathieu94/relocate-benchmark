# bench/legacy.py
"""One-time import of existing runs into result bundles, from an explicit mapping.

Mapping (TOML): the run record the bundles belong to (required; create it first with
`bench run new <id>` and fill in "Why this run"), then one or more entries:
    run = "2026-10-07-checkpoint-213a0df"

    [[bundle]]
    config        = "config/benchmark.checkpoint-213a0df.toml"   # repo-relative
    datasets      = ["mping", "ricetelib"]     # or dataset = "..."
    callers       = ["relocate2"]              # or caller = "..."
    version       = "2.0.1"
    tier          = "full"                     # full | dev | legacy
    caller_git_rev = "..."                     # optional
    dirty         = false                      # required for tier "full" (the entry is the
                                               # explicit, reviewed statement of source
                                               # state); other tiers default to false
    golden_report = "reports/checkpoint-213a0df/datasets/{dataset}"   # optional
    run_date      = "2026-10-07"               # optional, YYYY-MM-DD (UTC; string or TOML date)
    notes         = "..."                      # optional

    [bundle.missing_resources.mping]           # optional, per dataset: samples with
    cov30x_rep2 = "reason"                     # no resource rows, and why

Calls read in place (RelocaTE2 characTErized TXT outside any benchmark run dir): an
entry with calls_template instead of the config's work_root run dirs:
    [[bundle]]
    config             = "config/benchmark.longread.toml"   # defines the dataset
    caller_config_file = "config/benchmark.toml"            # optional: defines the caller
                                               # (only with calls_template; the caller
                                               # must not also be in config)
    dataset            = "real_illumina"
    caller             = "relocate2"           # adapter must be callers/relocate2
    version            = "2.0.1"
    tier               = "legacy"              # legacy | dev (never full)
    calls_template     = "/abs/path/{sample}/repeat/results/ALL.all_nonref_insert.characTErized.txt"
    source_note        = "..."                 # optional free text, kept in provenance
One dataset and one caller per such entry. Each registered sample's file is normalized
as callers/relocate2/normalize.py does (caller column "relocate2") and kept as
native/<sample>/<basename>.gz (bench.bundle.TemplateCalls). missing_resources does not
apply (no resource rows are read).
"""
from __future__ import annotations

import datetime
import shutil
import tempfile
import tomllib
from pathlib import Path

from bench.bundle import TemplateCalls, caller_params, check_calls_template, check_params, save_bundle
from bench.datasets import register_dataset
from bench.io import BenchError
from bench.manifest import bundle_id, check_run_date
from bench.runs import check_run_id, load_run, require_ready
from lib.caller_mode import adapter_key
from lib.config import load_config

REQUIRED = ("config", "version", "tier")


def _expand(entry: dict) -> list[tuple[str, str]]:
    datasets = entry.get("datasets") or ([entry["dataset"]] if "dataset" in entry else [])
    callers = entry.get("callers") or ([entry["caller"]] if "caller" in entry else [])
    if not datasets or not callers:
        raise BenchError(f"mapping entry missing dataset(s) or caller(s): {entry}")
    return [(d, c) for d in datasets for c in callers]


def _check_missing_resources(entry: dict) -> None:
    """missing_resources must be {dataset: {sample: non-empty reason}} for listed datasets."""
    table = entry.get("missing_resources", {})
    if not isinstance(table, dict):
        raise BenchError(f"missing_resources must be a table of datasets: {entry}")
    datasets = {d for d, _ in _expand(entry)}
    unknown = sorted(set(table) - datasets)
    if unknown:
        raise BenchError("missing_resources lists dataset(s) not in this entry: "
                         + ", ".join(unknown))
    for dataset, samples in table.items():
        if not isinstance(samples, dict):
            raise BenchError(f"missing_resources.{dataset} must be a table of sample = reason")
        for sample, reason in samples.items():
            if not isinstance(reason, str) or not reason.strip():
                raise BenchError(f"missing_resources.{dataset}.{sample} needs a "
                                 "non-empty reason string")


def _check_entry(entry: dict) -> None:
    """Refuse a malformed mapping entry before anything is written."""
    for key in ("version", "tier"):
        if not isinstance(entry[key], str):
            raise BenchError(f"mapping entry: {key} must be a string: {entry}")
    if "dirty" in entry and not isinstance(entry["dirty"], bool):
        raise BenchError(f"mapping entry: dirty must be true or false: {entry}")
    if entry["tier"] == "full" and "dirty" not in entry:
        raise BenchError(f"full-tier mapping entry must state dirty = true/false: {entry}")
    if "golden_report" in entry:
        template = entry["golden_report"]
        if not isinstance(template, str):
            raise BenchError(f"mapping entry: golden_report must be a string: {entry}")
        for dataset, _ in _expand(entry):
            try:
                template.format(dataset=dataset)
            except (KeyError, ValueError, IndexError) as exc:
                raise BenchError(f"mapping entry: bad golden_report template {template!r} "
                                 f"(only {{dataset}} is allowed): {exc!r}") from exc
    _check_missing_resources(entry)
    if "source_note" in entry and not isinstance(entry["source_note"], str):
        raise BenchError(f"mapping entry: source_note must be a string: {entry}")
    if "caller_config_file" in entry:
        if "calls_template" not in entry:
            raise BenchError("mapping entry: caller_config_file is only allowed with "
                             f"calls_template: {entry}")
        if not isinstance(entry["caller_config_file"], str):
            raise BenchError(f"mapping entry: caller_config_file must be a string: {entry}")
    if "calls_template" in entry:
        check_calls_template(entry["calls_template"])
        if len(_expand(entry)) != 1:
            raise BenchError("calls_template entry must name exactly one dataset and one "
                             f"caller (one set of files is one bundle): {entry}")
        if entry["tier"] not in ("legacy", "dev"):
            raise BenchError("mapping entry with calls_template (no run dir, resources or "
                             "caller version record): tier must be legacy or dev, not "
                             f"{entry['tier']!r}")
        if entry.get("missing_resources"):
            raise BenchError("mapping entry: missing_resources does not apply to "
                             "calls_template entries (no resource rows are read)")
    if "run_date" in entry:
        error = check_run_date(_run_date(entry))
        if error:
            raise BenchError(f"mapping entry: {error}: {entry}")


def _entry_config(entry: dict, repo_root) -> dict:
    """The entry's config; with caller_config_file, its callers' tables are taken from that
    file (refused if config defines them too, or the file lacks one). A calls_template
    entry's callers must use the relocate2 adapter (the files are characTErized TXT)."""
    cfg = load_config(Path(repo_root) / entry["config"])
    callers = {c for _, c in _expand(entry)}
    if "caller_config_file" in entry:
        other = load_config(Path(repo_root) / entry["caller_config_file"])
        cfg.setdefault("callers", {})
        for caller in sorted(callers):
            if caller in cfg["callers"]:
                raise BenchError(f"caller {caller} is defined in both {entry['config']} and "
                                 f"{entry['caller_config_file']}; name it in one only")
            if caller not in other.get("callers", {}):
                raise BenchError(f"{entry['caller_config_file']} has no [callers.{caller}]")
            cfg["callers"][caller] = other["callers"][caller]
    if "calls_template" in entry:
        for caller in sorted(callers):
            block = cfg.get("callers", {}).get(caller)
            if block is None:
                raise BenchError(f"caller {caller!r} is not in {entry['config']}")
            if adapter_key(block, caller) != "relocate2":
                raise BenchError(f"calls_template files are RelocaTE2 characTErized TXT; "
                                 f"caller {caller} uses adapter {adapter_key(block, caller)}")
    return cfg


def _check_entry_params(entries, repo_root) -> None:
    """Refuse one caller name with different parameters in two entries of the mapping."""
    seen: dict[str, tuple[dict, str]] = {}
    for e in entries:
        cfg = _entry_config(e, repo_root)
        for _, caller in _expand(e):
            params = caller_params(cfg.get("callers", {}).get(caller, {}), caller)
            if caller not in seen:
                seen[caller] = (params, e["config"])
                continue
            old, where = seen[caller]
            diff = sorted(k for k in set(old) | set(params) if old.get(k) != params.get(k))
            if diff:
                raise BenchError(f"caller name {caller} has different parameters "
                                 f"({', '.join(diff)}) in {where} and {e['config']}; "
                                 "use a new caller name per parameter set")


def _run_date(entry: dict):
    """The entry's run_date as a string; a TOML date (not a datetime) becomes YYYY-MM-DD."""
    value = entry.get("run_date")
    if isinstance(value, datetime.date) and not isinstance(value, datetime.datetime):
        return value.isoformat()
    return value


def import_legacy(mapping_path, *, results_root, source_root, repo_root,
                  benchmark_git_rev: str, created: str, dry_run: bool,
                  benchmark_dirty: bool | None = None) -> list[str]:
    """Save one bundle per (dataset, caller) in the mapping; return log lines."""
    with open(mapping_path, "rb") as fh:
        mapping = tomllib.load(fh)
    entries = mapping.get("bundle", [])
    if not entries:
        raise BenchError(f"no [[bundle]] entries in {mapping_path}")
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise BenchError(f"{mapping_path}: 'bundle' must be an array of tables ([[bundle]])")
    if "run" not in mapping:
        raise BenchError(f"{mapping_path}: missing top-level run = \"<run id>\" "
                         "(create the run record first: bench run new <id>)")
    run_id = check_run_id(mapping["run"])
    for e in entries:
        missing = [k for k in REQUIRED if k not in e]
        if missing:
            raise BenchError(f"mapping entry missing {', '.join(missing)}: {e}")
        _check_entry(e)
    _check_entry_params(entries, repo_root)
    real_root = Path(results_root)
    require_ready(real_root, run_id)
    work_root = Path(tempfile.mkdtemp(prefix="bench-dry-run-")) if dry_run else real_root
    try:
        if dry_run:
            for sub in ("datasets", f"runs/{run_id}"):
                if (real_root / sub).is_dir():
                    shutil.copytree(real_root / sub, work_root / sub)
        return _run(entries, run_id, real_root, work_root, source_root, repo_root,
                    benchmark_git_rev, benchmark_dirty, created, dry_run)
    finally:
        if dry_run:
            shutil.rmtree(work_root, ignore_errors=True)


def _run(entries, run_id, real_root, work_root, source_root, repo_root,
         benchmark_git_rev, benchmark_dirty, created, dry_run) -> list[str]:
    lines, registered = [], set()
    for e in entries:
        cfg = _entry_config(e, repo_root)
        dirty = bool(e.get("dirty", False))
        for dataset, caller in _expand(e):
            if (e["config"], dataset) not in registered:
                status = register_dataset(cfg, dataset, work_root, source_root)
                lines.append(f"dataset {dataset}: {status}" + (" (dry run)" if dry_run else ""))
                registered.add((e["config"], dataset))
            version = e["version"] + ("-dirty" if dirty and not e["version"].endswith("-dirty") else "")
            bid = bundle_id(dataset, caller, version)
            if (real_root / "bundles" / bid).exists():
                lines.append(f"skip (exists) {bid}")
                if bid not in load_run(real_root, run_id)["bundles"]:
                    lines.append(f"  not listed in run {run_id}: bench run link {run_id} {bid}")
                continue
            if dry_run:  # the dry run saves into a scratch root without the real bundles
                check_params(real_root, caller,
                             caller_params(cfg["callers"].get(caller, {}), caller))
            provenance = {"import": "legacy", "source_config": e["config"]}
            for key in ("caller_config_file", "source_note"):
                if key in e:
                    provenance[key] = e[key]
            source = (TemplateCalls(e["calls_template"])
                      if "calls_template" in e else None)
            if "golden_report" in e:
                provenance["golden_report"] = e["golden_report"].format(dataset=dataset)
            save_bundle(cfg=cfg, dataset=dataset, caller=caller, results_root=work_root,
                        source_root=source_root, version=e["version"],
                        tier=e["tier"], dirty=dirty, caller_git_rev=e.get("caller_git_rev"),
                        notes=e.get("notes", ""), provenance=provenance,
                        missing_resources=e.get("missing_resources", {}).get(dataset),
                        benchmark_git_rev=benchmark_git_rev, created=created,
                        run_date=_run_date(e), benchmark_dirty=benchmark_dirty,
                        run_id=run_id, config_path=e["config"], dry_run=dry_run,
                        repo_root=repo_root, calls_source=source)
            lines.append(("would save " if dry_run else "saved ") + bid)
    return lines
