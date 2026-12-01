import base64
import hashlib
import secrets
import time
from urllib.parse import urlencode, urlsplit

import requests

from flask import abort, flash, redirect, request, session, url_for
from flask_login import current_user, login_user
from requests.exceptions import RequestException

from db import database


def configure_yandex(app, load_user):
    client_id = app.config["YANDEX_CLIENT_ID"]
    client_secret = app.config["YANDEX_CLIENT_SECRET"]
    redirect_uri = app.config["YANDEX_REDIRECT_URI"]
    app.jinja_env.globals["yandex_enabled"] = bool(client_id and client_secret and redirect_uri)
    if not any((client_id, client_secret, redirect_uri)):
        return
    if not app.jinja_env.globals["yandex_enabled"]:
        raise ValueError("Set YANDEX_CLIENT_ID, YANDEX_CLIENT_SECRET and YANDEX_REDIRECT_URI together.")
    url = urlsplit(redirect_uri)
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.path != "/auth/yandex/callback" or url.query or url.fragment):
        raise ValueError("YANDEX_REDIRECT_URI must be an HTTPS URL ending in /auth/yandex/callback.")

    @app.context_processor
    def yandex_status():
        linked = current_user.is_authenticated and database().execute(
            "SELECT 1 FROM yandex_accounts WHERE user_id = ?", (current_user.id,)
        ).fetchone() is not None
        return {"yandex_linked": linked}

    @app.post("/auth/yandex")
    def yandex_start():
        link = request.form.get("intent") == "link"
        if link != current_user.is_authenticated:
            abort(403)
        if link and database().execute(
            "SELECT 1 FROM yandex_accounts WHERE user_id = ?", (current_user.id,)
        ).fetchone():
            return redirect(url_for("home"))
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        session["yandex_flow"] = {
            "state": state, "verifier": verifier, "started": int(time.time()),
            "user_id": current_user.id if link else None,
        }
        query = urlencode({
            "response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri,
            "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
            "force_confirm": "yes",
        })
        return redirect("https://oauth.yandex.ru/authorize?" + query)

    @app.get("/auth/yandex/callback")
    def yandex_callback():
        flow = session.get("yandex_flow")
        if (not flow or request.args.get("state") != flow["state"]
                or time.time() - flow["started"] > 600):
            abort(400, "Недействительный запрос входа через Яндекс ID.")
        session.pop("yandex_flow")
        owner = flow["user_id"]
        active_user = current_user.id if current_user.is_authenticated else None
        if owner != active_user:
            abort(400, "Сеанс изменился. Начните вход заново.")
        target = "home" if owner is not None else "login"
        code = request.args.get("code")
        try:
            if request.args.get("error") or not code:
                raise ValueError("Missing authorization code")
            subject = fetch_yandex_subject(code, flow["verifier"], client_id, client_secret)
        except (RequestException, ValueError):
            flash("Вход через Яндекс ID не завершён. Попробуйте ещё раз.")
            return redirect(url_for(target))

        user_id, message = resolve_yandex_account(subject, owner)
        if message:
            flash(message)
        elif owner is None:
            login_user(load_user(user_id))
            target = "home"
        return redirect(url_for(target))


def fetch_yandex_subject(code, verifier, client_id, client_secret):
    token = requests.post(
        "https://oauth.yandex.ru/token",
        data={"grant_type": "authorization_code", "code": code, "code_verifier": verifier},
        auth=(client_id, client_secret), timeout=10, allow_redirects=False,
    )
    token.raise_for_status()
    payload = token.json()
    access_token = payload.get("access_token") if isinstance(payload, dict) else None
    if not isinstance(access_token, str) or not access_token or any(c.isspace() for c in access_token):
        raise ValueError("Invalid OAuth token response")
    profile = requests.get(
        "https://login.yandex.ru/info", params={"format": "json"},
        headers={"Authorization": "OAuth " + access_token}, timeout=10, allow_redirects=False,
    )
    profile.raise_for_status()
    identity = profile.json()
    if not isinstance(identity, dict) or identity.get("client_id") != client_id:
        raise ValueError("Unexpected OAuth client")
    subject = identity.get("id")
    if not isinstance(subject, str) or not 1 <= len(subject) <= 255:
        raise ValueError("Invalid Yandex account ID")
    return subject


def resolve_yandex_account(subject, owner):
    with database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT user_id FROM yandex_accounts WHERE subject = ?", (subject,)
        ).fetchone()
        if owner is None and row:
            return row["user_id"], None
        if owner is not None:
            if row:
                return owner, ("Яндекс ID уже привязан к этому аккаунту." if row["user_id"] == owner
                               else "Этот аккаунт Яндекс ID уже связан с другим профилем.")
            existing = connection.execute(
                "SELECT 1 FROM yandex_accounts WHERE user_id = ?", (owner,)
            ).fetchone()
            if existing:
                return owner, "К вашему профилю уже привязан аккаунт Яндекс ID."
        else:
            username = "yandex-" + secrets.token_hex(12)
            owner = connection.execute(
                "INSERT INTO users (username, password_hash) VALUES (?, '')", (username,)
            ).lastrowid
        connection.execute(
            "INSERT INTO yandex_accounts (subject, user_id) VALUES (?, ?)", (subject, owner)
        )
        return owner, None
