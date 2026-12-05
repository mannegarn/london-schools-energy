"""CLI runner for cleaning, matching, and printing school energy summaries."""

import argparse
from pathlib import Path

import polars as pl

from src import TOWER_HAMLETS_CODE
from src.benchmarks import (
    build_phase_summary,
    clean_benchmark_filter,
    export_public_csvs,
)
from src.clean_dec import load_and_clean_dec
from src.clean_gias import find_latest_gias_path, load_and_clean_gias
from src.match_schools import MatchResult, match_dec_to_gias


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the London Schools Energy DEC + GIAS pipeline."
    )
    parser.add_argument(
        "--boroughs",
        nargs="+",
        default=[TOWER_HAMLETS_CODE],
        help="London borough codes to filter (default: E09000030 Tower Hamlets).",
    )
    parser.add_argument(
        "--all-london",
        action="store_true",
        help="Run across all 33 London boroughs instead of --boroughs.",
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=Path("data/raw"),
        help="Directory containing GIAS CSV and display-csv/ folder.",
    )
    parser.add_argument(
        "--processed-dir",
        type=Path,
        default=Path("data/processed"),
        help="Output directory for public-safe CSV exports.",
    )
    parser.add_argument(
        "--export",
        action="store_true",
        help="Write school_benchmarks.csv and qa_summary.csv to --processed-dir.",
    )
    parser.add_argument(
        "--show-details",
        action="store_true",
        help="Print unmatched, quarantined, and QA inspection rows to stdout.",
    )
    return parser


def _print_summary(
    scope_label: str,
    gias_stats: dict[str, int],
    dec_stats: dict[str, int | str],
    result: MatchResult,
) -> None:
    schools = result.schools
    clean_bench = schools.filter(clean_benchmark_filter())

    print(f"=== Scope: {scope_label} (as_of_date={dec_stats['as_of_date']}) ===")
    print(
        f"GIAS open state schools: {gias_stats['state_schools']} "
        f"(excluded non-state: {gias_stats['excluded_non_state']}, "
        f"non-E09 London open skipped: {gias_stats['non_e09_london_open_rows']})"
    )
    print(
        f"  Missing UPRN: {gias_stats['missing_uprn']} | "
        f"Missing postcode: {gias_stats['missing_postcode']} | "
        f"Missing/0 pupils: {gias_stats['missing_or_zero_pupils']}"
    )
    print(
        f"  Shared GIAS UPRNs: {gias_stats['shared_uprn_groups']} groups "
        f"({gias_stats['shared_uprn_schools']} schools) | "
        f"Shared postcodes: {gias_stats['shared_postcode_groups']} groups "
        f"({gias_stats['shared_postcode_schools']} schools)"
    )

    print("\nGIAS by category and phase:")
    cat_phase = (
        schools.group_by(["school_category", "phase"])
        .len()
        .sort(["school_category", "len"], descending=[False, True])
    )
    for row in cat_phase.iter_rows(named=True):
        print(f"  {row['school_category']} | {row['phase']}: {row['len']}")

    print("\nDEC cleaning funnel:")
    print(
        f"  Raw school-benchmark rows: {dec_stats['school_raw_rows']} "
        f"(null UPRN: {dec_stats['school_raw_null_uprn']})"
    )
    print(
        f"  Stage 1 (latest per postcode + address): "
        f"{dec_stats['stage1_addr_dedup_rows']}"
    )
    print(
        f"  Stage 2 (400d cycle + 10yr <=1000m2 rescue): "
        f"{dec_stats['stage2_window_rows']} "
        f"(rescued: {dec_stats['stage2_rescued_small_blocks']})"
    )
    print(
        f"  Stage 3 (after spelling-drift area collapse): "
        f"{dec_stats['stage3_final_blocks']} "
        f"(dropped: {dec_stats['stage3_spelling_drift_dropped']})"
    )

    s = result.summary
    quarantined = int(s["quarantined_schools"])
    total_unmatched = int(s["unmatched_schools"])
    no_dec = total_unmatched - quarantined
    print("\nMatching summary:")
    print(
        f"  Matched schools: {s['matched_schools']} / {s['total_state_schools']} | "
        f"Total without match: {total_unmatched} "
        f"(quarantined: {quarantined}, no-DEC: {no_dec})"
    )
    print(
        f"  Blocks matched: T1={s['tier1_blocks']}, T2={s['tier2_blocks']}, "
        f"T3={s['tier3_blocks']} | "
        f"Quarantined blocks: {s['quarantined_blocks']} | "
        f"Unmatched blocks: {s['unmatched_blocks']}"
    )
    for row in (
        schools.group_by("match_tier")
        .len()
        .sort("len", descending=True)
        .iter_rows(named=True)
    ):
        print(f"  match_tier={row['match_tier']}: {row['len']}")

    print("\nQA flags (school counts):")
    print(
        f"  qa_multi_block_summed: {s['multi_block_schools']} | "
        f"qa_expired_cert: {s['qa_expired_cert_schools']} | "
        f"qa_missing_or_implausible_area: {s['qa_implausible_area_schools']}"
    )
    print(
        f"  qa_all_electric: {s['qa_all_electric_schools']} | "
        f"qa_zero_or_missing_fuel: {s['qa_zero_or_missing_fuel_schools']}"
    )
    print(
        f"  qa_or_zero_fake_band_a: {s['qa_or_zero_fake_band_a_schools']} | "
        f"qa_or_default_9999: {s['qa_or_default_9999_schools']} | "
        f"qa_or_default_200: {s['qa_or_default_200_schools']}"
    )
    print(
        f"  qa_uprn_postcode_mismatch: {s['qa_uprn_postcode_mismatch_schools']} | "
        f"qa_other_benchmark_blocks>0: {s['qa_other_benchmark_schools']}"
    )

    print(
        f"\nQuick medians across {clean_bench.height} clean matched schools "
        "(valid area + positive energy):"
    )
    if clean_bench.height > 0:
        med_kwh_m2 = clean_bench["kwh_per_m2"].median()
        med_kwh_pupil = clean_bench["kwh_per_pupil"].median()
        med_co2_m2 = clean_bench["co2_kg_per_m2"].median()
        med_therm_pct = clean_bench["thermal_share_pct"].median()
        med_elec_ef = clean_bench["implied_elec_kg_co2_per_kwh"].median()
        print(
            f"  Median kWh/m2/yr: {med_kwh_m2:.1f} | "
            f"Median kWh/pupil/yr: {med_kwh_pupil:.0f} | "
            f"Median kgCO2/m2/yr: {med_co2_m2:.1f}"
        )
        print(
            f"  Median thermal share: {med_therm_pct:.1f}% | "
            f"Implied grid electricity factor: {med_elec_ef:.3f} kg CO2/kWh"
        )

        phase_df = build_phase_summary(schools).filter(
            (pl.col("school_category") == "Mainstream")
            & (pl.col("n_clean_benchmarked") > 0)
        )
        if phase_df.height > 0:
            print("\nMainstream phase medians (clean matched):")
            for row in phase_df.iter_rows(named=True):
                print(
                    f"  {row['phase']} (n={row['n_clean_benchmarked']}): "
                    f"{row['median_kwh_per_m2']} kWh/m2 | "
                    f"{row['median_kwh_per_pupil']:.0f} kWh/pupil | "
                    f"{row['median_co2_kg_per_m2']} kgCO2/m2 | "
                    f"{row['median_thermal_share_pct']}% thermal"
                )


def _print_details(result: MatchResult) -> None:
    schools = result.schools
    with pl.Config(tbl_rows=40, tbl_width_chars=220, fmt_str_lengths=45):
        print("\n--- Unmatched & Quarantined Schools ---")
        print(
            schools.filter(pl.col("qa_unmatched"))
            .select(
                [
                    "urn",
                    "establishment_name",
                    "school_category",
                    "phase",
                    "match_tier",
                    "qa_uprn_postcode_mismatch",
                    "qa_other_benchmark_blocks",
                ]
            )
            .sort("urn")
        )
        print("\n--- Implausible Area or Zero/Missing Fuel or OR=0/9999 ---")
        print(
            schools.filter(
                pl.col("qa_missing_or_implausible_area")
                | pl.col("qa_zero_or_missing_fuel")
                | pl.col("qa_or_zero_fake_band_a")
                | pl.col("qa_or_default_9999")
            )
            .select(
                [
                    "urn",
                    "establishment_name",
                    "school_category",
                    "n_dec_blocks",
                    "total_floor_area_m2",
                    "m2_per_pupil",
                    "kwh_per_m2",
                    "qa_zero_or_missing_fuel",
                    "qa_or_zero_fake_band_a",
                    "qa_or_default_9999",
                ]
            )
            .sort("urn")
        )
        print("\n--- UPRN-Postcode Mismatches ---")
        print(result.uprn_postcode_mismatches)
        print("\n--- Other-Benchmark Active Blocks at Matched Schools ---")
        print(result.other_benchmark_hits)


def main() -> None:
    args = _build_parser().parse_args()
    boroughs = None if args.all_london else args.boroughs
    scope_label = "All London (E09...)" if boroughs is None else ", ".join(boroughs)

    gias_path = find_latest_gias_path(args.raw_dir)
    gias_df, gias_stats = load_and_clean_gias(gias_path, boroughs=boroughs)
    dec_blocks_df, other_df, dec_stats = load_and_clean_dec(
        args.raw_dir / "display-csv",
        boroughs=boroughs,
    )
    result = match_dec_to_gias(
        gias_df=gias_df,
        dec_blocks_df=dec_blocks_df,
        other_benchmark_df=other_df,
    )

    _print_summary(scope_label, gias_stats, dec_stats, result)
    if args.show_details:
        _print_details(result)

    if args.export:
        benchmarks_path, qa_path = export_public_csvs(
            processed_dir=args.processed_dir,
            scope_label=scope_label,
            gias_stats=gias_stats,
            dec_stats=dec_stats,
            result=result,
        )
        print(
            f"\nExported public-safe CSVs (no addresses, postcodes, or UPRNs): "
            f"{benchmarks_path} ({result.schools.height} rows) and {qa_path}"
        )
    else:
        print(
            "\nNo files written to data/processed/ "
            "(pass --export to write public CSVs)."
        )


if __name__ == "__main__":
    main()
