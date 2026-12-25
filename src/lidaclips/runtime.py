import logging
import json
import os
import threading
import time

from flask import render_template
from flask_socketio import SocketIO

from .candidate_search import YtDlpCandidateSearch
from .downloader import ClipDownloader
from .index import ClipIndex
from .navidrome_catalog import NavidromeCatalog
from .media_validation import MotionValidator
from .navidrome_client import NavidromeClient
from .scoring import ClipScorer
from .service import LidaClipsService
from .settings import Settings
from .storage import ClipStorage
from .web import create_app, public_dashboard


class Runtime:
    def __init__(self, settings: Settings, index: ClipIndex, service: LidaClipsService):
        self.settings = settings
        self.index = index
        self.service = service
        self.logger = logging.getLogger(__name__)
        self.app = create_app(index, api_key=settings.api_key, service=service)
        self.app.config["LIDACLIPS_RUNTIME"] = self
        self.socketio = SocketIO(
            self.app,
            async_mode="threading",
            cors_allowed_origins=settings.socketio_allowed_origins or None,
        )
        self.targets_status = "idle"
        self.sync_status = "idle"
        self.last_targets = []
        self.last_summary = {}
        self.stop_event = threading.Event()
        self._register_routes()
        self._register_socket_events()
        self._start_scheduler()

    def _register_routes(self) -> None:
        @self.app.get("/")
        def home():
            return render_template("base.html")

    def _register_socket_events(self) -> None:
        @self.socketio.on("connect")
        def connect():
            self._emit_state()

        @self.socketio.on("load_settings")
        def load_settings():
            self.socketio.emit("settings_loaded", self._settings_payload())

        @self.socketio.on("load_api_key")
        def load_api_key():
            self.socketio.emit("api_key_loaded", {"api_key": self.settings.api_key})

        @self.socketio.on("load_dashboard")
        def load_dashboard():
            self.socketio.emit("dashboard_loaded", self._dashboard_payload())

        @self.socketio.on("load_control")
        def load_control():
            self.socketio.emit("control_loaded", self._control_payload())

        @self.socketio.on("set_sync_paused")
        def set_sync_paused(payload):
            paused = bool((payload or {}).get("sync_paused"))
            self.index.set_sync_paused(paused)
            self.socketio.emit("control_loaded", self._control_payload())
            self._emit_state()

        @self.socketio.on("refresh_targets")
        def refresh_targets():
            threading.Thread(target=self.refresh_targets, daemon=True).start()

        @self.socketio.on("start_sync")
        def start_sync():
            threading.Thread(target=self.sync_once, daemon=True).start()

    def refresh_targets(self):
        try:
            self.targets_status = "busy"
            self._emit_state()
            targets = self.service.collect_planned_targets()
            self.last_targets = [
                {
                    "lidarr_track_id": target.lidarr_track_id,
                    "artist": target.artist,
                    "album": target.album,
                    "title": target.title,
                    "duration": target.duration,
                }
                for target in targets
            ]
            self.targets_status = "complete"
        except Exception as exc:
            self.logger.exception("Target refresh failed")
            self.targets_status = "error"
            self.socketio.emit("new_toast_msg", {"title": "Target refresh failed", "message": str(exc)})
        finally:
            self._emit_state()

    def sync_once(self):
        try:
            if self.index.get_sync_paused():
                self.sync_status = "paused"
                self.last_summary = {"skipped_paused": 1}
                self._emit_state()
                return
            self.sync_status = "running"
            self._emit_state()
            self.last_summary = self.service.sync_once()
            self.sync_status = "complete"
        except Exception as exc:
            self.logger.exception("Clip sync failed")
            self.sync_status = "error"
            self.socketio.emit("new_toast_msg", {"title": "Clip sync failed", "message": str(exc)})
        finally:
            self._emit_state()

    def _start_scheduler(self):
        thread = threading.Thread(target=self._schedule_checker, name="Schedule_Thread", daemon=True)
        thread.start()

    def _schedule_checker(self):
        while not self.stop_event.is_set():
            current_hour = time.localtime().tm_hour
            if current_hour in self.settings.sync_schedule:
                self.sync_once()
                self.stop_event.wait(3600)
            else:
                self.stop_event.wait(600)

    def _emit_state(self):
        self.socketio.emit(
            "state_update",
            {
                "targets_status": self.targets_status,
                "sync_status": self.sync_status,
                "targets": self.last_targets,
                "summary": self.last_summary,
                "dashboard": self._dashboard_payload(),
                "control": self._control_payload(),
            },
        )

    def _dashboard_payload(self):
        payload = public_dashboard(self.index.dashboard_summary())
        payload["last_sync_summary"] = dict(self.last_summary)
        if self.last_summary.get("proxy_unavailable"):
            payload["proxy_unavailable"] = self.last_summary["proxy_unavailable"]
        return payload

    def _control_payload(self):
        return {"sync_paused": self.index.get_sync_paused(), "sync_running": self.sync_status == "running"}

    def _settings_payload(self):
        return {
            "lidarr_address": self.settings.lidarr_address,
            "navidrome_address": self.settings.navidrome_address,
            "clip_output_mode": self.settings.clip_output_mode,
            "clip_output_path": self.settings.clip_output_path,
            "minimum_clip_score": self.settings.minimum_clip_score,
            "minimum_fallback_score": self.settings.minimum_fallback_score,
            "upgrade_min_score_delta": self.settings.upgrade_min_score_delta,
            "max_resolution": self.settings.max_resolution,
            "preferred_container": self.settings.preferred_container,
            "sync_schedule": self.settings.sync_schedule,
            "sync_artist_allowlist": self.settings.sync_artist_allowlist,
            "max_targets_per_run": self.settings.max_targets_per_run,
            "download_enabled": self.settings.download_enabled,
            "youtube_po_provider": self.settings.youtube_po_provider,
            "youtube_po_provider_url": self.settings.youtube_po_provider_url,
            "youtube_player_clients": self.settings.youtube_player_clients,
            "youtube_enable_hls_fallback": self.settings.youtube_enable_hls_fallback,
            "youtube_proxy_url": self.settings.youtube_proxy_url,
            "socketio_allowed_origins": self.settings.socketio_allowed_origins,
        }


class _UnconfiguredNavidrome:
    def iter_songs(self):
        raise RuntimeError("Navidrome is not configured: set navidrome_address, navidrome_user and navidrome_token_or_password")

    def ping(self):
        return {"ok": False, "error": "Navidrome is not configured"}


def build_runtime(config_folder: str = "config") -> Runtime:
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    settings = Settings.load(config_folder=config_folder)
    cookies_path = os.path.join(config_folder, "cookies.txt")
    if not os.path.exists(cookies_path):
        cookies_path = None
    index = ClipIndex(os.path.join(config_folder, "lidaclips.db"))
    alias_path = os.environ.get("NAVIDROME_HISTORICAL_IDS")
    if alias_path:
        with open(alias_path, encoding="utf-8") as handle:
            index.navidrome_id_aliases = json.load(handle)
    storage = ClipStorage(settings.clip_output_mode, settings.clip_output_path, settings.staging_path)
    storage.clear_stale_staging()
    navidrome_client = None
    if settings.navidrome_address and settings.navidrome_user and settings.navidrome_token_or_password:
        navidrome_client = NavidromeClient(settings.navidrome_address, settings.navidrome_user, settings.navidrome_token_or_password)
    catalog = NavidromeCatalog(
        navidrome_client if navidrome_client is not None else _UnconfiguredNavidrome(),
        index,
        legacy_path_prefixes=[tuple(item.split("=", 1)) for item in settings.catalog_legacy_paths if "=" in item],
        exclude_path_prefixes=settings.catalog_exclude_paths,
    )
    service = LidaClipsService(
        index=index,
        catalog=catalog,
        candidate_search=YtDlpCandidateSearch(
            limit=settings.search_limit,
            cookies_path=cookies_path,
            ytdlp_binary=settings.ytdlp_binary,
            youtube_po_provider=settings.youtube_po_provider,
            youtube_po_provider_url=settings.youtube_po_provider_url,
            youtube_player_clients=settings.youtube_player_clients,
            youtube_proxy_url=settings.youtube_proxy_url,
        ),
        scorer=ClipScorer(settings.minimum_clip_score, minimum_fallback_score=settings.minimum_fallback_score),
        downloader=ClipDownloader(
            storage=storage,
            preferred_container=settings.preferred_container,
            max_resolution=settings.max_resolution,
            cookies_path=cookies_path,
            youtube_po_provider=settings.youtube_po_provider,
            youtube_po_provider_url=settings.youtube_po_provider_url,
            youtube_player_clients=settings.youtube_player_clients,
            youtube_enable_hls_fallback=settings.youtube_enable_hls_fallback,
            youtube_proxy_url=settings.youtube_proxy_url,
            path_conflict_checker=lambda path, target: index.path_conflicts(path, target.lidarr_track_id),
            video_validator=MotionValidator(),
        ),
        navidrome_client=navidrome_client,
        sync_artist_allowlist=settings.sync_artist_allowlist,
        max_targets_per_run=settings.max_targets_per_run,
        download_enabled=settings.download_enabled,
        upgrade_min_score_delta=settings.upgrade_min_score_delta,
    )
    return Runtime(settings, index, service)
