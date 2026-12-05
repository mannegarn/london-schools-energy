"""About page: what the project is and why it matters."""

import polars as pl
import streamlit as st

from app_pages.shared import (
    clean_schools,
    fmt,
    footer,
    load_benchmarks,
    load_qa_meta,
    median,
    phase_medians,
)

REPO_URL = "https://github.com/mannegarn/london-schools-energy"

df = load_benchmarks()
qa = load_qa_meta()
clean = clean_schools(df)

total_n = df.height
matched_n = df.filter(pl.col("n_dec_blocks") > 0).height
match_pct = matched_n / total_n * 100.0 if total_n else 0.0
med_kwh_m2 = median(clean, "kwh_per_m2")
med_therm = median(clean, "thermal_share_pct")
m2 = phase_medians(df, "kwh_per_m2")
pupil = phase_medians(df, "kwh_per_pupil")

st.title("London Schools Energy")
st.markdown(
    "#### How much energy do London's state schools use, "
    "and can we trust the public data?"
)
st.caption(f"Data up to {qa.get('meta.as_of_date', 'unknown')} · Work in progress")

k1, k2, k3 = st.columns(3)
k1.metric(
    "Schools found in the energy data",
    f"{match_pct:.0f}%",
    f"{matched_n:,} of {total_n:,} open state schools",
    delta_color="off",
    delta_arrow="off",
    border=True,
)
k2.metric(
    "Typical energy use",
    fmt(med_kwh_m2, ".0f", " kWh/m2"),
    "gas + electricity per m2 per year",
    delta_color="off",
    delta_arrow="off",
    border=True,
)
k3.metric(
    "Share spent on heating",
    fmt(med_therm, ".0f", "%"),
    "mostly gas, the rest is electricity",
    delta_color="off",
    delta_arrow="off",
    border=True,
)

st.write("")
left, right = st.columns(2, gap="large")

with left:
    st.subheader("Why I built this")
    st.write(
        "I work in a school in East London. I wanted to know how much energy my "
        "school and the schools around it actually use. When I looked up my own "
        "school in the public energy register, it was not there, and its official "
        "building ID pointed to a different college down the road."
    )
    st.write("So the project became two questions:")
    st.markdown(
        "1. How much energy do London state schools use?\n"
        "2. How far can we trust the public data behind that answer?"
    )

with right:
    st.subheader("What I found so far")
    st.markdown(
        f"- **Heating is the big one.** About {fmt(med_therm, '.0f', '%')} of a "
        f"typical school's energy goes on heating, mostly gas.\n"
        f"- **Secondary vs primary.** Secondary schools use less energy per m2 "
        f"({fmt(m2['Secondary'])} vs {fmt(m2['Primary'])} kWh), but more per "
        f"pupil ({fmt(pupil['Secondary'])} vs {fmt(pupil['Primary'])} kWh), "
        f"because they have more space per pupil.\n"
        f"- **The data needs care.** "
        f"{qa.get('gias.shared_uprn_schools', 'n/a')} schools share a building ID "
        f"with another school, "
        f"{qa.get('matching.qa_expired_cert_schools', 'n/a')} have out-of-date "
        f"certificates, and certificates still use an old electricity carbon "
        f"factor ({qa.get('clean_medians.implied_elec_kg_co2_per_kwh', 'n/a')} "
        f"kg CO2/kWh), roughly 3 times today's UK grid."
    )

st.write("")
st.subheader("How it works")
s1, s2, s3 = st.columns(3)
with s1.container(border=True):
    st.markdown("**1. Collect**")
    st.write(
        "Two free government datasets: energy certificates with real meter "
        "readings, and the official list of schools."
    )
with s2.container(border=True):
    st.markdown("**2. Match**")
    st.write(
        "Link each certificate to a school in 3 careful steps. Unclear cases are "
        "held back, not guessed."
    )
with s3.container(border=True):
    st.markdown("**3. Benchmark**")
    st.write(
        "Compare energy per m2 and per pupil, and flag data problems for every school."
    )

st.write("")
st.subheader("Explore")
c1, c2 = st.columns(2)
with c1.container(border=True):
    st.page_link(
        "app_pages/data_overview.py",
        label="Data overview",
        icon=":material/account_tree:",
    )
    st.caption("Where the data comes from, what is there and what is missing.")
with c2.container(border=True):
    st.page_link(
        "app_pages/dashboard.py",
        label="Dashboard",
        icon=":material/monitoring:",
    )
    st.caption("Compare boroughs and look up any school.")

st.write("")
st.caption(
    "Built with Python, Polars, Plotly and Streamlit (with AI coding help). "
    "Still a work in progress: next steps are split-site schools, carbon at "
    "today's grid factor, and trends over time. "
    f"Code and method notes: [GitHub]({REPO_URL})."
)

footer()
