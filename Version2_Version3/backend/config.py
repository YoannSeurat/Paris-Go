import os


def _parse_positive_int_env(var_name: str, default: int) -> int:
    raw = os.environ.get(var_name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
        return value if value > 0 else default
    except ValueError:
        return default


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(BASE_DIR)
DATA_DIR = os.path.join(PROJECT_DIR, "data")
VERSIONS_DIR = os.path.join(DATA_DIR, "versions")
ACTIVE_VERSION_FILE = os.path.join(DATA_DIR, "active_version.json")
BUNDLE_META_FILENAME = "bundle_meta.json"

GTFS_URL = "https://eu.ftp.opendatasoft.com/stif/GTFS/IDFM-gtfs.zip"
PRIM_STOP_MONITORING_URL = "https://prim.iledefrance-mobilites.fr/marketplace/stop-monitoring"

API_ENV_PATH = os.path.join(BASE_DIR, "api.env")
API_KEY_ENV_VAR = "IDFM_API_KEY"

FILES_TO_LOAD = ["stops.txt", "routes.txt", "trips.txt", "stop_times.txt", "transfers.txt"]
OPTIONAL_FILES_TO_LOAD = ["calendar.txt", "calendar_dates.txt"]
CACHE_META_FILE = os.path.join(DATA_DIR, "gtfs_meta.json")
GRAPH_PICKLE = os.path.join(DATA_DIR, "transit_graph.pkl")
GRAPH_META = os.path.join(DATA_DIR, "transit_graph_meta.json")
SCHEDULE_DB = os.path.join(DATA_DIR, "schedule.db")
SCHEDULE_DB_META = os.path.join(DATA_DIR, "schedule_db_meta.json")

DEFAULT_PREBUILT_DATA_URL = (
    "https://github.com/YoannSeurat/Paris-Go/releases/download/"
    "gtfs-data-latest/paris-go-data.tar.gz"
)
PREBUILT_DATA_URL = os.environ.get("PREBUILT_DATA_URL", DEFAULT_PREBUILT_DATA_URL).strip()
PREBUILT_REQUIRED_FILES = (
    "transit_graph.pkl",
    "schedule.db",
    "routes.csv",
    "stops.csv",
)
PREBUILT_BUNDLE_FILES = (
    "transit_graph.pkl",
    "transit_graph_meta.json",
    "schedule.db",
    "schedule_db_meta.json",
    "gtfs_meta.json",
    "routes.csv",
    "stops.csv",
    "calendar.csv",
    "calendar_dates.csv",
)
GTFS_REFRESH_ENABLED = (
    os.environ.get("GTFS_REFRESH_ENABLED", "true").strip().lower()
    not in ("0", "false", "no", "off", "disabled")
)
GTFS_REFRESH_INTERVAL_SECONDS = _parse_positive_int_env(
    "GTFS_REFRESH_INTERVAL_SECONDS",
    24 * 60 * 60,
)
GTFS_REFRESH_CHECK_TIMEOUT_SECONDS = _parse_positive_int_env(
    "GTFS_REFRESH_CHECK_TIMEOUT_SECONDS",
    15,
)
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
ENABLE_API_DOCS = (
    os.environ.get("ENABLE_API_DOCS", "false").strip().lower()
    in ("1", "true", "yes", "on")
)
ACCEPTED_ROUTE_TYPES = {1, 2, 12}
# Pour route_type 2 (train), seuls les RER A–E sont conservés.
# Les Transiliens (H, J, K, L, N, P, R, U, V) et TER sont exclus.
RER_SHORT_NAMES = {"A", "B", "C", "D", "E"}

CACHE_FALLBACK_MESSAGE = "  Téléchargement échoué — utilisation du cache existant."
DEFAULT_TRANSFER_TIME = 120

TEST_STOP_ID = "STIF:StopPoint:Q:463079:"


def load_api_key() -> str:
    api_key = os.environ.get(API_KEY_ENV_VAR, "").strip()
    if api_key:
        return api_key

    try:
        with open(API_ENV_PATH, "r", encoding="utf-8") as file_handle:
            return file_handle.readline().strip()
    except FileNotFoundError:
        return ""


API_KEY = load_api_key()