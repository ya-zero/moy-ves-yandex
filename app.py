import os
import re
import secrets
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import click
from flask import Flask, abort, flash, redirect, render_template, request, url_for
from flask_login import LoginManager, UserMixin, current_user, login_required, login_user, logout_user
from flask_wtf.csrf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

from db import database, program_for, save_measurement, setup_database
from yandex_login import configure_yandex
from report import DAYS, WEEKS, chart_data, week_dates, weekly_report, weight_text


class User(UserMixin):
    def __init__(self, row):
        self.id = row["id"]
        self.username = row["username"]


def parse_weight(value):
    match = re.fullmatch(r"([0-9]{1,3})(?:[.,]([0-9]))?", value.strip())
    if not match:
        raise ValueError("Введите вес с точностью до 0,1 кг.")
    weight = int(match[1]) * 10 + int(match[2] or 0)
    if not 0 < weight <= 5000:
        raise ValueError("Введите вес от 0,1 до 500 кг.")
    return weight


def parse_date(value):
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise ValueError("Укажите корректную дату.") from error


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        DATABASE=os.environ.get("WEIGHT_DB", str(Path(app.instance_path) / "weight.db")),
        SECRET_KEY=os.environ.get("WEIGHT_SECRET"),
        YANDEX_CLIENT_ID=os.environ.get("YANDEX_CLIENT_ID", ""),
        YANDEX_CLIENT_SECRET=os.environ.get("YANDEX_CLIENT_SECRET", ""),
        YANDEX_REDIRECT_URI=os.environ.get("YANDEX_REDIRECT_URI", ""),
        SESSION_COOKIE_SECURE=os.environ.get("WEIGHT_SECURE_COOKIE") == "1",
        SESSION_COOKIE_SAMESITE="Lax",
        TIMEZONE=os.environ.get("WEIGHT_TIMEZONE", "Europe/Berlin"),
    )
    if test_config:
        app.config.update(test_config)
    if os.environ.get("WEIGHT_BEHIND_PROXY") == "1":
        app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1)

    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)
    if not app.config["SECRET_KEY"]:
        Path(app.instance_path).mkdir(parents=True, exist_ok=True)
        secret_path = Path(app.instance_path) / "session.key"
        try:
            descriptor = os.open(secret_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(descriptor, "w") as key_file:
                key_file.write(secrets.token_hex(32))
        app.config["SECRET_KEY"] = secret_path.read_text().strip()
    setup_database(app)
    CSRFProtect(app)
    login_manager = LoginManager(app)
    login_manager.login_view = "login"
    login_manager.login_message = None
    timezone = ZoneInfo(app.config["TIMEZONE"])
    app.jinja_env.filters["weight"] = weight_text

    def today():
        return datetime.now(timezone).date()

    @login_manager.user_loader
    def load_user(user_id):
        row = database().execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return User(row) if row else None

    configure_yandex(app, load_user)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if current_user.is_authenticated:
            return redirect(url_for("home"))
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            row = database().execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
            password = request.form.get("password", "")
            if row and row["password_hash"] and len(password) <= 128 and check_password_hash(row["password_hash"], password):
                login_user(User(row))
                return redirect(url_for("home"))
            flash("Неверный логин или пароль.")
        return render_template("login.html")

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if current_user.is_authenticated:
            return redirect(url_for("home"))
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            if not re.fullmatch(r"[\w.-]{3,40}", username) or not 8 <= len(password) <= 128:
                flash("Логин: 3–40 букв, цифр или знаков _ . −. Пароль: 8–128 символов.")
            else:
                try:
                    with database() as connection:
                        cursor = connection.execute(
                            "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                            (username, generate_password_hash(password)),
                        )
                    login_user(load_user(cursor.lastrowid))
                    return redirect(url_for("home"))
                except sqlite3.IntegrityError:
                    flash("Этот логин уже занят.")
        return render_template("login.html", registration=True)

    @app.post("/logout")
    @login_required
    def logout():
        logout_user()
        return redirect(url_for("login"))

    @app.get("/")
    @login_required
    def home(edit_week=None, edit_error=None):
        program = program_for(current_user.id)
        if not program:
            return redirect(url_for("setup"))
        entries = database().execute(
            "SELECT * FROM measurements WHERE program_id = ? ORDER BY week", (program["id"],)
        ).fetchall()
        lookup = {entry["week"]: entry for entry in entries}
        start = date.fromisoformat(program["start_date"])
        now = today()
        weeks = weekly_report(start, now, lookup)
        goal = program["goal"]
        initial, latest = entries[0]["weight"], entries[-1]["weight"]
        remaining = max(0, latest - goal if initial >= goal else goal - latest)
        points, goal_y = chart_data(weeks, goal)
        return render_template("home.html", weeks=weeks, initial=initial, latest=latest,
                               goal=goal, remaining=remaining, points=points, goal_y=goal_y,
                               today=now, edit_week=edit_week, edit_error=edit_error,
                               current=next((week for week in weeks if week["current"]), None))

    @app.route("/start", methods=["GET", "POST"])
    @login_required
    def setup():
        if program_for(current_user.id):
            return redirect(url_for("home"))
        now = today()
        if request.method == "POST":
            try:
                start = parse_date(request.form.get("start", ""))
                if not date(1900, 1, 1) <= start <= now:
                    raise ValueError("Укажите дату начала с 1900 года по сегодня.")
                initial = parse_weight(request.form.get("initial", ""))
                goal = parse_weight(request.form.get("goal", ""))
                with database() as connection:
                    cursor = connection.execute(
                        "INSERT INTO programs (user_id, start_date, goal) VALUES (?, ?, ?)",
                        (current_user.id, start.isoformat(), goal),
                    )
                    save_measurement(cursor.lastrowid, 1, start, initial)
                return redirect(url_for("home"))
            except ValueError as error:
                flash(str(error))
            except sqlite3.IntegrityError:
                if program_for(current_user.id):
                    return redirect(url_for("home"))
                raise
        return render_template("start.html", today=now)

    @app.post("/week/<int:week>")
    @login_required
    def measurement(week):
        program = program_for(current_user.id)
        if not program or not 1 <= week <= WEEKS:
            abort(404)
        first, last = week_dates(date.fromisoformat(program["start_date"]), week)
        latest_date = min(last, today())
        if first > latest_date:
            abort(404)
        try:
            day = parse_date(request.form.get("date", ""))
            if not first <= day <= latest_date:
                raise ValueError("Дата должна быть внутри выбранной недели и не позднее сегодня.")
            weight = parse_weight(request.form.get("weight", ""))
        except ValueError as error:
            return home(edit_week=week, edit_error=str(error)), 422
        with database():
            save_measurement(program["id"], week, day, weight)
        return redirect(url_for("home", _anchor=f"week-{week}"), code=303)

    @app.cli.command("enable-password")
    @click.argument("username")
    @click.password_option()
    def enable_password(username, password):
        """Set a password for an existing profile that does not have one."""
        if not 8 <= len(password) <= 128:
            raise click.ClickException("Пароль должен содержать 8–128 символов.")
        with database() as connection:
            result = connection.execute(
                "UPDATE users SET password_hash = ? WHERE username = ? AND password_hash = ''",
                (generate_password_hash(password), username),
            )
            if result.rowcount != 1:
                raise click.ClickException("Профиль не найден или пароль уже установлен.")
        click.echo("Пароль установлен.")

    @app.cli.command("seed-demo")
    def seed_demo():
        """Create two local demonstration accounts once."""
        for username, initial, goal in (("demo", 924, 850), ("demo2", 755, 700)):
            start = today() - timedelta(days=35)
            with database() as connection:
                cursor = connection.execute(
                    "INSERT OR IGNORE INTO users (username, password_hash) VALUES (?, ?)",
                    (username, generate_password_hash("weight-demo-2026")),
                )
                if cursor.rowcount == 0:
                    continue
                program = connection.execute(
                    "INSERT INTO programs (user_id, start_date, goal) VALUES (?, ?, ?)",
                    (cursor.lastrowid, start.isoformat(), goal),
                )
                for week, delta in ((1, 0), (2, 6), (4, 16), (5, 22)):
                    day, _ = week_dates(start, week)
                    save_measurement(program.lastrowid, week, day, initial - delta)
        click.echo("Демо: demo / demo2. Пароль: weight-demo-2026")

    return app
