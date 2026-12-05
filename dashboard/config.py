"""Runtime configuration for the dashboard entry points."""
from __future__ import annotations

import argparse
import csv
import os
import re
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

REPORT_DIR_ENV = "RELOCATE_REPORT_DIR"


def report_dir_from_args(
    argv: Sequence[str] | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path:
    """Return CLI report dir, then environment dir, then ``reports``.

    ``parse_known_args`` is intentional: Streamlit adds its own process
    arguments before the application arguments following ``--``.
    """
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--report-dir", type=Path)
    args, _unknown = parser.parse_known_args(argv)
    if args.report_dir is not None:
        return args.report_dir
    env = os.environ if environ is None else environ
    return Path(env.get(REPORT_DIR_ENV, "reports"))


# --- Long vs short reads tab -------------------------------------------------

LONGREAD_CONFIG_ENV = "RELOCATE_LONGREAD_CONFIG"
DEFAULT_LONGREAD_CONFIG = Path("config/benchmark.longread.toml")


@dataclass(frozen=True)
class LongReadLocations:
    """Where the long-vs-short tab reads its tables.

    ``report_root`` is the long-read profile's ``[run].report_root``;
    ``short_baseline`` (from its ``[dashboard]`` section) is the frozen
    short-read riceTElib report directory, filtered to ``short_baseline_caller``.
    Relative paths resolve from the working directory (the repository root,
    as for every pipeline script and the default ``reports`` directory).
    """

    config_path: Path
    report_root: Path | None
    short_baseline: Path | None
    short_baseline_caller: str
    #: caller key -> commit taken from its pinned checkout name
    #: (``.../RelocaTE3-bench-<sha>``); callers without one are left out.
    caller_commits: dict[str, str] = field(default_factory=dict)
    #: Real lines expected in the concordance tables: the sample column of
    #: ``[concordance].long_dataset``'s panel manifest (a fixed long read type
    #: keeps sample ids = lines); empty when the manifest is not readable.
    real_lines: tuple[str, ...] = ()


def _panel_samples(config: dict, dataset: str) -> tuple[str, ...]:
    """Sample ids in ``dataset``'s ``panel_manifest.tsv``; ``()`` if unreadable."""
    panel_root = config.get("datasets", {}).get(dataset, {}).get("panel_root")
    if not panel_root:
        return ()
    manifest = Path(panel_root) / "panel_manifest.tsv"
    try:
        with manifest.open(newline="") as handle:
            rows = csv.DictReader(handle, delimiter="\t")
            return tuple(
                row["sample"].strip() for row in rows if (row.get("sample") or "").strip()
            )
    except (OSError, KeyError, csv.Error):
        return ()


_COMMIT_SUFFIX = re.compile(r"(?:^|[-_])([0-9a-f]{7,40})$")


def commit_tag(path: str | Path | None) -> str | None:
    """Commit named by a path component ending in ``-<sha>``, else ``None``.

    The benchmark names frozen artifacts after their commit
    (``reports/checkpoint-213a0df``, ``RelocaTE3-bench-2dcbaac``); the last
    such component wins.
    """
    if path is None:
        return None
    found = None
    for part in Path(path).parts:
        match = _COMMIT_SUFFIX.search(part)
        if match:
            found = match.group(1)
    return found


def longread_config_path(environ: Mapping[str, str] | None = None) -> Path:
    """Return the long-read profile path: environment override, else the default."""
    env = os.environ if environ is None else environ
    value = env.get(LONGREAD_CONFIG_ENV, "")
    return Path(value) if value else DEFAULT_LONGREAD_CONFIG


def longread_locations(config_path: str | Path) -> LongReadLocations | None:
    """Parse the long-read profile; ``None`` when the file does not exist."""
    config_path = Path(config_path)
    if not config_path.is_file():
        return None
    with config_path.open("rb") as handle:
        config = tomllib.load(handle)
    run = config.get("run", {})
    dashboard = config.get("dashboard", {})
    report_root = run.get("report_root")
    baseline = dashboard.get("short_baseline")
    commits = {}
    for caller, settings in config.get("callers", {}).items():
        tag = commit_tag(settings.get("repo")) if isinstance(settings, dict) else None
        if tag:
            commits[caller] = tag
    return LongReadLocations(
        config_path=config_path,
        report_root=Path(report_root) if report_root else None,
        short_baseline=Path(baseline) if baseline else None,
        short_baseline_caller=str(
            dashboard.get("short_baseline_caller", "relocate3-blat-bwaaln")
        ),
        caller_commits=commits,
        real_lines=_panel_samples(
            config, config.get("concordance", {}).get("long_dataset", "real_ont")
        ),
    )
