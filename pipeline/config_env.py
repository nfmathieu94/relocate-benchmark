#!/usr/bin/env python3.12
"""Config-to-shell bridge for the multi-dataset benchmark pipeline.

Canonical task order is dataset, caller, then panel-manifest row. Dataset
selection accepts one key, comma-separated keys, or ``full``. Legacy configs
with a single ``[dataset]`` table remain readable as dataset ``default``.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.config import load_config
from lib.panel import PANEL_READ_TYPES, panel_path, read_panel_manifest

ADAPTER_ENV_MAP: dict[str, dict[str, str]] = {
    "relocate3": {
        "repo": "RT3_REPO",
        "tsd": "TSD_PATTERN",
        "te_aligner": "RT3_TE_ALIGNER",
        "genome_aligner": "RT3_GENOME_ALIGNER",
        "require_both_junctions": "RT3_REQUIRE_BOTH_JUNCTIONS",
        "replay_manifest": "RT3_REPLAY_MANIFEST",
    },
    "relocate3-longread": {
        "repo": "RT3_REPO",
        "consensus_engine": "RT3_CONSENSUS_ENGINE",
        "min_depth": "RT3_MIN_DEPTH",
        "family_map": "RT3_FAMILY_MAP",
    },
    "relocate2": {
        "aligner": "RT2_ALIGNER",
        "size": "RT2_SIZE",
        "mismatch": "RT2_MISMATCH",
    },
    "frozen": {
        "source_root": "FROZEN_SOURCE_ROOT",
        "source_caller": "FROZEN_SOURCE_CALLER",
    },
    # Competitor callers (docs/plans/2026-12-19-competitor-batch1.md); telr has no knobs.
    "temp2": {
        "te_bed": "TEMP2_TE_BED",
    },
    "tldr": {
        "min_te_len": "TLDR_MIN_TE_LEN",
        "max_te_len": "TLDR_MAX_TE_LEN",
    },
}


def _sq(value) -> str:
    return "'" + str(value).replace("'", "'\\''") + "'"


# Keys whose key-derived label reads badly (mirrored in dashboard/data/loaders.py).
CALLER_LABELS = {"relocate3-longread": "RelocaTE3 long-read"}


def pretty_caller(key: str) -> str:
    if key in CALLER_LABELS:
        return CALLER_LABELS[key]
    m = re.match(r"^relocate3-([^-]+)-(.+)$", key)
    if m:
        return f"RelocaTE3-{m.group(1)}/{m.group(2)}"
    if key.lower().startswith("relocate"):
        return "RelocaTE" + key[len("relocate") :]
    return key


def _dataset_tables(cfg: dict) -> dict[str, dict]:
    if "datasets" in cfg:
        return cfg["datasets"]
    if "dataset" in cfg:
        return {"default": cfg["dataset"]}
    raise KeyError("config must contain [datasets.<key>] or legacy [dataset]")


def _enabled_datasets(cfg: dict) -> list[str]:
    return sorted(
        key
        for key, table in _dataset_tables(cfg).items()
        if table.get("enabled", True) is True
    )


def _default_dataset(cfg: dict) -> str:
    enabled = _enabled_datasets(cfg)
    if not enabled:
        raise ValueError("no enabled benchmark datasets")
    default = cfg.get("benchmark", {}).get("default_dataset", enabled[0])
    if default not in enabled:
        raise ValueError(
            f"default dataset {default!r} is not enabled; available: {', '.join(enabled)}"
        )
    return default


def _select_datasets(cfg: dict, selection: str | None) -> list[str]:
    enabled = _enabled_datasets(cfg)
    if selection is None:
        return [_default_dataset(cfg)]
    if selection.lower() in {"full", "all"}:
        return enabled
    requested = [item.strip() for item in selection.split(",") if item.strip()]
    unknown = sorted(set(requested) - set(enabled))
    if unknown:
        raise ValueError(
            f"unknown or disabled dataset(s): {', '.join(unknown)}; "
            f"available: {', '.join(enabled)}, full"
        )
    return requested


def _enabled_callers(cfg: dict) -> list[str]:
    return sorted(
        name
        for name, table in cfg.get("callers", {}).items()
        if table.get("enabled") is True
    )


READ_TYPES = PANEL_READ_TYPES


def dataset_settings(cfg: dict, name: str) -> dict:
    """Validated per-dataset ``read_type``, ``callers`` and ``truth``.

    ``read_type`` defaults to ``short`` (``long`` = per-row platform from the
    manifest); ``callers`` defaults to every enabled caller; ``truth`` defaults
    to true. A listed caller that is unknown or disabled is an error: it means
    the profile is misconfigured, not that the pair should be silently dropped.
    An empty list is an error; duplicate entries are merged.
    """
    tables = _dataset_tables(cfg)
    if name not in tables:
        raise ValueError(f"unknown dataset: {name}")
    ds = tables[name]
    read_type = ds.get("read_type", "short")
    if read_type not in READ_TYPES:
        raise ValueError(
            f"dataset {name!r}: invalid read_type {read_type!r}; "
            f"expected one of: {', '.join(READ_TYPES)}"
        )
    if read_type != "short" and "datasets" not in cfg:
        raise ValueError(
            f"read_type {read_type!r} needs a [datasets.<key>] config; the legacy "
            "single-table [dataset] config supports only read_type = \"short\""
        )
    truth = ds.get("truth", True)
    if not isinstance(truth, bool):
        raise ValueError(f"dataset {name!r}: truth must be true or false, got {truth!r}")
    enabled = _enabled_callers(cfg)
    if "callers" in ds:
        listed = ds["callers"]
        if not isinstance(listed, list) or not all(isinstance(c, str) for c in listed):
            raise ValueError(f"dataset {name!r}: callers must be a list of caller keys")
        if not listed:
            raise ValueError(f"dataset {name!r}: callers must not be empty")
        configured = cfg.get("callers", {})
        unknown = [c for c in listed if c not in configured]
        if unknown:
            raise ValueError(
                f"dataset {name!r}: unknown caller(s) in callers: {', '.join(unknown)}; "
                f"configured: {', '.join(sorted(configured))}"
            )
        disabled = [c for c in listed if c not in enabled]
        if disabled:
            raise ValueError(
                f"dataset {name!r}: disabled caller(s) listed in callers: "
                f"{', '.join(disabled)}; enable them or remove them from the list"
            )
        callers = [c for c in enabled if c in listed]
    else:
        callers = enabled
    return {"read_type": read_type, "truth": truth, "callers": callers}


def _manifest_rows(panel_root: Path, read_type: str = "short") -> list[dict]:
    return read_panel_manifest(panel_root, read_type=read_type)


def _globals(cfg: dict) -> str:
    run = cfg["run"]
    lines = [
        f"WORK_ROOT={_sq(run['work_root'])}",
        f"REPORT_ROOT={_sq(run.get('report_root', 'reports'))}",
        f"TRUTH_ROOT={_sq(run.get('truth_root', 'truth'))}",
        f"THREADS={_sq(run['threads'])}",
        f"MATCH_WINDOW={_sq(cfg['scoring']['match_window'])}",
        f"SCORING_COORDINATE_POLICY={_sq(cfg['scoring'].get('coordinate_policy', 'legacy'))}",
        f"DEFAULT_DATASET={_sq(_default_dataset(cfg))}",
    ]
    # Preserve the old one-table shell contract for external scripts that still
    # use a legacy [dataset] config. Multi-dataset jobs use dataset-env.
    if "datasets" not in cfg:
        ds = cfg["dataset"]
        lines.extend(
            (
                f"REFERENCE={_sq(ds['reference'])}",
                f"TE_LIBRARY={_sq(ds['te_library'])}",
                f"REPEATMASKER={_sq(ds['repeatmasker'])}",
                f"TE_NAME={_sq(ds['te_name'])}",
                f"PANEL_ROOT={_sq(ds['panel_root'])}",
            )
        )
    return "\n".join(lines) + "\n"


def _dataset_env(cfg: dict, name: str) -> str:
    tables = _dataset_tables(cfg)
    if name not in tables:
        raise ValueError(f"unknown dataset: {name}")
    ds = tables[name]
    run = cfg["run"]
    work_root = run["work_root"]
    report_root = run.get("report_root", "reports")
    truth_root = run.get("truth_root", "truth")
    staged_te_library = str(Path("cache") / "te_libraries" / name / "library.fa")
    settings = dataset_settings(cfg, name)
    lines = [
        f"DATASET={_sq(name)}",
        f"DATASET_LABEL={_sq(ds.get('label', name))}",
        f"REFERENCE={_sq(ds['reference'])}",
        f"TE_LIBRARY_SOURCE={_sq(ds['te_library'])}",
        f"TE_LIBRARY={_sq(staged_te_library)}",
        f"REPEATMASKER={_sq(ds['repeatmasker'])}",
        f"REPEATMASKER_GFF={_sq(ds.get('repeatmasker_gff', ''))}",
        f"TE_NAME={_sq(ds['te_name'])}",
        f"PANEL_ROOT={_sq(ds['panel_root'])}",
        f"DATASET_WORK_ROOT={_sq(Path(work_root) / name)}",
        f"DATASET_REPORT_ROOT={_sq(Path(report_root) / 'datasets' / name)}",
        f"DATASET_TRUTH_ROOT={_sq(Path(truth_root) / name)}",
        f"DATASET_READ_TYPE={_sq(settings['read_type'])}",
        # 1 = score against exported truth; 0 = truth = false (run, normalize
        # and measure resources only; no truth export, no scoring).
        f"DATASET_TRUTH={_sq(1 if settings['truth'] else 0)}",
    ]
    return "\n".join(lines) + "\n"


def _datasets(cfg: dict, selection: str | None) -> str:
    tables = _dataset_tables(cfg)
    rows = [
        "\t".join((key, str(tables[key].get("label", key)), str(tables[key]["panel_root"])))
        for key in _select_datasets(cfg, selection)
    ]
    return "".join(row + "\n" for row in rows)


def _selected_callers(cfg: dict, selection: str | None) -> list[str]:
    """Enabled callers, restricted to those paired with a selected dataset.

    Without a selection this is every enabled caller (the historical output).
    With one, it is the union of the selected datasets' ``callers`` lists, so
    a caller no selected dataset runs gets no inputs prepared for it. A
    dataset without a ``callers`` key pairs with every enabled caller, so
    existing profiles give the same list either way.
    """
    enabled = _enabled_callers(cfg)
    if selection is None:
        return enabled
    used: set[str] = set()
    for dataset in _select_datasets(cfg, selection):
        used.update(dataset_settings(cfg, dataset)["callers"])
    return [name for name in enabled if name in used]


def _callers(cfg: dict, selection: str | None = None) -> str:
    return "".join(f"{name}\n" for name in _selected_callers(cfg, selection))


def _adapter_key(table: dict) -> str:
    # Private/versioned adapter directories still use the same caller contract.
    return table.get("adapter_type") or Path(table.get("adapter", "")).name


def _caller_env(cfg: dict, name: str) -> str:
    table = cfg.get("callers", {}).get(name, {})
    mapping = ADAPTER_ENV_MAP.get(_adapter_key(table))
    if not mapping:
        return ""
    values = {env: table[key] for key, env in mapping.items() if key in table}
    # submit_benchmark.sh --rt3-repo: test another RelocaTE3 checkout (e.g. a
    # feature worktree) without editing the config.
    override = os.environ.get("RT3_REPO_OVERRIDE")
    if override and "RT3_REPO" in values:
        values["RT3_REPO"] = override
    lines = [f"{env}={_sq(value)}" for env, value in values.items()]
    return ("\n".join(lines) + "\n") if lines else ""


def _adapter(cfg: dict, name: str) -> str:
    table = cfg.get("callers", {}).get(name, {})
    return (table.get("adapter") or f"callers/{name}") + "\n"


def _labels(cfg: dict, selection: str | None = None) -> str:
    callers = cfg.get("callers", {})
    rows = [
        f"{name}\t{callers.get(name, {}).get('label') or pretty_caller(name)}"
        for name in _selected_callers(cfg, selection)
    ]
    return "\n".join(rows) + "\n" if rows else ""


def _task_records(cfg: dict, dataset_selection: str | None = None) -> list[dict]:
    records = []
    tables = _dataset_tables(cfg)
    for dataset in _select_datasets(cfg, dataset_selection):
        panel_root = Path(tables[dataset]["panel_root"])
        settings = dataset_settings(cfg, dataset)
        rows = _manifest_rows(panel_root, settings["read_type"])
        for caller in settings["callers"]:
            for row in rows:
                record = {
                    "dataset": dataset,
                    "caller": caller,
                    "sample": row["sample"],
                    "coverage": row["coverage"],
                    "replicate": row["replicate"],
                    "divergence": row.get("divergence_percent", ""),
                }
                # Branch on the dataset's read type, not on the row's columns:
                # short rows pass every source column through, `reads` included.
                if settings["read_type"] != "short":
                    record["r1"] = str(panel_path(panel_root, row["reads"]))
                    record["r2"] = LONG_READ_R2
                    record["read_type"] = row["read_type"]
                else:
                    record["r1"] = str(panel_path(panel_root, row["r1"]))
                    record["r2"] = str(panel_path(panel_root, row["r2"]))
                records.append(record)
    return records


# Task line format (one tab-separated line per array task, read by
# run_benchmark_array.sh and submit_benchmark.sh):
#   short: dataset caller sample coverage replicate r1 r2
#   long : dataset caller sample coverage replicate reads - read_type
# Short lines are unchanged (7 fields, no trailing field). A long line keeps
# the same first 7 columns with the single FASTQ in the r1 slot and a literal
# "-" in the r2 slot (bash `read` collapses empty tab-separated fields, so the
# slot cannot be left empty), then appends the resolved per-row read type
# (ont/ont-hq/hifi/clr). An 8th field present <=> long-read task.
LONG_READ_R2 = "-"


def _tasks(cfg: dict, selection: str | None) -> str:
    fields = (
        ("dataset", "caller", "sample", "coverage", "replicate", "r1", "r2")
        if "datasets" in cfg
        else ("caller", "sample", "coverage", "replicate", "r1", "r2")
    )
    lines = []
    for record in _task_records(cfg, selection):
        values = [record[field] for field in fields]
        if "read_type" in record:
            values.append(record["read_type"])
        lines.append("\t".join(values) + "\n")
    return "".join(lines)


def _parse_filter(value: str | None) -> set[str] | None:
    if value is None:
        return None
    return {item.strip() for item in value.split(",") if item.strip()}


def _indices(cfg: dict, dataset_selection: str | None, filters: dict) -> str:
    wanted = {key: _parse_filter(value) for key, value in filters.items()}
    matched = [
        index
        for index, record in enumerate(_task_records(cfg, dataset_selection))
        if all(
            allowed is None or record[key] in allowed
            for key, allowed in wanted.items()
        )
    ]
    return ",".join(str(index) for index in matched) + "\n"


def run(argv=None) -> str:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config/benchmark.toml", type=Path)
    parser.add_argument(
        "--dataset",
        help="dataset key, comma-separated keys, or full (default: config default)",
    )
    parser.add_argument(
        "mode",
        choices=(
            "globals",
            "datasets",
            "dataset-env",
            "callers",
            "caller-env",
            "adapter",
            "labels",
            "tasks",
            "count",
            "indices",
        ),
    )
    parser.add_argument("name", nargs="?", help="dataset or caller name")
    parser.add_argument("--caller")
    parser.add_argument("--coverage")
    parser.add_argument("--divergence")
    parser.add_argument("--replicate")
    parser.add_argument("--sample")
    args = parser.parse_args(argv)
    cfg = load_config(args.config)

    if args.mode == "globals":
        return _globals(cfg)
    if args.mode == "datasets":
        return _datasets(cfg, args.dataset)
    if args.mode == "dataset-env":
        if not args.name:
            parser.error("dataset-env requires a dataset name")
        return _dataset_env(cfg, args.name)
    if args.mode == "callers":
        return _callers(cfg, args.dataset)
    if args.mode == "caller-env":
        if not args.name:
            parser.error("caller-env requires a caller name")
        return _caller_env(cfg, args.name)
    if args.mode == "adapter":
        if not args.name:
            parser.error("adapter requires a caller name")
        return _adapter(cfg, args.name)
    if args.mode == "labels":
        return _labels(cfg, args.dataset)
    if args.mode == "tasks":
        return _tasks(cfg, args.dataset)
    if args.mode == "count":
        return f"{len(_task_records(cfg, args.dataset))}\n"
    if args.mode == "indices":
        return _indices(
            cfg,
            args.dataset,
            {
                "caller": args.caller,
                "coverage": args.coverage,
                "divergence": args.divergence,
                "replicate": args.replicate,
                "sample": args.sample,
            },
        )
    raise AssertionError("unreachable")


def main(argv=None) -> int:
    try:
        sys.stdout.write(run(argv))
    except (KeyError, ValueError, FileNotFoundError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
