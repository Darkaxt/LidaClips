import json
import logging
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from typing import Mapping


EMPTY_ENV_OVERRIDES = {"sync_schedule", "sync_artist_allowlist"}
LOGGER = logging.getLogger(__name__)


@dataclass
class Settings:
    lidarr_address: str = "http://192.168.1.2:8686"
    lidarr_api_key: str = ""
    lidarr_api_timeout: float = 120.0
    navidrome_address: str = ""
    navidrome_user: str = ""
    navidrome_token_or_password: str = ""
    thread_limit: int = 1
    sleep_interval: float = 0.0
    sync_schedule: list[int] = None
    sync_artist_allowlist: list[str] = None
    max_targets_per_run: int = 25
    download_enabled: bool = False
    clip_output_mode: str = "clips_lane"
    clip_output_path: str = "/lidaclips/clips"
    staging_path: str = "/lidaclips/staging"
    minimum_clip_score: float = 75.0
    minimum_fallback_score: float = 60.0
    upgrade_min_score_delta: float = 10.0
    max_resolution: int = 1080
    preferred_container: str = "mp4"
    api_key: str = ""
    search_limit: int = 10
    ytdlp_binary: str = ""
    youtube_po_provider: str = "off"
    youtube_po_provider_url: str = "http://lidaclips-pot:4416"
    youtube_player_clients: list[str] = None
    youtube_enable_hls_fallback: bool = True
    youtube_proxy_url: str = ""
    socketio_allowed_origins: list[str] = None
    catalog_exclude_paths: list[str] = None
    catalog_legacy_paths: list[str] = None

    def __post_init__(self):
        if self.sync_schedule is None:
            self.sync_schedule = []
        if self.sync_artist_allowlist is None:
            self.sync_artist_allowlist = []
        if self.youtube_player_clients is None:
            self.youtube_player_clients = ["mweb", "default"]
        if self.socketio_allowed_origins is None:
            self.socketio_allowed_origins = []
        if self.catalog_exclude_paths is None:
            self.catalog_exclude_paths = []
        if self.catalog_legacy_paths is None:
            self.catalog_legacy_paths = []

    @classmethod
    def load(cls, config_folder: str = "config", environ: Mapping[str, str] | None = None) -> "Settings":
        environ = dict(os.environ if environ is None else environ)
        os.makedirs(config_folder, exist_ok=True)
        config_path = os.path.join(config_folder, "settings_config.json")
        data = asdict(cls())

        if os.path.exists(config_path):
            try:
                with open(config_path, "r", encoding="utf-8") as handle:
                    loaded = json.load(handle)
                if not isinstance(loaded, dict):
                    raise ValueError("settings config must contain a JSON object")
            except (json.JSONDecodeError, ValueError) as exc:
                LOGGER.warning("Ignoring invalid settings config %s: %s", config_path, exc)
            else:
                for key, value in loaded.items():
                    if key in data:
                        data[key] = value

        for key in list(data):
            if key in environ and (environ[key] != "" or key in EMPTY_ENV_OVERRIDES):
                data[key] = cls._coerce_value(key, environ[key])
            upper_key = key.upper()
            if upper_key in environ and (environ[upper_key] != "" or key in EMPTY_ENV_OVERRIDES):
                data[key] = cls._coerce_value(key, environ[upper_key])

        data["sync_schedule"] = cls.parse_sync_schedule(data.get("sync_schedule", []))
        data["sync_artist_allowlist"] = cls.parse_csv_list(data.get("sync_artist_allowlist", []))
        data["youtube_player_clients"] = cls.parse_csv_list(data.get("youtube_player_clients", ["mweb", "default"]))
        data["socketio_allowed_origins"] = cls.parse_csv_list(data.get("socketio_allowed_origins", []))
        data["catalog_exclude_paths"] = cls.parse_csv_list(data.get("catalog_exclude_paths", []))
        data["catalog_legacy_paths"] = cls.parse_csv_list(data.get("catalog_legacy_paths", []))
        if not data["youtube_player_clients"]:
            data["youtube_player_clients"] = ["mweb", "default"]
        data["thread_limit"] = int(data["thread_limit"])
        data["search_limit"] = int(data["search_limit"])
        data["max_targets_per_run"] = int(data["max_targets_per_run"])
        data["max_resolution"] = int(data["max_resolution"])
        data["download_enabled"] = cls.parse_bool(data["download_enabled"])
        data["youtube_enable_hls_fallback"] = cls.parse_bool(data["youtube_enable_hls_fallback"])
        data["sleep_interval"] = float(data["sleep_interval"])
        data["lidarr_api_timeout"] = float(data["lidarr_api_timeout"])
        data["minimum_clip_score"] = float(data["minimum_clip_score"])
        data["minimum_fallback_score"] = float(data["minimum_fallback_score"])
        data["upgrade_min_score_delta"] = float(data["upgrade_min_score_delta"])
        settings = cls(**data)
        settings.save(config_path)
        return settings

    def save(self, config_path: str) -> None:
        config_dir = os.path.dirname(os.path.abspath(config_path))
        fd, temporary_path = tempfile.mkstemp(prefix=".settings_config.", suffix=".tmp", dir=config_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(asdict(self), handle, indent=4)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_path, config_path)
        except BaseException:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass
            raise

    @staticmethod
    def parse_sync_schedule(value) -> list[int]:
        if value in ("", None):
            return []
        if isinstance(value, list):
            raw_values = value
        else:
            raw_values = str(value).split(",")
        parsed: list[int] = []
        for raw in raw_values:
            if raw in ("", None):
                continue
            match = re.search(r"\d+", str(raw))
            if not match:
                continue
            hour = int(match.group(0))
            parsed.append(0 if hour < 0 or hour > 23 else hour)
        return sorted(set(parsed))

    @staticmethod
    def parse_csv_list(value) -> list[str]:
        if value in ("", None):
            return []
        if isinstance(value, list):
            raw_values = value
        else:
            raw_values = str(value).split(",")
        return [str(raw).strip() for raw in raw_values if str(raw).strip()]

    @staticmethod
    def parse_bool(value) -> bool:
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    @staticmethod
    def _coerce_value(key: str, value: str):
        if key == "sync_schedule":
            return Settings.parse_sync_schedule(value)
        if key in {"sync_artist_allowlist", "youtube_player_clients", "socketio_allowed_origins", "catalog_exclude_paths", "catalog_legacy_paths"}:
            return Settings.parse_csv_list(value)
        if key in {"thread_limit", "max_resolution", "search_limit", "max_targets_per_run"}:
            return int(value)
        if key in {"download_enabled", "youtube_enable_hls_fallback"}:
            return Settings.parse_bool(value)
        if key in {"sleep_interval", "lidarr_api_timeout", "minimum_clip_score", "minimum_fallback_score", "upgrade_min_score_delta"}:
            return float(value)
        return value
