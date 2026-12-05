"""Shared loaders, labels, colours and helpers for the Streamlit pages."""

from pathlib import Path

import plotly.graph_objects as go
import polars as pl
import streamlit as st

from src.benchmarks import clean_benchmark_filter

BENCHMARKS_PATH = Path("data/processed/school_benchmarks.csv")
QA_SUMMARY_PATH = Path("data/processed/qa_summary.csv")
ALL_LONDON = "All London"

# Colourblind-checked palette (dataviz validator, light surface).
BLUE = "#2b6cb0"  # electricity, main accent
AMBER = "#d97706"  # heating (mostly gas)
TEAL = "#2a9d8f"
CORAL = "#e76f51"
MUTED = "#cbd5e1"  # de-emphasised marks
SLATE = "#64748b"  # neutral source nodes
PHASE_COLORS: dict[str, str] = {
    "Primary": BLUE,
    "Secondary": TEAL,
    "All-through": CORAL,
}
MAIN_PHASES: tuple[str, ...] = ("Primary", "Secondary", "All-through")

TIER_LABELS: dict[str, str] = {
    "tier_1_uprn": "Matched by building ID (UPRN)",
    "tier_2_postcode": "Matched by postcode (1 school there)",
    "tier_1_and_2": "Matched by both (multi-building)",
    "tier_3_name_token": "Matched by school name (shared postcode)",
    "quarantined_shared_site": "Held back (shared site, unclear)",
    "unmatched": "No certificate found",
}

QA_FLAG_LABELS: tuple[tuple[str, str], ...] = (
    ("qa_multi_block_summed", "More than 1 building added up"),
    ("qa_expired_cert", "Old / out-of-date certificate"),
    ("qa_missing_or_implausible_area", "Odd floor area or missing pupils"),
    ("qa_other_benchmark_blocks", "Extra non-school certs on site"),
    ("qa_all_electric", "All-electric (zero gas/heating fuel)"),
    ("qa_uprn_postcode_mismatch", "Building ID points elsewhere"),
    ("qa_zero_or_missing_fuel", "Zero or missing meter reading"),
    ("qa_or_zero_fake_band_a", "Blank energy listed as rating A"),
)


@st.cache_data
def load_benchmarks() -> pl.DataFrame:
    """Load public-safe school-level benchmarks CSV."""
    return pl.read_csv(BENCHMARKS_PATH)


@st.cache_data
def load_qa_meta() -> dict[str, str]:
    """Load key/value rows from qa_summary.csv as 'section.metric' -> value."""
    qa_df = pl.read_csv(QA_SUMMARY_PATH)
    return {
        f"{r['section']}.{r['metric']}": str(r["value"])
        for r in qa_df.iter_rows(named=True)
    }


def clean_schools(df: pl.DataFrame) -> pl.DataFrame:
    """Matched schools with a valid area and positive energy."""
    return df.filter(clean_benchmark_filter())


def median(df: pl.DataFrame, col: str) -> float | None:
    """Median of a column as a float, or None when empty."""
    if df.height == 0:
        return None
    val = df[col].median()
    return float(val) if isinstance(val, int | float) else None


def fmt(value: float | None, spec: str = ",.0f", suffix: str = "") -> str:
    """Format a number, or 'n/a' when missing."""
    if value is None:
        return "n/a"
    return f"{value:{spec}}{suffix}"


def phase_medians(df: pl.DataFrame, col: str) -> dict[str, float | None]:
    """Median of `col` for clean mainstream schools, by phase."""
    clean_main = clean_schools(df).filter(pl.col("school_category") == "Mainstream")
    return {
        ph: median(clean_main.filter(pl.col("phase") == ph), col) for ph in MAIN_PHASES
    }


def style_fig(fig: go.Figure, height: int = 380) -> go.Figure:
    """Apply a clean, consistent look to a Plotly figure."""
    fig.update_layout(
        height=height,
        template="plotly_white",
        margin={"l": 10, "r": 30, "t": 40, "b": 40},
        font={"size": 13},
        title_font={"size": 15},
        hoverlabel={"bgcolor": "white"},
        legend={"orientation": "h", "y": 1.08, "x": 0.0, "title": None},
    )
    fig.update_xaxes(gridcolor="#eef2f6", zeroline=False)
    fig.update_yaxes(gridcolor="#eef2f6", zeroline=False)
    return fig


def footer() -> None:
    """Sources and licensing note shown at the bottom of every page."""
    st.divider()
    st.caption(
        "Sources: GOV.UK Display Energy Certificates and the DfE GIAS schools "
        "register (Open Government Licence v3.0). Only school-level figures are "
        "shown. No addresses, postcodes or UPRNs are loaded or displayed."
    )
