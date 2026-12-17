"""Display-only summaries derived from authoritative combined report values."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from dashboard.config import commit_tag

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

#: Long-read caller key -> version tag in its technology label, in display
#: order. relocate3-longread ran RelocaTE3 before the L8 ghost-call filters
#: (2dcbaac sim / fad14a5 real); relocate3-longread-l8 reran the same samples
#: with them (1fa4314). Any other long caller is tagged with its raw key.
LONG_CALLER_TAGS = {"relocate3-longread": "pre-L8", "relocate3-longread-l8": "L8"}
#: Long callers whose rows the page can hide (superseded by L8).
PRE_L8_CALLERS = ("relocate3-longread",)
_PLATFORM_NAMES = {"ont-hq": "ONT-HQ", "hifi": "HiFi"}


def _caller_tag(caller: str) -> str:
    return LONG_CALLER_TAGS.get(str(caller), str(caller))


def long_tech_label(platform: str, caller: str) -> str:
    """``Long-read R3 <platform> (<caller tag>)``, e.g. ``... ONT-HQ (L8)``."""
    name = _PLATFORM_NAMES.get(str(platform), str(platform))
    return f"Long-read R3 {name} ({_caller_tag(caller)})"


TECH_ONT_PRE = long_tech_label("ont-hq", "relocate3-longread")
TECH_HIFI_PRE = long_tech_label("hifi", "relocate3-longread")
TECH_ONT_L8 = long_tech_label("ont-hq", "relocate3-longread-l8")
TECH_HIFI_L8 = long_tech_label("hifi", "relocate3-longread-l8")
#: Display order for legends and tables: short, then pre-L8, then L8.
TECH_ORDER = (TECH_SHORT, TECH_ONT_PRE, TECH_HIFI_PRE, TECH_ONT_L8, TECH_HIFI_L8)

#: Short class labels the tab uses (hom / het / somatic).
CLASS_LABELS = {"homozygous": "hom", "heterozygous": "het"}

def real_ont_label(caller: str) -> str:
    """Real-data ONT run label, tagged with the long caller's version."""
    return f"Long-read R3 (ONT, per line, {_caller_tag(caller)})"


REAL_TECH_ONT_PRE = real_ont_label("relocate3-longread")
REAL_TECH_ONT_L8 = real_ont_label("relocate3-longread-l8")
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
#: Per-library comparisons summarised in the Jaccard-range table, in order.
JACCARD_COMPARISONS = ("long_vs_short", "long_vs_r2", "short_vs_r2", "short_vs_short")
CONTROL_SET_LABELS = {"long": "Long-read R3", "short": "Short-read R3", "r2": "RelocaTE2"}


def lr_long_callers(*frames: pd.DataFrame | None) -> list[str]:
    """Long-read caller keys with rows in ``frames``, in display order.

    Known callers (``LONG_CALLER_TAGS``) come first in their order, then any
    other key alphabetically.
    """
    seen: set[str] = set()
    for frame in frames:
        if frame is not None and "caller" in frame.columns:
            seen.update(str(c) for c in frame["caller"].dropna().unique())
    known = [c for c in LONG_CALLER_TAGS if c in seen]
    return known + sorted(seen - set(known))


def lr_drop_callers(
    frame: pd.DataFrame | None, callers: tuple[str, ...] | list[str]
) -> pd.DataFrame | None:
    """``frame`` without the rows of ``callers`` (``None`` passes through)."""
    if frame is None or not callers:
        return frame
    return frame[~frame["caller"].isin(list(callers))].copy()


def _long_platform(frame: pd.DataFrame) -> pd.Series:
    """``platform`` column when present, else the ``<platform>_`` sample prefix."""
    if "platform" in frame.columns:
        platform = frame["platform"].astype("string").fillna("")
    else:
        platform = pd.Series("", index=frame.index, dtype="string")
    prefix = frame["sample"].astype("string").str.split("_", n=1).str[0]
    return platform.where(platform != "", prefix).str.lower()


def short_tech_label(baseline: Path | str | None) -> str:
    """Technology label for the short-read baseline, tagged with its commit.

    The commit comes from the baseline report path
    (``reports/checkpoint-<sha>/...``); without one it reads "baseline".
    """
    tag = commit_tag(baseline)
    return f"Short-read R3 ({tag or 'baseline'})"


def lr_technology_frame(
    short: pd.DataFrame | None,
    long: pd.DataFrame | None,
    short_caller: str,
    short_label: str = TECH_SHORT,
) -> pd.DataFrame:
    """Stack the short-read baseline (one caller only) and long-read rows.

    Adds a ``technology`` column: ``short_label`` for the baseline caller;
    long rows by platform and caller (``Long-read R3 ONT-HQ (pre-L8)``,
    ``... HiFi (L8)``; see ``long_tech_label``), so two long-read callers on
    the same samples stay separate.
    """
    frames = []
    if short is not None:
        rows = short[short["caller"] == short_caller].copy()
        rows["technology"] = short_label
        frames.append(rows)
    if long is not None:
        rows = long.copy()
        platform = _long_platform(rows)
        rows["technology"] = pd.Series(
            [long_tech_label(p, c) for p, c in zip(platform, rows["caller"])],
            index=rows.index,
            dtype="string",
        )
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


def _is_somatic(values: pd.Series) -> pd.Series:
    return values.astype("string").str.contains("somatic", case=False, na=False)


def _fraction_text(value: float) -> str:
    return f"{float(value):g}"


def somatic_label(fractions) -> str:
    """``somatic (CF 0.1/0.2/0.4 pooled)``: the cellular fractions pooled."""
    values = sorted({float(v) for v in fractions if not pd.isna(v)})
    if not values:
        return "somatic"
    return f"somatic (CF {'/'.join(_fraction_text(v) for v in values)} pooled)"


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
    somatic = _is_somatic(data["biological_class"])
    labels = data["biological_class"].astype("string").map(
        lambda value: CLASS_LABELS.get(str(value), str(value))
    )
    labels[somatic] = somatic_label(data.loc[somatic, "cellular_fraction"])
    data["class_label"] = labels
    return _pooled_recall(data, ["technology", "coverage", "class_label"])


def lr_somatic_fraction_recall(correctness: pd.DataFrame) -> pd.DataFrame:
    """Somatic-only recall by technology, coverage and cellular fraction."""
    somatic = correctness[_is_somatic(correctness["biological_class"])].copy()
    somatic["cellular_fraction"] = somatic["cellular_fraction"].astype(float)
    return _pooled_recall(somatic, ["technology", "coverage", "cellular_fraction"])


def lr_te_group_recall(correctness: pd.DataFrame) -> pd.DataFrame:
    """Recall pooled over replicates by technology, coverage and TE group."""
    if "te_group" not in correctness.columns:
        return pd.DataFrame(columns=["technology", "coverage", "te_group", "recall"])
    return _pooled_recall(correctness, ["technology", "coverage", "te_group"])


def _tech_rank(tech: str) -> int:
    """Short-read (any commit tag) first, then ``TECH_ORDER``, then others."""
    if str(tech).startswith("Short-read"):
        return 0
    order = {name: i for i, name in enumerate(TECH_ORDER)}
    return order.get(tech, len(order))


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
    summary["_order"] = summary["technology"].map(_tech_rank)
    return (
        summary.sort_values(["_order", "coverage"])
        .drop(columns="_order")
        .reset_index(drop=True)
    )


def _union_members(pairs: pd.DataFrame) -> pd.Series:
    """Libraries merged into a union set: ``members`` count (``;``-joined).

    ``<NA>`` when the column is absent or empty.
    """
    if "members" not in pairs.columns:
        return pd.Series(pd.NA, index=pairs.index, dtype="Int64")
    members = pairs["members"].astype("string").fillna("").str.strip()
    counts = members.str.count(";") + 1
    return counts.where(members != "").astype("Int64")


def lr_concordance_bars(pairs: pd.DataFrame, window: int) -> pd.DataFrame:
    """Shared / long-only / other-only call counts per line for the union pairs."""
    rows = pairs[
        (pairs["window"] == window) & pairs["comparison"].isin(CONCORDANCE_UNIONS)
    ].copy()
    rows["libraries"] = _union_members(rows)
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
                    "libraries": row["libraries"],
                }
            )
    frame = pd.DataFrame(
        records,
        columns=["line", "comparison", "comparison_label", "category", "calls", "libraries"],
    )
    frame["libraries"] = frame["libraries"].astype("Int64")
    return frame


def lr_union_table(pairs: pd.DataFrame, window: int) -> pd.DataFrame:
    """One row per line x union comparison: libraries, shared, private calls."""
    rows = pairs[
        (pairs["window"] == window) & pairs["comparison"].isin(CONCORDANCE_UNIONS)
    ].copy()
    rows["libraries"] = _union_members(rows)
    rows["comparison_label"] = rows["comparison"].map(CONCORDANCE_LABELS)
    rows["other_label"] = rows["comparison"].map(CONCORDANCE_UNIONS)
    rows = rows.rename(columns={"a_only": "long_only", "b_only": "other_only"})
    columns = ["line", "comparison", "comparison_label", "libraries", "n_a", "n_b",
               "shared", "long_only", "other_only", "other_label", "jaccard"]
    return rows[columns].sort_values(["line", "comparison"]).reset_index(drop=True)


def lr_jaccard_ranges(pairs: pd.DataFrame, window: int) -> pd.DataFrame:
    """Per-library Jaccard spread per line.

    Long vs each short-read library, long vs each RelocaTE2 library, short R3
    vs RelocaTE2 on the same library (the real-data parity check), and
    library vs library (the short-read baseline spread).
    """
    rows = pairs[
        (pairs["window"] == window) & pairs["comparison"].isin(JACCARD_COMPARISONS)
    ].copy()
    rows["jaccard"] = rows["jaccard"].astype(float)
    grouped = rows.groupby(["line", "comparison"], as_index=False, observed=True).agg(
        pairs=("jaccard", "size"),
        min_jaccard=("jaccard", "min"),
        median_jaccard=("jaccard", "median"),
        max_jaccard=("jaccard", "max"),
    )
    grouped["comparison_label"] = grouped["comparison"].map(CONCORDANCE_LABELS)
    order = {name: i for i, name in enumerate(JACCARD_COMPARISONS)}
    grouped["_order"] = grouped["comparison"].map(order)
    return (
        grouped.sort_values(["line", "_order"]).drop(columns="_order").reset_index(drop=True)
    )


def lr_short_vs_r2(pairs: pd.DataFrame, window: int) -> pd.DataFrame:
    """Short-read R3 vs RelocaTE2 on each library: shared and private calls."""
    rows = pairs[
        (pairs["window"] == window) & (pairs["comparison"] == "short_vs_r2")
    ].copy()
    rows["library"] = rows["set_a"].astype("string").str.removeprefix("short:")
    rows["jaccard"] = rows["jaccard"].astype(float)
    columns = ["line", "library", "n_a", "n_b", "shared", "a_only", "b_only", "jaccard"]
    return rows[columns].sort_values(["line", "library"]).reset_index(drop=True)


def lr_status_agreement(pairs: pd.DataFrame, window: int) -> pd.DataFrame:
    """Share of shared calls with the same status, for the union comparisons."""
    rows = pairs[
        (pairs["window"] == window) & pairs["comparison"].isin(CONCORDANCE_UNIONS)
    ].copy()
    rows["libraries"] = _union_members(rows)
    rows = rows[["line", "comparison", "libraries", "shared", "shared_same_status"]]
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
    # The long set is whichever caller [concordance].long_caller named: tag it.
    long = data["set"] == "long"
    data.loc[long, "set_label"] = [
        f"{CONTROL_SET_LABELS['long']} ({_caller_tag(c)})" for c in data.loc[long, "caller"]
    ]
    return data


def lr_lines_without_concordance(
    pairs: pd.DataFrame | None, expected_lines: tuple[str, ...] | list[str]
) -> list[str]:
    """Configured real lines (in their order) with no row in ``pairs``.

    A line is missing until its long and short runs are published and
    aggregation has re-run concordance (e.g. a line not run yet).
    """
    seen = set() if pairs is None else set(pairs["line"].astype(str))
    return [line for line in expected_lines if line not in seen]


def lr_real_resources(
    ont: pd.DataFrame | None, illumina: pd.DataFrame | None
) -> pd.DataFrame:
    """Real-data jobs with their line: ONT one job per line, Illumina per library.

    Library ids are ``<line>_<n>`` (scoring/concordance.py line_of_library).
    ONT jobs are labelled per long caller (pre-L8 / L8, ``real_ont_label``).
    """
    frames = []
    for frame, technology in ((ont, None), (illumina, REAL_TECH_ILLUMINA)):
        if frame is None:
            continue
        data = frame[["caller", "sample", "wall_seconds", "max_rss_kb"]].copy()
        data["technology"] = (
            data["caller"].map(real_ont_label) if technology is None else technology
        )
        data["line"] = data["sample"].astype("string").str.split("_", n=1).str[0]
        data["wall_hours"] = data["wall_seconds"].astype(float) / 3600
        data["rss_gib"] = data["max_rss_kb"].astype(float) / (1024**2)
        frames.append(data)
    if not frames:
        return pd.DataFrame(
            columns=["technology", "line", "sample", "wall_hours", "rss_gib"]
        )
    return pd.concat(frames, ignore_index=True)
