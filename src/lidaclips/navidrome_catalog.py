"""Clip targets from the Navidrome library (replaces the Lidarr catalogue).

Navidrome lists every present song through OpenSubsonic search3 with an empty
query. The index keeps its integer track keys (the former Lidarr track ids), so
existing clips, failures and the queue cursor stay attached:

- a song is matched to the existing track rows with its stored Navidrome id, a
  historical-id alias of it, or its stored source path (legacy Lidarr paths are
  translated with ``legacy_path_prefixes``). When several rows match (Lidarr
  re-keyed tracks over time), the most recently synced one wins: that is the row
  the Lidarr catalogue was still presenting;
- a matched row keeps its stored metadata, so clip folders and names (and the
  path reconciliation that follows them) never move;
- an unmatched song gets a new key above ``NEW_TRACK_ID_BASE``, persisted with
  its Navidrome id so later runs match it by id.

Songs under ``exclude_path_prefixes`` (temporary flow playlists, the clips lane)
are not targets. Real paths are required for that, so the Navidrome player of
this client must report real paths; a fake (relative) path is an error rather
than a silent catalogue of everything.
"""
from typing import Any, Iterable

from .index import ClipIndex
from .models import ClipTarget

NEW_TRACK_ID_BASE = 1_000_000_000


class NavidromeCatalogError(RuntimeError):
    pass


class NavidromeCatalog:
    def __init__(
        self,
        navidrome_client: Any,
        index: ClipIndex,
        legacy_path_prefixes: Iterable[tuple[str, str]] = (),
        exclude_path_prefixes: Iterable[str] = (),
    ):
        self.navidrome_client = navidrome_client
        self.index = index
        self.legacy_path_prefixes = [(old, new) for old, new in legacy_path_prefixes if old and new]
        self.exclude_path_prefixes = tuple(prefix for prefix in exclude_path_prefixes if prefix)

    def ping(self) -> dict[str, Any]:
        return self.navidrome_client.ping()

    def collect_pending_tracks(self, index: ClipIndex) -> list[ClipTarget]:
        targets = self.collect_present_tracks()
        for target in targets:
            index.upsert_track(target, navidrome_song_id=target.navidrome_song_id)
        return [target for target in targets if not index.has_completed_clip(target.lidarr_track_id)]

    def collect_present_tracks(self) -> list[ClipTarget]:
        songs = []
        for song in self.navidrome_client.iter_songs():
            path = song.get("path") or ""
            if not path.startswith("/"):
                raise NavidromeCatalogError("Navidrome reports relative paths; enable Report Real Path for this player")
            if song.get("isVideo") or path.startswith(self.exclude_path_prefixes):
                continue
            songs.append(song)

        rows = self.index.catalog_rows()
        by_key: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            if row["navidrome_song_id"]:
                by_key.setdefault("id:" + row["navidrome_song_id"], []).append(row)
            path = self._current_path(row["source_file_path"])
            if path:
                by_key.setdefault("path:" + path, []).append(row)
        aliases = getattr(self.index, "navidrome_id_aliases", {}) or {}
        next_id = max([NEW_TRACK_ID_BASE] + [row["lidarr_track_id"] for row in rows]) + 1

        claimed: set[int] = set()
        targets: list[ClipTarget] = []
        for song in sorted(songs, key=lambda item: str(item["id"])):
            song_id = str(song["id"])
            candidates = [
                candidate
                for key in ("id:" + song_id, "id:" + (aliases.get(song_id) or ""), "path:" + song["path"])
                for candidate in by_key.get(key, [])
                if candidate["lidarr_track_id"] not in claimed
            ]
            row = max(candidates, key=lambda item: (item["updated_at"], item["lidarr_track_id"]), default=None)
            if row is not None:
                claimed.add(row["lidarr_track_id"])
                targets.append(self._target_from_row(row, song_id))
            else:
                targets.append(self._target_from_song(next_id, song))
                next_id += 1
        targets.sort(key=lambda item: (item.artist.lower(), item.album.lower(), item.absolute_track_number, item.title.lower()))
        return targets

    def _current_path(self, path: str | None) -> str | None:
        if not path:
            return None
        for old, new in self.legacy_path_prefixes:
            if path.startswith(old):
                return new + path[len(old):]
        return path

    def _target_from_row(self, row: dict[str, Any], song_id: str) -> ClipTarget:
        return ClipTarget(
            lidarr_track_id=int(row["lidarr_track_id"]),
            artist_id=int(row["artist_id"] or 0),
            album_id=int(row["album_id"] or 0),
            artist=row["artist"],
            album=row["album"],
            album_year=row["album_year"],
            title=row["title"],
            track_number=row["track_number"] or "",
            absolute_track_number=int(row["absolute_track_number"] or 0),
            duration=row["duration"],
            source_file_path=row["source_file_path"],
            navidrome_song_id=song_id,
        )

    def _target_from_song(self, track_id: int, song: dict[str, Any]) -> ClipTarget:
        track = _int(song.get("track"))
        year = _int(song.get("year"))
        return ClipTarget(
            lidarr_track_id=track_id,
            artist_id=0,
            album_id=0,
            artist=song.get("displayAlbumArtist") or song.get("albumArtist") or song.get("artist") or "",
            album=song.get("album") or "",
            album_year=year or None,
            title=song.get("title") or "",
            track_number=str(track or ""),
            absolute_track_number=track,
            duration=_int(song.get("duration")) or None,
            source_file_path=song["path"],
            navidrome_song_id=str(song["id"]),
        )


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0
