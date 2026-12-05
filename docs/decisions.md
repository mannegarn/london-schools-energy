# Pipeline Decisions and Sources

This log records the data rules, thresholds, and quirks discovered while inspecting raw Display Energy Certificate (DEC) and DfE GIAS files, starting with Tower Hamlets (`E09000030`).

## 1. DEC Renewal Validity and Stale Thresholds

- **Rule:**
  - Buildings with `total_floor_area > 1,000 m2` must renew their DEC every **12 months** (advisory report valid 7 years). The pipeline marks `qa_expired_cert = True` when `lodgement_date` is more than **730 days (2 years)** older than `as_of_date`, giving a 1-year grace window for late lodgements.
  - Buildings with `total_floor_area` from `250 m2` to `1,000 m2` (`<= 1,000 m2`) hold a DEC valid for **10 years** (advisory report valid 10 years). The pipeline rescues `<= 1,000 m2` blocks up to **3,653 days (10 years)** behind a site's latest lodgement, and marks `qa_expired_cert = True` only past **3,653 days**.
- **Source:** *The Energy Performance of Buildings (England and Wales) Regulations 2012* (SI 2012/3118), Part 3, Regulation 14: https://www.legislation.gov.uk/uksi/2012/3118/regulation/14

## 2. DEC Bulk Schema vs Retired Portal

- **Finding:** Bulk downloads from https://get-energy-performance-data.communities.gov.uk/ provide 19 annual `certificates-YYYY.csv` files (2008 to 2026) with 54 `lower_snake_case` columns rather than one `certificates.csv` with `UPPER_SNAKE_CASE` names from the retired portal.
- **Key differences:**
  - `LMK_KEY` is `certificate_number`.
  - `BUILDING_REFERENCE_NUMBER` is absent.
  - `CO2_EMISSIONS_CURRENT` is absent (`heating_co2` and `electric_co2` are present as building totals in tonnes CO2/yr).
  - `nominated_date` contains non-ISO text strings in early years (such as `"Oct-2008"`), whereas `lodgement_date` and `or_assessment_end_date` parse cleanly as ISO `YYYY-MM-DD`.

## 3. GIAS Open State School Scope and Physical Borough Key

- **Portal:** https://get-information-schools.service.gov.uk/Downloads
- **Borough key:** Filter by `GOR (name) == "London"` **and** `DistrictAdministrative (code)` starting with `E09`. Using `DistrictAdministrative (code)` without `GOR == "London"` pulls in overseas establishments registered to a London admin postcode. Using `LA (name)` mixes admin funding authority with physical building location.
- **State school allow-list:** Filter by an explicit 22-type allow-list on `TypeOfEstablishment (name)` rather than `EstablishmentTypeGroup (name)` alone, because the `Special schools` group mixes state-funded and independent special schools.
- **Categories:** Each state school is tagged as `Mainstream`, `Special`, `PRU/AP`, `Nursery`, or `16-19/UTC` so Phase/Special/Nursery comparisons stay transparent.
- **File reading:** Read GIAS with `encoding="latin1"` (handles Windows-1252 punctuation) and `null_values=[""]` so blank `UPRN`, `Postcode`, and `NumberOfPupils` fields do not stay empty strings.

## 4. DEC Benchmark Filter and Other-Benchmark Audit

- **Baseline filter:** Normalise `main_benchmark` to lowercase (raw rows mix `"Schools And Seasonal Public Buildings"` and `"Schools and seasonal public buildings"`) and keep `"schools and seasonal public buildings"`.
- **Why not drop the filter:** Opening up to all benchmarks at a school's postcode pulls in co-located NHS health clinics and fire stations.
- **Audit flag (`qa_other_benchmark_blocks`):** Separately count active DECs (within 4 years of `as_of_date`) under other benchmarks (most commonly `"university campus"` for sixth-form centres or UTCs) that match a school by unique `(UPRN, postcode)` or `"university campus"` at a single-school postcode.

## 5. Three-Stage DEC Deduplication (Without `BUILDING_REFERENCE_NUMBER`)

1. **Stage 1 (Exact building key):** Sort by `(or_assessment_end_date, lodgement_date, lodgement_datetime, certificate_number)` descending, then keep one row per `(postcode_norm, address_norm)`. Using `lodgement_datetime` ensures same-day corrected re-lodgements beat earlier uploads on the same date.
2. **Stage 2 (Postcode-level active cycle + 10-year small-block rescue):** Within each `postcode_norm`, keep blocks within **400 days** of the postcode's latest `lodgement_date`, plus `<= 1,000 m2` blocks within **3,653 days**. Applying the window at postcode level avoids leaks when a site's `UPRN` was null in older years or re-indexed, and prevents historic address renames from inflating campus area.
3. **Stage 3 (Early-renewal spelling-drift collapse):** Within `(postcode_norm, total_floor_area)` (where area `> 0`), keep only the latest `lodgement_date`. This collapses early renewals (`< 400` days apart) that had minor typos or phrasing changes while preserving genuine same-day twin blocks of identical area.

## 6. Guarded Three-Tier Matching Cascade

1. **Tier 1 (Guarded exact UPRN):** Require a non-null `UPRN` that is unique across all open London state schools (`uprn_school_count == 1`) **and** `DEC.postcode_norm == GIAS.postcode_norm`. Audit checks showed shared GIAS `UPRN`s spanning multiple schools and postcodes, plus cases where `UPRN` joins matched a school to a completely different institution at another postcode.
2. **Tier 2 (Single-school normalised postcode):** Attach remaining unmatched school blocks to schools whose `postcode_norm` maps to exactly one open London state school (`postcode_school_count == 1`). This includes schools that already matched another block in Tier 1 so blocks missing a `UPRN` still aggregate into the school total.
3. **Tier 3 (Shared-postcode disambiguation or quarantine):** On postcodes with multiple open state schools:
   - If a block name contains both `"infant"` and `"junior"` across separate Infant and Junior schools, quarantine as `shared_postcode_combined_cert` rather than guessing or double-counting.
   - Otherwise match only when cleaned school name tokens produce a unique top score (`>= 1` shared non-stopword token); ties or zero-overlap rows are quarantined as `shared_postcode_ambiguous`.

## 7. Energy Totals, CO2 Formula, and Legacy Emission Factors

- **Block summing:** Always compute `thermal_kwh = annual_thermal_fuel_usage * total_floor_area` and `electrical_kwh = annual_electrical_fuel_usage * total_floor_area` per block **before** summing across blocks to school level.
- **CO2 formula:** `heating_co2` and `electric_co2` are already building totals in tonnes CO2/yr. School total is `heating_co2 + electric_co2` (multiplied by `1,000` for `kg CO2/yr`). Do **not** add or subtract `renewables_co2`, which records avoided emissions already excluded from `heating_co2` and `electric_co2`.
- **Legacy electricity factor:** DEC certificates continue to use fixed legacy CIBSE TM46 grid electricity factors (~`0.55 kg CO2/kWh` implied in `electric_co2 / electrical_kwh`), roughly 3x current UK grid carbon intensity. The pipeline logs this implied factor explicitly.

## 8. Automated QA Flags and Deterministic `as_of_date`

- `qa_all_electric`: `annual_thermal_fuel_usage == 0`, `annual_electrical_fuel_usage > 0`, and `main_heating_fuel` indicates electricity. Separated from `qa_zero_or_missing_fuel` so all-electric schools are not mislabelled as broken meters.
- `qa_or_zero_fake_band_a`: `current_operational_rating == 0` (appears on zero-energy placeholder certificates displaying Band A).
- `qa_or_default_9999` / `qa_or_default_200`: standard DEC default/placeholder operational ratings (`9999` and `200`).
- `qa_missing_or_implausible_area`: `total_floor_area_m2 <= 0` or `m2_per_pupil` outside `[3.0, 30.0] m2/pupil`.
- **Deterministic `as_of_date`:** Defaults to `max(lodgement_date)` across the filtered DEC snapshot so certificate ages and stale flags remain reproducible across re-runs.

## 9. Data Licensing and Privacy

- Non-address DEC metrics and GIAS school fields are Open Government Licence v3.0.
- DEC address lines and `UPRN` values carry Royal Mail / Ordnance Survey IP. `data/raw/` and `notebooks/` are gitignored and blocked by pre-commit. Any future export to `data/processed/` is restricted to `PUBLIC_SAFE_BENCHMARK_COLUMNS` (no `UPRN`, no `postcode`, no `address*` fields).

## 10. Validation Audit Trail (Snapshot to 2026-11-30)

The pipeline was validated first on Tower Hamlets (`E09000030`), then Waltham Forest (`E09000031`), then scaled identically across all 33 London boroughs (`E09...`).

| Scope | Open State Schools | Matched (%) | Quarantined | No DEC | Multi-Block | Clean Benchmarked | Median kWh/m2/yr | Median kWh/pupil/yr | Median kgCO2/m2/yr | Thermal Share |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Tower Hamlets (`E09000030`) | 93 | 85 (91.4%) | 2 | 6 | 22 | 81 | 136.1 | 1,120 | 42.7 | 68.0% |
| Waltham Forest (`E09000031`) | 79 | 72 (91.1%) | 4 | 3 | 24 | 62 | 143.0 | 1,022 | 44.9 | 67.2% |
| Combined Pilot | 172 | 157 (91.3%) | 6 | 9 | 46 | 143 | 138.9 | 1,049 | 43.5 | 67.8% |
| **All London (33 boroughs)** | **2,555** | **2,318 (90.7%)** | **63** | **174** | **710** | **2,162** | **130.0** | **985** | **40.5** | **67.8%** |

### Key Validation Findings (All London)

- **GIAS and DEC completeness:** `2,555` open state schools across all `33` boroughs (`0` duplicate URNs, `35` missing `UPRN`, `0` missing postcode, `40` missing/zero pupils). `10` non-`E09` London open establishments were skipped (`5` state schools: `4` physically outside Greater London plus `1` academy coded `"9999"` in GIAS). `38,967` raw school-benchmark DEC rows (`4,630` null `UPRN`) deduplicated to `4,820` final blocks (`654` small `<= 1,000 m2` blocks rescued; `156` spelling-drift duplicates dropped).
- **Tier breakdown (`2,318` matched schools / `3,639` matched blocks):** `1,386` matched via Tier 1 (`UPRN`), `676` via Tier 2 (postcode), `141` via Tier 1+2, `115` via Tier 3 (shared-postcode name tokens). `22` schools flagged `qa_uprn_postcode_mismatch` and `95` flagged `qa_other_benchmark_blocks > 0`.
- **Borough coverage spread:** Match rates range from `81.2%` (`Hillingdon`) and `81.4%` (`Southwark`) up to `98.4%` (`Sutton`) and `100.0%` (`City of London`, 1 school).
- **`qa_missing_or_implausible_area` breakdown (`148` schools):** `29` missing/zero pupils, `46` below `3.0 m2/pupil` (typically split-site schools where only one site sits at the GIAS postcode), and `73` above `30.0 m2/pupil` (`60` of which are Special, PRU/AP, Nursery, or 16-19/UTC schools).
- **Shared-site stopword quarantine note:** Because `"primary"` is in the Tier 3 stopword list, co-located `"X Academy"` and `"X Primary Academy"` pairs reduce to the same token and are safely quarantined rather than guessed.
- **Mainstream phase comparison (`2,007` clean mainstream schools):**
  - Primary (`n=1,567`): `131.0 kWh/m2/yr`, `904 kWh/pupil/yr`, `40.0 kg CO2/m2/yr`, `279 kg CO2/pupil/yr`, `69.7%` thermal share, `6.8 m2/pupil`.
  - Secondary (`n=405`): `119.0 kWh/m2/yr`, `1,147 kWh/pupil/yr`, `39.7 kg CO2/m2/yr`, `373 kg CO2/pupil/yr`, `61.8%` thermal share, `9.4 m2/pupil`.
  - All-through (`n=34`): `113.6 kWh/m2/yr`, `979 kWh/pupil/yr`, `40.2 kg CO2/m2/yr`, `364 kg CO2/pupil/yr`, `60.1%` thermal share, `8.5 m2/pupil`.
  - 16 plus (`n=1`): `154.9 kWh/m2/yr`, `1,039 kWh/pupil/yr`, `41.2 kg CO2/m2/yr`, `277 kg CO2/pupil/yr`, `79.2%` thermal share, `6.7 m2/pupil`.
- **Clean range and legacy emission factor:** Clean `kwh_per_m2` spans `9.0 kWh/m2/yr` (likely partial-year or low meter reading) to `521.0 kWh/m2/yr`. Median implied grid electricity factor across all `2,162` clean schools is `0.550 kg CO2/kWh`.
- **Public exports (`data/processed/`):** `school_benchmarks.csv` (`2,555` rows, `47` columns from `PUBLIC_SAFE_BENCHMARK_COLUMNS`) and `qa_summary.csv` (`section, metric, value`). Verified zero raw addresses, postcodes, or `UPRN`s.
