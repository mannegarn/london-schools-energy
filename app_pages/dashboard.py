"""Dashboard page: borough comparison, phase comparison and school lookup."""

import plotly.graph_objects as go
import polars as pl
import streamlit as st

from app_pages.shared import (
    AMBER,
    BLUE,
    MAIN_PHASES,
    PHASE_COLORS,
    QA_FLAG_LABELS,
    TIER_LABELS,
    clean_schools,
    fmt,
    footer,
    load_benchmarks,
    median,
    style_fig,
)

TABLE_COLUMNS: dict[str, str] = {
    "establishment_name": "School",
    "borough_name": "Borough",
    "phase": "Phase",
    "school_category": "Category",
    "pupils": "Pupils",
    "match_tier": "How matched",
    "n_dec_blocks": "Buildings",
    "total_floor_area_m2": "Area (m2)",
    "kwh_per_m2": "kWh / m2",
    "kwh_per_pupil": "kWh / pupil",
    "co2_kg_per_m2": "kg CO2 / m2",
    "thermal_share_pct": "Heating %",
    "largest_block_rating_band": "Rating",
    "urn": "URN",
}

ALL_TYPES = "All schools"
SMALL_BOROUGH_N = 10  # below this, a borough "median" is only a few schools

st.title("Dashboard")
st.caption(
    "All 33 London boroughs. Typical values are medians across clean, matched "
    "schools (valid floor area and real meter readings)."
)

school_type = st.segmented_control(
    "School type",
    [ALL_TYPES, "Primary", "Secondary"],
    default=ALL_TYPES,
    required=True,
    key="school_type",
    help=(
        "Filters everything on this page. Primary and Secondary mean mainstream "
        "schools. All schools also includes special, nursery, all-through, "
        "alternative provision and sixth-form schools."
    ),
)

df = load_benchmarks()
if school_type != ALL_TYPES:
    df = df.filter(
        (pl.col("phase") == school_type) & (pl.col("school_category") == "Mainstream")
    )
clean = clean_schools(df)
type_label = "schools" if school_type == ALL_TYPES else f"{school_type.lower()} schools"

# --- KPI row -----------------------------------------------------------------
matched_n = df.filter(pl.col("n_dec_blocks") > 0).height
match_pct = matched_n / df.height * 100.0 if df.height else 0.0

k1, k2, k3, k4 = st.columns(4)
k1.metric(
    "State " + type_label,
    f"{df.height:,}",
    f"{match_pct:.0f}% found in energy data",
    delta_color="off",
    delta_arrow="off",
    border=True,
)
k2.metric(
    "Typical kWh per m2",
    fmt(median(clean, "kwh_per_m2")),
    border=True,
    help="Median yearly gas + electricity divided by floor area.",
)
k3.metric(
    "Typical kWh per pupil",
    fmt(median(clean, "kwh_per_pupil")),
    border=True,
    help="Median yearly gas + electricity divided by pupil numbers.",
)
k4.metric(
    "Share on heating",
    fmt(median(clean, "thermal_share_pct"), ".0f", "%"),
    "mostly gas",
    delta_color="off",
    delta_arrow="off",
    border=True,
)

# --- Borough comparison ------------------------------------------------------
st.subheader("How do boroughs compare?")
st.write(
    f"Typical energy use per m2 for {type_label} in each borough, split into "
    "heating and electricity. Numbers in brackets are how many schools with "
    "clean data each bar is based on. Hover a bar for details."
)

by_borough = (
    clean.group_by("borough_name")
    .agg(
        pl.col("thermal_kwh_per_m2").median().round(1).alias("heat"),
        pl.col("electrical_kwh_per_m2").median().round(1).alias("elec"),
        pl.len().alias("n"),
    )
    .with_columns((pl.col("heat") + pl.col("elec")).alias("total"))
    .sort("total")
)
names = [f"{name} ({n})" for name, n in by_borough.select("borough_name", "n").rows()]
small = [
    f"{name} ({n})"
    for name, n in by_borough.sort("n").select("borough_name", "n").rows()
    if n < SMALL_BOROUGH_N
]
hover = [
    f"{n}<br>Heating {h:.0f} + electricity {e:.0f} kWh/m2<br>{c} clean schools"
    for n, h, e, c in by_borough.select("borough_name", "heat", "elec", "n").rows()
]

fig_b = go.Figure(
    [
        go.Bar(
            name="Heating (mostly gas)",
            x=by_borough["heat"].to_list(),
            y=names,
            orientation="h",
            marker_color=AMBER,
            hovertext=hover,
            hoverinfo="text",
        ),
        go.Bar(
            name="Electricity",
            x=by_borough["elec"].to_list(),
            y=names,
            orientation="h",
            marker_color=BLUE,
            hovertext=hover,
            hoverinfo="text",
        ),
    ]
)
fig_b.update_layout(barmode="stack", bargap=0.25, xaxis_title="kWh per m2 per year")
style_fig(fig_b, height=24 * len(names) + 120)
fig_b.update_layout(legend={"traceorder": "normal"})
st.plotly_chart(fig_b, width="stretch")
if small:
    st.caption(
        f"Fewer than {SMALL_BOROUGH_N} schools: {', '.join(small)}. "
        "These bars are only a few schools, not a reliable borough average."
    )


# --- Phase comparison --------------------------------------------------------
def _phase_comparison() -> None:
    metric_choice = st.segmented_control(
        "Measure",
        ["Per m2", "Per pupil"],
        default="Per m2",
        required=True,
        label_visibility="collapsed",
    )
    col = "kwh_per_m2" if metric_choice == "Per m2" else "kwh_per_pupil"
    unit = "kWh per m2 per year" if col == "kwh_per_m2" else "kWh per pupil per year"

    clean_main = clean.filter(pl.col("school_category") == "Mainstream")
    fig_p = go.Figure()
    for ph in MAIN_PHASES:
        sub = clean_main.filter(pl.col("phase") == ph)
        if sub.height == 0:
            continue
        fig_p.add_trace(
            go.Box(
                y=sub[col].to_list(),
                name=f"{ph} ({sub.height:,})",
                marker_color=PHASE_COLORS[ph],
                boxpoints=False,
            )
        )
    fig_p.update_layout(showlegend=False, yaxis_title=unit)
    style_fig(fig_p, height=400)

    left, right = st.columns([3, 2], gap="large")
    left.plotly_chart(fig_p, width="stretch")

    with right:
        st.write("")
        st.markdown(
            "**How to read it:** the line in each box is the typical (median) "
            "school. The box covers the middle half of schools. Numbers in "
            "brackets are school counts."
        )
        prim = clean_main.filter(pl.col("phase") == "Primary")
        sec = clean_main.filter(pl.col("phase") == "Secondary")
        st.markdown(
            f"**Across London:** secondary schools use "
            f"{fmt(median(sec, 'kwh_per_m2'))} kWh per m2 against "
            f"{fmt(median(prim, 'kwh_per_m2'))} for primaries, but "
            f"{fmt(median(sec, 'kwh_per_pupil'))} kWh per pupil against "
            f"{fmt(median(prim, 'kwh_per_pupil'))}. Secondaries have labs, halls "
            "and more space per pupil, so per-pupil use is higher."
        )


st.subheader("Primary vs secondary: which uses more?")
if school_type == ALL_TYPES:
    _phase_comparison()
else:
    st.info(
        "This comparison needs both types. Choose **All schools** at the top "
        "to see it.",
        icon=":material/compare_arrows:",
    )

# --- School lookup -----------------------------------------------------------
st.subheader("Look up a school")
options = df.sort("establishment_name").select(
    "urn", pl.format("{} · {}", "establishment_name", "borough_name")
)
label_by_urn = dict(options.rows())
urn = st.selectbox(
    "School",
    list(label_by_urn),
    index=None,
    format_func=lambda u: label_by_urn[u],
    placeholder=f"Type a school name ({len(label_by_urn):,} schools)",
    label_visibility="collapsed",
)

if urn is not None:
    row = df.filter(pl.col("urn") == urn).row(0, named=True)
    with st.container(border=True):
        st.markdown(f"### {row['establishment_name']}")
        st.caption(
            f"{row['borough_name']} · {row['phase']} · {row['school_category']} · "
            f"{row['pupils'] or 'n/a'} pupils · URN {row['urn']}"
        )
        if row["n_dec_blocks"] == 0:
            st.info(
                "No energy certificate could be matched to this school. "
                + (
                    "It shares a site with another school and the match was too "
                    "unclear to guess."
                    if row["qa_shared_site_quarantined"]
                    else "There is no school certificate at its postcode."
                )
            )
        else:
            same_phase = clean.filter(pl.col("phase") == row["phase"])
            ph_m2 = median(same_phase, "kwh_per_m2")
            ph_pp = median(same_phase, "kwh_per_pupil")

            def _delta(v: float | None, ref: float | None) -> str | None:
                if v is None or ref is None:
                    return None
                return f"{v - ref:+,.0f} vs typical {row['phase'].lower()}"

            m1, m2, m3, m4 = st.columns(4)
            m1.metric(
                "kWh per m2",
                fmt(row["kwh_per_m2"]),
                _delta(row["kwh_per_m2"], ph_m2),
                delta_color="inverse",
            )
            m2.metric(
                "kWh per pupil",
                fmt(row["kwh_per_pupil"]),
                _delta(row["kwh_per_pupil"], ph_pp),
                delta_color="inverse",
            )
            m3.metric("Share on heating", fmt(row["thermal_share_pct"], ".0f", "%"))
            m4.metric("Certificate rating", row["largest_block_rating_band"] or "n/a")

            st.caption(
                f"How matched: {TIER_LABELS.get(row['match_tier'], row['match_tier'])}"
                f" · {row['n_dec_blocks']} building(s) · latest certificate "
                f"{row['latest_lodgement_date']}"
            )

        flags = [
            label
            for col_name, label in QA_FLAG_LABELS
            if row[col_name] and col_name != "qa_multi_block_summed"
        ]
        if flags:
            st.warning("Data notes: " + "; ".join(flags) + ".")

with st.expander(f"Full table ({df.height:,} schools)"):
    table = (
        df.select(list(TABLE_COLUMNS))
        .with_columns(pl.col("match_tier").replace(TIER_LABELS))
        .sort("establishment_name")
        .rename(TABLE_COLUMNS)
    )
    st.dataframe(table, width="stretch", height=400, hide_index=True)

footer()
