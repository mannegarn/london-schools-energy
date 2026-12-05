"""Clean and filter the DfE Get Information About Schools (GIAS) register.

Pipeline responsibilities:
- Filter to open London schools (`GOR (name) == 'London'` and open statuses),
  excluding overseas establishments registered to London admin postcodes.
- Restrict to the explicit 22-type state-funded school allow-list and tag each school
  with `school_category` (`Mainstream`, `Special`, `PRU/AP`, `Nursery`, `16-19/UTC`).
- Compute London-wide `uprn_school_count` and `postcode_school_count` before
  filtering to target boroughs so shared UPRNs/postcodes are always flagged.
"""

from collections.abc import Sequence
from pathlib import Path

import polars as pl

from src import DEFAULT_GIAS_GLOB
from src.clean_dec import normalise_postcode

OPEN_STATUSES: tuple[str, ...] = ("Open", "Open, but proposed to close")

NURSERY_TYPES: tuple[str, ...] = ("Local authority nursery school",)
SPECIAL_TYPES: tuple[str, ...] = (
    "Community special school",
    "Foundation special school",
    "Academy special converter",
    "Academy special sponsor led",
    "Free schools special",
)
PRU_AP_TYPES: tuple[str, ...] = (
    "Pupil referral unit",
    "Academy alternative provision converter",
    "Academy alternative provision sponsor led",
    "Free schools alternative provision",
)
SIXTEEN_TO_19_UTC_TYPES: tuple[str, ...] = (
    "Academy 16-19 converter",
    "Academy 16 to 19 sponsor led",
    "Free schools 16 to 19",
    "University technical college",
    "Studio schools",
)
MAINSTREAM_TYPES: tuple[str, ...] = (
    "Community school",
    "Voluntary aided school",
    "Voluntary controlled school",
    "Foundation school",
    "Academy converter",
    "Academy sponsor led",
    "Free schools",
)

STATE_ESTABLISHMENT_TYPES: tuple[str, ...] = (
    MAINSTREAM_TYPES
    + NURSERY_TYPES
    + SPECIAL_TYPES
    + PRU_AP_TYPES
    + SIXTEEN_TO_19_UTC_TYPES
)

GIAS_REQUIRED_COLUMNS: tuple[str, ...] = (
    "URN",
    "EstablishmentName",
    "EstablishmentStatus (name)",
    "TypeOfEstablishment (name)",
    "PhaseOfEducation (name)",
    "GOR (name)",
    "DistrictAdministrative (code)",
    "DistrictAdministrative (name)",
    "LA (name)",
    "NumberOfPupils",
    "Postcode",
    "UPRN",
)


def _clean_str(expr: pl.Expr) -> pl.Expr:
    trimmed = expr.cast(pl.String).str.strip_chars()
    return pl.when(trimmed.is_null() | (trimmed == "")).then(None).otherwise(trimmed)


def find_latest_gias_path(raw_dir: Path) -> Path:
    """Return the latest GIAS CSV path under `raw_dir`."""
    files = sorted(raw_dir.glob(DEFAULT_GIAS_GLOB))
    if not files:
        msg = f"No GIAS files matching {DEFAULT_GIAS_GLOB} in {raw_dir}"
        raise FileNotFoundError(msg)
    return files[-1]


def clean_gias_df(
    raw: pl.DataFrame,
    boroughs: Sequence[str] | None = None,
) -> tuple[pl.DataFrame, dict[str, int]]:
    """Clean GIAS data to open London state-funded schools."""
    london_open = raw.with_columns(
        [
            _clean_str(pl.col("GOR (name)")).alias("gor_name"),
            _clean_str(pl.col("EstablishmentStatus (name)")).alias(
                "establishment_status"
            ),
            _clean_str(pl.col("DistrictAdministrative (code)")).alias("borough_code"),
            _clean_str(pl.col("DistrictAdministrative (name)")).alias("borough_name"),
            _clean_str(pl.col("LA (name)")).alias("la_name"),
            _clean_str(pl.col("TypeOfEstablishment (name)")).alias(
                "establishment_type"
            ),
            _clean_str(pl.col("PhaseOfEducation (name)")).alias("phase"),
            _clean_str(pl.col("EstablishmentName")).alias("establishment_name"),
            _clean_str(pl.col("UPRN")).alias("uprn"),
            normalise_postcode(pl.col("Postcode")).alias("postcode_norm"),
            _clean_str(pl.col("URN")).cast(pl.Int64, strict=False).alias("urn"),
            _clean_str(pl.col("NumberOfPupils"))
            .cast(pl.Int64, strict=False)
            .alias("pupils"),
        ]
    ).filter(
        (pl.col("gor_name") == "London")
        & pl.col("establishment_status").is_in(list(OPEN_STATUSES))
    )

    non_e09_london_open = london_open.filter(
        pl.col("borough_code").is_null()
        | ~pl.col("borough_code").str.starts_with("E09")
    )

    london_e09 = london_open.filter(pl.col("borough_code").str.starts_with("E09"))

    london_state = london_e09.filter(
        pl.col("establishment_type").is_in(list(STATE_ESTABLISHMENT_TYPES))
    ).with_columns(
        pl.when(pl.col("establishment_type").is_in(list(NURSERY_TYPES)))
        .then(pl.lit("Nursery"))
        .when(pl.col("establishment_type").is_in(list(SPECIAL_TYPES)))
        .then(pl.lit("Special"))
        .when(pl.col("establishment_type").is_in(list(PRU_AP_TYPES)))
        .then(pl.lit("PRU/AP"))
        .when(pl.col("establishment_type").is_in(list(SIXTEEN_TO_19_UTC_TYPES)))
        .then(pl.lit("16-19/UTC"))
        .otherwise(pl.lit("Mainstream"))
        .alias("school_category")
    )

    # Compute multiplicity across ALL London open state schools before borough filter.
    london_state = london_state.with_columns(
        [
            pl.when(pl.col("uprn").is_not_null())
            .then(pl.len().over("uprn"))
            .otherwise(pl.lit(0, dtype=pl.UInt32))
            .cast(pl.Int64)
            .alias("uprn_school_count"),
            pl.when(pl.col("postcode_norm").is_not_null())
            .then(pl.len().over("postcode_norm"))
            .otherwise(pl.lit(0, dtype=pl.UInt32))
            .cast(pl.Int64)
            .alias("postcode_school_count"),
        ]
    )

    if boroughs:
        borough_list = list(boroughs)
        in_scope_all = london_e09.filter(pl.col("borough_code").is_in(borough_list))
        scoped = london_state.filter(pl.col("borough_code").is_in(borough_list))
    else:
        in_scope_all = london_e09
        scoped = london_state

    result = scoped.select(
        [
            "urn",
            "establishment_name",
            "establishment_status",
            "establishment_type",
            "school_category",
            "phase",
            "borough_code",
            "borough_name",
            "la_name",
            "pupils",
            "postcode_norm",
            "uprn",
            "uprn_school_count",
            "postcode_school_count",
        ]
    )

    shared_uprn_groups = (
        result.filter(pl.col("uprn").is_not_null() & (pl.col("uprn_school_count") > 1))
        .select("uprn")
        .n_unique()
    )
    shared_pc_groups = (
        result.filter(
            pl.col("postcode_norm").is_not_null()
            & (pl.col("postcode_school_count") > 1)
        )
        .select("postcode_norm")
        .n_unique()
    )

    stats: dict[str, int] = {
        "raw_rows": raw.height,
        "london_open_rows": london_open.height,
        "non_e09_london_open_rows": non_e09_london_open.height,
        "in_scope_open_all_types": in_scope_all.height,
        "excluded_non_state": in_scope_all.height - result.height,
        "state_schools": result.height,
        "missing_uprn": int(result["uprn"].is_null().sum()),
        "missing_postcode": int(result["postcode_norm"].is_null().sum()),
        "missing_or_zero_pupils": int(
            (result["pupils"].is_null() | (result["pupils"] <= 0)).sum()
        ),
        "shared_uprn_groups": shared_uprn_groups,
        "shared_uprn_schools": int(
            result.filter(pl.col("uprn_school_count") > 1).height
        ),
        "shared_postcode_groups": shared_pc_groups,
        "shared_postcode_schools": int(
            result.filter(pl.col("postcode_school_count") > 1).height
        ),
    }
    return result, stats


def load_and_clean_gias(
    gias_path: Path,
    boroughs: Sequence[str] | None = None,
) -> tuple[pl.DataFrame, dict[str, int]]:
    """Read GIAS CSV with Windows-1252-safe encoding and clean state schools."""
    raw = pl.read_csv(
        gias_path,
        columns=list(GIAS_REQUIRED_COLUMNS),
        encoding="latin1",
        infer_schema_length=0,
        null_values=[""],
    )
    return clean_gias_df(raw, boroughs=boroughs)
