import os
import re
import difflib
from pathlib import Path
import unicodedata
import threading
import time
from datetime import datetime, timezone

from flask_login import current_user
from accounts import init_accounts

import requests
from flask import Flask, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_sqlalchemy import SQLAlchemy

BASE_DIR = Path(__file__).resolve().parent
app = Flask(__name__)
# Use Supabase PostgreSQL on Vercel and SQLite locally.
IS_VERCEL = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
DATABASE_URL = os.environ.get("DATABASE_URL")

if IS_VERCEL and not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is missing from Vercel environment variables.")

if IS_VERCEL and not os.environ.get("SECRET_KEY"):
    raise RuntimeError("SECRET_KEY is missing from Vercel environment variables.")

app.config["SECRET_KEY"] = os.environ.get(
    "SECRET_KEY", "change-this-development-key"
)

if DATABASE_URL:
    # Normalize Supabase connection strings for SQLAlchemy + psycopg 3.
    if DATABASE_URL.startswith("postgres://"):
        DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

    if DATABASE_URL.startswith("postgresql://"):
        DATABASE_URL = DATABASE_URL.replace(
            "postgresql://", "postgresql+psycopg://", 1
        )

    app.config["SQLALCHEMY_DATABASE_URI"] = DATABASE_URL
else:
    app.config["SQLALCHEMY_DATABASE_URI"] = (
        f"sqlite:///{BASE_DIR / 'sonic_compass.db'}"
    )

app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
    "pool_pre_ping": True,
    "pool_recycle": 300,
}

db = SQLAlchemy(app)


# All eight compass directions now have a dedicated, exclusive collection.
# East and West are intentionally swapped: K-Pop/Indian/International is East,
# while Pop/Alt-Pop/Art-Pop is West.
DIRECTION_ORDER = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
GENRE_DIRECTIONS = {
    "Hip-Hop": "N",
    "R&B/Neo-Soul": "NE",
    "K-Pop/Indian-Scene/International": "E",
    "Psychedelic": "SE",
    "Rock/Post-Rock/Prog-Rock": "S",
    "Indie/EDM/Misc": "SW",
    "Pop/Alt-Pop/Art-Pop": "W",
    "Jazz/Instrumental": "NW",
}
DIRECTION_LABELS = {
    "N": "North", "NE": "North-East", "E": "East", "SE": "South-East",
    "S": "South", "SW": "South-West", "W": "West", "NW": "North-West",
}


class Genre(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(160), unique=True, nullable=False)
    slug = db.Column(db.String(180), unique=True, nullable=False)
    direction = db.Column(db.String(2), nullable=False)
    albums = db.relationship(
        "Album", backref="genre", lazy=True, order_by="Album.position",
        cascade="all, delete-orphan"
    )


class Album(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(300), nullable=False)
    artist = db.Column(db.String(200), nullable=False)
    position = db.Column(db.Integer, nullable=False)
    explored = db.Column(db.Boolean, default=False, nullable=False)
    cover_url = db.Column(db.String(700), nullable=True)
    genre_id = db.Column(db.Integer, db.ForeignKey("genre.id"), nullable=False)
    # Nullable so albums explored before this feature are not assigned a false date.
    explored_at = db.Column(db.DateTime, nullable=True)


# Supabase Auth identities, account-specific progress and server-side sessions.
AppUser, UserAlbumProgress, AuthSession, login_required = init_accounts(app, db)


def slugify(value):
    value = value.lower().strip()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    return value.strip("-")


def parse_albums_markdown(markdown_text):
    """Read headings and 'Album - Artist' lines from Albums.md."""
    collections = {}
    current_genre = None

    for raw_line in markdown_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        # In the supplied file, genre headings look like `Genre Name
        if line.startswith("`"):
            current_genre = line.strip("`").strip()
            collections.setdefault(current_genre, [])
            continue

        if current_genre and " - " in line:
            title, artist = line.rsplit(" - ", 1)
            collections[current_genre].append(
                {"title": title.strip(), "artist": artist.strip()}
            )

    return collections


def seed_database():
    """Reconcile Albums.md into SQLite without losing existing album progress.

    Existing album rows are moved between genres in place. Their primary keys,
    explored flags, explored_at timestamps and cached cover URLs are retained.
    """
    source_file = BASE_DIR / "Albums.md"
    if not source_file.exists():
        print("Albums.md not found. Put your file beside app.py.")
        return

    parsed = parse_albums_markdown(source_file.read_text(encoding="utf-8"))
    if not parsed:
        print("Albums.md contains no genre collections; database was not changed.")
        return
    if set(parsed) != set(GENRE_DIRECTIONS):
        missing = sorted(set(GENRE_DIRECTIONS) - set(parsed))
        unexpected = sorted(set(parsed) - set(GENRE_DIRECTIONS))
        raise ValueError(
            f"Albums.md must define all eight compass categories. Missing: {missing}; "
            f"unexpected: {unexpected}"
        )

    # Validate the source before touching the database. Duplicate album entries
    # would otherwise create duplicate cards or ambiguous progress records.
    source_keys = []
    for genre_name, album_list in parsed.items():
        if genre_name not in GENRE_DIRECTIONS:
            raise ValueError(f"Unknown genre heading in Albums.md: {genre_name}")
        for album_data in album_list:
            key = (normalize_text(album_data["title"]), normalize_text(album_data["artist"]))
            if not all(key):
                raise ValueError(f"Album has an empty title or artist: {album_data}")
            source_keys.append(key)
    if len(source_keys) != len(set(source_keys)):
        raise ValueError("Albums.md contains duplicate album title/artist entries.")

    # Rename the two legacy groups whose contents have been split into the new
    # exclusive collections. If a target group already exists, merge carefully.
    legacy_renames = {
        "Hip-Hop/Jazz/Instrumental": "Hip-Hop",
        "R&B/Jazz/Neo-Soul": "R&B/Neo-Soul",
    }
    for old_name, new_name in legacy_renames.items():
        old_genre = Genre.query.filter_by(name=old_name).first()
        if old_genre is None:
            continue
        target_genre = Genre.query.filter_by(name=new_name).first()
        if target_genre is None:
            old_genre.name = new_name
            old_genre.slug = slugify(new_name)
            old_genre.direction = GENRE_DIRECTIONS[new_name]
        else:
            target_by_key = {
                (normalize_text(album.title), normalize_text(album.artist)): album
                for album in target_genre.albums
            }
            for old_album in list(old_genre.albums):
                key = (normalize_text(old_album.title), normalize_text(old_album.artist))
                existing = target_by_key.get(key)
                if existing is None:
                    # Assign the relationship, not only genre_id, so SQLAlchemy
                    # also removes the row from old_genre.albums before the old
                    # category is deleted (the relationship uses delete-orphan).
                    old_album.genre = target_genre
                    target_by_key[key] = old_album
                else:
                    existing.explored = bool(existing.explored or old_album.explored)
                    if existing.explored_at is None:
                        existing.explored_at = old_album.explored_at
                    if not existing.cover_url:
                        existing.cover_url = old_album.cover_url
                    db.session.delete(old_album)
            db.session.delete(old_genre)
        db.session.flush()

    # Create or update all eight final genre rows.
    genres_by_name = {}
    for genre_name, album_list in parsed.items():
        genre = Genre.query.filter_by(name=genre_name).first()
        if genre is None:
            genre = Genre(
                name=genre_name,
                slug=slugify(genre_name),
                direction=GENRE_DIRECTIONS[genre_name],
            )
            db.session.add(genre)
            db.session.flush()
        else:
            genre.slug = slugify(genre_name)
            genre.direction = GENRE_DIRECTIONS[genre_name]
        genres_by_name[genre_name] = genre

    # Index current album rows by normalized title + artist. Deduplicate any
    # legacy duplicates while merging progress and cover cache into one row.
    existing_by_key = {}
    existing_rows = Album.query.order_by(Album.id.asc()).all()
    for album in existing_rows:
        key = (normalize_text(album.title), normalize_text(album.artist))
        survivor = existing_by_key.get(key)
        if survivor is None:
            existing_by_key[key] = album
            continue
        survivor.explored = bool(survivor.explored or album.explored)
        if survivor.explored_at is None:
            survivor.explored_at = album.explored_at
        if not survivor.cover_url:
            survivor.cover_url = album.cover_url
        db.session.delete(album)

    # Reposition and reassign each album in its new collection. Updating the
    # existing row (rather than deleting/reinserting) preserves IDs and state.
    matched_keys = set()
    for genre_name, album_list in parsed.items():
        genre = genres_by_name[genre_name]
        for position, album_data in enumerate(album_list, start=1):
            key = (normalize_text(album_data["title"]), normalize_text(album_data["artist"]))
            album = existing_by_key.get(key)
            if album is None:
                album = Album(
                    title=album_data["title"],
                    artist=album_data["artist"],
                    position=position,
                    explored=False,
                    genre_id=genre.id,
                )
                db.session.add(album)
            else:
                album.title = album_data["title"]
                album.artist = album_data["artist"]
                album.position = position
                album.genre_id = genre.id
            matched_keys.add(key)

    # Preserve any rows a user may have added manually that are not in Albums.md;
    # append them after the curated list instead of silently deleting their data.
    for key, album in existing_by_key.items():
        if key in matched_keys or album in db.session.deleted:
            continue
        genre = db.session.get(Genre, album.genre_id)
        if genre and genre.name in genres_by_name:
            curated_count = len(parsed[genre.name])
            extras = [a for a in genre.albums if a not in [
                existing_by_key.get((normalize_text(d["title"]), normalize_text(d["artist"])))
                for d in parsed[genre.name]
            ]]
            extras.sort(key=lambda a: (a.position, a.id))
            for offset, extra in enumerate(extras, start=1):
                extra.position = curated_count + offset

    db.session.commit()


def get_user_progress_map(user_id):
    """Return this account's explored album records, keyed by album ID."""
    rows = UserAlbumProgress.query.filter_by(
        user_id=str(user_id), explored=True
    ).all()
    return {row.album_id: row for row in rows}


def album_is_unlocked(album, user_id, progress_map=None):
    """Unlock an album only when this user explored its immediate predecessor."""
    if album.position == 1:
        return True
    if progress_map is None:
        progress_map = get_user_progress_map(user_id)
    previous = Album.query.filter_by(
        genre_id=album.genre_id,
        position=album.position - 1
    ).first()
    return previous is not None and previous.id in progress_map


def genre_progress(genre, progress_map):
    total = len(genre.albums)
    explored = sum(1 for album in genre.albums if album.id in progress_map)
    return {
        "total": total,
        "explored": explored,
        "percentage": round((explored / total) * 100) if total else 0,
    }


@app.route("/")
@login_required
def home():
    progress_map = get_user_progress_map(current_user.id)
    genres = Genre.query.order_by(Genre.id).all()
    genre_by_direction = {genre.direction: genre for genre in genres}
    compass = []
    for direction in DIRECTION_ORDER:
        genre = genre_by_direction.get(direction)
        compass.append({
            "code": direction,
            "label": DIRECTION_LABELS[direction],
            "genre": genre,
            "progress": genre_progress(genre, progress_map) if genre else None,
        })

    all_albums = Album.query.all()
    total_albums = len(all_albums)
    total_explored = len(progress_map)
    direction_counts = {code: {"total": 0, "explored": 0} for code in DIRECTION_ORDER}
    for album in all_albums:
        code = album.genre.direction
        direction_counts[code]["total"] += 1
        if album.id in progress_map:
            direction_counts[code]["explored"] += 1

    ranked_directions = []
    for code, counts in direction_counts.items():
        if counts["total"]:
            count_share = (
                counts["explored"] / total_explored * 100
                if total_explored else 0
            )
            completion = counts["explored"] / counts["total"] * 100
            ranked_directions.append((
                (count_share + completion) / 2,
                code,
                counts["explored"],
                counts["total"],
            ))
    ranked_directions.sort(reverse=True)
    leading_direction = (
        ranked_directions[0] if total_explored and ranked_directions else None
    )

    return render_template(
        "index.html",
        compass=compass,
        genres=genres,
        total_explored=total_explored,
        total_albums=total_albums,
        home_completion=round(total_explored / total_albums * 100) if total_albums else 0,
        leading_direction=leading_direction,
        leading_direction_label=(
            DIRECTION_LABELS.get(leading_direction[1]) if leading_direction else None
        ),
    )


@app.route("/genre/<slug>")
@login_required
def genre_page(slug):
    progress_map = get_user_progress_map(current_user.id)
    genre = Genre.query.filter_by(slug=slug).first_or_404()
    cards = []
    for album in genre.albums:
        cards.append({
            "album": album,
            "unlocked": album_is_unlocked(album, current_user.id, progress_map),
            "explored": album.id in progress_map,
        })
    return render_template(
        "genre.html",
        genre=genre,
        cards=cards,
        progress=genre_progress(genre, progress_map),
    )


@app.route("/album/<int:album_id>")
@login_required
def album_page(album_id):
    album = Album.query.get_or_404(album_id)
    progress_map = get_user_progress_map(current_user.id)
    if not album_is_unlocked(album, current_user.id, progress_map):
        abort(403)
    next_album = Album.query.filter_by(
        genre_id=album.genre_id, position=album.position + 1
    ).first()
    return render_template(
        "album.html",
        album=album,
        next_album=next_album,
        already_explored=album.id in progress_map,
    )


@app.post("/album/<int:album_id>/explore")
@login_required
def mark_explored(album_id):
    album = Album.query.get_or_404(album_id)
    progress_map = get_user_progress_map(current_user.id)
    if not album_is_unlocked(album, current_user.id, progress_map):
        abort(403)

    progress = UserAlbumProgress.query.filter_by(
        user_id=str(current_user.id), album_id=album.id
    ).first()
    if progress is None:
        progress = UserAlbumProgress(
            user_id=str(current_user.id),
            album_id=album.id,
            explored=True,
            explored_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db.session.add(progress)
        db.session.commit()
        flash(f'"{album.title}" marked as explored. The next album is now unlocked!', "success")
    elif not progress.explored:
        progress.explored = True
        progress.explored_at = datetime.now(timezone.utc).replace(tzinfo=None)
        db.session.commit()
        flash(f'"{album.title}" marked as explored. The next album is now unlocked!', "success")
    else:
        flash(f'"{album.title}" is already in your explored collection.', "info")

    return redirect(url_for("genre_page", slug=album.genre.slug))


@app.route("/analytics")
@login_required
def analytics():
    """Build the Listening Profile only from the signed-in account's progress."""
    genres = Genre.query.order_by(Genre.id).all()
    all_albums = Album.query.join(Genre).all()
    progress_map = get_user_progress_map(current_user.id)
    explored_ids = set(progress_map)
    total_albums = len(all_albums)
    total_explored = len(explored_ids)

    direction_data = []
    for code in DIRECTION_ORDER:
        direction_genres = [genre for genre in genres if genre.direction == code]
        direction_albums = [
            album for album in all_albums if album.genre.direction == code
        ]
        total = len(direction_albums)
        explored = sum(1 for album in direction_albums if album.id in explored_ids)
        count_share = explored / total_explored * 100 if total_explored else 0
        completion = explored / total * 100 if total else 0
        combined_score = (count_share + completion) / 2 if total else 0
        direction_data.append({
            "code": code,
            "label": DIRECTION_LABELS[code],
            "genre_names": [genre.name for genre in direction_genres],
            "total": total,
            "explored": explored,
            "count_share": round(count_share, 1),
            "completion": round(completion, 1),
            "combined_score": round(combined_score, 1),
        })

    ranked = sorted(
        (item for item in direction_data if item["total"]),
        key=lambda item: item["combined_score"],
        reverse=True,
    )
    dominant = None
    if total_explored and ranked:
        dominant = ranked[0]
        if (
            len(ranked) > 1
            and ranked[0]["combined_score"] - ranked[1]["combined_score"] < 5
        ):
            identity_title = "A balanced listener"
            identity_description = (
                "Your exploration is spread across multiple musical directions, "
                "with no single path clearly ahead."
            )
            dominant = None
        else:
            identity_title = f'{dominant["label"]} dominant listener'
            identity_description = (
                f'Your {dominant["label"].lower()} path currently leads, balancing '
                "its share of your explored albums with how much of that "
                "direction’s catalogue you have completed."
            )
    elif total_explored:
        identity_title = "A curious listener"
        identity_description = "Your listening profile is taking shape."
    else:
        identity_title = "Your musical map is waiting"
        identity_description = (
            "Explore your first album to begin building your Listening Profile."
        )

    timeline = [
        progress for progress in progress_map.values()
        if progress.explored_at is not None
    ]
    timeline.sort(
        key=lambda progress: (progress.explored_at, progress.album_id),
        reverse=True,
    )
    legacy_explored_count = total_explored - len(timeline)

    return render_template(
        "analytics.html",
        direction_data=direction_data,
        total_albums=total_albums,
        total_explored=total_explored,
        overall_completion=(
            round(total_explored / total_albums * 100, 1) if total_albums else 0
        ),
        identity_title=identity_title,
        identity_description=identity_description,
        dominant=dominant,
        timeline=timeline,
        legacy_explored_count=legacy_explored_count,
        chart_labels=[item["label"] for item in direction_data],
        chart_completion=[item["completion"] for item in direction_data],
        chart_counts=[item["explored"] for item in direction_data],
    )


# ============================================================
# ALBUM ARTWORK LOOKUP
# ============================================================
# Optional overrides. Use a direct image URL ending in an image
# format or a URL served by a trusted image host.
# Prefer (album title, artist) keys to avoid title collisions.
MANUAL_COVERS = {
    # ("Igor", "Tyler, The Creator"): "https://example.com/igor.jpg",
}


def normalize_text(value):
    """Normalize punctuation, accents and case for matching."""
    value = unicodedata.normalize("NFKD", value or "")
    value = value.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def similarity(left, right):
    """Return a 0..1 fuzzy similarity score for normalized strings."""
    left = normalize_text(left)
    right = normalize_text(right)
    if not left or not right:
        return 0.0
    return difflib.SequenceMatcher(None, left, right).ratio()


def candidate_score(target_title, target_artist, result_title, result_artist):
    """Score a candidate while strongly preferring matching album titles."""
    title_score = similarity(target_title, result_title)
    artist_score = similarity(target_artist, result_artist)

    # Token overlap helps with punctuation, featured artists and subtitles.
    target_tokens = set(re.findall(r"[a-z0-9]+", (target_title + " " + target_artist).lower()))
    result_tokens = set(re.findall(r"[a-z0-9]+", (result_title + " " + result_artist).lower()))
    overlap = len(target_tokens & result_tokens) / max(1, len(target_tokens))

    return (title_score * 0.72) + (artist_score * 0.23) + (overlap * 0.05), title_score, artist_score


# MusicBrainz asks clients to keep requests to at most one per second.
# This lock spaces requests even when several album images load together.
_musicbrainz_lock = threading.Lock()
_last_musicbrainz_request = 0.0


def musicbrainz_artist_credit(group):
    """Extract the credited artist from MusicBrainz WS/2 JSON."""
    # The API normally returns an artist-credit array, not necessarily the
    # display-only artist-credit-phrase field used by some representations.
    credit = group.get("artist-credit", [])
    if isinstance(credit, list) and credit:
        pieces = []
        for item in credit:
            if isinstance(item, str):
                pieces.append(item)
            elif isinstance(item, dict):
                artist = item.get("artist", {})
                pieces.append(item.get("name") or artist.get("name", ""))
                pieces.append(item.get("joinphrase", ""))
        value = "".join(pieces).strip()
        if value:
            return value
    return group.get("artist-credit-phrase", "")


def token_similarity(left, right):
    """Compare names while tolerating punctuation and minor wording changes."""
    left_norm = normalize_text(left)
    right_norm = normalize_text(right)
    if not left_norm or not right_norm:
        return 0.0
    sequence = difflib.SequenceMatcher(None, left_norm, right_norm).ratio()
    left_tokens = set(re.findall(r"[a-z0-9]+", (left or "").lower()))
    right_tokens = set(re.findall(r"[a-z0-9]+", (right or "").lower()))
    token_score = len(left_tokens & right_tokens) / max(1, len(left_tokens | right_tokens))
    return max(sequence, token_score)


def candidate_score(target_title, target_artist, result_title, result_artist):
    """Score a candidate, prioritizing title while checking credited artist."""
    title_score = token_similarity(target_title, result_title)
    artist_score = token_similarity(target_artist, result_artist)
    score = (title_score * 0.75) + (artist_score * 0.25)
    return score, title_score, artist_score


# MusicBrainz asks clients to keep requests to at most one per second.
_musicbrainz_lock = threading.Lock()
_last_musicbrainz_request = 0.0


def musicbrainz_request(query):
    """Run one rate-limited MusicBrainz release-group search."""
    global _last_musicbrainz_request
    with _musicbrainz_lock:
        elapsed = time.monotonic() - _last_musicbrainz_request
        if elapsed < 1.05:
            time.sleep(1.05 - elapsed)
        response = requests.get(
            "https://musicbrainz.org/ws/2/release-group/",
            params={"query": query, "fmt": "json", "limit": 25},
            timeout=20,
            headers={
                "User-Agent": "SonicCompass/1.3 (personal album discovery project; artwork lookup)"
            },
        )
        _last_musicbrainz_request = time.monotonic()
    response.raise_for_status()
    return response.json().get("release-groups", [])


def musicbrainz_release_search(query):
    """Search individual MusicBrainz releases as a fallback for missing group art."""
    global _last_musicbrainz_request
    with _musicbrainz_lock:
        elapsed = time.monotonic() - _last_musicbrainz_request
        if elapsed < 1.05:
            time.sleep(1.05 - elapsed)
        response = requests.get(
            "https://musicbrainz.org/ws/2/release/",
            params={"query": query, "fmt": "json", "limit": 20},
            timeout=20,
            headers={
                "User-Agent": "SonicCompass/1.3 (personal album discovery project; artwork lookup)"
            },
        )
        _last_musicbrainz_request = time.monotonic()
    response.raise_for_status()
    return response.json().get("releases", [])


def coverart_front_url(endpoint_type, mbid, album_title):
    """Return an approved front image from a CAA release or release-group endpoint."""
    response = requests.get(
        f"https://coverartarchive.org/{endpoint_type}/{mbid}",
        timeout=20,
        headers={
            "Accept": "application/json",
            "User-Agent": "SonicCompass/1.3 (personal album discovery project; artwork lookup)",
        },
    )
    if response.status_code == 404:
        return None
    response.raise_for_status()
    images = response.json().get("images", [])
    front_images = [
        image for image in images
        if image.get("front") or "Front" in image.get("types", [])
    ]
    if not front_images:
        return None
    front_images.sort(key=lambda image: bool(image.get("approved")), reverse=True)
    selected = front_images[0]
    thumbnails = selected.get("thumbnails", {})
    return thumbnails.get("500") or thumbnails.get("1200") or selected.get("image")


def search_individual_release_artwork(album):
    """Try CAA's individual-release endpoint when a release group has no cover."""
    title = (album.title or "").strip()
    artist = (album.artist or "").strip()
    query = f'release:"{title}" AND artist:"{artist}"'
    try:
        releases = musicbrainz_release_search(query)
    except (requests.RequestException, ValueError) as exc:
        app.logger.warning("MusicBrainz release fallback failed for %r: %s", title, exc)
        return None

    scored = []
    for release in releases:
        credited_artist = musicbrainz_artist_credit(release)
        score, title_score, artist_score = candidate_score(
            title, artist, release.get("title", ""), credited_artist
        )
        if title_score >= 0.82 and artist_score >= 0.50 and release.get("id"):
            scored.append((score, release, title_score, artist_score))

    scored.sort(key=lambda item: item[0], reverse=True)
    for _score, release, title_score, artist_score in scored[:8]:
        try:
            cover_url = coverart_front_url("release", release["id"], title)
        except (requests.RequestException, ValueError) as exc:
            app.logger.warning(
                "CAA individual-release lookup failed for %r (%s): %s",
                title, release.get("id"), exc
            )
            continue
        if cover_url:
            app.logger.info(
                "Recovered artwork for %r from individual release %r (title %.2f, artist %.2f)",
                title, release.get("title"), title_score, artist_score
            )
            return cover_url
    app.logger.info("No individual-release CAA artwork found for %r", title)
    return None


def search_musicbrainz_coverartarchive(album):
    """Find the best release-group match, then fetch its CAA front cover.

    Search is deliberately staged: first search by release-group title and
    credited artist; if that gives no convincing candidate, search by title
    alone and validate the artist from the returned artist-credit data.
    """
    title = (album.title or "").strip()
    artist = (album.artist or "").strip()
    queries = [
        f'releasegroup:"{title}" AND artist:"{artist}"',
        f'releasegroup:"{title}"',
    ]

    candidates = {}
    try:
        for query in queries:
            groups = musicbrainz_request(query)
            for group in groups:
                mbid = group.get("id")
                if mbid:
                    candidates[mbid] = group

            # If the first query returned a highly convincing match, avoid a
            # second request. Otherwise title-only fallback catches aliases,
            # artist-credit punctuation, and alternative credited names.
            scored = []
            for group in candidates.values():
                result_artist = musicbrainz_artist_credit(group)
                score, title_score, artist_score = candidate_score(
                    title, artist, group.get("title", ""), result_artist
                )
                scored.append((score, title_score, artist_score, group))
            if any(ts >= 0.90 and ars >= 0.65 for _, ts, ars, _ in scored):
                break
    except (requests.RequestException, ValueError) as exc:
        app.logger.warning(
            "MusicBrainz lookup failed for %r by %r: %s", title, artist, exc
        )
        # If the first query failed due to a transient server error, don't
        # hammer the service with another request in the same page load.
        return None

    best_group = None
    best_score = 0.0
    best_title_score = 0.0
    best_artist_score = 0.0
    for group in candidates.values():
        result_title = group.get("title", "")
        result_artist = musicbrainz_artist_credit(group)
        score, title_score, artist_score = candidate_score(
            title, artist, result_title, result_artist
        )

        # Exact/near-exact title plus a meaningful artist match. A strict
        # title threshold prevents unrelated albums with common artist names.
        if title_score >= 0.84 and artist_score >= 0.50 and score > best_score:
            best_group = group
            best_score = score
            best_title_score = title_score
            best_artist_score = artist_score

    if not best_group:
        app.logger.info(
            "No confident MusicBrainz match for %r by %r (checked %d candidates)",
            title, artist, len(candidates)
        )
        return None

    mbid = best_group.get("id")
    if not mbid:
        return None

    try:
        cover_url = coverart_front_url("release-group", mbid, title)
    except (requests.RequestException, ValueError) as exc:
        app.logger.warning("Cover Art Archive lookup failed for %r: %s", title, exc)
        cover_url = None

    # A release group can legitimately have no CAA image even when one of its
    # specific editions (original CD, vinyl, reissue, etc.) has a front cover.
    if not cover_url:
        app.logger.info(
            "No release-group artwork for %r; trying individual MusicBrainz releases",
            title
        )
        cover_url = search_individual_release_artwork(album)

    if not cover_url:
        return None

    app.logger.info(
        "Matched %r by %r to MusicBrainz release group %r (title %.2f, artist %.2f)",
        title, artist, best_group.get("title"), best_title_score, best_artist_score
    )
    return cover_url


@app.get("/api/cover/<int:album_id>")
@login_required
def album_cover(album_id):
    album = Album.query.get_or_404(album_id)
    force_refresh = request.args.get("refresh") == "1"

    if album.cover_url and not force_refresh:
        return jsonify({"cover_url": album.cover_url, "source": "database-cache"})

    # Manual cover overrides take precedence over automatic catalog searches.
    cover = MANUAL_COVERS.get((album.title, album.artist)) or MANUAL_COVERS.get(album.title)
    source = "manual" if cover else None

    if not cover:
        cover = search_musicbrainz_coverartarchive(album)
        if cover:
            source = "Cover Art Archive"

    if cover:
        album.cover_url = cover
        db.session.commit()
        return jsonify({"cover_url": cover, "source": source})

    # Do not cache a failed search: a later retry may succeed.
    album.cover_url = None
    db.session.commit()
    return jsonify({"cover_url": None, "source": None, "message": "No matching front cover was found in MusicBrainz / Cover Art Archive."})


@app.errorhandler(403)
def locked_album(_error):
    return render_template(
        "message.html",
        heading="This album is still locked",
        message="Explore the previous album in this genre to unlock this one."
    ), 403


def migrate_database():
    """Add new nullable columns to existing SQLite databases without data loss."""
    from sqlalchemy import inspect, text

    inspector = inspect(db.engine)
    if "album" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("album")}
    if "explored_at" not in columns:
        db.session.execute(text("ALTER TABLE album ADD COLUMN explored_at DATETIME"))
        db.session.commit()


# Initialize and seed only the local SQLite database.
# Even if DATABASE_URL is exported on a developer machine, never seed Supabase
# or another PostgreSQL database during application startup.
IS_SQLITE_DATABASE = app.config["SQLALCHEMY_DATABASE_URI"].startswith("sqlite:")

if IS_SQLITE_DATABASE:
    with app.app_context():
        db.create_all()
        migrate_database()
        seed_database()


if __name__ == "__main__":
    app.run(debug=True)
