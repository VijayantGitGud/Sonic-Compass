"""Username/password accounts and per-user progress for Sonic Compass."""
import os
import re
import uuid
from sqlalchemy import text
from datetime import timedelta

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import (
    LoginManager, UserMixin, current_user, login_required, login_user, logout_user,
)
from flask_wtf.csrf import CSRFProtect
from werkzeug.security import check_password_hash, generate_password_hash


def init_accounts(app, db):
    """Register local username/password authentication and account models."""
    is_vercel = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
    app.config.update(
        SESSION_COOKIE_NAME="sonic_compass_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=is_vercel,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        SESSION_REFRESH_EACH_REQUEST=False,
        WTF_CSRF_TIME_LIMIT=3600,
    )

    class AppUser(db.Model, UserMixin):
        __tablename__ = "app_user"
        id = db.Column(db.String(36), primary_key=True)
        # email is retained as a nullable legacy column for compatibility with
        # accounts created during the earlier Supabase-auth experiment.
        email = db.Column(db.String(320), unique=True, nullable=True, index=True)
        username = db.Column(db.String(24), unique=True, nullable=False, index=True)
        password_hash = db.Column(db.String(256), nullable=False)
        display_name = db.Column(db.String(80), nullable=False)
        created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())

    class UserAlbumProgress(db.Model):
        __tablename__ = "user_album_progress"
        __table_args__ = (
            db.UniqueConstraint("user_id", "album_id", name="uq_user_album_progress_user_album"),
            db.Index("ix_user_album_progress_user_explored", "user_id", "explored"),
        )
        id = db.Column(db.Integer, primary_key=True)
        user_id = db.Column(
            db.String(36), db.ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False
        )
        album_id = db.Column(
            db.Integer, db.ForeignKey("album.id", ondelete="CASCADE"), nullable=False
        )
        explored = db.Column(db.Boolean, nullable=False, default=False)
        explored_at = db.Column(db.DateTime, nullable=True)
        album = db.relationship("Album", lazy="joined")

    # Keep the legacy table mapping so an existing database remains compatible.
    class AuthSession(db.Model):
        __tablename__ = "auth_session"
        id = db.Column(db.String(36), primary_key=True)
        user_id = db.Column(
            db.String(36), db.ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True
        )
        access_token = db.Column(db.Text, nullable=False)
        refresh_token = db.Column(db.Text, nullable=False)
        access_expires_at = db.Column(db.DateTime, nullable=False)
        expires_at = db.Column(db.DateTime, nullable=False)
        created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())

    CSRFProtect(app)
    login_manager = LoginManager()
    login_manager.login_view = "accounts.login"
    login_manager.login_message = "Please sign in to access your personal music compass."
    login_manager.login_message_category = "info"
    login_manager.session_protection = "basic"
    login_manager.init_app(app)

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(AppUser, str(user_id))

    bp = Blueprint("accounts", __name__)

    @bp.route("/signup", methods=["GET", "POST"])
    def signup():
        if current_user.is_authenticated:
            return redirect(url_for("home"))

        if request.method == "POST":
            username = (request.form.get("username") or "").strip().lower()
            password = request.form.get("password") or ""
            confirm_password = request.form.get("confirm_password") or ""

            if not re.fullmatch(r"[a-z0-9_]{3,24}", username):
                flash("Username must be 3–24 characters: lowercase letters, numbers or underscores.", "error")
                return render_template("signup.html")
            if AppUser.query.filter_by(username=username).first():
                flash("That username is already taken. Please choose another.", "error")
                return render_template("signup.html")
            if len(password) < 10:
                flash("Choose a password with at least 10 characters.", "error")
                return render_template("signup.html")
            if len(password) > 128:
                flash("Please use a password of 128 characters or fewer.", "error")
                return render_template("signup.html")
            if password != confirm_password:
                flash("Your passwords do not match.", "error")
                return render_template("signup.html")

            # The first real account inherits the original single-user explored
            # albums, so the owner's existing listening history is not lost.
            first_real_account = AppUser.query.filter(AppUser.password_hash != "!").count() == 0
            user = AppUser(
                id=str(uuid.uuid4()),
                username=username,
                password_hash=generate_password_hash(password),
                display_name=username,
            )
            db.session.add(user)
            try:
                db.session.flush()
                if first_real_account:
                    legacy_rows = db.session.execute(
                        text("SELECT id, explored_at FROM album WHERE explored = TRUE")
                    ).all()
                    for row in legacy_rows:
                        db.session.add(UserAlbumProgress(
                            user_id=user.id,
                            album_id=row.id,
                            explored=True,
                            explored_at=row.explored_at,
                        ))
                db.session.commit()
            except Exception:
                db.session.rollback()
                flash("We couldn't create your account just now. Please try again.", "error")
                return render_template("signup.html")

            session.clear()
            login_user(user, remember=False, fresh=True)
            session.permanent = True
            flash("Welcome to Sonic Compass. Your personal map is ready.", "success")
            return redirect(url_for("home"))

        return render_template("signup.html")

    @bp.route("/login", methods=["GET", "POST"])
    def login():
        if current_user.is_authenticated:
            return redirect(url_for("home"))

        if request.method == "POST":
            username = (request.form.get("username") or "").strip().lower()
            password = request.form.get("password") or ""
            user = AppUser.query.filter_by(username=username).first() if username else None
            if user is None or user.password_hash == "!" or not check_password_hash(user.password_hash, password):
                flash("That username and password combination was not accepted.", "error")
                return render_template("login.html")

            session.clear()
            login_user(user, remember=False, fresh=True)
            session.permanent = True
            flash("Welcome back.", "success")
            return redirect(url_for("home"))

        return render_template("login.html")

    @bp.post("/logout")
    @login_required
    def logout():
        logout_user()
        session.clear()
        flash("You have been signed out.", "success")
        return redirect(url_for("accounts.login"))

    app.register_blueprint(bp)
    return AppUser, UserAlbumProgress, AuthSession, login_required
