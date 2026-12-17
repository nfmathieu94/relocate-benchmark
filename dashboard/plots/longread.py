"""Figures for the Long vs short reads page.

Technologies keep one fixed colour across every figure so a reader can
follow short-read, ONT-HQ and HiFi from plot to plot; the pre-L8 long-read
caller takes the light shade of its platform's colour, L8 the full shade. Axis naming matches
the rest of the dashboard (``Coverage (x)``, ``Detection recall``).
"""
from __future__ import annotations

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from dashboard.data.transforms import (
    REAL_TECH_ILLUMINA,
    REAL_TECH_ONT_L8,
    REAL_TECH_ONT_PRE,
    TECH_HIFI_L8,
    TECH_HIFI_PRE,
    TECH_ONT_L8,
    TECH_ONT_PRE,
    TECH_ORDER,
    TECH_SHORT,
)

from .accuracy import _use_shared_x_title

TECH_COLORS = {
    TECH_SHORT: "#4C78A8",
    TECH_ONT_PRE: "#FF9DA6",
    TECH_HIFI_PRE: "#88D27A",
    TECH_ONT_L8: "#E45756",
    TECH_HIFI_L8: "#54A24B",
    REAL_TECH_ILLUMINA: "#4C78A8",
    REAL_TECH_ONT_PRE: "#FF9DA6",
    REAL_TECH_ONT_L8: "#E45756",
}
CATEGORY_COLORS = {
    "Shared": "#72B7B2",
    "Long-read only": "#E45756",
    "Short-read only": "#4C78A8",
    "RelocaTE2 only": "#B279A2",
}
_FRACTION_METRICS = {"recall", "precision", "same_status_share"}
_SHORT_PREFIX = "Short-read R3"


def _technologies(data: pd.DataFrame) -> list[str]:
    """Short-read first (whatever its commit tag), then pre-L8, L8, others."""
    present = list(dict.fromkeys(data["technology"].dropna().tolist()))
    short = [tech for tech in present if str(tech).startswith(_SHORT_PREFIX)]
    ordered = short + [tech for tech in TECH_ORDER if tech in present and tech not in short]
    return ordered + [tech for tech in present if tech not in ordered]


def _color(tech: str) -> str | None:
    if tech in TECH_COLORS:
        return TECH_COLORS[tech]
    if str(tech).startswith(_SHORT_PREFIX):
        return TECH_COLORS[TECH_SHORT]
    return None


def _color_map(data: pd.DataFrame) -> dict[str, str]:
    return {
        tech: color
        for tech in data["technology"].dropna().unique()
        if (color := _color(tech)) is not None
    }


def _class_order(labels) -> list[str]:
    """hom, het, then the (pooled) somatic label, then anything else."""
    rank = {"hom": 0, "het": 1}
    return sorted(
        dict.fromkeys(labels),
        key=lambda label: (rank.get(label, 2 if str(label).startswith("somatic") else 3), label),
    )


def coverage_points_figure(data: pd.DataFrame, metric: str, y_label: str) -> go.Figure:
    """Replicates as points, the per-coverage mean as a line, per technology."""
    fig = go.Figure()
    for tech in _technologies(data):
        rows = data[data["technology"] == tech].sort_values("coverage")
        color = _color(tech)
        mean = rows.groupby("coverage", as_index=False, observed=True)[metric].mean()
        fig.add_trace(
            go.Scatter(
                x=mean["coverage"],
                y=mean[metric],
                mode="lines",
                name=tech,
                legendgroup=tech,
                line={"color": color},
                hovertemplate=f"{tech}<br>%{{x}}x mean: %{{y:.3f}}<extra></extra>",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=rows["coverage"],
                y=rows[metric],
                mode="markers",
                name=f"{tech} (replicates)",
                legendgroup=tech,
                showlegend=False,
                marker={"color": color, "size": 8, "opacity": 0.7},
                text=rows["sample"],
                hovertemplate="%{text}: %{y:.3f}<extra></extra>",
            )
        )
    coverages = sorted(data["coverage"].dropna().unique().tolist())
    fig.update_xaxes(title_text="Coverage (x)", tickmode="array", tickvals=coverages)
    fig.update_yaxes(title_text=y_label, rangemode="tozero")
    if metric in _FRACTION_METRICS:
        fig.update_yaxes(range=[0, 1.02], tickformat=".0%")
    fig.update_layout(legend_title_text="Technology")
    return fig


def class_recall_figure(data: pd.DataFrame) -> go.Figure:
    """Recall by hom / het / somatic per technology, one facet per coverage."""
    fig = px.bar(
        data,
        x="class_label",
        y="recall",
        color="technology",
        barmode="group",
        facet_col="coverage",
        category_orders={
            "class_label": _class_order(data["class_label"]),
            "technology": _technologies(data),
        },
        color_discrete_map=_color_map(data),
        labels={
            "class_label": "Insertion class",
            "recall": "Detection recall",
            "technology": "Technology",
            "coverage": "Coverage (x)",
        },
    )
    fig.update_yaxes(range=[0, 1.02], tickformat=".0%")
    _use_shared_x_title(fig, "Insertion class")
    return fig


def somatic_fraction_figure(data: pd.DataFrame) -> go.Figure:
    """Somatic recall against cellular fraction per technology, one facet per coverage."""
    fig = px.line(
        data.sort_values("cellular_fraction"),
        x="cellular_fraction",
        y="recall",
        color="technology",
        markers=True,
        facet_col="coverage",
        category_orders={"technology": _technologies(data)},
        color_discrete_map=_color_map(data),
        labels={
            "cellular_fraction": "Cellular fraction",
            "recall": "Detection recall",
            "technology": "Technology",
            "coverage": "Coverage (x)",
        },
    )
    fig.update_yaxes(range=[0, 1.02], tickformat=".0%")
    fig.update_xaxes(
        tickmode="array",
        tickvals=sorted(data["cellular_fraction"].dropna().unique().tolist()),
    )
    _use_shared_x_title(fig, "Cellular fraction")
    return fig


def te_group_recall_figure(data: pd.DataFrame) -> go.Figure:
    """Recall by curated TE group per technology at one coverage."""
    fig = px.bar(
        data,
        x="te_group",
        y="recall",
        color="technology",
        barmode="group",
        category_orders={"technology": _technologies(data)},
        color_discrete_map=_color_map(data),
        labels={
            "te_group": "TE group",
            "recall": "Detection recall",
            "technology": "Technology",
        },
    )
    fig.update_yaxes(range=[0, 1.02], tickformat=".0%")
    return fig


def concordance_figure(data: pd.DataFrame) -> go.Figure:
    """Shared and private calls per line, one facet per union comparison."""
    fig = px.bar(
        data,
        x="line",
        y="calls",
        color="category",
        barmode="group",
        facet_col="comparison_label",
        color_discrete_map=CATEGORY_COLORS,
        category_orders={"category": list(CATEGORY_COLORS)},
        hover_data=["libraries"],
        labels={
            "line": "Line",
            "calls": "Non-reference calls",
            "category": "Calls",
            "comparison_label": "Comparison",
            "libraries": "Libraries in union",
        },
    )
    _use_shared_x_title(fig, "Line")
    return fig


def status_agreement_figure(data: pd.DataFrame) -> go.Figure:
    """Share of shared calls whose genotype status agrees, per line."""
    fig = px.bar(
        data,
        x="line",
        y="same_status_share",
        color="comparison_label",
        barmode="group",
        hover_data=["libraries", "shared"],
        labels={
            "line": "Line",
            "same_status_share": "Shared calls with the same status",
            "comparison_label": "Comparison",
            "libraries": "Libraries in union",
            "shared": "Shared calls",
        },
    )
    fig.update_yaxes(range=[0, 1.02], tickformat=".0%")
    return fig


def control_figure(data: pd.DataFrame) -> go.Figure:
    """Non-reference calls per call set on the reference (control) line."""
    fig = px.bar(
        data,
        x="sample",
        y="nonref_calls",
        color="set_label",
        facet_col="line" if data["line"].nunique() > 1 else None,
        labels={
            "sample": "Run (line or library)",
            "nonref_calls": "Non-reference calls",
            "set_label": "Call set",
            "line": "Line",
        },
    )
    return fig


def real_resource_figure(data: pd.DataFrame, metric: str, y_label: str) -> go.Figure:
    """One point per job, grouped by line: ONT per line vs Illumina per library."""
    fig = px.strip(
        data,
        x="line",
        y=metric,
        color="technology",
        stripmode="group",
        hover_data=["sample"],
        color_discrete_map=TECH_COLORS,
        category_orders={
            "technology": [
                tech
                for tech in (REAL_TECH_ILLUMINA, REAL_TECH_ONT_PRE, REAL_TECH_ONT_L8)
                if tech in set(data["technology"])
            ]
            + sorted(
                set(data["technology"])
                - {REAL_TECH_ILLUMINA, REAL_TECH_ONT_PRE, REAL_TECH_ONT_L8}
            )
        },
        labels={"line": "Line", metric: y_label, "technology": "Run"},
    )
    fig.update_traces(marker={"size": 10})
    fig.update_yaxes(rangemode="tozero")
    return fig
