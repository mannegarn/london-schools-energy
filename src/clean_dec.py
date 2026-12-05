"""Clean and deduplicate Display Energy Certificate (DEC) records.

Pipeline responsibilities:
- Filter to London local authority codes (`E09...`) and optional borough codes.
- Split out school-benchmark records (`schools and seasonal public buildings`) while
  retaining deduplicated other-benchmark records for QA audit checks.
- Deduplicate school blocks in 3 stages (without `BUILDING_REFERENCE_NUMBER`):
  1. Latest assessment per `(postcode_norm, address_norm)` using assessment end date
     and `lodgement_datetime` to handle same-day re-lodgements.
  2. Postcode-level recency window (400 days), plus 10-year rescue for `<= 1,000 m2`
     blocks per Regulation 14 of SI 2012/3118.
  3. Collapse early-renewal spelling drift sharing `(postcode_norm, total_floor_area)`
     on different lodgement dates while keeping same-day twin blocks.
- Convert intensity fields (`kWh/m2/yr`) to building totals (`kWh/yr`) before summing
  blocks, and compute CO2 totals (`heating_co2 + electric_co2` in tonnes/yr).
- Flag stale certificates, all-electric vs missing fuel, and default/zero ratings.
"""

from collections.abc import Sequence
from datetime import date
from pathlib import Path

import polars as pl

from src import DEFAULT_DEC_GLOB

SCHOOL_BENCHMARK = "schools and seasonal public buildings"
LARGE_BUILDING_THRESHOLD_M2 = 1000.0
LARGE_BUILDING_STALE_DAYS = 730
SMALL_BUILDING_STALE_DAYS = 3653
ACTIVE_CYCLE_WINDOW_DAYS = 400
SMALL_BLOCK_RESCUE_DAYS = 3653

DEC_REQUIRED_COLUMNS: tuple[str, ...] = (
    "certificate_number",
    "address",
    "address1",
    "address2",
    "address3",
    "postcode",
    "local_authority",
    "property_type",
    "main_benchmark",
    "main_heating_fuel",
    "lodgement_date",
    "lodgement_datetime",
    "or_assessment_end_date",
    "total_floor_area",
    "annual_thermal_fuel_usage",
    "annual_electrical_fuel_usage",
    "heating_co2",
    "electric_co2",
    "renewables_co2",
    "current_operational_rating",
    "operational_rating_band",
    "uprn",
    "uprn_source",
)


def normalise_postcode(expr: pl.Expr) -> pl.Expr:
    """Uppercase, strip, map empty to null, and space before the 3-char inward code."""
    cleaned = (
        expr.cast(pl.String)
        .str.strip_chars()
        .str.to_uppercase()
        .str.replace_all(r"\s+", "")
    )
    return (
        pl.when(cleaned.is_null() | (cleaned == ""))
        .then(None)
        .when(cleaned.str.len_chars() >= 5)
        .then(
            cleaned.str.slice(0, cleaned.str.len_chars() - 3)
            + " "
            + cleaned.str.slice(-3, 3)
        )
        .otherwise(cleaned)
    )


def normalise_address(expr: pl.Expr) -> pl.Expr:
    """Lowercase alphanumeric address key for building-level deduplication."""
    cleaned = (
        expr.cast(pl.String)
        .str.to_lowercase()
        .str.replace_all(r"[^a-z0-9]+", " ")
        .str.strip_chars()
    )
    return pl.when(cleaned.is_null() | (cleaned == "")).then(None).otherwise(cleaned)


def _clean_str(expr: pl.Expr) -> pl.Expr:
    trimmed = expr.cast(pl.String).str.strip_chars()
    return pl.when(trimmed.is_null() | (trimmed == "")).then(None).otherwise(trimmed)


def clean_dec_df(
    raw: pl.DataFrame,
    boroughs: Sequence[str] | None = None,
    as_of_date: date | None = None,
) -> tuple[pl.DataFrame, pl.DataFrame, dict[str, int | str]]:
    """Clean and deduplicate an in-memory DEC DataFrame."""
    df = raw.with_columns(
        _clean_str(pl.col("local_authority")).alias("local_authority")
    ).filter(pl.col("local_authority").str.starts_with("E09"))

    if boroughs:
        df = df.filter(pl.col("local_authority").is_in(list(boroughs)))

    address_parts = pl.concat_str(
        [
            _clean_str(pl.col("address1")),
            _clean_str(pl.col("address2")),
            _clean_str(pl.col("address3")),
        ],
        separator=", ",
        ignore_nulls=True,
    )
    df = df.with_columns(
        [
            _clean_str(pl.col("certificate_number")).alias("certificate_number"),
            _clean_str(pl.col("uprn")).alias("uprn"),
            _clean_str(pl.col("uprn_source")).alias("uprn_source"),
            normalise_postcode(pl.col("postcode")).alias("postcode_norm"),
            _clean_str(pl.col("main_benchmark"))
            .str.to_lowercase()
            .alias("main_benchmark_norm"),
            _clean_str(pl.col("property_type")).alias("property_type"),
            _clean_str(pl.col("main_heating_fuel")).alias("main_heating_fuel"),
            _clean_str(pl.col("operational_rating_band")).alias(
                "operational_rating_band"
            ),
            pl.coalesce([_clean_str(pl.col("address")), address_parts]).alias(
                "address_full"
            ),
            _clean_str(pl.col("lodgement_date"))
            .str.to_date("%Y-%m-%d", strict=False)
            .alias("lodgement_date"),
            _clean_str(pl.col("lodgement_datetime")).alias("lodgement_datetime"),
            _clean_str(pl.col("or_assessment_end_date"))
            .str.to_date("%Y-%m-%d", strict=False)
            .alias("or_assessment_end_date"),
            pl.col("total_floor_area")
            .cast(pl.Float64, strict=False)
            .alias("total_floor_area"),
            pl.col("annual_thermal_fuel_usage")
            .cast(pl.Float64, strict=False)
            .alias("annual_thermal_fuel_usage"),
            pl.col("annual_electrical_fuel_usage")
            .cast(pl.Float64, strict=False)
            .alias("annual_electrical_fuel_usage"),
            pl.col("heating_co2").cast(pl.Float64, strict=False).alias("heating_co2"),
            pl.col("electric_co2").cast(pl.Float64, strict=False).alias("electric_co2"),
            pl.col("renewables_co2")
            .cast(pl.Float64, strict=False)
            .alias("renewables_co2"),
            pl.col("current_operational_rating")
            .cast(pl.Float64, strict=False)
            .alias("current_operational_rating"),
        ]
    ).with_columns(normalise_address(pl.col("address_full")).alias("address_norm"))

    max_lodge = df["lodgement_date"].max() if df.height > 0 else None
    resolved_as_of = as_of_date or (
        max_lodge if isinstance(max_lodge, date) else date.today()
    )

    sort_cols = [
        "or_assessment_end_date",
        "lodgement_date",
        "lodgement_datetime",
        "certificate_number",
    ]

    other_benchmark_df = (
        df.filter(
            pl.col("main_benchmark_norm").is_null()
            | (pl.col("main_benchmark_norm") != SCHOOL_BENCHMARK)
        )
        .sort(sort_cols, descending=True, nulls_last=True)
        .unique(
            subset=["postcode_norm", "address_norm"],
            keep="first",
            maintain_order=True,
        )
        .select(
            [
                "certificate_number",
                "uprn",
                "postcode_norm",
                "main_benchmark_norm",
                "lodgement_date",
                "total_floor_area",
                "address_full",
            ]
        )
    )

    school_raw = df.filter(pl.col("main_benchmark_norm") == SCHOOL_BENCHMARK)

    stage1 = school_raw.sort(sort_cols, descending=True, nulls_last=True).unique(
        subset=["postcode_norm", "address_norm"],
        keep="first",
        maintain_order=True,
    )

    stage1_with_window = stage1.with_columns(
        pl.col("lodgement_date")
        .max()
        .over("postcode_norm")
        .alias("pc_max_lodgement_date")
    ).with_columns(
        (pl.col("pc_max_lodgement_date") - pl.col("lodgement_date"))
        .dt.total_days()
        .alias("days_behind_pc")
    )

    in_annual_window = pl.col("days_behind_pc") <= ACTIVE_CYCLE_WINDOW_DAYS
    rescued_small = (
        (pl.col("days_behind_pc") > ACTIVE_CYCLE_WINDOW_DAYS)
        & (pl.col("days_behind_pc") <= SMALL_BLOCK_RESCUE_DAYS)
        & pl.col("total_floor_area").is_not_null()
        & (pl.col("total_floor_area") <= LARGE_BUILDING_THRESHOLD_M2)
    )

    stage2 = stage1_with_window.filter(in_annual_window | rescued_small)
    rescued_count = stage2.filter(rescued_small).height

    stage2_with_area_max = stage2.with_columns(
        pl.when(
            pl.col("total_floor_area").is_not_null() & (pl.col("total_floor_area") > 0)
        )
        .then(
            pl.col("lodgement_date").max().over(["postcode_norm", "total_floor_area"])
        )
        .otherwise(None)
        .alias("area_max_lodgement_date")
    )

    stage3 = stage2_with_area_max.filter(
        pl.col("total_floor_area").is_null()
        | (pl.col("total_floor_area") <= 0)
        | (pl.col("lodgement_date") == pl.col("area_max_lodgement_date"))
    )

    is_all_electric = (
        (pl.col("annual_thermal_fuel_usage") == 0)
        & (pl.col("annual_electrical_fuel_usage") > 0)
        & pl.col("main_heating_fuel")
        .fill_null("")
        .str.to_lowercase()
        .str.contains("electric")
    )

    blocks = stage3.with_columns(
        [
            (pl.col("annual_thermal_fuel_usage") * pl.col("total_floor_area")).alias(
                "thermal_kwh"
            ),
            (pl.col("annual_electrical_fuel_usage") * pl.col("total_floor_area")).alias(
                "electrical_kwh"
            ),
            (
                (pl.col("annual_thermal_fuel_usage") * pl.col("total_floor_area"))
                + (pl.col("annual_electrical_fuel_usage") * pl.col("total_floor_area"))
            ).alias("total_kwh"),
            (pl.col("heating_co2") + pl.col("electric_co2")).alias("total_co2_tonnes"),
            ((pl.col("heating_co2") + pl.col("electric_co2")) * 1000.0).alias(
                "total_co2_kg"
            ),
            (pl.lit(resolved_as_of) - pl.col("lodgement_date"))
            .dt.total_days()
            .alias("cert_age_days"),
            is_all_electric.alias("qa_all_electric"),
        ]
    ).with_columns(
        [
            (
                (
                    (pl.col("total_floor_area") > LARGE_BUILDING_THRESHOLD_M2)
                    & (pl.col("cert_age_days") > LARGE_BUILDING_STALE_DAYS)
                )
                | (
                    (pl.col("total_floor_area") <= LARGE_BUILDING_THRESHOLD_M2)
                    & (pl.col("cert_age_days") > SMALL_BUILDING_STALE_DAYS)
                )
            ).alias("qa_expired_cert"),
            (
                pl.col("annual_electrical_fuel_usage").is_null()
                | (pl.col("annual_electrical_fuel_usage") <= 0)
                | (
                    (
                        pl.col("annual_thermal_fuel_usage").is_null()
                        | (pl.col("annual_thermal_fuel_usage") <= 0)
                    )
                    & ~pl.col("qa_all_electric")
                )
            ).alias("qa_zero_or_missing_fuel"),
            (pl.col("current_operational_rating") == 0).alias("qa_or_zero_fake_band_a"),
            (pl.col("current_operational_rating") == 9999).alias("qa_or_default_9999"),
            (pl.col("current_operational_rating") == 200).alias("qa_or_default_200"),
        ]
    )

    stats: dict[str, int | str] = {
        "as_of_date": resolved_as_of.isoformat(),
        "all_dec_rows_in_scope": df.height,
        "school_raw_rows": school_raw.height,
        "school_raw_null_uprn": int(school_raw["uprn"].is_null().sum()),
        "stage1_addr_dedup_rows": stage1.height,
        "stage2_window_rows": stage2.height,
        "stage2_rescued_small_blocks": rescued_count,
        "stage3_final_blocks": blocks.height,
        "stage3_spelling_drift_dropped": stage2.height - blocks.height,
        "other_benchmark_dedup_rows": other_benchmark_df.height,
    }
    return blocks, other_benchmark_df, stats


def load_and_clean_dec(
    dec_dir: Path,
    boroughs: Sequence[str] | None = None,
    as_of_date: date | None = None,
) -> tuple[pl.DataFrame, pl.DataFrame, dict[str, int | str]]:
    """Scan annual DEC CSVs, filter to London/boroughs, and clean."""
    files = sorted(dec_dir.glob(DEFAULT_DEC_GLOB))
    if not files:
        msg = f"No DEC certificate files matching {DEFAULT_DEC_GLOB} in {dec_dir}"
        raise FileNotFoundError(msg)

    lf = (
        pl.scan_csv(
            files,
            infer_schema_length=0,
            null_values=[""],
        )
        .select(list(DEC_REQUIRED_COLUMNS))
        .with_columns(_clean_str(pl.col("local_authority")).alias("local_authority"))
        .filter(pl.col("local_authority").str.starts_with("E09"))
    )

    if boroughs:
        lf = lf.filter(pl.col("local_authority").is_in(list(boroughs)))

    raw = lf.collect()
    return clean_dec_df(raw, boroughs=boroughs, as_of_date=as_of_date)
