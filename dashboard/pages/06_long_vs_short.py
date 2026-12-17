"""Long-read RelocaTE3 against short-read RelocaTE3.

Two sections. Simulated riceTElib: the same 500-insertion truth scored for
short reads (frozen checkpoint 213a0df) and long reads (ONT-HQ, HiFi), so
recall and precision are comparable. Real rice lines: no truth, so only
agreement between call sets, the reference-line control and resources.

Reads the long-read profile (``config/benchmark.longread.toml``, override
with ``RELOCATE_LONGREAD_CONFIG``): ``[run].report_root`` for the long-read
reports and ``[dashboard]`` for the short-read baseline. Every table is
optional; a missing one shows an info message, never an error.
"""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import streamlit as st

# Streamlit executes multipage scripts with dashboard/pages as the import
# context. Add the repository root so the dashboard package remains importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from dashboard.components.messages import show_empty
from dashboard.config import LongReadLocations, commit_tag
from dashboard.data.loaders import LongReadBundle
from dashboard.data.transforms import (
    PRE_L8_CALLERS,
    lr_class_recall,
    lr_concordance_bars,
    lr_control_counts,
    lr_drop_callers,
    lr_jaccard_ranges,
    lr_lines_without_concordance,
    lr_long_callers,
    lr_real_resources,
    lr_sample_precision,
    lr_sample_recall,
    lr_sample_resources,
    lr_short_vs_r2,
    lr_sim_summary,
    lr_somatic_fraction_recall,
    lr_status_agreement,
    lr_te_group_recall,
    lr_technology_frame,
    lr_union_table,
    short_tech_label,
)
from dashboard.plots.longread import (
    class_recall_figure,
    concordance_figure,
    control_figure,
    coverage_points_figure,
    real_resource_figure,
    somatic_fraction_figure,
    status_agreement_figure,
    te_group_recall_figure,
)
from dashboard.runtime import configure_page, load_longread

SIM_TITLE = "Simulated riceTElib (same 500-insertion truth)"
REAL_TITLE = "Real rice lines (no truth)"
MEMORY_CAPTION = (
    "Short-read R3 numbers come from checkpoint 213a0df, before the trim-step "
    "memory fix (2026-10-29), which cut short-read peak memory at 30x multi-TE "
    "from ~20 GB to ~3.4 GB with identical calls."
)
NO_SIM_LONG = (
    "Long-read simulated reports not found yet: run the long-read profile "
    "(`config/benchmark.longread.toml`, dataset `ricetelib_lr`) and aggregate."
)
NO_SIM_SHORT = (
    "Short-read riceTElib baseline not found: check `[dashboard].short_baseline` "
    "in the long-read profile."
)
NO_CONCORDANCE = (
    "Real-line concordance tables not found yet: run `real_ont` and "
    "`real_illumina` with the long-read profile and aggregate."
)
NO_REAL_RESOURCES = (
    "Real-data resource tables not found yet: run `real_ont` and "
    "`real_illumina` with the long-read profile and aggregate."
)

GLOSSARY = """
- **Technology.** *Short-read R3 (213a0df)* is RelocaTE3 with BLAT + bwa aln
  (R2-parity settings) on the short-read riceTElib panel, frozen at checkpoint
  213a0df. *Long-read R3 ONT-HQ / HiFi* is RelocaTE3 `run-all --read-type
  <platform>` on reads simulated from the same genomes, so all are scored
  against the same 500 truth insertions with the same scoring settings.
- **pre-L8 / L8.** Two long-read RelocaTE3 versions ran on the same samples.
  *pre-L8* (caller `relocate3-longread`: 2dcbaac simulated, fad14a5 real) is
  the original run; *L8* (caller `relocate3-longread-l8`, 1fa4314) adds the
  lr-call filters that drop "ghost" calls (reads of a true insertion
  re-counted at paralogous copies). pre-L8 rows use the light shade of each
  colour; the sidebar can hide them. Real-line concordance and the control
  use only `[concordance].long_caller` (L8); the pre-L8 concordance is kept in
  `docs/2026-12-13-longread-benchmark.md`.
- **Somatic class.** The simulated somatic insertions come at several
  cellular fractions (CF 0.1, 0.2 and 0.4, i.e. expected VAF 0.05-0.2). The
  class bar pools them (its label lists the fractions pooled); the
  cellular-fraction chart below it splits them.
- **Recall** is matched truth insertions / truth insertions, summed over the
  class rows of a sample. **Precision** comes from `precision.tsv` only.
- **Status.** A long-read call whose status is `other` (neither homozygous,
  heterozygous nor somatic) still counts as a detection; it simply never
  matches the truth status, so it lowers status agreement, not recall.
- **Why real data has no recall or precision.** The real lines have no list
  of true insertions, so the page only measures how much call sets agree.
- **Concordance window.** Two calls are the same insertion when they are on
  the same chromosome and TE family and their positions are at most 10 bp
  (strict) or 100 bp (lenient) apart, matched one-to-one, nearest first.
- **Union.** A line has one ONT run but several Illumina libraries. The
  union merges the libraries' calls (same matching rule) into one set per
  line, so *long vs short (all libraries)* compares like with like.
- **Jaccard** = shared / (long + short - shared): 1 means identical sets.
  Library-vs-library Jaccard shows how much short-read runs of the same line
  already disagree, the baseline against which long-vs-short is read.
  Short-read R3 vs RelocaTE2 on the same library is the real-data parity
  check: the same reads through both short-read callers.
- **Control line.** NB (Nipponbare) is the reference genome's own line, so
  every non-reference call on it is suspect.
"""


def _simulated(bundle: LongReadBundle) -> None:
    st.subheader(SIM_TITLE)
    if bundle.sim_correctness is None:
        show_empty(NO_SIM_LONG)
    caller = bundle.short_baseline_caller
    if bundle.short_correctness is None:
        show_empty(NO_SIM_SHORT)
    elif not (bundle.short_correctness["caller"] == caller).any():
        show_empty(
            f"The short-read baseline `{bundle.short_baseline}` has no rows for "
            f"caller `{caller}`: check `[dashboard].short_baseline_caller` in the "
            "long-read profile."
        )
    label = short_tech_label(bundle.short_baseline)
    correctness = lr_technology_frame(
        bundle.short_correctness, bundle.sim_correctness, caller, label
    )
    precision = lr_technology_frame(
        bundle.short_precision, bundle.sim_precision, caller, label
    )
    resources = lr_technology_frame(
        bundle.short_resources, bundle.sim_resources, caller, label
    )

    recall = lr_sample_recall(correctness) if not correctness.empty else None
    prec = lr_sample_precision(precision) if not precision.empty else None
    res = lr_sample_resources(resources) if not resources.empty else None

    if recall is None and prec is None:
        show_empty("No simulated accuracy tables to compare yet.")
    else:
        st.caption("Points are replicates; the line is the mean per coverage.")
        left, right = st.columns(2)
        if recall is not None:
            left.plotly_chart(
                coverage_points_figure(recall, "recall", "Detection recall"),
                width="stretch",
            )
        if prec is not None:
            right.plotly_chart(
                coverage_points_figure(prec, "precision", "Precision"),
                width="stretch",
            )

    if recall is not None:
        st.markdown("**Recall by insertion class** (pooled over replicates)")
        st.plotly_chart(class_recall_figure(lr_class_recall(correctness)), width="stretch")

        somatic = lr_somatic_fraction_recall(correctness)
        if not somatic.empty:
            st.markdown("**Somatic recall by cellular fraction** (pooled over replicates)")
            st.plotly_chart(somatic_fraction_figure(somatic), width="stretch")

        groups = lr_te_group_recall(correctness)
        if not groups.empty:
            coverages = sorted(groups["coverage"].dropna().unique().tolist())
            default = coverages.index(30) if 30 in coverages else len(coverages) - 1
            coverage = st.selectbox(
                "Coverage for the TE-group view",
                coverages,
                index=default,
                format_func=lambda value: f"{value}x",
                key="lr_te_group_coverage",
            )
            st.markdown(f"**Recall by TE group at {coverage}x**")
            st.plotly_chart(
                te_group_recall_figure(groups[groups["coverage"] == coverage]),
                width="stretch",
            )

    if res is not None:
        st.markdown("**Run time and peak memory**")
        left, right = st.columns(2)
        left.plotly_chart(
            coverage_points_figure(res, "wall_hours", "Wall time (h)"), width="stretch"
        )
        right.plotly_chart(
            coverage_points_figure(res, "rss_gib", "Peak RSS (GiB)"), width="stretch"
        )
        # The caption is a fact about checkpoint 213a0df; another baseline
        # commit gets no memory-fix claim.
        if commit_tag(bundle.short_baseline) == "213a0df":
            st.caption(MEMORY_CAPTION)

    summary = lr_sim_summary(recall, prec, res)
    if not summary.empty:
        st.markdown("**Summary** (means over replicates)")
        st.dataframe(
            summary.rename(
                columns={
                    "technology": "Technology",
                    "coverage": "Coverage (x)",
                    "mean_recall": "Mean recall",
                    "mean_precision": "Mean precision",
                    "mean_wall_hours": "Mean wall (h)",
                    "mean_rss_gib": "Mean peak RSS (GiB)",
                }
            ),
            hide_index=True,
            width="stretch",
            column_config={
                "Mean recall": st.column_config.NumberColumn(format="%.3f"),
                "Mean precision": st.column_config.NumberColumn(format="%.3f"),
                "Mean wall (h)": st.column_config.NumberColumn(format="%.2f"),
                "Mean peak RSS (GiB)": st.column_config.NumberColumn(format="%.2f"),
            },
        )


def _commit_caption(locations: LongReadLocations) -> str:
    """Which RelocaTE3 commit each real-data caller ran, from its checkout name."""
    commits = sorted(set(locations.caller_commits.values()))
    if len(commits) == 1:
        return f"; both run RelocaTE3 at {commits[0]}."
    if commits:
        pairs = ", ".join(f"{c} at {s}" for c, s in sorted(locations.caller_commits.items()))
        return f"; RelocaTE3 commits: {pairs}."
    return "."


def _real(bundle: LongReadBundle, locations: LongReadLocations) -> None:
    st.divider()
    st.subheader(REAL_TITLE)
    pairs = bundle.pairs
    if pairs is None:
        show_empty(NO_CONCORDANCE)
    else:
        missing = lr_lines_without_concordance(pairs, locations.real_lines)
        if missing:
            st.caption(
                "No concordance rows yet for: " + ", ".join(missing)
                + " (not run or not aggregated yet)."
            )
        windows = sorted(pairs["window"].dropna().unique().tolist())
        window = st.radio(
            "Concordance window (bp)",
            windows,
            horizontal=True,
            format_func=lambda value: f"{value} bp",
            key="lr_window",
        )
        bars = lr_concordance_bars(pairs, window)
        st.markdown("**Shared and private calls per line**")
        if bars.empty:
            show_empty("No union comparisons at this window.")
        else:
            st.plotly_chart(concordance_figure(bars), width="stretch")
            union = lr_union_table(pairs, window)
            st.dataframe(
                union[
                    ["line", "comparison_label", "libraries", "shared", "long_only",
                     "other_only", "other_label", "jaccard"]
                ].rename(
                    columns={
                        "line": "Line",
                        "comparison_label": "Comparison",
                        "libraries": "Libraries in union",
                        "shared": "Shared",
                        "long_only": "Long-read only",
                        "other_only": "Other only",
                        "other_label": "Other set",
                        "jaccard": "Jaccard",
                    }
                ),
                hide_index=True,
                width="stretch",
                column_config={"Jaccard": st.column_config.NumberColumn(format="%.3f")},
            )

        ranges = lr_jaccard_ranges(pairs, window)
        st.markdown("**Per-library Jaccard per line** (spread across libraries)")
        if ranges.empty:
            show_empty("No per-library comparisons at this window.")
        else:
            st.dataframe(
                ranges[
                    ["line", "comparison_label", "pairs", "min_jaccard",
                     "median_jaccard", "max_jaccard"]
                ].rename(
                    columns={
                        "line": "Line",
                        "comparison_label": "Comparison",
                        "pairs": "Pairs",
                        "min_jaccard": "Min Jaccard",
                        "median_jaccard": "Median Jaccard",
                        "max_jaccard": "Max Jaccard",
                    }
                ),
                hide_index=True,
                width="stretch",
                column_config={
                    name: st.column_config.NumberColumn(format="%.3f")
                    for name in ("Min Jaccard", "Median Jaccard", "Max Jaccard")
                },
            )

        parity = lr_short_vs_r2(pairs, window)
        st.markdown("**Short-read R3 vs RelocaTE2, per library** (real-data parity check)")
        if parity.empty:
            show_empty("No short-read R3 vs RelocaTE2 comparisons at this window.")
        else:
            st.dataframe(
                parity.rename(
                    columns={
                        "line": "Line",
                        "library": "Library",
                        "n_a": "Short-read R3 calls",
                        "n_b": "RelocaTE2 calls",
                        "shared": "Shared",
                        "a_only": "Short-read R3 only",
                        "b_only": "RelocaTE2 only",
                        "jaccard": "Jaccard",
                    }
                ),
                hide_index=True,
                width="stretch",
                column_config={"Jaccard": st.column_config.NumberColumn(format="%.3f")},
            )

        agreement = lr_status_agreement(pairs, window)
        st.markdown("**Status agreement on shared calls**")
        if agreement.empty:
            show_empty("No union comparisons at this window.")
        else:
            st.plotly_chart(status_agreement_figure(agreement), width="stretch")
            st.dataframe(
                agreement[
                    ["line", "comparison_label", "libraries", "shared",
                     "shared_same_status", "same_status_share"]
                ].rename(
                    columns={
                        "line": "Line",
                        "comparison_label": "Comparison",
                        "libraries": "Libraries in union",
                        "shared": "Shared calls",
                        "shared_same_status": "Same status",
                        "same_status_share": "Same-status share",
                    }
                ),
                hide_index=True,
                width="stretch",
                column_config={
                    "Same-status share": st.column_config.NumberColumn(format="percent")
                },
            )

    st.markdown("**Reference-line control (NB)**")
    if bundle.control is None:
        show_empty(
            "Control table (`concordance/control.tsv`) not found yet: it is "
            "written with the concordance tables by aggregation."
        )
    else:
        st.caption("Non-reference calls on the reference line itself; fewer is better.")
        st.plotly_chart(control_figure(lr_control_counts(bundle.control)), width="stretch")

    st.markdown("**Run time and peak memory per job**")
    real = lr_real_resources(bundle.ont_resources, bundle.illumina_resources)
    if real.empty:
        show_empty(NO_REAL_RESOURCES)
    else:
        st.caption(
            "One ONT job per line against one Illumina job per library"
            + _commit_caption(locations)
        )
        left, right = st.columns(2)
        left.plotly_chart(
            real_resource_figure(real, "wall_hours", "Wall time (h)"), width="stretch"
        )
        right.plotly_chart(
            real_resource_figure(real, "rss_gib", "Peak RSS (GiB)"), width="stretch"
        )


def _pre_l8_toggle(bundle: LongReadBundle) -> LongReadBundle:
    """Sidebar checkbox (default on) to show the superseded pre-L8 rows.

    Offered only when the pre-L8 caller and at least one other long caller
    have rows; otherwise the bundle is shown as is.
    """
    long_frames = (
        bundle.sim_correctness, bundle.sim_precision, bundle.sim_resources,
        bundle.ont_resources,
    )
    callers = lr_long_callers(*long_frames)
    pre = [c for c in callers if c in PRE_L8_CALLERS]
    if not pre or len(callers) == len(pre):
        return bundle
    show = st.sidebar.checkbox(
        "Show pre-L8 long-read rows",
        value=True,
        key="lr_show_pre_l8",
        help="Long-read RelocaTE3 before the L8 ghost-call filters "
        "(light shades). Untick to compare only short-read and L8.",
    )
    if show:
        return bundle
    return replace(
        bundle,
        sim_correctness=lr_drop_callers(bundle.sim_correctness, pre),
        sim_precision=lr_drop_callers(bundle.sim_precision, pre),
        sim_resources=lr_drop_callers(bundle.sim_resources, pre),
        ont_resources=lr_drop_callers(bundle.ont_resources, pre),
    )


def main() -> None:
    configure_page("Long vs short reads")
    config_path, locations, bundle = load_longread()

    st.title("Long vs short reads")
    st.caption(
        "RelocaTE3 on long reads against RelocaTE3 on short reads: accuracy, "
        "run time and peak memory on simulated riceTElib, and agreement on real "
        "rice lines."
    )
    with st.expander("How to read this page"):
        st.markdown(GLOSSARY)

    if locations is None or bundle is None:
        show_empty(
            f"Long-read profile not found at `{config_path}`. Set "
            "`RELOCATE_LONGREAD_CONFIG` to the long-read benchmark profile."
        )
        return
    st.sidebar.caption(f"Long-read profile: `{config_path}`")
    st.sidebar.caption(f"Long-read reports: `{locations.report_root}`")
    bundle = _pre_l8_toggle(bundle)

    _simulated(bundle)
    _real(bundle, locations)


if __name__ == "__main__":
    main()
