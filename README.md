# London Schools Energy Benchmark

A reproducible public-data pipeline in **Python** and **Polars** that joins UK **Display Energy Certificates (DECs)** with the DfE schools register (**Get Information About Schools, GIAS**) to benchmark metered energy ($kWh/m^2$ and $kWh/\text{pupil}$) and carbon ($kg\,CO_2/m^2$ and $kg\,CO_2/\text{pupil}$) across London state schools, while explicitly logging data quality and matching issues.

## The App

A Streamlit + Plotly app with three pages in the sidebar:

- **About:** what the project is for, headline numbers, and what I found so far.
- **Data overview:** a flow chart from the two source datasets to matched schools, what data is available and what is missing, and the automatic data-quality flags.
- **Dashboard:** compare boroughs (heating vs electricity), compare primary and secondary schools, and look up any school.

Light and dark mode follow your system setting, or switch in the menu (top right). Run it locally with `make app`. Work in progress.

## Headline Findings (All 33 London Boroughs, Snapshot to 2026-11-30)

- **Coverage:** **2,318 of 2,555** open London state schools (**90.7%**) matched to a DEC (`710` summed across multiple campus blocks). `63` schools are quarantined on ambiguous shared sites and `174` have no school-benchmark DEC at their postcode (`237` total without a match).
- **Phase comparison (2,007 clean mainstream schools):** Secondary schools look slightly more efficient per square metre (`119.0` vs `131.0 kWh/m2/yr`), but use **27% more energy per pupil** (`1,147` vs `904 kWh/pupil/yr`) because they have more space per pupil (`9.4` vs `6.8 m2/pupil`).
- **Heating dominance & legacy carbon factors:** Heating accounts for **67.8%** of median school energy use (`69.7%` in Primary, `61.8%` in Secondary). Meanwhile, DEC certificates still compute electricity carbon at a fixed legacy factor of **`0.550 kg CO2/kWh`**, roughly 3x current UK grid intensity.
- **Data quality traps caught automatically:**
  - `129` GIAS `UPRN`s shared across `365` schools, plus `22` schools with `UPRN` postcode mismatches (guarded in Tier 1).
  - `156` duplicate building blocks caused by early renewals with spelling drift, and `654` small (`<= 1,000 m2`) ancillary blocks rescued under the 10-year renewal rule.
  - `255` schools with expired certificates, `5` zero-energy certificates showing fake Band A (`OR = 0`), and `95` schools with active non-school-benchmark DECs (mostly `university campus` sixth-form or UTC blocks).

## Data Sources and Licensing

1. **Display Energy Certificates (DEC):** Downloaded from [get-energy-performance-data.communities.gov.uk](https://get-energy-performance-data.communities.gov.uk/) as annual bulk CSVs (`display-csv/certificates-YYYY.csv`, 2008 to 2026).
   - Non-address metrics are Open Government Licence v3.0; address and `UPRN` fields contain Royal Mail / Ordnance Survey IP.
   - `data/raw/` is gitignored and blocked by pre-commit. Raw DEC files, addresses, postcodes, and `UPRN`s are **never** committed or exported.
2. **DfE Schools Register (GIAS):** Downloaded from [get-information-schools.service.gov.uk/Downloads](https://get-information-schools.service.gov.uk/Downloads) (`edubasealldataYYYYMMDD.csv`).

## Repository Structure

```text
london-schools-energy/
├── .gitignore                 # Ignores local notes, notebooks, data/raw/, *.zip, .venv/
├── .pre-commit-config.yaml    # Ruff lint/format, gitleaks, file hygiene, pre-push pytest
├── .streamlit/config.toml     # App theme
├── Makefile                   # Shortcuts: make pilot-th, pilot, check-london, run-london, test, app
├── pyproject.toml             # uv dependencies: polars, plotly, streamlit, pytest, ruff
├── requirements.txt           # Runtime dependencies for hosting the app
├── README.md                  # Methodology, matching cascade, headline findings
├── app.py                     # Streamlit entry point and sidebar navigation
├── app_pages/
│   ├── about.py               # What the project is for, headline findings
│   ├── data_overview.py       # Data flow chart, available vs missing, QA flags
│   ├── dashboard.py           # Borough comparison, phase comparison, school lookup
│   └── shared.py              # Data loaders, labels, colours, chart style
├── docs/
│   └── decisions.md           # Documented pipeline choices, audit trail, and sources
├── data/
│   ├── raw/                   # Local only (gitignored) - place DEC & GIAS CSVs here
│   └── processed/             # Public-safe exports: school_benchmarks.csv, qa_summary.csv
├── src/
│   ├── __init__.py
│   ├── clean_dec.py           # Filter, 3-stage dedup without building ref, totals & QA
│   ├── clean_gias.py          # Filter open London state schools, compute multiplicity
│   ├── match_schools.py       # Guarded 3-tier matching cascade + QA flags
│   ├── benchmarks.py          # Borough/phase summaries + licensing-safe CSV exports
│   └── run_pipeline.py        # CLI runner (--boroughs / --all-london / --export)
└── tests/
    └── test_pipeline.py       # Unit tests for dedup, matching guards, summing, exports
```

## Setup and Quick Run

```bash
uv sync
make test
make pilot-th        # Tower Hamlets print-only check
make pilot           # Tower Hamlets + Waltham Forest print-only check
make check-london    # All 33 London boroughs print-only check
make run-london      # Export school_benchmarks.csv and qa_summary.csv to data/processed/
make app             # Open the Streamlit app
```

## Methodology Summary

See [docs/decisions.md](docs/decisions.md) for the full audit trail, validation numbers, and legal/portal sources.

- **Pilot-first validation:** Validated cleaning, 3-tier matching, and QA flags on **Tower Hamlets** (`E09000030`) and **Waltham Forest** (`E09000031`), then ran identically across all 33 London boroughs.
- **3-Stage DEC Deduplication:** The new DEC bulk schema omits `BUILDING_REFERENCE_NUMBER` and `CO2_EMISSIONS_CURRENT`. The pipeline deduplicates by `(postcode, normalised_address)` keeping the latest assessment/lodgement timestamp, applies a 400-day active cycle window with a 10-year rescue for `<= 1,000 m2` blocks (SI 2012/3118 Reg 14), and collapses early-renewal spelling drift on matching `(postcode, floor_area)`.
- **Guarded 3-Tier Matching Cascade:**
  1. **Tier 1:** Exact `UPRN` match restricted to unique GIAS `UPRN`s **and** matching normalised postcodes (prevents shared-`UPRN` and cross-postcode false joins).
  2. **Tier 2:** Normalised single-school `postcode` match (attaches remaining blocks and sums multi-block campuses into one school `URN`).
  3. **Tier 3:** Shared-postcode name-token disambiguation, or quarantine when a combined certificate covers separate Infant and Junior `URN`s.
- **Automated QA Flags:** `qa_expired_cert`, `qa_missing_or_implausible_area`, `qa_all_electric`, `qa_zero_or_missing_fuel`, `qa_or_zero_fake_band_a`, `qa_or_default_9999`, `qa_or_default_200`, `qa_multi_block_summed`, `qa_uprn_postcode_mismatch`, `qa_other_benchmark_blocks`, `qa_shared_site_quarantined`, and `qa_unmatched`.
