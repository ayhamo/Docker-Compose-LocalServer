"""ListenBrainz import behind Floppy's Last.fm integration (custom overlay).

This one file is mounted twice, over ``integrations/lastfm_api.py`` and
``integrations/lastfm_sync.py``, so it defines the names Floppy imports from
both. The Last.fm page, account and history import stay as they are; the
requests go to ListenBrainz instead. The "Last.fm username" on the page is
the ListenBrainz username. Reading public listens needs no token.

The daily job ("Import from lastfm", registered at the end of this file) runs
Floppy's history import at 01:30, like the SIMKL and AniList imports. The
first run reads the whole history; each later run reads only the listens
since the previous run's window ended, up to 2 hours ago, so no listen is
read twice.

Listens become plays the way Floppy's own ListenBrainz endpoint records them
(source "listenbrainz"), plus MusicBrainz ids from ListenBrainz's
``mbid_mapping`` when the client sent none.
"""

import importlib
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import Any

import requests
from django.db import IntegrityError
from django.utils import timezone

logger = logging.getLogger(__name__)

LISTENBRAINZ_API_BASE = "https://api.listenbrainz.org/1/"
USER_AGENT = "Floppy/1.0 (https://github.com/dannyvfilms/Floppy)"
MAX_LISTENS_PER_PAGE = 1000
MAX_RETRIES = 3
# A daily run reads up to this long ago. Your apps uploaded every listen
# within 1 hour of playing it (export of 4 Nov 2026).
UPLOAD_LAG = timedelta(hours=2)
LASTFM_HISTORY_IMPORT_LOCK_PREFIX = "lastfm_history_import_lock:"


# --- Fetching (the names Floppy imports from lastfm_api) ---------------------


class LastFMAPIError(Exception):
    """Base exception for ListenBrainz API errors."""


class LastFMRateLimitError(LastFMAPIError):
    """Raised when ListenBrainz keeps answering 429."""


class LastFMClientError(LastFMAPIError):
    """Raised for client errors (unknown user, etc.)."""


@dataclass
class LastFMRecentTracksResult:
    """Structured response for paginated listen fetches."""

    tracks: list[dict[str, Any]]
    pages_fetched: int
    total_pages: int
    complete: bool
    interrupted: bool = False
    max_seen_uts: int | None = None


def _make_api_request(path: str, params: dict[str, Any]) -> dict[str, Any]:
    """GET a ListenBrainz endpoint, waiting out rate limits."""
    url = LISTENBRAINZ_API_BASE + path
    headers = {"User-Agent": USER_AGENT}

    for attempt in range(MAX_RETRIES):
        try:
            response = requests.get(url, params=params, headers=headers, timeout=15)
        except requests.exceptions.RequestException as e:
            logger.warning("ListenBrainz request failed: %s", e)
            if attempt < MAX_RETRIES - 1:
                time.sleep(2**attempt)
                continue
            msg = f"Request failed: {e}"
            raise LastFMAPIError(msg) from e

        if response.status_code == HTTPStatus.TOO_MANY_REQUESTS:
            if attempt < MAX_RETRIES - 1:
                delay = int(response.headers.get("X-RateLimit-Reset-In") or 2) + 1
                logger.info("ListenBrainz rate limit, retrying after %ss", delay)
                time.sleep(delay)
                continue
            msg = "ListenBrainz rate limit exceeded"
            raise LastFMRateLimitError(msg)

        if response.status_code == HTTPStatus.NOT_FOUND:
            msg = "ListenBrainz user not found"
            raise LastFMClientError(msg)

        if response.status_code >= HTTPStatus.BAD_REQUEST:
            msg = (
                f"ListenBrainz API error {response.status_code}: {response.text[:200]}"
            )
            raise LastFMAPIError(msg)

        try:
            return response.json()
        except ValueError as e:
            # ListenBrainz sometimes answers 200 with an empty or HTML page.
            # Only an API error marks the import run as failed; anything else
            # would leave it "running" forever.
            logger.warning("ListenBrainz sent an unreadable response: %s", e)
            if attempt < MAX_RETRIES - 1:
                time.sleep(2**attempt)
                continue
            msg = "ListenBrainz sent an unreadable response"
            raise LastFMAPIError(msg) from e

    msg = "Max retries exceeded"
    raise LastFMAPIError(msg)


def get_recent_tracks(
    username: str,
    from_timestamp_uts: int | None = None,  # Last.fm signature, unused
    to_timestamp_uts: int | None = None,
    limit: int = 200,
    page: int = 1,  # Last.fm signature; ListenBrainz pages by timestamp
    extended: int = 1,  # Last.fm signature, unused
) -> dict[str, Any]:
    """Fetch the newest listens up to ``to_timestamp_uts`` (inclusive).

    The connect view calls this once to check that the user exists.
    """
    params: dict[str, Any] = {"count": min(limit, MAX_LISTENS_PER_PAGE)}
    if to_timestamp_uts is not None:
        # ListenBrainz's max_ts is exclusive.
        params["max_ts"] = int(to_timestamp_uts) + 1
    return _make_api_request(f"user/{username}/listens", params)


def get_recent_tracks_window(
    username: str,
    from_timestamp_uts: int | None = None,
    to_timestamp_uts: int | None = None,
    extended: int = 1,  # Last.fm signature, unused
    page_start: int = 1,  # one call always reads the whole window
    max_pages: int | None = None,  # one call always reads the whole window
) -> LastFMRecentTracksResult:
    """Fetch every listen in [from, to], walking back from ``to`` by timestamp.

    ListenBrainz pages by ``max_ts``, not by page number, so the whole window
    is read in one call and the result is always complete (or interrupted).
    """
    all_listens = []
    pages_fetched = 0
    interrupted = False
    max_seen_uts = None
    cursor = to_timestamp_uts

    while True:
        try:
            data = get_recent_tracks(
                username=username,
                to_timestamp_uts=cursor,
                limit=MAX_LISTENS_PER_PAGE,
            )
        except LastFMRateLimitError:
            raise
        except LastFMAPIError:
            logger.exception("Error fetching ListenBrainz listens for %s", username)
            if all_listens:
                interrupted = True
                break
            raise

        pages_fetched += 1
        listens = (data.get("payload") or {}).get("listens") or []
        oldest = None
        for listen in listens:
            try:
                listened_at = int(listen["listened_at"])
            except (KeyError, TypeError, ValueError):
                continue
            oldest = listened_at if oldest is None else min(oldest, listened_at)
            if from_timestamp_uts is not None and listened_at < from_timestamp_uts:
                continue
            all_listens.append(listen)
            if max_seen_uts is None or listened_at > max_seen_uts:
                max_seen_uts = listened_at

        if (
            len(listens) < MAX_LISTENS_PER_PAGE
            or oldest is None
            or (from_timestamp_uts is not None and oldest < from_timestamp_uts)
        ):
            break
        # Next page: everything strictly older than this page's oldest listen.
        cursor = oldest - 1
        time.sleep(0.5)

    logger.info(
        "Fetched %d ListenBrainz listens across %d pages for user %s",
        len(all_listens),
        pages_fetched,
        username,
    )
    return LastFMRecentTracksResult(
        tracks=all_listens,
        pages_fetched=pages_fetched,
        total_pages=pages_fetched,
        complete=not interrupted,
        interrupted=interrupted,
        max_seen_uts=max_seen_uts,
    )


def get_all_recent_tracks(
    username: str,
    from_timestamp_uts: int | None = None,
    to_timestamp_uts: int | None = None,
    extended: int = 1,
) -> list[dict[str, Any]]:
    """Fetch all listens for a user in the window."""
    result = get_recent_tracks_window(
        username=username,
        from_timestamp_uts=from_timestamp_uts,
        to_timestamp_uts=to_timestamp_uts,
        extended=extended,
    )
    return result.tracks


# --- Recording plays (the names Floppy imports from lastfm_sync) -------------


def get_lastfm_history_import_lock_key(user_id: int) -> str:
    """Return the cache lock key for a user's history import."""
    return f"{LASTFM_HISTORY_IMPORT_LOCK_PREFIX}{user_id}"


def _track_timestamp(listen: dict) -> int:
    """Return the listen timestamp for stable oldest-first processing."""
    try:
        return int(listen.get("listened_at") or 0)
    except (TypeError, ValueError):
        return 0


def _external_ids(metadata: dict) -> dict:
    """MusicBrainz ids from the client, else from ListenBrainz's own mapping."""
    additional = metadata.get("additional_info") or {}
    mapping = metadata.get("mbid_mapping") or {}
    external_ids = {}

    recording = additional.get("recording_mbid") or mapping.get("recording_mbid")
    if recording:
        external_ids["musicbrainz_recording"] = recording
    release = additional.get("release_mbid") or mapping.get("release_mbid")
    if release:
        external_ids["musicbrainz_release"] = release
    artists = additional.get("artist_mbids") or mapping.get("artist_mbids")
    if isinstance(artists, list) and artists:
        external_ids["musicbrainz_artist"] = artists[0]
    elif additional.get("artist_mbid"):
        external_ids["musicbrainz_artist"] = additional["artist_mbid"]
    return external_ids


# Album names your players send when they know no album. Floppy files such a
# song under that name, then its album search attaches a random release to it
# whose cover becomes the artist picture.
PLACEHOLDER_ALBUMS = {"unknown", "unknown album", "test"}


def real_album_title(name: str | None) -> str | None:
    """Return the album name, or None when it is a placeholder."""
    name = (name or "").strip()
    lowered = name.lower()
    if (
        lowered in PLACEHOLDER_ALBUMS
        or lowered.startswith("youtube")
        or lowered.endswith(" - topic")
    ):
        return None
    return name or None


def _find_recording(artist_name: str, track_title: str) -> str | None:
    """MusicBrainz recording with this title by this artist, or None.

    The title must match exactly; the artist may be one of several credited
    ("Ariana Grande" on "Lady Gaga & Ariana Grande").
    """
    from app.providers import musicbrainz
    from app.services.music_scrobble import _normalize

    def quoted(value):
        return '"' + value.replace("\\", " ").replace('"', " ") + '"'

    query = f"recording:{quoted(track_title)} AND artist:{quoted(artist_name)}"
    try:
        results = musicbrainz.search(query, page=1, skip_cover_art=True)
    except Exception:  # a failed lookup leaves the song as sent
        logger.debug("MusicBrainz search failed for %s - %s", artist_name, track_title)
        return None
    artist = _normalize(artist_name)
    title = _normalize(track_title)
    for result in (results or {}).get("results") or []:
        credit = result.get("artist_name") or ""
        # Floppy's search shows titles as "Title - Artist".
        found_title = (result.get("title") or "").removesuffix(f" - {credit}")
        if (
            result.get("media_id")
            and _normalize(found_title) == title
            and artist
            and artist in _normalize(credit)
        ):
            return result["media_id"]
    return None


def process_listen(listen: dict, user, *, fast_mode: bool = False):
    """Record one ListenBrainz listen as a play; return the Music row or None.

    A listen without a real album is looked up on MusicBrainz (its mapped
    recording, else an exact artist and title match), so the song lands on
    the recording's album. One that matches nothing stays on "Unknown Album".
    """
    from app.services import music_scrobble
    from integrations.webhooks.listenbrainz import (
        _coerce_int,
        _play_origin_url,
        _resolve_duration_ms,
    )

    metadata = listen.get("track_metadata") or {}
    track_title = (metadata.get("track_name") or "").strip()
    artist_name = (metadata.get("artist_name") or "").strip()
    if not track_title or not artist_name:
        return None
    album_title = real_album_title(metadata.get("release_name"))
    additional = metadata.get("additional_info") or {}

    played_at_uts = _track_timestamp(listen)
    if not played_at_uts:
        return None

    if music_scrobble.is_duplicate_scrobble(
        user, played_at_uts, artist_name, track_title, album_title
    ):
        return None

    external_ids = _external_ids(metadata)
    resolve_album = False
    if album_title is None:
        if "musicbrainz_recording" not in external_ids:
            recording = _find_recording(artist_name, track_title)
            if recording:
                external_ids["musicbrainz_recording"] = recording
        # Floppy's full lookup takes the album from the recording.
        resolve_album = "musicbrainz_recording" in external_ids

    event = music_scrobble.MusicPlaybackEvent(
        user=user,
        track_title=track_title,
        artist_name=artist_name,
        album_title=album_title,
        # A number sent with a placeholder album is that album's position, and
        # it clashes with another song once this one moves to its real album.
        track_number=_coerce_int(
            additional.get("tracknumber") or additional.get("track_number")
        )
        if album_title
        else None,
        duration_ms=_resolve_duration_ms(additional),
        plex_rating_key=None,
        external_ids=external_ids,
        completed=True,
        played_at=timezone.localtime(datetime.fromtimestamp(played_at_uts, tz=UTC)),
        defer_cover_prefetch=fast_mode and not resolve_album,
        entry_source="listenbrainz",
        origin_url=_play_origin_url(additional),
    )
    try:
        return music_scrobble.record_music_playback(event)
    except IntegrityError:
        if event.track_number is None:
            raise
    # The player numbers the song differently from the album edition
    # MusicBrainz filled in, so saving its number clashes with another song.
    # Record the play without it; the track keeps the album's number.
    event.track_number = None
    return music_scrobble.record_music_playback(event)


def _process_listens(listens: list[dict], user, *, fast_mode: bool) -> dict:
    from app import history_cache

    stats = {"processed": 0, "skipped": 0, "errors": 0, "affected_day_keys": set()}
    for listen in listens:
        try:
            result = process_listen(listen, user, fast_mode=fast_mode)
        except Exception:
            logger.exception(
                "Error processing ListenBrainz listen for %s", user.username
            )
            stats["errors"] += 1
            continue
        if result is None:
            stats["skipped"] += 1
            continue
        stats["processed"] += 1
        if result.end_date:
            day_key = history_cache.history_day_key(result.end_date)
            if day_key:
                stats["affected_day_keys"].add(day_key)
    return stats


def merge_duplicate_tracks() -> tuple[int, int]:
    """Leave one Track per album and MusicBrainz recording.

    Floppy looks a scrobbled song up with ``get_or_create(album, recording
    id)``, which crashes when two tracks share both. That happens when a play
    creates a track without a number and music enrichment later adds the
    album's tracklist entry for the same recording. A track without a number
    is merged into the numbered one (plays and play history move with it);
    when a recording sits at several album positions, all positions stay and
    only the first keeps the recording id. Returns (merged, cleared).
    """
    from django.db import transaction
    from django.db.models import Count

    from app.models import Music, Track

    history = Music.history.model
    groups = list(
        Track.objects.exclude(musicbrainz_recording_id__isnull=True)
        .exclude(musicbrainz_recording_id="")
        .values("album_id", "musicbrainz_recording_id")
        .annotate(n=Count("id"))
        .filter(n__gt=1)
    )
    merged = cleared = 0
    with transaction.atomic():
        for group in groups:
            rows = list(
                Track.objects.filter(
                    album_id=group["album_id"],
                    musicbrainz_recording_id=group["musicbrainz_recording_id"],
                )
            )
            numbered = sorted(
                (t for t in rows if t.track_number is not None),
                key=lambda t: (t.disc_number or 1, t.track_number),
            )
            unnumbered = sorted(
                (t for t in rows if t.track_number is None), key=lambda t: t.pk
            )
            keeper = numbered[0] if numbered else unnumbered[0]
            for loser in unnumbered:
                if loser.pk == keeper.pk:
                    continue
                Music.objects.filter(track=loser).update(track=keeper)
                history.objects.filter(track_id=loser.pk).update(track_id=keeper.pk)
                loser.delete()
                merged += 1
            for extra in numbered[1:]:
                extra.musicbrainz_recording_id = None
                extra.save(update_fields=["musicbrainz_recording_id"])
                cleared += 1
    if merged or cleared:
        logger.info(
            "Merged %d duplicate track(s), cleared the recording id on %d",
            merged,
            cleared,
        )
    return merged, cleared


def _daily_window(account) -> tuple[int | None, int]:
    """Return (from, to) for a daily run.

    Floppy keeps one row per song with only its latest play time, so its
    duplicate check cannot recognise older repeats of a song. Each listen
    must therefore be read once: a run starts just after the end of the
    previous run's window, and the window ends ``UPLOAD_LAG`` ago so listens
    uploaded late still fall into it. Before any ListenBrainz play is stored,
    the first run reads from the beginning.
    """
    from app.models import Music

    to_uts = int((timezone.now() - UPLOAD_LAG).timestamp())
    has_plays = Music.objects.filter(
        user=account.user, entry_source="listenbrainz"
    ).exists()
    if not has_plays or not account.last_fetch_timestamp_uts:
        return None, to_uts
    return account.last_fetch_timestamp_uts + 1, to_uts


def sync_lastfm_account(
    account,
    *,
    from_timestamp_uts: int | None = None,
    to_timestamp_uts: int | None = None,
    page_start: int = 1,
    max_pages: int | None = None,
    fast_mode: bool = False,
) -> dict:
    """Fetch and record ListenBrainz listens for one account.

    The history import (the daily job) calls this with ``fast_mode=True`` and
    the old history cutoff. It first merges duplicate tracks (see
    ``merge_duplicate_tracks``), then reads the next daily window instead (see
    ``_daily_window``) and, once that window is complete, saves its end on
    the account as the next run's start.
    """
    # This file is loaded twice; always fetch through the lastfm_api copy.
    lastfm_api = importlib.import_module("integrations.lastfm_api")

    if fast_mode:
        merge_duplicate_tracks()
        from_timestamp_uts, to_timestamp_uts = _daily_window(account)

    fetch_result = lastfm_api.get_recent_tracks_window(
        username=account.lastfm_username,
        from_timestamp_uts=from_timestamp_uts,
        to_timestamp_uts=to_timestamp_uts,
        page_start=page_start,
        max_pages=max_pages,
    )

    listens = sorted(fetch_result.tracks, key=_track_timestamp)
    stats = _process_listens(listens, account.user, fast_mode=fast_mode)

    if fast_mode and fetch_result.complete:
        account.last_fetch_timestamp_uts = to_timestamp_uts
        account.save(update_fields=["last_fetch_timestamp_uts"])

    result = {
        "tracks": listens,
        "pages_fetched": fetch_result.pages_fetched,
        "total_pages": fetch_result.total_pages,
        "complete": fetch_result.complete,
        "interrupted": fetch_result.interrupted,
        "max_seen_uts": fetch_result.max_seen_uts,
        **stats,
    }
    logger.info(
        "ListenBrainz sync for user %s: pages=%s complete=%s processed=%s "
        "skipped=%s errors=%s",
        account.user.username,
        fetch_result.pages_fetched,
        fetch_result.complete,
        stats["processed"],
        stats["skipped"],
        stats["errors"],
    )
    return result


# --- Daily job ---------------------------------------------------------------

# The Activity page lists a schedule under the Last.fm name and logo only when
# its task is "Import from lastfm". Register that task once, from the copy the
# worker loads at startup (lastfm_api), and run Floppy's history import in it.
if __name__ == "integrations.lastfm_api":
    from celery import shared_task

    @shared_task(name="Import from lastfm")
    def import_from_listenbrainz(user_id):
        """Run the ListenBrainz history import as the daily job."""
        from integrations.tasks import import_lastfm_history

        return import_lastfm_history.run(user_id=user_id)


# --- Fixes to Floppy's music code ---------------------------------------------


def _patch_floppy_music():
    """Wrap two Floppy music functions; their callers look them up when they run.

    The worker loads this file at startup, so the wraps cover its imports and
    enrichment. Each is applied once, whichever copy of this file loads first.

    - ``resolve_album_mbid``: album enrichment searches MusicBrainz by album
      title and trusts the first result, so "Unknown Album" got a release
      called "{unknown}" and its cover. Placeholder names are skipped.
    - ``_get_or_create_track``: a play rewrites its track's number and disc
      with the player's (disc always 1). When the album tracklist has the song
      at another position, that clashes with the song already there. A track
      the album already has keeps its position.
    """
    from app.models import Track
    from app.services import music, music_scrobble

    find_album = music.resolve_album_mbid
    if not getattr(find_album, "skips_placeholders", False):

        def resolve_album_mbid(album_title, artist_name=None):
            if real_album_title(album_title) is None:
                return None, None, 0, None
            return find_album(album_title, artist_name)

        resolve_album_mbid.skips_placeholders = True
        music.resolve_album_mbid = resolve_album_mbid

    get_track = music_scrobble._get_or_create_track
    if not getattr(get_track, "keeps_positions", False):

        def _get_or_create_track(metadata, album):
            if metadata.musicbrainz_recording_id:
                existing = (
                    Track.objects.filter(
                        album=album,
                        musicbrainz_recording_id=metadata.musicbrainz_recording_id,
                    )
                    .exclude(track_number=None)
                    .first()
                )
                if existing:
                    metadata.track_number = existing.track_number
                    metadata.disc_number = existing.disc_number or 1
            return get_track(metadata, album)

        _get_or_create_track.keeps_positions = True
        music_scrobble._get_or_create_track = _get_or_create_track


_patch_floppy_music()
