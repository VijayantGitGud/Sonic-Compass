# Sonic-Compass

A beginner-friendly full-stack Python music discovery website built with Flask, Jinja2, SQLite and SQLAlchemy.

## 1. Requirements

- Python 3.10+
- pip
- Internet access for MusicBrainz and Cover Art Archive artwork lookups

## 2. Setup

Open a terminal in this folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

On Windows PowerShell, activate with:

```powershell
.venv\Scripts\Activate.ps1
```

## 3. Run

```bash
python app.py
```

Open http://127.0.0.1:5000 in your browser. Stop the server with Ctrl+C.

## 4. The album collection and database reconciliation

`Albums.md` is the source of truth for the curated category membership and order. It uses backtick-wrapped category headings and lines in this format:

```text
`Category name`
Album title - Artist
```

On startup, Sonic Compass reconciles this file with the existing SQLite database. It moves albums into their new categories and updates their sequence without deleting existing album records. Existing album IDs, explored states, exploration timestamps and cached cover URLs are preserved. New entries are inserted as unexplored.

**Do not delete `sonic_compass.db` when updating this project.** It contains your progress and artwork cache. Make a backup before replacing project files.

## 5. Eight-direction compass map

| Direction | Collection                       |
| --------- | -------------------------------- |
| N         | Hip-Hop                          |
| NE        | R&B/Neo-Soul                     |
| E         | K-Pop/Indian-Scene/International |
| SE        | Psychedelic                      |
| S         | Rock/Post-Rock/Prog-Rock         |
| SW        | Indie/EDM/Misc                   |
| W         | Pop/Alt-Pop/Art-Pop              |
| NW        | Jazz/Instrumental                |

East and West have intentionally been swapped: K-Pop, Indian and international music is now East; Pop/Alt-Pop/Art-Pop is West.

### Exclusive genre assignment

The two new collections are split out of the original groups, so an album is listed only once. The classification rule uses genre families rather than just an artist's broad sound:

- **Psychedelic:** Psychedelic Pop, Psychedelic Rock, Psychedelic Soul, Psychedelic Rap, Psychedelic Folk and Neo-Psychedelia. Closely related Sampledelia is also grouped here where the release genre tags support it.
- **Jazz/Instrumental:** Jazz, Jazz Rap, Jazz-Funk, Acid Jazz, Jazz-Rock, Nu Jazz and Instrumental Hip-Hop.
- Where an album carries genres from both families (for example, Psychedelic Rap alongside Jazz Rap), it is assigned to **Psychedelic** to keep the categories exclusive.

The old `Hip-Hop/Jazz/Instrumental` category is now `Hip-Hop`; the old `R&B/Jazz/Neo-Soul` category is now `R&B/Neo-Soul`, because their jazz and psychedelic entries have been separated.

## 6. How unlocking works

The first album in a genre is unlocked automatically. Album N is unlocked only when album N-1 in the same genre is marked explored. Progress is independent for each of the eight collections and saved in SQLite.

## 7. Listening Profile analytics

The integrated dashboard is available at `/analytics` and through the top navigation. It uses the same SQLite records; no Streamlit server or second database is required.

- Albums explored and overall catalogue completion.
- Radar chart of completion across all eight directions.
- Bar chart of explored album counts by direction.
- Direction breakdown with listening share, catalogue completion and combined score.
- Chronological listening timeline.
- Listener identity such as `North dominant listener` or `A balanced listener`.

For each direction:

1. **Listening share** = albums explored in that direction / all explored albums × 100.
2. **Catalogue completion** = albums explored in that direction / all albums in that direction × 100.
3. **Combined score** = (listening share + catalogue completion) / 2.

The two measures receive equal weight so large categories do not automatically dominate.

### Timeline

When an album is marked explored for the first time, the app records the current UTC time in `explored_at`. Existing explored albums remain explored, but their historical dates cannot be reconstructed and are not invented. The nullable timestamp migration is applied automatically without recreating the database.

## 8. Album artwork

Sonic Compass uses MusicBrainz to identify an album's release group, then asks the Cover Art Archive (CAA) for front-cover artwork. If a release group has no artwork, the app searches matching individual MusicBrainz releases and checks their CAA release endpoints. Successful URLs are cached in SQLite. Requests are rate-limited and album cards load artwork as they approach the viewport.

Not every album has a front cover in CAA, and MusicBrainz matching can be ambiguous. If no confident match or front cover is available, the app displays a placeholder. Manual overrides can be added to `MANUAL_COVERS` in `app.py`.

Useful documentation:

- MusicBrainz API: https://musicbrainz.org/doc/MusicBrainz_API
- Cover Art Archive API: https://musicbrainz.org/doc/Cover_Art_Archive/API

## 9. Landing page and forest theme

The homepage includes a prominent clickable Listening Profile card with live exploration totals and a radial eight-direction compass. The forest-inspired flat illustration is used as a full-page background with a dark translucent overlay and glass-style panels.

The theme is isolated in `static/css/forest-theme.css`; the image is `static/images/forest-background.webp`.

## 10. Important files

- `app.py`: database models, Markdown reconciliation, routes, unlock and artwork lookup logic
- `Albums.md`: curated albums and exclusive category membership
- `templates/`: HTML pages rendered by Jinja2
- `static/css/style.css`: layout and compass design
- `static/css/forest-theme.css`: forest palette and translucent surfaces
- `static/images/forest-background.webp`: illustrated forest background
- `static/js/main.js`: artwork requests and page interactions
- `sonic_compass.db`: automatically created SQLite database containing album progress and cached covers

## 11. Run after an update

```bash
cd ~/projects/sonic_compass
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open `http://127.0.0.1:5000`. The app reconciles the updated `Albums.md` automatically while retaining your database progress.
A personal music discovery platform built around an interactive musical compass.
