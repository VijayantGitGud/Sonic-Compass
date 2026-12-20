"""Offline smoke tests for Sonic Compass account isolation."""
import os
import sys
import unittest
import uuid
from pathlib import Path

# Make the repository root importable when this file is run directly by CI.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Ensure CI always exercises the local SQLite path.
os.environ.pop("VERCEL", None)
os.environ.pop("VERCEL_ENV", None)
os.environ.pop("DATABASE_URL", None)

from app import (
    app, db, Album, Genre, AppUser, UserAlbumProgress,
    get_user_progress_map, album_is_unlocked, genre_progress,
)


class SonicCompassAccountSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    def test_auth_pages_render(self):
        with app.test_client() as client:
            self.assertEqual(client.get("/login").status_code, 200)
            self.assertEqual(client.get("/signup").status_code, 200)
            self.assertEqual(client.get("/forgot-password").status_code, 200)

    def test_music_pages_require_login(self):
        with app.test_client() as client:
            for path in ("/", "/analytics"):
                response = client.get(path)
                self.assertIn(response.status_code, (301, 302))
                self.assertIn("/login", response.headers.get("Location", ""))

    def test_album_progress_is_independent_per_account(self):
        with app.app_context():
            genre = (
                Genre.query.join(Album)
                .group_by(Genre.id)
                .having(db.func.count(Album.id) >= 2)
                .first()
            )
            self.assertIsNotNone(genre, "Expected a genre with two albums.")
            albums = (
                Album.query.filter_by(genre_id=genre.id)
                .order_by(Album.position).limit(2).all()
            )

            suffix = uuid.uuid4().hex
            first_user = AppUser(
                id=str(uuid.uuid4()), email=f"first-{suffix}@example.test",
                display_name="First listener",
            )
            second_user = AppUser(
                id=str(uuid.uuid4()), email=f"second-{suffix}@example.test",
                display_name="Second listener",
            )
            db.session.add_all([first_user, second_user])
            db.session.flush()

            progress = UserAlbumProgress(
                user_id=first_user.id, album_id=albums[0].id, explored=True,
            )
            db.session.add(progress)
            db.session.commit()

            first_map = get_user_progress_map(first_user.id)
            second_map = get_user_progress_map(second_user.id)

            self.assertIn(albums[0].id, first_map)
            self.assertNotIn(albums[0].id, second_map)
            self.assertTrue(album_is_unlocked(albums[1], first_user.id, first_map))
            self.assertFalse(album_is_unlocked(albums[1], second_user.id, second_map))
            self.assertEqual(genre_progress(genre, first_map)["explored"], 1)
            self.assertEqual(genre_progress(genre, second_map)["explored"], 0)

            db.session.delete(progress)
            db.session.delete(first_user)
            db.session.delete(second_user)
            db.session.commit()


if __name__ == "__main__":
    unittest.main()
