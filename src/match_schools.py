"""3-tier matching cascade joining cleaned DEC buildings to GIAS school URNs.

Tiers:
1. Guarded exact UPRN match (`DEC.uprn == GIAS.uprn` for unique GIAS UPRNs where
   `DEC.postcode_norm == GIAS.postcode_norm`).
2. Single-school normalised postcode match (attaching remaining blocks at unique-
   postcode schools and summing multi-block campuses to one URN).
3. Shared-postcode name-token disambiguation or quarantine for ambiguous/combined
   certificates (`shared_postcode_combined_cert` or `shared_postcode_ambiguous`).
"""

import re
from dataclasses import dataclass
from datetime import date

import polars as pl

MIN_M2_PER_PUPIL = 3.0
MAX_M2_PER_PUPIL = 30.0
OTHER_BENCHMARK_ACTIVE_DAYS = 1461

PUBLIC_SAFE_BENCHMARK_COLUMNS: tuple[str, ...] = (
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
    "match_tier",
    "n_dec_blocks",
    "latest_lodgement_date",
    "oldest_lodgement_date",
    "total_floor_area_m2",
    "thermal_kwh",
    "electrical_kwh",
    "total_kwh",
    "heating_co2_tonnes",
    "electric_co2_tonnes",
    "total_co2_tonnes",
    "total_co2_kg",
    "renewables_co2_tonnes",
    "largest_block_rating_band",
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
    "qa_unmatched",
    "qa_shared_site_quarantined",
    "qa_multi_block_summed",
    "qa_shared_gias_uprn",
    "qa_uprn_postcode_mismatch",
    "qa_other_benchmark_blocks",
    "qa_expired_cert",
    "qa_missing_or_implausible_area",
    "qa_all_electric",
    "qa_zero_or_missing_fuel",
    "qa_or_zero_fake_band_a",
    "qa_or_default_9999",
    "qa_or_default_200",
)

_NAME_STOPWORDS: frozenset[str] = frozenset(
    {
        "school",
        "primary",
        "secondary",
        "academy",
        "college",
        "community",
        "voluntary",
        "aided",
        "controlled",
        "foundation",
        "church",
        "england",
        "cofe",
        "ce",
        "rc",
        "roman",
        "catholic",
        "free",
        "the",
        "of",
        "and",
        "for",
        "at",
        "in",
        "on",
        "a",
        "an",
        "london",
        "building",
        "block",
        "main",
        "road",
        "street",
        "lane",
        "avenue",
        "way",
        "close",
        "place",
        "square",
        "crescent",
        "park",
        "house",
        "trust",
        "centre",
        "center",
        "st",
        "saint",
        "unit",
        "annex",
        "annexe",
        "site",
        "new",
        "old",
        "north",
        "south",
        "east",
        "west",
    }
)


@dataclass(frozen=True)
class MatchResult:
    """Outputs of matching cleaned DEC blocks to open GIAS state schools."""

    schools: pl.DataFrame
    matched_blocks: pl.DataFrame
    quarantined_dec: pl.DataFrame
    unmatched_dec: pl.DataFrame
    uprn_postcode_mismatches: pl.DataFrame
    other_benchmark_hits: pl.DataFrame
    summary: dict[str, int | str]


def extract_name_tokens(text: str | None) -> set[str]:
    """Tokenise school or building names and strip generic stopwords."""
    if not text:
        return set()
    cleaned = text.lower().replace("'s", "").replace("\u2019s", "")
    raw_tokens = re.sub(r"[^a-z0-9]+", " ", cleaned).split()
    tokens: set[str] = set()
    for raw_tok in raw_tokens:
        if raw_tok in _NAME_STOPWORDS:
            continue
        tok = (
            raw_tok[:-1]
            if len(raw_tok) >= 4
            and raw_tok.endswith("s")
            and not raw_tok.endswith("ss")
            else raw_tok
        )
        if len(tok) <= 1 or tok in _NAME_STOPWORDS:
            continue
        tokens.add(tok)
    return tokens


def _empty_other_benchmark_df() -> pl.DataFrame:
    return pl.DataFrame(
        schema={
            "certificate_number": pl.String,
            "uprn": pl.String,
            "postcode_norm": pl.String,
            "main_benchmark_norm": pl.String,
            "lodgement_date": pl.Date,
            "total_floor_area": pl.Float64,
            "address_full": pl.String,
        }
    )


def _audit_uprn_postcode_mismatches(
    gias_df: pl.DataFrame,
    dec_blocks_df: pl.DataFrame,
    other_df: pl.DataFrame,
) -> pl.DataFrame:
    unique_uprn_gias = gias_df.filter(
        pl.col("uprn").is_not_null() & (pl.col("uprn_school_count") == 1)
    ).select(
        [
            "urn",
            "establishment_name",
            "uprn",
            pl.col("postcode_norm").alias("gias_postcode"),
        ]
    )

    combined_dec = pl.concat(
        [
            dec_blocks_df.select(
                [
                    "uprn",
                    "postcode_norm",
                    "main_benchmark_norm",
                    "lodgement_date",
                    "total_floor_area",
                ]
            ),
            other_df.select(
                [
                    "uprn",
                    "postcode_norm",
                    "main_benchmark_norm",
                    "lodgement_date",
                    "total_floor_area",
                ]
            ),
        ],
        how="vertical",
    ).filter(pl.col("uprn").is_not_null())

    return (
        unique_uprn_gias.join(combined_dec, on="uprn", how="inner")
        .filter(
            pl.col("postcode_norm").is_not_null()
            & pl.col("gias_postcode").is_not_null()
            & (pl.col("postcode_norm") != pl.col("gias_postcode"))
        )
        .rename({"postcode_norm": "dec_postcode"})
        .sort("lodgement_date", descending=True, nulls_last=True)
        .unique(
            subset=["urn", "dec_postcode", "main_benchmark_norm"],
            keep="first",
            maintain_order=True,
        )
        .select(
            [
                "urn",
                "establishment_name",
                "gias_postcode",
                "dec_postcode",
                "main_benchmark_norm",
                "lodgement_date",
                "total_floor_area",
            ]
        )
    )


def _audit_other_benchmark_blocks(
    gias_df: pl.DataFrame,
    other_df: pl.DataFrame,
    resolved_as_of: date,
) -> pl.DataFrame:
    recent_other = other_df.filter(
        pl.col("lodgement_date").is_not_null()
        & (
            (pl.lit(resolved_as_of) - pl.col("lodgement_date")).dt.total_days()
            <= OTHER_BENCHMARK_ACTIVE_DAYS
        )
    )
    if recent_other.height == 0:
        return pl.DataFrame(
            schema={
                "urn": pl.Int64,
                "establishment_name": pl.String,
                "certificate_number": pl.String,
                "main_benchmark_norm": pl.String,
                "lodgement_date": pl.Date,
                "total_floor_area": pl.Float64,
                "address_full": pl.String,
            }
        )

    unique_uprn_gias = gias_df.filter(
        pl.col("uprn").is_not_null() & (pl.col("uprn_school_count") == 1)
    ).select(["urn", "establishment_name", "uprn", "postcode_norm"])

    by_uprn = (
        recent_other.filter(pl.col("uprn").is_not_null())
        .join(
            unique_uprn_gias,
            on=["uprn", "postcode_norm"],
            how="inner",
        )
        .select(
            [
                "urn",
                "establishment_name",
                "certificate_number",
                "main_benchmark_norm",
                "lodgement_date",
                "total_floor_area",
                "address_full",
            ]
        )
    )

    single_pc_gias = gias_df.filter(
        pl.col("postcode_norm").is_not_null() & (pl.col("postcode_school_count") == 1)
    ).select(["urn", "establishment_name", "postcode_norm"])

    by_uni_campus_pc = (
        recent_other.filter(pl.col("main_benchmark_norm") == "university campus")
        .join(single_pc_gias, on="postcode_norm", how="inner")
        .select(
            [
                "urn",
                "establishment_name",
                "certificate_number",
                "main_benchmark_norm",
                "lodgement_date",
                "total_floor_area",
                "address_full",
            ]
        )
    )

    return (
        pl.concat([by_uprn, by_uni_campus_pc], how="vertical")
        .sort("lodgement_date", descending=True, nulls_last=True)
        .unique(
            subset=["urn", "certificate_number"],
            keep="first",
            maintain_order=True,
        )
    )


def _disambiguate_shared_postcodes(
    remaining_dec: pl.DataFrame,
    gias_df: pl.DataFrame,
) -> tuple[pl.DataFrame, pl.DataFrame, pl.DataFrame]:
    shared_gias = gias_df.filter(
        pl.col("postcode_norm").is_not_null() & (pl.col("postcode_school_count") > 1)
    )
    shared_postcodes = set(shared_gias["postcode_norm"].to_list())

    at_shared_pc = remaining_dec.filter(pl.col("postcode_norm").is_in(shared_postcodes))
    unmatched_other = remaining_dec.filter(
        ~pl.col("postcode_norm").is_in(shared_postcodes)
    ).with_columns(pl.lit("no_open_state_school_at_postcode").alias("qa_reason"))

    candidates_by_pc: dict[str, list[tuple[int, set[str]]]] = {}
    for row in shared_gias.select(
        ["postcode_norm", "urn", "establishment_name"]
    ).iter_rows(named=True):
        pc = row["postcode_norm"]
        candidates_by_pc.setdefault(pc, []).append(
            (int(row["urn"]), extract_name_tokens(row["establishment_name"]))
        )

    matched_rows: list[dict[str, object]] = []
    quarantined_rows: list[dict[str, object]] = []

    for row in at_shared_pc.iter_rows(named=True):
        pc = row["postcode_norm"]
        candidates = candidates_by_pc.get(pc, [])
        block_tokens = extract_name_tokens(row.get("address_full"))

        has_both_ij_block = "infant" in block_tokens and "junior" in block_tokens
        cand_has_infant = any("infant" in toks for _, toks in candidates)
        cand_has_junior = any("junior" in toks for _, toks in candidates)

        if has_both_ij_block and cand_has_infant and cand_has_junior:
            q_row = dict(row)
            q_row["qa_reason"] = "shared_postcode_combined_cert"
            quarantined_rows.append(q_row)
            continue

        scored = sorted(
            ((len(block_tokens & toks), urn) for urn, toks in candidates),
            reverse=True,
        )
        is_unique_winner = (
            scored
            and scored[0][0] >= 1
            and (len(scored) == 1 or scored[0][0] > scored[1][0])
        )
        if is_unique_winner:
            m_row = dict(row)
            m_row["urn"] = scored[0][1]
            m_row["block_match_tier"] = "tier_3_name_token"
            matched_rows.append(m_row)
        else:
            q_row = dict(row)
            q_row["qa_reason"] = "shared_postcode_ambiguous"
            quarantined_rows.append(q_row)

    matched_schema = {
        **remaining_dec.schema,
        "urn": pl.Int64,
        "block_match_tier": pl.String,
    }
    quarantined_schema = {**remaining_dec.schema, "qa_reason": pl.String}

    tier3_matched = (
        pl.DataFrame(matched_rows, schema=matched_schema)
        if matched_rows
        else pl.DataFrame(schema=matched_schema)
    )
    quarantined_df = (
        pl.DataFrame(quarantined_rows, schema=quarantined_schema)
        if quarantined_rows
        else pl.DataFrame(schema=quarantined_schema)
    )
    return tier3_matched, quarantined_df, unmatched_other


def match_dec_to_gias(
    gias_df: pl.DataFrame,
    dec_blocks_df: pl.DataFrame,
    other_benchmark_df: pl.DataFrame | None = None,
    as_of_date: date | None = None,
) -> MatchResult:
    """Run the 3-tier matching cascade and aggregate blocks to school URNs."""
    other_df = (
        other_benchmark_df
        if other_benchmark_df is not None
        else _empty_other_benchmark_df()
    )
    max_lodge = (
        dec_blocks_df["lodgement_date"].max() if dec_blocks_df.height > 0 else None
    )
    resolved_as_of = as_of_date or (
        max_lodge if isinstance(max_lodge, date) else date.today()
    )

    uprn_pc_mismatches = _audit_uprn_postcode_mismatches(
        gias_df=gias_df,
        dec_blocks_df=dec_blocks_df,
        other_df=other_df,
    )
    other_hits = _audit_other_benchmark_blocks(
        gias_df=gias_df,
        other_df=other_df,
        resolved_as_of=resolved_as_of,
    )

    # Tier 1: unique GIAS UPRN AND matching normalised postcode.
    tier1_gias = gias_df.filter(
        pl.col("uprn").is_not_null() & (pl.col("uprn_school_count") == 1)
    ).select(["urn", "uprn", "postcode_norm"])

    tier1_matched = (
        dec_blocks_df.filter(
            pl.col("uprn").is_not_null() & pl.col("postcode_norm").is_not_null()
        )
        .join(tier1_gias, on=["uprn", "postcode_norm"], how="inner")
        .with_columns(pl.lit("tier_1_uprn").alias("block_match_tier"))
    )

    # Tier 2: remaining blocks at single-school postcodes (also attaches blocks
    # missing a UPRN to a school whose main block matched in Tier 1).
    after_t1 = dec_blocks_df.join(
        tier1_matched.select("certificate_number"),
        on="certificate_number",
        how="anti",
    )
    tier2_gias = gias_df.filter(
        pl.col("postcode_norm").is_not_null() & (pl.col("postcode_school_count") == 1)
    ).select(["urn", "postcode_norm"])

    tier2_matched = after_t1.join(
        tier2_gias, on="postcode_norm", how="inner"
    ).with_columns(pl.lit("tier_2_postcode").alias("block_match_tier"))

    # Tier 3: shared-postcode name-token disambiguation or quarantine.
    after_t2 = after_t1.join(
        tier2_matched.select("certificate_number"),
        on="certificate_number",
        how="anti",
    )
    tier3_matched, quarantined_dec, unmatched_dec = _disambiguate_shared_postcodes(
        remaining_dec=after_t2,
        gias_df=gias_df,
    )

    common_cols = [*dec_blocks_df.columns, "urn", "block_match_tier"]
    matched_blocks = pl.concat(
        [
            tier1_matched.select(common_cols),
            tier2_matched.select(common_cols),
            tier3_matched.select(common_cols),
        ],
        how="vertical",
    )

    # School-level aggregation (1 row per GIAS URN).
    valid_or_expr = (
        pl.col("current_operational_rating").is_not_null()
        & ~pl.col("current_operational_rating").is_in([0.0, 9999.0])
        & pl.col("total_floor_area").is_not_null()
        & (pl.col("total_floor_area") > 0)
    )
    or_num = (
        pl.when(valid_or_expr)
        .then(pl.col("current_operational_rating") * pl.col("total_floor_area"))
        .otherwise(0.0)
    )
    or_den = pl.when(valid_or_expr).then(pl.col("total_floor_area")).otherwise(0.0)

    agg_blocks = (
        matched_blocks.sort("total_floor_area", descending=True, nulls_last=True)
        .group_by("urn")
        .agg(
            [
                pl.len().cast(pl.Int64).alias("n_dec_blocks"),
                pl.col("block_match_tier").unique().sort().alias("_tiers"),
                pl.col("lodgement_date").max().alias("latest_lodgement_date"),
                pl.col("lodgement_date").min().alias("oldest_lodgement_date"),
                pl.col("total_floor_area").sum().alias("total_floor_area_m2"),
                pl.col("thermal_kwh").sum().alias("thermal_kwh"),
                pl.col("electrical_kwh").sum().alias("electrical_kwh"),
                pl.col("total_kwh").sum().alias("total_kwh"),
                pl.col("heating_co2").sum().alias("heating_co2_tonnes"),
                pl.col("electric_co2").sum().alias("electric_co2_tonnes"),
                pl.col("total_co2_tonnes").sum().alias("total_co2_tonnes"),
                pl.col("total_co2_kg").sum().alias("total_co2_kg"),
                pl.col("renewables_co2")
                .fill_null(0.0)
                .sum()
                .alias("renewables_co2_tonnes"),
                pl.col("operational_rating_band")
                .first()
                .alias("largest_block_rating_band"),
                or_num.sum().alias("_or_num"),
                or_den.sum().alias("_or_den"),
                pl.col("qa_expired_cert").any().alias("qa_expired_cert"),
                pl.col("qa_all_electric").all().alias("qa_all_electric"),
                pl.col("qa_zero_or_missing_fuel")
                .any()
                .alias("qa_zero_or_missing_fuel"),
                pl.col("qa_or_zero_fake_band_a").any().alias("qa_or_zero_fake_band_a"),
                pl.col("qa_or_default_9999").any().alias("qa_or_default_9999"),
                pl.col("qa_or_default_200").any().alias("qa_or_default_200"),
            ]
        )
        .with_columns(
            [
                pl.when(
                    pl.col("_tiers").list.contains("tier_1_uprn")
                    & pl.col("_tiers").list.contains("tier_2_postcode")
                )
                .then(pl.lit("tier_1_and_2"))
                .otherwise(pl.col("_tiers").list.first())
                .alias("match_tier"),
                pl.when(pl.col("_or_den") > 0)
                .then(pl.col("_or_num") / pl.col("_or_den"))
                .otherwise(None)
                .alias("area_weighted_or"),
            ]
        )
        .drop(["_tiers", "_or_num", "_or_den"])
    )

    quarantined_pcs = set(quarantined_dec["postcode_norm"].drop_nulls().to_list())
    mismatch_urns = set(uprn_pc_mismatches["urn"].to_list())
    other_counts = other_hits.group_by("urn").agg(
        pl.len().cast(pl.Int64).alias("qa_other_benchmark_blocks")
    )

    schools = (
        gias_df.join(agg_blocks, on="urn", how="left")
        .join(other_counts, on="urn", how="left")
        .with_columns(
            [
                pl.col("n_dec_blocks").fill_null(0),
                pl.col("qa_other_benchmark_blocks").fill_null(0),
                pl.col("qa_expired_cert").fill_null(False),
                pl.col("qa_all_electric").fill_null(False),
                pl.col("qa_zero_or_missing_fuel").fill_null(False),
                pl.col("qa_or_zero_fake_band_a").fill_null(False),
                pl.col("qa_or_default_9999").fill_null(False),
                pl.col("qa_or_default_200").fill_null(False),
                pl.col("urn").is_in(mismatch_urns).alias("qa_uprn_postcode_mismatch"),
            ]
        )
        .with_columns(
            (
                (pl.col("n_dec_blocks") == 0)
                & pl.col("postcode_norm").is_in(quarantined_pcs)
            ).alias("qa_shared_site_quarantined")
        )
        .with_columns(
            pl.when(pl.col("n_dec_blocks") > 0)
            .then(pl.col("match_tier"))
            .when(pl.col("qa_shared_site_quarantined"))
            .then(pl.lit("quarantined_shared_site"))
            .otherwise(pl.lit("unmatched"))
            .alias("match_tier")
        )
        .with_columns(
            [
                pl.when(
                    (pl.col("n_dec_blocks") > 0)
                    & pl.col("pupils").is_not_null()
                    & (pl.col("pupils") > 0)
                )
                .then(pl.col("total_floor_area_m2") / pl.col("pupils"))
                .otherwise(None)
                .alias("m2_per_pupil"),
                pl.when(
                    (pl.col("n_dec_blocks") > 0)
                    & pl.col("total_floor_area_m2").is_not_null()
                    & (pl.col("total_floor_area_m2") > 0)
                )
                .then(pl.col("total_kwh") / pl.col("total_floor_area_m2"))
                .otherwise(None)
                .alias("kwh_per_m2"),
                pl.when(
                    (pl.col("n_dec_blocks") > 0)
                    & pl.col("total_floor_area_m2").is_not_null()
                    & (pl.col("total_floor_area_m2") > 0)
                )
                .then(pl.col("thermal_kwh") / pl.col("total_floor_area_m2"))
                .otherwise(None)
                .alias("thermal_kwh_per_m2"),
                pl.when(
                    (pl.col("n_dec_blocks") > 0)
                    & pl.col("total_floor_area_m2").is_not_null()
                    & (pl.col("total_floor_area_m2") > 0)
                )
                .then(pl.col("electrical_kwh") / pl.col("total_floor_area_m2"))
                .otherwise(None)
                .alias("electrical_kwh_per_m2"),
                pl.when(
                    (pl.col("n_dec_blocks") > 0)
                    & pl.col("pupils").is_not_null()
                    & (pl.col("pupils") > 0)
                )
                .then(pl.col("total_kwh") / pl.col("pupils"))
                .otherwise(None)
                .alias("kwh_per_pupil"),
                pl.when(
                    (pl.col("n_dec_blocks") > 0)
                    & pl.col("total_floor_area_m2").is_not_null()
                    & (pl.col("total_floor_area_m2") > 0)
                )
                .then(pl.col("total_co2_kg") / pl.col("total_floor_area_m2"))
                .otherwise(None)
                .alias("co2_kg_per_m2"),
                pl.when(
                    (pl.col("n_dec_blocks") > 0)
                    & pl.col("pupils").is_not_null()
                    & (pl.col("pupils") > 0)
                )
                .then(pl.col("total_co2_kg") / pl.col("pupils"))
                .otherwise(None)
                .alias("co2_kg_per_pupil"),
                pl.when(
                    (pl.col("n_dec_blocks") > 0)
                    & pl.col("total_kwh").is_not_null()
                    & (pl.col("total_kwh") > 0)
                )
                .then((pl.col("thermal_kwh") / pl.col("total_kwh")) * 100.0)
                .otherwise(None)
                .alias("thermal_share_pct"),
                pl.when(
                    (pl.col("n_dec_blocks") > 0)
                    & pl.col("total_kwh").is_not_null()
                    & (pl.col("total_kwh") > 0)
                )
                .then((pl.col("electrical_kwh") / pl.col("total_kwh")) * 100.0)
                .otherwise(None)
                .alias("electrical_share_pct"),
                pl.when(
                    (pl.col("n_dec_blocks") > 0)
                    & pl.col("electrical_kwh").is_not_null()
                    & (pl.col("electrical_kwh") > 0)
                )
                .then(
                    (pl.col("electric_co2_tonnes") * 1000.0) / pl.col("electrical_kwh")
                )
                .otherwise(None)
                .alias("implied_elec_kg_co2_per_kwh"),
            ]
        )
        .with_columns(
            [
                (pl.col("n_dec_blocks") == 0).alias("qa_unmatched"),
                (pl.col("n_dec_blocks") > 1).alias("qa_multi_block_summed"),
                (pl.col("uprn_school_count") > 1).alias("qa_shared_gias_uprn"),
                (
                    (pl.col("n_dec_blocks") > 0)
                    & (
                        pl.col("total_floor_area_m2").is_null()
                        | (pl.col("total_floor_area_m2") <= 0)
                        | pl.col("m2_per_pupil").is_null()
                        | (pl.col("m2_per_pupil") < MIN_M2_PER_PUPIL)
                        | (pl.col("m2_per_pupil") > MAX_M2_PER_PUPIL)
                    )
                ).alias("qa_missing_or_implausible_area"),
            ]
        )
    )

    matched_schools = schools.filter(pl.col("n_dec_blocks") > 0)
    summary: dict[str, int | str] = {
        "as_of_date": resolved_as_of.isoformat(),
        "total_state_schools": schools.height,
        "matched_schools": matched_schools.height,
        "tier1_blocks": tier1_matched.height,
        "tier2_blocks": tier2_matched.height,
        "tier3_blocks": tier3_matched.height,
        "quarantined_blocks": quarantined_dec.height,
        "unmatched_blocks": unmatched_dec.height,
        "quarantined_schools": int(schools["qa_shared_site_quarantined"].sum()),
        "unmatched_schools": int(schools["qa_unmatched"].sum()),
        "multi_block_schools": int(schools["qa_multi_block_summed"].sum()),
        "qa_expired_cert_schools": int(schools["qa_expired_cert"].sum()),
        "qa_implausible_area_schools": int(
            schools["qa_missing_or_implausible_area"].sum()
        ),
        "qa_all_electric_schools": int(schools["qa_all_electric"].sum()),
        "qa_zero_or_missing_fuel_schools": int(
            schools["qa_zero_or_missing_fuel"].sum()
        ),
        "qa_or_zero_fake_band_a_schools": int(schools["qa_or_zero_fake_band_a"].sum()),
        "qa_or_default_9999_schools": int(schools["qa_or_default_9999"].sum()),
        "qa_or_default_200_schools": int(schools["qa_or_default_200"].sum()),
        "qa_uprn_postcode_mismatch_schools": int(
            schools["qa_uprn_postcode_mismatch"].sum()
        ),
        "qa_other_benchmark_schools": int(
            schools.filter(pl.col("qa_other_benchmark_blocks") > 0).height
        ),
    }

    return MatchResult(
        schools=schools,
        matched_blocks=matched_blocks,
        quarantined_dec=quarantined_dec,
        unmatched_dec=unmatched_dec,
        uprn_postcode_mismatches=uprn_pc_mismatches,
        other_benchmark_hits=other_hits,
        summary=summary,
    )
