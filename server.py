#!/usr/bin/env python3
"""Small application server for Biblio with SQLite and MongoDB storage."""

import base64
import binascii
import datetime
import gzip
import io
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import sqlite3
import ssl
import threading
import time
import urllib.request
import urllib.error
from contextlib import contextmanager
from http.cookies import CookieError
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from pymongo import ASCENDING, DESCENDING, MongoClient, ReturnDocument
from pymongo.errors import DuplicateKeyError
from PIL import Image, UnidentifiedImageError
from photographers_api import dispatch_photographers_api, make_photo_thumbnail
from dnd_solo import DND_SOLO_SCENARIOS, dnd_solo_initial_state, dnd_solo_transition
from chess_online_api import dispatch_chess_api
from bunker_online_api import dispatch_bunker_api


ROOT = Path(__file__).resolve().parent
ACHIEVEMENT_CATALOG = json.loads((ROOT / "achievements.json").read_text(encoding="utf-8"))
DATABASE_PATH = Path(os.environ.get("BIBLIO_DB_PATH", ROOT / "data" / "biblio.sqlite3"))
MONGODB_URI = os.environ.get("MONGODB_URI", "")
MONGODB_DATABASE = os.environ.get("MONGODB_DATABASE", "biblio")
SESSION_COOKIE = "biblio_session"
SESSION_SECONDS = 60 * 60 * 24 * 14
PASSWORD_ITERATIONS = 310_000
MAX_REQUEST_BYTES = 2_000_000
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s.]+(?:\.[^@\s.]+)+$")
GMAIL_SCRIPT_URL = os.environ.get("GMAIL_SCRIPT_URL", "").strip()
GMAIL_SCRIPT_SECRET = os.environ.get("GMAIL_SCRIPT_SECRET", "").strip()
EMAIL_CODE_TTL = 600
EMAIL_CODE_MAX_ATTEMPTS = 5
_RATE_LIMITS = {}
_RATE_LIMIT_LOCK = threading.Lock()
GAME_CATALOG_SEED = (
    {
        "slug": "dnd",
        "title": "Dungeons & Dragons",
        "description": (
            "Dungeons & Dragons — настольная ролевая игра, в которой участники вместе "
            "рассказывают историю о приключениях в фэнтезийном мире. Каждый игрок "
            "создаёт героя: выбирает происхождение, класс, способности и собственный "
            "путь, а ведущий описывает мир, играет за его обитателей и задаёт события "
            "кампании. Решения героев определяют, куда повернёт история, а исход "
            "рискованных действий часто решается броском двадцатигранного кубика и "
            "характеристиками персонажа. Партия может быть исследованием древних "
            "руин, дипломатией, расследованием или сражением — правила помогают "
            "сделать приключение общим, но главное в D&D — воображение, выбор и "
            "истории, которые игроки создают вместе."
        ),
        "cover_symbol": "D20",
        "cover_theme": "fantasy",
    },
    {
        "slug": "bunker-online",
        "title": "BunkerOnline",
        "description": (
            "Многопользовательская игра о выживании после глобальной катастрофы. Собирай "
            "комнату из реальных аккаунтов Biblio, выбирай сценарий и сложность, раскрывай "
            "личные карты, обсуждай события и голосуй за место в убежище. Играют только "
            "реальные участники Biblio — без автоматических игровых персонажей."
        ),
        "cover_symbol": "☢",
        "cover_theme": "bunker",
    },
    {
        "slug": "chess",
        "title": "Шахматы",
        "description": (
            "Классические шахматы для двух игроков Biblio. Создавай комнату, приглашай "
            "соперника по коду и играй с полной проверкой правил: рокировка, взятие на "
            "проходе, превращение пешки, шах, мат, пат и ничья. Ходы синхронизируются "
            "между участниками, а партия сохраняется при переподключении."
        ),
        "cover_symbol": "♟",
        "cover_theme": "chess",
    },
)
GAME_CATALOG_PRESENCE_SECONDS = 45

_MONGO_CLIENTS = {}
_MONGO_CLIENTS_LOCK = threading.Lock()


@contextmanager
def connect_db():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 10000")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def get_mongo_database():
    if not MONGODB_URI:
        raise RuntimeError("MONGODB_URI is required to use MongoDB.")
    with _MONGO_CLIENTS_LOCK:
        client = _MONGO_CLIENTS.get(MONGODB_URI)
        if client is None:
            client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
            _MONGO_CLIENTS[MONGODB_URI] = client
    return client[MONGODB_DATABASE]


def next_mongo_id(db, collection):
    counter = db.counters.find_one_and_update(
        {"_id": collection},
        {"$inc": {"value": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return counter["value"]


def utc_timestamp():
    return (
        datetime.datetime.now(datetime.timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )

def calculate_account_age_days(created_at, today=None):
    if not created_at:
        return 0
    try:
        created = datetime.datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
        if created.tzinfo is None:
            created = created.replace(tzinfo=datetime.timezone.utc)
        current_day = today or datetime.datetime.now(datetime.timezone.utc).date()
        return max(0, (current_day - created.astimezone(datetime.timezone.utc).date()).days)
    except (TypeError, ValueError, OverflowError):
        return 0


def calculate_active_day_streak(activity_dates, today=None):
    dates = {str(value)[:10] for value in activity_dates if value}
    current_day = today or datetime.datetime.now(datetime.timezone.utc).date()
    if current_day.isoformat() not in dates:
        current_day -= datetime.timedelta(days=1)
    streak = 0
    while current_day.isoformat() in dates:
        streak += 1
        current_day -= datetime.timedelta(days=1)
    return streak


def initialize_db():
    if MONGODB_URI:
        db = get_mongo_database()
        db.users.create_index([("id", ASCENDING)], unique=True)
        db.users.create_index([("email", ASCENDING)], unique=True)
        db.follows.create_index([("follower_id", ASCENDING), ("followed_id", ASCENDING)], unique=True)
        db.follows.create_index([("followed_id", ASCENDING), ("created_at", DESCENDING)])
        db.follows.create_index([("follower_id", ASCENDING), ("created_at", DESCENDING)])
        db.notifications.create_index([("recipient_id", ASCENDING), ("created_at", DESCENDING)])
        db.notifications.create_index([("recipient_id", ASCENDING), ("read_at", ASCENDING)])
        db.direct_messages.create_index([("id", ASCENDING)], unique=True)
        db.direct_messages.create_index([("sender_id", ASCENDING), ("recipient_id", ASCENDING), ("created_at", DESCENDING)])
        db.direct_messages.create_index([("recipient_id", ASCENDING), ("sender_id", ASCENDING), ("read_at", ASCENDING)])
        db.club_topics.create_index([("updated_at", DESCENDING), ("id", DESCENDING)])
        db.club_messages.create_index([("topic_id", ASCENDING), ("created_at", ASCENDING)])
        db.club_messages.create_index([("user_id", ASCENDING), ("topic_id", ASCENDING)])
        db.user_achievements.create_index([("user_id", ASCENDING), ("achievement_id", ASCENDING)], unique=True)
        db.user_activity_days.create_index([("user_id", ASCENDING), ("activity_date", ASCENDING)], unique=True)
        db.user_book_library.create_index([("user_id", ASCENDING), ("book_id", ASCENDING)], unique=True)
        db.user_book_library.create_index([("user_id", ASCENDING), ("updated_at", DESCENDING)])
        db.bookmarks.create_index([("user_id", ASCENDING), ("book_id", ASCENDING), ("chapter", ASCENDING)], unique=True)
        db.bookmarks.create_index([("book_id", ASCENDING), ("chapter", ASCENDING)])
        db.book_reviews.create_index([("book_id", ASCENDING), ("user_id", ASCENDING)], unique=True)
        db.book_reviews.create_index([("book_id", ASCENDING), ("created_at", DESCENDING)])
        db.books.create_index([("id", ASCENDING)], unique=True)
        db.books.create_index([("status", ASCENDING), ("updated_at", DESCENDING), ("id", DESCENDING)])
        db.books.create_index([("owner_id", ASCENDING), ("updated_at", DESCENDING), ("id", DESCENDING)])
        db.sessions.create_index([("token_hash", ASCENDING)], unique=True)
        db.sessions.create_index([("expires_at", ASCENDING)])
        db.pending_email_verifications.create_index([("email", ASCENDING)], unique=True)
        db.pending_email_verifications.create_index([("expires_at", ASCENDING)], expireAfterSeconds=0)
        db.pending_email_changes.create_index([("user_id", ASCENDING)], unique=True)
        db.pending_email_changes.create_index([("email", ASCENDING)], unique=True)
        db.pending_email_changes.create_index([("expires_at", ASCENDING)], expireAfterSeconds=0)
        db.newsletter_subscribers.create_index([("email", ASCENDING)], unique=True)
        db.games.create_index([("id", ASCENDING)], unique=True)
        db.games.create_index([("access", ASCENDING), ("updated_at", DESCENDING), ("id", DESCENDING)])
        db.games.create_index([("owner_id", ASCENDING), ("updated_at", DESCENDING), ("id", DESCENDING)])
        db.chess_rooms.create_index([("code", ASCENDING)], unique=True)
        db.chess_rooms.create_index([("status", ASCENDING), ("updated_at", DESCENDING)])
        db.bunker_rooms.create_index([("code", ASCENDING)], unique=True)
        db.bunker_rooms.create_index([("updated_at", DESCENDING)])
        db.game_participants.create_index([("game_id", ASCENDING), ("user_id", ASCENDING)], unique=True)
        db.book_ratings.create_index(
            [("book_id", ASCENDING), ("user_id", ASCENDING)], unique=True
        )
        db.game_catalog.create_index([("slug", ASCENDING)], unique=True)
        db.game_catalog_ratings.create_index(
            [("game_slug", ASCENDING), ("user_id", ASCENDING)], unique=True
        )
        db.game_catalog_presence.create_index(
            [("game_slug", ASCENDING), ("viewer_token", ASCENDING)], unique=True
        )
        db.game_catalog_presence.create_index([("expires_at", ASCENDING)])
        db.photographer_profiles.create_index([("user_id", ASCENDING)], unique=True)
        db.photographer_photos.create_index([("id", ASCENDING)], unique=True)
        db.photographer_photos.create_index([("user_id", ASCENDING), ("created_at", DESCENDING)])
        db.photographer_photos.create_index([("status", ASCENDING), ("created_at", DESCENDING)])
        db.photographer_photos.create_index([("status", ASCENDING), ("created_at", DESCENDING), ("id", DESCENDING)])
        db.photographer_albums.create_index([("id", ASCENDING)], unique=True)
        db.photographer_follows.create_index([("user_id", ASCENDING), ("target_user_id", ASCENDING)], unique=True)
        db.photographer_follows.create_index([("target_user_id", ASCENDING), ("created_at", DESCENDING)])
        db.photographer_likes.create_index([("user_id", ASCENDING), ("photo_id", ASCENDING)], unique=True)
        db.photographer_likes.create_index([("photo_id", ASCENDING), ("user_id", ASCENDING)])
        db.photographer_favorites.create_index([("user_id", ASCENDING), ("photo_id", ASCENDING)], unique=True)
        db.photographer_favorites.create_index([("photo_id", ASCENDING), ("user_id", ASCENDING)])
        db.photographer_comments.create_index([("photo_id", ASCENDING), ("created_at", ASCENDING)])
        for game in GAME_CATALOG_SEED:
            db.game_catalog.update_one(
                {"slug": game["slug"]},
                {
                    "$set": {"description": game["description"]},
                    "$setOnInsert": {
                        key: value for key, value in game.items() if key != "description"
                    },
                },
                upsert=True,
            )
        db.games.update_many(
            {"catalog_game_slug": {"$exists": False}},
            {"$set": {"catalog_game_slug": "dnd"}},
        )
        for collection in ("users", "books", "games", "game_participants", "game_characters", "game_sessions", "xp_history"):
            maximum = db[collection].find_one(sort=[("id", DESCENDING)])
            db.counters.update_one(
                {"_id": collection},
                {"$setOnInsert": {"value": maximum["id"] if maximum else 0}},
                upsert=True,
            )
        return
    with connect_db() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                display_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            );
            CREATE TABLE IF NOT EXISTS follows (
                follower_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                followed_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                PRIMARY KEY (follower_id, followed_id),
                CHECK (follower_id <> followed_id)
            );
            CREATE INDEX IF NOT EXISTS follows_followed_idx ON follows(followed_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS follows_follower_idx ON follows(follower_id, created_at DESC);
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY,
                recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                actor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                type TEXT NOT NULL,
                target_id INTEGER,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                read_at TEXT
            );
            CREATE INDEX IF NOT EXISTS notifications_recipient_idx ON notifications(recipient_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS notifications_unread_idx ON notifications(recipient_id, read_at);
            CREATE TABLE IF NOT EXISTS direct_messages (
                id INTEGER PRIMARY KEY,
                sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                body TEXT NOT NULL,
                created_at TEXT NOT NULL,
                read_at TEXT,
                CHECK(sender_id <> recipient_id)
            );
            CREATE INDEX IF NOT EXISTS direct_messages_sender_recipient_idx ON direct_messages(sender_id, recipient_id, created_at DESC, id DESC);
            CREATE INDEX IF NOT EXISTS direct_messages_recipient_sender_read_idx ON direct_messages(recipient_id, sender_id, read_at, created_at DESC, id DESC);
            CREATE TABLE IF NOT EXISTS club_topics (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'Общее',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS club_topics_updated_idx ON club_topics(updated_at DESC, id DESC);
            CREATE TABLE IF NOT EXISTS club_messages (
                id INTEGER PRIMARY KEY,
                topic_id INTEGER NOT NULL REFERENCES club_topics(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                body TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS club_messages_topic_idx ON club_messages(topic_id, created_at);
            CREATE INDEX IF NOT EXISTS club_messages_user_idx ON club_messages(user_id, topic_id);
            CREATE TABLE IF NOT EXISTS user_achievements (user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, achievement_id INTEGER NOT NULL, unlocked_at TEXT NOT NULL, PRIMARY KEY (user_id, achievement_id));
            CREATE TABLE IF NOT EXISTS user_activity_days (user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, activity_date TEXT NOT NULL, PRIMARY KEY (user_id, activity_date));
            CREATE TABLE IF NOT EXISTS pending_email_verifications (
                email TEXT PRIMARY KEY COLLATE NOCASE,
                display_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                code_hash TEXT NOT NULL,
                expires_at INTEGER NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS pending_email_changes (
                user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                code_hash TEXT NOT NULL,
                expires_at INTEGER NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS sessions_expires_idx ON sessions(expires_at);
            CREATE TABLE IF NOT EXISTS books (
                id INTEGER PRIMARY KEY,
                owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                author TEXT NOT NULL,
                genre TEXT NOT NULL,
                age_rating TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                cover_data TEXT NOT NULL DEFAULT '',
                language TEXT NOT NULL DEFAULT 'Русский',
                tags TEXT NOT NULL DEFAULT '[]',
                page_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL CHECK (status IN ('draft', 'published')),
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            );
            CREATE INDEX IF NOT EXISTS books_public_idx ON books(status, updated_at DESC);
            CREATE INDEX IF NOT EXISTS books_owner_idx ON books(owner_id, updated_at DESC);
            CREATE TABLE IF NOT EXISTS chapters (
                id INTEGER PRIMARY KEY,
                book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                position INTEGER NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL DEFAULT '',
                UNIQUE(book_id, position)
            );
            CREATE TABLE IF NOT EXISTS moderation_reports (
                id INTEGER PRIMARY KEY,
                reporter_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                target_type TEXT NOT NULL CHECK (target_type IN ('book','photo','user','site')),
                target_id INTEGER NOT NULL,
                reason TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','reviewed','dismissed')),
                created_at TEXT NOT NULL,
                reviewed_at TEXT
            );
            CREATE INDEX IF NOT EXISTS moderation_reports_status_idx ON moderation_reports(status, created_at DESC);
            CREATE TABLE IF NOT EXISTS newsletter_subscribers (
                id INTEGER PRIMARY KEY,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            );
            CREATE TABLE IF NOT EXISTS user_book_library (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                status TEXT NOT NULL DEFAULT 'none' CHECK (status IN ('reading', 'completed', 'none')),
                chapter INTEGER NOT NULL DEFAULT 0 CHECK (chapter >= 0),
                is_favorite INTEGER NOT NULL DEFAULT 0 CHECK (is_favorite IN (0, 1)),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                PRIMARY KEY (user_id, book_id)
            );
            CREATE INDEX IF NOT EXISTS user_book_library_updated_idx
                ON user_book_library(user_id, updated_at DESC);
            CREATE TABLE IF NOT EXISTS bookmarks (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                chapter INTEGER NOT NULL CHECK (chapter >= 0),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                PRIMARY KEY (user_id, book_id, chapter)
            );
            CREATE INDEX IF NOT EXISTS bookmarks_book_chapter_idx ON bookmarks(book_id, chapter);
            CREATE TABLE IF NOT EXISTS book_ratings (
                id INTEGER PRIMARY KEY,
                book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                UNIQUE(book_id, user_id)
            );
            CREATE TABLE IF NOT EXISTS book_reviews (
                id INTEGER PRIMARY KEY,
                book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                content TEXT NOT NULL CHECK (length(content) BETWEEN 5 AND 1500),
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                UNIQUE(book_id, user_id)
            );
            CREATE INDEX IF NOT EXISTS book_reviews_book_created_idx ON book_reviews(book_id, created_at DESC);
            CREATE TABLE IF NOT EXISTS games (
                id INTEGER PRIMARY KEY,
                owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                room_name TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                access TEXT NOT NULL DEFAULT 'public' CHECK (access IN ('public', 'private', 'invite_only')),
                join_code TEXT NOT NULL DEFAULT '',
                combat_state TEXT NOT NULL DEFAULT '{}',
                game_mode TEXT NOT NULL DEFAULT 'gm',
                scenario_id TEXT NOT NULL DEFAULT 'ashfall',
                story_state TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            );
            CREATE TABLE IF NOT EXISTS chess_rooms (
                code TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                white_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                white_name TEXT NOT NULL,
                black_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                black_name TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK (status IN ('waiting', 'active', 'finished')),
                fen TEXT NOT NULL,
                moves_json TEXT NOT NULL DEFAULT '[]',
                result TEXT NOT NULL DEFAULT '',
                draw_offer_by INTEGER,
                time_control TEXT NOT NULL DEFAULT '10+0',
                clock_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS chess_rooms_status_updated_idx ON chess_rooms(status, updated_at DESC);
            CREATE TABLE IF NOT EXISTS game_participants (
                id INTEGER PRIMARY KEY,
                game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                role TEXT NOT NULL DEFAULT 'player' CHECK (role IN ('gm', 'owner', 'player')),
                status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'pending', 'removed')),
                joined_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                UNIQUE(game_id, user_id)
            );
            CREATE TABLE IF NOT EXISTS game_catalog (
                slug TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                cover_symbol TEXT NOT NULL,
                cover_theme TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS game_catalog_ratings (
                id INTEGER PRIMARY KEY,
                game_slug TEXT NOT NULL REFERENCES game_catalog(slug) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                UNIQUE(game_slug, user_id)
            );
            CREATE TABLE IF NOT EXISTS game_catalog_presence (
                game_slug TEXT NOT NULL REFERENCES game_catalog(slug) ON DELETE CASCADE,
                viewer_token TEXT NOT NULL,
                expires_at INTEGER NOT NULL,
                PRIMARY KEY(game_slug, viewer_token)
            );
            CREATE TABLE IF NOT EXISTS game_characters (
                id INTEGER PRIMARY KEY,
                game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                class_name TEXT NOT NULL DEFAULT '',
                archetype TEXT NOT NULL DEFAULT '',
                race TEXT NOT NULL DEFAULT '',
                level INTEGER NOT NULL DEFAULT 1,
                xp INTEGER NOT NULL DEFAULT 0,
                strength INTEGER NOT NULL DEFAULT 10,
                dexterity INTEGER NOT NULL DEFAULT 10,
                constitution INTEGER NOT NULL DEFAULT 10,
                intelligence INTEGER NOT NULL DEFAULT 10,
                wisdom INTEGER NOT NULL DEFAULT 10,
                charisma INTEGER NOT NULL DEFAULT 10,
                hp INTEGER NOT NULL DEFAULT 10,
                max_hp INTEGER NOT NULL DEFAULT 10,
                armor_class INTEGER NOT NULL DEFAULT 10,
                inventory TEXT NOT NULL DEFAULT '[]',
                spells TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                UNIQUE(game_id, user_id),
                UNIQUE(game_id, name)
            );
            CREATE TABLE IF NOT EXISTS game_sessions (
                id INTEGER PRIMARY KEY,
                game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
                host_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL DEFAULT '',
                xp_awarded INTEGER NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            );
            CREATE TABLE IF NOT EXISTS xp_history (
                id INTEGER PRIMARY KEY,
                game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                amount INTEGER NOT NULL DEFAULT 0,
                reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            );
            CREATE INDEX IF NOT EXISTS book_ratings_book_user_idx
            ON book_ratings(book_id, user_id);
            CREATE INDEX IF NOT EXISTS game_catalog_ratings_game_user_idx
            ON game_catalog_ratings(game_slug, user_id);
            CREATE INDEX IF NOT EXISTS game_catalog_presence_expires_idx
            ON game_catalog_presence(expires_at);
            CREATE INDEX IF NOT EXISTS books_status_updated_idx
            ON books(status, updated_at DESC, id DESC);
            CREATE INDEX IF NOT EXISTS books_owner_updated_idx
            ON books(owner_id, updated_at DESC, id DESC);
            CREATE INDEX IF NOT EXISTS chapters_book_position_idx
            ON chapters(book_id, position);
            CREATE INDEX IF NOT EXISTS games_access_updated_idx
            ON games(access, updated_at DESC, id DESC);
            CREATE INDEX IF NOT EXISTS game_participants_game_user_idx
            ON game_participants(game_id, user_id);
            CREATE INDEX IF NOT EXISTS game_characters_game_user_idx
            ON game_characters(game_id, user_id);
            CREATE INDEX IF NOT EXISTS game_sessions_game_idx
            ON game_sessions(game_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS xp_history_game_user_idx
            ON xp_history(game_id, user_id, created_at DESC);
            CREATE TABLE IF NOT EXISTS photographer_profiles (
                user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                bio TEXT NOT NULL DEFAULT '', specialty TEXT NOT NULL DEFAULT '',
                location TEXT NOT NULL DEFAULT '', website TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS photographer_photos (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                album_id INTEGER,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'Другое',
                tags_json TEXT NOT NULL DEFAULT '[]',
                image_data TEXT NOT NULL,
                thumbnail_data TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'published',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS photographer_photos_user_created_idx
                ON photographer_photos(user_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS photographer_photos_feed_idx
                ON photographer_photos(status, created_at DESC);
            CREATE INDEX IF NOT EXISTS photographer_photos_feed_cursor_idx
                ON photographer_photos(status, created_at DESC, id DESC);
            CREATE TABLE IF NOT EXISTS photographer_albums (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS photographer_follows (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                target_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                created_at TEXT NOT NULL,
                PRIMARY KEY(user_id, target_user_id),
                CHECK(user_id <> target_user_id)
            );
            CREATE INDEX IF NOT EXISTS photographer_follows_target_idx
                ON photographer_follows(target_user_id, created_at DESC);
            CREATE TABLE IF NOT EXISTS photographer_likes (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                photo_id INTEGER NOT NULL REFERENCES photographer_photos(id) ON DELETE CASCADE,
                created_at TEXT NOT NULL,
                PRIMARY KEY(user_id, photo_id)
            );
            CREATE TABLE IF NOT EXISTS photographer_favorites (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                photo_id INTEGER NOT NULL REFERENCES photographer_photos(id) ON DELETE CASCADE,
                created_at TEXT NOT NULL,
                PRIMARY KEY(user_id, photo_id)
            );
            CREATE INDEX IF NOT EXISTS photographer_likes_photo_idx
                ON photographer_likes(photo_id, user_id);
            CREATE INDEX IF NOT EXISTS photographer_favorites_photo_idx
                ON photographer_favorites(photo_id, user_id);
            CREATE TABLE IF NOT EXISTS photographer_comments (
                id INTEGER PRIMARY KEY,
                photo_id INTEGER NOT NULL REFERENCES photographer_photos(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                body TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS photographer_comments_photo_idx
                ON photographer_comments(photo_id, created_at);
            """
        )
        db.executemany(
            """
            INSERT INTO game_catalog
                (slug, title, description, cover_symbol, cover_theme)
            VALUES (:slug, :title, :description, :cover_symbol, :cover_theme)
            ON CONFLICT(slug) DO UPDATE SET description = excluded.description
            """,
            GAME_CATALOG_SEED,
        )
        columns = {row["name"] for row in db.execute("PRAGMA table_info(users)")}
        for name in ("bio", "avatar_url"):
            if name not in columns:
                db.execute(f"ALTER TABLE users ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
        columns = {row["name"] for row in db.execute("PRAGMA table_info(books)")}
        photo_columns = {row["name"] for row in db.execute("PRAGMA table_info(photographer_photos)")}
        if "thumbnail_data" not in photo_columns:
            db.execute("ALTER TABLE photographer_photos ADD COLUMN thumbnail_data TEXT NOT NULL DEFAULT ''")
        for name, declaration in (
            ("language", "TEXT NOT NULL DEFAULT 'Русский'"),
            ("tags", "TEXT NOT NULL DEFAULT '[]'"),
            ("page_count", "INTEGER NOT NULL DEFAULT 0"),
            ("cover_data", "TEXT NOT NULL DEFAULT ''"),
        ):
            if name not in columns:
                db.execute(f"ALTER TABLE books ADD COLUMN {name} {declaration}")
        game_columns = {row["name"] for row in db.execute("PRAGMA table_info(games)")}
        for name, declaration in (
            ("game_mode", "TEXT NOT NULL DEFAULT 'gm'"),
            ("scenario_id", "TEXT NOT NULL DEFAULT 'ashfall'"),
            ("story_state", "TEXT NOT NULL DEFAULT '{}'"),
        ):
            if name not in game_columns:
                db.execute(f"ALTER TABLE games ADD COLUMN {name} {declaration}")
        if "catalog_game_slug" not in game_columns:
            db.execute("ALTER TABLE games ADD COLUMN catalog_game_slug TEXT REFERENCES game_catalog(slug)")
        character_columns = {row["name"] for row in db.execute("PRAGMA table_info(game_characters)")}
        for name in (
            "strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma",
        ):
            if name not in character_columns:
                db.execute(f"ALTER TABLE game_characters ADD COLUMN {name} INTEGER NOT NULL DEFAULT 10")
        for name in ("hp", "max_hp", "armor_class"):
            if name not in character_columns:
                db.execute(f"ALTER TABLE game_characters ADD COLUMN {name} INTEGER NOT NULL DEFAULT 10")
        for name in ("inventory", "spells"):
            if name not in character_columns:
                db.execute(f"ALTER TABLE game_characters ADD COLUMN {name} TEXT NOT NULL DEFAULT '[]'")
        for name in ("spell_slots_max", "spell_slots"):
            if name not in character_columns:
                db.execute(f"ALTER TABLE game_characters ADD COLUMN {name} TEXT NOT NULL DEFAULT '[0,0,0,0,0,0,0,0,0]'")
        report_schema = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='moderation_reports'").fetchone()
        if report_schema and "'site'" not in (report_schema["sql"] or ""):
            db.execute("ALTER TABLE moderation_reports RENAME TO moderation_reports_legacy")
            db.execute("""
                CREATE TABLE moderation_reports (
                    id INTEGER PRIMARY KEY,
                    reporter_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                    target_type TEXT NOT NULL,
                    target_id INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','reviewed','dismissed')),
                    created_at TEXT NOT NULL,
                    reviewed_at TEXT
                )
            """)
            db.execute("""
                INSERT INTO moderation_reports(id,reporter_id,target_type,target_id,reason,details,status,created_at,reviewed_at)
                SELECT id,reporter_id,target_type,target_id,reason,details,status,created_at,reviewed_at
                FROM moderation_reports_legacy
            """)
            db.execute("DROP TABLE moderation_reports_legacy")
            db.execute("CREATE INDEX IF NOT EXISTS moderation_reports_status_idx ON moderation_reports(status, created_at DESC)")
        game_columns = {row["name"] for row in db.execute("PRAGMA table_info(games)").fetchall()}
        if "combat_state" not in game_columns:
            db.execute("ALTER TABLE games ADD COLUMN combat_state TEXT NOT NULL DEFAULT '{}'")
        db.execute(
            "UPDATE games SET catalog_game_slug = 'dnd' WHERE catalog_game_slug IS NULL"
        )
        db.execute(
            """
            UPDATE books
            SET page_count = MAX(
                1,
                (COALESCE(
                    (SELECT SUM(length(content)) FROM chapters WHERE chapters.book_id = books.id),
                    0
                ) + 1799) / 1800
            )
            WHERE page_count = 0 AND EXISTS (
                SELECT 1 FROM chapters WHERE chapters.book_id = books.id
            )
            """
        )


def password_digest(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS
    )
    return f"{salt.hex()}:{digest.hex()}"


def verify_password(password, encoded):
    try:
        salt_hex, digest_hex = encoded.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except (ValueError, TypeError):
        return False
    actual = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS
    )
    return hmac.compare_digest(actual, expected)


def email_code_hash(email, code):
    secret = os.environ.get("EMAIL_CODE_SECRET", "").strip()
    if len(secret) < 32:
        raise APIError(
            HTTPStatus.SERVICE_UNAVAILABLE,
            "Подтверждение почты не настроено: задай отдельный EMAIL_CODE_SECRET длиной не менее 32 символов.",
        )
    message = (email.lower() + ":" + code).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def email_verification_enabled():
    value = os.environ.get("BIBLIO_EMAIL_VERIFICATION", "").strip().lower()
    return bool(GMAIL_SCRIPT_URL and GMAIL_SCRIPT_SECRET) or value in {"1", "true", "yes", "on"}


def send_verification_email(email, display_name, code):
    if not email_verification_enabled():
        return None
    if not GMAIL_SCRIPT_URL or not GMAIL_SCRIPT_SECRET:
        raise APIError(
            HTTPStatus.SERVICE_UNAVAILABLE,
            "Отправка писем не настроена: добавь GMAIL_SCRIPT_URL и GMAIL_SCRIPT_SECRET в Render.",
        )

    safe_name = (
        display_name.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    text_body = (
        f"Привет, {display_name}!\n\n"
        "Спасибо за регистрацию в Biblio. "
        f"Твой код подтверждения: {code}\n\n"
        "Код действует 10 минут. Если ты не регистрировался(-ась), "
        "проигнорируй это письмо.\n\nС теплом, команда Biblio"
    )
    html_body = (
        '<div style="max-width:520px;margin:24px auto;padding:36px;background:#fff;border:1px solid #e5e1d7;color:#29352c;font-family:Arial,sans-serif">'
        '<div style="font-size:13px;letter-spacing:4px;color:#6b806d;font-weight:bold">BIBLIO</div>'
        '<h1 style="font-family:Georgia,serif;font-weight:normal">Добро пожаловать!</h1>'
        f'<p>Привет, {safe_name}! Спасибо, что присоединился(-ась) к Biblio.</p>'
        '<p>Чтобы подтвердить адрес электронной почты, введи этот код:</p>'
        f'<div style="margin:26px 0;padding:20px;background:#f1f3ed;text-align:center;font-size:34px;letter-spacing:9px;font-weight:bold">{code}</div>'
        '<p>Код действует <b>10 минут</b>. Если ты не создавал(-а) аккаунт, проигнорируй письмо.</p>'
        '<p style="color:#788078;font-size:12px">С теплом, команда Biblio</p></div>'
    )
    payload = {
        "secret": GMAIL_SCRIPT_SECRET,
        "to": email,
        "name": display_name,
        "subject": "Подтверждение регистрации в Biblio",
        "text": text_body,
        "html": html_body,
    }
    request = urllib.request.Request(
        GMAIL_SCRIPT_URL,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            result = json.loads(response.read().decode("utf-8"))
        if not isinstance(result, dict) or not result.get("accepted"):
            raise ValueError("Mail relay did not confirm acceptance")
        return {"accepted": True}
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ValueError) as error:
        print(f"Google Apps Script mail relay error: {type(error).__name__}", flush=True)
        raise APIError(
            HTTPStatus.SERVICE_UNAVAILABLE,
            "Не удалось отправить письмо через Gmail. Проверь настройки почтового сервиса и попробуй позже.",
        )

def avatar_public_url(user_id, value):
    if not isinstance(value, str) or not value:
        return ""
    if value.startswith("data:image/"):
        return f"/api/users/{int(user_id)}/avatar"
    return value


def public_user(row):
    avatar = row.get("avatar_url", "") if isinstance(row, dict) else (row["avatar_url"] if "avatar_url" in row.keys() else "")
    return {
        "id": row["id"],
        "email": row["email"],
        "display_name": row["display_name"],
        "bio": row.get("bio", "") if isinstance(row, dict) else (row["bio"] if "bio" in row.keys() else ""),
        "avatar_url": avatar_public_url(row["id"], avatar),
    }


def normalize_game_access(value):
    access = str(value or "public").strip().lower()
    if access in {"public", "open"}:
        return "public"
    if access in {"private", "restricted"}:
        return "private"
    if access in {"invite_only", "invite-only", "invite only", "closed"}:
        return "invite_only"
    return "public"


def normalize_game_owner_name(value):
    return " ".join(str(value or "").split()).casefold()


def calculate_character_level(xp):
    xp_total = max(0, int(xp or 0))
    return max(1, 1 + (xp_total // 100))


CHARACTER_STAT_RANGES = {
    "strength": (1, 30, 10),
    "dexterity": (1, 30, 10),
    "constitution": (1, 30, 10),
    "intelligence": (1, 30, 10),
    "wisdom": (1, 30, 10),
    "charisma": (1, 30, 10),
    "hp": (0, 999, 10),
    "max_hp": (1, 999, 10),
    "armor_class": (0, 99, 10),
}

DND_CHARACTER_RACES = ["Человек","Эльф","Высший эльф","Лесной эльф","Дроу","Полуэльф","Дварф","Холмовой дварф","Горный дварф","Дуэргар","Халфлинг","Легконогий халфлинг","Коренастый халфлинг","Гном","Лесной гном","Скальный гном","Глубинный гном","Полуорк","Орк","Тифлинг","Аасимар","Драконорождённый","Гитъянки","Гитцерай","Табакси","Кенку","Ааракокра","Генази воздуха","Генази воды","Генази земли","Генази огня","Голиаф","Фирболг","Сатир","Кентавр","Минотавр","Леонин","Тритон","Локсодон","Ведалкен","Симик-гибрид","Калаштар","Перевёртыш","Шифтер","Варфорджед","Черепаха-тортл","Грунг","Харенгон","Аулин","Фея","Плазмоид","Автогном","Возрождённый","Дампир","Хексблад","Астральный эльф","Арлинг","Хобгоблин","Багбир","Кобольд","Гоблин","Юань-ти","Ящеролюд","Тэнгу","Огненный генази","Морской эльф","Эладрин","Морской полуэльф","Крылатый тифлинг","Сумеречный эльф"]

def generate_random_character_stats():
    """Generate six D&D-style ability scores (4d6, drop the lowest) once per hero."""
    abilities = {}
    for field in ("strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma"):
        dice = sorted((secrets.randbelow(6) + 1 for _ in range(4)), reverse=True)
        abilities[field] = sum(dice[:3])
    constitution_modifier = (abilities["constitution"] - 10) // 2
    hit_points = max(1, 10 + constitution_modifier)
    return {**abilities, "hp": hit_points, "max_hp": hit_points, "armor_class": 10}


def validate_dnd_race(value):
    race = " ".join(str(value or "").split())
    if race not in DND_CHARACTER_RACES:
        raise APIError(HTTPStatus.BAD_REQUEST, "Выбери одну из 70 доступных рас.")
    return race


def game_character_stats(payload, existing=None):
    stats = {}
    existing = existing or {}
    for field, (minimum, maximum, default) in CHARACTER_STAT_RANGES.items():
        value = payload.get(field, existing.get(field, default))
        if isinstance(value, bool):
            raise APIError(HTTPStatus.BAD_REQUEST, f"Параметр {field} должен быть целым числом.")
        try:
            value = int(value)
        except (TypeError, ValueError):
            raise APIError(HTTPStatus.BAD_REQUEST, f"Параметр {field} должен быть целым числом.")
        if not minimum <= value <= maximum:
            raise APIError(HTTPStatus.BAD_REQUEST, f"Параметр {field} должен быть от {minimum} до {maximum}.")
        stats[field] = value
    if stats["hp"] > stats["max_hp"]:
        raise APIError(HTTPStatus.BAD_REQUEST, "Текущее здоровье не может быть выше максимального.")
    return stats


def normalize_dnd_game_setup(data, catalog_game_slug):
    if catalog_game_slug != "dnd":
        return "gm", "ashfall", {}
    mode = str(data.get("game_mode") or "gm").strip().lower()
    if mode not in {"gm", "solo"}:
        raise APIError(HTTPStatus.BAD_REQUEST, "Выбери режим с ведущим или без ведущего.")
    scenario_id = str(data.get("scenario_id") or "ashfall").strip()
    if scenario_id not in DND_SOLO_SCENARIOS:
        raise APIError(HTTPStatus.BAD_REQUEST, "Выбранный сценарий не найден.")
    story_state = dnd_solo_initial_state(scenario_id) if mode == "solo" else {}
    return mode, scenario_id, story_state


def dispatch_dnd_solo_story(handler, db, method, path, api_error, mongodb_enabled):
    match = re.fullmatch(r"/api/games/(\d+)/story", path)
    if not match:
        raise api_error(HTTPStatus.NOT_FOUND, "Приключение не найдено.")
    if method != "POST":
        raise api_error(HTTPStatus.METHOD_NOT_ALLOWED, "Метод не поддерживается.")
    user = handler.current_user_mongo(db, required=True) if mongodb_enabled else handler.current_user(db, required=True)
    game_id = int(match.group(1))
    game = db.games.find_one({"id": game_id}) if mongodb_enabled else db.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
    if game is None:
        raise api_error(HTTPStatus.NOT_FOUND, "Комната не найдена.")
    mode = game.get("game_mode", "gm") if mongodb_enabled else game["game_mode"]
    owner_id = game["owner_id"]
    if mode != "solo":
        raise api_error(HTTPStatus.BAD_REQUEST, "Автоматический сценарий доступен только в режиме без ведущего.")
    if owner_id != user["id"]:
        raise api_error(HTTPStatus.FORBIDDEN, "Управлять одиночным приключением может только его создатель.")
    hero = db.game_characters.find_one({"game_id": game_id, "user_id": user["id"]}) if mongodb_enabled else db.execute(
        "SELECT * FROM game_characters WHERE game_id = ? AND user_id = ?", (game_id, user["id"])
    ).fetchone()
    if hero is None:
        raise api_error(HTTPStatus.CONFLICT, "Сначала создай персонажа.")
    if not mongodb_enabled:
        hero = dict(hero)
    payload = handler.read_json()
    choice_id = str(payload.get("choice_id") or "").strip()
    if not choice_id:
        raise api_error(HTTPStatus.BAD_REQUEST, "Выбери действие для продолжения сцены.")
    try:
        raw_state = game.get("story_state") if mongodb_enabled else game["story_state"]
        state = raw_state if isinstance(raw_state, dict) else json.loads(raw_state or "{}")
        if not state:
            scenario_id = game.get("scenario_id", "ashfall") if mongodb_enabled else game["scenario_id"]
            state = dnd_solo_initial_state(scenario_id)
        updated = dnd_solo_transition(state, choice_id, hero)
    except (ValueError, TypeError, KeyError) as error:
        raise api_error(HTTPStatus.BAD_REQUEST, str(error) or "Не удалось продолжить приключение.")
    now = utc_timestamp()
    if mongodb_enabled:
        result = db.games.update_one(
            {"id": game_id, "owner_id": user["id"], "story_state": raw_state},
            {"$set": {"story_state": updated, "updated_at": now}},
        )
        if result.matched_count == 0:
            raise api_error(HTTPStatus.CONFLICT, "Сцена уже изменилась. Обнови приключение и выбери действие ещё раз.")
    else:
        cursor = db.execute(
            "UPDATE games SET story_state = ?, updated_at = ? WHERE id = ? AND owner_id = ? AND story_state = ?",
            (json.dumps(updated, ensure_ascii=False), now, game_id, user["id"], raw_state),
        )
        if cursor.rowcount == 0:
            raise api_error(HTTPStatus.CONFLICT, "Сцена уже изменилась. Обнови приключение и выбери действие ещё раз.")
    return {"story_state": updated}, HTTPStatus.OK, []


def game_record_row(game, user_id=None):
    name = (game.get("name") or game.get("title") or game.get("room_name") or "Новая комната").strip() or "Новая комната"
    title = (game.get("title") or game.get("name") or game.get("room_name") or name).strip() or name
    room_name = (game.get("room_name") or game.get("name") or game.get("title") or name).strip() or name
    raw_story_state = game.get("story_state") or {}
    if isinstance(raw_story_state, str):
        try:
            raw_story_state = json.loads(raw_story_state)
        except (TypeError, ValueError):
            raw_story_state = {}
    raw_combat = game.get("combat") or game.get("combat_state") or None
    if isinstance(raw_combat, str):
        try:
            raw_combat = json.loads(raw_combat)
        except (TypeError, ValueError):
            raw_combat = None
    result = {
        "id": game["id"],
        "owner_id": game.get("owner_id"),
        "name": name,
        "title": title,
        "room_name": room_name,
        "catalog_game_slug": game.get("catalog_game_slug", ""),
        "game_mode": game.get("game_mode", "gm") or "gm",
        "scenario_id": game.get("scenario_id", "ashfall") or "ashfall",
        "story_state": raw_story_state,
        "combat": raw_combat,
        "description": game.get("description", ""),
        "access": normalize_game_access(game.get("access", "public")),
        "join_code": game.get("join_code", "") or "",
        "created_at": game.get("created_at", utc_timestamp()),
        "updated_at": game.get("updated_at", utc_timestamp()),
    }
    if user_id is not None:
        result["is_member"] = bool(game.get("is_member") or False)
        result["is_owner"] = bool(game.get("is_owner") or False)
    result["member_count"] = int(game.get("member_count", 0) or 0)
    result["hero_count"] = int(game.get("hero_count", 0) or 0)
    result["participants"] = game.get("participants", []) or []
    result["heroes"] = game.get("heroes", []) or []
    result["sessions"] = game.get("sessions", []) or []
    return result


def game_catalog_record(game, rating=0, rating_count=0, active_viewers=0, user_rating=0):
    return {
        "slug": game["slug"],
        "title": game["title"],
        "description": game["description"],
        "cover_symbol": game["cover_symbol"],
        "cover_theme": game["cover_theme"],
        "rating": round(float(rating or 0), 1),
        "rating_count": int(rating_count or 0),
        "active_viewers": int(active_viewers or 0),
        "user_rating": int(user_rating or 0),
    }


def game_combat_transition(action, payload, heroes, existing=None):
    existing = existing or {}

    def record_event(state, message):
        events = list(state.get("events") or [])
        events.append({"message": message, "created_at": utc_timestamp()})
        state["events"] = events[-50:]
        state["updated_at"] = utc_timestamp()
        return state

    if action == "start":
        monsters = payload.get("monsters", [])
        if not isinstance(monsters, list) or len(monsters) > 12:
            raise APIError(HTTPStatus.BAD_REQUEST, "Можно добавить не более 12 противников.")
        combatants = []
        for hero in heroes:
            dexterity = int(hero.get("dexterity", 10) or 10)
            combatants.append({
                "id": f"hero-{hero['user_id']}", "name": hero.get("name") or "Герой",
                "kind": "hero", "user_id": hero["user_id"],
                "initiative": secrets.randbelow(20) + 1 + (dexterity - 10) // 2,
                "hp": int(hero.get("hp", 10) or 0), "max_hp": int(hero.get("max_hp", 10) or 10),
                "armor_class": int(hero.get("armor_class", 10) or 10),
            })
        for index, raw in enumerate(monsters):
            if not isinstance(raw, str) or not raw.strip() or len(raw.strip()) > 100:
                raise APIError(HTTPStatus.BAD_REQUEST, "Строка противника должна содержать от 1 до 100 символов.")
            parts = [part.strip() for part in raw.split("|")]
            if len(parts) > 4 or not parts[0]:
                raise APIError(HTTPStatus.BAD_REQUEST, "Формат противника: Имя | инициатива | HP.")
            name = parts[0]
            initiative = None
            if len(parts) > 1 and parts[1]:
                try:
                    initiative = int(parts[1])
                except ValueError:
                    raise APIError(HTTPStatus.BAD_REQUEST, "Инициатива противника должна быть целым числом.")
                if not -20 <= initiative <= 40:
                    raise APIError(HTTPStatus.BAD_REQUEST, "Инициатива должна быть от -20 до 40.")
            hp = max_hp = None
            if len(parts) > 2 and parts[2]:
                hp_match = re.fullmatch(r"(\d{1,5})(?:\s*/\s*(\d{1,5}))?", parts[2])
                if not hp_match:
                    raise APIError(HTTPStatus.BAD_REQUEST, "Здоровье укажи числом или в формате 7/10.")
                hp = int(hp_match.group(1))
                max_hp = int(hp_match.group(2) or hp)
                if not 1 <= hp <= max_hp <= 10000:
                    raise APIError(HTTPStatus.BAD_REQUEST, "Здоровье должно быть от 1 до 10000, текущее HP не выше максимального.")
            armor_class = 10
            if len(parts) > 3 and parts[3]:
                try:
                    armor_class = int(parts[3])
                except ValueError:
                    raise APIError(HTTPStatus.BAD_REQUEST, "Класс брони противника должен быть целым числом.")
                if not 1 <= armor_class <= 30:
                    raise APIError(HTTPStatus.BAD_REQUEST, "Класс брони должен быть от 1 до 30.")
            combatants.append({
                "id": f"monster-{index}-{secrets.token_hex(3)}", "name": name,
                "kind": "monster", "initiative": initiative if initiative is not None else secrets.randbelow(20) + 1,
                "hp": hp, "max_hp": max_hp, "armor_class": armor_class,
            })
        if not combatants:
            raise APIError(HTTPStatus.BAD_REQUEST, "Нужен хотя бы один герой или противник для начала боя.")
        combatants.sort(key=lambda item: (-item["initiative"], item["name"].casefold()))
        state = {"active": True, "round": 1, "current_index": 0, "combatants": combatants, "events": []}
        return record_event(state, "Бой начался. Инициатива определена.")
    if action == "next":
        if not existing.get("active") or not existing.get("combatants"):
            raise APIError(HTTPStatus.CONFLICT, "Сейчас нет активного боя.")
        combatants = existing["combatants"]
        index = int(existing.get("current_index", 0)) + 1
        round_number = int(existing.get("round", 1))
        if index >= len(combatants):
            index = 0
            round_number += 1
        state = {**existing, "round": round_number, "current_index": index}
        return record_event(state, f"Раунд {round_number}: ходит {combatants[index]['name']}.")
    if action in ("damage", "heal"):
        if not existing.get("active"):
            raise APIError(HTTPStatus.CONFLICT, "Сейчас нет активного боя.")
        target_id = str(payload.get("target_id") or "")
        try:
            amount = int(payload.get("amount", 0))
        except (TypeError, ValueError):
            amount = 0
        if not 1 <= amount <= 1000:
            raise APIError(HTTPStatus.BAD_REQUEST, "Значение должно быть от 1 до 1000.")
        combatants = [dict(item) for item in existing.get("combatants", [])]
        target = next((item for item in combatants if item.get("id") == target_id), None)
        if target is None:
            raise APIError(HTTPStatus.NOT_FOUND, "Участник боя не найден.")
        if target.get("hp") is None or target.get("max_hp") is None:
            raise APIError(HTTPStatus.CONFLICT, "Для этого участника не задано здоровье.")
        before = int(target["hp"])
        after = max(0, before - amount) if action == "damage" else min(int(target["max_hp"]), before + amount)
        target["hp"] = after
        state = {**existing, "combatants": combatants}
        delta = abs(after - before)
        verb = "получил урон" if action == "damage" else "восстановил здоровье"
        suffix = " · без сознания" if target["kind"] == "hero" and after == 0 else ""
        return record_event(state, f"{target['name']} {verb}: {delta} HP ({after}/{target['max_hp']}){suffix}.")
    if action == "attack":
        if not existing.get("active"):
            raise APIError(HTTPStatus.CONFLICT, "Сейчас нет активного боя.")
        fighters = [dict(item) for item in existing.get("combatants", [])]
        attacker_id = str(payload.get("attacker_id") or "")
        target_id = str(payload.get("target_id") or "")
        attacker = next((item for item in fighters if item.get("id") == attacker_id), None)
        target = next((item for item in fighters if item.get("id") == target_id), None)
        if attacker is None or target is None or attacker_id == target_id:
            raise APIError(HTTPStatus.BAD_REQUEST, "Выбери разных участников для атаки.")
        try:
            bonus = int(payload.get("attack_bonus", 0))
            damage = int(payload.get("damage", 0))
        except (TypeError, ValueError):
            raise APIError(HTTPStatus.BAD_REQUEST, "Бонус атаки и урон должны быть целыми числами.")
        if not -20 <= bonus <= 30 or not 1 <= damage <= 1000:
            raise APIError(HTTPStatus.BAD_REQUEST, "Бонус атаки должен быть от -20 до 30, урон — от 1 до 1000.")
        roll = secrets.randbelow(20) + 1
        total = roll + bonus
        armor_class = int(target.get("armor_class", 10) or 10)
        hit = roll == 20 or (roll != 1 and total >= armor_class)
        if hit and target.get("hp") is not None:
            applied_damage = damage * (2 if roll == 20 else 1)
            before = int(target["hp"])
            target["hp"] = max(0, before - applied_damage)
            actual_damage = before - target["hp"]
        else:
            actual_damage = 0
        state = {**existing, "combatants": fighters}
        result = "критическое попадание" if roll == 20 else ("попадание" if hit else "промах")
        suffix = f", урон {actual_damage} HP ({target['hp']}/{target['max_hp']})" if hit and target.get("hp") is not None else ""
        return record_event(state, f"{attacker['name']} атакует {target['name']}: d20={roll} + {bonus} = {total} против КБ {armor_class} — {result}{suffix}.")
    if action == "end":
        return None
    raise APIError(HTTPStatus.BAD_REQUEST, "Неизвестное действие боя.")

def game_character_loadout(payload, existing=None):
    existing = existing or {}
    result = {}
    for field in ("inventory", "spells"):
        value = payload.get(field, existing.get(field, []))
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (TypeError, ValueError):
                value = [line.strip() for line in value.splitlines() if line.strip()]
        if not isinstance(value, list) or len(value) > 40:
            raise APIError(HTTPStatus.BAD_REQUEST, "Список предметов и заклинаний должен содержать не более 40 записей.")
        cleaned = []
        for item in value:
            if not isinstance(item, str):
                raise APIError(HTTPStatus.BAD_REQUEST, "Каждая запись должна быть текстом.")
            item = item.strip()
            if not item or len(item) > 100:
                raise APIError(HTTPStatus.BAD_REQUEST, "Название записи должно содержать от 1 до 100 символов.")
            if item not in cleaned:
                cleaned.append(item)
        result[field] = cleaned
    return result



def game_character_spell_slots(payload, existing=None):
    existing = existing or {}
    result = {}
    for field in ("spell_slots_max", "spell_slots"):
        value = payload.get(field, existing.get(field, [0] * 9))
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (TypeError, ValueError):
                value = [part.strip() for part in value.split(",")]
        if not isinstance(value, list) or len(value) != 9:
            raise APIError(HTTPStatus.BAD_REQUEST, "Для ячеек заклинаний нужны 9 значений — уровни с 1-го по 9-й.")
        cleaned = []
        for item in value:
            try:
                number = int(item)
            except (TypeError, ValueError):
                raise APIError(HTTPStatus.BAD_REQUEST, "Количество ячеек должно быть целым числом.")
            if not 0 <= number <= 20:
                raise APIError(HTTPStatus.BAD_REQUEST, "Количество ячеек каждого уровня должно быть от 0 до 20.")
            cleaned.append(number)
        result[field] = cleaned
    if any(result["spell_slots"][i] > result["spell_slots_max"][i] for i in range(9)):
        raise APIError(HTTPStatus.BAD_REQUEST, "Оставшихся ячеек не может быть больше максимума.")
    return result


def game_character_cast(payload, character):
    spell_name = " ".join(str(payload.get("spell") or "").split())
    try:
        level = int(payload.get("level", 0))
    except (TypeError, ValueError):
        level = -1
    if not spell_name or len(spell_name) > 100 or not 0 <= level <= 9:
        raise APIError(HTTPStatus.BAD_REQUEST, "Укажи заклинание и его уровень от 0 до 9.")
    known_spells = game_character_loadout({}, character)["spells"]
    if spell_name.casefold() not in {spell.casefold() for spell in known_spells}:
        raise APIError(HTTPStatus.FORBIDDEN, "Это заклинание не записано в листе персонажа.")
    if spell_name.casefold() in {"лечение ран", "cure wounds", "лечебное слово", "healing word"} and level < 1:
        raise APIError(HTTPStatus.BAD_REQUEST, "Это заклинание требует ячейку как минимум 1-го уровня.")
    slots = game_character_spell_slots({}, character)
    if level > 0:
        index = level - 1
        if slots["spell_slots"][index] < 1:
            raise APIError(HTTPStatus.CONFLICT, f"Нет свободных ячеек {level}-го уровня.")
        slots["spell_slots"][index] -= 1

    # Resolve only known, server-allowlisted effects; never trust client effect data.
    healing_dice = {
        "лечение ран": 8, "cure wounds": 8,
        "лечебное слово": 4, "healing word": 4,
    }
    result = {"spell": spell_name, "level": level, **slots}
    die = healing_dice.get(spell_name.casefold())
    if die:
        try:
            current_hp = int(character.get("hp", 0) or 0)
            max_hp = int(character.get("max_hp", 0) or 0)
        except (TypeError, ValueError):
            current_hp, max_hp = 0, 0
        if max_hp < 1 or current_hp < 0 or current_hp > max_hp:
            raise APIError(HTTPStatus.CONFLICT, "У персонажа некорректно настроено здоровье.")
        dice_count = level
        healing = sum(secrets.randbelow(die) + 1 for _ in range(dice_count))
        actual = min(max_hp, current_hp + healing) - current_hp
        result.update({"effect": "healing", "healing": actual, "hp": current_hp + actual, "max_hp": max_hp})
    return result


def game_character_record(row):
    xp = int(row.get("xp", 0) or 0)
    loadout = game_character_loadout({}, row)
    spell_slots = game_character_spell_slots({}, row)
    return {
        "id": row["id"],
        "game_id": row["game_id"],
        "user_id": row["user_id"],
        "name": row.get("name", ""),
        "class_name": row.get("class_name") or row.get("archetype") or row.get("hero_class", ""),
        "archetype": row.get("archetype") or row.get("class_name") or row.get("hero_class", ""),
        "race": row.get("race", ""),
        "level": int(row.get("level", calculate_character_level(xp)) or calculate_character_level(xp)),
        "xp": xp,
        **game_character_stats({}, row),
        **loadout,
        **spell_slots,
        "created_at": row.get("created_at", utc_timestamp()),
        "updated_at": row.get("updated_at", utc_timestamp()),
    }


def book_record(db, row, include_chapters=False):
    result = {
        "id": row["id"],
        "owner_id": row["owner_id"],
        "title": row["title"],
        "author": row["author"],
        "genre": row["genre"],
        "age_rating": row["age_rating"],
        "description": row["description"],
        "language": row["language"],
        "tags": json.loads(row["tags"]),
        "page_count": row["page_count"],
        "rating": round(row["rating_avg"], 1) if "rating_avg" in row.keys() else 0,
        "rating_count": row["rating_count"] if "rating_count" in row.keys() else 0,
        "user_rating": row["user_rating"] if "user_rating" in row.keys() else 0,
        "chapter_count": row["chapter_count"] if "chapter_count" in row.keys() else 0,
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if "cover_data" in row.keys() and row["cover_data"]:
        result["cover_url"] = f"/api/books/{row['id']}/cover?v={row['updated_at']}"
    if include_chapters:
        chapters = db.execute(
            "SELECT id, position, title, content FROM chapters WHERE book_id = ? ORDER BY position",
            (row["id"],),
        ).fetchall()
        result["chapters"] = [dict(chapter) for chapter in chapters]
        result["chapter_count"] = len(chapters)
    return result


def mongo_book_record(
    db, book, include_chapters=False, user_id=None, rating_stats=None
):
    if rating_stats is None:
        ratings = list(
            db.book_ratings.find(
                {"book_id": book["id"]},
                {"_id": 0, "rating": 1, "user_id": 1},
            )
        )
        count = len(ratings)
        average = (
            round(sum(item["rating"] for item in ratings) / count, 1)
            if count
            else 0
        )
        own_rating = next(
            (item["rating"] for item in ratings if item["user_id"] == user_id), 0
        )
    else:
        count = rating_stats.get("rating_count", 0)
        average = rating_stats.get("rating", 0)
        own_rating = 0
    chapters = book.get("chapters", [])
    result = {
        "id": book["id"],
        "owner_id": book["owner_id"],
        "title": book["title"],
        "author": book["author"],
        "genre": book["genre"],
        "age_rating": book["age_rating"],
        "description": book.get("description", ""),
        "language": book.get("language", "Русский"),
        "tags": book.get("tags", []),
        "page_count": book.get("page_count", 0),
        "rating": average,
        "rating_count": count,
        "user_rating": own_rating,
        "chapter_count": book.get("chapter_count", len(chapters)),
        "status": book["status"],
        "created_at": book["created_at"],
        "updated_at": book["updated_at"],
    }
    if book.get("cover_data"):
        result["cover_url"] = f"/api/books/{book['id']}/cover?v={book.get('updated_at', '')}"
    if include_chapters:
        result["chapters"] = [
            {key: chapter[key] for key in ("id", "position", "title", "content")}
            for chapter in chapters
        ]
    return result


class APIError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message



def dispatch_moderation_api(h, db, method, path, query, error, mongo):
    """Owner-only moderation endpoints. Authorization is enforced server-side."""
    admin_email = os.environ.get("BIBLIO_ADMIN_EMAIL", "").strip().lower()
    if path == "/api/reports" and method == "POST":
        user = h.current_user_mongo(db, required=True) if mongo else h.current_user(db, required=True)
        data = h.read_json()
        target_type = str(data.get("target_type", "")).strip().lower()
        if target_type not in {"book", "photo", "user", "site"}:
            raise error(HTTPStatus.BAD_REQUEST, "Некорректный тип жалобы.")
        raw_target_id = data.get("target_id") or 0
        if isinstance(raw_target_id, bool) or (
            isinstance(raw_target_id, float) and not raw_target_id.is_integer()
        ):
            target_id = 0
        else:
            try:
                target_id = int(raw_target_id)
            except (TypeError, ValueError):
                target_id = 0
        if target_type == "site":
            target_id = 0
        elif target_type == "user":
            if target_id <= 0:
                raise error(HTTPStatus.BAD_REQUEST, "Выбери пользователя, на которого подаётся жалоба.")
            target_user = db.users.find_one({"id": target_id}, {"id": 1}) if mongo else db.execute("SELECT id FROM users WHERE id=?", (target_id,)).fetchone()
            if target_user is None:
                raise error(HTTPStatus.NOT_FOUND, "Выбранный пользователь не найден.")
            if int(user["id"]) == target_id:
                raise error(HTTPStatus.BAD_REQUEST, "Нельзя пожаловаться на собственный аккаунт.")
        elif target_type == "book":
            if target_id <= 0:
                raise error(HTTPStatus.BAD_REQUEST, "Выбери опубликованную книгу.")
            target = db.books.find_one({"id": target_id, "status": "published"}, {"id": 1}) if mongo else db.execute(
                "SELECT id FROM books WHERE id=? AND status='published'", (target_id,)
            ).fetchone()
            if target is None:
                raise error(HTTPStatus.NOT_FOUND, "Опубликованная книга не найдена.")
        elif target_type == "photo":
            if target_id <= 0:
                raise error(HTTPStatus.BAD_REQUEST, "Выбери опубликованную фотографию.")
            target = db.photographer_photos.find_one(
                {"id": target_id, "status": "published"}, {"id": 1}
            ) if mongo else db.execute(
                "SELECT id FROM photographer_photos WHERE id=? AND status='published'", (target_id,)
            ).fetchone()
            if target is None:
                raise error(HTTPStatus.NOT_FOUND, "Опубликованная фотография не найдена.")
        reasons = {"spam", "abuse", "copyright", "inappropriate", "fraud", "other"}
        reason = str(data.get("reason", "")).strip().lower()
        details = str(data.get("details", "")).strip()[:1200]
        if reason not in reasons:
            raise error(HTTPStatus.BAD_REQUEST, "Выбери причину жалобы.")
        if not details:
            raise error(HTTPStatus.BAD_REQUEST, "Добавь описание проблемы.")
        created_at = utc_timestamp()
        item = {"reporter_id": user["id"], "target_type": target_type, "target_id": target_id,
                "reason": reason, "details": details, "status": "new", "created_at": created_at}
        if mongo:
            item["id"] = next_mongo_id(db, "moderation_reports")
            db.moderation_reports.insert_one(item)
        else:
            cur = db.execute(
                "INSERT INTO moderation_reports(reporter_id,target_type,target_id,reason,details,status,created_at) VALUES(?,?,?,?,?,'new',?)",
                (user["id"], target_type, target_id, reason, details, created_at))
            item["id"] = cur.lastrowid
        return {"ok": True, "report_id": item["id"]}, HTTPStatus.CREATED, []

    if not path.startswith("/api/admin/"):
        return None
    user = h.current_user_mongo(db, required=True) if mongo else h.current_user(db, required=True)
    if not admin_email or str(user["email"]).strip().lower() != admin_email:
        raise error(HTTPStatus.FORBIDDEN, "Доступ к панели администратора запрещён.")
    if method == "GET" and path == "/api/admin/me":
        if mongo:
            counts = {
                "users": db.users.count_documents({}),
                "books": db.books.count_documents({}),
                "photos": db.photographer_photos.count_documents({}),
                "reports": db.moderation_reports.count_documents({"status": "new"}),
                "reviewed": db.moderation_reports.count_documents({"status": "reviewed"}),
                "dismissed": db.moderation_reports.count_documents({"status": "dismissed"}),
            }
        else:
            counts = {
                "users": db.execute("SELECT COUNT(*) n FROM users").fetchone()["n"],
                "books": db.execute("SELECT COUNT(*) n FROM books").fetchone()["n"],
                "photos": db.execute("SELECT COUNT(*) n FROM photographer_photos").fetchone()["n"],
                "reports": db.execute("SELECT COUNT(*) n FROM moderation_reports WHERE status='new'").fetchone()["n"],
                "reviewed": db.execute("SELECT COUNT(*) n FROM moderation_reports WHERE status='reviewed'").fetchone()["n"],
                "dismissed": db.execute("SELECT COUNT(*) n FROM moderation_reports WHERE status='dismissed'").fetchone()["n"],
            }
        return {"admin": True, "counts": counts}, HTTPStatus.OK, []

    if method == "GET" and path == "/api/admin/top-users":
        metric = (query.get("sort") or ["followers"])[0].strip().lower()
        if metric not in {"followers", "following", "books", "photos", "newest", "popularity"}:
            metric = "followers"
        if mongo:
            people = list(db.users.find(
                {}, {"_id": 0, "id": 1, "display_name": 1, "email": 1, "avatar_url": 1, "created_at": 1}
            ))
            def grouped_counts(collection, field, extra=None):
                pipeline = []
                if extra:
                    pipeline.append({"$match": extra})
                pipeline.extend([
                    {"$group": {"_id": "$" + field, "count": {"$sum": 1}}},
                ])
                return {item["_id"]: item["count"] for item in collection.aggregate(pipeline) if item.get("_id") is not None}
            followers = grouped_counts(db.follows, "followed_id")
            following = grouped_counts(db.follows, "follower_id")
            books = grouped_counts(db.books, "owner_id", {"status": "published"})
            photos = grouped_counts(db.photographer_photos, "user_id", {"status": "published"})
        else:
            people = [dict(person) for person in db.execute(
                "SELECT id,display_name,email,avatar_url,created_at FROM users"
            ).fetchall()]
            followers = {row["id"]: row["count"] for row in db.execute(
                "SELECT followed_id AS id,COUNT(*) AS count FROM follows GROUP BY followed_id"
            ).fetchall()}
            following = {row["id"]: row["count"] for row in db.execute(
                "SELECT follower_id AS id,COUNT(*) AS count FROM follows GROUP BY follower_id"
            ).fetchall()}
            books = {row["id"]: row["count"] for row in db.execute(
                "SELECT owner_id AS id,COUNT(*) AS count FROM books WHERE status='published' GROUP BY owner_id"
            ).fetchall()}
            photos = {row["id"]: row["count"] for row in db.execute(
                "SELECT user_id AS id,COUNT(*) AS count FROM photographer_photos WHERE status='published' GROUP BY user_id"
            ).fetchall()}
        ranked = []
        for person in people:
            user_id = person["id"]
            person_followers = int(followers.get(user_id, 0))
            person_following = int(following.get(user_id, 0))
            person_books = int(books.get(user_id, 0))
            person_photos = int(photos.get(user_id, 0))
            ranked.append({
                "id": user_id,
                "display_name": person.get("display_name", ""),
                "email": person.get("email", ""),
                "avatar_url": avatar_public_url(person["id"], person.get("avatar_url", "")),
                "created_at": person.get("created_at", ""),
                "followers_count": person_followers,
                "following_count": person_following,
                "books_count": person_books,
                "photos_count": person_photos,
                "popularity_score": person_followers * 3 + person_books * 2 + person_photos,
            })
        sort_fields = {
            "followers": ("followers_count", "popularity_score"),
            "following": ("following_count", "followers_count"),
            "books": ("books_count", "followers_count"),
            "photos": ("photos_count", "followers_count"),
            "popularity": ("popularity_score", "followers_count"),
        }
        if metric == "newest":
            ranked.sort(key=lambda person: (person.get("created_at", ""), person["id"]), reverse=True)
        else:
            primary, secondary = sort_fields[metric]
            ranked.sort(key=lambda person: (person[primary], person[secondary], person["id"]), reverse=True)
        return {"users": ranked[:100], "total": len(ranked), "sort": metric}, HTTPStatus.OK, []

    if method == "GET" and path == "/api/admin/search":
        term = (query.get("q") or [""])[0].strip()[:100]
        if len(term) < 2:
            return {"results": []}, HTTPStatus.OK, []
        if mongo:
            pattern = re.escape(term)
            users = list(db.users.find({"$or": [
                {"display_name": {"$regex": pattern, "$options": "i"}},
                {"email": {"$regex": pattern, "$options": "i"}},
                {"id": int(term)} if term.isdigit() else {"_id": {"$exists": False}},
            ]}, {"password_hash": 0}).limit(15))
            books = list(db.books.find({"$or": [
                {"title": {"$regex": pattern, "$options": "i"}},
                {"author": {"$regex": pattern, "$options": "i"}},
                {"id": int(term)} if term.isdigit() else {"_id": {"$exists": False}},
            ]}, {"chapters": 0}).limit(15))
            photos = list(db.photographer_photos.find({"$or": [
                {"title": {"$regex": pattern, "$options": "i"}},
                {"description": {"$regex": pattern, "$options": "i"}},
                {"id": int(term)} if term.isdigit() else {"_id": {"$exists": False}},
            ]}, {"image_data": 0, "thumbnail_data": 0}).limit(15))
            results = []
            for x in users:
                results.append({"type":"user","id":x["id"],"title":x.get("display_name",""),"subtitle":x.get("email",""),"avatar_url":avatar_public_url(x["id"],x.get("avatar_url","")),"created_at":x.get("created_at","")})
            for x in books:
                results.append({"type":"book","id":x["id"],"title":x.get("title",""),"subtitle":x.get("author",""),"owner_id":x.get("owner_id"),"status":x.get("status","")})
            for x in photos:
                results.append({"type":"photo","id":x["id"],"title":x.get("title","Фотография"),"subtitle":"Фотограф · аккаунт #"+str(x.get("user_id","")),"owner_id":x.get("user_id"),"status":x.get("status","")})
        else:
            like = "%"+term.replace("%","\\%").replace("_","\\_")+"%"
            users = db.execute("SELECT id,display_name,email,avatar_url,created_at FROM users WHERE display_name LIKE ? ESCAPE '\\' COLLATE NOCASE OR email LIKE ? ESCAPE '\\' COLLATE NOCASE OR CAST(id AS TEXT)=? LIMIT 15",(like,like,term)).fetchall()
            books = db.execute("SELECT id,title,author,owner_id,status FROM books WHERE title LIKE ? ESCAPE '\\' COLLATE NOCASE OR author LIKE ? ESCAPE '\\' COLLATE NOCASE OR CAST(id AS TEXT)=? LIMIT 15",(like,like,term)).fetchall()
            photos = db.execute("SELECT id,title,user_id,status FROM photographer_photos WHERE title LIKE ? ESCAPE '\\' COLLATE NOCASE OR description LIKE ? ESCAPE '\\' COLLATE NOCASE OR CAST(id AS TEXT)=? LIMIT 15",(like,like,term)).fetchall()
            results = []
            for x in users: results.append({"type":"user","id":x["id"],"title":x["display_name"],"subtitle":x["email"],"avatar_url":avatar_public_url(x["id"],x["avatar_url"]),"created_at":x["created_at"]})
            for x in books: results.append({"type":"book","id":x["id"],"title":x["title"],"subtitle":x["author"],"owner_id":x["owner_id"],"status":x["status"]})
            for x in photos: results.append({"type":"photo","id":x["id"],"title":x["title"],"subtitle":"Фотограф · аккаунт #"+str(x["user_id"]),"owner_id":x["user_id"],"status":x["status"]})
        return {"results": results[:40]}, HTTPStatus.OK, []

    if method == "GET" and path == "/api/admin/reports":
        if mongo:
            reports = list(db.moderation_reports.find({}).sort("created_at", -1).limit(100))
            for r in reports:
                r.pop("_id", None)
                reporter = db.users.find_one({"id": r.get("reporter_id")}, {"display_name":1,"email":1})
                r["reporter"] = (reporter or {}).get("display_name", "Удалённый пользователь")
        else:
            reports = [dict(r) for r in db.execute(
                "SELECT r.*,u.display_name AS reporter FROM moderation_reports r LEFT JOIN users u ON u.id=r.reporter_id ORDER BY r.created_at DESC LIMIT 100"
            ).fetchall()]
        for report in reports:
            target_type = report.get("target_type")
            target_id = report.get("target_id")
            if not target_id or target_type not in {"user", "book", "photo"}:
                continue
            if mongo:
                collection = {"user": db.users, "book": db.books, "photo": db.photographer_photos}[target_type]
                target = collection.find_one({"id": target_id}, {"display_name": 1, "title": 1, "avatar_url": 1})
                report["target_title"] = (target or {}).get("display_name" if target_type == "user" else "title", "Объект удалён")
                if target_type == "user":
                    report["target_avatar_url"] = avatar_public_url(target_id, (target or {}).get("avatar_url", ""))
            else:
                table, field = {"user": ("users", "display_name"), "book": ("books", "title"), "photo": ("photographer_photos", "title")}[target_type]
                if target_type == "user":
                    target = db.execute("SELECT display_name AS title, avatar_url FROM users WHERE id=?", (target_id,)).fetchone()
                    report["target_avatar_url"] = avatar_public_url(target_id, target["avatar_url"] if target else "")
                else:
                    target = db.execute(f"SELECT {field} AS title FROM {table} WHERE id=?", (target_id,)).fetchone()
                report["target_title"] = target["title"] if target else "Объект удалён"
        return {"reports": reports}, HTTPStatus.OK, []

    report_match = re.fullmatch(r"/api/admin/reports/(\d+)", path)
    if report_match and method == "PATCH":
        rid = int(report_match.group(1))
        status = str(h.read_json().get("status", "")).strip().lower()
        if status not in {"reviewed", "dismissed", "new"}:
            raise error(HTTPStatus.BAD_REQUEST, "Некорректный статус жалобы.")
        if mongo: db.moderation_reports.update_one({"id":rid},{"$set":{"status":status,"reviewed_at":utc_timestamp()}})
        else: db.execute("UPDATE moderation_reports SET status=?, reviewed_at=? WHERE id=?",(status,utc_timestamp(),rid))
        return {"ok":True}, HTTPStatus.OK, []

    delete_match = re.fullmatch(r"/api/admin/(users|books|photos)/(\d+)", path)
    if delete_match and method == "DELETE":
        kind, raw_id = delete_match.groups()
        item_id = int(raw_id)
        if kind == "users":
            target = db.users.find_one({"id":item_id}) if mongo else db.execute("SELECT id,email FROM users WHERE id=?",(item_id,)).fetchone()
            if target is None: raise error(HTTPStatus.NOT_FOUND, "Аккаунт не найден.")
            if str(target.get("email") if mongo else target["email"]).strip().lower() == admin_email:
                raise error(HTTPStatus.FORBIDDEN, "Нельзя удалить аккаунт владельца сайта из панели.")
            if mongo:
                owned_book_ids = [x["id"] for x in db.books.find({"owner_id":item_id},{"id":1})]
                owned_photo_ids = [x["id"] for x in db.photographer_photos.find({"user_id":item_id},{"id":1})]
                db.sessions.delete_many({"user_id":item_id})
                db.users.delete_one({"id":item_id})
                for collection, field in [
                    ("photographer_profiles","user_id"),("photographer_photos","user_id"),
                    ("photographer_albums","user_id"),("photographer_follows","user_id"),("photographer_follows","target_user_id"),
                    ("photographer_likes","user_id"),("photographer_favorites","user_id"),("photographer_comments","user_id"),
                    ("follows","follower_id"),("follows","followed_id"),("notifications","recipient_id"),
                    ("notifications","actor_id"),("user_book_library","user_id"),("bookmarks","user_id"),
                    ("book_ratings","user_id"),("book_reviews","user_id"),("games","owner_id")
                ]:
                    try: db[collection].delete_many({field:item_id})
                    except Exception: pass
                if owned_book_ids:
                    db.books.delete_many({"id":{"$in":owned_book_ids}})
                    for collection in ("bookmarks","book_ratings","book_reviews","user_book_library"):
                        db[collection].delete_many({"book_id":{"$in":owned_book_ids}})
                if owned_photo_ids:
                    for collection in ("photographer_likes","photographer_favorites","photographer_comments"):
                        db[collection].delete_many({"photo_id":{"$in":owned_photo_ids}})
                    db.photographer_photos.delete_many({"id":{"$in":owned_photo_ids}})
            else:
                db.execute("DELETE FROM users WHERE id=?",(item_id,))
        elif kind == "books":
            if mongo:
                db.books.delete_one({"id":item_id})
                for collection in ("bookmarks","book_ratings","book_reviews","user_book_library"):
                    db[collection].delete_many({"book_id":item_id})
            else:
                db.execute("DELETE FROM books WHERE id=?",(item_id,))
        else:
            if mongo:
                db.photographer_photos.delete_one({"id":item_id})
                for collection in ("photographer_likes","photographer_favorites","photographer_comments"):
                    db[collection].delete_many({"photo_id":item_id})
            else:
                db.execute("DELETE FROM photographer_photos WHERE id=?",(item_id,))
        return {"ok":True,"deleted":{"type":kind[:-1],"id":item_id}}, HTTPStatus.OK, []
    raise error(HTTPStatus.NOT_FOUND, "Административный маршрут не найден.")


class BiblioHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Biblio/1.0"

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, format_string, *args):
        print(f"{self.address_string()} - {format_string % args}")

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'; frame-src 'self' https:; object-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline' https:; img-src 'self' data: blob: https:; font-src 'self' data: https:; connect-src 'self' https: wss:; media-src 'self' https: blob:")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if self.headers.get("X-Forwarded-Proto", "").lower() == "https" or isinstance(self.connection, ssl.SSLSocket):
            self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        super().end_headers()

    def encode_response_body(self, body):
        accepted = self.headers.get("Accept-Encoding", "").lower()
        gzip_supported = any(
            item.split(";", 1)[0].strip() == "gzip"
            and not re.search(r";\s*q=0(?:\.0*)?(?:\s|$)", item)
            for item in accepted.split(",")
        )
        if gzip_supported and len(body) >= 512:
            return gzip.compress(body, compresslevel=6, mtime=0), True
        return body, False

    def send_json(self, status, payload, extra_headers=None, cache_control="no-store"):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        body, compressed = self.encode_response_body(body)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("Vary", "Accept-Encoding")
        if compressed:
            self.send_header("Content-Encoding", "gzip")
        if extra_headers:
            for name, value in extra_headers:
                self.send_header(name, value)
        self.end_headers()
        if not getattr(self, "_head_request", False):
            self.wfile.write(body)

    def read_json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise APIError(HTTPStatus.BAD_REQUEST, "Некорректный размер запроса.") from exc
        if length < 0 or length > MAX_REQUEST_BYTES:
            raise APIError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Запрос слишком большой.")
        if length == 0:
            raise APIError(HTTPStatus.BAD_REQUEST, "Пустой запрос.")
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise APIError(HTTPStatus.BAD_REQUEST, "Запрос передан не полностью.")
            data = json.loads(raw)
        except socket.timeout as exc:
            raise APIError(HTTPStatus.REQUEST_TIMEOUT, "Время ожидания тела запроса истекло.") from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise APIError(HTTPStatus.BAD_REQUEST, "Некорректный JSON.") from exc
        if not isinstance(data, dict):
            raise APIError(HTTPStatus.BAD_REQUEST, "Ожидался JSON-объект.")
        return data

    def read_json_or_empty(self):
        if self.headers.get("Content-Length") in (None, "0"):
            return {}
        try:
            return self.read_json()
        except APIError as exc:
            if exc.status == HTTPStatus.BAD_REQUEST and self.headers.get("Content-Length") in (None, "0"):
                return {}
            raise

    def check_origin(self):
        origin = self.headers.get("Origin")
        if origin:
            parsed = urlsplit(origin)
            if parsed.netloc != self.headers.get("Host") or parsed.scheme not in ("http", "https"):
                raise APIError(HTTPStatus.FORBIDDEN, "Запрос с другого сайта запрещён.")

    def cookie_headers(self, token, max_age):
        value = f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}"
        if self.headers.get("X-Forwarded-Proto", "").lower() == "https" or isinstance(self.connection, ssl.SSLSocket):
            value += "; Secure"
        return [("Set-Cookie", value)]

    def enforce_rate_limit(self, scope, limit, window_seconds, message, client_scoped=True):
        client_ip = self.client_address[0] if self.client_address else "unknown"
        if os.environ.get("BIBLIO_TRUST_PROXY_HEADERS", "").strip().lower() in {"1", "true", "yes"}:
            forwarded = self.headers.get("X-Forwarded-For", "")
            if forwarded:
                client_ip = forwarded.split(",")[-1].strip()[:64] or client_ip
        key = f"{scope}:{client_ip}" if client_scoped else scope
        now = time.monotonic()
        with _RATE_LIMIT_LOCK:
            recent = [stamp for stamp in _RATE_LIMITS.get(key, []) if now - stamp < window_seconds]
            if len(recent) >= limit:
                _RATE_LIMITS[key] = recent
                raise APIError(HTTPStatus.TOO_MANY_REQUESTS, message)
            recent.append(now)
            _RATE_LIMITS[key] = recent
            if len(_RATE_LIMITS) > 10000:
                for old_key, stamps in list(_RATE_LIMITS.items()):
                    if not stamps or now - stamps[-1] >= 3600:
                        _RATE_LIMITS.pop(old_key, None)

    def current_user(self, db, required=False):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except CookieError:
            cookie = SimpleCookie()
        morsel = cookie.get(SESSION_COOKIE)
        if morsel is None:
            if required:
                raise APIError(HTTPStatus.UNAUTHORIZED, "Войди в аккаунт, чтобы продолжить.")
            return None
        token_hash = hashlib.sha256(morsel.value.encode("utf-8")).hexdigest()
        row = db.execute(
            """
            SELECT users.* FROM sessions
            JOIN users ON users.id = sessions.user_id
            WHERE sessions.token_hash = ? AND sessions.expires_at > ?
            """,
            (token_hash, int(time.time())),
        ).fetchone()
        if row is None:
            if required:
                raise APIError(HTTPStatus.UNAUTHORIZED, "Сессия истекла. Войди снова.")
            return None
        if urlsplit(self.path).path in ("/api/me", "/api/achievements"):
            db.execute("INSERT OR IGNORE INTO user_activity_days (user_id, activity_date) VALUES (?, ?)", (row["id"], datetime.datetime.now(datetime.timezone.utc).date().isoformat()))
        return row

    def current_user_mongo(self, db, required=False):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except CookieError:
            cookie = SimpleCookie()
        morsel = cookie.get(SESSION_COOKIE)
        if morsel is None:
            if required:
                raise APIError(HTTPStatus.UNAUTHORIZED, "Войди в аккаунт, чтобы продолжить.")
            return None
        token_hash = hashlib.sha256(morsel.value.encode("utf-8")).hexdigest()
        session = db.sessions.find_one(
            {"token_hash": token_hash, "expires_at": {"$gt": int(time.time())}}
        )
        user = db.users.find_one({"id": session["user_id"]}) if session else None
        if user is None:
            if required:
                raise APIError(HTTPStatus.UNAUTHORIZED, "Сессия истекла. Войди снова.")
            return None
        if urlsplit(self.path).path in ("/api/me", "/api/achievements"):
            activity_date = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
            db.user_activity_days.update_one({"user_id": user["id"], "activity_date": activity_date}, {"$setOnInsert": {"user_id": user["id"], "activity_date": activity_date}}, upsert=True)
        return user

    def serve_user_avatar(self, user_id):
        try:
            if MONGODB_URI:
                user = get_mongo_database().users.find_one({"id": user_id}, {"avatar_url": 1})
                image_data = user.get("avatar_url", "") if user else ""
            else:
                with connect_db() as db:
                    user = db.execute("SELECT avatar_url FROM users WHERE id = ?", (user_id,)).fetchone()
                    image_data = user["avatar_url"] if user else ""
            if not isinstance(image_data, str) or not image_data.startswith("data:image/"):
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Аватар не найден."})
                return
            header, encoded = image_data.split(",", 1)
            content_type = header[5:].split(";", 1)[0].lower()
            if content_type not in {"image/png", "image/jpeg", "image/webp"}:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Аватар не найден."})
                return
            body = base64.b64decode(encoded, validate=True)
            if not body or len(body) > 600_000:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Аватар не найден."})
                return
            etag = '"' + hashlib.sha256(body).hexdigest() + '"'
            cache_control = "public, max-age=0, must-revalidate"
            if self.headers.get("If-None-Match") == etag:
                self.send_response(HTTPStatus.NOT_MODIFIED)
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", cache_control)
                self.end_headers()
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache_control)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if not getattr(self, "_head_request", False):
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            print(f"Avatar error for user {user_id}: {exc}")
            self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Не удалось загрузить аватар."})

    def serve_book_cover(self, book_id):
        try:
            if MONGODB_URI:
                db = get_mongo_database()
                book = db.books.find_one(
                    {"id": book_id},
                    {"owner_id": 1, "status": 1, "cover_data": 1},
                )
                if book and book.get("status") != "published":
                    user = self.current_user_mongo(db)
                    if not user or int(user["id"]) != int(book["owner_id"]):
                        book = None
            else:
                with connect_db() as db:
                    book = db.execute(
                        "SELECT owner_id,status,cover_data FROM books WHERE id = ?",
                        (book_id,),
                    ).fetchone()
                    if book and book["status"] != "published":
                        user = self.current_user(db)
                        if not user or int(user["id"]) != int(book["owner_id"]):
                            book = None
            image_data = book.get("cover_data", "") if isinstance(book, dict) else (
                book["cover_data"] if book else ""
            )
            if not isinstance(image_data, str) or not image_data.startswith("data:image/"):
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Обложка не найдена."})
                return
            header, encoded = image_data.split(",", 1)
            content_type = header[5:].split(";", 1)[0].lower()
            if content_type not in {"image/webp", "image/jpeg", "image/png"}:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Обложка не найдена."})
                return
            try:
                body = base64.b64decode(encoded, validate=True)
            except (ValueError, binascii.Error):
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Обложка не найдена."})
                return
            if not body or len(body) > 500_000:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "Обложка не найдена."})
                return
            etag = '"' + hashlib.sha256(body).hexdigest() + '"'
            is_public = book["status"] == "published"
            cache_control = (
                "public, max-age=3600, must-revalidate"
                if is_public
                else "private, no-store"
            )
            if self.headers.get("If-None-Match") == etag:
                self.send_response(HTTPStatus.NOT_MODIFIED)
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", cache_control)
                self.end_headers()
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache_control)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if not getattr(self, "_head_request", False):
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            print(f"Book cover error for {book_id}: {exc}")
            self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Не удалось загрузить обложку."})

    def serve_photographer_image(self, photo_id):
        try:
            is_thumbnail = (parse_qs(urlsplit(self.path).query).get("size") or [""])[0] == "thumb"
            if MONGODB_URI:
                db = get_mongo_database()
                photo = db.photographer_photos.find_one(
                    {"id": photo_id, "status": "published"},
                    {"image_data": 1, "thumbnail_data": 1},
                )
                image_data = (photo or {}).get("image_data", "")
                thumbnail_data = (photo or {}).get("thumbnail_data", "")
            else:
                with connect_db() as db:
                    photo = db.execute(
                        "SELECT image_data,thumbnail_data FROM photographer_photos WHERE id=? AND status='published'",
                        (photo_id,),
                    ).fetchone()
                image_data = photo["image_data"] if photo else ""
                thumbnail_data = photo["thumbnail_data"] if photo else ""
            if is_thumbnail and thumbnail_data.startswith("data:image/"):
                header, encoded = thumbnail_data.split(",", 1)
                content_type = header[5:].split(";", 1)[0]
                body = base64.b64decode(encoded, validate=True)
            else:
                if not image_data or not image_data.startswith("data:image/"):
                    self.send_json(HTTPStatus.NOT_FOUND, {"error": "Фотография не найдена."})
                    return
                header, encoded = image_data.split(",", 1)
                content_type = header[5:].split(";", 1)[0]
                body = base64.b64decode(encoded, validate=True)
                # Legacy fallback for photos uploaded before thumbnail storage.
                if is_thumbnail:
                    try:
                        with Image.open(io.BytesIO(body)) as source:
                            source.thumbnail((640, 640), Image.Resampling.LANCZOS)
                            has_alpha = "A" in source.getbands()
                            thumbnail = source.convert("RGBA" if has_alpha else "RGB")
                            output = io.BytesIO()
                            try:
                                thumbnail.save(output, format="WEBP", quality=78, method=4)
                                content_type = "image/webp"
                            except (OSError, ValueError):
                                output = io.BytesIO()
                                thumbnail.convert("RGB").save(output, format="JPEG", quality=80, optimize=True)
                                content_type = "image/jpeg"
                            body = output.getvalue()
                    except (UnidentifiedImageError, OSError, ValueError):
                        pass
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "public, max-age=604800, stale-while-revalidate=86400")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if not getattr(self, "_head_request", False):
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            print(f"Photographer image error for {photo_id}: {exc}")
            self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Не удалось загрузить фотографию."})

    def send_error(self, code, message=None, explain=None):
        if getattr(self, "_head_request", False):
            self.send_response(code, message)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        super().send_error(code, message, explain)

    def do_HEAD(self):
        self._head_request = True
        try:
            self.do_GET()
        finally:
            self._head_request = False
    def do_GET(self):
        path = urlsplit(self.path).path
        book_cover_match = re.fullmatch(r"/api/books/(\d+)/cover", path)
        if book_cover_match:
            self.serve_book_cover(int(book_cover_match.group(1)))
            return
        avatar_match = re.fullmatch(r"/api/users/(\d+)/avatar", path)
        if avatar_match:
            self.serve_user_avatar(int(avatar_match.group(1)))
            return
        image_match = re.fullmatch(r"/api/photographers/photos/(\d+)/image", path)
        if image_match:
            self.serve_photographer_image(int(image_match.group(1)))
        elif path == "/favicon.ico":
            self.serve_static("/favicon.svg")
        elif path == "/health":
            self.send_json(HTTPStatus.OK, {"status": "ok"})
        elif path.startswith("/api/"):
            self.handle_api("GET", path)
        else:
            self.serve_static(self.path)

    def do_POST(self):
        self.handle_api("POST", urlsplit(self.path).path)

    def do_PUT(self):
        self.handle_api("PUT", urlsplit(self.path).path)

    def do_PATCH(self):
        self.handle_api("PATCH", urlsplit(self.path).path)

    def do_DELETE(self):
        self.handle_api("DELETE", urlsplit(self.path).path)

    def handle_api(self, method, path):
        parsed_query = parse_qs(urlsplit(self.path).query)
        if not path.startswith("/api/"):
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "Маршрут не найден."})
            return
        try:
            if method in ("POST", "PUT", "PATCH", "DELETE"):
                self.check_origin()
            limits = {
                ("POST", "/api/login"): (10, 900, "Слишком много попыток входа. Подожди 15 минут."),
                ("POST", "/api/register"): (5, 3600, "Слишком много регистраций с этого подключения. Попробуй позже."),
                ("POST", "/api/verify-email"): (12, 600, "Слишком много попыток подтверждения. Подожди 10 минут."),
                ("POST", "/api/account/email-change"): (5, 3600, "Слишком много запросов на смену email. Попробуй позже."),
                ("POST", "/api/account/email-change/verify"): (10, 600, "Слишком много попыток подтверждения. Подожди 10 минут."),
            }
            limit = limits.get((method, path))
            if limit:
                self.enforce_rate_limit(path, limit[0], limit[1], limit[2])
            if method == "POST" and re.fullmatch(r"/api/messages/\d+", path):
                self.enforce_rate_limit("direct-messages", 40, 60, "Слишком часто отправляешь сообщения. Подожди минуту.")
            if method == "POST" and (
                path == "/api/games/enter"
                or re.fullmatch(r"/api/games/\d+/join", path)
                or re.fullmatch(r"/api/chess/rooms/[A-Za-z0-9]{6,16}/join", path)
                or re.fullmatch(r"/api/bunker/rooms/[A-Za-z0-9]{6,16}/join", path)
            ):
                self.enforce_rate_limit("game-join", 30, 600, "Слишком много попыток входа в игровые комнаты. Попробуй позже.")
            if MONGODB_URI:
                db = get_mongo_database()
                result, status, headers = self.dispatch_mongo_api(db, method, path, parsed_query)
            else:
                with connect_db() as db:
                    result, status, headers = self.dispatch_api(db, method, path, parsed_query)
            if method == "GET" and path == "/api/books":
                cache_control = "public, max-age=20, stale-while-revalidate=60"
            elif method == "GET" and path == "/api/stats":
                cache_control = "public, max-age=10, stale-while-revalidate=20"
            else:
                cache_control = "no-store"
            self.send_json(status, result, headers, cache_control=cache_control)
        except APIError as exc:
            self.send_json(exc.status, {"error": exc.message})
        except DuplicateKeyError as exc:
            message = "Этот адрес электронной почты уже зарегистрирован."
            if path == "/api/newsletter":
                message = "Этот email уже подписан на рассылку."
            elif re.fullmatch(r"/api/books", path):
                message = "Не удалось сохранить книгу."
            self.send_json(HTTPStatus.CONFLICT, {"error": message})
        except sqlite3.IntegrityError as exc:
            message = "Этот адрес электронной почты уже зарегистрирован."
            if "books.owner_id" in str(exc):
                message = "Не удалось сохранить книгу."
            elif "newsletter_subscribers.email" in str(exc):
                message = "Этот email уже подписан на рассылку."
            self.send_json(HTTPStatus.CONFLICT, {"error": message})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            print(f"API error on {method} {path}: {exc}")
            self.send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "Внутренняя ошибка сервера."},
            )

    def create_mongo_session(self, db, user_id):
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        expires_at = int(time.time()) + SESSION_SECONDS
        db.sessions.delete_many({"expires_at": {"$lte": int(time.time())}})
        db.sessions.insert_one(
            {"token_hash": token_hash, "user_id": user_id, "expires_at": expires_at}
        )
        return self.cookie_headers(token, SESSION_SECONDS)

    @staticmethod
    def mongo_book_document(user_id, book, book_id=None):
        now = utc_timestamp()
        chapters = [
            {
                "id": position,
                "position": position,
                "title": chapter["title"],
                "content": chapter["content"],
            }
            for position, chapter in enumerate(book["chapters"], start=1)
        ]
        page_total = sum(len(chapter["content"]) for chapter in chapters)
        document = {
            "owner_id": user_id,
            "title": book["title"],
            "author": book["author"],
            "genre": book["genre"],
            "age_rating": book["age_rating"],
            "description": book["description"],
            "language": book["language"],
            "tags": book["tags"],
            "page_count": max(1, (page_total + 1799) // 1800) if page_total else 0,
            "chapters": chapters,
            "status": book["status"],
            "updated_at": now,
        }
        if "cover_data" in book:
            document["cover_data"] = book["cover_data"]
        if book_id is not None:
            document["id"] = book_id
            document["created_at"] = now
        return document

    def dispatch_mongo_api(self, db, method, path, query=None):
        query = query or {}
        admin_result = dispatch_moderation_api(self, db, method, path, query, APIError, True)
        if admin_result is not None: return admin_result
        if path.startswith("/api/bunker/"):
            return dispatch_bunker_api(self, db, method, path, APIError, True)
        if path.startswith("/api/chess/"):
            return dispatch_chess_api(self, db, method, path, APIError, True)
        if re.fullmatch(r"/api/games/\d+/story", path):
            return dispatch_dnd_solo_story(self, db, method, path, APIError, True)
        if path.startswith("/api/photographers"):
            return dispatch_photographers_api(
                self, db, method, path, query, APIError, True, next_mongo_id, utc_timestamp
            )

        direct_thread_match = re.fullmatch(r"/api/messages/(\d+)", path)
        if path == "/api/messages" and method == "GET":
            viewer = self.current_user_mongo(db, required=True)
            recent = list(db.direct_messages.find({"$or": [{"sender_id": viewer["id"]}, {"recipient_id": viewer["id"]}]}).sort([("created_at", DESCENDING), ("id", DESCENDING)]).limit(500))
            other_ids = list({item["recipient_id"] if item["sender_id"] == viewer["id"] else item["sender_id"] for item in recent})
            people = {person["id"]: person for person in db.users.find({"id": {"$in": other_ids}}, {"id": 1, "display_name": 1, "avatar_url": 1})} if other_ids else {}
            unread_counts = {item["_id"]: item["total"] for item in db.direct_messages.aggregate([
                {"$match": {"recipient_id": viewer["id"], "read_at": None}},
                {"$group": {"_id": "$sender_id", "total": {"$sum": 1}}},
            ])}
            conversations, seen = [], set()
            for item in recent:
                other_id = item["recipient_id"] if item["sender_id"] == viewer["id"] else item["sender_id"]
                if other_id in seen or other_id not in people: continue
                seen.add(other_id)
                person = people[other_id]
                unread_count = unread_counts.get(other_id, 0)
                conversations.append({"user": {"id": other_id, "display_name": person.get("display_name", "Участник"), "avatar_url": avatar_public_url(other_id, person.get("avatar_url", ""))},
                    "last_message": {"id": item["id"], "body": item["body"], "created_at": item["created_at"], "is_mine": item["sender_id"] == viewer["id"]}, "unread_count": unread_count})
            return {"conversations": conversations}, HTTPStatus.OK, []
        if direct_thread_match and method in ("GET", "POST"):
            viewer = self.current_user_mongo(db, required=True)
            other_id = int(direct_thread_match.group(1))
            if other_id == viewer["id"]: raise APIError(HTTPStatus.BAD_REQUEST, "Нельзя отправить сообщение самому себе.")
            person = db.users.find_one({"id": other_id}, {"id": 1, "display_name": 1, "avatar_url": 1})
            if person is None: raise APIError(HTTPStatus.NOT_FOUND, "Пользователь не найден.")
            if method == "GET":
                now = utc_timestamp()
                db.direct_messages.update_many({"sender_id": other_id, "recipient_id": viewer["id"], "read_at": None}, {"$set": {"read_at": now}})
                db.notifications.update_many({"recipient_id": viewer["id"], "actor_id": other_id, "type": "direct_message", "read_at": None}, {"$set": {"read_at": now}})
                try:
                    limit = min(100, max(1, int((query.get("limit") or ["50"])[0])))
                    before_id = max(0, int((query.get("before_id") or ["0"])[0]))
                except (TypeError, ValueError): raise APIError(HTTPStatus.BAD_REQUEST, "Некорректные параметры переписки.")
                selector = {"$or": [{"sender_id": viewer["id"], "recipient_id": other_id}, {"sender_id": other_id, "recipient_id": viewer["id"]}]}
                if before_id: selector["id"] = {"$lt": before_id}
                rows = list(db.direct_messages.find(selector).sort([("created_at", DESCENDING), ("id", DESCENDING)]).limit(limit))
                rows.reverse()
                return {"user": {"id": other_id, "display_name": person.get("display_name", "Участник"), "avatar_url": avatar_public_url(other_id, person.get("avatar_url", ""))},
                    "messages": [{"id": item["id"], "body": item["body"], "created_at": item["created_at"], "is_mine": item["sender_id"] == viewer["id"]} for item in rows]}, HTTPStatus.OK, []
            payload = self.read_json()
            body = payload.get("body")
            if not isinstance(body, str): raise APIError(HTTPStatus.BAD_REQUEST, "Напиши текст сообщения.")
            body = body.strip()
            if not body or len(body) > 2000: raise APIError(HTTPStatus.BAD_REQUEST, "Сообщение должно содержать от 1 до 2000 символов.")
            stamp, message_id = utc_timestamp(), next_mongo_id(db, "direct_messages")
            db.direct_messages.insert_one({"id": message_id, "sender_id": viewer["id"], "recipient_id": other_id, "body": body, "created_at": stamp, "read_at": None})
            db.notifications.insert_one({"id": next_mongo_id(db, "notifications"), "recipient_id": other_id, "actor_id": viewer["id"], "type": "direct_message", "target_id": viewer["id"], "created_at": stamp, "read_at": None})
            return {"message": {"id": message_id, "body": body, "created_at": stamp, "is_mine": True}}, HTTPStatus.CREATED, []

        if path == "/api/club/topics" and method == "GET":
            viewer=self.current_user_mongo(db,required=True)
            try:
                limit=min(50,max(1,int((query.get("limit") or ["20"])[0])))
                offset=max(0,int((query.get("offset") or ["0"])[0]))
            except (TypeError,ValueError):
                raise APIError(HTTPStatus.BAD_REQUEST,"Некорректные параметры книжного клуба.")
            total=db.club_topics.count_documents({})
            topics=list(db.club_topics.find({}).sort([("updated_at",DESCENDING),("id",DESCENDING)]).skip(offset).limit(limit))
            topic_ids=[x["id"] for x in topics]
            counts={}
            if topic_ids:
                for item in db.club_messages.find({"topic_id":{"$in":topic_ids}},{"topic_id":1}):
                    counts[item["topic_id"]]=counts.get(item["topic_id"],0)+1
            author_ids=list({x["user_id"] for x in topics})
            authors={x["id"]:x for x in db.users.find({"id":{"$in":author_ids}},{"id":1,"display_name":1,"avatar_url":1})} if author_ids else {}
            return {"topics":[{"id":x["id"],"title":x["title"],"body":x["body"],"category":x.get("category","Общее"),
                "created_at":x["created_at"],"updated_at":x["updated_at"],"message_count":counts.get(x["id"],0),
                "author":{"id":authors.get(x["user_id"],{}).get("id",x["user_id"]),
                "display_name":authors.get(x["user_id"],{}).get("display_name","Участник"),
                "avatar_url":avatar_public_url(x["user_id"],authors.get(x["user_id"],{}).get("avatar_url",""))}}
                for x in topics],"total":total,"limit":limit,"offset":offset},HTTPStatus.OK,[]
        if path == "/api/club/topics" and method == "POST":
            viewer=self.current_user_mongo(db,required=True); data=self.read_json()
            title=str(data.get("title","")).strip(); body=str(data.get("body","")).strip(); category=str(data.get("category","Общее")).strip() or "Общее"
            if not title or len(title)>120: raise APIError(HTTPStatus.BAD_REQUEST,"Название темы должно содержать от 1 до 120 символов.")
            if not body or len(body)>3000: raise APIError(HTTPStatus.BAD_REQUEST,"Описание темы должно содержать от 1 до 3000 символов.")
            if len(category)>40: raise APIError(HTTPStatus.BAD_REQUEST,"Категория не должна превышать 40 символов.")
            stamp=utc_timestamp(); topic_id=next_mongo_id(db,"club_topics")
            topic={"id":topic_id,"user_id":viewer["id"],"title":title,"body":body,"category":category,"created_at":stamp,"updated_at":stamp}
            db.club_topics.insert_one(topic)
            return {"topic":{"id":topic_id,"title":title,"body":body,"category":category,"created_at":stamp,"updated_at":stamp,"message_count":0,
                "author":{"id":viewer["id"],"display_name":viewer["display_name"],"avatar_url":avatar_public_url(viewer["id"],viewer.get("avatar_url",""))}}},HTTPStatus.CREATED,[]
        club_messages_match=re.fullmatch(r"/api/club/topics/(\d+)/messages",path)
        if club_messages_match and method == "GET":
            viewer=self.current_user_mongo(db,required=True); topic_id=int(club_messages_match.group(1))
            topic=db.club_topics.find_one({"id":topic_id})
            if not topic: raise APIError(HTTPStatus.NOT_FOUND,"Тема обсуждения не найдена.")
            rows=list(db.club_messages.find({"topic_id":topic_id}).sort([("created_at",ASCENDING),("id",ASCENDING)]))
            author_ids=list({x["user_id"] for x in rows})
            authors={x["id"]:x for x in db.users.find({"id":{"$in":author_ids}},{"id":1,"display_name":1,"avatar_url":1})} if author_ids else {}
            messages=[{"id":x["id"],"topic_id":topic_id,"body":x["body"],"created_at":x["created_at"],
                "author":{"id":authors.get(x["user_id"],{}).get("id",x["user_id"]),
                "display_name":authors.get(x["user_id"],{}).get("display_name","Участник"),
                "avatar_url":avatar_public_url(x["user_id"],authors.get(x["user_id"],{}).get("avatar_url",""))}} for x in rows]
            return {"topic":{"id":topic_id,"title":topic["title"],"body":topic["body"],"category":topic.get("category","Общее")},"messages":messages},HTTPStatus.OK,[]
        if club_messages_match and method == "POST":
            viewer=self.current_user_mongo(db,required=True); topic_id=int(club_messages_match.group(1)); data=self.read_json()
            topic=db.club_topics.find_one({"id":topic_id})
            if not topic: raise APIError(HTTPStatus.NOT_FOUND,"Тема обсуждения не найдена.")
            body=str(data.get("body","")).strip()
            if not body or len(body)>2000: raise APIError(HTTPStatus.BAD_REQUEST,"Сообщение должно содержать от 1 до 2000 символов.")
            stamp=utc_timestamp(); message_id=next_mongo_id(db,"club_messages")
            row={"id":message_id,"topic_id":topic_id,"user_id":viewer["id"],"body":body,"created_at":stamp}
            db.club_messages.insert_one(row)
            db.club_topics.update_one({"id":topic_id},{"$set":{"updated_at":stamp}})
            if topic["user_id"]!=viewer["id"]:
                db.notifications.insert_one({"id":next_mongo_id(db,"notifications"),"recipient_id":topic["user_id"],"actor_id":viewer["id"],"type":"club_message","target_id":topic_id,"created_at":stamp,"read_at":None})
            return {"message":{"id":message_id,"topic_id":topic_id,"body":body,"created_at":stamp,
                "author":{"id":viewer["id"],"display_name":viewer["display_name"],"avatar_url":avatar_public_url(viewer["id"],viewer.get("avatar_url",""))}}},HTTPStatus.CREATED,[]
        if method == "GET" and path == "/api/achievements":
            user=self.current_user_mongo(db,required=True); uid=user["id"]
            library_rows=list(db.user_book_library.find({"user_id":uid},{"_id":0,"book_id":1,"status":1,"chapter":1}))
            reading_rows=[x for x in library_rows if x.get("status") in ("reading","completed")]
            completed_rows=[x for x in library_rows if x.get("status")=="completed"]
            def achievement_int(value, fallback=0):
             try: return int(value)
             except (TypeError,ValueError): return fallback
            ids=[int(x["book_id"]) for x in reading_rows if x.get("book_id") is not None]; genres=set()
            library_ids=[int(x["book_id"]) for x in library_rows if x.get("book_id") is not None]
            completed_ids=[int(x["book_id"]) for x in completed_rows if x.get("book_id") is not None]
            library_summary={"library_books":len(library_rows),"reading_books":sum(x.get("status")=="reading" for x in library_rows),
             "completed_books":len(completed_rows),"chapters_read":sum(max(0,achievement_int(x.get("chapter")))+1 for x in reading_rows)}
            if ids: genres={x.get("genre") for x in db.books.find({"id":{"$in":ids}},{"_id":0,"genre":1}) if x.get("genre")}
            genre_rows=list(db.books.aggregate([
             {"$match":{"id":{"$in":library_ids}}},
             {"$group":{"_id":"$genre","count":{"$sum":1}}}
            ])) if library_ids else []
            same_genre_books=max((int(x.get("count",0)) for x in genre_rows if x.get("_id")),default=0)
            completed_authors={str(x.get("author","")).strip().casefold() for x in db.books.find({"id":{"$in":completed_ids}},{"_id":0,"author":1})}
            authors_read=len({x for x in completed_authors if x})
            review_rows=list(db.book_reviews.find({"user_id":uid},{"_id":0,"content":1}))
            review_summary={"reviews":len(review_rows),"long_reviews":sum(len(str(x.get("content","")))>=500 for x in review_rows)}
            photos=list(db.photographer_photos.find({"user_id":uid,"status":"published"},{"_id":0,"id":1,"category":1}))
            activity_dates=[x.get("activity_date") for x in db.user_activity_days.find({"user_id":uid},{"activity_date":1})]
            active_days=len(activity_dates); active_streak=calculate_active_day_streak(activity_dates)
            account_days=calculate_account_age_days(user.get("created_at",""))
            photo_ids=[x["id"] for x in photos]
            chess_rows=list(db.chess_rooms.find({"status":{"$in":["active","finished"]},"$or":[{"white_id":uid},{"black_id":uid}]},{"_id":0,"white_id":1,"black_id":1,"status":1,"result":1}))
            finished_chess=[x for x in chess_rows if x.get("status")=="finished"]
            chess_wins=sum(1 for x in finished_chess if (("белые" in str(x.get("result","")).casefold() and x.get("white_id")==uid) or ("чёрные" in str(x.get("result","")).casefold() and x.get("black_id")==uid)))
            chess_summary={"chess_games":len(chess_rows),"chess_games_finished":len(finished_chess),"chess_wins":chess_wins}
            bunker_games=db.bunker_rooms.count_documents({"members.user_id":uid}); bunker_finished=db.bunker_rooms.count_documents({"members.user_id":uid,"status":"finished"}); bunker_wins=db.bunker_rooms.count_documents({"survivors.user_id":uid,"status":"finished"})
            dnd_sessions=db.game_sessions.count_documents({"user_id":uid}); dnd_characters=db.game_characters.count_documents({"user_id":uid}); unlocked_docs=list(db.user_achievements.find({"user_id":uid}))
            dnd_levels=[achievement_int(x.get("level"),1) for x in db.game_characters.find({"user_id":uid},{"_id":0,"level":1})]
            dnd_level=max(dnd_levels,default=1)
            metrics={"account":1,"avatar":int(bool(user.get("avatar_url"))),"bio":int(bool(str(user.get("bio","")).strip())),
             "library_books":int(library_summary.get("library_books",0)),"reading_books":int(library_summary.get("reading_books",0)),"chapters_read":int(library_summary.get("chapters_read",0)),
             "bookmarks":db.bookmarks.count_documents({"user_id":uid}),"ratings":db.book_ratings.count_documents({"user_id":uid}),"reviews":int(review_summary.get("reviews",0)),"long_reviews":int(review_summary.get("long_reviews",0)),
             "comments":db.photographer_comments.count_documents({"user_id":uid}),"photo_likes_given":db.photographer_likes.count_documents({"user_id":uid}),"photos":len(photos),
             "photo_likes_received":db.photographer_likes.count_documents({"photo_id":{"$in":photo_ids}}) if photo_ids else 0,
             "following":db.follows.count_documents({"follower_id":uid}),"followers":db.follows.count_documents({"followed_id":uid}),
             "dnd_sessions":dnd_sessions,"dnd_characters":dnd_characters,"dnd_level":dnd_level,
             "active_days":active_days,"active_streak":active_streak,"account_age_days":account_days,"account_age_active_days":active_days if account_days>=365 else 0,"completed_books":int(library_summary.get("completed_books",0)),"genres_read":len(genres),
             "authors_read":authors_read,"same_genre_books":same_genre_books,"photo_categories":len({str(x.get("category","")).strip() for x in photos if str(x.get("category","")).strip()}),
             "chess_games":int(chess_summary.get("chess_games",0)),"chess_games_finished":int(chess_summary.get("chess_games_finished",0)),"chess_wins":int(chess_summary.get("chess_wins",0)),"bunker_games":bunker_games,"bunker_games_finished":bunker_finished,"bunker_wins":bunker_wins,"unlocked_count":len(unlocked_docs)}
            metrics["club_topics"]=db.club_topics.count_documents({"user_id":uid})
            metrics["club_messages"]=db.club_messages.count_documents({"user_id":uid})
            participated=set(db.club_topics.distinct("id",{"user_id":uid}))|set(db.club_messages.distinct("topic_id",{"user_id":uid}))
            metrics["club_discussions"]=len(participated)
            metrics["all_game_modes"]=int(metrics["chess_games"]>0)+int(metrics["dnd_sessions"]>0)+int(metrics["bunker_games"]>0)
            unlocked_ids={int(x["achievement_id"]) for x in unlocked_docs}
            tier_by_id={int(item["id"]):int(item["tier"]) for item in ACHIEVEMENT_CATALOG}
            metrics["tier_3_unlocked"]=sum(1 for achievement_id in unlocked_ids if tier_by_id.get(achievement_id)==3)
            metrics["tier_4_unlocked"]=sum(1 for achievement_id in unlocked_ids if tier_by_id.get(achievement_id,5)<=4)
            newly=[]
            for item in ACHIEVEMENT_CATALOG:
             if not item.get("enabled") or item["id"] in unlocked_ids or item["metric"] not in metrics or int(metrics[item["metric"]])<int(item["target"]): continue
             result=db.user_achievements.update_one({"user_id":uid,"achievement_id":item["id"]},{"$setOnInsert":{"user_id":uid,"achievement_id":item["id"],"unlocked_at":utc_timestamp()}},upsert=True)
             if result.upserted_id is not None:
              newly.append(item["id"]); unlocked_ids.add(item["id"]); metrics["unlocked_count"]+=1
              db.notifications.insert_one({"id": next_mongo_id(db, "notifications"), "recipient_id": uid, "actor_id": uid, "type": "achievement_unlocked", "target_id": item["id"], "created_at": utc_timestamp(), "read_at": None})
            docs=list(db.user_achievements.find({"user_id":uid})); unlocked={int(x["achievement_id"]):x.get("unlocked_at") for x in docs}; achievements=[]
            for item in ACHIEVEMENT_CATALOG:
             available=bool(item.get("enabled")) and item["metric"] in metrics; current=max(0,int(metrics.get(item["metric"],0))) if available else None; target=int(item["target"]); done=item["id"] in unlocked
             achievements.append({**item,"enabled":available,"current":current,"progress":100 if done else (min(100,int(current*100/target)) if available and target else None),"unlocked":done,"unlocked_at":unlocked.get(item["id"])})
            return {"achievements":achievements,"newly_unlocked":newly,"summary":{"unlocked":len(unlocked),"total":len(ACHIEVEMENT_CATALOG),"points":sum(int(x["points"]) for x in ACHIEVEMENT_CATALOG if x["id"] in unlocked)}},HTTPStatus.OK,[]

        if method == "GET" and path == "/api/authors":
            grouped = list(db.books.aggregate([
                {"$match": {"status": "published", "author": {"$nin": ["", None]}}},
                {"$group": {
                    "_id": "$owner_id",
                    "book_count": {"$sum": 1},
                    "author_names": {"$addToSet": "$author"},
                }},
                {"$sort": {"book_count": -1, "_id": 1}},
                {"$limit": 100},
            ]))
            author_ids = [item["_id"] for item in grouped]
            users = {
                person["id"]: person
                for person in db.users.find(
                    {"id": {"$in": author_ids}},
                    {"id": 1, "display_name": 1, "avatar_url": 1, "bio": 1},
                )
            } if author_ids else {}
            authors = []
            for item in grouped:
                person = users.get(item["_id"])
                if not person:
                    continue
                authors.append({
                    "id": person["id"],
                    "display_name": person.get("display_name", ""),
                    "avatar_url": avatar_public_url(person["id"], person.get("avatar_url", "")),
                    "bio": person.get("bio", ""),
                    "book_count": item["book_count"],
                    "author_names": sorted({
                        name.strip() for name in item.get("author_names", [])
                        if isinstance(name, str) and name.strip()
                    }),
                })
            if (query.get("daily") or ["0"])[0] == "1":
                # Keep the same eight featured authors for every visitor during a UTC day.
                # Randomize only within the most prolific 40 authors so the section stays relevant.
                day_key = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
                candidates = authors[:40]
                candidates.sort(key=lambda author: hashlib.sha256(
                    f"{day_key}:{author['id']}".encode("utf-8")
                ).hexdigest())
                authors = [
                    {**author, "daily_rank": rank}
                    for rank, author in enumerate(candidates[:8])
                ]
            return {"authors": authors}, HTTPStatus.OK, []

        if method == "GET" and path == "/api/me":
            user = self.current_user_mongo(db)
            return {"user": public_user(user) if user else None}, HTTPStatus.OK, []

        if method == "GET" and path == "/api/library":
            user = self.current_user_mongo(db, required=True)
            items = list(db.user_book_library.find({"user_id": user["id"]}).sort("updated_at", DESCENDING))
            return {"items": [{
                "book_id": item["book_id"],
                "status": item.get("status", "none"),
                "chapter": item.get("chapter", 0),
                "is_favorite": bool(item.get("is_favorite", False)),
                "updated_at": item.get("updated_at", ""),
            } for item in items]}, HTTPStatus.OK, []

        library_item_match = re.fullmatch(r"/api/library/(\d+)", path)
        if library_item_match and method in ("PUT", "DELETE"):
            user = self.current_user_mongo(db, required=True)
            book_id = int(library_item_match.group(1))
            book = db.books.find_one({"id": book_id, "status": "published"}, {"id": 1})
            if book is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Книга не найдена в каталоге.")
            selector = {"user_id": user["id"], "book_id": book_id}
            if method == "DELETE":
                db.user_book_library.delete_one(selector)
                return {"ok": True}, HTTPStatus.OK, []
            data = self.read_json()
            status = data.get("status", "none")
            chapter = data.get("chapter", 0)
            favorite = data.get("is_favorite", False)
            if status not in ("reading", "completed", "none"):
                raise APIError(HTTPStatus.BAD_REQUEST, "Некорректный статус чтения.")
            if isinstance(chapter, bool) or not isinstance(chapter, int) or not 0 <= chapter <= 10000:
                raise APIError(HTTPStatus.BAD_REQUEST, "Некорректный номер главы.")
            if not isinstance(favorite, bool):
                raise APIError(HTTPStatus.BAD_REQUEST, "Признак избранного должен быть логическим.")
            if status == "none" and not favorite:
                db.user_book_library.delete_one(selector)
                return {"ok": True, "deleted": True}, HTTPStatus.OK, []
            item = {
                **selector,
                "status": status,
                "chapter": chapter,
                "is_favorite": favorite,
                "updated_at": utc_timestamp(),
            }
            db.user_book_library.update_one(selector, {"$set": item}, upsert=True)
            return {"item": {
                "book_id": book_id,
                "status": status,
                "chapter": chapter,
                "is_favorite": favorite,
                "updated_at": item["updated_at"],
            }}, HTTPStatus.OK, []

        if method == "GET" and path == "/api/users":
            viewer = self.current_user_mongo(db)
            try:
                limit = min(50, max(1, int((query.get("limit") or ["24"])[0])))
                offset = max(0, int((query.get("offset") or ["0"])[0]))
            except (TypeError, ValueError):
                raise APIError(HTTPStatus.BAD_REQUEST, "Некорректные параметры списка.")
            search = (query.get("q") or [""])[0].strip()[:80]
            selector = {}
            if search:
                pattern = re.escape(search)
                selector["$or"] = [
                    {"display_name": {"$regex": pattern, "$options": "i"}},
                    {"bio": {"$regex": pattern, "$options": "i"}},
                ]
            total = db.users.count_documents(selector)
            people = list(db.users.find(selector).sort("created_at", DESCENDING).skip(offset).limit(limit))
            people_ids = [person["id"] for person in people]
            followed_ids = set()
            if viewer and people_ids:
                followed_ids = {
                    edge["followed_id"] for edge in db.follows.find({
                        "follower_id": viewer["id"], "followed_id": {"$in": people_ids}
                    }, {"followed_id": 1})
                }
            followers_counts = {}
            following_counts = {}
            if people_ids:
                count_result = list(db.follows.aggregate([
                    {"$facet": {
                        "followers": [
                            {"$match": {"followed_id": {"$in": people_ids}}},
                            {"$group": {"_id": "$followed_id", "total": {"$sum": 1}}},
                        ],
                        "following": [
                            {"$match": {"follower_id": {"$in": people_ids}}},
                            {"$group": {"_id": "$follower_id", "total": {"$sum": 1}}},
                        ],
                    }},
                ]))
                if count_result:
                    followers_counts = {row["_id"]: row["total"] for row in count_result[0]["followers"]}
                    following_counts = {row["_id"]: row["total"] for row in count_result[0]["following"]}
            users = []
            for person in people:
                user_id = person["id"]
                users.append({
                    "id": user_id,
                    "display_name": person["display_name"],
                    "bio": person.get("bio", ""),
                    "avatar_url": avatar_public_url(person["id"], person.get("avatar_url", "")),
                    "followers_count": followers_counts.get(user_id, 0),
                    "following_count": following_counts.get(user_id, 0),
                    "is_following": user_id in followed_ids,
                    "is_self": bool(viewer and viewer["id"] == user_id),
                })
            return {"users": users, "total": total, "limit": limit, "offset": offset}, HTTPStatus.OK, []

        social_match = re.fullmatch(r"/api/users/(\d+)(?:/(followers|following|follow))?", path)
        if social_match:
            target_id = int(social_match.group(1))
            action = social_match.group(2)
            viewer = self.current_user_mongo(db, required=method in ("POST", "DELETE"))
            target = db.users.find_one({"id": target_id})
            if target is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Пользователь не найден.")
            if action == "follow" and method in ("POST", "DELETE"):
                if viewer["id"] == target_id:
                    raise APIError(HTTPStatus.BAD_REQUEST, "Нельзя подписаться на собственный профиль.")
                selector = {"follower_id": viewer["id"], "followed_id": target_id}
                if method == "POST":
                    now = utc_timestamp()
                    changed = db.follows.update_one(
                        selector,
                        {"$setOnInsert": {**selector, "created_at": now}},
                        upsert=True,
                    )
                    if changed.upserted_id is not None:
                        db.notifications.insert_one({
                            "id": next_mongo_id(db, "notifications"),
                            "recipient_id": target_id,
                            "actor_id": viewer["id"],
                            "type": "new_follower",
                            "target_id": viewer["id"],
                            "created_at": now,
                            "read_at": None,
                        })
                else:
                    db.follows.delete_one(selector)
                followers_count = db.follows.count_documents({"followed_id": target_id})
                return {"following": method == "POST", "followers_count": followers_count}, HTTPStatus.OK, []
            if method != "GET":
                raise APIError(HTTPStatus.METHOD_NOT_ALLOWED, "Метод не поддерживается.")
            if action in ("followers", "following"):
                try:
                    limit = min(50, max(1, int((query.get("limit") or ["20"])[0])))
                    offset = max(0, int((query.get("offset") or ["0"])[0]))
                except (TypeError, ValueError):
                    raise APIError(HTTPStatus.BAD_REQUEST, "Некорректные параметры списка.")
                field = "followed_id" if action == "followers" else "follower_id"
                other = "follower_id" if action == "followers" else "followed_id"
                selector = {field: target_id}
                total = db.follows.count_documents(selector)
                edges = list(db.follows.find(selector).sort("created_at", DESCENDING).skip(offset).limit(limit))
                ids = [edge[other] for edge in edges]
                people = list(db.users.find({"id": {"$in": ids}})) if ids else []
                by_id = {person["id"]: person for person in people}
                users = []
                for edge in edges:
                    person = by_id.get(edge[other])
                    if person:
                        users.append({
                            "id": person["id"],
                            "display_name": person["display_name"],
                            "bio": person.get("bio", ""),
                            "avatar_url": avatar_public_url(person["id"], person.get("avatar_url", "")),
                            "followed_at": edge.get("created_at", ""),
                        })
                return {"users": users, "total": total, "limit": limit, "offset": offset}, HTTPStatus.OK, []
            viewer_id = viewer["id"] if viewer else None
            followers_count = db.follows.count_documents({"followed_id": target_id})
            following_count = db.follows.count_documents({"follower_id": target_id})
            published_books = list(db.books.find(
                {"owner_id": target_id, "status": "published"},
                {"_id": 0, "id": 1, "title": 1, "author": 1, "genre": 1,
                 "description": 1, "age_rating": 1, "page_count": 1, "updated_at": 1},
            ).sort("updated_at", DESCENDING).limit(24))
            books_count = db.books.count_documents({"owner_id": target_id, "status": "published"})
            is_following = bool(viewer_id and db.follows.find_one({"follower_id": viewer_id, "followed_id": target_id}))
            return {"user": {
                "id": target_id,
                "display_name": target["display_name"],
                "bio": target.get("bio", ""),
                "avatar_url": avatar_public_url(target_id, target.get("avatar_url", "")),
                "created_at": target.get("created_at", ""),
                "followers_count": followers_count,
                "following_count": following_count,
                "books_count": books_count,
                "books": published_books,
                "is_following": is_following,
                "is_self": viewer_id == target_id,
            }}, HTTPStatus.OK, []

        if method == "GET" and path == "/api/feed":
            viewer = self.current_user_mongo(db, required=True)
            try:
                limit = min(50, max(1, int((query.get("limit") or ["20"])[0])))
                offset = max(0, int((query.get("offset") or ["0"])[0]))
            except (TypeError, ValueError):
                raise APIError(HTTPStatus.BAD_REQUEST, "Некорректные параметры ленты.")
            followed_ids = [
                edge["followed_id"]
                for edge in db.follows.find({"follower_id": viewer["id"]}, {"followed_id": 1})
            ]
            if not followed_ids:
                return {"items": [], "total": 0, "limit": limit, "offset": offset}, HTTPStatus.OK, []
            book_selector = {"owner_id": {"$in": followed_ids}, "status": "published"}
            photo_selector = {"user_id": {"$in": followed_ids}, "status": "published"}
            achievement_selector = {"user_id": {"$in": followed_ids}}
            follow_events_selector = {"recipient_id": {"$in": followed_ids}, "type": "new_follower"}
            fetch_count = min(5050, offset + limit)
            books = list(db.books.find(book_selector).sort([("created_at", DESCENDING), ("id", DESCENDING)]).limit(fetch_count))
            photos = list(db.photographer_photos.find(photo_selector, {"image_data": 0, "thumbnail_data": 0}).sort([("created_at", DESCENDING), ("id", DESCENDING)]).limit(fetch_count))
            achievements = list(db.user_achievements.find(achievement_selector).sort("unlocked_at", DESCENDING).limit(fetch_count))
            follow_events = list(db.notifications.find(follow_events_selector).sort("created_at", DESCENDING).limit(fetch_count))
            total = db.books.count_documents(book_selector) + db.photographer_photos.count_documents(photo_selector) + db.user_achievements.count_documents(achievement_selector) + db.notifications.count_documents(follow_events_selector)
            related_ids = list(set(followed_ids + [x.get("actor_id") for x in follow_events]))
            authors = {person["id"]: person for person in db.users.find({"id": {"$in": related_ids}})}
            achievement_catalog = {int(item["id"]): item for item in ACHIEVEMENT_CATALOG}
            items = []
            for book in books:
                author = authors.get(book["owner_id"])
                if not author:
                    continue
                items.append({
                    "type": "book_published",
                    "created_at": book.get("created_at", ""),
                    "book": {
                        "id": book["id"], "title": book["title"],
                        "author": book.get("author", author["display_name"]),
                        "description": book.get("description", ""),
                        "genre": book.get("genre", ""), "age_rating": book.get("age_rating", ""),
                    },
                    "user": {
                        "id": author["id"], "display_name": author["display_name"],
                        "avatar_url": avatar_public_url(author["id"], author.get("avatar_url", "")),
                    },
                })
            for photo in photos:
                author = authors.get(photo["user_id"])
                if not author:
                    continue
                photo_id = photo["id"]
                photo_version = photo.get("updated_at") or photo.get("created_at") or "1"
                items.append({
                    "type": "photo_published",
                    "created_at": photo.get("created_at", ""),
                    "photo": {
                        "id": photo_id, "title": photo.get("title", ""),
                        "description": photo.get("description", ""),
                        "category": photo.get("category", ""),
                        "image_url": f"/api/photographers/photos/{photo_id}/image?v={photo_version}",
                        "thumbnail_url": f"/api/photographers/photos/{photo_id}/image?size=thumb&v={photo_version}",
                    },
                    "user": {
                        "id": author["id"], "display_name": author["display_name"],
                        "avatar_url": avatar_public_url(author["id"], author.get("avatar_url", "")),
                    },
                })
            for achievement in achievements:
                author = authors.get(achievement["user_id"])
                definition = achievement_catalog.get(int(achievement.get("achievement_id", 0)))
                if author and definition:
                    items.append({
                        "type": "achievement_unlocked", "created_at": achievement.get("unlocked_at", ""),
                        "achievement": {"id": definition["id"], "title": definition.get("title", "Достижение"), "description": definition.get("description", ""), "points": definition.get("points", 0), "icon": definition.get("icon", "")},
                        "user": {"id": author["id"], "display_name": author["display_name"], "avatar_url": avatar_public_url(author["id"], author.get("avatar_url", ""))},
                    })
            for event in follow_events:
                actor = authors.get(event.get("actor_id")); target_user = authors.get(event.get("recipient_id"))
                if actor and target_user:
                    items.append({
                        "type": "user_followed", "created_at": event.get("created_at", ""),
                        "user": {"id": actor["id"], "display_name": actor["display_name"], "avatar_url": avatar_public_url(actor["id"], actor.get("avatar_url", ""))},
                        "target_user": {"id": target_user["id"], "display_name": target_user["display_name"]},
                    })
            items.sort(key=lambda item: (item.get("created_at", ""), int((item.get("book") or item.get("photo") or item.get("achievement") or {}).get("id", item.get("user", {}).get("id", 0)))), reverse=True)
            items = items[offset:offset + limit]
            return {"items": items, "total": total, "limit": limit, "offset": offset}, HTTPStatus.OK, []

        if method == "POST" and path == "/api/notifications/read":
            viewer = self.current_user_mongo(db, required=True)
            now = utc_timestamp()
            changed = db.notifications.update_many(
                {"recipient_id": viewer["id"], "read_at": None},
                {"$set": {"read_at": now}},
            )
            return {"ok": True, "marked_read": changed.modified_count}, HTTPStatus.OK, []

        if method == "GET" and path == "/api/notifications":
            viewer = self.current_user_mongo(db, required=True)
            try:
                limit = min(50, max(1, int((query.get("limit") or ["20"])[0])))
                offset = max(0, int((query.get("offset") or ["0"])[0]))
            except (TypeError, ValueError):
                raise APIError(HTTPStatus.BAD_REQUEST, "Некорректные параметры списка.")
            selector = {"recipient_id": viewer["id"]}
            total = db.notifications.count_documents(selector)
            unread = db.notifications.count_documents({**selector, "read_at": None})
            items = list(db.notifications.find(selector).sort("created_at", DESCENDING).skip(offset).limit(limit))
            actor_ids = list({item["actor_id"] for item in items})
            actors = {person["id"]: person for person in db.users.find({"id": {"$in": actor_ids}})} if actor_ids else {}
            notifications = []
            for item in items:
                actor = actors.get(item["actor_id"])
                if actor:
                    notifications.append({
                        "id": item["id"],
                        "type": item["type"],
                        "created_at": item["created_at"],
                        "read_at": item.get("read_at"),
                        "target_id": item.get("target_id"),
                        "actor": {
                            "id": actor["id"],
                            "display_name": actor["display_name"],
                            "avatar_url": avatar_public_url(actor["id"], actor.get("avatar_url", "")),
                        },
                    })
            return {"notifications": notifications, "total": total, "unread": unread, "limit": limit, "offset": offset}, HTTPStatus.OK, []

        if method == "GET" and path == "/api/reading/stats":
            user = self.current_user_mongo(db, required=True)
            items = list(db.user_book_library.find({"user_id": user["id"]}))
            return {
                "books_in_library": len(items),
                "completed_books": sum(1 for item in items if item.get("status") == "completed"),
                "reading_books": sum(1 for item in items if item.get("status") == "reading"),
                "favorite_books": sum(1 for item in items if item.get("is_favorite")),
                "chapters_read": sum(max(0, int(item.get("chapter", 0))) + 1 for item in items if item.get("status") in ("reading", "completed")),
            }, HTTPStatus.OK, []

        if method == "GET" and path == "/api/reading/recommendations":
            user = self.current_user_mongo(db, required=True)
            library = list(db.user_book_library.find({"user_id": user["id"]}))
            saved_ids = {int(item["book_id"]) for item in library}
            genre_weights, tag_weights = {}, {}
            for item in library:
                if item.get("status") not in ("reading", "completed") and not item.get("is_favorite"):
                    continue
                book = db.books.find_one({"id": int(item["book_id"])}, {"genre": 1, "tags": 1})
                if not book:
                    continue
                genre = book.get("genre", "")
                if genre:
                    genre_weights[genre] = genre_weights.get(genre, 0) + (2 if item.get("status") == "completed" else 1)
                tags = book.get("tags", [])
                for tag in tags if isinstance(tags, list) else []:
                    tag_weights[tag] = tag_weights.get(tag, 0) + 1
            candidates = list(db.books.find(
                {"status": "published", "id": {"$nin": list(saved_ids)}},
                {"id": 1, "title": 1, "author": 1, "genre": 1, "description": 1, "tags": 1, "rating": 1, "rating_count": 1, "page_count": 1},
            ).limit(300))
            ranked = []
            for book in candidates:
                score = genre_weights.get(book.get("genre", ""), 0) * 2
                tags = book.get("tags", []) if isinstance(book.get("tags"), list) else []
                score += sum(tag_weights.get(tag, 0) for tag in tags)
                score += min(float(book.get("rating", 0) or 0), 5) * 0.15
                ranked.append((score, book))
            ranked.sort(key=lambda pair: (pair[0], pair[1].get("rating", 0), pair[1].get("rating_count", 0)), reverse=True)
            return {"books": [{
                "id": book["id"], "title": book.get("title", ""), "author": book.get("author", ""),
                "genre": book.get("genre", ""), "description": book.get("description", ""),
                "rating": round(float(book.get("rating", 0) or 0), 1),
                "rating_count": int(book.get("rating_count", 0) or 0),
                "page_count": int(book.get("page_count", 0) or 0),
            } for score, book in ranked[:8] if score > 0]}, HTTPStatus.OK, []

        if method == "GET" and path == "/api/stats":
            return {"registered_accounts": db.users.count_documents({})}, HTTPStatus.OK, []

        if method == "GET" and path == "/api/books":
            try:
                page = max(1, int((query.get("page") or ["1"])[0]))
                limit = min(50, max(1, int((query.get("limit") or ["50"])[0])))
            except (TypeError, ValueError):
                return {"error": "Некорректные параметры пагинации"}, HTTPStatus.BAD_REQUEST, []
            skip = (page - 1) * limit
            search = (query.get("q") or [""])[0].strip()[:120]
            genre = (query.get("genre") or [""])[0].strip()[:60]
            genres = [value.strip()[:60] for value in (query.get("genres") or [""])[0].split(",") if value.strip()][:20]
            sort_by = (query.get("sort") or ["popular"])[0].strip()
            sort_fields = {
                "popular": [("rating", DESCENDING), ("rating_count", DESCENDING), ("updated_at", DESCENDING), ("id", DESCENDING)],
                "rating": [("rating", DESCENDING), ("rating_count", DESCENDING), ("id", DESCENDING)],
                "newest": [("created_at", DESCENDING), ("id", DESCENDING)],
                "title": [("title", ASCENDING), ("id", ASCENDING)],
            }
            sort_spec = sort_fields.get(sort_by, sort_fields["popular"])
            match = {"status": "published"}
            if genres:
                match["genre"] = {"$in": genres}
            elif genre and genre != "Все":
                match["genre"] = genre
            if search:
                pattern = re.escape(search)
                match["$or"] = [
                    {"title": {"$regex": pattern, "$options": "i"}},
                    {"author": {"$regex": pattern, "$options": "i"}},
                    {"description": {"$regex": pattern, "$options": "i"}},
                    {"tags": {"$regex": pattern, "$options": "i"}},
                ]
            total = db.books.count_documents(match)
            books = list(
                db.books.aggregate(
                    [
                        {"$match": match},
                        {
                            "$lookup": {
                                "from": "book_ratings",
                                "localField": "id",
                                "foreignField": "book_id",
                                "as": "_catalog_ratings",
                            }
                        },
                        {
                            "$set": {
                                "rating": {"$ifNull": [{"$avg": "$_catalog_ratings.rating"}, 0]},
                                "rating_count": {"$size": "$_catalog_ratings"},
                            }
                        },
                        {"$sort": dict(sort_spec)},
                        {"$skip": skip},
                        {"$limit": limit},
                        {
                            "$set": {
                                "chapter_count": {"$size": {"$ifNull": ["$chapters", []]}},
                            }
                        },
                    ]
                )
            )
            genre_counts = {
                item["_id"]: item["count"]
                for item in db.books.aggregate([
                    {"$match": {"status": "published"}},
                    {"$group": {"_id": "$genre", "count": {"$sum": 1}}},
                ])
                if item.get("_id")
            }
            # Ratings are already calculated in the catalog aggregation above.
            # Reuse those values instead of querying book_ratings a second time.
            rating_stats = {
                book["id"]: {
                    "rating": round(float(book.get("rating", 0) or 0), 1),
                    "rating_count": int(book.get("rating_count", 0) or 0),
                }
                for book in books
            }
            return {
                "books": [
                    mongo_book_record(
                        db, book, rating_stats=rating_stats.get(book["id"], {})
                    )
                    for book in books
                ],
                "page": page,
                "limit": limit,
                "total": total,
                "pages": max(1, (total + limit - 1) // limit),
                "genre_counts": genre_counts,
            }, HTTPStatus.OK, []

        book_match = re.fullmatch(r"/api/books/(\d+)", path)
        if method == "GET" and book_match:
            book = db.books.find_one(
                {"id": int(book_match.group(1)), "status": "published"}
            )
            if book is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Книга не найдена в каталоге.")
            user = self.current_user_mongo(db)
            return {
                "book": mongo_book_record(
                    db, book, include_chapters=True, user_id=user["id"] if user else None
                )
            }, HTTPStatus.OK, []

        bookmark_match = re.fullmatch(r"/api/books/(\d+)/bookmarks", path)
        if bookmark_match:
            user = self.current_user_mongo(db, required=True)
            book_id = int(bookmark_match.group(1))
            book = db.books.find_one({"id": book_id, "status": "published"}, {"chapters": 1})
            if book is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Книга не найдена в каталоге.")
            selector = {"user_id": user["id"], "book_id": book_id}
            if method == "GET":
                items = list(db.bookmarks.find(selector).sort("chapter", ASCENDING))
                return {"bookmarks": [{
                    "chapter": item["chapter"],
                    "note": item.get("note", ""),
                    "created_at": item.get("created_at", ""),
                    "updated_at": item.get("updated_at", ""),
                } for item in items]}, HTTPStatus.OK, []
            if method not in ("POST", "DELETE"):
                raise APIError(HTTPStatus.METHOD_NOT_ALLOWED, "Метод не поддерживается.")
            data = self.read_json()
            chapter = data.get("chapter")
            chapter_count = len(book.get("chapters", []))
            if isinstance(chapter, bool) or not isinstance(chapter, int) or not 0 <= chapter < chapter_count:
                raise APIError(HTTPStatus.BAD_REQUEST, "Выбрана некорректная глава.")
            bookmark_selector = {**selector, "chapter": chapter}
            if method == "DELETE":
                db.bookmarks.delete_one(bookmark_selector)
                return {"ok": True}, HTTPStatus.OK, []
            note = data.get("note", "")
            if not isinstance(note, str) or len(note) > 300:
                raise APIError(HTTPStatus.BAD_REQUEST, "Заметка должна быть не длиннее 300 символов.")
            now = utc_timestamp()
            db.bookmarks.update_one(
                bookmark_selector,
                {"$set": {"note": note.strip(), "updated_at": now},
                 "$setOnInsert": {**bookmark_selector, "created_at": now}},
                upsert=True,
            )
            return {"bookmark": {"chapter": chapter, "note": note.strip(), "created_at": now, "updated_at": now}}, HTTPStatus.OK, []

        review_match = re.fullmatch(r"/api/books/(\d+)/reviews", path)
        if review_match:
            book_id = int(review_match.group(1))
            book = db.books.find_one({"id": book_id, "status": "published"}, {"owner_id": 1})
            if book is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Книга не найдена в каталоге.")
            if method == "GET":
                viewer = self.current_user_mongo(db)
                reviews = list(db.book_reviews.find({"book_id": book_id}).sort("created_at", DESCENDING).limit(50))
                users = {user["id"]: user for user in db.users.find(
                    {"id": {"$in": [item["user_id"] for item in reviews]}},
                    {"id": 1, "display_name": 1, "avatar_url": 1},
                )}
                serialized = [{
                    "id": item.get("id", f"{book_id}:{item['user_id']}"), "content": item["content"],
                    "created_at": item.get("created_at", ""), "updated_at": item.get("updated_at", ""),
                    "author": {
                        "id": item["user_id"],
                        "display_name": users.get(item["user_id"], {}).get("display_name", "Читатель"),
                        "avatar_url": avatar_public_url(item["user_id"], users.get(item["user_id"], {}).get("avatar_url", "")),
                    },
                } for item in reviews]
                mine = next((item for item in serialized if viewer and item["author"]["id"] == viewer["id"]), None)
                return {"reviews": serialized, "total": db.book_reviews.count_documents({"book_id": book_id}), "my_review": mine}, HTTPStatus.OK, []
            if method == "POST":
                user = self.current_user_mongo(db, required=True)
                if book["owner_id"] == user["id"]:
                    raise APIError(HTTPStatus.FORBIDDEN, "Автор не может оставлять отзыв на собственную книгу.")
                content = self.read_json().get("content")
                if not isinstance(content, str) or not 5 <= len(content.strip()) <= 1500:
                    raise APIError(HTTPStatus.BAD_REQUEST, "Отзыв должен содержать от 5 до 1500 символов.")
                now = utc_timestamp()
                db.book_reviews.update_one(
                    {"book_id": book_id, "user_id": user["id"]},
                    {"$set": {"content": content.strip(), "updated_at": now},
                     "$setOnInsert": {"id": f"{book_id}:{user['id']}", "book_id": book_id, "user_id": user["id"], "created_at": now}},
                    upsert=True,
                )
                return {"ok": True, "content": content.strip()}, HTTPStatus.OK, []
            if method == "DELETE":
                user = self.current_user_mongo(db, required=True)
                result = db.book_reviews.delete_one({"book_id": book_id, "user_id": user["id"]})
                return {"ok": True, "deleted": bool(result.deleted_count)}, HTTPStatus.OK, []
            raise APIError(HTTPStatus.METHOD_NOT_ALLOWED, "Метод не поддерживается.")

        rating_match = re.fullmatch(r"/api/books/(\d+)/rating", path)
        if method == "POST" and rating_match:
            user = self.current_user_mongo(db, required=True)
            book_id = int(rating_match.group(1))
            book = db.books.find_one(
                {"id": book_id, "status": "published"}, {"owner_id": 1}
            )
            if book is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Книга не найдена в каталоге.")
            if book["owner_id"] == user["id"]:
                raise APIError(HTTPStatus.FORBIDDEN, "Нельзя оценивать собственную книгу.")
            rating = self.read_json().get("rating")
            if isinstance(rating, bool) or not isinstance(rating, int) or not 1 <= rating <= 5:
                raise APIError(HTTPStatus.BAD_REQUEST, "Оценка должна быть от 1 до 5.")
            db.book_ratings.update_one(
                {"book_id": book_id, "user_id": user["id"]},
                {
                    "$set": {"rating": rating, "created_at": utc_timestamp()},
                    "$setOnInsert": {"book_id": book_id, "user_id": user["id"]},
                },
                upsert=True,
            )
            rating_summary = next(
                db.book_ratings.aggregate(
                    [
                        {"$match": {"book_id": book_id}},
                        {
                            "$group": {
                                "_id": None,
                                "rating": {"$avg": "$rating"},
                                "rating_count": {"$sum": 1},
                            }
                        },
                    ]
                ),
                {"rating": rating, "rating_count": 1},
            )
            return {
                "rating": round(rating_summary["rating"], 1),
                "rating_count": rating_summary["rating_count"],
                "user_rating": rating,
            }, HTTPStatus.OK, []

        if method == "POST" and path == "/api/newsletter":
            email = self.valid_email(self.read_json().get("email"))
            db.newsletter_subscribers.insert_one(
                {"email": email, "created_at": utc_timestamp()}
            )
            return {"ok": True}, HTTPStatus.CREATED, []

        if method == "POST" and path == "/api/register":
            data = self.read_json()
            email = self.valid_email(data.get("email"))
            self.enforce_rate_limit("register-email:" + email, 3, 3600, "Для этого адреса уже запрашивали слишком много кодов. Попробуй позже.")
            display_name = self.valid_text(data.get("display_name"), "Имя", 1, 60)
            password = self.valid_password(data.get("password"))
            password_hash = password_digest(password)
            if db.users.find_one({"email": email}, {"_id": 1}):
                raise APIError(HTTPStatus.CONFLICT, "Не удалось завершить регистрацию. Проверь данные или попробуй войти.")
            if not email_verification_enabled():
                user = {
                    "id": next_mongo_id(db, "users"),
                    "email": email,
                    "display_name": display_name,
                    "password_hash": password_hash,
                    "created_at": utc_timestamp(),
                }
                db.users.insert_one(user)
                headers = self.create_mongo_session(db, user["id"])
                return {"user": public_user(user)}, HTTPStatus.CREATED, headers
            pending = db.pending_email_verifications.find_one({"email": email})
            if pending and int(time.time()) - pending.get("created_at", 0) < 60:
                raise APIError(HTTPStatus.TOO_MANY_REQUESTS, "Подожди минуту перед повторной отправкой кода.")
            code = f"{secrets.randbelow(1_000_000):06d}"
            code_hash = email_code_hash(email, code)
            db.pending_email_verifications.replace_one({"email": email}, {
                "email": email, "display_name": display_name, "password_hash": password_hash,
                "code_hash": code_hash, "expires_at": int(time.time()) + EMAIL_CODE_TTL,
                "attempts": 0, "created_at": int(time.time()),
            }, upsert=True)
            try:
                send_verification_email(email, display_name, code)
            except Exception:
                db.pending_email_verifications.delete_one({"email": email, "code_hash": code_hash})
                raise
            return {"verification_required": True, "email": email}, HTTPStatus.ACCEPTED, []

        if method == "POST" and path == "/api/verify-email":
            data = self.read_json()
            email = self.valid_email(data.get("email"))
            code = data.get("code")
            if not isinstance(code, str) or not re.fullmatch(r"\d{6}", code):
                raise APIError(HTTPStatus.BAD_REQUEST, "Введи шестизначный код из письма.")
            pending = db.pending_email_verifications.find_one({"email": email})
            if not pending or pending["expires_at"] < int(time.time()):
                db.pending_email_verifications.delete_one({"email": email})
                raise APIError(HTTPStatus.GONE, "Код истёк. Начни регистрацию заново.")
            if pending.get("attempts", 0) >= EMAIL_CODE_MAX_ATTEMPTS:
                db.pending_email_verifications.delete_one({"email": email})
                raise APIError(HTTPStatus.TOO_MANY_REQUESTS, "Слишком много попыток. Начни регистрацию заново.")
            if not hmac.compare_digest(pending["code_hash"], email_code_hash(email, code)):
                changed = db.pending_email_verifications.update_one(
                    {"email": email, "expires_at": {"$gt": int(time.time())}, "attempts": {"$lt": EMAIL_CODE_MAX_ATTEMPTS}},
                    {"$inc": {"attempts": 1}},
                )
                if changed.matched_count == 0:
                    raise APIError(HTTPStatus.TOO_MANY_REQUESTS, "Слишком много попыток. Начни регистрацию заново.")
                raise APIError(HTTPStatus.UNAUTHORIZED, "Неверный код подтверждения.")
            claimed = db.pending_email_verifications.find_one_and_delete({
                "email": email, "code_hash": pending["code_hash"],
                "expires_at": {"$gt": int(time.time())}, "attempts": {"$lt": EMAIL_CODE_MAX_ATTEMPTS},
            })
            if not claimed:
                raise APIError(HTTPStatus.GONE, "Код уже использован или истёк. Начни регистрацию заново.")
            user = {"id": next_mongo_id(db, "users"), "email": email, "display_name": claimed["display_name"],
                    "password_hash": claimed["password_hash"], "created_at": utc_timestamp()}
            db.users.insert_one(user)
            headers = self.create_mongo_session(db, user["id"])
            return {"user": public_user(user)}, HTTPStatus.CREATED, headers

        if method == "POST" and path == "/api/login":
            data = self.read_json()
            email = self.valid_email(data.get("email"))
            self.enforce_rate_limit(
                "login-email:" + email,
                10,
                900,
                "Слишком много попыток входа для этого email. Подожди 15 минут.",
                client_scoped=False,
            )
            password = data.get("password")
            if not isinstance(password, str) or not 1 <= len(password) <= 256:
                raise APIError(HTTPStatus.BAD_REQUEST, "Проверь email и пароль.")
            user = db.users.find_one({"email": email})
            password_ok = verify_password(password, user["password_hash"]) if user else False
            if user is None:
                hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), b"biblio-login-dummy-salt", PASSWORD_ITERATIONS)
            if not password_ok:
                raise APIError(HTTPStatus.UNAUTHORIZED, "Неверный email или пароль.")
            headers = self.create_mongo_session(db, user["id"])
            return {"user": public_user(user)}, HTTPStatus.OK, headers

        if method == "POST" and path == "/api/logout":
            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get("Cookie", ""))
            except CookieError:
                cookie = SimpleCookie()
            morsel = cookie.get(SESSION_COOKIE)
            if morsel:
                token_hash = hashlib.sha256(morsel.value.encode("utf-8")).hexdigest()
                db.sessions.delete_one({"token_hash": token_hash})
            return {"ok": True}, HTTPStatus.OK, self.cookie_headers("", 0)

        if method == "GET" and path == "/api/my/books":
            user = self.current_user_mongo(db, required=True)
            books = db.books.find({"owner_id": user["id"]}).sort(
                [("updated_at", DESCENDING), ("id", DESCENDING)]
            )
            return {
                "books": [
                    mongo_book_record(db, book, include_chapters=True) for book in books
                ]
            }, HTTPStatus.OK, []

        if method == "POST" and path == "/api/books":
            user = self.current_user_mongo(db, required=True)
            book = self.valid_book(self.read_json())
            book_id = next_mongo_id(db, "books")
            document = self.mongo_book_document(user["id"], book, book_id)
            db.books.insert_one(document)
            return {
                "book": mongo_book_record(db, document, include_chapters=True)
            }, HTTPStatus.CREATED, []

        if book_match and method in ("PUT", "DELETE"):
            user = self.current_user_mongo(db, required=True)
            book_id = int(book_match.group(1))
            selector = {"id": book_id, "owner_id": user["id"]}
            existing = db.books.find_one(selector)
            if existing is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Книга не найдена.")
            if method == "DELETE":
                db.books.delete_one(selector)
                db.book_ratings.delete_many({"book_id": book_id})
                db.user_book_library.delete_many({"book_id": book_id})
                db.bookmarks.delete_many({"book_id": book_id})
                db.book_reviews.delete_many({"book_id": book_id})
                return {"ok": True}, HTTPStatus.OK, []
            book = self.valid_book(self.read_json())
            document = self.mongo_book_document(user["id"], book)
            document["created_at"] = existing["created_at"]
            db.books.update_one(selector, {"$set": document})
            updated = db.books.find_one(selector)
            return {
                "book": mongo_book_record(db, updated, include_chapters=True)
            }, HTTPStatus.OK, []

        if method == "POST" and path == "/api/account/email-change":
            user = self.current_user_mongo(db, required=True)
            data = self.read_json()
            new_email = self.valid_email(data.get("email"))
            current_password = data.get("current_password")
            if not isinstance(current_password, str) or not verify_password(current_password, user["password_hash"]):
                raise APIError(HTTPStatus.UNAUTHORIZED, "Текущий пароль введён неверно.")
            if new_email == user["email"].lower():
                return {"ok": True, "unchanged": True}, HTTPStatus.OK, []
            if not email_verification_enabled():
                raise APIError(HTTPStatus.SERVICE_UNAVAILABLE, "Для смены email сначала включи подтверждение почты.")
            self.enforce_rate_limit("email-change:" + new_email, 3, 3600, "Для этого адреса уже запрашивали слишком много кодов. Попробуй позже.")
            if db.users.find_one({"email": new_email}, {"_id": 1}):
                raise APIError(HTTPStatus.CONFLICT, "Не удалось изменить адрес. Проверь его и попробуй снова.")
            pending = db.pending_email_changes.find_one({"user_id": user["id"]})
            if pending and int(time.time()) - pending.get("created_at", 0) < 60:
                raise APIError(HTTPStatus.TOO_MANY_REQUESTS, "Подожди минуту перед повторной отправкой кода.")
            code = f"{secrets.randbelow(1_000_000):06d}"
            code_hash = email_code_hash(new_email, code)
            db.pending_email_changes.replace_one({"user_id": user["id"]}, {
                "user_id": user["id"], "email": new_email, "code_hash": code_hash,
                "expires_at": int(time.time()) + EMAIL_CODE_TTL, "attempts": 0, "created_at": int(time.time()),
            }, upsert=True)
            try:
                send_verification_email(new_email, user.get("display_name", ""), code)
            except Exception:
                db.pending_email_changes.delete_one({"user_id": user["id"], "code_hash": code_hash})
                raise
            return {"verification_required": True, "email": new_email}, HTTPStatus.ACCEPTED, []

        if method == "POST" and path == "/api/account/email-change/verify":
            user = self.current_user_mongo(db, required=True)
            data = self.read_json()
            code = data.get("code")
            if not isinstance(code, str) or not re.fullmatch(r"\d{6}", code):
                raise APIError(HTTPStatus.BAD_REQUEST, "Введи шестизначный код из письма.")
            pending = db.pending_email_changes.find_one({"user_id": user["id"]})
            now = int(time.time())
            if not pending or pending.get("expires_at", 0) < now:
                db.pending_email_changes.delete_one({"user_id": user["id"]})
                raise APIError(HTTPStatus.GONE, "Код истёк. Запроси смену email заново.")
            if not hmac.compare_digest(pending["code_hash"], email_code_hash(pending["email"], code)):
                changed = db.pending_email_changes.update_one(
                    {"user_id": user["id"], "expires_at": {"$gt": now}, "attempts": {"$lt": EMAIL_CODE_MAX_ATTEMPTS}},
                    {"$inc": {"attempts": 1}},
                )
                if changed.matched_count == 0:
                    raise APIError(HTTPStatus.TOO_MANY_REQUESTS, "Слишком много попыток. Запроси смену email заново.")
                raise APIError(HTTPStatus.UNAUTHORIZED, "Неверный код подтверждения.")
            claimed = db.pending_email_changes.find_one_and_delete({
                "user_id": user["id"], "code_hash": pending["code_hash"],
                "expires_at": {"$gt": now}, "attempts": {"$lt": EMAIL_CODE_MAX_ATTEMPTS},
            })
            if not claimed:
                raise APIError(HTTPStatus.GONE, "Код уже использован или истёк. Запроси смену email заново.")
            if db.users.find_one({"email": claimed["email"], "id": {"$ne": user["id"]}}, {"_id": 1}):
                raise APIError(HTTPStatus.CONFLICT, "Этот адрес уже занят.")
            db.users.update_one({"id": user["id"]}, {"$set": {"email": claimed["email"]}})
            db.sessions.delete_many({"user_id": user["id"]})
            headers = self.create_mongo_session(db, user["id"])
            updated = db.users.find_one({"id": user["id"]})
            return {"user": public_user(updated)}, HTTPStatus.OK, headers

        if method == "PATCH" and path == "/api/account":
            user = self.current_user_mongo(db, required=True)
            data = self.read_json()
            display_name = self.valid_text(data.get("display_name"), "Имя", 1, 60)
            email = self.valid_email(data.get("email"))
            bio = self.valid_text(data.get("bio", ""), "О себе", 0, 300)
            stored_avatar = user.get("avatar_url", "")
            submitted_avatar = data.get("avatar_url", avatar_public_url(user["id"], stored_avatar))
            avatar_url = stored_avatar if submitted_avatar == avatar_public_url(user["id"], stored_avatar) else submitted_avatar
            if not isinstance(avatar_url, str) or len(avatar_url) > 800000:
                raise APIError(HTTPStatus.BAD_REQUEST, "Изображение слишком большое. Максимум 550 КБ.")
            if avatar_url and not re.fullmatch(r"data:image/(?:png|jpeg|webp);base64,[A-Za-z0-9+/]+={0,2}", avatar_url):
                raise APIError(HTTPStatus.BAD_REQUEST, "Поддерживаются только PNG, JPG и WebP.")
            current_password = data.get("current_password", "")
            email_changed = email != user["email"].lower()
            if email_changed:
                raise APIError(HTTPStatus.CONFLICT, "Для смены адреса запроси код подтверждения через отдельную форму смены email.")
            db.users.update_one(
                {"id": user["id"]},
                {"$set": {"display_name": display_name, "email": email, "bio": bio, "avatar_url": avatar_url}},
            )
            updated = db.users.find_one({"id": user["id"]})
            return {"user": public_user(updated)}, HTTPStatus.OK, []

        if method == "DELETE" and path == "/api/account":
            user = self.current_user_mongo(db, required=True)
            data = self.read_json()
            current_password = data.get("current_password")
            if not isinstance(current_password, str) or not verify_password(current_password, user["password_hash"]):
                raise APIError(HTTPStatus.UNAUTHORIZED, "Текущий пароль введён неверно.")
            user_id = user["id"]
            email = user.get("email", "")
            owned_book_ids = [book["id"] for book in db.books.find({"owner_id": user_id}, {"id": 1})]
            owned_game_ids = [game["id"] for game in db.games.find({"owner_id": user_id}, {"id": 1})]
            owned_photo_ids = [photo["id"] for photo in db.photographer_photos.find({"user_id": user_id}, {"id": 1})]
            if owned_book_ids:
                book_selector = {"book_id": {"$in": owned_book_ids}}
                for collection in ("book_ratings", "bookmarks", "book_reviews", "user_book_library"):
                    db[collection].delete_many(book_selector)
            db.book_ratings.delete_many({"user_id": user_id})
            db.books.delete_many({"owner_id": user_id})
            db.follows.delete_many({"$or": [{"follower_id": user_id}, {"followed_id": user_id}]})
            db.notifications.delete_many({"$or": [{"recipient_id": user_id}, {"actor_id": user_id}]})
            db.user_book_library.delete_many({"user_id": user_id})
            db.bookmarks.delete_many({"user_id": user_id})
            db.book_reviews.delete_many({"user_id": user_id})
            game_selector = {"$or": [{"user_id": user_id}, {"host_user_id": user_id}, {"game_id": {"$in": owned_game_ids}}]}
            db.game_participants.delete_many(game_selector)
            for collection in ("game_characters", "game_sessions", "xp_history"):
                db[collection].delete_many(game_selector)
            db.games.delete_many({"owner_id": user_id})
            db.game_catalog_ratings.delete_many({"user_id": user_id})
            db.chess_rooms.delete_many({"$or": [{"white_id": user_id}, {"black_id": user_id}]})
            db.bunker_rooms.delete_many({"host_id": user_id})
            db.bunker_rooms.update_many(
                {"members.user_id": user_id},
                {"$pull": {
                    "members": {"user_id": user_id}, "players": {"user_id": user_id},
                    "revealed_cards": {"user_id": user_id}, "survivors": {"user_id": user_id},
                    "chat": {"user_id": user_id}, "voting.tied_targets": user_id,
                }, "$unset": {
                    f"private_cards.{user_id}": "", f"voting.votes.{user_id}": "",
                }},
            )
            photo_selector = {"photo_id": {"$in": owned_photo_ids}}
            for collection in ("photographer_likes", "photographer_favorites", "photographer_comments"):
                db[collection].delete_many({"$or": [{"user_id": user_id}, photo_selector]})
            db.photographer_photos.delete_many({"user_id": user_id})
            db.photographer_profiles.delete_many({"user_id": user_id})
            db.photographer_albums.delete_many({"user_id": user_id})
            db.photographer_follows.delete_many({"$or": [{"user_id": user_id}, {"target_user_id": user_id}]})
            db.moderation_reports.update_many({"reporter_id": user_id}, {"$set": {"reporter_id": None}})
            db.pending_email_verifications.delete_many({"email": email})
            db.pending_email_changes.delete_many({"user_id": user_id})
            db.newsletter_subscribers.delete_many({"email": email})
            db.sessions.delete_many({"user_id": user_id})
            db.users.delete_one({"id": user_id})
            expired_cookie = self.cookie_headers("", 0)
            return {"ok": True}, HTTPStatus.OK, expired_cookie

        if method == "POST" and path == "/api/account/password":
            user = self.current_user_mongo(db, required=True)
            data = self.read_json()
            current = data.get("current_password")
            new_password = self.valid_password(data.get("new_password"))
            if not isinstance(current, str) or not verify_password(
                current, user["password_hash"]
            ):
                raise APIError(HTTPStatus.UNAUTHORIZED, "Текущий пароль введён неверно.")
            db.users.update_one(
                {"id": user["id"]},
                {"$set": {"password_hash": password_digest(new_password)}},
            )
            db.sessions.delete_many({"user_id": user["id"]})
            headers = self.create_mongo_session(db, user["id"])
            return {"ok": True}, HTTPStatus.OK, headers

        catalog_match = re.fullmatch(
            r"/api/catalog/games(?:/([a-z0-9-]+))?(?:/(rating|presence))?", path
        )
        if catalog_match and method == "GET" and not catalog_match.group(1) and catalog_match.group(2) is None:
            user = self.current_user_mongo(db)
            now = int(time.time())
            db.game_catalog_presence.delete_many({"expires_at": {"$lte": now}})
            games = list(db.game_catalog.find().sort("title", ASCENDING))
            games.sort(key=lambda game: (game["slug"] != "dnd", game["title"].casefold()))
            game_ids = [game["slug"] for game in games]
            rating_stats = {}
            if game_ids:
                rating_stats = {
                    item["_id"]: item
                    for item in db.game_catalog_ratings.aggregate(
                        [
                            {"$match": {"game_slug": {"$in": game_ids}}},
                            {
                                "$group": {
                                    "_id": "$game_slug",
                                    "rating": {"$avg": "$rating"},
                                    "rating_count": {"$sum": 1},
                                }
                            },
                        ]
                    )
                }
            presence_stats = {
                item["_id"]: item["count"]
                for item in db.game_catalog_presence.aggregate(
                    [
                        {"$match": {"game_slug": {"$in": game_ids}, "expires_at": {"$gt": now}}},
                        {"$group": {"_id": "$game_slug", "count": {"$sum": 1}}},
                    ]
                )
            } if game_ids else {}
            return {
                "games": [
                    game_catalog_record(
                        game,
                        rating=rating_stats.get(game["slug"], {}).get("rating", 0),
                        rating_count=rating_stats.get(game["slug"], {}).get("rating_count", 0),
                        active_viewers=presence_stats.get(game["slug"], 0),
                        user_rating=(
                            (db.game_catalog_ratings.find_one(
                                {"game_slug": game["slug"], "user_id": user["id"]},
                                {"rating": 1},
                            ) or {}).get("rating", 0)
                            if user else 0
                        ),
                    )
                    for game in games
                ]
            }, HTTPStatus.OK, []

        if catalog_match and method == "GET" and catalog_match.group(1) and catalog_match.group(2) is None:
            slug = catalog_match.group(1)
            game = db.game_catalog.find_one({"slug": slug})
            if game is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Игра не найдена в каталоге.")
            user = self.current_user_mongo(db)
            now = int(time.time())
            db.game_catalog_presence.delete_many({"expires_at": {"$lte": now}})
            rating_stats = next(
                db.game_catalog_ratings.aggregate(
                    [
                        {"$match": {"game_slug": slug}},
                        {
                            "$group": {
                                "_id": None,
                                "rating": {"$avg": "$rating"},
                                "rating_count": {"$sum": 1},
                            }
                        },
                    ]
                ),
                {},
            )
            own_rating = db.game_catalog_ratings.find_one(
                {"game_slug": slug, "user_id": user["id"]}, {"rating": 1}
            ) if user else None
            rooms = []
            for room in db.games.find(
                {"catalog_game_slug": slug, "access": "public"}
            ).sort([("updated_at", DESCENDING), ("id", DESCENDING)]):
                rooms.append(game_record_row({
                    **room,
                    "member_count": db.game_participants.count_documents({"game_id": room["id"]}),
                    "hero_count": db.game_characters.count_documents({"game_id": room["id"]}),
                    "is_member": bool(user and db.game_participants.find_one(
                        {"game_id": room["id"], "user_id": user["id"]}
                    )),
                    "is_owner": bool(user and room["owner_id"] == user["id"]),
                }, user_id=user["id"] if user else None))
            private_rooms = []
            if user:
                for room in db.games.find({
                    "catalog_game_slug": slug,
                    "access": {"$in": ["private", "invite_only"]},
                    "owner_id": user["id"],
                }).sort([("updated_at", DESCENDING), ("id", DESCENDING)]):
                    private_rooms.append(game_record_row({
                        **room,
                        "member_count": db.game_participants.count_documents({"game_id": room["id"]}),
                        "hero_count": db.game_characters.count_documents({"game_id": room["id"]}),
                        "is_member": True,
                        "is_owner": True,
                    }, user_id=user["id"]))
            return {
                "game": game_catalog_record(
                    game,
                    rating=rating_stats.get("rating", 0),
                    rating_count=rating_stats.get("rating_count", 0),
                    active_viewers=db.game_catalog_presence.count_documents(
                        {"game_slug": slug, "expires_at": {"$gt": now}}
                    ),
                    user_rating=(own_rating or {}).get("rating", 0),
                ),
                "rooms": rooms,
                "private_rooms": private_rooms,
            }, HTTPStatus.OK, []

        if catalog_match and method == "POST" and catalog_match.group(1):
            slug, action = catalog_match.groups()
            game = db.game_catalog.find_one({"slug": slug})
            if game is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Игра не найдена в каталоге.")
            data = self.read_json()
            if action == "rating":
                user = self.current_user_mongo(db, required=True)
                rating = data.get("rating")
                if isinstance(rating, bool) or not isinstance(rating, int) or not 1 <= rating <= 5:
                    raise APIError(HTTPStatus.BAD_REQUEST, "Оценка должна быть от 1 до 5.")
                db.game_catalog_ratings.update_one(
                    {"game_slug": slug, "user_id": user["id"]},
                    {
                        "$set": {"rating": rating, "created_at": utc_timestamp()},
                        "$setOnInsert": {"game_slug": slug, "user_id": user["id"]},
                    },
                    upsert=True,
                )
                summary = next(
                    db.game_catalog_ratings.aggregate(
                        [
                            {"$match": {"game_slug": slug}},
                            {
                                "$group": {
                                    "_id": None,
                                    "rating": {"$avg": "$rating"},
                                    "rating_count": {"$sum": 1},
                                }
                            },
                        ]
                    ),
                    {},
                )
                return {
                    "rating": round(summary.get("rating", 0), 1),
                    "rating_count": summary.get("rating_count", 0),
                    "user_rating": rating,
                }, HTTPStatus.OK, []
            if action == "presence":
                viewer_token = data.get("viewer_token")
                if not isinstance(viewer_token, str) or not re.fullmatch(
                    r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}",
                    viewer_token,
                    re.IGNORECASE,
                ):
                    raise APIError(HTTPStatus.BAD_REQUEST, "Не удалось подтвердить присутствие.")
                now = int(time.time())
                db.game_catalog_presence.delete_many({"expires_at": {"$lte": now}})
                db.game_catalog_presence.update_one(
                    {"game_slug": slug, "viewer_token": viewer_token},
                    {
                        "$set": {"expires_at": now + GAME_CATALOG_PRESENCE_SECONDS},
                        "$setOnInsert": {"game_slug": slug, "viewer_token": viewer_token},
                    },
                    upsert=True,
                )
                return {
                    "active_viewers": db.game_catalog_presence.count_documents(
                        {"game_slug": slug, "expires_at": {"$gt": now}}
                    )
                }, HTTPStatus.OK, []

        if method == "POST" and path == "/api/games/enter":
            user = self.current_user_mongo(db, required=True)
            payload = self.read_json()
            code = str(payload.get("code") or "").strip().upper()
            owner_name = self.valid_text(payload.get("owner_name"), "Ник владельца", 1, 60)
            owner_name_key = normalize_game_owner_name(owner_name)
            matches = []
            candidates = db.games.find({
                "access": {"$in": ["private", "invite_only"]},
                "join_code": code,
            })
            for candidate in candidates:
                owner = db.users.find_one({"id": candidate["owner_id"]}, {"display_name": 1})
                if owner and normalize_game_owner_name(owner.get("display_name")) == owner_name_key:
                    matches.append(candidate)
            if len(matches) != 1:
                raise APIError(HTTPStatus.NOT_FOUND, "Комната с таким кодом и ником владельца не найдена.")
            game = matches[0]
            if not db.game_participants.find_one({"game_id": game["id"], "user_id": user["id"]}):
                db.game_participants.insert_one({
                    "id": next_mongo_id(db, "game_participants"),
                    "game_id": game["id"],
                    "user_id": user["id"],
                    "role": "player",
                    "status": "active",
                    "joined_at": utc_timestamp(),
                })
            return {
                "game_id": game["id"],
                "catalog_game_slug": game.get("catalog_game_slug", ""),
            }, HTTPStatus.OK, []

        if method == "GET" and path == "/api/games":
            user = self.current_user_mongo(db)
            result = []
            for game in db.games.find({"access": "public"}).sort([("updated_at", DESCENDING), ("id", DESCENDING)]):
                member_count = db.game_participants.count_documents({"game_id": game["id"]})
                hero_count = db.game_characters.count_documents({"game_id": game["id"]})
                is_owner = user is not None and game["owner_id"] == user["id"]
                is_member = user is not None and bool(db.game_participants.find_one({"game_id": game["id"], "user_id": user["id"]}))
                result.append(game_record_row({
                    "id": game["id"],
                    "owner_id": game["owner_id"],
                    "name": game.get("name") or game.get("title") or game.get("room_name") or "Новая комната",
                    "title": game.get("title") or game.get("name") or game.get("room_name") or "Новая комната",
                    "room_name": game.get("room_name") or game.get("name") or game.get("title") or "Новая комната",
                    "description": game.get("description", ""),
                    "access": game.get("access", "public"),
                    "join_code": game.get("join_code", ""),
                    "combat": game.get("combat_state") or None,
                    "created_at": game.get("created_at", utc_timestamp()),
                    "updated_at": game.get("updated_at", utc_timestamp()),
                    "member_count": member_count,
                    "hero_count": hero_count,
                    "is_member": is_member,
                    "is_owner": is_owner,
                }, user_id=user["id"] if user else None))
            return {"games": result}, HTTPStatus.OK, []

        game_match = re.fullmatch(r"/api/games/(\d+)", path)
        if method == "DELETE" and game_match:
            user = self.current_user_mongo(db, required=True)
            game_id = int(game_match.group(1))
            game = db.games.find_one({"id": game_id})
            if game is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Комната не найдена.")
            if game["owner_id"] != user["id"]:
                raise APIError(HTTPStatus.FORBIDDEN, "Удалить комнату может только её создатель.")
            for collection in ("game_participants", "game_characters", "game_sessions", "xp_history"):
                db[collection].delete_many({"game_id": game_id})
            db.games.delete_one({"id": game_id})
            return {"ok": True}, HTTPStatus.OK, []

        if method == "GET" and game_match:
            game_id = int(game_match.group(1))
            game = db.games.find_one({"id": game_id})
            if game is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Комната не найдена.")
            user = self.current_user_mongo(db)
            is_owner = user is not None and game["owner_id"] == user["id"]
            is_member = user is not None and bool(
                db.game_participants.find_one({"game_id": game_id, "user_id": user["id"]})
            )
            if game["access"] != "public" and (user is None or not is_owner and not is_member):
                raise APIError(HTTPStatus.FORBIDDEN, "У тебя нет доступа к этой комнате.")
            members = list(db.game_participants.find({"game_id": game_id}).sort([("joined_at", DESCENDING), ("id", DESCENDING)]))
            characters = list(db.game_characters.find({"game_id": game_id}).sort([("level", DESCENDING), ("xp", DESCENDING), ("name", ASCENDING)]))
            sessions = list(db.game_sessions.find({"game_id": game_id}).sort([("created_at", DESCENDING), ("id", DESCENDING)]))
            return {
                "game": game_record_row({
                    "id": game["id"],
                    "owner_id": game["owner_id"],
                    "name": game.get("name") or game.get("title") or game.get("room_name") or "Новая комната",
                    "title": game.get("title") or game.get("name") or game.get("room_name") or "Новая комната",
                    "room_name": game.get("room_name") or game.get("name") or game.get("title") or "Новая комната",
                    "catalog_game_slug": game.get("catalog_game_slug", ""),
                    "game_mode": game.get("game_mode", "gm"),
                    "scenario_id": game.get("scenario_id", "ashfall"),
                    "story_state": game.get("story_state") or {},
                    "combat": game.get("combat_state") or None,
                    "description": game.get("description", ""),
                    "access": game.get("access", "public"),
                    "join_code": game.get("join_code", ""),
                    "created_at": game.get("created_at", utc_timestamp()),
                    "updated_at": game.get("updated_at", utc_timestamp()),
                    "member_count": len(members),
                    "hero_count": len(characters),
                    "is_member": is_member,
                    "is_owner": is_owner,
                    "participants": [{
                        "id": member.get("id"),
                        "game_id": member.get("game_id"),
                        "user_id": member.get("user_id"),
                        "role": member.get("role", "player"),
                        "status": member.get("status", "active"),
                        "joined_at": member.get("joined_at"),
                    } for member in members],
                    "heroes": [game_character_record(character) for character in characters],
                    "sessions": [{
                        "id": session["id"],
                        "game_id": session["game_id"],
                        "user_id": session.get("user_id"),
                        "title": session.get("title", ""),
                        "xp_awarded": session.get("xp_awarded", 0),
                        "notes": session.get("notes", ""),
                        "created_at": session.get("created_at"),
                    } for session in sessions],
                }, user_id=user["id"] if user else None),
                "members": [{
                    "id": member.get("id"),
                    "game_id": member.get("game_id"),
                    "user_id": member.get("user_id"),
                    "role": member.get("role", "player"),
                    "status": member.get("status", "active"),
                    "joined_at": member.get("joined_at"),
                } for member in members],
                "heroes": [game_character_record(character) for character in characters],
                "sessions": [{
                    "id": session["id"],
                    "game_id": session["game_id"],
                    "user_id": session.get("user_id"),
                    "title": session.get("title", ""),
                    "xp_awarded": session.get("xp_awarded", 0),
                    "notes": session.get("notes", ""),
                    "created_at": session.get("created_at"),
                } for session in sessions],
            }, HTTPStatus.OK, []

        if method == "GET" and path == "/api/my/games":
            user = self.current_user_mongo(db, required=True)
            member_game_ids = [entry["game_id"] for entry in db.game_participants.find({"user_id": user["id"]}, {"game_id": 1})]
            games = list(db.games.find({"$or": [{"owner_id": user["id"]}, {"id": {"$in": member_game_ids}}]}).sort([("updated_at", DESCENDING), ("id", DESCENDING)]))
            return {"games": [
                game_record_row({
                    "id": game["id"],
                    "owner_id": game["owner_id"],
                    "name": game.get("name") or game.get("title") or game.get("room_name") or "Новая комната",
                    "title": game.get("title") or game.get("name") or game.get("room_name") or "Новая комната",
                    "room_name": game.get("room_name") or game.get("name") or game.get("title") or "Новая комната",
                    "catalog_game_slug": game.get("catalog_game_slug", ""),
                    "game_mode": game.get("game_mode", "gm"),
                    "scenario_id": game.get("scenario_id", "ashfall"),
                    "story_state": game.get("story_state") or {},
                    "combat": game.get("combat_state") or None,
                    "description": game.get("description", ""),
                    "access": game.get("access", "public"),
                    "join_code": game.get("join_code", ""),
                    "created_at": game.get("created_at", utc_timestamp()),
                    "updated_at": game.get("updated_at", utc_timestamp()),
                    "member_count": db.game_participants.count_documents({"game_id": game["id"]}),
                    "hero_count": db.game_characters.count_documents({"game_id": game["id"]}),
                    "is_member": True,
                    "is_owner": game["owner_id"] == user["id"],
                }, user_id=user["id"]) for game in games
            ]}, HTTPStatus.OK, []

        if method == "POST" and path == "/api/games":
            user = self.current_user_mongo(db, required=True)
            data = self.read_json()
            name = self.valid_text(data.get("name") or data.get("title") or data.get("room_name"), "Название комнаты", 1, 80)
            description = self.valid_text(data.get("description", ""), "Описание", 0, 500)
            access = normalize_game_access(data.get("access", "public"))
            join_code = str(data.get("join_code") or "").strip().upper()
            catalog_game_slug = data.get("catalog_game_slug")
            game_mode, scenario_id, story_state = normalize_dnd_game_setup(data, catalog_game_slug)
            if game_mode == "solo":
                access = "private"
            if catalog_game_slug is not None:
                if not isinstance(catalog_game_slug, str) or db.game_catalog.find_one(
                    {"slug": catalog_game_slug}, {"slug": 1}
                ) is None:
                    raise APIError(HTTPStatus.BAD_REQUEST, "Игра не найдена в каталоге.")
            if access in {"private", "invite_only"} and not join_code:
                join_code = secrets.token_hex(16).upper()
            if access in {"private", "invite_only"} and not re.fullmatch(r"[A-Z0-9-]{8,32}", join_code):
                raise APIError(HTTPStatus.BAD_REQUEST, "Код доступа должен содержать 8–32 символа из латиницы, цифр и тире.")
            game_id = next_mongo_id(db, "games")
            game = {
                "id": game_id,
                "owner_id": user["id"],
                "name": name,
                "title": name,
                "room_name": name,
                "description": description,
                "access": access,
                "join_code": join_code,
                "catalog_game_slug": catalog_game_slug,
                "game_mode": game_mode,
                "scenario_id": scenario_id,
                "story_state": story_state,
                "created_at": utc_timestamp(),
                "updated_at": utc_timestamp(),
            }
            db.games.insert_one(game)
            db.game_participants.insert_one({
                "id": next_mongo_id(db, "game_participants"),
                "game_id": game_id,
                "user_id": user["id"],
                "role": "owner",
                "status": "active",
                "joined_at": utc_timestamp(),
            })
            return {"game": game_record_row(game, user_id=user["id"])}, HTTPStatus.CREATED, []

        character_match = re.fullmatch(r"/api/games/(\d+)/characters/(\d+)", path)
        if method == "PATCH" and character_match:
            user = self.current_user_mongo(db, required=True)
            game_id, target_user_id = map(int, character_match.groups())
            game = db.games.find_one({"id": game_id})
            if game is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Комната не найдена.")
            if game["owner_id"] != user["id"] and target_user_id != user["id"]:
                raise APIError(HTTPStatus.FORBIDDEN, "Изменять лист героя может сам игрок или ведущий.")
            character = db.game_characters.find_one({"game_id": game_id, "user_id": target_user_id})
            if character is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Герой участника не найден.")
            payload = self.read_json()
            if game["owner_id"] != user["id"] and set(payload) - {"inventory", "spells"}:
                raise APIError(HTTPStatus.FORBIDDEN, "Игрок может менять только свой инвентарь и список заклинаний.")
            stats = game_character_stats(payload, character)
            loadout = game_character_loadout(payload, character)
            spell_slots = game_character_spell_slots(payload, character)
            db.game_characters.update_one(
                {"game_id": game_id, "user_id": target_user_id},
                {"$set": {**stats, **loadout, **spell_slots, "updated_at": utc_timestamp()}},
            )
            updated_character = db.game_characters.find_one({"game_id": game_id, "user_id": target_user_id})
            return {"character": game_character_record(updated_character)}, HTTPStatus.OK, []

        spell_action_match = re.fullmatch(r"/api/games/(\d+)/characters/(\d+)/(cast|rest)", path)
        if method == "POST" and spell_action_match:
            user = self.current_user_mongo(db, required=True)
            game_id, target_user_id = map(int, spell_action_match.groups()[:2])
            action = spell_action_match.group(3)
            game = db.games.find_one({"id": game_id})
            character = db.game_characters.find_one({"game_id": game_id, "user_id": target_user_id})
            if game is None or character is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Комната или персонаж не найдены.")
            if action == "cast":
                if game["owner_id"] != user["id"] and target_user_id != user["id"]:
                    raise APIError(HTTPStatus.FORBIDDEN, "Использовать заклинания может сам игрок или ведущий.")
                result = game_character_cast(self.read_json(), character)
                db.game_characters.update_one({"game_id": game_id, "user_id": target_user_id}, {"$set": {"spell_slots": result["spell_slots"], **({"hp": result["hp"]} if "hp" in result else {}), "updated_at": utc_timestamp()}})
                updated = db.game_characters.find_one({"game_id": game_id, "user_id": target_user_id})
                return {"character": game_character_record(updated), "cast": {key: result[key] for key in ("spell", "level", "effect", "healing", "hp", "max_hp") if key in result}}, HTTPStatus.OK, []
            if game["owner_id"] != user["id"]:
                raise APIError(HTTPStatus.FORBIDDEN, "Восстановить ячейки после продолжительного отдыха может только ведущий.")
            slots = game_character_spell_slots({}, character)
            slots["spell_slots"] = list(slots["spell_slots_max"])
            db.game_characters.update_one({"game_id": game_id, "user_id": target_user_id}, {"$set": {**slots, "updated_at": utc_timestamp()}})
            updated = db.game_characters.find_one({"game_id": game_id, "user_id": target_user_id})
            return {"character": game_character_record(updated), "restored": True}, HTTPStatus.OK, []

        spell_action_match = re.fullmatch(r"/api/games/(\d+)/characters/(\d+)/(cast|rest)", path)
        if method == "POST" and spell_action_match:
            user = self.current_user(db, required=True)
            game_id, target_user_id = map(int, spell_action_match.groups()[:2])
            action = spell_action_match.group(3)
            game = db.execute("SELECT owner_id FROM games WHERE id = ?", (game_id,)).fetchone()
            character = db.execute("SELECT * FROM game_characters WHERE game_id = ? AND user_id = ?", (game_id, target_user_id)).fetchone()
            if game is None or character is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Комната или персонаж не найдены.")
            character = dict(character)
            if action == "cast":
                if game["owner_id"] != user["id"] and target_user_id != user["id"]:
                    raise APIError(HTTPStatus.FORBIDDEN, "Использовать заклинания может сам игрок или ведущий.")
                result = game_character_cast(self.read_json(), character)
                if "hp" in result:
                    db.execute("UPDATE game_characters SET spell_slots = ?, hp = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE game_id = ? AND user_id = ?", (json.dumps(result["spell_slots"]), result["hp"], game_id, target_user_id))
                else:
                    db.execute("UPDATE game_characters SET spell_slots = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE game_id = ? AND user_id = ?", (json.dumps(result["spell_slots"]), game_id, target_user_id))
                updated = db.execute("SELECT * FROM game_characters WHERE game_id = ? AND user_id = ?", (game_id, target_user_id)).fetchone()
                return {"character": game_character_record(dict(updated)), "cast": {key: result[key] for key in ("spell", "level", "effect", "healing", "hp", "max_hp") if key in result}}, HTTPStatus.OK, []
            if game["owner_id"] != user["id"]:
                raise APIError(HTTPStatus.FORBIDDEN, "Восстановить ячейки после продолжительного отдыха может только ведущий.")
            slots = game_character_spell_slots({}, character)
            slots["spell_slots"] = list(slots["spell_slots_max"])
            db.execute("UPDATE game_characters SET spell_slots_max = ?, spell_slots = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE game_id = ? AND user_id = ?", (json.dumps(slots["spell_slots_max"]), json.dumps(slots["spell_slots"]), game_id, target_user_id))
            updated = db.execute("SELECT * FROM game_characters WHERE game_id = ? AND user_id = ?", (game_id, target_user_id)).fetchone()
            return {"character": game_character_record(dict(updated)), "restored": True}, HTTPStatus.OK, []

        game_action_match = re.fullmatch(r"/api/games/(\d+)/(join|leave|characters|heroes|sessions|xp|join-code|combat)", path)
        if method in {"POST", "DELETE"} and game_action_match:
            user = self.current_user_mongo(db, required=True)
            game_id = int(game_action_match.group(1))
            game = db.games.find_one({"id": game_id})
            if game is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Комната не найдена.")
            if game_action_match.group(2) == "combat":
                if game["owner_id"] != user["id"]:
                    raise APIError(HTTPStatus.FORBIDDEN, "Управлять боем может только ведущий.")
                payload = self.read_json()
                combat = game_combat_transition(str(payload.get("action") or ""), payload, list(db.game_characters.find({"game_id": game_id})), game.get("combat_state"))
                if combat and payload.get("action") in ("damage", "heal", "attack"):
                    for fighter in combat.get("combatants", []):
                        if fighter.get("kind") == "hero" and fighter.get("hp") is not None:
                            db.game_characters.update_one(
                                {"game_id": game_id, "user_id": fighter["user_id"]},
                                {"$set": {"hp": fighter["hp"], "updated_at": utc_timestamp()}},
                            )
                db.games.update_one({"id": game_id}, {"$set": {"combat_state": combat or {}, "updated_at": utc_timestamp()}})
                return {"combat": combat}, HTTPStatus.OK, []
            if game_action_match.group(2) == "join-code":
                if game["owner_id"] != user["id"]:
                    raise APIError(HTTPStatus.FORBIDDEN, "Только владелец комнаты может менять код доступа.")
                payload = self.read_json()
                requested = str(payload.get("join_code") or payload.get("code") or "").strip().upper()
                access = normalize_game_access(game.get("access", "public"))
                if access == "public":
                    new_code = ""
                elif requested:
                    if not re.fullmatch(r"[A-Z0-9-]{8,32}", requested):
                        raise APIError(HTTPStatus.BAD_REQUEST, "Код доступа должен содержать 8–32 символа из латиницы, цифр и тире.")
                    new_code = requested
                else:
                    new_code = secrets.token_hex(16).upper()
                db.games.update_one({"id": game_id}, {"$set": {"join_code": new_code, "updated_at": utc_timestamp()}})
                refreshed = db.games.find_one({"id": game_id})
                return {"game": game_record_row(refreshed, user_id=user["id"])}, HTTPStatus.OK, []
            if game_action_match.group(2) == "join":
                if db.game_participants.find_one({"game_id": game_id, "user_id": user["id"]}):
                    return {"ok": True, "joined": True}, HTTPStatus.OK, []
                if game["access"] in {"private", "invite_only"}:
                    payload = self.read_json()
                    code = str(payload.get("join_code") or "").strip().upper()
                    owner_name = self.valid_text(payload.get("owner_name"), "Ник владельца", 1, 60)
                    owner = db.users.find_one({"id": game["owner_id"]}, {"display_name": 1})
                    if (
                        len(code) > 32
                        or not hmac.compare_digest(code.encode("utf-8"), str(game.get("join_code", "")).strip().upper().encode("utf-8"))
                        or owner is None
                        or normalize_game_owner_name(owner.get("display_name"))
                        != normalize_game_owner_name(owner_name)
                    ):
                        raise APIError(HTTPStatus.FORBIDDEN, "Код приглашения не подходит.")
                db.game_participants.insert_one({
                    "id": next_mongo_id(db, "game_participants"),
                    "game_id": game_id,
                    "user_id": user["id"],
                    "role": "player",
                    "status": "active",
                    "joined_at": utc_timestamp(),
                })
                return {"ok": True, "joined": True}, HTTPStatus.OK, []
            if game_action_match.group(2) == "leave":
                db.game_participants.delete_one({"game_id": game_id, "user_id": user["id"]})
                return {"ok": True}, HTTPStatus.OK, []
            if game_action_match.group(2) in {"characters", "heroes"}:
                if game["owner_id"] == user["id"] and game.get("game_mode", "gm") != "solo":
                    raise APIError(HTTPStatus.FORBIDDEN, "Ведущий не создаёт персонажа в своей комнате.")
                participant = db.game_participants.find_one({"game_id": game_id, "user_id": user["id"]})
                if participant is None:
                    raise APIError(HTTPStatus.FORBIDDEN, "Сначала вступи в комнату.")
                payload = self.read_json()
                name = self.valid_text(payload.get("name") or payload.get("hero_name"), "Имя героя", 1, 80)
                race = validate_dnd_race(payload.get("race"))
                existing = db.game_characters.find_one({"game_id": game_id, "user_id": user["id"]})
                if existing:
                    db.game_characters.update_one(
                        {"game_id": game_id, "user_id": user["id"]},
                        {"$set": {"name": name, "race": race, "updated_at": utc_timestamp()}},
                    )
                    character = db.game_characters.find_one({"game_id": game_id, "user_id": user["id"]})
                else:
                    character = {
                        "id": next_mongo_id(db, "game_characters"),
                        "game_id": game_id,
                        "user_id": user["id"],
                        "name": name,
                        "class_name": "",
                        "archetype": "",
                        "race": race,
                        "level": 1,
                        "xp": 0,
                        **generate_random_character_stats(),
                        "created_at": utc_timestamp(),
                        "updated_at": utc_timestamp(),
                    }
                    db.game_characters.insert_one(character)
                return {"character": game_character_record(character)}, HTTPStatus.CREATED, []
            if game_action_match.group(2) == "sessions":
                if game["owner_id"] != user["id"]:
                    raise APIError(HTTPStatus.FORBIDDEN, "Только ведущий может вести сессию.")
                payload = self.read_json()
                title = self.valid_text(payload.get("title") or "Сессия", "Название сессии", 1, 120)
                try:
                    xp_awarded = int(payload.get("xp_awarded", 100) or 0)
                except (TypeError, ValueError):
                    raise APIError(HTTPStatus.BAD_REQUEST, "XP должно быть целым числом.")
                if not 0 <= xp_awarded <= 5000:
                    raise APIError(HTTPStatus.BAD_REQUEST, "XP за сессию должно быть от 0 до 5000.")
                target_user_id = payload.get("user_id")
                if target_user_id in (None, ""):
                    raise APIError(HTTPStatus.BAD_REQUEST, "Выбери участника с персонажем.")
                try:
                    target_user_id = int(target_user_id)
                except (TypeError, ValueError):
                    raise APIError(HTTPStatus.BAD_REQUEST, "Участник не найден.")
                note = self.valid_text(payload.get("notes", ""), "Заметки", 0, 500)
                participant = db.game_participants.find_one({"game_id": game_id, "user_id": target_user_id})
                if participant is None and game["owner_id"] != target_user_id:
                    raise APIError(HTTPStatus.NOT_FOUND, "Участник комнаты не найден.")
                character = None
                if xp_awarded > 0:
                    character = db.game_characters.find_one({"game_id": game_id, "user_id": target_user_id})
                    if character is None:
                        raise APIError(HTTPStatus.NOT_FOUND, "Герой участника не найден.")
                    current_xp = int(character.get("xp", 0) or 0)
                    new_xp = current_xp + xp_awarded
                    update = db.game_characters.update_one(
                        {"game_id": game_id, "user_id": target_user_id, "xp": current_xp},
                        {"$set": {"xp": new_xp, "level": calculate_character_level(new_xp), "updated_at": utc_timestamp()}},
                    )
                    if update.matched_count != 1:
                        raise APIError(HTTPStatus.CONFLICT, "Опыт персонажа изменился. Повтори выдачу XP.")
                session_id = next_mongo_id(db, "game_sessions")
                session = {
                    "id": session_id,
                    "game_id": game_id,
                    "host_user_id": user["id"],
                    "user_id": target_user_id,
                    "title": title,
                    "xp_awarded": xp_awarded,
                    "notes": note,
                    "created_at": utc_timestamp(),
                }
                db.game_sessions.insert_one(session)
                if xp_awarded > 0:
                    db.xp_history.insert_one({
                        "id": next_mongo_id(db, "xp_history"),
                        "game_id": game_id,
                        "user_id": target_user_id,
                        "amount": xp_awarded,
                        "reason": title,
                        "created_at": utc_timestamp(),
                    })
                session_response = {key: value for key, value in session.items() if key != "_id"}
                return {"session": session_response}, HTTPStatus.CREATED, []
            if game_action_match.group(2) == "xp":
                if game["owner_id"] != user["id"]:
                    raise APIError(HTTPStatus.FORBIDDEN, "Только ведущий может выдавать XP.")
                payload = self.read_json()
                target_user_id = int(payload.get("user_id"))
                try:
                    amount = int(payload.get("amount", 0) or 0)
                except (TypeError, ValueError):
                    raise APIError(HTTPStatus.BAD_REQUEST, "XP должно быть целым числом.")
                if not 1 <= amount <= 5000:
                    raise APIError(HTTPStatus.BAD_REQUEST, "Награда должна быть от 1 до 5000 XP.")
                reason = self.valid_text(payload.get("reason", "Награда"), "Причина", 0, 200)
                update = db.game_characters.find_one({"game_id": game_id, "user_id": target_user_id})
                if update is None:
                    raise APIError(HTTPStatus.NOT_FOUND, "Герой участника не найден.")
                new_xp = int(update.get("xp", 0)) + amount
                db.game_characters.update_one({"game_id": game_id, "user_id": target_user_id}, {"$set": {"xp": new_xp, "level": calculate_character_level(new_xp), "updated_at": utc_timestamp()}})
                db.xp_history.insert_one({
                    "id": next_mongo_id(db, "xp_history"),
                    "game_id": game_id,
                    "user_id": target_user_id,
                    "amount": amount,
                    "reason": reason,
                    "created_at": utc_timestamp(),
                })
                return {"ok": True, "xp": new_xp}, HTTPStatus.OK, []

        raise APIError(HTTPStatus.NOT_FOUND, "Маршрут не найден.")

    def dispatch_api(self, db, method, path, query=None):
        query = query or {}
        admin_result = dispatch_moderation_api(self, db, method, path, query, APIError, False)
        if admin_result is not None: return admin_result
        if re.fullmatch(r"/api/games/\d+/story", path):
            return dispatch_dnd_solo_story(self, db, method, path, APIError, False)
        if path.startswith("/api/chess/"):
            return dispatch_chess_api(self, db, method, path, APIError, False)

        direct_thread_match = re.fullmatch(r"/api/messages/(\d+)", path)
        if path == "/api/messages" and method == "GET":
            viewer = self.current_user(db, required=True)
            rows = db.execute("""SELECT m.*, u.id AS other_id, u.display_name AS other_name, u.avatar_url AS other_avatar
                FROM direct_messages m JOIN users u ON u.id = CASE WHEN m.sender_id = ? THEN m.recipient_id ELSE m.sender_id END
                WHERE m.sender_id = ? OR m.recipient_id = ? ORDER BY m.created_at DESC, m.id DESC LIMIT 500""",
                (viewer["id"], viewer["id"], viewer["id"])).fetchall()
            unread_counts = {item["sender_id"]: item["total"] for item in db.execute("SELECT sender_id, COUNT(*) AS total FROM direct_messages WHERE recipient_id = ? AND read_at IS NULL GROUP BY sender_id", (viewer["id"],)).fetchall()}
            conversations, seen = [], set()
            for item in rows:
                other_id = item["other_id"]
                if other_id in seen: continue
                seen.add(other_id)
                unread_count = unread_counts.get(other_id, 0)
                conversations.append({"user": {"id": other_id, "display_name": item["other_name"], "avatar_url": avatar_public_url(other_id, item["other_avatar"] or "")},
                    "last_message": {"id": item["id"], "body": item["body"], "created_at": item["created_at"], "is_mine": item["sender_id"] == viewer["id"]}, "unread_count": unread_count})
            return {"conversations": conversations}, HTTPStatus.OK, []
        if direct_thread_match and method in ("GET", "POST"):
            viewer = self.current_user(db, required=True)
            other_id = int(direct_thread_match.group(1))
            if other_id == viewer["id"]: raise APIError(HTTPStatus.BAD_REQUEST, "Нельзя отправить сообщение самому себе.")
            person = db.execute("SELECT id, display_name, avatar_url FROM users WHERE id = ?", (other_id,)).fetchone()
            if person is None: raise APIError(HTTPStatus.NOT_FOUND, "Пользователь не найден.")
            if method == "GET":
                now = utc_timestamp()
                db.execute("UPDATE direct_messages SET read_at = ? WHERE sender_id = ? AND recipient_id = ? AND read_at IS NULL", (now, other_id, viewer["id"]))
                db.execute("UPDATE notifications SET read_at = ? WHERE recipient_id = ? AND actor_id = ? AND type = 'direct_message' AND read_at IS NULL", (now, viewer["id"], other_id))
                try:
                    limit = min(100, max(1, int((query.get("limit") or ["50"])[0])))
                    before_id = max(0, int((query.get("before_id") or ["0"])[0]))
                except (TypeError, ValueError): raise APIError(HTTPStatus.BAD_REQUEST, "Некорректные параметры переписки.")
                sql = """SELECT id, sender_id, body, created_at FROM direct_messages
                    WHERE ((sender_id = ? AND recipient_id = ?) OR (sender_id = ? AND recipient_id = ?))"""
                params = [viewer["id"], other_id, other_id, viewer["id"]]
                if before_id: sql += " AND id < ?"; params.append(before_id)
                sql += " ORDER BY created_at DESC, id DESC LIMIT ?"; params.append(limit)
                messages = db.execute(sql, params).fetchall()
                messages.reverse()
                return {"user": {"id": person["id"], "display_name": person["display_name"], "avatar_url": avatar_public_url(other_id, person["avatar_url"] or "")},
                    "messages": [{"id": item["id"], "body": item["body"], "created_at": item["created_at"], "is_mine": item["sender_id"] == viewer["id"]} for item in messages]}, HTTPStatus.OK, []
            payload = self.read_json()
            body = payload.get("body")
            if not isinstance(body, str): raise APIError(HTTPStatus.BAD_REQUEST, "Напиши текст сообщения.")
            body = body.strip()
            if not body or len(body) > 2000: raise APIError(HTTPStatus.BAD_REQUEST, "Сообщение должно содержать от 1 до 2000 символов.")
            stamp = utc_timestamp()
            cursor = db.execute("INSERT INTO direct_messages(sender_id, recipient_id, body, created_at) VALUES(?,?,?,?)", (viewer["id"], other_id, body, stamp))
            message_id = cursor.lastrowid
            db.execute("INSERT INTO notifications(recipient_id, actor_id, type, target_id, created_at) VALUES(?, ?, 'direct_message', ?, ?)", (other_id, viewer["id"], viewer["id"], stamp))
            return {"message": {"id": message_id, "body": body, "created_at": stamp, "is_mine": True}}, HTTPStatus.CREATED, []

        if path == "/api/club/topics" and method == "GET":
            viewer=self.current_user(db,required=True)
            try:
                limit=min(50,max(1,int((query.get("limit") or ["20"])[0])))
                offset=max(0,int((query.get("offset") or ["0"])[0]))
            except (TypeError,ValueError):
                raise APIError(HTTPStatus.BAD_REQUEST,"Некорректные параметры книжного клуба.")
            total=db.execute("SELECT COUNT(*) total FROM club_topics").fetchone()["total"]
            rows=db.execute("""SELECT t.id,t.title,t.body,t.category,t.created_at,t.updated_at,u.id user_id,u.display_name,u.avatar_url,
                (SELECT COUNT(*) FROM club_messages m WHERE m.topic_id=t.id) message_count
                FROM club_topics t JOIN users u ON u.id=t.user_id
                ORDER BY t.updated_at DESC,t.id DESC LIMIT ? OFFSET ?""",(limit,offset)).fetchall()
            topics=[{"id":x["id"],"title":x["title"],"body":x["body"],"category":x["category"],"created_at":x["created_at"],"updated_at":x["updated_at"],"message_count":x["message_count"],
                "author":{"id":x["user_id"],"display_name":x["display_name"],"avatar_url":avatar_public_url(x["user_id"],x["avatar_url"] if "avatar_url" in x.keys() else "")}} for x in rows]
            return {"topics":topics,"total":total,"limit":limit,"offset":offset},HTTPStatus.OK,[]
        if path == "/api/club/topics" and method == "POST":
            viewer=self.current_user(db,required=True); data=self.read_json()
            title=str(data.get("title","")).strip(); body=str(data.get("body","")).strip(); category=str(data.get("category","Общее")).strip() or "Общее"
            if not title or len(title)>120: raise APIError(HTTPStatus.BAD_REQUEST,"Название темы должно содержать от 1 до 120 символов.")
            if not body or len(body)>3000: raise APIError(HTTPStatus.BAD_REQUEST,"Описание темы должно содержать от 1 до 3000 символов.")
            if len(category)>40: raise APIError(HTTPStatus.BAD_REQUEST,"Категория не должна превышать 40 символов.")
            stamp=utc_timestamp(); topic_id=db.execute("SELECT COALESCE(MAX(id),0)+1 id FROM club_topics").fetchone()["id"]
            db.execute("INSERT INTO club_topics(id,user_id,title,body,category,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",(topic_id,viewer["id"],title,body,category,stamp,stamp))
            return {"topic":{"id":topic_id,"title":title,"body":body,"category":category,"created_at":stamp,"updated_at":stamp,"message_count":0,
                "author":{"id":viewer["id"],"display_name":viewer["display_name"],"avatar_url":avatar_public_url(viewer["id"],viewer["avatar_url"] if "avatar_url" in viewer.keys() else "")}}},HTTPStatus.CREATED,[]
        club_messages_match=re.fullmatch(r"/api/club/topics/(\d+)/messages",path)
        if club_messages_match and method == "GET":
            viewer=self.current_user(db,required=True); topic_id=int(club_messages_match.group(1))
            topic=db.execute("SELECT id,title,body,category FROM club_topics WHERE id=?",(topic_id,)).fetchone()
            if not topic: raise APIError(HTTPStatus.NOT_FOUND,"Тема обсуждения не найдена.")
            rows=db.execute("""SELECT m.id,m.topic_id,m.body,m.created_at,u.id user_id,u.display_name,u.avatar_url
                FROM club_messages m JOIN users u ON u.id=m.user_id
                WHERE m.topic_id=? ORDER BY m.created_at ASC,m.id ASC""",(topic_id,)).fetchall()
            messages=[{"id":x["id"],"topic_id":topic_id,"body":x["body"],"created_at":x["created_at"],
                "author":{"id":x["user_id"],"display_name":x["display_name"],"avatar_url":avatar_public_url(x["user_id"],x["avatar_url"] if "avatar_url" in x.keys() else "")}} for x in rows]
            return {"topic":dict(topic),"messages":messages},HTTPStatus.OK,[]
        if club_messages_match and method == "POST":
            viewer=self.current_user(db,required=True); topic_id=int(club_messages_match.group(1)); data=self.read_json()
            topic=db.execute("SELECT id FROM club_topics WHERE id=?",(topic_id,)).fetchone()
            if not topic: raise APIError(HTTPStatus.NOT_FOUND,"Тема обсуждения не найдена.")
            body=str(data.get("body","")).strip()
            if not body or len(body)>2000: raise APIError(HTTPStatus.BAD_REQUEST,"Сообщение должно содержать от 1 до 2000 символов.")
            stamp=utc_timestamp(); message_id=db.execute("SELECT COALESCE(MAX(id),0)+1 id FROM club_messages").fetchone()["id"]
            db.execute("INSERT INTO club_messages(id,topic_id,user_id,body,created_at) VALUES(?,?,?,?,?)",(message_id,topic_id,viewer["id"],body,stamp))
            db.execute("UPDATE club_topics SET updated_at=? WHERE id=?",(stamp,topic_id))
            topic_owner=db.execute("SELECT user_id FROM club_topics WHERE id=?",(topic_id,)).fetchone()["user_id"]
            if topic_owner!=viewer["id"]:
                db.execute("INSERT INTO notifications(id,recipient_id,actor_id,type,target_id,created_at,read_at) VALUES(?,?,?,?,?,?,NULL)",(db.execute("SELECT COALESCE(MAX(id),0)+1 id FROM notifications").fetchone()["id"],topic_owner,viewer["id"],"club_message",topic_id,stamp))
            return {"message":{"id":message_id,"topic_id":topic_id,"body":body,"created_at":stamp,
                "author":{"id":viewer["id"],"display_name":viewer["display_name"],"avatar_url":avatar_public_url(viewer["id"],viewer["avatar_url"] if "avatar_url" in viewer.keys() else "")}}},HTTPStatus.CREATED,[]
        if method == "GET" and path == "/api/achievements":
            user=self.current_user(db,required=True); uid=user["id"]; library=db.execute("SELECT book_id,status,chapter FROM user_book_library WHERE user_id=?",(uid,)).fetchall()
            reading=[x for x in library if x["status"] in ("reading","completed")]; ids=[int(x["book_id"]) for x in reading]; genres=set()
            library_ids=[int(x["book_id"]) for x in library]
            completed_ids=[int(x["book_id"]) for x in library if x["status"]=="completed"]
            if ids:
             marks=",".join("?" for _ in ids); genres={x["genre"] for x in db.execute(f"SELECT DISTINCT genre FROM books WHERE id IN ({marks}) AND genre<>''",ids).fetchall()}
            same_genre_books=0
            if library_ids:
             marks=",".join("?" for _ in library_ids); genre_counts=db.execute(f"SELECT genre,COUNT(*) n FROM books WHERE id IN ({marks}) AND genre<>'' GROUP BY genre",library_ids).fetchall()
             same_genre_books=max((int(x["n"]) for x in genre_counts),default=0)
            authors_read=0
            if completed_ids:
             marks=",".join("?" for _ in completed_ids); authors=db.execute(f"SELECT DISTINCT TRIM(author) author FROM books WHERE id IN ({marks}) AND TRIM(author)<>''",completed_ids).fetchall()
             authors_read=len({str(x["author"]).casefold() for x in authors})
            reviews=db.execute("SELECT content FROM book_reviews WHERE user_id=?",(uid,)).fetchall(); photos=db.execute("SELECT id,category FROM photographer_photos WHERE user_id=? AND status='published'",(uid,)).fetchall()
            activity_dates=[x["activity_date"] for x in db.execute("SELECT activity_date FROM user_activity_days WHERE user_id=?",(uid,)).fetchall()]
            active_days=len(activity_dates); active_streak=calculate_active_day_streak(activity_dates)
            account_days=calculate_account_age_days(user["created_at"] if "created_at" in user.keys() else "")
            pids=[int(x["id"]) for x in photos]; likes_received=0
            if pids:
             marks=",".join("?" for _ in pids); likes_received=db.execute(f"SELECT COUNT(*) n FROM photographer_likes WHERE photo_id IN ({marks})",pids).fetchone()["n"]
            chess_played=db.execute("SELECT COUNT(*) n FROM chess_rooms WHERE status IN ('active','finished') AND (white_id=? OR black_id=?)",(uid,uid)).fetchone()["n"]; chess=db.execute("SELECT white_id,black_id,result FROM chess_rooms WHERE status='finished' AND (white_id=? OR black_id=?)",(uid,uid)).fetchall()
            chess_wins=sum(1 for x in chess if (("белые" in str(x["result"]).lower() and x["white_id"]==uid) or ("чёрные" in str(x["result"]).lower() and x["black_id"]==uid)))
            metrics={"account":1,"avatar":int(bool(user["avatar_url"] if "avatar_url" in user.keys() else "")),"bio":int(bool(str(user["bio"] if "bio" in user.keys() else "").strip())),
             "library_books":len(library),"reading_books":sum(x["status"]=="reading" for x in library),"chapters_read":sum(max(0,int(x["chapter"]))+1 for x in reading),
             "bookmarks":db.execute("SELECT COUNT(*) n FROM bookmarks WHERE user_id=?",(uid,)).fetchone()["n"],"ratings":db.execute("SELECT COUNT(*) n FROM book_ratings WHERE user_id=?",(uid,)).fetchone()["n"],
             "reviews":len(reviews),"long_reviews":sum(len(x["content"])>=500 for x in reviews),"comments":db.execute("SELECT COUNT(*) n FROM photographer_comments WHERE user_id=?",(uid,)).fetchone()["n"],
             "photo_likes_given":db.execute("SELECT COUNT(*) n FROM photographer_likes WHERE user_id=?",(uid,)).fetchone()["n"],"photos":len(photos),"photo_likes_received":likes_received,
             "following":db.execute("SELECT COUNT(*) n FROM follows WHERE follower_id=?",(uid,)).fetchone()["n"],"followers":db.execute("SELECT COUNT(*) n FROM follows WHERE followed_id=?",(uid,)).fetchone()["n"],
             "dnd_sessions":db.execute("SELECT COUNT(*) n FROM game_sessions WHERE user_id=?",(uid,)).fetchone()["n"],"dnd_characters":db.execute("SELECT COUNT(*) n FROM game_characters WHERE user_id=?",(uid,)).fetchone()["n"],"dnd_level":db.execute("SELECT COALESCE(MAX(level),1) n FROM game_characters WHERE user_id=?",(uid,)).fetchone()["n"],
             "active_days":active_days,"active_streak":active_streak,"account_age_days":account_days,"account_age_active_days":active_days if account_days>=365 else 0,"completed_books":sum(x["status"]=="completed" for x in library),"genres_read":len(genres),
             "authors_read":authors_read,"same_genre_books":same_genre_books,"photo_categories":len({str(x["category"] or "").strip() for x in photos if str(x["category"] or "").strip()}),
             "chess_games":chess_played,"chess_games_finished":len(chess),"chess_wins":chess_wins,
             "club_topics":db.execute("SELECT COUNT(*) n FROM club_topics WHERE user_id=?",(uid,)).fetchone()["n"],
             "club_messages":db.execute("SELECT COUNT(*) n FROM club_messages WHERE user_id=?",(uid,)).fetchone()["n"],
             "club_discussions":len({x["id"] for x in db.execute("SELECT id FROM club_topics WHERE user_id=? UNION SELECT DISTINCT topic_id id FROM club_messages WHERE user_id=?",(uid,uid)).fetchall()}),
             "unlocked_count":0}
            rows=db.execute("SELECT achievement_id,unlocked_at FROM user_achievements WHERE user_id=?",(uid,)).fetchall()
            unlocked_ids={int(x["achievement_id"]) for x in rows}; metrics["unlocked_count"]=len(unlocked_ids)
            tier_by_id={int(item["id"]):int(item["tier"]) for item in ACHIEVEMENT_CATALOG}
            metrics["tier_3_unlocked"]=sum(1 for achievement_id in unlocked_ids if tier_by_id.get(achievement_id)==3)
            metrics["tier_4_unlocked"]=sum(1 for achievement_id in unlocked_ids if tier_by_id.get(achievement_id,5)<=4)
            newly=[]
            for item in ACHIEVEMENT_CATALOG:
             if not item.get("enabled") or item["id"] in unlocked_ids or item["metric"] not in metrics or int(metrics[item["metric"]])<int(item["target"]): continue
             cur=db.execute("INSERT OR IGNORE INTO user_achievements(user_id,achievement_id,unlocked_at) VALUES(?,?,?)",(uid,item["id"],utc_timestamp()))
             if cur.rowcount:
              newly.append(item["id"]); unlocked_ids.add(item["id"]); metrics["unlocked_count"]+=1
              db.execute("INSERT INTO notifications (recipient_id, actor_id, type, target_id) VALUES (?, ?, 'achievement_unlocked', ?)", (uid, uid, item["id"]))
            rows=db.execute("SELECT achievement_id,unlocked_at FROM user_achievements WHERE user_id=?",(uid,)).fetchall(); unlocked={int(x["achievement_id"]):x["unlocked_at"] for x in rows}; achievements=[]
            for item in ACHIEVEMENT_CATALOG:
             available=bool(item.get("enabled")) and item["metric"] in metrics; current=max(0,int(metrics.get(item["metric"],0))) if available else None; target=int(item["target"]); done=item["id"] in unlocked
             achievements.append({**item,"enabled":available,"current":current,"progress":100 if done else (min(100,int(current*100/target)) if available and target else None),"unlocked":done,"unlocked_at":unlocked.get(item["id"])})
            return {"achievements":achievements,"newly_unlocked":newly,"summary":{"unlocked":len(unlocked),"total":len(ACHIEVEMENT_CATALOG),"points":sum(int(x["points"]) for x in ACHIEVEMENT_CATALOG if x["id"] in unlocked)}},HTTPStatus.OK,[]

        if method == "GET" and path == "/api/authors":
            rows = db.execute(
                """
                SELECT users.id, users.display_name, users.avatar_url, users.bio,
                    COUNT(books.id) AS book_count,
                    GROUP_CONCAT(DISTINCT TRIM(books.author)) AS author_names
                FROM books
                JOIN users ON users.id = books.owner_id
                WHERE books.status = 'published' AND TRIM(books.author) <> ''
                GROUP BY users.id
                ORDER BY book_count DESC, users.display_name COLLATE NOCASE ASC
                LIMIT 100
                """
            ).fetchall()
            return {
                "authors": [
                    {
                        **{key: row[key] for key in ("id", "display_name", "avatar_url", "bio", "book_count")},
                        "author_names": sorted({
                            name.strip() for name in (row["author_names"] or "").split(",")
                            if name.strip()
                        }),
                    }
                    for row in rows
                ]
            }, HTTPStatus.OK, []
        if path.startswith("/api/photographers"):
            return dispatch_photographers_api(
                self, db, method, path, query, APIError, False,
                lambda database, collection: None, utc_timestamp
            )
        if method == "GET" and path == "/api/me":
            user = self.current_user(db)
            return {"user": public_user(user) if user else None}, HTTPStatus.OK, []

        if method == "GET" and path == "/api/library":
            user = self.current_user(db, required=True)
            rows = db.execute(
                """
                SELECT book_id, status, chapter, is_favorite, updated_at
                FROM user_book_library WHERE user_id = ? ORDER BY updated_at DESC
                """,
                (user["id"],),
            ).fetchall()
            return {"items": [{
                "book_id": row["book_id"],
                "status": row["status"],
                "chapter": row["chapter"],
                "is_favorite": bool(row["is_favorite"]),
                "updated_at": row["updated_at"],
            } for row in rows]}, HTTPStatus.OK, []

        library_item_match = re.fullmatch(r"/api/library/(\d+)", path)
        if library_item_match and method in ("PUT", "DELETE"):
            user = self.current_user(db, required=True)
            book_id = int(library_item_match.group(1))
            book = db.execute(
                "SELECT id FROM books WHERE id = ? AND status = 'published'", (book_id,)
            ).fetchone()
            if book is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Книга не найдена в каталоге.")
            selector = (user["id"], book_id)
            if method == "DELETE":
                db.execute("DELETE FROM user_book_library WHERE user_id = ? AND book_id = ?", selector)
                return {"ok": True}, HTTPStatus.OK, []
            data = self.read_json()
            status = data.get("status", "none")
            chapter = data.get("chapter", 0)
            favorite = data.get("is_favorite", False)
            if status not in ("reading", "completed", "none"):
                raise APIError(HTTPStatus.BAD_REQUEST, "Некорректный статус чтения.")
            if isinstance(chapter, bool) or not isinstance(chapter, int) or not 0 <= chapter <= 10000:
                raise APIError(HTTPStatus.BAD_REQUEST, "Некорректный номер главы.")
            if not isinstance(favorite, bool):
                raise APIError(HTTPStatus.BAD_REQUEST, "Признак избранного должен быть логическим.")
            if status == "none" and not favorite:
                db.execute("DELETE FROM user_book_library WHERE user_id = ? AND book_id = ?", selector)
                return {"ok": True, "deleted": True}, HTTPStatus.OK, []
            now = utc_timestamp()
            db.execute(
                """
                INSERT INTO user_book_library (user_id, book_id, status, chapter, is_favorite, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, book_id) DO UPDATE SET
                    status = excluded.status,
                    chapter = excluded.chapter,
                    is_favorite = excluded.is_favorite,
                    updated_at = excluded.updated_at
                """,
                (*selector, status, chapter, int(favorite), now),
            )
            return {"item": {
                "book_id": book_id,
                "status": status,
                "chapter": chapter,
                "is_favorite": favorite,
                "updated_at": now,
            }}, HTTPStatus.OK, []

        if method == "GET" and path == "/api/users":
            viewer = self.current_user(db)
            try:
                limit = min(50, max(1, int((query.get("limit") or ["24"])[0])))
                offset = max(0, int((query.get("offset") or ["0"])[0]))
            except (TypeError, ValueError):
                raise APIError(HTTPStatus.BAD_REQUEST, "Некорректные параметры списка.")
            search = (query.get("q") or [""])[0].strip()[:80]
            # SQLite LIKE/NOCASE does not case-fold Cyrillic. Filter normalized
            # names in Python so suggestions work regardless of letter case.
            if search:
                needle = search.casefold()
                candidates = db.execute(
                    "SELECT id, display_name, bio FROM users ORDER BY created_at DESC, id DESC"
                ).fetchall()
                matched_ids = [
                    person["id"] for person in candidates
                    if needle in str(person["display_name"] or "").casefold()
                    or needle in str(person["bio"] or "").casefold()
                    or (search.isdigit() and str(person["id"]) == search)
                ]
                total = len(matched_ids)
                page_ids = matched_ids[offset:offset + limit]
                if page_ids:
                    placeholders = ",".join("?" for _ in page_ids)
                    people = db.execute(
                        f"""
                        SELECT users.id, users.display_name, users.bio, users.avatar_url,
                            (SELECT COUNT(*) FROM follows WHERE followed_id = users.id) AS followers_count,
                            (SELECT COUNT(*) FROM follows WHERE follower_id = users.id) AS following_count,
                            EXISTS(
                                SELECT 1 FROM follows WHERE follower_id = ? AND followed_id = users.id
                            ) AS is_following
                        FROM users WHERE users.id IN ({placeholders})
                        ORDER BY users.created_at DESC, users.id DESC
                        """,
                        ((viewer["id"] if viewer else -1), *page_ids),
                    ).fetchall()
                else:
                    people = []
            else:
                total = db.execute("SELECT COUNT(*) AS total FROM users").fetchone()["total"]
                people = db.execute(
                    """
                    SELECT users.id, users.display_name, users.bio, users.avatar_url,
                        (SELECT COUNT(*) FROM follows WHERE followed_id = users.id) AS followers_count,
                        (SELECT COUNT(*) FROM follows WHERE follower_id = users.id) AS following_count,
                        EXISTS(
                            SELECT 1 FROM follows WHERE follower_id = ? AND followed_id = users.id
                        ) AS is_following
                    FROM users
                    ORDER BY users.created_at DESC, users.id DESC LIMIT ? OFFSET ?
                    """,
                    ((viewer["id"] if viewer else -1), limit, offset),
                ).fetchall()
            users = [{
                "id": person["id"],
                "display_name": person["display_name"],
                "bio": person["bio"] if "bio" in person.keys() else "",
                "avatar_url": avatar_public_url(person["id"], person["avatar_url"] if "avatar_url" in person.keys() else ""),
                "followers_count": person["followers_count"],
                "following_count": person["following_count"],
                "is_following": bool(person["is_following"]),
                "is_self": bool(viewer and viewer["id"] == person["id"]),
            } for person in people]
            return {"users": users, "total": total, "limit": limit, "offset": offset}, HTTPStatus.OK, []

        social_match = re.fullmatch(r"/api/users/(\d+)(?:/(followers|following|follow))?", path)
        if social_match:
            target_id = int(social_match.group(1))
            action = social_match.group(2)
            viewer = self.current_user(db, required=method in ("POST", "DELETE"))
            target = db.execute("SELECT * FROM users WHERE id = ?", (target_id,)).fetchone()
            if target is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Пользователь не найден.")
            if action == "follow" and method in ("POST", "DELETE"):
                if viewer["id"] == target_id:
                    raise APIError(HTTPStatus.BAD_REQUEST, "Нельзя подписаться на собственный профиль.")
                selector = (viewer["id"], target_id)
                if method == "POST":
                    cursor = db.execute(
                        "INSERT OR IGNORE INTO follows (follower_id, followed_id) VALUES (?, ?)",
                        selector,
                    )
                    if cursor.rowcount:
                        db.execute(
                            "INSERT INTO notifications (recipient_id, actor_id, type, target_id) VALUES (?, ?, 'new_follower', ?)",
                            (target_id, viewer["id"], viewer["id"]),
                        )
                else:
                    db.execute("DELETE FROM follows WHERE follower_id = ? AND followed_id = ?", selector)
                count = db.execute("SELECT COUNT(*) AS total FROM follows WHERE followed_id = ?", (target_id,)).fetchone()["total"]
                return {"following": method == "POST", "followers_count": count}, HTTPStatus.OK, []
            if method != "GET":
                raise APIError(HTTPStatus.METHOD_NOT_ALLOWED, "Метод не поддерживается.")
            if action in ("followers", "following"):
                try:
                    limit = min(50, max(1, int((query.get("limit") or ["20"])[0])))
                    offset = max(0, int((query.get("offset") or ["0"])[0]))
                except (TypeError, ValueError):
                    raise APIError(HTTPStatus.BAD_REQUEST, "Некорректные параметры списка.")
                if action == "followers":
                    sql = """
                        SELECT users.id, users.display_name, users.bio, users.avatar_url, follows.created_at AS followed_at
                        FROM follows JOIN users ON users.id = follows.follower_id
                        WHERE follows.followed_id = ?
                        ORDER BY follows.created_at DESC LIMIT ? OFFSET ?
                    """
                    count_sql = "SELECT COUNT(*) AS total FROM follows WHERE followed_id = ?"
                else:
                    sql = """
                        SELECT users.id, users.display_name, users.bio, users.avatar_url, follows.created_at AS followed_at
                        FROM follows JOIN users ON users.id = follows.followed_id
                        WHERE follows.follower_id = ?
                        ORDER BY follows.created_at DESC LIMIT ? OFFSET ?
                    """
                    count_sql = "SELECT COUNT(*) AS total FROM follows WHERE follower_id = ?"
                people = db.execute(sql, (target_id, limit, offset)).fetchall()
                total = db.execute(count_sql, (target_id,)).fetchone()["total"]
                return {"users": [dict(person) for person in people], "total": total, "limit": limit, "offset": offset}, HTTPStatus.OK, []
            viewer_id = viewer["id"] if viewer else None
            followers_count = db.execute("SELECT COUNT(*) AS total FROM follows WHERE followed_id = ?", (target_id,)).fetchone()["total"]
            following_count = db.execute("SELECT COUNT(*) AS total FROM follows WHERE follower_id = ?", (target_id,)).fetchone()["total"]
            published_books = [
                dict(book) for book in db.execute(
                    """
                    SELECT id, title, author, genre, description, age_rating, page_count, updated_at
                    FROM books
                    WHERE owner_id = ? AND status = 'published'
                    ORDER BY updated_at DESC, id DESC
                    LIMIT 24
                    """,
                    (target_id,),
                ).fetchall()
            ]
            books_count = db.execute("SELECT COUNT(*) AS total FROM books WHERE owner_id = ? AND status = 'published'", (target_id,)).fetchone()["total"]
            is_following = bool(viewer_id and db.execute(
                "SELECT 1 FROM follows WHERE follower_id = ? AND followed_id = ?", (viewer_id, target_id)
            ).fetchone())
            return {"user": {
                "id": target_id,
                "display_name": target["display_name"],
                "bio": target["bio"] if "bio" in target.keys() else "",
                "avatar_url": avatar_public_url(target_id, target["avatar_url"] if "avatar_url" in target.keys() else ""),
                "created_at": target["created_at"],
                "followers_count": followers_count,
                "following_count": following_count,
                "books_count": books_count,
                "books": published_books,
                "is_following": is_following,
                "is_self": viewer_id == target_id,
            }}, HTTPStatus.OK, []

        if method == "GET" and path == "/api/feed":
            viewer = self.current_user(db, required=True)
            try:
                limit = min(50, max(1, int((query.get("limit") or ["20"])[0])))
                offset = max(0, int((query.get("offset") or ["0"])[0]))
            except (TypeError, ValueError):
                raise APIError(HTTPStatus.BAD_REQUEST, "Некорректные параметры ленты.")
            fetch_count = min(5050, offset + limit)
            rows = db.execute(
                """
                SELECT books.id, books.title, books.author, books.description, books.genre,
                    books.age_rating, books.created_at, users.id AS user_id,
                    users.display_name, users.avatar_url
                FROM follows
                JOIN books ON books.owner_id = follows.followed_id
                JOIN users ON users.id = follows.followed_id
                WHERE follows.follower_id = ? AND books.status = 'published'
                ORDER BY books.created_at DESC, books.id DESC LIMIT ?
                """,
                (viewer["id"], fetch_count),
            ).fetchall()
            photo_rows = db.execute(
                """
                SELECT p.id, p.user_id, p.title, p.description, p.category, p.created_at, p.updated_at,
                    u.display_name, u.avatar_url
                FROM follows f
                JOIN photographer_photos p ON p.user_id = f.followed_id
                JOIN users u ON u.id = p.user_id
                WHERE f.follower_id = ? AND p.status = 'published'
                ORDER BY p.created_at DESC, p.id DESC LIMIT ?
                """,
                (viewer["id"], fetch_count),
            ).fetchall()
            achievement_rows = db.execute(
                """
                SELECT ua.user_id, ua.achievement_id, ua.unlocked_at, u.display_name, u.avatar_url
                FROM follows f JOIN user_achievements ua ON ua.user_id = f.followed_id
                JOIN users u ON u.id = ua.user_id
                WHERE f.follower_id = ? ORDER BY ua.unlocked_at DESC LIMIT ?
                """, (viewer["id"], fetch_count),
            ).fetchall()
            follow_rows = db.execute(
                """
                SELECT n.actor_id, n.recipient_id, n.created_at,
                    actor.display_name AS actor_name, actor.avatar_url AS actor_avatar,
                    target.display_name AS target_name
                FROM follows f JOIN notifications n ON n.recipient_id = f.followed_id
                JOIN users actor ON actor.id = n.actor_id
                JOIN users target ON target.id = n.recipient_id
                WHERE f.follower_id = ? AND n.type = 'new_follower'
                ORDER BY n.created_at DESC LIMIT ?
                """, (viewer["id"], fetch_count),
            ).fetchall()
            total_books = db.execute(
                "SELECT COUNT(*) total FROM follows JOIN books ON books.owner_id=follows.followed_id WHERE follows.follower_id=? AND books.status='published'",
                (viewer["id"],),
            ).fetchone()["total"]
            total_photos = db.execute(
                "SELECT COUNT(*) total FROM follows JOIN photographer_photos ON photographer_photos.user_id=follows.followed_id WHERE follows.follower_id=? AND photographer_photos.status='published'",
                (viewer["id"],),
            ).fetchone()["total"]
            total_achievements = db.execute("SELECT COUNT(*) total FROM follows JOIN user_achievements ON user_achievements.user_id=follows.followed_id WHERE follows.follower_id=?", (viewer["id"],)).fetchone()["total"]
            total_follows = db.execute("SELECT COUNT(*) total FROM follows f JOIN notifications n ON n.recipient_id=f.followed_id WHERE f.follower_id=? AND n.type='new_follower'", (viewer["id"],)).fetchone()["total"]
            total = total_books + total_photos + total_achievements + total_follows
            achievement_catalog = {int(item["id"]): item for item in ACHIEVEMENT_CATALOG}
            items = [{
                "type": "book_published", "created_at": row["created_at"],
                "book": {"id": row["id"], "title": row["title"], "author": row["author"],
                    "description": row["description"], "genre": row["genre"], "age_rating": row["age_rating"]},
                "user": {"id": row["user_id"], "display_name": row["display_name"],
                    "avatar_url": avatar_public_url(row["user_id"], row["avatar_url"] or "")},
            } for row in rows]
            items.extend({
                "type": "photo_published", "created_at": row["created_at"],
                "photo": {"id": row["id"], "title": row["title"], "description": row["description"],
                    "category": row["category"],
                    "image_url": f"/api/photographers/photos/{row['id']}/image?v={row['updated_at'] or row['created_at'] or '1'}",
                    "thumbnail_url": f"/api/photographers/photos/{row['id']}/image?size=thumb&v={row['updated_at'] or row['created_at'] or '1'}"},
                "user": {"id": row["user_id"], "display_name": row["display_name"],
                    "avatar_url": avatar_public_url(row["user_id"], row["avatar_url"] or "")},
            } for row in photo_rows)
            for row in achievement_rows:
                definition = achievement_catalog.get(int(row["achievement_id"]))
                if definition:
                    items.append({
                        "type": "achievement_unlocked", "created_at": row["unlocked_at"],
                        "achievement": {"id": definition["id"], "title": definition.get("title", "Достижение"), "description": definition.get("description", ""), "points": definition.get("points", 0), "icon": definition.get("icon", "")},
                        "user": {"id": row["user_id"], "display_name": row["display_name"], "avatar_url": avatar_public_url(row["user_id"], row["avatar_url"] or "")},
                    })
            items.extend({
                "type": "user_followed", "created_at": row["created_at"],
                "user": {"id": row["actor_id"], "display_name": row["actor_name"], "avatar_url": avatar_public_url(row["actor_id"], row["actor_avatar"] or "")},
                "target_user": {"id": row["recipient_id"], "display_name": row["target_name"]},
            } for row in follow_rows)
            items.sort(key=lambda item: (item.get("created_at", ""), int((item.get("book") or item.get("photo") or item.get("achievement") or {}).get("id", item.get("user", {}).get("id", 0)))), reverse=True)
            items = items[offset:offset + limit]
            return {"items": items, "total": total, "limit": limit, "offset": offset}, HTTPStatus.OK, []

        if method == "POST" and path == "/api/notifications/read":
            viewer = self.current_user(db, required=True)
            cursor = db.execute(
                "UPDATE notifications SET read_at = ? WHERE recipient_id = ? AND read_at IS NULL",
                (utc_timestamp(), viewer["id"]),
            )
            return {"ok": True, "marked_read": cursor.rowcount}, HTTPStatus.OK, []

        if method == "GET" and path == "/api/notifications":
            viewer = self.current_user(db, required=True)
            try:
                limit = min(50, max(1, int((query.get("limit") or ["20"])[0])))
                offset = max(0, int((query.get("offset") or ["0"])[0]))
            except (TypeError, ValueError):
                raise APIError(HTTPStatus.BAD_REQUEST, "Некорректные параметры списка.")
            rows = db.execute(
                """
                SELECT notifications.id, notifications.type, notifications.created_at,
                    notifications.read_at, users.id AS actor_id, users.display_name, users.avatar_url
                FROM notifications JOIN users ON users.id = notifications.actor_id
                WHERE notifications.recipient_id = ?
                ORDER BY notifications.created_at DESC LIMIT ? OFFSET ?
                """,
                (viewer["id"], limit, offset),
            ).fetchall()
            total = db.execute("SELECT COUNT(*) AS total FROM notifications WHERE recipient_id = ?", (viewer["id"],)).fetchone()["total"]
            unread = db.execute("SELECT COUNT(*) AS total FROM notifications WHERE recipient_id = ? AND read_at IS NULL", (viewer["id"],)).fetchone()["total"]
            notifications = [{
                "id": row["id"],
                "type": row["type"],
                "created_at": row["created_at"],
                "read_at": row["read_at"],
                "target_id": row["target_id"] if "target_id" in row.keys() else None,
                "actor": {
                    "id": row["actor_id"],
                    "display_name": row["display_name"],
                    "avatar_url": avatar_public_url(row["actor_id"], row["avatar_url"] if "avatar_url" in row.keys() else ""),
                },
            } for row in rows]
            return {"notifications": notifications, "total": total, "unread": unread, "limit": limit, "offset": offset}, HTTPStatus.OK, []

        if method == "GET" and path == "/api/reading/stats":
            user = self.current_user(db, required=True)
            row = db.execute(
                """
                SELECT COUNT(*) AS books_in_library,
                       SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed_books,
                       SUM(CASE WHEN status = 'reading' THEN 1 ELSE 0 END) AS reading_books,
                       SUM(CASE WHEN is_favorite = 1 THEN 1 ELSE 0 END) AS favorite_books,
                       SUM(CASE WHEN status IN ('reading', 'completed') THEN chapter + 1 ELSE 0 END) AS chapters_read
                FROM user_book_library WHERE user_id = ?
                """,
                (user["id"],),
            ).fetchone()
            return {key: int(row[key] or 0) for key in ("books_in_library", "completed_books", "reading_books", "favorite_books", "chapters_read")}, HTTPStatus.OK, []

        if method == "GET" and path == "/api/reading/recommendations":
            user = self.current_user(db, required=True)
            library = db.execute(
                "SELECT book_id, status, is_favorite FROM user_book_library WHERE user_id = ?",
                (user["id"],),
            ).fetchall()
            saved_ids = {int(item["book_id"]) for item in library}
            genre_weights, tag_weights = {}, {}
            for item in library:
                if item["status"] not in ("reading", "completed") and not item["is_favorite"]:
                    continue
                book = db.execute("SELECT genre, tags FROM books WHERE id = ?", (item["book_id"],)).fetchone()
                if not book:
                    continue
                if book["genre"]:
                    genre_weights[book["genre"]] = genre_weights.get(book["genre"], 0) + (2 if item["status"] == "completed" else 1)
                try:
                    tags = json.loads(book["tags"] or "[]")
                except (TypeError, ValueError):
                    tags = []
                for tag in tags if isinstance(tags, list) else []:
                    tag_weights[tag] = tag_weights.get(tag, 0) + 1
            candidates = db.execute(
                """
                SELECT books.id, books.title, books.author, books.genre, books.description,
                       books.tags, books.page_count,
                       COALESCE(ratings.rating, 0) AS rating,
                       COALESCE(ratings.rating_count, 0) AS rating_count
                FROM books
                LEFT JOIN (
                    SELECT book_id, ROUND(AVG(rating), 1) AS rating, COUNT(*) AS rating_count
                    FROM book_ratings GROUP BY book_id
                ) AS ratings ON ratings.book_id = books.id
                WHERE books.status = 'published'
                ORDER BY rating DESC, rating_count DESC
                LIMIT 300
                """
            ).fetchall()
            ranked = []
            for book in candidates:
                if int(book["id"]) in saved_ids:
                    continue
                try:
                    tags = json.loads(book["tags"] or "[]")
                except (TypeError, ValueError):
                    tags = []
                score = genre_weights.get(book["genre"], 0) * 2
                score += sum(tag_weights.get(tag, 0) for tag in tags if isinstance(tags, list))
                score += min(float(book["rating"] or 0), 5) * 0.15
                ranked.append((score, book))
            ranked.sort(key=lambda pair: (pair[0], pair[1]["rating"] or 0, pair[1]["rating_count"] or 0), reverse=True)
            return {"books": [{
                "id": book["id"], "title": book["title"], "author": book["author"],
                "genre": book["genre"], "description": book["description"],
                "rating": round(float(book["rating"] or 0), 1),
                "rating_count": int(book["rating_count"] or 0),
                "page_count": int(book["page_count"] or 0),
            } for score, book in ranked[:8] if score > 0]}, HTTPStatus.OK, []

        if method == "GET" and path == "/api/stats":
            count = db.execute("SELECT COUNT(*) AS total FROM users").fetchone()["total"]
            return {"registered_accounts": count}, HTTPStatus.OK, []

        if method == "GET" and path == "/api/books":
            try:
                page = max(1, int((query.get("page") or ["1"])[0]))
                limit = min(50, max(1, int((query.get("limit") or ["50"])[0])))
            except (TypeError, ValueError):
                return {"error": "Некорректные параметры пагинации"}, HTTPStatus.BAD_REQUEST, []
            search = (query.get("q") or [""])[0].strip()[:120]
            genre = (query.get("genre") or [""])[0].strip()[:60]
            genres = [value.strip()[:60] for value in (query.get("genres") or [""])[0].split(",") if value.strip()][:20]
            sort_by = (query.get("sort") or ["popular"])[0].strip()
            sort_sql = {
                "popular": "rating_avg DESC, rating_count DESC, books.updated_at DESC, books.id DESC",
                "rating": "rating_avg DESC, rating_count DESC, books.id DESC",
                "newest": "books.created_at DESC, books.id DESC",
                "title": "books.title COLLATE NOCASE ASC, books.id ASC",
            }.get(sort_by, "rating_avg DESC, rating_count DESC, books.updated_at DESC, books.id DESC")
            conditions = ["books.status = 'published'"]
            params = []
            if genres:
                placeholders = ",".join("?" for _ in genres)
                conditions.append(f"books.genre IN ({placeholders})")
                params.extend(genres)
            elif genre and genre != "Все":
                conditions.append("books.genre = ?")
                params.append(genre)
            if search:
                conditions.append("(books.title LIKE ? OR books.author LIKE ? OR books.description LIKE ? OR books.tags LIKE ?)")
                pattern = f"%{search}%"
                params.extend([pattern, pattern, pattern, pattern])
            where_sql = " AND ".join(conditions)
            total = db.execute(f"SELECT COUNT(*) AS total FROM books WHERE {where_sql}", params).fetchone()["total"]
            offset = (page - 1) * limit
            genre_rows = db.execute(
                "SELECT genre, COUNT(*) AS count FROM books WHERE status = 'published' GROUP BY genre"
            ).fetchall()
            genre_counts = {row["genre"]: row["count"] for row in genre_rows if row["genre"]}
            rows = db.execute(
                """
                WITH rating_stats AS (
                    SELECT book_id, AVG(rating) AS rating_avg, COUNT(*) AS rating_count
                    FROM book_ratings
                    GROUP BY book_id
                ),
                chapter_stats AS (
                    SELECT book_id, COUNT(*) AS chapter_count
                    FROM chapters
                    GROUP BY book_id
                )
                SELECT books.*,
                    COALESCE(rating_stats.rating_avg, 0) AS rating_avg,
                    COALESCE(rating_stats.rating_count, 0) AS rating_count,
                    COALESCE(chapter_stats.chapter_count, 0) AS chapter_count
                FROM books
                LEFT JOIN rating_stats ON rating_stats.book_id = books.id
                LEFT JOIN chapter_stats ON chapter_stats.book_id = books.id
                WHERE {where_sql}
                ORDER BY {sort_sql}
                LIMIT ? OFFSET ?
                """.format(where_sql=where_sql, sort_sql=sort_sql),
                (*params, limit, offset),
            ).fetchall()
            return {
                "books": [book_record(db, row) for row in rows],
                "page": page,
                "limit": limit,
                "total": total,
                "pages": max(1, (total + limit - 1) // limit),
                "genre_counts": genre_counts,
            }, HTTPStatus.OK, []

        book_match = re.fullmatch(r"/api/books/(\d+)", path)
        if method == "GET" and book_match:
            row = db.execute(
                """
                SELECT books.*,
                    COALESCE((SELECT AVG(rating) FROM book_ratings WHERE book_id = books.id), 0)
                        AS rating_avg,
                    (SELECT COUNT(*) FROM book_ratings WHERE book_id = books.id) AS rating_count
                FROM books
                WHERE id = ? AND status = 'published'
                """,
                (int(book_match.group(1)),),
            ).fetchone()
            if row is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Книга не найдена в каталоге.")
            user = self.current_user(db)
            if user:
                own_rating = db.execute(
                    "SELECT rating FROM book_ratings WHERE book_id = ? AND user_id = ?",
                    (row["id"], user["id"]),
                ).fetchone()
                row = dict(row)
                row["user_rating"] = own_rating["rating"] if own_rating else 0
            return {"book": book_record(db, row, include_chapters=True)}, HTTPStatus.OK, []

        bookmark_match = re.fullmatch(r"/api/books/(\d+)/bookmarks", path)
        if bookmark_match:
            user = self.current_user(db, required=True)
            book_id = int(bookmark_match.group(1))
            book = db.execute(
                "SELECT id FROM books WHERE id = ? AND status = 'published'", (book_id,)
            ).fetchone()
            if book is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Книга не найдена в каталоге.")
            selector = (user["id"], book_id)
            if method == "GET":
                rows = db.execute(
                    """
                    SELECT chapter, note, created_at, updated_at FROM bookmarks
                    WHERE user_id = ? AND book_id = ? ORDER BY chapter ASC
                    """,
                    selector,
                ).fetchall()
                return {"bookmarks": [dict(row) for row in rows]}, HTTPStatus.OK, []
            if method not in ("POST", "DELETE"):
                raise APIError(HTTPStatus.METHOD_NOT_ALLOWED, "Метод не поддерживается.")
            data = self.read_json()
            chapter = data.get("chapter")
            chapter_count = db.execute("SELECT COUNT(*) AS total FROM chapters WHERE book_id = ?", (book_id,)).fetchone()["total"]
            if isinstance(chapter, bool) or not isinstance(chapter, int) or not 0 <= chapter < chapter_count:
                raise APIError(HTTPStatus.BAD_REQUEST, "Выбрана некорректная глава.")
            bookmark_selector = (*selector, chapter)
            if method == "DELETE":
                db.execute(
                    "DELETE FROM bookmarks WHERE user_id = ? AND book_id = ? AND chapter = ?",
                    bookmark_selector,
                )
                return {"ok": True}, HTTPStatus.OK, []
            note = data.get("note", "")
            if not isinstance(note, str) or len(note) > 300:
                raise APIError(HTTPStatus.BAD_REQUEST, "Заметка должна быть не длиннее 300 символов.")
            now = utc_timestamp()
            db.execute(
                """
                INSERT INTO bookmarks (user_id, book_id, chapter, note, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, book_id, chapter) DO UPDATE SET
                    note = excluded.note, updated_at = excluded.updated_at
                """,
                (*bookmark_selector, note.strip(), now, now),
            )
            return {"bookmark": {"chapter": chapter, "note": note.strip(), "created_at": now, "updated_at": now}}, HTTPStatus.OK, []

        review_match = re.fullmatch(r"/api/books/(\d+)/reviews", path)
        if review_match:
            book_id = int(review_match.group(1))
            book = db.execute(
                "SELECT owner_id FROM books WHERE id = ? AND status = 'published'", (book_id,)
            ).fetchone()
            if book is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Книга не найдена в каталоге.")
            if method == "GET":
                viewer = self.current_user(db)
                rows = db.execute(
                    """
                    SELECT reviews.id, reviews.user_id, reviews.content, reviews.created_at, reviews.updated_at,
                           users.display_name, users.avatar_url
                    FROM book_reviews AS reviews
                    JOIN users ON users.id = reviews.user_id
                    WHERE reviews.book_id = ?
                    ORDER BY reviews.created_at DESC, reviews.id DESC LIMIT 50
                    """,
                    (book_id,),
                ).fetchall()
                serialized = [{
                    "id": row["id"], "content": row["content"],
                    "created_at": row["created_at"], "updated_at": row["updated_at"],
                    "author": {"id": row["user_id"], "display_name": row["display_name"], "avatar_url": avatar_public_url(row["user_id"], row["avatar_url"])},
                } for row in rows]
                mine = next((item for item in serialized if viewer and item["author"]["id"] == viewer["id"]), None)
                total = db.execute("SELECT COUNT(*) AS total FROM book_reviews WHERE book_id = ?", (book_id,)).fetchone()["total"]
                return {"reviews": serialized, "total": total, "my_review": mine}, HTTPStatus.OK, []
            if method == "POST":
                user = self.current_user(db, required=True)
                if book["owner_id"] == user["id"]:
                    raise APIError(HTTPStatus.FORBIDDEN, "Автор не может оставлять отзыв на собственную книгу.")
                content = self.read_json().get("content")
                if not isinstance(content, str) or not 5 <= len(content.strip()) <= 1500:
                    raise APIError(HTTPStatus.BAD_REQUEST, "Отзыв должен содержать от 5 до 1500 символов.")
                now = utc_timestamp()
                db.execute(
                    """
                    INSERT INTO book_reviews (book_id, user_id, content, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(book_id, user_id) DO UPDATE SET
                        content = excluded.content, updated_at = excluded.updated_at
                    """,
                    (book_id, user["id"], content.strip(), now, now),
                )
                return {"ok": True, "content": content.strip()}, HTTPStatus.OK, []
            if method == "DELETE":
                user = self.current_user(db, required=True)
                cursor = db.execute("DELETE FROM book_reviews WHERE book_id = ? AND user_id = ?", (book_id, user["id"]))
                return {"ok": True, "deleted": cursor.rowcount > 0}, HTTPStatus.OK, []
            raise APIError(HTTPStatus.METHOD_NOT_ALLOWED, "Метод не поддерживается.")

        rating_match = re.fullmatch(r"/api/books/(\d+)/rating", path)
        if method == "POST" and rating_match:
            user = self.current_user(db, required=True)
            book_id = int(rating_match.group(1))
            book = db.execute(
                "SELECT owner_id FROM books WHERE id = ? AND status = 'published'",
                (book_id,),
            ).fetchone()
            if book is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Книга не найдена в каталоге.")
            if book["owner_id"] == user["id"]:
                raise APIError(HTTPStatus.FORBIDDEN, "Нельзя оценивать собственную книгу.")
            data = self.read_json()
            rating = data.get("rating")
            if isinstance(rating, bool) or not isinstance(rating, int) or not 1 <= rating <= 5:
                raise APIError(HTTPStatus.BAD_REQUEST, "Оценка должна быть от 1 до 5.")
            db.execute(
                """
                INSERT INTO book_ratings (book_id, user_id, rating)
                VALUES (?, ?, ?)
                ON CONFLICT(book_id, user_id) DO UPDATE SET
                    rating = excluded.rating,
                    created_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                """,
                (book_id, user["id"], rating),
            )
            result = db.execute(
                "SELECT ROUND(AVG(rating), 1) AS average, COUNT(*) AS count "
                "FROM book_ratings WHERE book_id = ?",
                (book_id,),
            ).fetchone()
            return {
                "rating": result["average"],
                "rating_count": result["count"],
                "user_rating": rating,
            }, HTTPStatus.OK, []

        if method == "POST" and path == "/api/newsletter":
            data = self.read_json()
            email = self.valid_email(data.get("email"))
            db.execute("INSERT INTO newsletter_subscribers (email) VALUES (?)", (email,))
            return {"ok": True}, HTTPStatus.CREATED, []

        if method == "POST" and path == "/api/register":
            data = self.read_json()
            email = self.valid_email(data.get("email"))
            self.enforce_rate_limit("register-email:" + email, 3, 3600, "Для этого адреса уже запрашивали слишком много кодов. Попробуй позже.")
            display_name = self.valid_text(data.get("display_name"), "Имя", 1, 60)
            password = self.valid_password(data.get("password"))
            password_hash = password_digest(password)
            if db.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
                raise APIError(HTTPStatus.CONFLICT, "Не удалось завершить регистрацию. Проверь данные или попробуй войти.")
            if not email_verification_enabled():
                cursor = db.execute(
                    "INSERT INTO users (email, display_name, password_hash) VALUES (?, ?, ?)",
                    (email, display_name, password_hash),
                )
                user = db.execute("SELECT * FROM users WHERE id = ?", (cursor.lastrowid,)).fetchone()
                headers = self.create_session(db, user["id"])
                return {"user": public_user(user)}, HTTPStatus.CREATED, headers
            pending = db.execute("SELECT created_at FROM pending_email_verifications WHERE email = ?", (email,)).fetchone()
            if pending and int(time.time()) - pending["created_at"] < 60:
                raise APIError(HTTPStatus.TOO_MANY_REQUESTS, "Подожди минуту перед повторной отправкой кода.")
            code = f"{secrets.randbelow(1_000_000):06d}"
            db.execute(
                "INSERT OR REPLACE INTO pending_email_verifications "
                "(email, display_name, password_hash, code_hash, expires_at, attempts, created_at) VALUES (?, ?, ?, ?, ?, 0, ?)",
                (email, display_name, password_hash, email_code_hash(email, code),
                 int(time.time()) + EMAIL_CODE_TTL, int(time.time())),
            )
            send_verification_email(email, display_name, code)
            return {"verification_required": True, "email": email}, HTTPStatus.ACCEPTED, []

        if method == "POST" and path == "/api/verify-email":
            data = self.read_json()
            email = self.valid_email(data.get("email"))
            code = data.get("code")
            if not isinstance(code, str) or not re.fullmatch(r"\d{6}", code):
                raise APIError(HTTPStatus.BAD_REQUEST, "Введи шестизначный код из письма.")
            pending = db.execute("SELECT * FROM pending_email_verifications WHERE email = ?", (email,)).fetchone()
            if not pending or pending["expires_at"] < int(time.time()):
                db.execute("DELETE FROM pending_email_verifications WHERE email = ?", (email,))
                db.commit()
                raise APIError(HTTPStatus.GONE, "Код истёк. Начни регистрацию заново.")
            if pending["attempts"] >= EMAIL_CODE_MAX_ATTEMPTS:
                db.execute("DELETE FROM pending_email_verifications WHERE email = ?", (email,))
                db.commit()
                raise APIError(HTTPStatus.TOO_MANY_REQUESTS, "Слишком много попыток. Начни регистрацию заново.")
            if not hmac.compare_digest(pending["code_hash"], email_code_hash(email, code)):
                changed = db.execute(
                    "UPDATE pending_email_verifications SET attempts = attempts + 1 "
                    "WHERE email = ? AND attempts < ? AND expires_at > ?",
                    (email, EMAIL_CODE_MAX_ATTEMPTS, int(time.time())),
                )
                db.commit()
                if changed.rowcount == 0:
                    raise APIError(HTTPStatus.TOO_MANY_REQUESTS, "Слишком много попыток. Начни регистрацию заново.")
                raise APIError(HTTPStatus.UNAUTHORIZED, "Неверный код подтверждения.")
            claimed = db.execute(
                "DELETE FROM pending_email_verifications WHERE email = ? AND code_hash = ? AND attempts < ? AND expires_at > ?",
                (email, pending["code_hash"], EMAIL_CODE_MAX_ATTEMPTS, int(time.time())),
            )
            if claimed.rowcount != 1:
                raise APIError(HTTPStatus.GONE, "Код уже использован или истёк. Начни регистрацию заново.")
            cursor = db.execute(
                "INSERT INTO users (email, display_name, password_hash) VALUES (?, ?, ?)",
                (email, pending["display_name"], pending["password_hash"]),
            )
            user = db.execute("SELECT * FROM users WHERE id = ?", (cursor.lastrowid,)).fetchone()
            headers = self.create_session(db, user["id"])
            return {"user": public_user(user)}, HTTPStatus.CREATED, headers

        if method == "POST" and path == "/api/login":
            data = self.read_json()
            email = self.valid_email(data.get("email"))
            self.enforce_rate_limit(
                "login-email:" + email,
                10,
                900,
                "Слишком много попыток входа для этого email. Подожди 15 минут.",
                client_scoped=False,
            )
            password = data.get("password")
            if not isinstance(password, str) or not 1 <= len(password) <= 256:
                raise APIError(HTTPStatus.BAD_REQUEST, "Проверь email и пароль.")
            user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
            password_ok = verify_password(password, user["password_hash"]) if user else False
            if user is None:
                hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), b"biblio-login-dummy-salt", PASSWORD_ITERATIONS)
            if not password_ok:
                raise APIError(HTTPStatus.UNAUTHORIZED, "Неверный email или пароль.")
            headers = self.create_session(db, user["id"])
            return {"user": public_user(user)}, HTTPStatus.OK, headers

        if method == "POST" and path == "/api/logout":
            cookie = SimpleCookie()
            cookie.load(self.headers.get("Cookie", ""))
            morsel = cookie.get(SESSION_COOKIE)
            if morsel:
                token_hash = hashlib.sha256(morsel.value.encode("utf-8")).hexdigest()
                db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
            return {"ok": True}, HTTPStatus.OK, self.cookie_headers("", 0)

        if method == "GET" and path == "/api/my/books":
            user = self.current_user(db, required=True)
            rows = db.execute(
                "SELECT * FROM books WHERE owner_id = ? ORDER BY updated_at DESC, id DESC",
                (user["id"],),
            ).fetchall()
            return {
                "books": [book_record(db, row, include_chapters=True) for row in rows]
            }, HTTPStatus.OK, []

        if method == "POST" and path == "/api/books":
            user = self.current_user(db, required=True)
            book = self.valid_book(self.read_json())
            cursor = db.execute(
                """
                INSERT INTO books (
                    owner_id, title, author, genre, age_rating, description, cover_data, language, tags, status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user["id"],
                    book["title"],
                    book["author"],
                    book["genre"],
                    book["age_rating"],
                    book["description"],
                    book.get("cover_data", ""),
                    book["language"],
                    json.dumps(book["tags"], ensure_ascii=False),
                    book["status"],
                ),
            )
            book_id = cursor.lastrowid
            self.save_chapters(db, book_id, book["chapters"])
            row = db.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
            return {"book": book_record(db, row, include_chapters=True)}, HTTPStatus.CREATED, []

        match = re.fullmatch(r"/api/books/(\d+)", path)
        if match and method in ("PUT", "DELETE"):
            user = self.current_user(db, required=True)
            book_id = int(match.group(1))
            row = db.execute(
                "SELECT * FROM books WHERE id = ? AND owner_id = ?",
                (book_id, user["id"]),
            ).fetchone()
            if row is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Книга не найдена.")
            if method == "DELETE":
                db.execute("DELETE FROM books WHERE id = ?", (book_id,))
                return {"ok": True}, HTTPStatus.OK, []
            book = self.valid_book(self.read_json())
            db.execute(
                """
                UPDATE books
                SET title = ?, author = ?, genre = ?, age_rating = ?, description = ?,
                    cover_data = ?, language = ?, tags = ?, status = ?,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE id = ? AND owner_id = ?
                """,
                (
                    book["title"],
                    book["author"],
                    book["genre"],
                    book["age_rating"],
                    book["description"],
                    book.get("cover_data", row["cover_data"] or ""),
                    book["language"],
                    json.dumps(book["tags"], ensure_ascii=False),
                    book["status"],
                    book_id,
                    user["id"],
                ),
            )
            self.save_chapters(db, book_id, book["chapters"])
            updated = db.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
            return {"book": book_record(db, updated, include_chapters=True)}, HTTPStatus.OK, []

        if method == "POST" and path == "/api/account/email-change":
            user = self.current_user(db, required=True)
            data = self.read_json()
            new_email = self.valid_email(data.get("email"))
            current_password = data.get("current_password")
            if not isinstance(current_password, str) or not verify_password(current_password, user["password_hash"]):
                raise APIError(HTTPStatus.UNAUTHORIZED, "Текущий пароль введён неверно.")
            if new_email == user["email"].lower():
                return {"ok": True, "unchanged": True}, HTTPStatus.OK, []
            if not email_verification_enabled():
                raise APIError(HTTPStatus.SERVICE_UNAVAILABLE, "Для смены email сначала включи подтверждение почты.")
            self.enforce_rate_limit("email-change:" + new_email, 3, 3600, "Для этого адреса уже запрашивали слишком много кодов. Попробуй позже.")
            if db.execute("SELECT 1 FROM users WHERE email = ?", (new_email,)).fetchone():
                raise APIError(HTTPStatus.CONFLICT, "Не удалось изменить адрес. Проверь его и попробуй снова.")
            pending_owner = db.execute("SELECT user_id FROM pending_email_changes WHERE email = ?", (new_email,)).fetchone()
            if pending_owner and pending_owner["user_id"] != user["id"]:
                raise APIError(HTTPStatus.CONFLICT, "Не удалось изменить адрес. Проверь его и попробуй снова.")
            pending = db.execute("SELECT created_at FROM pending_email_changes WHERE user_id = ?", (user["id"],)).fetchone()
            if pending and int(time.time()) - pending["created_at"] < 60:
                raise APIError(HTTPStatus.TOO_MANY_REQUESTS, "Подожди минуту перед повторной отправкой кода.")
            code = f"{secrets.randbelow(1_000_000):06d}"
            db.execute(
                "INSERT INTO pending_email_changes (user_id,email,code_hash,expires_at,attempts,created_at) VALUES (?,?,?,?,0,?) "
                "ON CONFLICT(user_id) DO UPDATE SET email=excluded.email, code_hash=excluded.code_hash, "
                "expires_at=excluded.expires_at, attempts=0, created_at=excluded.created_at",
                (user["id"], new_email, email_code_hash(new_email, code), int(time.time()) + EMAIL_CODE_TTL, int(time.time())),
            )
            send_verification_email(new_email, user["display_name"], code)
            return {"verification_required": True, "email": new_email}, HTTPStatus.ACCEPTED, []

        if method == "POST" and path == "/api/account/email-change/verify":
            user = self.current_user(db, required=True)
            data = self.read_json()
            code = data.get("code")
            if not isinstance(code, str) or not re.fullmatch(r"\d{6}", code):
                raise APIError(HTTPStatus.BAD_REQUEST, "Введи шестизначный код из письма.")
            pending = db.execute("SELECT * FROM pending_email_changes WHERE user_id = ?", (user["id"],)).fetchone()
            now = int(time.time())
            if not pending or pending["expires_at"] < now:
                db.execute("DELETE FROM pending_email_changes WHERE user_id = ?", (user["id"],))
                db.commit()
                raise APIError(HTTPStatus.GONE, "Код истёк. Запроси смену email заново.")
            if not hmac.compare_digest(pending["code_hash"], email_code_hash(pending["email"], code)):
                changed = db.execute(
                    "UPDATE pending_email_changes SET attempts = attempts + 1 WHERE user_id = ? AND attempts < ? AND expires_at > ?",
                    (user["id"], EMAIL_CODE_MAX_ATTEMPTS, now),
                )
                db.commit()
                if changed.rowcount == 0:
                    raise APIError(HTTPStatus.TOO_MANY_REQUESTS, "Слишком много попыток. Запроси смену email заново.")
                raise APIError(HTTPStatus.UNAUTHORIZED, "Неверный код подтверждения.")
            claimed = db.execute(
                "DELETE FROM pending_email_changes WHERE user_id = ? AND code_hash = ? AND attempts < ? AND expires_at > ?",
                (user["id"], pending["code_hash"], EMAIL_CODE_MAX_ATTEMPTS, now),
            )
            if claimed.rowcount != 1:
                raise APIError(HTTPStatus.GONE, "Код уже использован или истёк. Запроси смену email заново.")
            db.execute("UPDATE users SET email = ? WHERE id = ?", (pending["email"], user["id"]))
            db.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
            headers = self.create_session(db, user["id"])
            updated = db.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
            return {"user": public_user(updated)}, HTTPStatus.OK, headers

        if method == "PATCH" and path == "/api/account":
            user = self.current_user(db, required=True)
            data = self.read_json()
            display_name = self.valid_text(data.get("display_name"), "Имя", 1, 60)
            email = self.valid_email(data.get("email"))
            bio = self.valid_text(data.get("bio", ""), "О себе", 0, 300)
            stored_avatar = user["avatar_url"] if "avatar_url" in user.keys() else ""
            submitted_avatar = data.get("avatar_url", avatar_public_url(user["id"], stored_avatar))
            avatar_url = stored_avatar if submitted_avatar == avatar_public_url(user["id"], stored_avatar) else submitted_avatar
            if not isinstance(avatar_url, str) or len(avatar_url) > 800000:
                raise APIError(HTTPStatus.BAD_REQUEST, "Изображение слишком большое. Максимум 550 КБ.")
            if avatar_url and not re.fullmatch(r"data:image/(?:png|jpeg|webp);base64,[A-Za-z0-9+/]+={0,2}", avatar_url):
                raise APIError(HTTPStatus.BAD_REQUEST, "Поддерживаются только PNG, JPG и WebP.")
            current_password = data.get("current_password", "")
            email_changed = email != user["email"].lower()
            if email_changed:
                raise APIError(HTTPStatus.CONFLICT, "Для смены адреса запроси код подтверждения через отдельную форму смены email.")
            db.execute(
                "UPDATE users SET display_name = ?, email = ?, bio = ?, avatar_url = ? WHERE id = ?",
                (display_name, email, bio, avatar_url, user["id"]),
            )
            updated = db.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
            return {"user": public_user(updated)}, HTTPStatus.OK, []

        if method == "DELETE" and path == "/api/account":
            user = self.current_user(db, required=True)
            data = self.read_json()
            current_password = data.get("current_password")
            if not isinstance(current_password, str) or not verify_password(current_password, user["password_hash"]):
                raise APIError(HTTPStatus.UNAUTHORIZED, "Текущий пароль введён неверно.")
            db.execute(
                "UPDATE chess_rooms SET black_id = NULL, black_name = '', status = 'finished', "
                "result = 'Участник удалил аккаунт.', "
                "draw_offer_by = CASE WHEN draw_offer_by = ? THEN NULL ELSE draw_offer_by END "
                "WHERE black_id = ?",
                (user["id"], user["id"]),
            )
            db.execute("DELETE FROM pending_email_verifications WHERE email = ?", (user["email"],))
            db.execute("DELETE FROM newsletter_subscribers WHERE email = ?", (user["email"],))
            db.execute("DELETE FROM users WHERE id = ?", (user["id"],))
            expired_cookie = self.cookie_headers("", 0)
            return {"ok": True}, HTTPStatus.OK, expired_cookie

        if method == "POST" and path == "/api/account/password":
            user = self.current_user(db, required=True)
            data = self.read_json()
            current = data.get("current_password")
            new_password = self.valid_password(data.get("new_password"))
            if not isinstance(current, str) or not verify_password(
                current, user["password_hash"]
            ):
                raise APIError(HTTPStatus.UNAUTHORIZED, "Текущий пароль введён неверно.")
            db.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (password_digest(new_password), user["id"]),
            )
            db.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
            headers = self.create_session(db, user["id"])
            return {"ok": True}, HTTPStatus.OK, headers

        catalog_match = re.fullmatch(
            r"/api/catalog/games(?:/([a-z0-9-]+))?(?:/(rating|presence))?", path
        )
        if catalog_match and method == "GET" and not catalog_match.group(1) and catalog_match.group(2) is None:
            user = self.current_user(db)
            now = int(time.time())
            db.execute("DELETE FROM game_catalog_presence WHERE expires_at <= ?", (now,))
            games = db.execute(
                """
                SELECT game_catalog.*,
                    COALESCE(rating_stats.rating, 0) AS rating,
                    COALESCE(rating_stats.rating_count, 0) AS rating_count,
                    (SELECT COUNT(*) FROM game_catalog_presence
                     WHERE game_slug = game_catalog.slug AND expires_at > ?) AS active_viewers,
                    (SELECT rating FROM game_catalog_ratings
                     WHERE game_slug = game_catalog.slug AND user_id = ?) AS user_rating
                FROM game_catalog
                LEFT JOIN (
                    SELECT game_slug, AVG(rating) AS rating, COUNT(*) AS rating_count
                    FROM game_catalog_ratings GROUP BY game_slug
                ) AS rating_stats ON rating_stats.game_slug = game_catalog.slug
                ORDER BY CASE WHEN slug = 'dnd' THEN 0 ELSE 1 END, title COLLATE NOCASE
                """,
                (now, user["id"] if user else None),
            ).fetchall()
            return {
                "games": [
                    game_catalog_record(
                        dict(game),
                        rating=game["rating"],
                        rating_count=game["rating_count"],
                        active_viewers=game["active_viewers"],
                        user_rating=game["user_rating"],
                    )
                    for game in games
                ]
            }, HTTPStatus.OK, []

        if catalog_match and method == "GET" and catalog_match.group(1) and catalog_match.group(2) is None:
            slug = catalog_match.group(1)
            user = self.current_user(db)
            now = int(time.time())
            db.execute("DELETE FROM game_catalog_presence WHERE expires_at <= ?", (now,))
            game = db.execute(
                """
                SELECT game_catalog.*,
                    COALESCE((SELECT AVG(rating) FROM game_catalog_ratings
                              WHERE game_slug = game_catalog.slug), 0) AS rating,
                    (SELECT COUNT(*) FROM game_catalog_ratings
                     WHERE game_slug = game_catalog.slug) AS rating_count,
                    (SELECT COUNT(*) FROM game_catalog_presence
                     WHERE game_slug = game_catalog.slug AND expires_at > ?) AS active_viewers,
                    (SELECT rating FROM game_catalog_ratings
                     WHERE game_slug = game_catalog.slug AND user_id = ?) AS user_rating
                FROM game_catalog WHERE slug = ?
                """,
                (now, user["id"] if user else None, slug),
            ).fetchone()
            if game is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Игра не найдена в каталоге.")
            rooms = db.execute(
                """
                SELECT games.*,
                    (SELECT COUNT(*) FROM game_participants WHERE game_id = games.id) AS member_count,
                    (SELECT COUNT(*) FROM game_characters WHERE game_id = games.id) AS hero_count,
                    EXISTS(SELECT 1 FROM game_participants
                           WHERE game_id = games.id AND user_id = ?) AS is_member,
                    (games.owner_id = ?) AS is_owner
                FROM games
                WHERE games.catalog_game_slug = ?
                    AND games.access = 'public'
                ORDER BY games.updated_at DESC, games.id DESC
                """,
                (
                    user["id"] if user else -1,
                    user["id"] if user else -1,
                    slug,
                ),
            ).fetchall()
            private_rooms = db.execute(
                """
                SELECT games.*,
                    (SELECT COUNT(*) FROM game_participants WHERE game_id = games.id) AS member_count,
                    (SELECT COUNT(*) FROM game_characters WHERE game_id = games.id) AS hero_count,
                    1 AS is_member,
                    1 AS is_owner
                FROM games
                WHERE games.catalog_game_slug = ?
                    AND games.access IN ('private', 'invite_only')
                    AND games.owner_id = ?
                ORDER BY games.updated_at DESC, games.id DESC
                """,
                (slug, user["id"] if user else -1),
            ).fetchall() if user else []
            return {
                "game": game_catalog_record(
                    dict(game),
                    rating=game["rating"],
                    rating_count=game["rating_count"],
                    active_viewers=game["active_viewers"],
                    user_rating=game["user_rating"],
                ),
                "rooms": [
                    game_record_row(dict(room), user_id=user["id"] if user else None)
                    for room in rooms
                ],
                "private_rooms": [
                    game_record_row(dict(room), user_id=user["id"])
                    for room in private_rooms
                ],
            }, HTTPStatus.OK, []

        if catalog_match and method == "POST" and catalog_match.group(1):
            slug, action = catalog_match.groups()
            game = db.execute("SELECT slug FROM game_catalog WHERE slug = ?", (slug,)).fetchone()
            if game is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Игра не найдена в каталоге.")
            data = self.read_json()
            if action == "rating":
                user = self.current_user(db, required=True)
                rating = data.get("rating")
                if isinstance(rating, bool) or not isinstance(rating, int) or not 1 <= rating <= 5:
                    raise APIError(HTTPStatus.BAD_REQUEST, "Оценка должна быть от 1 до 5.")
                db.execute(
                    """
                    INSERT INTO game_catalog_ratings (game_slug, user_id, rating)
                    VALUES (?, ?, ?)
                    ON CONFLICT(game_slug, user_id) DO UPDATE SET
                        rating = excluded.rating,
                        created_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                    """,
                    (slug, user["id"], rating),
                )
                summary = db.execute(
                    "SELECT ROUND(AVG(rating), 1) AS rating, COUNT(*) AS rating_count "
                    "FROM game_catalog_ratings WHERE game_slug = ?",
                    (slug,),
                ).fetchone()
                return {
                    "rating": summary["rating"],
                    "rating_count": summary["rating_count"],
                    "user_rating": rating,
                }, HTTPStatus.OK, []
            if action == "presence":
                viewer_token = data.get("viewer_token")
                if not isinstance(viewer_token, str) or not re.fullmatch(
                    r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}",
                    viewer_token,
                    re.IGNORECASE,
                ):
                    raise APIError(HTTPStatus.BAD_REQUEST, "Не удалось подтвердить присутствие.")
                now = int(time.time())
                db.execute("DELETE FROM game_catalog_presence WHERE expires_at <= ?", (now,))
                db.execute(
                    """
                    INSERT INTO game_catalog_presence (game_slug, viewer_token, expires_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(game_slug, viewer_token) DO UPDATE SET expires_at = excluded.expires_at
                    """,
                    (slug, viewer_token, now + GAME_CATALOG_PRESENCE_SECONDS),
                )
                count = db.execute(
                    "SELECT COUNT(*) AS total FROM game_catalog_presence "
                    "WHERE game_slug = ? AND expires_at > ?",
                    (slug, now),
                ).fetchone()["total"]
                return {"active_viewers": count}, HTTPStatus.OK, []

        if method == "POST" and path == "/api/games/enter":
            user = self.current_user(db, required=True)
            payload = self.read_json()
            code = str(payload.get("code") or "").strip().upper()
            owner_name = self.valid_text(payload.get("owner_name"), "Ник владельца", 1, 60)
            owner_name_key = normalize_game_owner_name(owner_name)
            matches = db.execute(
                """
                SELECT games.*, users.display_name AS owner_name
                FROM games
                JOIN users ON users.id = games.owner_id
                WHERE games.access IN ('private', 'invite_only')
                    AND games.join_code = ?
                """,
                (code,),
            ).fetchall()
            matches = [
                game for game in matches
                if normalize_game_owner_name(game["owner_name"]) == owner_name_key
            ]
            if len(matches) != 1:
                raise APIError(HTTPStatus.NOT_FOUND, "Комната с таким кодом и ником владельца не найдена.")
            game = matches[0]
            db.execute(
                """
                INSERT INTO game_participants (game_id, user_id, role, status, joined_at)
                VALUES (?, ?, 'player', 'active', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
                ON CONFLICT(game_id, user_id) DO NOTHING
                """,
                (game["id"], user["id"]),
            )
            return {
                "game_id": game["id"],
                "catalog_game_slug": game["catalog_game_slug"] or "",
            }, HTTPStatus.OK, []

        if method == "GET" and path == "/api/games":
            user = self.current_user(db)
            visible_games = db.execute(
                "SELECT * FROM games WHERE access = 'public' ORDER BY updated_at DESC, id DESC"
            ).fetchall()
            result = []
            for game in visible_games:
                member_count = db.execute(
                    "SELECT COUNT(*) AS total FROM game_participants WHERE game_id = ?",
                    (game["id"],),
                ).fetchone()["total"]
                hero_count = db.execute(
                    "SELECT COUNT(*) AS total FROM game_characters WHERE game_id = ?",
                    (game["id"],),
                ).fetchone()["total"]
                is_owner = user is not None and game["owner_id"] == user["id"]
                is_member = user is not None and bool(
                    db.execute(
                        "SELECT 1 FROM game_participants WHERE game_id = ? AND user_id = ?",
                        (game["id"], user["id"]),
                    ).fetchone()
                )
                result.append(game_record_row({
                    "id": game["id"],
                    "owner_id": game["owner_id"],
                    "name": game["name"],
                    "title": game["title"] or game["name"],
                    "room_name": game["room_name"] or game["name"],
                    "catalog_game_slug": game["catalog_game_slug"],
                    "description": game["description"],
                    "access": game["access"],
                    "join_code": game["join_code"],
                    "combat": json.loads(game["combat_state"] or "{}") or None,
                    "created_at": game["created_at"],
                    "updated_at": game["updated_at"],
                    "member_count": member_count,
                    "hero_count": hero_count,
                    "is_member": is_member,
                    "is_owner": is_owner,
                }, user_id=user["id"] if user else None))
            return {"games": result}, HTTPStatus.OK, []

        game_match = re.fullmatch(r"/api/games/(\d+)", path)
        if method == "DELETE" and game_match:
            user = self.current_user(db, required=True)
            game_id = int(game_match.group(1))
            game = db.execute("SELECT owner_id FROM games WHERE id = ?", (game_id,)).fetchone()
            if game is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Комната не найдена.")
            if game["owner_id"] != user["id"]:
                raise APIError(HTTPStatus.FORBIDDEN, "Удалить комнату может только её создатель.")
            db.execute("DELETE FROM games WHERE id = ?", (game_id,))
            return {"ok": True}, HTTPStatus.OK, []

        if method == "GET" and game_match:
            user = self.current_user(db)
            game_id = int(game_match.group(1))
            game = db.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
            if game is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Комната не найдена.")
            is_owner = user is not None and game["owner_id"] == user["id"]
            is_member = user is not None and bool(db.execute(
                "SELECT 1 FROM game_participants WHERE game_id = ? AND user_id = ?",
                (game_id, user["id"]),
            ).fetchone())
            if game["access"] != "public" and (
                user is None
                or (not is_owner and not is_member)
            ):
                raise APIError(HTTPStatus.FORBIDDEN, "У тебя нет доступа к этой комнате.")
            members = db.execute(
                "SELECT * FROM game_participants WHERE game_id = ? ORDER BY joined_at DESC, id DESC",
                (game_id,),
            ).fetchall()
            characters = db.execute(
                "SELECT * FROM game_characters WHERE game_id = ? ORDER BY level DESC, xp DESC, name ASC",
                (game_id,),
            ).fetchall()
            sessions = db.execute(
                "SELECT * FROM game_sessions WHERE game_id = ? ORDER BY created_at DESC, id DESC",
                (game_id,),
            ).fetchall()
            game_payload = game_record_row({
                "id": game["id"],
                "owner_id": game["owner_id"],
                "name": game["name"],
                "title": game["title"] or game["name"],
                "room_name": game["room_name"] or game["name"],
                "catalog_game_slug": game["catalog_game_slug"],
                "game_mode": game["game_mode"] or "gm",
                "scenario_id": game["scenario_id"] or "ashfall",
                "story_state": game["story_state"] or "{}",
                "combat": game["combat_state"] or None,
                "description": game["description"],
                "access": game["access"],
                "join_code": game["join_code"],
                "created_at": game["created_at"],
                "updated_at": game["updated_at"],
                "member_count": len(members),
                "hero_count": len(characters),
                "is_member": is_member,
                "is_owner": is_owner,
                "participants": [{
                    "id": member["id"],
                    "game_id": member["game_id"],
                    "user_id": member["user_id"],
                    "role": member["role"],
                    "status": member["status"],
                    "joined_at": member["joined_at"],
                } for member in members],
                "heroes": [game_character_record(dict(character)) for character in characters],
                "sessions": [{
                    "id": session["id"],
                    "game_id": session["game_id"],
                    "user_id": session["user_id"],
                    "title": session["title"],
                    "xp_awarded": session["xp_awarded"],
                    "notes": session["notes"],
                    "created_at": session["created_at"],
                } for session in sessions],
            }, user_id=user["id"] if user else None)
            return {
                "game": game_payload,
                "members": [{
                    "id": member["id"],
                    "game_id": member["game_id"],
                    "user_id": member["user_id"],
                    "role": member["role"],
                    "status": member["status"],
                    "joined_at": member["joined_at"],
                } for member in members],
                "heroes": [game_character_record(dict(character)) for character in characters],
                "sessions": [{
                    "id": session["id"],
                    "game_id": session["game_id"],
                    "user_id": session["user_id"],
                    "title": session["title"],
                    "xp_awarded": session["xp_awarded"],
                    "notes": session["notes"],
                    "created_at": session["created_at"],
                } for session in sessions],
            }, HTTPStatus.OK, []

        if method == "GET" and path == "/api/my/games":
            user = self.current_user(db, required=True)
            games = db.execute(
                "SELECT * FROM games WHERE owner_id = ? OR id IN (SELECT game_id FROM game_participants WHERE user_id = ?) ORDER BY updated_at DESC, id DESC",
                (user["id"], user["id"]),
            ).fetchall()
            return {"games": [game_record_row({
                "id": game["id"],
                "owner_id": game["owner_id"],
                "name": game["name"],
                "title": game["title"] or game["name"],
                "room_name": game["room_name"] or game["name"],
                "catalog_game_slug": game["catalog_game_slug"],
                "game_mode": game["game_mode"],
                "scenario_id": game["scenario_id"],
                "story_state": game["story_state"],
                "description": game["description"],
                "access": game["access"],
                "join_code": game["join_code"],
                "created_at": game["created_at"],
                "updated_at": game["updated_at"],
                "member_count": db.execute("SELECT COUNT(*) AS total FROM game_participants WHERE game_id = ?", (game["id"],)).fetchone()["total"],
                "hero_count": db.execute("SELECT COUNT(*) AS total FROM game_characters WHERE game_id = ?", (game["id"],)).fetchone()["total"],
                "is_member": True,
                "is_owner": game["owner_id"] == user["id"],
            }, user_id=user["id"]) for game in games]}, HTTPStatus.OK, []

        if method == "POST" and path == "/api/games":
            user = self.current_user(db, required=True)
            data = self.read_json()
            name = self.valid_text(data.get("name") or data.get("title") or data.get("room_name"), "Название комнаты", 1, 80)
            description = self.valid_text(data.get("description", ""), "Описание", 0, 500)
            access = normalize_game_access(data.get("access", "public"))
            join_code = str(data.get("join_code") or "").strip().upper()
            catalog_game_slug = data.get("catalog_game_slug")
            game_mode, scenario_id, story_state = normalize_dnd_game_setup(data, catalog_game_slug)
            if game_mode == "solo":
                access = "private"
            if catalog_game_slug is not None:
                if not isinstance(catalog_game_slug, str) or db.execute(
                    "SELECT 1 FROM game_catalog WHERE slug = ?", (catalog_game_slug,)
                ).fetchone() is None:
                    raise APIError(HTTPStatus.BAD_REQUEST, "Игра не найдена в каталоге.")
            if access in {"private", "invite_only"} and not join_code:
                join_code = secrets.token_hex(16).upper()
            if access in {"private", "invite_only"} and not re.fullmatch(r"[A-Z0-9-]{8,32}", join_code):
                raise APIError(HTTPStatus.BAD_REQUEST, "Код доступа должен содержать 8–32 символа из латиницы, цифр и тире.")
            cursor = db.execute(
                "INSERT INTO games (owner_id, name, title, room_name, description, access, join_code, catalog_game_slug, game_mode, scenario_id, story_state) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (user["id"], name, name, name, description, access, join_code, catalog_game_slug, game_mode, scenario_id, json.dumps(story_state, ensure_ascii=False)),
            )
            game_id = cursor.lastrowid
            db.execute(
                "INSERT INTO game_participants (game_id, user_id, role, status, joined_at) VALUES (?, ?, 'owner', 'active', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))",
                (game_id, user["id"]),
            )
            game = db.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
            return {"game": game_record_row({
                "id": game["id"],
                "owner_id": game["owner_id"],
                "name": game["name"],
                "title": game["title"] or game["name"],
                "room_name": game["room_name"] or game["name"],
                "catalog_game_slug": game["catalog_game_slug"],
                "game_mode": game["game_mode"],
                "scenario_id": game["scenario_id"],
                "story_state": game["story_state"],
                "description": game["description"],
                "access": game["access"],
                "join_code": game["join_code"],
                "created_at": game["created_at"],
                "updated_at": game["updated_at"],
                "member_count": 1,
                "hero_count": 0,
                "is_member": True,
                "is_owner": True,
            }, user_id=user["id"])}, HTTPStatus.CREATED, []

        character_match = re.fullmatch(r"/api/games/(\d+)/characters/(\d+)", path)
        if method == "PATCH" and character_match:
            user = self.current_user(db, required=True)
            game_id, target_user_id = map(int, character_match.groups())
            game = db.execute("SELECT owner_id FROM games WHERE id = ?", (game_id,)).fetchone()
            if game is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Комната не найдена.")
            if game["owner_id"] != user["id"] and target_user_id != user["id"]:
                raise APIError(HTTPStatus.FORBIDDEN, "Изменять лист героя может сам игрок или ведущий.")
            character = db.execute(
                "SELECT * FROM game_characters WHERE game_id = ? AND user_id = ?",
                (game_id, target_user_id),
            ).fetchone()
            if character is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Герой участника не найден.")
            payload = self.read_json()
            if game["owner_id"] != user["id"] and set(payload) - {"inventory", "spells"}:
                raise APIError(HTTPStatus.FORBIDDEN, "Игрок может менять только свой инвентарь и список заклинаний.")
            stats = game_character_stats(payload, dict(character))
            loadout = game_character_loadout(payload, dict(character))
            spell_slots = game_character_spell_slots(payload, dict(character))
            db.execute(
                """
                UPDATE game_characters
                SET strength = ?, dexterity = ?, constitution = ?, intelligence = ?,
                    wisdom = ?, charisma = ?, hp = ?, max_hp = ?, armor_class = ?,
                    inventory = ?, spells = ?, spell_slots_max = ?, spell_slots = ?,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE game_id = ? AND user_id = ?
                """,
                (*stats.values(), json.dumps(loadout["inventory"], ensure_ascii=False),
                 json.dumps(loadout["spells"], ensure_ascii=False),
                 json.dumps(spell_slots["spell_slots_max"]), json.dumps(spell_slots["spell_slots"]), game_id, target_user_id),
            )
            updated_character = db.execute(
                "SELECT * FROM game_characters WHERE game_id = ? AND user_id = ?",
                (game_id, target_user_id),
            ).fetchone()
            return {"character": game_character_record(dict(updated_character))}, HTTPStatus.OK, []

        game_action_match = re.fullmatch(r"/api/games/(\d+)/(join|leave|characters|heroes|sessions|xp|join-code|combat)", path)
        if method in {"POST", "DELETE"} and game_action_match:
            user = self.current_user(db, required=True)
            game = db.execute("SELECT * FROM games WHERE id = ?", (int(game_action_match.group(1)),)).fetchone()
            if game is None:
                raise APIError(HTTPStatus.NOT_FOUND, "Комната не найдена.")
            game_id = game["id"]
            action = game_action_match.group(2)
            if action == "combat":
                if game["owner_id"] != user["id"]:
                    raise APIError(HTTPStatus.FORBIDDEN, "Управлять боем может только ведущий.")
                payload = self.read_json()
                heroes = [dict(row) for row in db.execute("SELECT * FROM game_characters WHERE game_id = ?", (game_id,)).fetchall()]
                existing_combat = json.loads(game["combat_state"] or "{}")
                combat = game_combat_transition(str(payload.get("action") or ""), payload, heroes, existing_combat)
                if combat and payload.get("action") in ("damage", "heal"):
                    for fighter in combat.get("combatants", []):
                        if fighter.get("kind") == "hero" and fighter.get("hp") is not None:
                            db.execute(
                                "UPDATE game_characters SET hp = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE game_id = ? AND user_id = ?",
                                (fighter["hp"], game_id, fighter["user_id"]),
                            )
                db.execute(
                    "UPDATE games SET combat_state = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
                    (json.dumps(combat or {}, ensure_ascii=False), game_id),
                )
                return {"combat": combat}, HTTPStatus.OK, []
            if action == "join-code":
                if game["owner_id"] != user["id"]:
                    raise APIError(HTTPStatus.FORBIDDEN, "Только владелец комнаты может менять код доступа.")
                payload = self.read_json()
                requested = str(payload.get("join_code") or payload.get("code") or "").strip().upper()
                access = normalize_game_access(game["access"])
                if access == "public":
                    new_code = ""
                elif requested:
                    if not re.fullmatch(r"[A-Z0-9-]{8,32}", requested):
                        raise APIError(HTTPStatus.BAD_REQUEST, "Код доступа должен содержать 8–32 символа из латиницы, цифр и тире.")
                    new_code = requested
                else:
                    new_code = secrets.token_hex(16).upper()
                db.execute(
                    "UPDATE games SET join_code = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
                    (new_code, game_id),
                )
                refreshed = db.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
                return {"game": game_record_row({
                    "id": refreshed["id"],
                    "owner_id": refreshed["owner_id"],
                    "name": refreshed["name"],
                    "title": refreshed["title"] or refreshed["name"],
                    "room_name": refreshed["room_name"] or refreshed["name"],
                    "description": refreshed["description"],
                    "access": refreshed["access"],
                    "join_code": refreshed["join_code"],
                    "created_at": refreshed["created_at"],
                    "updated_at": refreshed["updated_at"],
                    "member_count": db.execute("SELECT COUNT(*) AS count FROM game_participants WHERE game_id = ?", (game_id,)).fetchone()["count"],
                    "hero_count": db.execute("SELECT COUNT(*) AS count FROM game_characters WHERE game_id = ?", (game_id,)).fetchone()["count"],
                    "is_member": True,
                    "is_owner": True,
                }, user_id=user["id"])}, HTTPStatus.OK, []
            if action == "join":
                existing = db.execute(
                    "SELECT 1 FROM game_participants WHERE game_id = ? AND user_id = ?",
                    (game_id, user["id"]),
                ).fetchone()
                if existing is not None:
                    return {"ok": True, "joined": True}, HTTPStatus.OK, []
                if game["access"] in {"private", "invite_only"}:
                    payload = self.read_json()
                    supplied = str(payload.get("code") or payload.get("join_code") or "").strip().upper()
                    required = str(game["join_code"] or "").strip().upper()
                    owner_name = self.valid_text(payload.get("owner_name"), "Ник владельца", 1, 60)
                    owner = db.execute(
                        "SELECT display_name FROM users WHERE id = ?",
                        (game["owner_id"],),
                    ).fetchone()
                    if (
                        not required
                        or len(supplied) > 32
                        or not hmac.compare_digest(supplied.encode("utf-8"), required.encode("utf-8"))
                        or owner is None
                        or normalize_game_owner_name(owner["display_name"])
                        != normalize_game_owner_name(owner_name)
                    ):
                        raise APIError(HTTPStatus.FORBIDDEN, "Неверный код доступа к комнате.")
                db.execute(
                    "INSERT INTO game_participants (game_id, user_id, role, status, joined_at) VALUES (?, ?, 'player', 'active', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))",
                    (game_id, user["id"]),
                )
                return {"ok": True, "joined": True}, HTTPStatus.OK, []
            if action == "leave":
                if game["owner_id"] == user["id"]:
                    raise APIError(HTTPStatus.FORBIDDEN, "Владелец комнаты не может её покинуть.")
                db.execute(
                    "DELETE FROM game_participants WHERE game_id = ? AND user_id = ?",
                    (game_id, user["id"]),
                )
                db.execute("DELETE FROM game_characters WHERE game_id = ? AND user_id = ?", (game_id, user["id"]))
                return {"ok": True}, HTTPStatus.OK, []
            if action in {"characters", "heroes"}:
                if game["owner_id"] == user["id"] and game["game_mode"] != "solo":
                    raise APIError(HTTPStatus.FORBIDDEN, "Ведущий не создаёт персонажа в своей комнате.")
                participant = db.execute(
                    "SELECT 1 FROM game_participants WHERE game_id = ? AND user_id = ?",
                    (game_id, user["id"]),
                ).fetchone()
                if participant is None:
                    raise APIError(HTTPStatus.FORBIDDEN, "Сначала вступи в комнату.")
                payload = self.read_json()
                name = self.valid_text(payload.get("name") or payload.get("hero_name"), "Имя героя", 1, 80)
                race = validate_dnd_race(payload.get("race"))
                existing = db.execute(
                    "SELECT * FROM game_characters WHERE game_id = ? AND user_id = ?",
                    (game_id, user["id"]),
                ).fetchone()
                if existing is None:
                    stats = generate_random_character_stats()
                    cursor = db.execute(
                        """
                        INSERT INTO game_characters (
                            game_id, user_id, name, class_name, archetype, race, level, xp,
                            strength, dexterity, constitution, intelligence, wisdom, charisma,
                            hp, max_hp, armor_class, created_at, updated_at
                        ) VALUES (?, ?, ?, '', '', ?, 1, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                            strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                            strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
                        """,
                        (game_id, user["id"], name, race, *stats.values()),
                    )
                    character = db.execute("SELECT * FROM game_characters WHERE id = ?", (cursor.lastrowid,)).fetchone()
                else:
                    db.execute(
                        "UPDATE game_characters SET name = ?, race = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
                        (name, race, existing["id"]),
                    )
                    character = db.execute("SELECT * FROM game_characters WHERE id = ?", (existing["id"],)).fetchone()
                return {"character": game_character_record(dict(character))}, HTTPStatus.CREATED, []
            if action == "sessions":
                if game["owner_id"] != user["id"]:
                    raise APIError(HTTPStatus.FORBIDDEN, "Только ведущий может вести сессию.")
                payload = self.read_json()
                title = self.valid_text(payload.get("title") or "Сессия", "Название сессии", 1, 120)
                try:
                    xp_awarded = int(payload.get("xp_awarded", 100) or 0)
                except (TypeError, ValueError):
                    raise APIError(HTTPStatus.BAD_REQUEST, "XP должно быть целым числом.")
                if not 0 <= xp_awarded <= 5000:
                    raise APIError(HTTPStatus.BAD_REQUEST, "XP за сессию должно быть от 0 до 5000.")
                target_user_id = payload.get("user_id")
                if target_user_id in (None, ""):
                    raise APIError(HTTPStatus.BAD_REQUEST, "Выбери участника с персонажем.")
                try:
                    target_user_id = int(target_user_id)
                except (TypeError, ValueError):
                    raise APIError(HTTPStatus.BAD_REQUEST, "Участник не найден.")
                note = self.valid_text(payload.get("notes", ""), "Заметки", 0, 500)
                participant = db.execute(
                    "SELECT 1 FROM game_participants WHERE game_id = ? AND user_id = ?",
                    (game_id, target_user_id),
                ).fetchone()
                if participant is None and game["owner_id"] != target_user_id:
                    raise APIError(HTTPStatus.NOT_FOUND, "Участник комнаты не найден.")
                character = None
                if xp_awarded > 0:
                    character = db.execute(
                        "SELECT * FROM game_characters WHERE game_id = ? AND user_id = ?",
                        (game_id, target_user_id),
                    ).fetchone()
                    if character is None:
                        raise APIError(HTTPStatus.NOT_FOUND, "Герой участника не найден.")
                cursor = db.execute(
                    "INSERT INTO game_sessions (game_id, host_user_id, user_id, title, xp_awarded, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))",
                    (game_id, user["id"], target_user_id, title, xp_awarded, note),
                )
                session_id = cursor.lastrowid
                if xp_awarded > 0:
                    new_xp = int(character["xp"]) + xp_awarded
                    db.execute(
                        "UPDATE game_characters SET xp = ?, level = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
                        (new_xp, calculate_character_level(new_xp), character["id"]),
                    )
                    db.execute(
                        "INSERT INTO xp_history (game_id, user_id, amount, reason, created_at) VALUES (?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))",
                        (game_id, target_user_id, xp_awarded, title),
                    )
                session = db.execute("SELECT * FROM game_sessions WHERE id = ?", (session_id,)).fetchone()
                return {"session": {
                    "id": session["id"],
                    "game_id": session["game_id"],
                    "user_id": session["user_id"],
                    "title": session["title"],
                    "xp_awarded": session["xp_awarded"],
                    "notes": session["notes"],
                    "created_at": session["created_at"],
                }}, HTTPStatus.CREATED, []
            if action == "xp":
                if game["owner_id"] != user["id"]:
                    raise APIError(HTTPStatus.FORBIDDEN, "Только ведущий может выдавать XP.")
                payload = self.read_json()
                target_user_id = int(payload.get("user_id"))
                try:
                    amount = int(payload.get("amount", 0) or 0)
                except (TypeError, ValueError):
                    raise APIError(HTTPStatus.BAD_REQUEST, "XP должно быть целым числом.")
                if not 1 <= amount <= 5000:
                    raise APIError(HTTPStatus.BAD_REQUEST, "Награда должна быть от 1 до 5000 XP.")
                reason = self.valid_text(payload.get("reason", "Награда"), "Причина", 0, 200)
                character = db.execute(
                    "SELECT * FROM game_characters WHERE game_id = ? AND user_id = ?",
                    (game_id, target_user_id),
                ).fetchone()
                if character is None:
                    raise APIError(HTTPStatus.NOT_FOUND, "Герой участника не найден.")
                new_xp = int(character["xp"]) + amount
                db.execute(
                    "UPDATE game_characters SET xp = ?, level = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
                    (new_xp, calculate_character_level(new_xp), character["id"]),
                )
                db.execute(
                    "INSERT INTO xp_history (game_id, user_id, amount, reason, created_at) VALUES (?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))",
                    (game_id, target_user_id, amount, reason),
                )
                return {"ok": True, "xp": new_xp}, HTTPStatus.OK, []

        raise APIError(HTTPStatus.NOT_FOUND, "Маршрут не найден.")

    def create_session(self, db, user_id):
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        expires_at = int(time.time()) + SESSION_SECONDS
        db.execute("DELETE FROM sessions WHERE expires_at <= ?", (int(time.time()),))
        db.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            (token_hash, user_id, expires_at),
        )
        return self.cookie_headers(token, SESSION_SECONDS)

    @staticmethod
    def valid_text(value, label, minimum, maximum):
        if not isinstance(value, str):
            raise APIError(HTTPStatus.BAD_REQUEST, f"Заполни поле «{label}».")
        value = value.strip()
        if not minimum <= len(value) <= maximum:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                f"Поле «{label}» должно содержать от {minimum} до {maximum} символов.",
            )
        return value

    @staticmethod
    def valid_email(value):
        if not isinstance(value, str):
            raise APIError(HTTPStatus.BAD_REQUEST, "Укажи корректный email.")
        email = value.strip().lower()
        if len(email) > 254 or not EMAIL_RE.fullmatch(email):
            raise APIError(HTTPStatus.BAD_REQUEST, "Укажи корректный email.")
        return email

    @staticmethod
    def valid_password(value):
        if not isinstance(value, str) or not 8 <= len(value) <= 256:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "Пароль должен содержать от 8 до 256 символов.",
            )
        return value

    def valid_book(self, data):
        title = self.valid_text(data.get("title"), "Название", 1, 160)
        author = self.valid_text(data.get("author"), "Автор", 1, 120)
        genre = self.valid_text(data.get("genre"), "Жанр", 1, 60)
        age_rating = self.valid_text(data.get("age_rating"), "Возрастной рейтинг", 1, 10)
        description = data.get("description", "")
        if not isinstance(description, str) or len(description) > 5000:
            raise APIError(
                HTTPStatus.BAD_REQUEST, "Описание не должно превышать 5000 символов."
            )
        description = description.strip()
        language = self.valid_text(
            data.get("language", "Русский"), "Язык", 1, 40
        )
        tags = data.get("tags", [])
        if isinstance(tags, str):
            tags = tags.split(",")
        if not isinstance(tags, list) or len(tags) > 20:
            raise APIError(HTTPStatus.BAD_REQUEST, "Укажи не более 20 тегов.")
        clean_tags = []
        for tag in tags:
            clean_tag = self.valid_text(tag, "Тег", 1, 30)
            if clean_tag.casefold() not in {item.casefold() for item in clean_tags}:
                clean_tags.append(clean_tag)
        status = data.get("status")
        if status not in ("draft", "published"):
            raise APIError(HTTPStatus.BAD_REQUEST, "Выбери черновик или публикацию.")
        cover_data = data.get("cover_data")
        if cover_data is not None and cover_data != "":
            if (
                not isinstance(cover_data, str)
                or len(cover_data) > 560000
                or not re.fullmatch(
                    r"data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/]+={0,2}",
                    cover_data,
                )
            ):
                raise APIError(HTTPStatus.BAD_REQUEST, "Обложка должна быть изображением JPG, PNG или WebP до 400 КБ.")
            try:
                raw_cover = base64.b64decode(cover_data.split(",", 1)[1], validate=True)
            except (ValueError, TypeError, binascii.Error):
                raise APIError(HTTPStatus.BAD_REQUEST, "Файл обложки повреждён.")
            if not raw_cover or len(raw_cover) > 410000:
                raise APIError(HTTPStatus.BAD_REQUEST, "Размер обложки не должен превышать 400 КБ.")
            declared_mime = cover_data.split(";", 1)[0][5:]
            cover_data = make_photo_thumbnail(raw_cover, declared_mime)
            if not cover_data:
                raise APIError(HTTPStatus.BAD_REQUEST, "Файл обложки не является корректным изображением или имеет слишком большое разрешение.")
        elif cover_data is not None:
            cover_data = ""
        chapters = data.get("chapters", [])
        if not isinstance(chapters, list) or len(chapters) > 100:
            raise APIError(HTTPStatus.BAD_REQUEST, "В книге может быть не более 100 глав.")
        valid_chapters = []
        total_content_length = 0
        for index, chapter in enumerate(chapters):
            if not isinstance(chapter, dict):
                raise APIError(HTTPStatus.BAD_REQUEST, "Проверь список глав.")
            chapter_title = self.valid_text(
                chapter.get("title"), f"Название главы {index + 1}", 1, 160
            )
            content = chapter.get("content", "")
            if not isinstance(content, str) or len(content) > 200_000:
                raise APIError(
                    HTTPStatus.BAD_REQUEST, "Текст главы не должен превышать 200 000 символов."
                )
            total_content_length += len(content)
            if total_content_length > 1_500_000:
                raise APIError(
                    HTTPStatus.BAD_REQUEST, "Общий размер текста глав слишком большой."
                )
            valid_chapters.append({"title": chapter_title, "content": content})
        if status == "published":
            if not any(chapter["content"].strip() for chapter in valid_chapters):
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "Добавь хотя бы одну главу с текстом, чтобы опубликовать книгу.",
                )
            if any(not chapter["content"].strip() for chapter in valid_chapters):
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "Заполни или удали пустые главы перед публикацией.",
                )
        result = {
            "title": title,
            "author": author,
            "genre": genre,
            "age_rating": age_rating,
            "description": description,
            "language": language,
            "tags": clean_tags,
            "status": status,
            "chapters": valid_chapters,
        }
        if cover_data is not None:
            result["cover_data"] = cover_data
        return result

    @staticmethod
    def save_chapters(db, book_id, chapters):
        db.execute("DELETE FROM chapters WHERE book_id = ?", (book_id,))
        db.executemany(
            "INSERT INTO chapters (book_id, position, title, content) VALUES (?, ?, ?, ?)",
            [
                (book_id, position, chapter["title"], chapter["content"])
                for position, chapter in enumerate(chapters, start=1)
            ],
        )
        total_characters = sum(len(chapter["content"]) for chapter in chapters)
        pages = (total_characters + 1799) // 1800
        db.execute("UPDATE books SET page_count = ? WHERE id = ?", (pages, book_id))

    def serve_static(self, request_path):
        parsed_request = urlsplit(request_path)
        path = unquote(parsed_request.path)
        if path in ("", "/"):
            path = "/index.html"
        if path.rstrip("/") == "/games/bunker-online/play":
            candidate = ROOT / "games" / "bunker-online.html"
        else:
            candidate = (ROOT / path.lstrip("/")).resolve()
        if not candidate.is_file() and (
            path.rstrip("/") in {
                "/catalog",
                "/authors",
                "/club",
                "/games",
                "/library",
                "/settings",
                "/community",
                "/messages",
                "/photographers",
                "/photographers/create",
                "/admin",
                "/search",
                "/achievements",
            }
            or re.fullmatch(r"/games/[a-z0-9-]+(?:/play)?/?", path)
            or re.fullmatch(r"/users/\d+/?", path)
        ):
            candidate = ROOT / "index.html"
        if not candidate.is_relative_to(ROOT) or not candidate.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if any(part.startswith(".") for part in candidate.relative_to(ROOT).parts):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if candidate.suffix not in {".html", ".css", ".js", ".svg"}:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        content_type = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".svg": "image/svg+xml",
        }.get(candidate.suffix, "application/octet-stream")
        body = candidate.read_bytes()
        body, compressed = self.encode_response_body(body)
        request_query = parsed_request.query
        is_versioned_asset = candidate.suffix in {".css", ".js", ".svg"} and bool(
            re.search(r"(?:^|&)v=[A-Za-z0-9._-]+(?:&|$)", request_query)
        )
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Vary", "Accept-Encoding")
        if compressed:
            self.send_header("Content-Encoding", "gzip")
        self.send_header(
            "Cache-Control",
            "public, max-age=31536000, immutable" if is_versioned_asset else "no-cache",
        )
        self.end_headers()
        if not getattr(self, "_head_request", False):
            self.wfile.write(body)


def main():
    initialize_db()
    host = os.environ.get("BIBLIO_HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer((host, port), BiblioHandler)
    print(f"Biblio is running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Biblio.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
