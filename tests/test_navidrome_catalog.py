import unittest

from lidaclips.index import ClipIndex
from lidaclips.models import ClipTarget
from lidaclips.navidrome_catalog import NEW_TRACK_ID_BASE, NavidromeCatalog, NavidromeCatalogError
from lidaclips.navidrome_client import NavidromeClient


def song(song_id, path, title, artist="The Example Band", album="Neon Nights", track=1, year=2020):
    return {
        "id": song_id,
        "path": path,
        "title": title,
        "artist": artist,
        "displayAlbumArtist": artist,
        "album": album,
        "track": track,
        "year": year,
        "duration": 240,
    }


class FakeNavidrome:
    def __init__(self, songs):
        self.songs = songs

    def iter_songs(self):
        return iter(self.songs)

    def ping(self):
        return {"ok": True}


def stored(track_id, title, path, song_id=None):
    return ClipTarget(
        lidarr_track_id=track_id,
        artist_id=7,
        album_id=8,
        artist="The Example Band",
        album="Neon Nights (Lidarr)",
        album_year=2019,
        title=title,
        track_number="1",
        absolute_track_number=1,
        duration=239,
        source_file_path=path,
    ), song_id


class NavidromeCatalogTests(unittest.TestCase):
    def setUp(self):
        self.index = ClipIndex(":memory:")
        for target, song_id in (
            stored(42, "By Id", "/data/music/Band/Neon/01 - By Id.flac", "nav-current"),
            stored(43, "By Alias", "/data/music/Band/Neon/02 - By Alias.flac", "nav-old"),
            stored(44, "By Path", "/data/music/Band/Neon/03 - By Path.flac", "nav-stale"),
        ):
            self.index.upsert_track(target, navidrome_song_id=song_id)
        self.index.navidrome_id_aliases = {"nav-aliased": "nav-old"}

    def catalog(self, songs):
        return NavidromeCatalog(
            FakeNavidrome(songs),
            self.index,
            legacy_path_prefixes=[("/data/music/", "/music/Albums/")],
            exclude_path_prefixes=["/music/_flows/", "/music/Clips/"],
        )

    def test_matches_existing_rows_and_keeps_their_metadata(self):
        targets = self.catalog(
            [
                song("nav-current", "/music/Albums/Band/Neon/01 - By Id.flac", "By Id"),
                song("nav-aliased", "/music/Albums/Band/Neon/02 - By Alias.flac", "By Alias"),
                song("nav-new-id", "/music/Albums/Band/Neon/03 - By Path.flac", "By Path"),
            ]
        ).collect_present_tracks()

        by_title = {target.title: target for target in targets}
        self.assertEqual(by_title["By Id"].lidarr_track_id, 42)
        self.assertEqual(by_title["By Alias"].lidarr_track_id, 43)
        self.assertEqual(by_title["By Path"].lidarr_track_id, 44)
        self.assertEqual(by_title["By Path"].navidrome_song_id, "nav-new-id")
        self.assertEqual(by_title["By Path"].album, "Neon Nights (Lidarr)")
        self.assertEqual(by_title["By Path"].album_year, 2019)
        self.assertEqual(by_title["By Path"].source_file_path, "/data/music/Band/Neon/03 - By Path.flac")

    def test_new_songs_get_stable_keys_and_excluded_paths_are_skipped(self):
        songs = [
            song("nav-fresh", "/music/Fresh Artist/Debut/01 - Fresh.flac", "Fresh", artist="Fresh Artist", album="Debut"),
            song("nav-flow", "/music/_flows/Mood/01 - Flow.flac", "Flow"),
            song("nav-clip", "/music/Clips/Band/x.mp4", "Clip"),
        ]
        targets = self.catalog(songs).collect_present_tracks()
        self.assertEqual([target.title for target in targets], ["Fresh"])
        fresh = targets[0]
        self.assertGreater(fresh.lidarr_track_id, NEW_TRACK_ID_BASE)
        self.assertEqual((fresh.artist, fresh.album, fresh.album_year), ("Fresh Artist", "Debut", 2020))
        self.assertEqual(fresh.source_file_path, "/music/Fresh Artist/Debut/01 - Fresh.flac")

        self.index.upsert_track(fresh, navidrome_song_id=fresh.navidrome_song_id)
        again = self.catalog(songs).collect_present_tracks()
        self.assertEqual(again[0].lidarr_track_id, fresh.lidarr_track_id)

    def test_one_row_is_never_claimed_twice(self):
        targets = self.catalog(
            [
                song("nav-current", "/music/Albums/Band/Neon/01 - By Id.flac", "By Id"),
                song("nav-dupe", "/music/Albums/Band/Neon/01 - By Id.flac", "By Id"),
            ]
        ).collect_present_tracks()
        self.assertEqual(len({target.lidarr_track_id for target in targets}), 2)

    def test_the_most_recently_synced_row_wins_a_shared_song(self):
        target, _ = stored(45, "By Path (re-keyed)", "/data/music/Band/Neon/03 - By Path.flac")
        self.index.upsert_track(target)
        targets = self.catalog([song("nav-stale", "/music/Albums/Band/Neon/03 - By Path.flac", "By Path")]).collect_present_tracks()
        self.assertEqual([item.lidarr_track_id for item in targets], [45])

    def test_relative_paths_are_refused(self):
        with self.assertRaises(NavidromeCatalogError):
            self.catalog([song("nav-x", "Band/Neon/01 - X.flac", "X")]).collect_present_tracks()


class PagingSession:
    def __init__(self, total):
        self.total = total
        self.offsets = []

    def get(self, url, params=None, timeout=None):
        offset = params["songOffset"]
        self.offsets.append(offset)
        count = max(0, min(params["songCount"], self.total - offset))
        songs = [{"id": f"s{offset + index}"} for index in range(count)]

        class Response:
            status_code = 200
            text = ""

            def json(self_inner):
                return {"subsonic-response": {"status": "ok", "searchResult3": {"song": songs}}}

        return Response()


class IterSongsTests(unittest.TestCase):
    def test_pages_until_a_short_page(self):
        session = PagingSession(5)
        client = NavidromeClient("http://navidrome", "user", "secret", session=session)
        self.assertEqual(len(list(client.iter_songs(page_size=2))), 5)
        self.assertEqual(session.offsets, [0, 2, 4])


if __name__ == "__main__":
    unittest.main()
