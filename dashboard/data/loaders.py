"""Read one or more isolated benchmark-dataset report bundles."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd

from .validation import (
    LONGREAD_SPECS,
    REPORT_SPECS,
    ReportSpec,
    ReportValidationError,
    validate_report,
)

if TYPE_CHECKING:
    from dashboard.config import LongReadLocations


# Keys whose key-derived label reads badly (mirrors pipeline/config_env.py;
# relocate3-longread-l8 is labelled there through its profile `label` key,
# since config_env.py is hash-pinned).
CALLER_LABELS = {
    "relocate3-longread": "RelocaTE3 long-read",
    "relocate3-longread-l8": "RelocaTE3 long-read L8",
}


def pretty_caller(key: str) -> str:
    """Display label for a caller key.

    ``relocate3-<te>-<genome>`` -> ``RelocaTE3-<te>/<genome>``; ``relocate2`` ->
    ``RelocaTE2``; keys in ``CALLER_LABELS`` take their explicit label. Mirrors
    ``pipeline/config_env.py::pretty_caller`` and the R ``pretty_caller`` so the
    dashboard, PDF, and figures agree.
    """
    if key in CALLER_LABELS:
        return CALLER_LABELS[key]
    m = re.match(r"^relocate3-([^-]+)-(.+)$", key)
    if m:
        return f"RelocaTE3-{m.group(1)}/{m.group(2)}"
    if key.lower().startswith("relocate"):
        return "RelocaTE" + key[len("relocate") :]
    return key


@dataclass(frozen=True)
class ReportBundle:
    report_dir: Path
    correctness: pd.DataFrame
    precision: pd.DataFrame
    head_to_head: pd.DataFrame
    resources: pd.DataFrame
    dataset_key: str = "benchmark"
    dataset_label: str = "Benchmark"

    def frames(self) -> dict[str, pd.DataFrame]:
        return {
            "correctness": self.correctness,
            "precision": self.precision,
            "head_to_head": self.head_to_head,
            "resources": self.resources,
        }


def load_report(path: str | Path, spec: ReportSpec) -> pd.DataFrame:
    """Load one TSV under an explicit schema contract."""
    path = Path(path)
    if not path.is_file():
        raise ReportValidationError(path, ["file does not exist"])
    if path.stat().st_size == 0:
        raise ReportValidationError(path, ["file is empty"])
    try:
        frame = pd.read_csv(path, sep="\t", dtype="string", keep_default_na=False)
    except pd.errors.EmptyDataError as exc:
        raise ReportValidationError(path, ["file has no header or data"]) from exc
    except pd.errors.ParserError as exc:
        raise ReportValidationError(path, [f"TSV parse error: {exc}"]) from exc
    return validate_report(frame, spec, path)


@dataclass(frozen=True)
class BenchmarkSuite:
    report_dir: Path
    datasets: tuple[ReportBundle, ...]

    def by_key(self, key: str) -> ReportBundle:
        for bundle in self.datasets:
            if bundle.dataset_key == key:
                return bundle
        raise KeyError(key)


def load_reports(
    report_dir: str | Path = "reports",
    *,
    dataset_key: str = "benchmark",
    dataset_label: str = "Benchmark",
) -> ReportBundle:
    """Load all dashboard inputs, failing with the precise invalid report."""
    report_dir = Path(report_dir)
    loaded = {
        name: load_report(report_dir / spec.filename, spec)
        for name, spec in REPORT_SPECS.items()
    }
    # Render caller keys as display labels (RelocaTE3-<te>/<genome>) uniformly so
    # every page/filter/plot agrees. The `caller` column is display + filter key
    # here; the on-disk reports keep the fs-safe keys.
    for frame in loaded.values():
        if "caller" in frame.columns:
            frame["caller"] = frame["caller"].map(pretty_caller)
    return ReportBundle(
        report_dir=report_dir,
        dataset_key=dataset_key,
        dataset_label=dataset_label,
        **loaded,
    )


def load_report_suite(report_dir: str | Path = "reports") -> BenchmarkSuite:
    """Load a dataset manifest, falling back to the legacy single-report layout."""
    report_dir = Path(report_dir)
    manifest = report_dir / "datasets.tsv"
    if not manifest.is_file():
        return BenchmarkSuite(report_dir, (load_reports(report_dir),))
    table = pd.read_csv(manifest, sep="\t", dtype="string", keep_default_na=False)
    required = {"dataset", "label", "report_dir"}
    missing = sorted(required - set(table.columns))
    if missing:
        raise ReportValidationError(
            manifest, [f"missing required column(s): {', '.join(missing)}"]
        )
    if table.empty:
        raise ReportValidationError(manifest, ["table has no data rows"])
    if table["dataset"].duplicated().any():
        raise ReportValidationError(manifest, ["dataset keys are not unique"])
    # Optional `truth` column (aggregate.sh): truth = false datasets have only
    # resources and normalized calls, no correctness tables, so the scored
    # pages skip them. A manifest without the column is all truth datasets.
    if "truth" in table.columns:
        bad = sorted(set(table["truth"]) - {"true", "false"})
        if bad:
            raise ReportValidationError(
                manifest, [f"truth must be true or false, got: {', '.join(bad)}"]
            )
        table = table[table["truth"] == "true"]
        if table.empty:
            raise ReportValidationError(
                manifest, ["no dataset with truth = true to display"]
            )
    bundles = []
    root = report_dir.resolve()
    for row in table.to_dict("records"):
        path = (report_dir / row["report_dir"]).resolve()
        if path != root and root not in path.parents:
            raise ReportValidationError(
                manifest, [f"report_dir escapes report root: {row['report_dir']}"]
            )
        bundles.append(
            load_reports(
                path,
                dataset_key=row["dataset"],
                dataset_label=row["label"],
            )
        )
    return BenchmarkSuite(report_dir, tuple(bundles))


# --- Long vs short reads tab -------------------------------------------------


@dataclass(frozen=True)
class LongReadBundle:
    """Whatever long-vs-short tables exist; ``None`` marks an absent table.

    ``sim_*``: simulated long-read riceTElib (``datasets/ricetelib_lr``).
    ``short_*``: the frozen short-read riceTElib baseline, every caller (the
    transforms keep only the configured baseline caller).
    ``ont_resources`` / ``illumina_resources``: truthless real-data runs.
    ``pairs`` / ``control``: real-line concordance (``concordance/``).
    Caller keys stay raw (no ``pretty_caller``): the page labels by technology.
    """

    report_root: Path | None
    short_baseline: Path | None
    short_baseline_caller: str
    sim_correctness: pd.DataFrame | None = None
    sim_precision: pd.DataFrame | None = None
    sim_resources: pd.DataFrame | None = None
    short_correctness: pd.DataFrame | None = None
    short_precision: pd.DataFrame | None = None
    short_resources: pd.DataFrame | None = None
    ont_resources: pd.DataFrame | None = None
    illumina_resources: pd.DataFrame | None = None
    pairs: pd.DataFrame | None = None
    control: pd.DataFrame | None = None


def load_optional_report(path: str | Path, spec: ReportSpec) -> pd.DataFrame | None:
    """Load a TSV that may not exist yet.

    A missing file, an empty file, or a header-only table (what aggregation
    writes before any sample finished) returns ``None``. A table with rows is
    validated like every other report and raises when malformed.
    """
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        return None
    try:
        frame = pd.read_csv(path, sep="\t", dtype="string", keep_default_na=False)
    except pd.errors.EmptyDataError:
        return None
    except pd.errors.ParserError as exc:
        raise ReportValidationError(path, [f"TSV parse error: {exc}"]) from exc
    if frame.empty:
        return None
    return validate_report(frame, spec, path)


def load_longread_bundle(locations: "LongReadLocations") -> LongReadBundle:
    """Load every long-vs-short table that exists under the profile's roots.

    Deliberately not ``load_report_suite``: that requires a truth dataset and
    all four scored tables, while here every table is optional until the
    long-read runs and aggregation have happened.
    """
    tables: dict[str, pd.DataFrame | None] = {}
    root = locations.report_root
    if root is not None:
        sim = root / "datasets" / "ricetelib_lr"
        for name in ("correctness", "precision", "resources"):
            spec = REPORT_SPECS[name]
            tables[f"sim_{name}"] = load_optional_report(sim / spec.filename, spec)
        real = LONGREAD_SPECS["real_resources"]
        tables["ont_resources"] = load_optional_report(
            root / "datasets" / "real_ont" / real.filename, real
        )
        tables["illumina_resources"] = load_optional_report(
            root / "datasets" / "real_illumina" / real.filename, real
        )
        for name in ("pairs", "control"):
            spec = LONGREAD_SPECS[name]
            tables[name] = load_optional_report(
                root / "concordance" / spec.filename, spec
            )
    baseline = locations.short_baseline
    if baseline is not None:
        for name in ("correctness", "precision", "resources"):
            spec = REPORT_SPECS[name]
            tables[f"short_{name}"] = load_optional_report(baseline / spec.filename, spec)
    return LongReadBundle(
        report_root=root,
        short_baseline=baseline,
        short_baseline_caller=locations.short_baseline_caller,
        **tables,
    )
