"""Unit tests for the London Schools Energy Benchmark pipeline."""

from datetime import date
from pathlib import Path

import polars as pl
import pytest

from src.benchmarks import (
    FORBIDDEN_IP_COLUMNS,
    build_borough_summary,
    build_phase_summary,
    build_public_school_benchmarks,
    build_qa_summary,
    export_public_csvs,
)
from src.clean_dec import clean_dec_df, normalise_postcode
from src.clean_gias import clean_gias_df
from src.match_schools import PUBLIC_SAFE_BENCHMARK_COLUMNS, match_dec_to_gias


def _dec_row(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "certificate_number": "0000-0000-0000-0000-0001",
        "address": "Alpha Primary School, 1 High Street",
        "address1": "Alpha Primary School",
        "address2": "1 High Street",
        "address3": None,
        "postcode": "E1 1AA",
        "local_authority": "E09000030",
        "property_type": "Schools And Seasonal Public Buildings",
        "main_benchmark": "Schools And Seasonal Public Buildings",
        "main_heating_fuel": "Natural Gas",
        "lodgement_date": "2026-06-01",
        "lodgement_datetime": "2026-06-01T10:00:00Z",
        "or_assessment_end_date": "2026-05-01",
        "total_floor_area": "2000",
        "annual_thermal_fuel_usage": "100",
        "annual_electrical_fuel_usage": "40",
        "heating_co2": "38.8",
        "electric_co2": "44.0",
        "renewables_co2": "0",
        "current_operational_rating": "80",
        "operational_rating_band": "D",
        "uprn": "1000001",
        "uprn_source": "Address Matched",
    }
    base.update(overrides)
    return base


def _gias_row(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "URN": "100001",
        "EstablishmentName": "Alpha Primary School",
        "EstablishmentStatus (name)": "Open",
        "TypeOfEstablishment (name)": "Community school",
        "PhaseOfEducation (name)": "Primary",
        "GOR (name)": "London",
        "DistrictAdministrative (code)": "E09000030",
        "DistrictAdministrative (name)": "Tower Hamlets",
        "LA (name)": "Tower Hamlets",
        "NumberOfPupils": "200",
        "Postcode": "E1 1AA",
        "UPRN": "1000001",
    }
    base.update(overrides)
    return base


def test_normalise_postcode() -> None:
    df = pl.DataFrame(
        {"postcode": ["e17 4jb", "  E14  5AB ", "E174JB", "", "   ", None]}
    )
    result = df.select(normalise_postcode(pl.col("postcode")).alias("pc"))[
        "pc"
    ].to_list()
    assert result == ["E17 4JB", "E14 5AB", "E17 4JB", None, None, None]


def test_clean_gias_filters_overseas_and_independent_and_flags_shared_uprn() -> None:
    raw = pl.DataFrame(
        [
            _gias_row(URN="100001", UPRN="999", Postcode="E1 1AA"),
            _gias_row(
                URN="100002",
                EstablishmentName="Beta Primary",
                UPRN="999",
                Postcode="E1 1AB",
            ),
            _gias_row(
                URN="100003",
                EstablishmentName="Gamma Nursery",
                **{
                    "TypeOfEstablishment (name)": "Local authority nursery school",
                    "PhaseOfEducation (name)": "Nursery",
                    "UPRN": "",
                    "NumberOfPupils": "",
                    "Postcode": "E1 1AC",
                },
            ),
            # Overseas school registered to TH postcode (must be excluded by GOR).
            _gias_row(
                URN="132552",
                EstablishmentName="Overseas Shell School",
                **{
                    "GOR (name)": "Not Applicable",
                    "UPRN": "888",
                    "Postcode": "E14 9TS",
                },
            ),
            # Independent special school (must be excluded by allow-list).
            _gias_row(
                URN="100999",
                EstablishmentName="Private Special",
                **{
                    "TypeOfEstablishment (name)": "Other independent special school",
                    "UPRN": "777",
                    "Postcode": "E1 1AD",
                },
            ),
        ]
    )

    cleaned, stats = clean_gias_df(raw, boroughs=["E09000030"])
    assert cleaned["urn"].to_list() == [100001, 100002, 100003]
    assert cleaned["uprn_school_count"].to_list() == [2, 2, 0]
    assert (
        cleaned.filter(pl.col("urn") == 100003)["school_category"].item() == "Nursery"
    )
    assert cleaned.filter(pl.col("urn") == 100003)["pupils"].item() is None
    assert stats["excluded_non_state"] == 1
    assert stats["shared_uprn_groups"] == 1


def test_clean_dec_prefers_latest_assessment_and_same_day_correction() -> None:
    raw = pl.DataFrame(
        [
            _dec_row(
                certificate_number="cert-early",
                lodgement_date="2026-06-22",
                lodgement_datetime="2026-06-22T14:04:51Z",
                or_assessment_end_date="2026-01-01",
                annual_thermal_fuel_usage="6",
            ),
            _dec_row(
                certificate_number="cert-fixed",
                lodgement_date="2026-06-22",
                lodgement_datetime="2026-06-22T14:31:55Z",
                or_assessment_end_date="2026-01-01",
                annual_thermal_fuel_usage="109",
            ),
            # Backdated 2024 assessment lodged on the same day.
            _dec_row(
                certificate_number="cert-backdated",
                lodgement_date="2026-06-22",
                lodgement_datetime="2026-06-22T14:50:00Z",
                or_assessment_end_date="2024-12-30",
                annual_thermal_fuel_usage="50",
            ),
        ]
    )

    blocks, _, _ = clean_dec_df(raw, as_of_date=date(2026, 11, 25))
    assert blocks.height == 1
    assert blocks["certificate_number"].item() == "cert-fixed"
    assert blocks["annual_thermal_fuel_usage"].item() == 109.0


def test_clean_dec_window_rescues_small_10yr_block_and_drops_stale_large_block() -> (
    None
):
    raw = pl.DataFrame(
        [
            _dec_row(
                certificate_number="main-2026",
                address="Main Building, Alpha School",
                lodgement_date="2026-06-01",
                or_assessment_end_date="2026-05-01",
                total_floor_area="3000",
            ),
            # Exactly 1,000 m2 from 5 years ago: rescued (10-year rule is <= 1,000 m2).
            _dec_row(
                certificate_number="small-1000",
                address="Nursery Block, Alpha School",
                lodgement_date="2021-06-01",
                or_assessment_end_date="2021-05-01",
                total_floor_area="1000",
            ),
            # > 1,000 m2 and > 400 days old: stale renamed block, dropped.
            _dec_row(
                certificate_number="stale-large",
                address="Old Main Name, Alpha School",
                lodgement_date="2023-06-01",
                or_assessment_end_date="2023-05-01",
                total_floor_area="2950",
            ),
        ]
    )

    blocks, _, stats = clean_dec_df(raw, as_of_date=date(2026, 11, 25))
    certs = set(blocks["certificate_number"].to_list())
    assert certs == {"main-2026", "small-1000"}
    assert stats["stage2_rescued_small_blocks"] == 1


def test_clean_dec_collapses_spelling_drift_but_preserves_same_day_twin_blocks() -> (
    None
):
    raw = pl.DataFrame(
        [
            # Early renewal (334 days) with minor address rewrite, same 2,500 m2 area.
            _dec_row(
                certificate_number="typo-2025",
                address="Old Bethnell Green School",
                lodgement_date="2025-07-01",
                or_assessment_end_date="2025-06-01",
                total_floor_area="2500",
            ),
            _dec_row(
                certificate_number="clean-2026",
                address="Old Bethnal Green School",
                lodgement_date="2026-06-01",
                or_assessment_end_date="2026-05-01",
                total_floor_area="2500",
            ),
            # Two genuine distinct twin blocks lodged on the same date at E1 1ZZ.
            _dec_row(
                certificate_number="twin-a",
                postcode="E1 1ZZ",
                address="Block A",
                lodgement_date="2026-06-01",
                or_assessment_end_date="2026-05-01",
                total_floor_area="1200",
            ),
            _dec_row(
                certificate_number="twin-b",
                postcode="E1 1ZZ",
                address="Block B",
                lodgement_date="2026-06-01",
                or_assessment_end_date="2026-05-01",
                total_floor_area="1200",
            ),
        ]
    )

    blocks, _, stats = clean_dec_df(raw, as_of_date=date(2026, 11, 25))
    certs = set(blocks["certificate_number"].to_list())
    assert certs == {"clean-2026", "twin-a", "twin-b"}
    assert stats["stage3_spelling_drift_dropped"] == 1


def test_clean_dec_co2_formula_and_qa_flags() -> None:
    raw = pl.DataFrame(
        [
            # All-electric school with renewables_co2 > 0 (do not subtract).
            _dec_row(
                certificate_number="all-elec",
                postcode="E1 1AA",
                main_heating_fuel="Grid Supplied Electricity",
                annual_thermal_fuel_usage="0",
                annual_electrical_fuel_usage="50",
                heating_co2="0",
                electric_co2="55",
                renewables_co2="10",
                current_operational_rating="60",
                total_floor_area="2000",
                lodgement_date="2026-06-01",
            ),
            # Fake Band A zero-energy placeholder.
            _dec_row(
                certificate_number="fake-a",
                postcode="E1 1AB",
                annual_thermal_fuel_usage="0",
                annual_electrical_fuel_usage="0",
                heating_co2="0",
                electric_co2="0",
                current_operational_rating="0",
                operational_rating_band="A",
                total_floor_area="1500",
                lodgement_date="2026-06-01",
            ),
            # Expired >1,000 m2 (>730 days) with OR=9999.
            _dec_row(
                certificate_number="stale-9999",
                postcode="E1 1AC",
                lodgement_date="2020-01-01",
                or_assessment_end_date="2019-12-01",
                current_operational_rating="9999",
                total_floor_area="1200",
            ),
        ]
    )

    blocks, _, _ = clean_dec_df(raw, as_of_date=date(2026, 11, 25))
    by_cert = {r["certificate_number"]: r for r in blocks.iter_rows(named=True)}

    assert by_cert["all-elec"]["total_co2_tonnes"] == pytest.approx(55.0)
    assert by_cert["all-elec"]["total_co2_kg"] == pytest.approx(55000.0)
    assert by_cert["all-elec"]["qa_all_electric"] is True
    assert by_cert["all-elec"]["qa_zero_or_missing_fuel"] is False
    assert by_cert["all-elec"]["qa_expired_cert"] is False

    assert by_cert["fake-a"]["qa_zero_or_missing_fuel"] is True
    assert by_cert["fake-a"]["qa_or_zero_fake_band_a"] is True

    assert by_cert["stale-9999"]["qa_expired_cert"] is True
    assert by_cert["stale-9999"]["qa_or_default_9999"] is True


def test_match_schools_tier1_guards_and_tier2_recovery() -> None:
    gias_raw = pl.DataFrame(
        [
            # Two schools sharing UPRN "999" at different postcodes (Tier 1 must skip).
            _gias_row(
                URN="1", EstablishmentName="Poplar A", UPRN="999", Postcode="E1 1AA"
            ),
            _gias_row(
                URN="2", EstablishmentName="Poplar B", UPRN="999", Postcode="E1 1AB"
            ),
            # Unique UPRN "111", but DEC postcode differs (must NOT match Tier 1).
            _gias_row(URN="3", EstablishmentName="LEA", UPRN="111", Postcode="E1 1RD"),
            # Multi-block school: block 1 matches Tier 1, block 2 lacks UPRN -> Tier 2.
            _gias_row(URN="4", EstablishmentName="Oak", UPRN="222", Postcode="E2 6PR"),
        ]
    )
    gias_df, _ = clean_gias_df(gias_raw, boroughs=["E09000030"])

    dec_raw = pl.DataFrame(
        [
            _dec_row(
                certificate_number="c-poplar-a",
                uprn="999",
                postcode="E1 1AA",
                address="Poplar A",
            ),
            _dec_row(
                certificate_number="c-wrong-pc",
                uprn="111",
                postcode="E1 0PT",
                address="Tower Hamlets College",
            ),
            _dec_row(
                certificate_number="c-oak-1",
                uprn="222",
                postcode="E2 6PR",
                address="Block 1 Oak",
                total_floor_area="2000",
            ),
            _dec_row(
                certificate_number="c-oak-2",
                uprn="",
                postcode="E2 6PR",
                address="Block 2 Oak",
                total_floor_area="1000",
            ),
        ]
    )
    dec_blocks, other_df, _ = clean_dec_df(dec_raw, as_of_date=date(2026, 11, 25))
    res = match_dec_to_gias(gias_df, dec_blocks, other_df)

    assert res.schools.height == 4
    by_urn = {r["urn"]: r for r in res.schools.iter_rows(named=True)}

    assert by_urn[1]["match_tier"] == "tier_2_postcode"
    assert by_urn[2]["qa_unmatched"] is True
    assert by_urn[3]["qa_unmatched"] is True
    assert by_urn[3]["qa_uprn_postcode_mismatch"] is True
    assert by_urn[4]["match_tier"] == "tier_1_and_2"
    assert by_urn[4]["n_dec_blocks"] == 2
    assert by_urn[4]["total_floor_area_m2"] == pytest.approx(3000.0)


def test_match_schools_tier3_disambiguates_and_quarantines_combined_cert() -> None:
    gias_raw = pl.DataFrame(
        [
            # Shared postcode E14 3EB with two distinct schools.
            _gias_row(
                URN="10",
                EstablishmentName="St Luke's Church of England Primary School",
                UPRN="501",
                Postcode="E14 3EB",
            ),
            _gias_row(
                URN="11",
                EstablishmentName="Canary Wharf Primary, Glenworth",
                UPRN="502",
                Postcode="E14 3EB",
            ),
            # Shared postcode E1 0EH with combined Infant & Junior certificate.
            _gias_row(
                URN="20",
                EstablishmentName="Blue Gate Fields Junior School",
                UPRN="601",
                Postcode="E1 0EH",
            ),
            _gias_row(
                URN="21",
                EstablishmentName="Blue Gate Fields Infants' School",
                UPRN="601",
                Postcode="E1 0EH",
            ),
        ]
    )
    gias_df, _ = clean_gias_df(gias_raw, boroughs=["E09000030"])

    dec_raw = pl.DataFrame(
        [
            # No UPRN so they fall through to Tier 3 name-token matching.
            _dec_row(
                certificate_number="c-luke",
                uprn="",
                postcode="E14 3EB",
                address="St. Lukes Primary School",
                total_floor_area="3000",
            ),
            _dec_row(
                certificate_number="c-glenworth",
                uprn="",
                postcode="E14 3EB",
                address="Canary Wharf College Glenworth",
                total_floor_area="1600",
            ),
            # Combined Infant & Junior cert on shared UPRN -> must quarantine.
            _dec_row(
                certificate_number="c-bgf",
                uprn="601",
                postcode="E1 0EH",
                address="Blue Gate Fields Infant & Junior School",
                total_floor_area="4500",
            ),
        ]
    )
    dec_blocks, other_df, _ = clean_dec_df(dec_raw, as_of_date=date(2026, 11, 25))
    res = match_dec_to_gias(gias_df, dec_blocks, other_df)

    assert res.schools["urn"].n_unique() == 4
    by_urn = {r["urn"]: r for r in res.schools.iter_rows(named=True)}

    assert by_urn[10]["match_tier"] == "tier_3_name_token"
    assert by_urn[10]["total_floor_area_m2"] == pytest.approx(3000.0)
    assert by_urn[11]["match_tier"] == "tier_3_name_token"
    assert by_urn[11]["total_floor_area_m2"] == pytest.approx(1600.0)

    assert by_urn[20]["match_tier"] == "quarantined_shared_site"
    assert by_urn[21]["match_tier"] == "quarantined_shared_site"
    assert res.quarantined_dec["qa_reason"].to_list() == [
        "shared_postcode_combined_cert"
    ]


def test_multi_block_intensity_converted_to_totals_before_summing() -> None:
    gias_df, _ = clean_gias_df(
        pl.DataFrame([_gias_row(URN="99", UPRN="900", Postcode="E3 3AA")]),
        boroughs=["E09000030"],
    )
    dec_raw = pl.DataFrame(
        [
            _dec_row(
                certificate_number="b1",
                uprn="900",
                postcode="E3 3AA",
                address="Block 1",
                total_floor_area="1000",
                annual_thermal_fuel_usage="100",
                annual_electrical_fuel_usage="0",
                heating_co2="19.4",
                electric_co2="0",
            ),
            _dec_row(
                certificate_number="b2",
                uprn="900",
                postcode="E3 3AA",
                address="Block 2",
                total_floor_area="3000",
                annual_thermal_fuel_usage="200",
                annual_electrical_fuel_usage="0",
                heating_co2="116.4",
                electric_co2="0",
            ),
        ]
    )

    dec_blocks, other_df, _ = clean_dec_df(dec_raw, as_of_date=date(2026, 11, 25))
    res = match_dec_to_gias(gias_df, dec_blocks, other_df)
    row = res.schools.row(0, named=True)

    # Weighted kWh/m2 = (1000*100 + 3000*200) / 4000 = 175.0 (NOT unweighted mean 150).
    assert row["total_floor_area_m2"] == pytest.approx(4000.0)
    assert row["total_kwh"] == pytest.approx(700000.0)
    assert row["kwh_per_m2"] == pytest.approx(175.0)
    assert row["qa_multi_block_summed"] is True


def test_public_school_benchmarks_excludes_licensed_ip_columns() -> None:
    gias_df, _ = clean_gias_df(
        pl.DataFrame(
            [
                _gias_row(URN="200", UPRN="901", Postcode="E3 3AA"),
                _gias_row(
                    URN="100",
                    EstablishmentName="First School",
                    UPRN="902",
                    Postcode="E3 3AB",
                ),
            ]
        ),
        boroughs=["E09000030"],
    )
    dec_raw = pl.DataFrame(
        [
            _dec_row(
                certificate_number="c-100",
                uprn="902",
                postcode="E3 3AB",
                address="First School",
            ),
            _dec_row(
                certificate_number="c-200",
                uprn="901",
                postcode="E3 3AA",
                address="Alpha Primary School",
            ),
        ]
    )
    dec_blocks, other_df, _ = clean_dec_df(dec_raw, as_of_date=date(2026, 11, 25))
    res = match_dec_to_gias(gias_df, dec_blocks, other_df)

    pub = build_public_school_benchmarks(res.schools)
    assert pub.columns == list(PUBLIC_SAFE_BENCHMARK_COLUMNS)
    assert FORBIDDEN_IP_COLUMNS.isdisjoint(pub.columns)
    assert pub["urn"].to_list() == [100, 200]


def test_public_school_benchmarks_rejects_duplicate_urn() -> None:
    gias_df, _ = clean_gias_df(
        pl.DataFrame([_gias_row(URN="100", UPRN="902", Postcode="E3 3AB")]),
        boroughs=["E09000030"],
    )
    dec_raw = pl.DataFrame(
        [
            _dec_row(
                certificate_number="c-100",
                uprn="902",
                postcode="E3 3AB",
                address="Alpha Primary School",
            )
        ]
    )
    dec_blocks, other_df, _ = clean_dec_df(dec_raw, as_of_date=date(2026, 11, 25))
    res = match_dec_to_gias(gias_df, dec_blocks, other_df)
    dup_schools = pl.concat([res.schools, res.schools], how="vertical")

    with pytest.raises(ValueError, match="Duplicate URNs"):
        build_public_school_benchmarks(dup_schools)


def test_build_qa_summary_borough_and_phase_summaries_and_export(
    tmp_path: Path,
) -> None:
    gias_df, gias_stats = clean_gias_df(
        pl.DataFrame(
            [
                _gias_row(URN="101", UPRN="911", Postcode="E1 1AA"),
                _gias_row(
                    URN="102",
                    EstablishmentName="Beta Secondary",
                    UPRN="912",
                    Postcode="E1 1AB",
                    **{"PhaseOfEducation (name)": "Secondary"},
                    NumberOfPupils="500",
                ),
            ]
        ),
        boroughs=["E09000030"],
    )
    dec_raw = pl.DataFrame(
        [
            _dec_row(
                certificate_number="c-101",
                uprn="911",
                postcode="E1 1AA",
                address="Alpha Primary School",
                total_floor_area="1400",
                annual_thermal_fuel_usage="100",
                annual_electrical_fuel_usage="40",
                heating_co2="27.16",
                electric_co2="30.8",
            ),
        ]
    )
    dec_blocks, other_df, dec_stats = clean_dec_df(
        dec_raw, boroughs=["E09000030"], as_of_date=date(2026, 11, 25)
    )
    res = match_dec_to_gias(gias_df, dec_blocks, other_df)

    qa = build_qa_summary("E09000030", gias_stats, dec_stats, res)
    qa_map = {(r["section"], r["metric"]): r["value"] for r in qa.iter_rows(named=True)}
    assert qa_map[("matching", "matched_schools")] == "1"
    assert qa_map[("matching", "unmatched_no_dec_schools")] == "1"
    assert qa_map[("matching", "match_rate_pct")] == "50.0"
    assert qa_map[("clean_medians", "n_clean_schools")] == "1"

    borough_df = build_borough_summary(res.schools)
    assert borough_df["n_state_schools"].item() == 2
    assert borough_df["n_matched"].item() == 1
    assert borough_df["match_pct"].item() == pytest.approx(50.0)

    phase_df = build_phase_summary(res.schools)
    assert set(phase_df["phase"].to_list()) == {"Primary", "Secondary"}

    bench_path, qa_path = export_public_csvs(
        processed_dir=tmp_path,
        scope_label="E09000030",
        gias_stats=gias_stats,
        dec_stats=dec_stats,
        result=res,
    )
    assert bench_path.exists()
    assert qa_path.exists()

    written_bench = pl.read_csv(bench_path)
    assert written_bench.height == 2
    assert FORBIDDEN_IP_COLUMNS.isdisjoint(written_bench.columns)
    written_qa = pl.read_csv(qa_path)
    assert written_qa.columns == ["section", "metric", "value"]
