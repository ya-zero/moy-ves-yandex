import sqlite3

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS yandex_accounts (
    subject TEXT PRIMARY KEY NOT NULL,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS programs (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
    start_date TEXT NOT NULL,
    goal INTEGER NOT NULL CHECK(goal > 0)
);
CREATE TABLE IF NOT EXISTS measurements (
    program_id INTEGER NOT NULL REFERENCES programs(id),
    week INTEGER NOT NULL CHECK(week BETWEEN 1 AND 43),
    measured_on TEXT NOT NULL,
    weight INTEGER NOT NULL CHECK(weight > 0),
    PRIMARY KEY (program_id, week)
);
"""


def database():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def setup_database(app):
    @app.teardown_appcontext
    def close_database(error):
        connection = g.pop("db", None)
        if connection is not None:
            connection.close()

    with app.app_context():
        database().executescript(SCHEMA)


def program_for(user_id):
    return database().execute(
        "SELECT * FROM programs WHERE user_id = ?", (user_id,)
    ).fetchone()


def save_measurement(program_id, week, measured_on, weight):
    database().execute(
        """INSERT INTO measurements VALUES (?, ?, ?, ?)
           ON CONFLICT(program_id, week) DO UPDATE SET
               measured_on = excluded.measured_on, weight = excluded.weight""",
        (program_id, week, measured_on.isoformat(), weight),
    )
