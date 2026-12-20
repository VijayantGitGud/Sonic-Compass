"""Supabase Auth integration and per-user progress models for Sonic Compass."""
import os
import uuid
import base64
import hashlib
from datetime import datetime, timedelta

import requests
from cryptography.fernet import Fernet, InvalidToken
from flask import Blueprint, current_app, flash, g, jsonify, redirect, render_template, request, session, url_for
from flask_login import LoginManager, UserMixin, current_user, login_required, login_user, logout_user
from flask_wtf.csrf import CSRFProtect, generate_csrf


def init_accounts(app, db):
    """Register account models, CSRF protection, Flask-Login and auth routes."""
    is_vercel = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
    supabase_url = (os.environ.get("SUPABASE_URL") or "").rstrip("/")
    supabase_key = (
        os.environ.get("SUPABASE_ANON_KEY")
        or os.environ.get("SUPABASE_PUBLISHABLE_KEY")
        or ""
    )

    if is_vercel and not supabase_url:
        raise RuntimeError("SUPABASE_URL is missing from Vercel environment variables.")
    if is_vercel and not supabase_key:
        raise RuntimeError(
            "SUPABASE_ANON_KEY (or SUPABASE_PUBLISHABLE_KEY) is missing from Vercel."
        )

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
        email = db.Column(db.String(320), unique=True, nullable=False, index=True)
        display_name = db.Column(db.String(80), nullable=False)
        created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    class UserAlbumProgress(db.Model):
        __tablename__ = "user_album_progress"
        __table_args__ = (
            db.UniqueConstraint(
                "user_id", "album_id",
                name="uq_user_album_progress_user_album",
            ),
            db.Index(
                "ix_user_album_progress_user_explored", "user_id", "explored"
            ),
        )
        id = db.Column(db.Integer, primary_key=True)
        user_id = db.Column(
            db.String(36), db.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        )
        album_id = db.Column(
            db.Integer, db.ForeignKey("album.id", ondelete="CASCADE"),
            nullable=False,
        )
        explored = db.Column(db.Boolean, nullable=False, default=False)
        explored_at = db.Column(db.DateTime, nullable=True)
        album = db.relationship("Album", lazy="joined")

    class AuthSession(db.Model):
        __tablename__ = "auth_session"
        id = db.Column(db.String(36), primary_key=True)
        user_id = db.Column(
            db.String(36), db.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False, index=True,
        )
        access_token = db.Column(db.Text, nullable=False)
        refresh_token = db.Column(db.Text, nullable=False)
        access_expires_at = db.Column(db.DateTime, nullable=False)
        expires_at = db.Column(db.DateTime, nullable=False)
        created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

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

    def now_utc_naive():
        return datetime.utcnow()

    def token_cipher():
        # Derive an encryption key from the server-only Flask secret.
        # Changing SECRET_KEY invalidates stored sessions, so users must sign in again.
        key_material = hashlib.sha256(
            app.config["SECRET_KEY"].encode("utf-8")
        ).digest()
        return Fernet(base64.urlsafe_b64encode(key_material))

    def encrypt_token(value):
        return token_cipher().encrypt(value.encode("utf-8")).decode("ascii")

    def decrypt_token(value):
        return token_cipher().decrypt(value.encode("ascii")).decode("utf-8")

    def auth_request(method, endpoint, payload=None, params=None, access_token=None):
        """Call Supabase Auth without logging credentials or token values."""
        if not supabase_url or not supabase_key:
            return 503, {"message": "Authentication is not configured on the server."}

        headers = {"apikey": supabase_key, "Content-Type": "application/json"}
        if access_token:
            headers["Authorization"] = "Bearer " + access_token

        try:
            response = requests.request(
                method=method,
                url=f"{supabase_url}/auth/v1/{endpoint.lstrip('/')}",
                headers=headers,
                params=params,
                json=payload,
                timeout=15,
            )
        except requests.RequestException:
            current_app.logger.exception("Supabase Auth request failed.")
            return 503, {"message": "The authentication service is temporarily unavailable."}

        try:
            result = response.json()
        except ValueError:
            result = {}
        return response.status_code, result if isinstance(result, dict) else {}

    def callback_url():
        # Each Vercel preview has its own hostname. Send confirmation/recovery
        # links back to the same preview; production always uses the canonical SITE_URL.
        if os.environ.get("VERCEL_ENV") == "preview" and os.environ.get("VERCEL_URL"):
            site = "https://" + os.environ["VERCEL_URL"].strip("/")
        else:
            site = (os.environ.get("SITE_URL") or request.url_root).rstrip("/")
        return site + url_for("accounts.auth_callback")

    def establish_session(token_data):
        """Verify Supabase's access token and persist tokens on the server."""
        access_token = token_data.get("access_token")
        refresh_token = token_data.get("refresh_token")
        if not access_token or not refresh_token:
            return False, "Supabase did not return a complete login session."

        status, user_data = auth_request("GET", "user", access_token=access_token)
        if status != 200 or not user_data.get("id") or not user_data.get("email"):
            return False, "The returned authentication session could not be verified."

        user_id = str(user_data["id"])
        email = str(user_data["email"]).strip().lower()
        metadata = user_data.get("user_metadata") or {}
        display_name = str(
            metadata.get("display_name") or email.split("@", 1)[0]
        ).strip()[:80] or "Music explorer"

        user = db.session.get(AppUser, user_id)
        if user is None:
            user = AppUser(id=user_id, email=email, display_name=display_name)
            db.session.add(user)
        else:
            user.email = email
            user.display_name = display_name

        now = now_utc_naive()
        try:
            expires_in = max(60, int(token_data.get("expires_in") or 3600))
        except (TypeError, ValueError):
            expires_in = 3600

        auth_session = AuthSession(
            id=str(uuid.uuid4()),
            user_id=user_id,
            access_token=encrypt_token(access_token),
            refresh_token=encrypt_token(refresh_token),
            access_expires_at=now + timedelta(seconds=expires_in),
            expires_at=now + timedelta(days=30),
        )
        db.session.add(auth_session)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Could not persist the account session.")
            return False, "Your account was authenticated, but the app could not start a session."

        session.clear()
        login_user(user, remember=False, fresh=True)
        session["supabase_session_id"] = auth_session.id
        session.permanent = True
        g.supabase_session = auth_session
        return True, None

    @app.before_request
    def refresh_supabase_session():
        """Refresh expiring tokens before protected pages use the current account."""
        g.supabase_session = None
        if not current_user.is_authenticated:
            return

        session_id = session.get("supabase_session_id")
        auth_session = db.session.get(AuthSession, str(session_id)) if session_id else None
        if (
            auth_session is None
            or auth_session.user_id != str(current_user.id)
            or auth_session.expires_at <= now_utc_naive()
        ):
            if auth_session is not None:
                db.session.delete(auth_session)
                db.session.commit()
            logout_user()
            session.clear()
            return

        if auth_session.access_expires_at <= now_utc_naive() + timedelta(seconds=90):
            try:
                refresh_token = decrypt_token(auth_session.refresh_token)
            except (InvalidToken, ValueError, UnicodeDecodeError):
                db.session.delete(auth_session)
                db.session.commit()
                logout_user()
                session.clear()
                return

            status, token_data = auth_request(
                "POST",
                "token",
                params={"grant_type": "refresh_token"},
                payload={"refresh_token": refresh_token},
            )
            if (
                status == 200
                and token_data.get("access_token")
                and token_data.get("refresh_token")
            ):
                now = now_utc_naive()
                try:
                    expires_in = max(60, int(token_data.get("expires_in") or 3600))
                except (TypeError, ValueError):
                    expires_in = 3600
                auth_session.access_token = encrypt_token(token_data["access_token"])
                auth_session.refresh_token = encrypt_token(token_data["refresh_token"])
                auth_session.access_expires_at = now + timedelta(seconds=expires_in)
                auth_session.expires_at = now + timedelta(days=30)
                db.session.commit()
            elif status in (400, 401, 403):
                db.session.delete(auth_session)
                db.session.commit()
                logout_user()
                session.clear()
                return
            else:
                current_app.logger.warning(
                    "Supabase token refresh temporarily failed (HTTP %s).", status
                )

        g.supabase_session = auth_session

    bp = Blueprint("accounts", __name__)

    @bp.route("/signup", methods=["GET", "POST"])
    def signup():
        if current_user.is_authenticated:
            return redirect(url_for("home"))

        if request.method == "POST":
            display_name = (request.form.get("display_name") or "").strip()
            email = (request.form.get("email") or "").strip().lower()
            password = request.form.get("password") or ""
            confirm_password = request.form.get("confirm_password") or ""

            if len(display_name) < 2 or len(display_name) > 80:
                flash("Please enter a display name between 2 and 80 characters.", "error")
                return render_template("signup.html")
            if (
                len(email) > 320
                or "@" not in email
                or "." not in email.rsplit("@", 1)[-1]
            ):
                flash("Please enter a valid email address.", "error")
                return render_template("signup.html")
            if len(password) < 8:
                flash("Your password must contain at least 8 characters.", "error")
                return render_template("signup.html")
            if len(password) > 128:
                flash("Please use a password of 128 characters or fewer.", "error")
                return render_template("signup.html")
            if password != confirm_password:
                flash("Your passwords do not match.", "error")
                return render_template("signup.html")

            status, data = auth_request(
                "POST",
                "signup",
                params={"redirect_to": callback_url()},
                payload={
                    "email": email,
                    "password": password,
                    "data": {"display_name": display_name},
                },
            )
            if status not in (200, 201):
                if status == 429:
                    message = "Too many attempts. Please wait a little and try again."
                elif status == 503:
                    message = "Account registration is temporarily unavailable. Please try again later."
                else:
                    message = str(
                        data.get("msg")
                        or data.get("message")
                        or data.get("error_description")
                        or "We could not create that account. Check the details and try again."
                    )[:240]
                flash(message, "error")
                return render_template("signup.html")

            if data.get("access_token") and data.get("refresh_token"):
                ok, error = establish_session(data)
                if not ok:
                    flash(error, "error")
                    return render_template("login.html")
                flash("Welcome to Sonic Compass. Your personal map is ready.", "success")
                return redirect(url_for("home"))

            flash(
                "Your account was created. Check your email and follow the confirmation link before signing in.",
                "success",
            )
            return redirect(url_for("accounts.login"))

        return render_template("signup.html")

    @bp.route("/login", methods=["GET", "POST"])
    def login():
        if current_user.is_authenticated:
            return redirect(url_for("home"))

        if request.method == "POST":
            email = (request.form.get("email") or "").strip().lower()
            password = request.form.get("password") or ""
            if not email or not password:
                flash("Enter your email address and password.", "error")
                return render_template("login.html")

            status, data = auth_request(
                "POST",
                "token",
                params={"grant_type": "password"},
                payload={"email": email, "password": password},
            )
            if status != 200:
                if status == 429:
                    flash("Too many sign-in attempts. Please wait and try again.", "error")
                elif status == 503:
                    flash("Sign-in is temporarily unavailable. Please try again later.", "error")
                else:
                    flash("That email and password combination was not accepted.", "error")
                return render_template("login.html")

            ok, error = establish_session(data)
            if not ok:
                flash(error, "error")
                return render_template("login.html")
            flash("Welcome back.", "success")
            return redirect(url_for("home"))

        return render_template("login.html")

    @bp.post("/logout")
    @login_required
    def logout():
        auth_session = getattr(g, "supabase_session", None)
        if auth_session is not None:
            try:
                access_token = decrypt_token(auth_session.access_token)
                auth_request(
                    "POST",
                    "logout",
                    params={"scope": "local"},
                    access_token=access_token,
                )
            except (InvalidToken, ValueError, UnicodeDecodeError):
                current_app.logger.warning("Stored auth session could not be decrypted during logout.")
            db.session.delete(auth_session)
            db.session.commit()
        logout_user()
        session.clear()
        flash("You have been signed out.", "success")
        return redirect(url_for("accounts.login"))

    @bp.route("/forgot-password", methods=["GET", "POST"])
    def forgot_password():
        if current_user.is_authenticated:
            return redirect(url_for("home"))

        if request.method == "POST":
            email = (request.form.get("email") or "").strip().lower()
            if email and len(email) <= 320:
                recovery_redirect = callback_url() + "?flow=recovery"
                status, _data = auth_request(
                    "POST",
                    "recover",
                    params={"redirect_to": recovery_redirect},
                    payload={"email": email},
                )
                if status >= 500:
                    flash("Password recovery is temporarily unavailable. Please try again later.", "error")
                    return render_template("forgot_password.html")

            # Keep the response identical for existing and unknown email addresses.
            flash(
                "If an account exists for that address, a password-reset email will be sent.",
                "success",
            )
            return redirect(url_for("accounts.login"))

        return render_template("forgot_password.html")

    @bp.route("/reset-password", methods=["GET", "POST"])
    @login_required
    def reset_password():
        if request.method == "POST":
            password = request.form.get("password") or ""
            confirm_password = request.form.get("confirm_password") or ""
            if len(password) < 8 or len(password) > 128:
                flash("Choose a password between 8 and 128 characters.", "error")
                return render_template("reset_password.html")
            if password != confirm_password:
                flash("Your passwords do not match.", "error")
                return render_template("reset_password.html")

            auth_session = getattr(g, "supabase_session", None)
            if auth_session is None:
                logout_user()
                session.clear()
                flash("Please sign in again before changing your password.", "error")
                return redirect(url_for("accounts.login"))

            status, _data = auth_request(
                "PUT",
                "user",
                payload={"password": password},
                access_token=decrypt_token(auth_session.access_token),
            )
            if status != 200:
                flash("Your password could not be updated. Please try again.", "error")
                return render_template("reset_password.html")

            flash("Your password has been updated.", "success")
            return redirect(url_for("home"))

        return render_template("reset_password.html")

    @bp.get("/auth/callback")
    def auth_callback():
        return render_template(
            "auth_callback.html",
            callback_csrf_token=generate_csrf(),
        )

    @bp.post("/auth/complete")
    def complete_auth():
        body = request.get_json(silent=True) or {}
        token_data = {
            "access_token": body.get("access_token"),
            "refresh_token": body.get("refresh_token"),
            "expires_in": body.get("expires_in", 3600),
        }
        auth_type = str(body.get("type") or "")
        ok, error = establish_session(token_data)
        if not ok:
            return jsonify({"ok": False, "message": error}), 401
        destination = (
            url_for("accounts.reset_password")
            if auth_type == "recovery"
            else url_for("home")
        )
        return jsonify({"ok": True, "redirect_url": destination})

    app.register_blueprint(bp)
    return AppUser, UserAlbumProgress, AuthSession, login_required
