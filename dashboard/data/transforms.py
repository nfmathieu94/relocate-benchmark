"""Display-only summaries derived from authoritative combined report values."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd

from .loaders import BenchmarkSuite, ReportBundle, pretty_caller


@dataclass(frozen=True)
class FilterSelection:
    callers: tuple[Any, ...] | None = None
    coverages: tuple[Any, ...] | None = None
    divergences: tuple[Any, ...] | None = None
    classes: tuple[Any, ...] | None = None
    cellular_fractions: tuple[Any, ...] | None = None
    samples: tuple[Any, ...] | None = None
    replicates: tuple[Any, ...] | None = None
    te_groups: tuple[Any, ...] | None = None
    te_classes: tuple[Any, ...] | None = None
    te_orders: tuple[Any, ...] | None = None
    te_superfamilies: tuple[Any, ...] | None = None


FILTER_COLUMNS = {
    "callers": "caller",
    "coverages": "coverage",
    "divergences": "divergence_percent",
    "classes": "biological_class",
    "cellular_fractions": "cellular_fraction",
    "samples": "sample",
    "replicates": "replicate",
    "te_groups": "te_group",
    "te_classes": "te_class",
    "te_orders": "te_order",
    "te_superfamilies": "te_superfamily",
}


def _sorted_values(values: set[Any]) -> tuple[Any, ...]:
    clean = [value for value in values if not pd.isna(value) and value != ""]
    try:
        return tuple(sorted(clean))
    except TypeError:
        return tuple(sorted(clean, key=str))


def available_filters(bundle: ReportBundle) -> dict[str, tuple[Any, ...]]:
    """Return data-driven filter values from every report that has the field."""
    options: dict[str, set[Any]] = {name: set() for name in FILTER_COLUMNS}
    for frame in bundle.frames().values():
        for name, column in FILTER_COLUMNS.items():
            if column in frame.columns:
                options[name].update(frame[column].dropna().tolist())
    return {name: _sorted_values(values) for name, values in options.items()}


def apply_filters(frame: pd.DataFrame, selection: FilterSelection) -> pd.DataFrame:
    """Apply only filters represented by columns in ``frame``."""
    keep = pd.Series(True, index=frame.index)
    for attr, column in FILTER_COLUMNS.items():
        selected = getattr(selection, attr)
        if selected is not None and column in frame.columns:
            keep &= frame[column].isin(selected)
    return frame.loc[keep].copy()


def overall_summary(correctness: pd.DataFrame, precision: pd.DataFrame) -> pd.DataFrame:
    """Return pooled recall and mean per-sample precision for each caller."""
    recall = (
        correctness.groupby("caller", as_index=False, observed=True)[
            ["detected_events", "truth_events"]
        ]
        .sum()
        .assign(
            detection_recall=lambda data: data["detected_events"] / data["truth_events"]
        )
    )
    prec = (
        precision.groupby("caller", as_index=False, observed=True)["overall_precision"]
        .mean()
        .rename(columns={"overall_precision": "mean_sample_precision"})
    )
    return recall.merge(prec, on="caller", how="outer")


def _f1(frame: pd.DataFrame) -> pd.Series:
    """Harmonic mean of recall and precision, 0 when both are 0.

    Guards the 0/0 that would otherwise put NaN in the headline table -- a
    caller that finds nothing scores 0, not "missing".
    """
    recall = frame["detection_recall"].astype(float)
    precision = frame["mean_sample_precision"].astype(float)
    total = recall + precision
    return ((2 * recall * precision) / total.where(total != 0)).fillna(0.0)


def cross_dataset_summary(suite: BenchmarkSuite) -> pd.DataFrame:
    """Pooled recall, mean precision, and F1 for every dataset x caller.

    Every other page scopes to one dataset via the sidebar selector. This is
    the one view that puts all datasets side by side, so a reader can see
    where RelocaTE3 leads and where it only ties.
    """
    rows = []
    for bundle in suite.datasets:
        summary = overall_summary(bundle.correctness, bundle.precision)
        summary.insert(0, "dataset_label", bundle.dataset_label)
        summary.insert(0, "dataset_key", bundle.dataset_key)
        rows.append(summary)
    if not rows:
        return pd.DataFrame(
            columns=[
                "dataset_key", "dataset_label", "caller",
                "detection_recall", "mean_sample_precision", "f1",
            ]
        )
    combined = pd.concat(rows, ignore_index=True)
    combined["f1"] = _f1(combined)
    return combined


def accuracy_summary(correctness: pd.DataFrame, metric: str) -> pd.DataFrame:
    """Aggregate a count-backed correctness metric by caller/coverage/class."""
    definitions = {
        "detection_recall": ("detected_events", "truth_events"),
        "status_accuracy_given_detected": ("status_correct_events", "detected_events"),
        "exact_tsd_accuracy_given_detected": ("tsd_exact_events", "detected_events"),
    }
    if metric not in definitions:
        raise ValueError(f"Unsupported correctness metric: {metric}")
    numerator, denominator = definitions[metric]
    grouped = correctness.groupby(
        ["caller", "coverage", "biological_class"], as_index=False, observed=True
    )[[numerator, denominator]].sum()
    grouped["value"] = grouped[numerator] / grouped[denominator].replace(0, pd.NA)
    grouped["metric"] = metric
    return grouped


def precision_summary(precision: pd.DataFrame, metric: str) -> pd.DataFrame:
    """Aggregate authoritative per-sample precision metrics by caller/coverage."""
    allowed = {"overall_precision", "false_discovery_rate", "false_positive_calls"}
    if metric not in allowed:
        raise ValueError(f"Unsupported precision metric: {metric}")
    grouped = precision.groupby(
        ["caller", "coverage"], as_index=False, observed=True
    )[metric].mean()
    return grouped.rename(columns={metric: "value"}).assign(metric=metric)


def somatic_summary(correctness: pd.DataFrame) -> pd.DataFrame:
    """Return somatic recall by caller, coverage, and cellular fraction."""
    somatic = correctness[
        correctness["biological_class"].str.contains("somatic", case=False, na=False)
    ]
    grouped = somatic.groupby(
        ["caller", "coverage", "cellular_fraction", "expected_vaf"],
        as_index=False,
        observed=True,
    )[["detected_events", "truth_events"]].sum()
    grouped["detection_recall"] = (
        grouped["detected_events"] / grouped["truth_events"].replace(0, pd.NA)
    )
    return grouped


def te_group_summary(correctness: pd.DataFrame, metric: str) -> pd.DataFrame:
    """Aggregate a count-backed metric by caller, coverage, and curated TE group."""
    if "te_group" not in correctness.columns:
        return pd.DataFrame()
    definitions = {
        "detection_recall": ("detected_events", "truth_events"),
        "status_accuracy_given_detected": ("status_correct_events", "detected_events"),
        "exact_tsd_accuracy_given_detected": ("tsd_exact_events", "detected_events"),
    }
    if metric not in definitions:
        raise ValueError(f"Unsupported TE-group metric: {metric}")
    numerator, denominator = definitions[metric]
    dimensions = [
        column
        for column in (
            "caller",
            "coverage",
            "te_group",
            "te_class",
            "te_order",
            "te_superfamily",
        )
        if column in correctness.columns
    ]
    grouped = correctness.groupby(
        dimensions, as_index=False, observed=True, dropna=False
    )[[numerator, denominator]].sum()
    grouped["value"] = grouped[numerator] / grouped[denominator].replace(0, pd.NA)
    return grouped.assign(metric=metric)


def head_to_head_long(head_to_head: pd.DataFrame) -> pd.DataFrame:
    """Convert dynamic N-caller comparison columns into tidy caller rows."""
    suffix = "_detection_recall"
    id_columns = [
        "coverage",
        "replicate",
    ] + [
        column
        for column in ("dataset_id", "divergence_percent", "divergence_replicate")
        if column in head_to_head.columns
    ] + [
        "biological_class",
        "cellular_fraction",
    ] + [
        column
        for column in ("te_group", "te_class", "te_order", "te_superfamily")
        if column in head_to_head.columns
    ]
    frames = []
    for recall_column in sorted(
        column for column in head_to_head.columns if column.endswith(suffix)
    ):
        caller_key = recall_column[: -len(suffix)]
        status_column = f"{caller_key}_status_accuracy_given_detected"
        columns = id_columns + [recall_column]
        if status_column in head_to_head.columns:
            columns.append(status_column)
        frame = head_to_head[columns].copy().rename(
            columns={
                recall_column: "detection_recall",
                status_column: "status_accuracy_given_detected",
            }
        )
        frame["caller"] = pretty_caller(caller_key)
        frames.append(frame)
    if not frames:
        return pd.DataFrame(columns=id_columns + ["caller", "detection_recall"])
    return pd.concat(frames, ignore_index=True)


def resource_summary(resources: pd.DataFrame) -> pd.DataFrame:
    """Return mean runtime and memory by caller and coverage."""
    grouped = resources.groupby(
        ["caller", "coverage"], as_index=False, observed=True
    )[["wall_seconds", "max_rss_kb"]].mean()
    grouped["wall_minutes"] = grouped["wall_seconds"] / 60
    grouped["max_rss_gib"] = grouped["max_rss_kb"] / (1024**2)
    return grouped


# --- Long vs short reads tab -------------------------------------------------
# Pure helpers for dashboard/pages/06_long_vs_short.py. Inputs are the raw
# (validated) tables of a LongReadBundle; caller keys are raw, not pretty.

TECH_SHORT = "Short-read R3 (213a0df)"
TECH_ONT = "Long-read R3 ONT-HQ"
TECH_HIFI = "Long-read R3 HiFi"
#: Display order for legends and tables.
TECH_ORDER = (TECH_SHORT, TECH_ONT, TECH_HIFI)
_PLATFORM_TECH = {"ont-hq": TECH_ONT, "hifi": TECH_HIFI}

#: Short class labels the tab uses (hom / het / somatic).
CLASS_LABELS = {"homozygous": "hom", "heterozygous": "het"}

REAL_TECH_ONT = "Long-read R3 (ONT, per line)"
REAL_TECH_ILLUMINA = "Short-read R3 (Illumina, per library)"

#: Union comparisons shown as concordance bars, with the label of set_b's
#: private calls.
CONCORDANCE_UNIONS = {
    "long_vs_short_union": "Short-read only",
    "long_vs_r2_union": "RelocaTE2 only",
}
CONCORDANCE_LABELS = {
    "long_vs_short": "Long vs one short-read library",
    "long_vs_short_union": "Long vs short-read R3 (all libraries)",
    "long_vs_r2": "Long vs one RelocaTE2 library",
    "long_vs_r2_union": "Long vs RelocaTE2 (all libraries)",
    "short_vs_r2": "Short-read R3 vs RelocaTE2 (same library)",
    "short_vs_short": "Short-read library vs library",
}
CONTROL_SET_LABELS = {"long": "Long-read R3", "short": "Short-read R3", "r2": "RelocaTE2"}


def _long_platform(frame: pd.DataFrame) -> pd.Series:
    """``platform`` column when present, else the ``<platform>_`` sample prefix."""
    if "platform" in frame.columns:
        platform = frame["platform"].astype("string").fillna("")
    else:
        platform = pd.Series("", index=frame.index, dtype="string")
    prefix = frame["sample"].astype("string").str.split("_", n=1).str[0]
    return platform.where(platform != "", prefix).str.lower()


def lr_technology_frame(
    short: pd.DataFrame | None, long: pd.DataFrame | None, short_caller: str
) -> pd.DataFrame:
    """Stack the short-read baseline (one caller only) and long-read rows.

    Adds a ``technology`` column: ``TECH_SHORT`` for the baseline caller,
    ONT-HQ / HiFi for long reads by platform. Long rows of any other
    platform keep a generic ``Long-read R3 <platform>`` label.
    """
    frames = []
    if short is not None:
        rows = short[short["caller"] == short_caller].copy()
        rows["technology"] = TECH_SHORT
        frames.append(rows)
    if long is not None:
        rows = long.copy()
        platform = _long_platform(rows)
        rows["technology"] = platform.map(
            lambda p: _PLATFORM_TECH.get(p, f"Long-read R3 {p}")
        ).astype("string")
        frames.append(rows)
    if not frames:
        return pd.DataFrame(columns=["technology", "caller", "sample", "coverage"])
    combined = pd.concat(frames, ignore_index=True)
    combined["technology"] = combined["technology"].astype("string")
    return combined


_SAMPLE_KEYS = ["technology", "sample", "coverage", "replicate"]


def lr_sample_recall(correctness: pd.DataFrame) -> pd.DataFrame:
    """Per-sample detection recall: sum(detected) / sum(truth) over class rows."""
    grouped = correctness.groupby(_SAMPLE_KEYS, as_index=False, observed=True)[
        ["detected_events", "truth_events"]
    ].sum()
    grouped["recall"] = (
        grouped["detected_events"] / grouped["truth_events"].replace(0, pd.NA)
    ).astype(float)
    return grouped


def lr_sample_precision(precision: pd.DataFrame) -> pd.DataFrame:
    """Per-sample precision, read only from ``precision.tsv``."""
    data = precision[_SAMPLE_KEYS + ["overall_precision"]].copy()
    data["precision"] = data["overall_precision"].astype(float)
    return data


def lr_sample_resources(resources: pd.DataFrame) -> pd.DataFrame:
    """Per-sample wall time in hours and peak RSS in GiB."""
    data = resources[_SAMPLE_KEYS + ["wall_seconds", "max_rss_kb"]].copy()
    data["wall_hours"] = data["wall_seconds"].astype(float) / 3600
    data["rss_gib"] = data["max_rss_kb"].astype(float) / (1024**2)
    return data


def _class_label(value: str) -> str:
    if "somatic" in str(value).lower():
        return "somatic"
    return CLASS_LABELS.get(str(value), str(value))


def _pooled_recall(correctness: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    grouped = correctness.groupby(keys, as_index=False, observed=True)[
        ["detected_events", "truth_events"]
    ].sum()
    grouped["recall"] = (
        grouped["detected_events"] / grouped["truth_events"].replace(0, pd.NA)
    ).astype(float)
    return grouped


def lr_class_recall(correctness: pd.DataFrame) -> pd.DataFrame:
    """Recall pooled over replicates by technology, coverage, hom/het/somatic."""
    data = correctness.copy()
    data["class_label"] = data["biological_class"].map(_class_label)
    return _pooled_recall(data, ["technology", "coverage", "class_label"])


def lr_te_group_recall(correctness: pd.DataFrame) -> pd.DataFrame:
    """Recall pooled over replicates by technology, coverage and TE group."""
    if "te_group" not in correctness.columns:
        return pd.DataFrame(columns=["technology", "coverage", "te_group", "recall"])
    return _pooled_recall(correctness, ["technology", "coverage", "te_group"])


def lr_sim_summary(
    recall: pd.DataFrame | None,
    precision: pd.DataFrame | None,
    resources: pd.DataFrame | None,
) -> pd.DataFrame:
    """Technology x coverage means of recall, precision, wall h and RSS GiB."""
    keys = ["technology", "coverage"]
    parts = []
    for frame, column, name in (
        (recall, "recall", "mean_recall"),
        (precision, "precision", "mean_precision"),
        (resources, "wall_hours", "mean_wall_hours"),
        (resources, "rss_gib", "mean_rss_gib"),
    ):
        if frame is None or frame.empty:
            continue
        parts.append(
            frame.groupby(keys, as_index=False, observed=True)[column]
            .mean()
            .rename(columns={column: name})
        )
    if not parts:
        return pd.DataFrame(columns=keys)
    summary = parts[0]
    for part in parts[1:]:
        summary = summary.merge(part, on=keys, how="outer")
    order = {tech: i for i, tech in enumerate(TECH_ORDER)}
    summary["_order"] = summary["technology"].map(lambda t: order.get(t, len(order)))
    return (
        summary.sort_values(["_order", "coverage"])
        .drop(columns="_order")
        .reset_index(drop=True)
    )


def lr_concordance_bars(pairs: pd.DataFrame, window: int) -> pd.DataFrame:
    """Shared / long-only / other-only call counts per line for the union pairs."""
    rows = pairs[
        (pairs["window"] == window) & pairs["comparison"].isin(CONCORDANCE_UNIONS)
    ]
    records = []
    for row in rows.to_dict("records"):
        for category, column in (
            ("Shared", "shared"),
            ("Long-read only", "a_only"),
            (CONCORDANCE_UNIONS[row["comparison"]], "b_only"),
        ):
            records.append(
                {
                    "line": row["line"],
                    "comparison": row["comparison"],
                    "comparison_label": CONCORDANCE_LABELS[row["comparison"]],
                    "category": category,
                    "calls": int(row[column]),
                }
            )
    return pd.DataFrame(
        records,
        columns=["line", "comparison", "comparison_label", "category", "calls"],
    )


def lr_jaccard_ranges(pairs: pd.DataFrame, window: int) -> pd.DataFrame:
    """Per-library Jaccard spread per line: long vs each library, library vs library."""
    rows = pairs[
        (pairs["window"] == window)
        & pairs["comparison"].isin(("long_vs_short", "short_vs_short"))
    ].copy()
    rows["jaccard"] = rows["jaccard"].astype(float)
    grouped = rows.groupby(["line", "comparison"], as_index=False, observed=True).agg(
        pairs=("jaccard", "size"),
        min_jaccard=("jaccard", "min"),
        median_jaccard=("jaccard", "median"),
        max_jaccard=("jaccard", "max"),
    )
    grouped["comparison_label"] = grouped["comparison"].map(CONCORDANCE_LABELS)
    return grouped


def lr_status_agreement(pairs: pd.DataFrame, window: int) -> pd.DataFrame:
    """Share of shared calls with the same status, for the union comparisons."""
    rows = pairs[
        (pairs["window"] == window) & pairs["comparison"].isin(CONCORDANCE_UNIONS)
    ][["line", "comparison", "shared", "shared_same_status"]].copy()
    shared = rows["shared"].astype(float)
    rows["same_status_share"] = (
        rows["shared_same_status"].astype(float) / shared.where(shared != 0)
    )
    rows["comparison_label"] = rows["comparison"].map(CONCORDANCE_LABELS)
    return rows.reset_index(drop=True)


def lr_control_counts(control: pd.DataFrame) -> pd.DataFrame:
    """Non-reference calls per call set on the control line(s)."""
    data = control.copy()
    data["set_label"] = data["set"].map(lambda s: CONTROL_SET_LABELS.get(s, s))
    return data


def lr_real_resources(
    ont: pd.DataFrame | None, illumina: pd.DataFrame | None
) -> pd.DataFrame:
    """Real-data jobs with their line: ONT one job per line, Illumina per library.

    Library ids are ``<line>_<n>`` (scoring/concordance.py line_of_library).
    """
    frames = []
    for frame, technology in ((ont, REAL_TECH_ONT), (illumina, REAL_TECH_ILLUMINA)):
        if frame is None:
            continue
        data = frame[["caller", "sample", "wall_seconds", "max_rss_kb"]].copy()
        data["technology"] = technology
        data["line"] = data["sample"].astype("string").str.split("_", n=1).str[0]
        data["wall_hours"] = data["wall_seconds"].astype(float) / 3600
        data["rss_gib"] = data["max_rss_kb"].astype(float) / (1024**2)
        frames.append(data)
    if not frames:
        return pd.DataFrame(
            columns=["technology", "line", "sample", "wall_hours", "rss_gib"]
        )
    return pd.concat(frames, ignore_index=True)
