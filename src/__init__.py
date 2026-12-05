"""London Schools Energy Benchmark pipeline package."""

TOWER_HAMLETS_CODE = "E09000030"
WALTHAM_FOREST_CODE = "E09000031"

PILOT_BOROUGH_CODES: tuple[str, ...] = (
    WALTHAM_FOREST_CODE,
    TOWER_HAMLETS_CODE,
)

DEFAULT_GIAS_GLOB = "edubasealldata*.csv"
DEFAULT_DEC_GLOB = "certificates-[0-9][0-9][0-9][0-9].csv"
