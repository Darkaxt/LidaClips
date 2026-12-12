# LidaClips

LidaClips is a GPL-3.0 public fork of [TheWicklowWolf/LidaTube](https://github.com/TheWicklowWolf/LidaTube). It builds a local music-video clip index for tracks that already exist in a Navidrome music library (it originally read Lidarr).

LidaTube downloads missing songs as audio. LidaClips does the parallel job for video clips: it looks at the songs you already have, downloads the best safe clip it can find, upgrades fallback matches when better official clips appear, and exposes a small API that music clients can use for a video tab.

> Status: early public fork. The backend, API, Docker runtime, UI shell, and tests are in place. Validate with a small artist subset before running it against a full library.

## What It Does

- Reads every song in the Navidrome library through OpenSubsonic (`search3` with an empty query).
- Creates one clip target per existing song; paths under `catalog_exclude_paths` are skipped.
- Searches YouTube through `yt-dlp`.
- Scores candidates automatically, prefers official music videos, and can keep a safe fallback until a better clip is found.
- Downloads to local staging first, then moves completed files into the configured output.
- Names clips after the matching audio file basename, for example `08 - In the End.flac` becomes `08 - In the End.mp4`.
- Stores durable state in SQLite at `/lidaclips/config/lidaclips.db`.
- Exposes clip lookup and stream endpoints for clients such as Feishin or Aonsoku forks.

## What It Does Not Do

- It does not fill missing Lidarr audio files.
- It does not modify Navidrome.
- It does not require a manual review queue by default.
- It does not accept unsafe matches just because a video is popular.

## Storage Model

The default output mode is a separate clips lane:

```text
/lidaclips/staging  -> local temporary download and merge area
/lidaclips/clips    -> completed video clips
/lidaclips/config   -> settings, cookies, and SQLite database
```

Sidecar output beside audio files is supported by `clip_output_mode=sidecar`, but the recommended default is `clip_output_mode=clips_lane`.

In both output modes, the video filename follows the music filename. In `clips_lane` mode LidaClips keeps its own artist and album folders, then writes the source audio basename with the video extension. The YouTube video ID is stored in SQLite and API responses, not appended to normal filenames.

For a Navidrome library backed by mounted media storage, a typical mapping is:

```yaml
volumes:
  - /opt/lidaclips/config:/lidaclips/config
  - /opt/lidaclips/staging:/lidaclips/staging
  - /srv/media/Clips:/lidaclips/clips
```

Keep staging on local disk so partial downloads and failed merges do not appear in the final clips folder.

## Quick Start

```powershell
git clone https://github.com/Darkaxt/LidaClips.git
cd LidaClips
Copy-Item .env.example .env
```

Edit `.env`, then start the service:

```powershell
docker compose up -d --build
```

The included [compose.yaml](compose.yaml) builds the image locally and exposes the app on `http://localhost:5000`.

Minimum useful `.env` values:

```env
navidrome_address=http://navidrome:4533
navidrome_user=navidrome-user
navidrome_token_or_password=navidrome-password-or-token
catalog_exclude_paths=
clip_output_mode=clips_lane
clip_output_path=/lidaclips/clips
staging_path=/lidaclips/staging
minimum_clip_score=75
minimum_fallback_score=60
upgrade_min_score_delta=10
max_resolution=1080
preferred_container=mp4
youtube_po_provider=off
youtube_po_provider_url=http://lidaclips-pot:4416
youtube_player_clients=mweb,default
youtube_enable_hls_fallback=true
youtube_proxy_url=
socketio_allowed_origins=
sync_artist_allowlist=
max_targets_per_run=25
download_enabled=false
api_key=change-me-too
```

In Navidrome, enable **Report Real Path** for the `LidaClips` player (Settings > Players, created on the first request). LidaClips needs real file paths to skip excluded folders and refuses to build a catalogue from relative ones.

Upgrading from the Lidarr catalogue: existing clips stay attached. Each song is matched to its old track row by stored Navidrome id, historical id alias or file path; set `catalog_legacy_paths` (for example `/data/music/=/music/Albums/`) when Lidarr saw the library under another root. Matched rows keep their stored metadata, so clip files never move.

Place a YouTube `cookies.txt` file in `/lidaclips/config` if your setup needs cookies for `yt-dlp`.

For YouTube DASH formats that return HTTP 403, LidaClips can use an optional PO-token provider. The recommended Docker-first option is `youtube_po_provider=bgutil_http` with an internal `lidaclips-pot` container. HLS fallback remains enabled by default because YouTube format availability changes frequently.

If YouTube challenges the server IP, set `youtube_proxy_url` to an internal HTTP CONNECT proxy. This routes only yt-dlp extraction and download traffic through that proxy while keeping the LidaClips UI, API, Lidarr, and Navidrome traffic on the normal Docker network. The bundled proxy entrypoint is `python -m lidaclips.connect_proxy`.

## Configuration

Environment variables override `config/settings_config.json`.

| Variable | Default | Purpose |
|---|---:|---|
| `PUID` / `PGID` | `1000` | Container runtime user and group. |
| `navidrome_address` | empty | Navidrome/OpenSubsonic base URL (the catalogue source). |
| `navidrome_user` | empty | OpenSubsonic user. |
| `navidrome_token_or_password` | empty | OpenSubsonic password/token value. |
| `catalog_exclude_paths` | empty | Comma-separated real-path prefixes that never get clips, for example `/music/_flows/,/music/Clips/`. |
| `catalog_legacy_paths` | empty | Comma-separated `old=new` path prefixes that map stored Lidarr paths to Navidrome paths. |
| `lidarr_*` | | Unused since the Navidrome catalogue; kept so old settings files still load. |
| `thread_limit` | `1` | Reserved worker limit. |
| `sleep_interval` | `0` | Reserved per-item pause. |
| `sync_schedule` | empty | Comma-separated hours, for example `2,20`. |
| `sync_artist_allowlist` | empty | Comma-separated artist names to limit a dry run or first rollout. |
| `max_targets_per_run` | `25` | Maximum pending tracks to process in one sync run. |
| `download_enabled` | `false` | When false, accepted candidates are recorded without downloading clips. |
| `clip_output_mode` | `clips_lane` | `clips_lane` or `sidecar`. |
| `clip_output_path` | `/lidaclips/clips` | Root folder for `clips_lane` output. |
| `staging_path` | `/lidaclips/staging` | Local staging folder for partial downloads. |
| `minimum_clip_score` | `75` | Minimum score for official-tier matches. |
| `minimum_fallback_score` | `60` | Minimum score for safe fallback clips when no official-tier candidate is found. |
| `upgrade_min_score_delta` | `10` | Minimum same-tier score improvement required to replace an existing fallback clip. |
| `max_resolution` | `1080` | Maximum video height passed to `yt-dlp`. |
| `preferred_container` | `mp4` | Final merged container. |
| `search_limit` | `10` | Number of YouTube candidates to inspect per track. |
| `youtube_po_provider` | `off` | `off` or `bgutil_http` for optional YouTube PO-token support. |
| `youtube_po_provider_url` | `http://lidaclips-pot:4416` | Internal bgutil provider URL when PO-token support is enabled. |
| `youtube_player_clients` | `mweb,default` | Comma-separated YouTube clients used for the primary DASH attempt. |
| `youtube_enable_hls_fallback` | `true` | Keep the HLS retry path enabled after a primary DASH failure. |
| `youtube_proxy_url` | empty | Optional HTTP/HTTPS proxy URL used only by yt-dlp candidate searches and downloads. |
| `socketio_allowed_origins` | empty | Optional comma-separated UI origins for reverse-proxy deployments, for example `https://clips.example.com`. |
| `api_key` | empty | Optional API key for clip lookup and stream endpoints. |
| `ytdlp_binary` | empty | Optional local `yt-dlp` binary path for non-container runs. |

For local Windows development with Scoop, `ytdlp_binary` may point at the Scoop app directory:

```powershell
$env:ytdlp_binary='C:\Users\darka\scoop\apps\yt-dlp\current'
```

LidaClips resolves that directory to `yt-dlp.exe`.

## API

`GET /api/v1/ping` is public. If `api_key` is configured, all lookup and stream endpoints require `X-Api-Key`, `apiKey`, or `api_key`.

Custom clip API:

- `GET /api/v1/ping`
- `GET /api/v1/health`
- `GET /api/v1/dashboard`
- `GET /api/v1/dashboard?include_queue=true`
- `GET /api/v1/control`
- `POST /api/v1/control`
- `GET /api/v1/clips?artist=&album=&track=`
- `GET /api/v1/tracks/{lidarr_track_id}/clip`
- `GET /api/v1/navidrome/{song_id}/clip`
- `GET /api/v1/stream/{clip_id}`

OpenSubsonic-style video compatibility endpoints:

- `GET /rest/getVideos.view?f=json`
- `GET /rest/getVideoInfo.view?id={clip_id}&f=json`
- `GET /rest/stream.view?id={clip_id}`

`/api/v1/health` checks the SQLite DB, staging path, clips path, Lidarr, and optional Navidrome. It is API-key protected. `GET /api/v1/dashboard?include_queue=true` adds a `download_queue` array with the current planned clip targets for clients that want an Activity or queue view. The OpenSubsonic-style endpoints return familiar video-shaped responses, but authentication is still the LidaClips API key rather than full Subsonic token auth.

Custom clip responses include `file_name`, which is the resolved clip filename without the full server path. They also include `quality_tier` for diagnostics; clients can ignore it and play fallback clips through the same stream path.

## Matching Policy

The default scorer separates candidates into `official`, `fallback`, and `rejected` tiers. Official matches are preferred, but a safe fallback can be downloaded now and replaced later when an official or materially better fallback clip appears.

The scorer rejects topic/audio uploads, lyric videos, visualizers, covers, live versions, remixes, shorts, interviews, and unsafe low-confidence matches.

Candidate scoring uses:

- title and artist similarity
- expected duration tolerance
- official music-video wording
- verified-channel metadata when available
- channel follower or subscriber count when available
- view count
- artist-channel and VEVO-style channel signals
- negative keywords and source penalties

If no candidate passes the fallback floor, the target is recorded as `no_match` and can be retried by later scheduled runs. Existing fallback clips are upgrade targets; existing official clips are skipped.

## MiniPC Deployment Notes

Personal MiniPC/Caddy deployment notes for `clips.remaxku.eu` are in [docs/minipc-deployment.md](docs/minipc-deployment.md). They cover the UI/API authentication split, guarded container updates, and Uptime Kuma monitor pattern.

## Development

Run tests from the repository root:

```powershell
$env:PYTHONPATH='src'
python -m unittest discover -s tests -v
```

Build and smoke-test the container:

```powershell
docker build -t lidaclips:verification .
docker run -d --rm --name lidaclips-verification -p 127.0.0.1:15000:5000 -e api_key=verify lidaclips:verification
```

Then check:

```powershell
Invoke-WebRequest -UseBasicParsing http://127.0.0.1:15000/api/v1/ping
docker stop lidaclips-verification
```

## License And Attribution

LidaClips is licensed under GPL-3.0.

This project is derived from [TheWicklowWolf/LidaTube](https://github.com/TheWicklowWolf/LidaTube), which is also GPL-3.0 licensed. The fork keeps upstream attribution while changing the purpose from missing-song audio downloads to official music-video clips for songs already present in the library.
