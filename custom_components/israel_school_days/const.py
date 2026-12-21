"""Constants for Israel School Days."""

DOMAIN = "israel_school_days"

# The dataset is built from the Ministry of Education circulars by
# https://github.com/Amir-Yu/israel-school-days-data. GitHub Pages first, raw GitHub second.
DATASET_URLS: tuple[str, str] = (
    "https://amir-yu.github.io/israel-school-days-data/school-days.json",
    "https://raw.githubusercontent.com/Amir-Yu/israel-school-days-data/main/dist/school-days.json",
)
SCHEMA_VERSION = 1

CONF_CHILD_NAME = "child_name"
CONF_TRACK = "track"
CONF_LEVEL = "level"
CONF_DAYS_PER_WEEK = "days_per_week"
CONF_TIMETABLE = "timetable_calendar"
CONF_OBSERVES_FASTS = "observes_fasts"

TRACKS = ("state", "recognized")
LEVELS = ("kindergarten", "elementary", "middle", "high")
CONF_SCHOOL_URL = "school_url"
CONF_GROUPS = "groups"
