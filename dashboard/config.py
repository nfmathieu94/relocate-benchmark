"""Runtime configuration for the dashboard entry points."""
from __future__ import annotations

import argparse
import os
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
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
    return LongReadLocations(
        config_path=config_path,
        report_root=Path(report_root) if report_root else None,
        short_baseline=Path(baseline) if baseline else None,
        short_baseline_caller=str(
            dashboard.get("short_baseline_caller", "relocate3-blat-bwaaln")
        ),
    )
