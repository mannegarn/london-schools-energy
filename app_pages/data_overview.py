"""Data overview page: sources, what is available, what is missing."""

import plotly.graph_objects as go
import polars as pl
import streamlit as st

from app_pages.shared import (
    AMBER,
    BLUE,
    MUTED,
    QA_FLAG_LABELS,
    SLATE,
    TEAL,
    TIER_LABELS,
    footer,
    load_benchmarks,
    load_qa_meta,
    style_fig,
)

df = load_benchmarks()
qa = load_qa_meta()

st.title("Data overview")
st.write(
    "Two free government datasets, joined school by school. Here is where the "
    "data comes from, what it covers, and where the gaps are."
)


def _n(key: str) -> str:
    """Formatted count from qa_summary.csv."""
    return f"{int(qa.get(key, '0')):,}"


def _dropped(key_total: str, key_kept: str) -> str:
    """Formatted difference between two qa_summary.csv counts."""
    return f"{int(qa.get(key_total, '0')) - int(qa.get(key_kept, '0')):,}"


DARK = "#0f172a"
LIGHT = "#e2e8f0"


def _box(node_id: str, lines: list[str], fill: str, font: str = "white") -> str:
    """One filled, rounded flow-chart box in DOT syntax."""
    label = "\\n".join(lines)
    return f'{node_id} [label="{label}" fillcolor="{fill}" fontcolor="{font}"];'


def _note(node_id: str, lines: list[str]) -> str:
    """One dashed 'left out' note box in DOT syntax."""
    label = "\\n".join(lines)
    return (
        f'{node_id} [label="{label}" style="rounded,dashed" fillcolor="none" '
        f'penwidth=1 color="#94a3b8" fontcolor="#64748b" fontsize=12];'
    )


dec_left_out = _dropped(
    "dec_funnel.all_dec_rows_in_scope", "dec_funnel.stage3_final_blocks"
)
flow_lines = [
    "digraph {",
    'rankdir=TB; bgcolor="transparent"; nodesep=0.35; ranksep=0.35;',
    'node [shape=box style="rounded,filled" fontname="Helvetica" fontsize=14 '
    'penwidth=0 margin="0.18,0.10"];',
    'edge [color="#94a3b8" arrowsize=0.6 penwidth=1.2];',
    _box(
        "gias",
        [
            "Schools register (DfE GIAS)",
            f"{_n('gias.in_scope_open_all_types')} open London schools",
        ],
        SLATE,
    ),
    _box(
        "dec",
        [
            "Energy certificates (GOV.UK DECs)",
            f"{_n('dec_funnel.all_dec_rows_in_scope')} London certificates",
        ],
        SLATE,
    ),
    _box("state", ["State schools", _n("gias.state_schools")], BLUE),
    _box(
        "blocks",
        ["Current school buildings", _n("dec_funnel.stage3_final_blocks")],
        BLUE,
    ),
    _note(
        "drop_gias",
        [f"{_n('gias.excluded_non_state')} private and other", "schools left out"],
    ),
    _note(
        "drop_dec",
        [
            f"{dec_left_out} left out: other building",
            "types, older renewals, duplicates",
        ],
    ),
    _box("match", ["3-step matching", "building ID, postcode, name"], LIGHT, DARK),
    _box("ok", ["Matched schools", _n("matching.matched_schools")], TEAL),
    _box(
        "held",
        ["Held back: unclear shared site", _n("matching.quarantined_schools")],
        AMBER,
        DARK,
    ),
    _box(
        "none",
        ["No certificate found", _n("matching.unmatched_no_dec_schools")],
        MUTED,
        DARK,
    ),
    _box("out", ["Benchmarks in this app", "kWh/m2, kWh/pupil, CO2"], LIGHT, DARK),
    "gias -> state; gias -> drop_gias [style=dashed];",
    "dec -> blocks; dec -> drop_dec [style=dashed];",
    "state -> match; blocks -> match;",
    "match -> ok; match -> held; match -> none;",
    "ok -> out;",
    "}",
]
FLOW_DOT = "\n".join(flow_lines)

st.subheader("Where the data comes from")
with st.container(border=True):
    st.graphviz_chart(FLOW_DOT, width="stretch")
st.caption(
    f"Some schools have several buildings, each with its own certificate. "
    f"{_n('matching.multi_block_schools')} schools had their buildings added up."
)

# --- Sources -----------------------------------------------------------------
s1, s2 = st.columns(2)
with s1.container(border=True):
    st.markdown("**Display Energy Certificates (DECs)** · GOV.UK")
    st.write(
        "Public buildings over 250 m2 must show a certificate based on real meter "
        "readings: yearly gas and electricity, floor area and CO2. 19 yearly files, "
        "2008 to 2026."
    )
with s2.container(border=True):
    st.markdown("**Get Information About Schools (GIAS)** · Department for Education")
    st.write(
        "The official register of schools: name, type, phase, pupil numbers and "
        "borough. It gives each school its ID (URN)."
    )

# --- Available / missing -----------------------------------------------------
st.subheader("What is available, and what is missing")
a, m = st.columns(2, gap="large")
with a.container(border=True):
    st.markdown(":green[**Available**]")
    st.markdown(
        "- Metered yearly gas and electricity for each building\n"
        "- Floor area, so energy per m2\n"
        "- Pupil numbers, so energy per pupil\n"
        "- CO2 per building and an energy rating (A to G)\n"
        "- School type, phase and borough"
    )
with m.container(border=True):
    st.markdown(":orange[**Missing or messy**]")
    st.markdown(
        f"- No school ID on certificates, so they must be matched\n"
        f"- {qa.get('matching.unmatched_no_dec_schools', 'n/a')} schools have no "
        f"certificate at all (often free schools in leased buildings)\n"
        f"- {qa.get('gias.shared_uprn_schools', 'n/a')} schools share a building "
        f"ID with another school\n"
        f"- {qa.get('matching.qa_expired_cert_schools', 'n/a')} schools only have "
        f"an out-of-date certificate\n"
        f"- Split-site schools: annexes at another postcode are not picked up yet\n"
        f"- Old electricity carbon factor "
        f"({qa.get('clean_medians.implied_elec_kg_co2_per_kwh', 'n/a')} kg "
        f"CO2/kWh), about 3 times today's grid"
    )

# --- Matching and QA charts --------------------------------------------------
st.subheader("How schools were matched")
left, right = st.columns(2, gap="large")

tier_order = list(TIER_LABELS)
tier_counts = dict(df.group_by("match_tier").len().rows())
tier_colors = {
    "tier_1_uprn": BLUE,
    "tier_2_postcode": BLUE,
    "tier_1_and_2": BLUE,
    "tier_3_name_token": BLUE,
    "quarantined_shared_site": AMBER,
    "unmatched": MUTED,
}
fig_t = go.Figure(
    go.Bar(
        x=[tier_counts.get(k, 0) for k in tier_order][::-1],
        y=[TIER_LABELS[k] for k in tier_order][::-1],
        orientation="h",
        marker_color=[tier_colors[k] for k in tier_order][::-1],
        text=[f"{tier_counts.get(k, 0):,}" for k in tier_order][::-1],
        textposition="outside",
        cliponaxis=False,
    )
)
fig_t.update_layout(title="Schools by match type", xaxis_title="Schools")
left.plotly_chart(style_fig(fig_t, height=360), width="stretch")

qa_counts = [
    df.filter(pl.col(c) > 0).height
    if c == "qa_other_benchmark_blocks"
    else int(df[c].sum())
    for c, _ in QA_FLAG_LABELS
]
fig_q = go.Figure(
    go.Bar(
        x=qa_counts[::-1],
        y=[label for _, label in QA_FLAG_LABELS][::-1],
        orientation="h",
        marker_color=TEAL,
        text=[f"{v:,}" for v in qa_counts][::-1],
        textposition="outside",
        cliponaxis=False,
    )
)
fig_q.update_layout(title="Data issues flagged automatically", xaxis_title="Schools")
right.plotly_chart(style_fig(fig_q, height=360), width="stretch")

with st.expander("How the matching works, step by step"):
    st.markdown(
        "Certificates do not include a school's ID, and big schools often have "
        "separate certificates for separate buildings. So the pipeline:\n\n"
        "1. **Tidies duplicates.** Keeps the newest certificate per building, "
        "and drops early renewals that only differ by a spelling change.\n"
        "2. **Matches on building ID (UPRN)**, but only when that ID belongs to "
        "one school and the postcodes agree.\n"
        "3. **Matches on postcode** when only one state school is there, adding "
        "up all its buildings (energy totals, not per-m2 values).\n"
        "4. **Matches on school name** when schools share a postcode. If it is "
        "still unclear, the school is held back instead of guessed."
    )

footer()
