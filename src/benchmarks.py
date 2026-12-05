"""Compute school-level energy and carbon benchmarks and public-safe exports."""

from pathlib import Path

import polars as pl

from src.match_schools import (
    MAX_M2_PER_PUPIL,
    MIN_M2_PER_PUPIL,
    PUBLIC_SAFE_BENCHMARK_COLUMNS,
    MatchResult,
)

FORBIDDEN_IP_COLUMNS: frozenset[str] = frozenset(
    {
        "uprn",
        "postcode",
        "postcode_norm",
        "address",
        "address1",
        "address2",
        "address3",
        "address_full",
        "address_norm",
        "street",
        "posttown",
    }
)

_FLOAT_ROUND_COLS: tuple[str, ...] = (
    "total_floor_area_m2",
    "thermal_kwh",
    "electrical_kwh",
    "total_kwh",
    "heating_co2_tonnes",
    "electric_co2_tonnes",
    "total_co2_tonnes",
    "total_co2_kg",
    "renewables_co2_tonnes",
    "area_weighted_or",
    "m2_per_pupil",
    "kwh_per_m2",
    "thermal_kwh_per_m2",
    "electrical_kwh_per_m2",
    "kwh_per_pupil",
    "co2_kg_per_m2",
    "co2_kg_per_pupil",
    "thermal_share_pct",
    "electrical_share_pct",
)


def clean_benchmark_filter() -> pl.Expr:
    """Filter expression for matched schools with valid area and positive energy."""
    return (
        (pl.col("n_dec_blocks") > 0)
        & ~pl.col("qa_missing_or_implausible_area")
        & ~pl.col("qa_zero_or_missing_fuel")
        & pl.col("total_kwh").is_not_null()
        & (pl.col("total_kwh") > 0)
    )


def build_public_school_benchmarks(schools_df: pl.DataFrame) -> pl.DataFrame:
    """Return a licensing-safe school-level DataFrame sorted by URN."""
    overlap = FORBIDDEN_IP_COLUMNS.intersection(PUBLIC_SAFE_BENCHMARK_COLUMNS)
    if overlap:
        msg = f"Forbidden Royal Mail / OS IP columns configured: {sorted(overlap)}"
        raise ValueError(msg)

    if schools_df["urn"].n_unique() != schools_df.height:
        msg = "Duplicate URNs found in school-level benchmark table."
        raise ValueError(msg)

    round_exprs = [
        pl.col(col).round(2).alias(col)
        for col in _FLOAT_ROUND_COLS
        if col in PUBLIC_SAFE_BENCHMARK_COLUMNS
    ]

    return (
        schools_df.select(list(PUBLIC_SAFE_BENCHMARK_COLUMNS))
        .with_columns(round_exprs)
        .sort("urn")
    )


def _fmt_float(value: object, decimals: int) -> str:
    if isinstance(value, int | float):
        return f"{float(value):.{decimals}f}"
    return "null"


def build_qa_summary(
    scope_label: str,
    gias_stats: dict[str, int],
    dec_stats: dict[str, int | str],
    result: MatchResult,
) -> pl.DataFrame:
    """Build a tidy section/metric/value QA and benchmark summary table."""
    schools = result.schools
    rows: list[tuple[str, str, str]] = [
        ("meta", "scope", scope_label),
        ("meta", "as_of_date", str(dec_stats["as_of_date"])),
        ("meta", "unique_boroughs", str(schools["borough_code"].n_unique())),
    ]

    for key, val in gias_stats.items():
        rows.append(("gias", key, str(val)))

    for key, val in dec_stats.items():
        if key == "as_of_date":
            continue
        rows.append(("dec_funnel", key, str(val)))

    for key, val in result.summary.items():
        if key == "as_of_date":
            continue
        rows.append(("matching", key, str(val)))

    total_schools = int(result.summary["total_state_schools"])
    matched_schools = int(result.summary["matched_schools"])
    quarantined_schools = int(result.summary["quarantined_schools"])
    unmatched_total = int(result.summary["unmatched_schools"])
    no_dec_schools = unmatched_total - quarantined_schools
    match_rate_pct = (
        round((matched_schools / total_schools) * 100.0, 1) if total_schools else 0.0
    )
    rows.append(("matching", "unmatched_no_dec_schools", str(no_dec_schools)))
    rows.append(("matching", "match_rate_pct", f"{match_rate_pct:.1f}"))

    imp = schools.filter(pl.col("qa_missing_or_implausible_area"))
    missing_pupils = imp.filter(pl.col("m2_per_pupil").is_null()).height
    below_min = imp.filter(pl.col("m2_per_pupil") < MIN_M2_PER_PUPIL).height
    above_max = imp.filter(pl.col("m2_per_pupil") > MAX_M2_PER_PUPIL).height
    above_non_main = imp.filter(
        (pl.col("m2_per_pupil") > MAX_M2_PER_PUPIL)
        & (pl.col("school_category") != "Mainstream")
    ).height
    rows.extend(
        [
            ("qa_area_breakdown", "missing_or_zero_pupils", str(missing_pupils)),
            ("qa_area_breakdown", "below_3_m2_per_pupil", str(below_min)),
            ("qa_area_breakdown", "above_30_m2_per_pupil", str(above_max)),
            ("qa_area_breakdown", "above_30_non_mainstream", str(above_non_main)),
        ]
    )

    clean = schools.filter(clean_benchmark_filter())
    rows.extend(
        [
            ("clean_medians", "n_clean_schools", str(clean.height)),
            (
                "clean_medians",
                "median_kwh_per_m2",
                _fmt_float(clean["kwh_per_m2"].median(), 1),
            ),
            (
                "clean_medians",
                "median_kwh_per_pupil",
                _fmt_float(clean["kwh_per_pupil"].median(), 0),
            ),
            (
                "clean_medians",
                "median_co2_kg_per_m2",
                _fmt_float(clean["co2_kg_per_m2"].median(), 1),
            ),
            (
                "clean_medians",
                "median_co2_kg_per_pupil",
                _fmt_float(clean["co2_kg_per_pupil"].median(), 0),
            ),
            (
                "clean_medians",
                "median_thermal_share_pct",
                _fmt_float(clean["thermal_share_pct"].median(), 1),
            ),
            (
                "clean_medians",
                "median_m2_per_pupil",
                _fmt_float(clean["m2_per_pupil"].median(), 1),
            ),
            (
                "clean_medians",
                "implied_elec_kg_co2_per_kwh",
                _fmt_float(clean["implied_elec_kg_co2_per_kwh"].median(), 3),
            ),
        ]
    )

    return pl.DataFrame(
        {
            "section": [r[0] for r in rows],
            "metric": [r[1] for r in rows],
            "value": [r[2] for r in rows],
        },
        schema={"section": pl.String, "metric": pl.String, "value": pl.String},
    )


def _clean_median_aggs() -> list[pl.Expr]:
    clean_cond = clean_benchmark_filter()
    return [
        pl.col("kwh_per_m2")
        .filter(clean_cond)
        .median()
        .round(1)
        .alias("median_kwh_per_m2"),
        pl.col("kwh_per_pupil")
        .filter(clean_cond)
        .median()
        .round(0)
        .alias("median_kwh_per_pupil"),
        pl.col("co2_kg_per_m2")
        .filter(clean_cond)
        .median()
        .round(1)
        .alias("median_co2_kg_per_m2"),
        pl.col("co2_kg_per_pupil")
        .filter(clean_cond)
        .median()
        .round(0)
        .alias("median_co2_kg_per_pupil"),
        pl.col("thermal_share_pct")
        .filter(clean_cond)
        .median()
        .round(1)
        .alias("median_thermal_share_pct"),
        pl.col("m2_per_pupil")
        .filter(clean_cond)
        .median()
        .round(1)
        .alias("median_m2_per_pupil"),
    ]


def build_borough_summary(schools_df: pl.DataFrame) -> pl.DataFrame:
    """Aggregate coverage, QA counts, and clean medians by London borough."""
    clean_cond = clean_benchmark_filter()
    return (
        schools_df.group_by(["borough_code", "borough_name"])
        .agg(
            [
                pl.len().cast(pl.Int64).alias("n_state_schools"),
                (pl.col("n_dec_blocks") > 0).sum().cast(pl.Int64).alias("n_matched"),
                ((pl.col("n_dec_blocks") > 0).mean() * 100.0)
                .round(1)
                .alias("match_pct"),
                pl.col("qa_shared_site_quarantined")
                .sum()
                .cast(pl.Int64)
                .alias("n_quarantined"),
                ((pl.col("n_dec_blocks") == 0) & ~pl.col("qa_shared_site_quarantined"))
                .sum()
                .cast(pl.Int64)
                .alias("n_unmatched_no_dec"),
                clean_cond.sum().cast(pl.Int64).alias("n_clean_benchmarked"),
                pl.col("qa_multi_block_summed")
                .sum()
                .cast(pl.Int64)
                .alias("n_multi_block"),
                pl.col("qa_expired_cert").sum().cast(pl.Int64).alias("n_expired"),
                *_clean_median_aggs(),
            ]
        )
        .sort("borough_name")
    )


def build_phase_summary(schools_df: pl.DataFrame) -> pl.DataFrame:
    """Aggregate coverage and clean medians by school_category and phase."""
    clean_cond = clean_benchmark_filter()
    return (
        schools_df.group_by(["school_category", "phase"])
        .agg(
            [
                pl.len().cast(pl.Int64).alias("n_state_schools"),
                (pl.col("n_dec_blocks") > 0).sum().cast(pl.Int64).alias("n_matched"),
                clean_cond.sum().cast(pl.Int64).alias("n_clean_benchmarked"),
                *_clean_median_aggs(),
            ]
        )
        .sort(["school_category", "n_state_schools"], descending=[False, True])
    )


def export_public_csvs(
    processed_dir: Path,
    scope_label: str,
    gias_stats: dict[str, int],
    dec_stats: dict[str, int | str],
    result: MatchResult,
) -> tuple[Path, Path]:
    """Write public-safe school_benchmarks.csv and qa_summary.csv."""
    processed_dir.mkdir(parents=True, exist_ok=True)
    benchmarks_df = build_public_school_benchmarks(result.schools)
    qa_df = build_qa_summary(
        scope_label=scope_label,
        gias_stats=gias_stats,
        dec_stats=dec_stats,
        result=result,
    )

    benchmarks_path = processed_dir / "school_benchmarks.csv"
    qa_summary_path = processed_dir / "qa_summary.csv"
    benchmarks_df.write_csv(benchmarks_path)
    qa_df.write_csv(qa_summary_path)
    return benchmarks_path, qa_summary_path
