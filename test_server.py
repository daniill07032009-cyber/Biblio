import base64
import datetime
import io
import gzip
import http.cookiejar
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace

from bunker_online_api import bunker_reveal_card
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPCookieProcessor, Request, build_opener

import server
import mongomock
from PIL import Image


def make_test_photo_data():
    source = Image.new("RGB", (32, 24), (46, 92, 130))
    encoded = io.BytesIO()
    source.save(encoded, format="PNG")
    raw = encoded.getvalue()
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii"), raw


class BiblioServerTests(unittest.TestCase):
    def setUp(self):
        server._RATE_LIMITS.clear()
        self.temp_dir = tempfile.TemporaryDirectory()
        server.DATABASE_PATH = Path(self.temp_dir.name) / "test.sqlite3"
        server.initialize_db()
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.BiblioHandler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.httpd.server_port}"
        self.cookies = http.cookiejar.CookieJar()
        self.client = build_opener(HTTPCookieProcessor(self.cookies))

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join()
        self.temp_dir.cleanup()

    def request(self, method, path, payload=None, headers=None):
        body = json.dumps(payload).encode() if payload is not None else None
        request_headers = {"Content-Type": "application/json"} if body else {}
        request_headers.update(headers or {})
        request = Request(
            self.base_url + path,
            data=body,
            method=method,
            headers=request_headers,
        )
        try:
            response = self.client.open(request)
        except HTTPError as error:
            status, result = error.code, json.loads(error.read())
            error.close()
            return status, result
        return response.status, json.loads(response.read())

    def register(self, email="reader@example.com"):
        status, result = self.request(
            "POST",
            "/api/register",
            {"email": email, "display_name": "Книжный читатель", "password": "secure-pass-123"},
        )
        self.assertEqual(status, 201)
        return result["user"]

    def test_static_assets_use_gzip_and_http11_keep_alive(self):
        request = Request(
            self.base_url + "/script.js?v=1",
            headers={"Accept-Encoding": "gzip"},
        )
        with self.client.open(request) as response:
            self.assertEqual(response.version, 11)
            self.assertEqual(response.headers.get("Content-Encoding"), "gzip")
            self.assertIn("immutable", response.headers.get("Cache-Control", ""))
            decoded = gzip.decompress(response.read()).decode("utf-8")
        self.assertIn("async function api(", decoded)

    def test_registration_login_and_account_password_change(self):
        user = self.register()
        self.assertEqual(user["email"], "reader@example.com")
        status, result = self.request(
            "POST",
            "/api/login",
            {"email": "reader@example.com", "password": "wrong-password"},
        )
        self.assertEqual(status, 401)

        self.request(
            "POST",
            "/api/logout",
            {},
        )
        status, result = self.request(
            "POST",
            "/api/login",
            {"email": "READER@example.com", "password": "secure-pass-123"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["user"]["id"], user["id"])
        status, result = self.request(
            "POST",
            "/api/account/password",
            {"current_password": "secure-pass-123", "new_password": "another-pass-456"},
        )
        self.assertEqual(status, 200)
        status, _ = self.request(
            "POST",
            "/api/login",
            {"email": "reader@example.com", "password": "another-pass-456"},
        )
        self.assertEqual(status, 200)

    def test_registered_account_stats_counts_real_users(self):
        self.register("first-stats@example.com")
        self.request("POST", "/api/logout", {})
        self.register("second-stats@example.com")
        request = Request(self.base_url + "/api/stats")
        with self.client.open(request) as response:
            status = response.status
            cache_control = response.headers.get("Cache-Control")
            result = json.loads(response.read())
        self.assertEqual(status, 200)
        self.assertEqual(result["registered_accounts"], 2)
        self.assertEqual(
            cache_control,
            "public, max-age=10, stale-while-revalidate=20",
        )

    def test_draft_is_private_and_published_book_is_public(self):
        self.register()
        draft = {
            "title": "Черновик истории",
            "author": "Автор",
            "genre": "Романы",
            "age_rating": "12+",
            "description": "Пока только автор может это увидеть.",
            "status": "draft",
            "chapters": [{"title": "Глава 1", "content": "Текст черновика"}],
        }
        status, result = self.request("POST", "/api/books", draft)
        self.assertEqual(status, 201)
        draft_id = result["book"]["id"]
        status, result = self.request("GET", "/api/books")
        self.assertEqual(status, 200)
        self.assertEqual(result["books"], [])
        status, result = self.request("GET", "/api/my/books")
        self.assertEqual(status, 200)
        self.assertEqual(result["books"][0]["id"], draft_id)

        published = {
            **draft,
            "title": "Опубликованная история",
            "description": "Доступно читателям.",
            "status": "published",
            "chapters": [{"title": "Первая глава", "content": "Начало книги."}],
        }
        status, result = self.request("POST", "/api/books", published)
        self.assertEqual(status, 201)
        status, result = self.request("GET", "/api/books")
        self.assertEqual(status, 200)
        self.assertEqual(len(result["books"]), 1)
        self.assertEqual(result["books"][0]["title"], "Опубликованная история")
        published_id = result["books"][0]["id"]
        status, result = self.request("GET", f"/api/books/{published_id}")
        self.assertEqual(status, 200)
        self.assertEqual(result["book"]["chapters"][0]["title"], "Первая глава")

    def test_book_cover_is_private_until_publication_and_survives_metadata_updates(self):
        owner_email = "book-cover-owner@example.com"
        self.register(owner_email)
        cover_data, _ = make_test_photo_data()
        draft = {
            "title": "Книга с обложкой",
            "author": "Автор",
            "genre": "Фантастика",
            "age_rating": "12+",
            "status": "draft",
            "cover_data": cover_data,
            "chapters": [{"title": "Глава", "content": "Текст главы."}],
        }
        status, result = self.request("POST", "/api/books", draft)
        self.assertEqual(status, 201, result)
        book_id = result["book"]["id"]
        self.assertNotIn("cover_data", result["book"])
        cover_url = result["book"]["cover_url"]
        self.assertTrue(cover_url.startswith(f"/api/books/{book_id}/cover?v="))

        with self.client.open(Request(self.base_url + cover_url)) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get("Content-Type"), "image/webp")
            self.assertEqual(response.headers.get("Cache-Control"), "private, no-store")
            image = Image.open(io.BytesIO(response.read()))
            self.assertEqual(image.format, "WEBP")

        self.request("POST", "/api/logout", {})
        self.register("book-cover-outsider@example.com")
        with self.assertRaises(HTTPError) as forbidden:
            self.client.open(Request(self.base_url + cover_url))
        self.assertEqual(forbidden.exception.code, 404)
        self.request("POST", "/api/logout", {})
        status, _ = self.request("POST", "/api/login", {
            "email": owner_email, "password": "secure-pass-123"
        })
        self.assertEqual(status, 200)

        published = {key: value for key, value in draft.items() if key != "cover_data"}
        published["status"] = "published"
        status, result = self.request("PUT", f"/api/books/{book_id}", published)
        self.assertEqual(status, 200, result)
        self.assertNotIn("cover_data", result["book"])
        published_cover_url = result["book"]["cover_url"]
        self.assertTrue(published_cover_url.startswith(f"/api/books/{book_id}/cover?v="))

        self.request("POST", "/api/logout", {})
        self.register("book-cover-reader@example.com")
        with self.client.open(Request(self.base_url + published_cover_url)) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get("Content-Type"), "image/webp")
            self.assertIn("public, max-age=3600", response.headers.get("Cache-Control", ""))

        status, result = self.request("GET", "/api/books")
        self.assertEqual(status, 200)
        self.assertEqual(result["books"][0]["cover_url"], published_cover_url)
        self.assertNotIn("cover_data", result["books"][0])

    def test_book_cover_upload_rejects_malformed_image_data(self):
        self.register("bad-book-cover@example.com")
        status, result = self.request("POST", "/api/books", {
            "title": "Повреждённая обложка",
            "author": "Автор",
            "genre": "Фантастика",
            "age_rating": "12+",
            "status": "draft",
            "cover_data": "data:image/png;base64,aGVsbG8=",
            "chapters": [],
        })
        self.assertEqual(status, 400, result)
        self.assertIn("облож", result["error"].lower())
        status, result = self.request("GET", "/api/my/books")
        self.assertEqual(status, 200)
        self.assertEqual(result["books"], [])

    def test_multi_chapter_book_appears_once_with_all_chapters(self):
        self.register()
        book = {
            "title": "Одна книга, три главы",
            "author": "Автор",
            "genre": "Романы",
            "age_rating": "12+",
            "status": "published",
            "chapters": [
                {"title": "Начало", "content": "Текст первой главы."},
                {"title": "Продолжение", "content": "Текст второй главы."},
                {"title": "Финал", "content": "Текст третьей главы."},
            ],
        }
        status, result = self.request("POST", "/api/books", book)
        self.assertEqual(status, 201)
        book_id = result["book"]["id"]
        self.assertEqual(result["book"]["chapter_count"], 3)
        self.assertEqual(len(result["book"]["chapters"]), 3)

        status, result = self.request("GET", "/api/books")
        self.assertEqual(status, 200)
        self.assertEqual(len(result["books"]), 1)
        self.assertEqual(result["books"][0]["id"], book_id)
        self.assertEqual(result["books"][0]["title"], "Одна книга, три главы")
        self.assertEqual(result["books"][0]["chapter_count"], 3)

        status, result = self.request("GET", f"/api/books/{book_id}")
        self.assertEqual(status, 200)
        self.assertEqual(
            [chapter["title"] for chapter in result["book"]["chapters"]],
            ["Начало", "Продолжение", "Финал"],
        )

    def test_book_changes_are_limited_to_owner(self):
        self.register("first@example.com")
        status, result = self.request(
            "POST",
            "/api/books",
            {
                "title": "Моя книга",
                "author": "Автор",
                "genre": "Детективы",
                "age_rating": "16+",
                "status": "draft",
                "chapters": [],
            },
        )
        self.assertEqual(status, 201)
        book_id = result["book"]["id"]
        self.request("POST", "/api/logout", {})
        self.register("second@example.com")
        status, _ = self.request(
            "PUT",
            f"/api/books/{book_id}",
            {
                "title": "Чужая книга",
                "author": "Другой автор",
                "genre": "Романы",
                "age_rating": "0+",
                "status": "draft",
                "chapters": [],
            },
        )
        self.assertEqual(status, 404)
        status, result = self.request("GET", "/api/my/books")
        self.assertEqual(status, 200)
        self.assertEqual(result["books"], [])

    def test_public_api_hides_drafts_and_newsletter_persists_subscriptions(self):
        self.register()
        status, result = self.request("POST", "/api/newsletter", {"email": "fan@example.com"})
        self.assertEqual(status, 201)
        self.assertTrue(result["ok"])
        status, result = self.request("POST", "/api/newsletter", {"email": "FAN@example.com"})
        self.assertEqual(status, 409)
        self.assertIn("подписан", result["error"])

        draft_status, draft_result = self.request(
            "POST",
            "/api/books",
            {
                "title": "Скрытый черновик",
                "author": "Автор",
                "genre": "Романы",
                "age_rating": "0+",
                "status": "draft",
                "chapters": [],
            },
        )
        self.assertEqual(draft_status, 201)
        status, result = self.request("GET", f"/api/books/{draft_result['book']['id']}")
        self.assertEqual(status, 404)

    def test_publishing_requires_a_chapter_with_text(self):
        self.register()
        book = {
            "title": "Пустая книга",
            "author": "Автор",
            "genre": "Другое",
            "age_rating": "0+",
            "status": "published",
            "chapters": [{"title": "Глава 1", "content": "  "}],
        }
        status, result = self.request("POST", "/api/books", book)
        self.assertEqual(status, 400)
        self.assertIn("главу", result["error"])

        book["chapters"] = [
            {"title": "Глава 1", "content": "Текст главы."},
            {"title": "Глава 2", "content": ""},
        ]
        status, result = self.request(
            "POST",
            "/api/books",
            book,
        )
        self.assertEqual(status, 400)
        self.assertIn("пустые главы", result["error"])

    def test_published_books_include_catalog_metadata_and_ratings(self):
        self.register("author@example.com")
        status, result = self.request(
            "POST",
            "/api/books",
            {
                "title": "Книга для каталога",
                "author": "Автор",
                "genre": "Фантастика",
                "age_rating": "12+",
                "language": "English",
                "tags": [" космос ", "приключения", "КОСМОС"],
                "description": "Описание",
                "status": "published",
                "chapters": [{"title": "Глава 1", "content": "слово " * 400}],
            },
        )
        self.assertEqual(status, 201)
        book = result["book"]
        book_id = book["id"]
        self.assertEqual(book["language"], "English")
        self.assertEqual(book["tags"], ["космос", "приключения"])
        self.assertEqual(book["page_count"], 2)
        self.assertEqual(book["chapter_count"], 1)

        status, result = self.request("GET", "/api/books")
        self.assertEqual(status, 200)
        self.assertEqual(result["books"][0]["page_count"], 2)
        self.assertEqual(result["genre_counts"]["Фантастика"], 1)
        self.assertEqual(result["books"][0]["chapter_count"], 1)
        status, _ = self.request(
            "POST", f"/api/books/{book_id}/rating", {"rating": 5}
        )
        self.assertEqual(status, 403)
        self.request("POST", "/api/logout", {})
        self.register("reader@example.com")

        status, _ = self.request(
            "POST", f"/api/books/{book_id}/rating", {"rating": 6}
        )
        self.assertEqual(status, 400)
        status, result = self.request(
            "POST", f"/api/books/{book_id}/rating", {"rating": 5}
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["rating"], 5.0)
        status, result = self.request("GET", f"/api/books/{book_id}")
        self.assertEqual(status, 200)
        self.assertEqual(result["book"]["rating_count"], 1)
        self.assertEqual(result["book"]["user_rating"], 5)

        status, result = self.request(
            "POST", f"/api/books/{book_id}/rating", {"rating": 3}
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["rating_count"], 1)
        self.assertEqual(result["rating"], 3.0)

    def test_mongodb_backend_supports_accounts_books_and_ratings(self):
        uri = "mongodb://biblio-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            author = self.register("mongo-author@example.com")
            cover_data, _ = make_test_photo_data()
            status, result = self.request(
                "POST",
                "/api/books",
                {
                    "title": "Книга в MongoDB",
                    "author": "Автор",
                    "genre": "Фантастика",
                    "age_rating": "12+",
                    "status": "published",
                    "cover_data": cover_data,
                    "chapters": [{"title": "Глава", "content": "Текст главы"}],
                },
            )
            self.assertEqual(status, 201)
            book_id = result["book"]["id"]
            self.assertEqual(result["book"]["chapter_count"], 1)
            self.assertEqual(result["book"]["chapters"][0]["position"], 1)
            self.assertTrue(result["book"]["cover_url"].startswith(f"/api/books/{book_id}/cover?v="))
            self.assertNotIn("cover_data", result["book"])
            with self.client.open(Request(self.base_url + result["book"]["cover_url"])) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers.get("Content-Type"), "image/webp")

            self.request("POST", "/api/logout", {})
            reader = self.register("mongo-reader@example.com")
            self.assertNotEqual(author["id"], reader["id"])
            status, result = self.request(
                "POST", f"/api/books/{book_id}/rating", {"rating": 5}
            )
            self.assertEqual(status, 200)
            self.assertEqual(result["rating"], 5.0)
            status, result = self.request("GET", f"/api/books/{book_id}")
            self.assertEqual(status, 200)
            self.assertEqual(result["book"]["user_rating"], 5)

            self.request("POST", "/api/logout", {})
            self.register("mongo-reader-two@example.com")
            status, result = self.request(
                "POST", f"/api/books/{book_id}/rating", {"rating": 3}
            )
            self.assertEqual(status, 200)

            status, result = self.request("GET", "/api/books")
            self.assertEqual(status, 200)
            self.assertEqual(len(result["books"]), 1)
            self.assertEqual(result["books"][0]["rating"], 4.0)
            self.assertEqual(result["books"][0]["rating_count"], 2)

            status, result = self.request(
                "POST", "/api/newsletter", {"email": "mongo-fan@example.com"}
            )
            self.assertEqual(status, 201)
            status, result = self.request(
                "POST", "/api/newsletter", {"email": "MONGO-FAN@example.com"}
            )
            self.assertEqual(status, 409)
            self.assertIn("подписан", result["error"])
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            client.close()


    def test_mongodb_user_library_sync(self):
        uri = "mongodb://biblio-library-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            self.register("mongo-library@example.com")
            status, result = self.request("POST", "/api/books", {
                "title": "Mongo library book",
                "author": "Mongo author",
                "genre": "Фантастика",
                "age_rating": "12+",
                "status": "published",
                "chapters": [{"title": "Глава", "content": "Текст"}],
            })
            self.assertEqual(status, 201)
            book_id = result["book"]["id"]
            status, result = self.request("PUT", f"/api/library/{book_id}", {
                "status": "reading", "chapter": 0, "is_favorite": True
            })
            self.assertEqual(status, 200)
            status, result = self.request("GET", "/api/library")
            self.assertEqual(status, 200)
            self.assertEqual(result["items"][0]["book_id"], book_id)
            self.assertTrue(result["items"][0]["is_favorite"])
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            client.close()

    def test_mongodb_social_graph_and_notifications(self):
        uri = "mongodb://biblio-social-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            first = self.register("mongo-social-first@example.com")
            status, result = self.request("POST", "/api/books", {
                "title": "Mongo feed book",
                "author": "Mongo author",
                "genre": "Фантастика",
                "age_rating": "12+",
                "status": "published",
                "chapters": [{"title": "Глава", "content": "Текст"}],
            })
            self.assertEqual(status, 201)
            self.request("POST", "/api/logout", {})
            second = self.register("mongo-social-second@example.com")
            status, search = self.request("GET", "/api/users?limit=30&q=" + quote("книжный"))
            self.assertEqual(status, 200)
            self.assertEqual(search["total"], 2)
            self.assertTrue(any(person["is_self"] for person in search["users"]))
            self.assertTrue(all("email" not in person for person in search["users"]))
            status, result = self.request("POST", f"/api/users/{first['id']}/follow", {})
            self.assertEqual(status, 200)
            self.assertTrue(result["following"])
            status, result = self.request("GET", "/api/feed")
            self.assertEqual(status, 200)
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["items"][0]["book"]["title"], "Mongo feed book")
            status, result = self.request("GET", f"/api/users/{first['id']}")
            self.assertEqual(status, 200)
            self.assertEqual(result["user"]["followers_count"], 1)
            status, result = self.request("GET", f"/api/users/{first['id']}/followers")
            self.assertEqual(status, 200)
            self.assertEqual(result["users"][0]["id"], second["id"])
            self.request("POST", "/api/logout", {})
            status, result = self.request("POST", "/api/login", {
                "email": "mongo-social-first@example.com", "password": "secure-pass-123"
            })
            self.assertEqual(status, 200)
            status, result = self.request("GET", "/api/notifications")
            self.assertEqual(status, 200)
            self.assertEqual(result["unread"], 1)
            self.assertEqual(result["notifications"][0]["actor"]["id"], second["id"])
            status, result = self.request("POST", "/api/notifications/read", {})
            self.assertEqual(status, 200)
            self.assertEqual(result["marked_read"], 1)
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            client.close()

    def test_game_room_flow_supports_private_access_and_xp(self):
        owner = self.register("owner-games@example.com")
        status, result = self.request(
            "POST",
            "/api/games",
            {
                "name": "Кампания «Закат»",
                "description": "Мрачная экспедиция по заброшенному городу.",
                "access": "private",
                "join_code": "RAID-2026",
                "catalog_game_slug": "dnd",
            },
        )
        self.assertEqual(status, 201)
        game_id = result["game"]["id"]
        status, result = self.request("GET", "/api/games")
        self.assertEqual(status, 200)
        self.assertNotIn(game_id, [game["id"] for game in result["games"]])
        status, result = self.request("GET", "/api/catalog/games/dnd")
        self.assertEqual(status, 200)
        self.assertEqual(result["rooms"], [])
        self.assertEqual([room["id"] for room in result["private_rooms"]], [game_id])

        status, result = self.request("POST", f"/api/games/{game_id}/join-code", {})
        self.assertEqual(status, 200)
        self.assertTrue(result["game"]["join_code"])
        wrong_code = result["game"]["join_code"]

        self.request("POST", "/api/logout", {})
        guest = self.register("guest-games@example.com")
        status, result = self.request("GET", "/api/games")
        self.assertEqual(status, 200)
        self.assertNotIn(game_id, [game["id"] for game in result["games"]])
        status, result = self.request("GET", "/api/catalog/games/dnd")
        self.assertEqual(status, 200)
        self.assertEqual(result["rooms"], [])
        self.assertEqual(result["private_rooms"], [])
        status, result = self.request(
            "POST",
            f"/api/games/{game_id}/join",
            {"join_code": "wrong", "owner_name": owner["display_name"]},
        )
        self.assertEqual(status, 403)
        status, result = self.request(
            "POST",
            "/api/games/enter",
            {"code": wrong_code, "owner_name": "Someone else"},
        )
        self.assertEqual(status, 404)
        status, result = self.request(
            "POST",
            "/api/games/enter",
            {"code": wrong_code, "owner_name": owner["display_name"].lower()},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["game_id"], game_id)

        with patch("server.secrets.randbelow", return_value=5):
            status, result = self.request(
                "POST",
                f"/api/games/{game_id}/characters",
                {"name": "Элин", "race": "Человек"},
            )
        self.assertEqual(status, 201)
        self.assertEqual(result["character"]["name"], "Элин")
        self.assertEqual(result["character"]["race"], "Человек")
        self.assertEqual(result["character"]["strength"], 18)
        self.assertEqual(result["character"]["hp"], 14)
        self.assertEqual(result["character"]["max_hp"], 14)
        self.assertEqual(result["character"]["class_name"], "")
        status, result = self.request("GET", f"/api/games/{game_id}")
        self.assertEqual(status, 200)
        self.assertTrue(result["game"]["is_member"])
        self.assertFalse(result["game"]["is_owner"])
        status, _ = self.request(
            "PATCH",
            f"/api/games/{game_id}/characters/{guest['id']}",
            {"strength": 20},
        )
        self.assertEqual(status, 403)

        self.request("POST", "/api/logout", {})
        status, result = self.request(
            "POST",
            "/api/login",
            {"email": owner["email"], "password": "secure-pass-123"},
        )
        self.assertEqual(status, 200)
        status, result = self.request("GET", f"/api/games/{game_id}")
        self.assertTrue(result["game"]["is_member"])
        self.assertTrue(result["game"]["is_owner"])

        status, _ = self.request(
            "POST",
            f"/api/games/{game_id}/characters",
            {"name": "Персонаж ведущего"},
        )
        self.assertEqual(status, 403)
        status, result = self.request(
            "PATCH",
            f"/api/games/{game_id}/characters/{guest['id']}",
            {"strength": 18, "hp": 12, "max_hp": 24, "armor_class": 17},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["character"]["strength"], 18)
        self.assertEqual(result["character"]["hp"], 12)
        status, _ = self.request(
            "PATCH",
            f"/api/games/{game_id}/characters/{guest['id']}",
            {"hp": 25, "max_hp": 24},
        )
        self.assertEqual(status, 400)

        status, result = self.request(
            "POST",
            f"/api/games/{game_id}/sessions",
            {"user_id": guest["id"], "title": "Падение башни", "xp_awarded": 120},
        )
        self.assertEqual(status, 201)
        self.assertEqual(result["session"]["xp_awarded"], 120)
        status, result = self.request("GET", f"/api/games/{game_id}")
        self.assertEqual(status, 200)
        self.assertEqual(result["game"]["heroes"][0]["xp"], 120)
        self.assertEqual(result["game"]["heroes"][0]["level"], 2)

    def test_dnd_session_defaults_to_100_xp_and_rejects_invalid_amounts(self):
        owner = self.register("dnd-session-owner@example.com")
        status, result = self.request("POST", "/api/games", {
            "name": "Три часа приключений",
            "catalog_game_slug": "dnd",
        })
        self.assertEqual(status, 201)
        game_id = result["game"]["id"]

        self.request("POST", "/api/logout", {})
        guest = self.register("dnd-session-player@example.com")
        status, _ = self.request("POST", f"/api/games/{game_id}/join", {})
        self.assertEqual(status, 200)
        status, character = self.request("POST", f"/api/games/{game_id}/characters", {
            "name": "Элиан",
            "race": "Эльф",
        })
        self.assertEqual(status, 201)

        self.request("POST", "/api/logout", {})
        status, _ = self.request("POST", "/api/login", {
            "email": owner["email"],
            "password": "secure-pass-123",
        })
        self.assertEqual(status, 200)

        status, result = self.request("POST", f"/api/games/{game_id}/sessions", {
            "user_id": guest["id"],
            "title": "Завершённая трёхчасовая сессия",
        })
        self.assertEqual(status, 201)
        self.assertEqual(result["session"]["xp_awarded"], 100)

        for invalid_amount in (-1, 5001, "not-a-number"):
            with self.subTest(xp_awarded=invalid_amount):
                status, _ = self.request("POST", f"/api/games/{game_id}/sessions", {
                    "user_id": guest["id"],
                    "title": "Некорректная награда",
                    "xp_awarded": invalid_amount,
                })
                self.assertEqual(status, 400)

        status, result = self.request("GET", f"/api/games/{game_id}")
        self.assertEqual(status, 200)
        self.assertEqual(result["game"]["heroes"][0]["xp"], 100)
        with server.connect_db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM game_sessions").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM xp_history").fetchone()[0], 1)

    def test_game_catalog_ratings_and_live_viewer_presence(self):
        status, result = self.request("GET", "/api/catalog/games")
        self.assertEqual(status, 200)
        game = result["games"][0]
        self.assertEqual(game["slug"], "dnd")
        self.assertEqual(game["title"], "Dungeons & Dragons")
        self.assertIn("двадцатигранного кубика", game["description"])
        self.assertGreater(len(game["description"]), 400)
        self.assertEqual(game["rating_count"], 0)
        self.assertEqual(game["active_viewers"], 0)

        viewer_token = "123e4567-e89b-12d3-a456-426614174000"
        status, result = self.request(
            "POST",
            "/api/catalog/games/dnd/presence",
            {"viewer_token": viewer_token},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["active_viewers"], 1)
        status, result = self.request(
            "POST",
            "/api/catalog/games/dnd/presence",
            {"viewer_token": viewer_token},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["active_viewers"], 1)
        status, result = self.request("GET", "/api/catalog/games/dnd")
        self.assertEqual(status, 200)
        self.assertEqual(result["game"]["active_viewers"], 1)
        status, result = self.request("GET", "/api/catalog/games")
        self.assertEqual(status, 200)
        self.assertEqual(result["games"][0]["active_viewers"], 1)

        status, result = self.request(
            "POST",
            "/api/catalog/games/dnd/presence",
            {"viewer_token": "not-a-uuid"},
        )
        self.assertEqual(status, 400)
        status, _ = self.request(
            "POST", "/api/catalog/games/dnd/rating", {"rating": 5}
        )
        self.assertEqual(status, 401)

        self.register("catalog-rater@example.com")
        status, result = self.request(
            "POST", "/api/catalog/games/dnd/rating", {"rating": 5}
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["rating"], 5.0)
        self.assertEqual(result["rating_count"], 1)
        status, result = self.request("GET", "/api/catalog/games")
        self.assertEqual(status, 200)
        self.assertEqual(result["games"][0]["user_rating"], 5)

    def test_game_catalog_rooms_persist_until_the_creator_deletes_them(self):
        with server.connect_db() as db:
            db.execute(
                """
                INSERT INTO game_catalog (slug, title, description, cover_symbol, cover_theme)
                VALUES ('other-game', 'Другая игра', 'Описание', 'OG', 'fantasy')
                """
            )
        owner = self.register("catalog-room-owner@example.com")
        status, result = self.request(
            "POST",
            "/api/games",
            {
                "name": "Кампания «Северный путь»",
                "description": "Сохранённое описание кампании.",
                "access": "public",
                "catalog_game_slug": "dnd",
            },
        )
        self.assertEqual(status, 201)
        room_id = result["game"]["id"]
        self.assertEqual(result["game"]["catalog_game_slug"], "dnd")
        status, other_room = self.request(
            "POST",
            "/api/games",
            {"name": "Чужая кампания", "catalog_game_slug": "other-game"},
        )
        self.assertEqual(status, 201)

        status, result = self.request("GET", "/api/catalog/games/dnd")
        self.assertEqual(status, 200)
        self.assertEqual(len(result["rooms"]), 1)
        self.assertEqual(result["rooms"][0]["id"], room_id)
        self.assertEqual(result["rooms"][0]["description"], "Сохранённое описание кампании.")

        self.request("POST", "/api/logout", {})
        self.register("catalog-room-visitor@example.com")
        status, result = self.request("GET", "/api/catalog/games/dnd")
        self.assertEqual(status, 200)
        self.assertEqual(result["rooms"][0]["id"], room_id)
        status, _ = self.request("DELETE", f"/api/games/{room_id}")
        self.assertEqual(status, 403)

        self.request("POST", "/api/logout", {})
        self.request(
            "POST",
            "/api/login",
            {"email": owner["email"], "password": "secure-pass-123"},
        )
        status, result = self.request("DELETE", f"/api/games/{room_id}")
        self.assertEqual(status, 200)
        status, result = self.request("GET", "/api/catalog/games/dnd")
        self.assertEqual(status, 200)
        self.assertEqual(result["rooms"], [])
        status, result = self.request("GET", "/api/catalog/games/other-game")
        self.assertEqual(status, 200)
        self.assertEqual(result["rooms"][0]["id"], other_room["game"]["id"])

    def test_mongodb_game_catalog_ratings_and_live_viewer_presence(self):
        uri = "mongodb://biblio-catalog-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            server.initialize_db()
            status, result = self.request("GET", "/api/catalog/games")
            self.assertEqual(status, 200)
            self.assertEqual(result["games"][0]["slug"], "dnd")
            viewer_token = "123e4567-e89b-12d3-a456-426614174000"
            status, result = self.request(
                "POST",
                "/api/catalog/games/dnd/presence",
                {"viewer_token": viewer_token},
            )
            self.assertEqual(status, 200)
            self.assertEqual(result["active_viewers"], 1)
            self.register("mongo-catalog-rater@example.com")
            status, result = self.request(
                "POST", "/api/catalog/games/dnd/rating", {"rating": 4}
            )
            self.assertEqual(status, 200)
            self.assertEqual(result["rating"], 4.0)
            status, result = self.request("GET", "/api/catalog/games/dnd")
            self.assertEqual(status, 200)
            self.assertEqual(result["game"]["user_rating"], 4)
            self.assertEqual(result["game"]["active_viewers"], 1)
            status, result = self.request("GET", "/api/catalog/games")
            self.assertEqual(status, 200)
            self.assertEqual(result["games"][0]["active_viewers"], 1)
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            client.close()

    def test_mongodb_game_catalog_rooms_persist_until_the_creator_deletes_them(self):
        uri = "mongodb://biblio-catalog-rooms-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            client["biblio"].game_catalog.insert_one({
                "slug": "other-game",
                "title": "Другая игра",
                "description": "Описание",
                "cover_symbol": "OG",
                "cover_theme": "fantasy",
            })
            owner = self.register("mongo-catalog-room-owner@example.com")
            status, result = self.request(
                "POST",
                "/api/games",
                {
                    "name": "Mongo campaign",
                    "description": "Persistent room",
                    "catalog_game_slug": "dnd",
                },
            )
            self.assertEqual(status, 201)
            room_id = result["game"]["id"]
            status, other_room = self.request(
                "POST",
                "/api/games",
                {"name": "Other campaign", "catalog_game_slug": "other-game"},
            )
            self.assertEqual(status, 201)

            status, result = self.request("GET", "/api/catalog/games/dnd")
            self.assertEqual(status, 200)
            self.assertEqual(len(result["rooms"]), 1)
            self.assertEqual(result["rooms"][0]["id"], room_id)
            self.assertEqual(result["rooms"][0]["description"], "Persistent room")

            self.request("POST", "/api/logout", {})
            self.register("mongo-catalog-room-visitor@example.com")
            status, _ = self.request("DELETE", f"/api/games/{room_id}")
            self.assertEqual(status, 403)

            self.request("POST", "/api/logout", {})
            self.request(
                "POST",
                "/api/login",
                {"email": owner["email"], "password": "secure-pass-123"},
            )
            status, _ = self.request("DELETE", f"/api/games/{room_id}")
            self.assertEqual(status, 200)
            status, result = self.request("GET", "/api/catalog/games/dnd")
            self.assertEqual(status, 200)
            self.assertEqual(result["rooms"], [])
            status, result = self.request("GET", "/api/catalog/games/other-game")
            self.assertEqual(status, 200)
            self.assertEqual(result["rooms"][0]["id"], other_room["game"]["id"])
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            client.close()

    def test_mongodb_game_room_flow_supports_private_access_and_xp(self):
        uri = "mongodb://biblio-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            owner = self.register("mongo-owner@example.com")
            status, result = self.request(
                "POST",
                "/api/games",
                {
                    "name": "Mongo room",
                    "access": "private",
                    "join_code": "MONGO-2026",
                    "catalog_game_slug": "dnd",
                },
            )
            self.assertEqual(status, 201)
            game_id = result["game"]["id"]

            status, result = self.request("POST", f"/api/games/{game_id}/join-code", {})
            self.assertEqual(status, 200)
            join_code = result["game"]["join_code"]
            status, result = self.request("GET", "/api/catalog/games/dnd")
            self.assertEqual(status, 200)
            self.assertEqual(result["rooms"], [])
            self.assertEqual([room["id"] for room in result["private_rooms"]], [game_id])

            self.request("POST", "/api/logout", {})
            guest = self.register("mongo-guest@example.com")
            status, result = self.request("GET", "/api/games")
            self.assertNotIn(game_id, [game["id"] for game in result["games"]])
            status, result = self.request("GET", "/api/catalog/games/dnd")
            self.assertEqual(result["rooms"], [])
            self.assertEqual(result["private_rooms"], [])
            status, result = self.request(
                "POST",
                "/api/games/enter",
                {"code": join_code, "owner_name": "Someone else"},
            )
            self.assertEqual(status, 404)
            status, result = self.request(
                "POST",
                "/api/games/enter",
                {"code": join_code, "owner_name": owner["display_name"]},
            )
            self.assertEqual(status, 200)
            self.assertEqual(result["game_id"], game_id)
            with patch("server.secrets.randbelow", return_value=5):
                status, result = self.request(
                    "POST",
                    f"/api/games/{game_id}/characters",
                    {"name": "Свет", "race": "Эльф"},
                )
            self.assertEqual(status, 201)
            self.assertEqual(result["character"]["wisdom"], 18)
            self.assertEqual(result["character"]["race"], "Эльф")
            self.assertEqual(result["character"]["class_name"], "")

            self.request("POST", "/api/logout", {})
            status, result = self.request(
                "POST",
                "/api/login",
                {"email": owner["email"], "password": "secure-pass-123"},
            )
            self.assertEqual(status, 200)
            status, result = self.request(
                "PATCH",
                f"/api/games/{game_id}/characters/{guest['id']}",
                {"dexterity": 17, "hp": 16, "max_hp": 20},
            )
            self.assertEqual(status, 200)
            self.assertEqual(result["character"]["dexterity"], 17)
            self.request("POST", "/api/logout", {})
            nohero = self.register("mongo-nohero@example.com")
            status, result = self.request(
                "POST",
                "/api/games/enter",
                {"code": join_code, "owner_name": owner["display_name"]},
            )
            self.assertEqual(status, 200)
            self.request("POST", "/api/logout", {})
            status, result = self.request(
                "POST",
                "/api/login",
                {"email": owner["email"], "password": "secure-pass-123"},
            )
            self.assertEqual(status, 200)

            status, before_invalid_session = self.request("GET", f"/api/games/{game_id}")
            self.assertEqual(status, 200)
            sessions_before = len(before_invalid_session["game"]["sessions"])
            status, _ = self.request(
                "POST",
                f"/api/games/{game_id}/sessions",
                {"user_id": nohero["id"], "title": "Без персонажа", "xp_awarded": 100},
            )
            self.assertEqual(status, 404)
            status, after_invalid_session = self.request("GET", f"/api/games/{game_id}")
            self.assertEqual(status, 200)
            self.assertEqual(len(after_invalid_session["game"]["sessions"]), sessions_before)

            status, result = self.request(
                "POST",
                f"/api/games/{game_id}/sessions",
                {"user_id": guest["id"], "title": "Бой", "xp_awarded": 120},
            )
            self.assertEqual(status, 201)
            status, result = self.request(
                "POST",
                f"/api/games/{game_id}/sessions",
                {"user_id": guest["id"], "title": "Трёхчасовая сессия"},
            )
            self.assertEqual(status, 201)
            self.assertEqual(result["session"]["xp_awarded"], 100)
            status, result = self.request("GET", f"/api/games/{game_id}")
            self.assertEqual(status, 200)
            self.assertEqual(result["game"]["heroes"][0]["xp"], 220)
            self.assertEqual(result["game"]["heroes"][0]["level"], 3)
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            client.close()

    def test_existing_database_is_migrated_with_catalog_metadata(self):
        original_path = server.DATABASE_PATH
        legacy_path = Path(self.temp_dir.name) / "legacy.sqlite3"
        try:
            server.DATABASE_PATH = legacy_path
            with sqlite3.connect(legacy_path) as db:
                db.executescript(
                    """
                    PRAGMA foreign_keys = ON;
                    CREATE TABLE users (
                        id INTEGER PRIMARY KEY,
                        email TEXT NOT NULL UNIQUE,
                        display_name TEXT NOT NULL,
                        password_hash TEXT NOT NULL,
                        created_at TEXT NOT NULL DEFAULT ''
                    );
                    CREATE TABLE books (
                        id INTEGER PRIMARY KEY,
                        owner_id INTEGER NOT NULL REFERENCES users(id),
                        title TEXT NOT NULL,
                        author TEXT NOT NULL,
                        genre TEXT NOT NULL,
                        age_rating TEXT NOT NULL,
                        description TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL,
                        created_at TEXT NOT NULL DEFAULT '',
                        updated_at TEXT NOT NULL DEFAULT ''
                    );
                    CREATE TABLE chapters (
                        id INTEGER PRIMARY KEY,
                        book_id INTEGER NOT NULL REFERENCES books(id),
                        position INTEGER NOT NULL,
                        title TEXT NOT NULL,
                        content TEXT NOT NULL DEFAULT ''
                    );
                    INSERT INTO users (id, email, display_name, password_hash)
                    VALUES (1, 'legacy@example.com', 'Legacy author', 'hash');
                    INSERT INTO books (id, owner_id, title, author, genre, age_rating, status)
                    VALUES (1, 1, 'Старая книга', 'Автор', 'Романы', '12+', 'published');
                    INSERT INTO chapters (book_id, position, title, content)
                    VALUES (1, 1, 'Глава', 'текст');
                    """
                )
                db.execute(
                    "UPDATE chapters SET content = ? WHERE book_id = 1", ("а" * 3600,)
                )
            server.initialize_db()
            with sqlite3.connect(legacy_path) as db:
                columns = {row[1] for row in db.execute("PRAGMA table_info(books)")}
                page_count = db.execute(
                    "SELECT page_count FROM books WHERE id = 1"
                ).fetchone()[0]
            self.assertTrue({"language", "tags", "page_count"}.issubset(columns))
            self.assertEqual(page_count, 2)
        finally:
            server.DATABASE_PATH = original_path

    def test_changing_email_cannot_bypass_new_address_verification(self):
        user = self.register()
        for password in ("", "secure-pass-123"):
            status, _ = self.request(
                "PATCH", "/api/account",
                {"display_name": "Новое имя", "email": "new@example.com", "current_password": password},
            )
            self.assertEqual(status, 409)
        status, result = self.request(
            "PATCH", "/api/account",
            {"display_name": "Новое имя", "email": user["email"], "current_password": ""},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["user"]["display_name"], "Новое имя")
        self.assertEqual(result["user"]["email"], user["email"])

    def test_profile_bio_and_avatar_round_trip(self):
        user = self.register()
        avatar = "data:image/webp;base64,aGVsbG8="
        status, result = self.request(
            "PATCH",
            "/api/account",
            {
                "display_name": "Читатель профиля",
                "email": "reader@example.com",
                "bio": "Люблю книги и фотографию.",
                "avatar_url": avatar,
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["user"]["bio"], "Люблю книги и фотографию.")
        self.assertEqual(result["user"]["avatar_url"], "/api/users/" + str(user["id"]) + "/avatar")

        status, result = self.request("GET", "/api/me")
        self.assertEqual(status, 200)
        self.assertEqual(result["user"]["bio"], "Люблю книги и фотографию.")
        self.assertEqual(result["user"]["avatar_url"], "/api/users/" + str(user["id"]) + "/avatar")
        with self.client.open(self.base_url + result["user"]["avatar_url"]) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), b"hello")
        status, result = self.request(
            "PATCH", "/api/account",
            {
                "display_name": "Читатель профиля",
                "email": "reader@example.com",
                "bio": "Сохраняю существующий аватар",
                "avatar_url": result["user"]["avatar_url"],
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["user"]["avatar_url"], "/api/users/" + str(user["id"]) + "/avatar")

        status, result = self.request(
            "PATCH",
            "/api/account",
            {
                "display_name": "Читатель профиля",
                "email": "reader@example.com",
                "bio": "",
                "avatar_url": "",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["user"]["bio"], "")
        self.assertEqual(result["user"]["avatar_url"], "")


    def test_social_follow_profile_lists_and_notifications(self):
        first = self.register("social-first@example.com")
        self.request("POST", "/api/logout", {})
        second = self.register("social-second@example.com")
        status, result = self.request("GET", f"/api/users/{first['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(result["user"]["display_name"], "Книжный читатель")
        self.assertFalse(result["user"]["is_following"])
        self.assertNotIn("email", result["user"])

        status, result = self.request("POST", f"/api/users/{first['id']}/follow", {})
        self.assertEqual(status, 200)
        self.assertTrue(result["following"])
        self.assertEqual(result["followers_count"], 1)
        status, result = self.request("POST", f"/api/users/{first['id']}/follow", {})
        self.assertEqual(status, 200)
        self.assertEqual(result["followers_count"], 1)

        status, result = self.request("GET", f"/api/users/{first['id']}")
        self.assertEqual(status, 200)
        self.assertTrue(result["user"]["is_following"])
        self.assertEqual(result["user"]["followers_count"], 1)
        status, result = self.request("GET", f"/api/users/{first['id']}/followers")
        self.assertEqual(status, 200)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["users"][0]["id"], second["id"])
        status, result = self.request("GET", "/api/notifications")
        self.assertEqual(status, 200)
        self.assertEqual(result["total"], 0)

        self.request("POST", "/api/logout", {})
        status, result = self.request("POST", "/api/login", {
            "email": "social-first@example.com", "password": "secure-pass-123"
        })
        self.assertEqual(status, 200)
        status, result = self.request("GET", "/api/notifications")
        self.assertEqual(status, 200)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["unread"], 1)
        self.assertEqual(result["notifications"][0]["type"], "new_follower")
        self.assertEqual(result["notifications"][0]["actor"]["id"], second["id"])
        status, result = self.request("POST", "/api/notifications/read", {})
        self.assertEqual(status, 200)
        self.assertEqual(result["marked_read"], 1)
        status, result = self.request("GET", "/api/notifications")
        self.assertEqual(result["unread"], 0)

        self.request("POST", "/api/logout", {})
        status, result = self.request("POST", "/api/login", {
            "email": "social-second@example.com", "password": "secure-pass-123"
        })
        self.assertEqual(status, 200)
        status, result = self.request("DELETE", f"/api/users/{first['id']}/follow", {})
        self.assertEqual(status, 200)
        self.assertFalse(result["following"])
        self.assertEqual(result["followers_count"], 0)

        status, result = self.request("POST", f"/api/users/{second['id']}/follow", {})
        self.assertEqual(status, 400)

    def test_photographer_feed_serves_resized_webp_thumbnails(self):
        self.register("photo-thumbnail@example.com")
        source = Image.new("RGB", (1600, 1200), (46, 92, 130))
        encoded = io.BytesIO()
        source.save(encoded, format="JPEG", quality=94)
        image_data = "data:image/jpeg;base64," + base64.b64encode(encoded.getvalue()).decode("ascii")
        status, result = self.request("POST", "/api/photographers/photos", {
            "image_data": image_data,
            "title": "Большой кадр",
            "category": "Пейзаж",
        })
        self.assertEqual(status, 201, result)
        photo_id = result["photo"]["id"]
        with server.connect_db() as db:
            stored_thumbnail = db.execute(
                "SELECT thumbnail_data FROM photographer_photos WHERE id=?",
                (photo_id,),
            ).fetchone()["thumbnail_data"]
        self.assertTrue(stored_thumbnail.startswith("data:image/webp;base64,"))

        status, feed = self.request("GET", "/api/photographers/feed")
        self.assertEqual(status, 200)
        self.assertIn("?size=thumb&v=", feed["photos"][0]["thumbnail_url"])

        request = Request(self.base_url + f"/api/photographers/photos/{photo_id}/image?size=thumb")
        with self.client.open(request) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get("Content-Type"), "image/webp")
            thumbnail = Image.open(io.BytesIO(response.read()))
            self.assertLessEqual(thumbnail.width, 640)
            self.assertLessEqual(thumbnail.height, 640)
            self.assertLess(thumbnail.width * thumbnail.height, 1600 * 1200)

    def test_photographer_upload_rejects_invalid_or_mismatched_image_data(self):
        self.register("invalid-photo@example.com")
        jpeg = io.BytesIO()
        Image.new("RGB", (24, 16), (70, 90, 120)).save(jpeg, format="JPEG")
        invalid_images = (
            "data:image/png;base64,aGVsbG8=",
            "data:image/png;base64," + base64.b64encode(jpeg.getvalue()).decode("ascii"),
        )
        for image_data in invalid_images:
            with self.subTest(image_data=image_data[:32]):
                status, result = self.request("POST", "/api/photographers/photos", {
                    "image_data": image_data,
                    "title": "Повреждённый файл",
                    "category": "Тест",
                })
                self.assertEqual(status, 400, result)
        with server.connect_db() as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM photographer_photos").fetchone()[0],
                0,
            )
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM photographer_profiles").fetchone()[0],
                0,
            )

    def test_photographer_feed_cursor_pagination_is_stable(self):
        self.register("photo-pagination@example.com")
        source = Image.new("RGB", (32, 24), (46, 92, 130))
        encoded = io.BytesIO()
        source.save(encoded, format="JPEG")
        image_data = "data:image/jpeg;base64," + base64.b64encode(encoded.getvalue()).decode("ascii")
        for title in ("Кадр один", "Кадр два", "Кадр три"):
            status, result = self.request("POST", "/api/photographers/photos", {
                "image_data": image_data,
                "title": title,
                "category": "Пейзаж",
            })
            self.assertEqual(status, 201, result)

        status, first = self.request("GET", "/api/photographers/feed?limit=2")
        self.assertEqual(status, 200)
        self.assertEqual(len(first["photos"]), 2)
        self.assertEqual(first["total"], 3)
        self.assertTrue(first["has_more"])
        self.assertTrue(first["next_cursor"])

        status, second = self.request(
            "GET", "/api/photographers/feed?limit=2&cursor=" + first["next_cursor"]
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(second["photos"]), 1)
        self.assertFalse(second["has_more"])
        self.assertIsNone(second["next_cursor"])
        first_ids = {photo["id"] for photo in first["photos"]}
        second_ids = {photo["id"] for photo in second["photos"]}
        self.assertFalse(first_ids & second_ids)
        self.assertEqual(len(first_ids | second_ids), 3)

        status, invalid = self.request("GET", "/api/photographers/feed?cursor=not-a-valid-cursor")
        self.assertEqual(status, 400)

    def test_photographer_portfolio_upload_feed_likes_comments_and_albums(self):
        photographer = self.register("photographer@example.com")
        status, result = self.request("PATCH", "/api/photographers/profile", {
            "bio": "Фотографирую природу.",
            "specialty": "Пейзаж",
            "location": "Тирасполь",
            "website": "https://example.com",
        })
        self.assertEqual(status, 200)
        self.assertEqual(result["profile"]["specialty"], "Пейзаж")

        status, result = self.request("POST", "/api/photographers/albums", {
            "title": "Пейзажи", "description": "Лучшие виды"
        })
        self.assertEqual(status, 201)
        album_id = result["album"]["id"]

        image_data, raw_photo = make_test_photo_data()
        status, result = self.request("POST", "/api/photographers/photos", {
            "image_data": image_data,
            "title": "Утренний свет",
            "description": "Первый кадр портфолио.",
            "category": "Природа",
            "album_id": album_id,
            "tags": ["утро", "свет"],
        })
        self.assertEqual(status, 201)
        photo_id = result["photo"]["id"]
        self.assertEqual(result["photo"]["album_id"], album_id)
        self.assertNotIn("image_data", result["photo"])
        self.assertIn(f"/{photo_id}/image?v=", result["photo"]["image_url"])

        status, result = self.request("GET", f"/api/photographers/{photographer['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(result["profile"]["display_name"], "Книжный читатель")
        self.assertEqual(len(result["photos"]), 1)
        self.assertEqual(result["photos"][0]["title"], "Утренний свет")
        self.assertNotIn("image_data", result["photos"][0])

        status, result = self.request("GET", "/api/photographers/feed")
        self.assertEqual(status, 200)
        self.assertEqual(result["photos"][0]["display_name"], "Книжный читатель")
        self.assertEqual(result["photos"][0]["specialty"], "Пейзаж")
        self.assertEqual(result["photos"][0]["like_count"], 0)
        self.assertNotIn("image_data", result["photos"][0])

        status, result = self.request("POST", f"/api/photographers/photos/{photo_id}/like", {})
        self.assertEqual(status, 200)
        self.assertTrue(result["active"])
        self.assertEqual(result["count"], 1)
        status, result = self.request("POST", f"/api/photographers/photos/{photo_id}/favorite", {})
        self.assertEqual(status, 200)
        self.assertTrue(result["active"])

        status, result = self.request("POST", f"/api/photographers/photos/{photo_id}/comments", {
            "body": "Очень красивый кадр!"
        })
        self.assertEqual(status, 201)
        status, result = self.request("GET", f"/api/photographers/photos/{photo_id}/comments")
        self.assertEqual(status, 200)
        self.assertEqual(result["comments"][0]["display_name"], "Книжный читатель")

        status, result = self.request("GET", "/api/photographers/albums")
        self.assertEqual(status, 200)
        self.assertEqual(result["albums"][0]["photo_count"], 1)
        status, result = self.request("POST", f"/api/photographers/photos/{photo_id}/album", {
            "album_id": None
        })
        self.assertEqual(status, 200)
        status, result = self.request("GET", "/api/photographers/albums")
        self.assertEqual(status, 200)
        self.assertEqual(result["albums"][0]["photo_count"], 0)
        status, result = self.request("POST", f"/api/photographers/photos/{photo_id}/album", {
            "album_id": album_id
        })
        self.assertEqual(status, 200)
        status, result = self.request("GET", "/api/photographers/albums")
        self.assertEqual(status, 200)
        self.assertEqual(result["albums"][0]["photo_count"], 1)

        request = Request(self.base_url + f"/api/photographers/photos/{photo_id}/image")
        with self.client.open(request) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get("Content-Type"), "image/png")
            self.assertEqual(response.read(), raw_photo)

        self.request("POST", "/api/logout", {})
        self.register("photo-outsider@example.com")
        status, _ = self.request("POST", "/api/photographers/photos", {
            "image_data": image_data,
            "title": "Чужой альбом",
            "album_id": album_id,
        })
        self.assertEqual(status, 404)
        status, _ = self.request("DELETE", f"/api/photographers/photos/{photo_id}", {})
        self.assertEqual(status, 403)

    def test_photographer_photo_can_be_edited_without_reuploading_image(self):
        owner = self.register("photo-edit-owner@example.com")
        image_data, raw_photo = make_test_photo_data()
        status, created = self.request("POST", "/api/photographers/photos", {
            "image_data": image_data, "title": "Исходный кадр",
            "description": "Старое описание", "category": "Природа",
            "tags": ["лес"],
        })
        self.assertEqual(status, 201, created)
        photo_id = created["photo"]["id"]

        status, updated = self.request("PATCH", f"/api/photographers/photos/{photo_id}", {
            "title": "Обновлённый кадр", "description": "Новое описание",
            "category": "Пейзаж", "tags": ["горы", "закат"],
        })
        self.assertEqual(status, 200, updated)
        self.assertEqual(updated["photo"]["title"], "Обновлённый кадр")
        self.assertEqual(updated["photo"]["description"], "Новое описание")
        self.assertEqual(updated["photo"]["category"], "Пейзаж")
        self.assertEqual(updated["photo"]["tags"], ["горы", "закат"])
        self.assertIn("?v=", updated["photo"]["image_url"])
        self.assertIn("?size=thumb&v=", updated["photo"]["thumbnail_url"])
        self.assertNotIn("image_data", updated["photo"])

        status, profile = self.request("GET", f"/api/photographers/{owner['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(profile["photos"][0]["title"], "Обновлённый кадр")
        with self.client.open(Request(self.base_url + f"/api/photographers/photos/{photo_id}/image")) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), raw_photo)

        self.request("POST", "/api/logout", {})
        self.register("photo-edit-outsider@example.com")
        status, _ = self.request("PATCH", f"/api/photographers/photos/{photo_id}", {
            "title": "Чужое изменение",
        })
        self.assertEqual(status, 403)

    def test_mongodb_author_directory_links_account_and_lists_published_works(self):
        uri = "mongodb://biblio-author-directory-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            author = self.register("mongo-author-directory@example.com")
            status, result = self.request("POST", "/api/books", {
                "title": "История в MongoDB",
                "author": "Имя автора",
                "genre": "Фантастика",
                "age_rating": "12+",
                "status": "published",
                "chapters": [{"title": "Глава", "content": "Текст."}],
            })
            self.assertEqual(status, 201)
            status, result = self.request("GET", "/api/authors")
            self.assertEqual(status, 200)
            self.assertEqual(result["authors"][0]["id"], author["id"])
            self.assertEqual(result["authors"][0]["book_count"], 1)
            self.assertIn("Имя автора", result["authors"][0]["author_names"])
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)

    def test_mongodb_photographer_gallery_and_social_actions(self):
        uri = "mongodb://biblio-photographer-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            db = server.get_mongo_database()
            self.assertIn("photo_id_1_user_id_1", db.photographer_likes.index_information())
            self.assertIn("photo_id_1_user_id_1", db.photographer_favorites.index_information())
            photographer = self.register("mongo-photographer@example.com")
            status, result = self.request("PATCH", "/api/photographers/profile", {
                "bio": "Снимаю город и природу.",
                "specialty": "Репортаж",
                "location": "Кишинёв",
                "website": "https://example.com",
            })
            self.assertEqual(status, 200)
            self.assertEqual(result["profile"]["specialty"], "Репортаж")

            status, result = self.request("POST", "/api/photographers/albums", {
                "title": "Городские кадры", "description": "Репортажи"
            })
            self.assertEqual(status, 201)
            album_id = result["album"]["id"]
            image_data, raw_photo = make_test_photo_data()
            status, result = self.request("POST", "/api/photographers/photos", {
                "image_data": image_data,
                "title": "Город просыпается",
                "description": "Утренний репортаж.",
                "category": "Город",
                "album_id": album_id,
                "tags": ["город"],
            })
            self.assertEqual(status, 201)
            photo_id = result["photo"]["id"]
            self.assertEqual(result["photo"]["album_id"], album_id)
            status, edited = self.request("PATCH", f"/api/photographers/photos/{photo_id}", {
                "title": "Город просыпается — обновлено",
                "description": "Отредактированный репортаж.",
                "tags": ["город", "утро"],
            })
            self.assertEqual(status, 200, edited)
            self.assertEqual(edited["photo"]["title"], "Город просыпается — обновлено")
            self.assertEqual(edited["photo"]["tags"], ["город", "утро"])
            self.assertNotIn("image_data", result["photo"])
            status, result = self.request("GET", "/api/photographers/albums")
            self.assertEqual(status, 200)
            self.assertEqual(result["albums"][0]["photo_count"], 1)

            status, result = self.request("GET", "/api/photographers/feed")
            self.assertEqual(status, 200)
            self.assertEqual(result["photos"][0]["display_name"], "Книжный читатель")
            self.assertEqual(result["photos"][0]["specialty"], "Репортаж")
            self.assertNotIn("image_data", result["photos"][0])

            status, result = self.request("POST", f"/api/photographers/photos/{photo_id}/like", {})
            self.assertEqual(status, 200)
            self.assertTrue(result["active"])
            status, result = self.request("POST", f"/api/photographers/photos/{photo_id}/comments", {
                "body": "Отличный кадр!"
            })
            self.assertEqual(status, 201)
            status, result = self.request("GET", f"/api/photographers/photos/{photo_id}/comments")
            self.assertEqual(status, 200)
            self.assertEqual(result["comments"][0]["display_name"], "Книжный читатель")

            status, result = self.request("GET", f"/api/photographers/{photographer['id']}")
            self.assertEqual(status, 200)
            self.assertEqual(result["photos"][0]["title"], "Город просыпается — обновлено")

            request = Request(self.base_url + f"/api/photographers/photos/{photo_id}/image")
            with self.client.open(request) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.read(), raw_photo)
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)

    def test_sqlite_photo_interaction_indexes_support_feed_queries(self):
        with server.connect_db() as db:
            for table, index_name in (
                ("photographer_likes", "photographer_likes_photo_idx"),
                ("photographer_favorites", "photographer_favorites_photo_idx"),
            ):
                index_names = {
                    row["name"] for row in db.execute(f"PRAGMA index_list({table})")
                }
                self.assertIn(index_name, index_names)
                plan = db.execute(
                    f"EXPLAIN QUERY PLAN SELECT COUNT(*) FROM {table} WHERE photo_id = ?",
                    (1,),
                ).fetchall()
                self.assertTrue(
                    any(index_name in row["detail"] for row in plan),
                    f"{table} feed count query should use {index_name}",
                )

    def test_author_directory_links_account_and_lists_published_works(self):
        author = self.register("author-directory@example.com")
        status, result = self.request("POST", "/api/books", {
            "title": "История под псевдонимом",
            "author": "Тихий Автор",
            "genre": "Проза",
            "age_rating": "12+",
            "status": "published",
            "chapters": [{"title": "Начало", "content": "Текст первой главы."}],
        })
        self.assertEqual(status, 201)
        status, result = self.request("GET", "/api/authors")
        self.assertEqual(status, 200)
        self.assertEqual(len(result["authors"]), 1)
        profile = result["authors"][0]
        self.assertEqual(profile["id"], author["id"])
        self.assertEqual(profile["display_name"], "Книжный читатель")
        self.assertEqual(profile["book_count"], 1)
        self.assertIn("Тихий Автор", profile["author_names"])

    def test_public_profile_includes_only_published_books(self):
        author = self.register("profile-author@example.com")
        draft = {
            "title": "Закрытый черновик",
            "author": "Автор",
            "genre": "Фэнтези",
            "age_rating": "12+",
            "description": "Этот текст не должен попасть в публичный профиль.",
            "status": "draft",
            "chapters": [],
        }
        self.assertEqual(self.request("POST", "/api/books", draft)[0], 201)
        published = {
            **draft,
            "title": "Открытая история",
            "description": "Книга автора для читателей.",
            "status": "published",
            "chapters": [{"title": "Начало", "content": "Текст опубликованной главы."}],
        }
        self.assertEqual(self.request("POST", "/api/books", published)[0], 201)
        self.request("POST", "/api/logout", {})
        self.register("profile-visitor@example.com")
        status, result = self.request("GET", f"/api/users/{author['id']}")
        self.assertEqual(status, 200)
        profile = result["user"]
        self.assertEqual(profile["books_count"], 1)
        self.assertEqual(len(profile["books"]), 1)
        self.assertEqual(profile["books"][0]["title"], "Открытая история")
        self.assertNotIn("chapters", profile["books"][0])
        self.assertNotIn("Закрытый черновик", json.dumps(profile, ensure_ascii=False))

    def test_public_user_directory_search_and_privacy(self):
        first = self.register("directory-first@example.com")
        self.request("POST", "/api/logout", {})
        second = self.register("directory-second@example.com")
        status, result = self.request("GET", f"/api/users?q={quote('Книжный')}")
        self.assertEqual(status, 200)
        self.assertEqual(result["total"], 2)
        self.assertTrue(all("email" not in user for user in result["users"]))
        status, result = self.request("GET", "/api/users?q=" + quote("книжный"))
        self.assertEqual(status, 200)
        self.assertEqual(result["total"], 2)
        self.assertTrue(any(user["is_self"] for user in result["users"]))
        self.assertTrue(all("email" not in user for user in result["users"]))
        status, result = self.request("GET", "/api/users?q=not-a-real-name")
        self.assertEqual(status, 200)
        self.assertEqual(result["users"], [])

    def test_book_reviews_create_update_delete_and_public_visibility(self):
        self.register("review-author@example.com")
        book = self.request("POST", "/api/books", {
            "title": "Книга для отзывов", "author": "Автор", "genre": "Романы",
            "age_rating": "12+", "status": "published",
            "chapters": [{"title": "Глава", "content": "Текст"}],
        })[1]["book"]
        book_id = book["id"]
        status, result = self.request("POST", f"/api/books/{book_id}/reviews", {"content": "Авторский отзыв"})
        self.assertEqual(status, 403)
        self.request("POST", "/api/logout", {})
        self.register("review-reader@example.com")
        status, result = self.request("POST", f"/api/books/{book_id}/reviews", {"content": "Очень понравилась история!"})
        self.assertEqual(status, 200)
        status, result = self.request("GET", f"/api/books/{book_id}/reviews")
        self.assertEqual(status, 200)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["my_review"]["content"], "Очень понравилась история!")
        self.assertEqual(result["reviews"][0]["author"]["display_name"], "Книжный читатель")
        status, result = self.request("POST", f"/api/books/{book_id}/reviews", {"content": "Новый текст отзыва"})
        self.assertEqual(status, 200)
        status, result = self.request("GET", f"/api/books/{book_id}/reviews")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["reviews"][0]["content"], "Новый текст отзыва")
        status, result = self.request("POST", f"/api/books/{book_id}/reviews", {"content": "нет"})
        self.assertEqual(status, 400)
        status, result = self.request("DELETE", f"/api/books/{book_id}/reviews", {})
        self.assertEqual(status, 200)
        status, result = self.request("GET", f"/api/books/{book_id}/reviews")
        self.assertEqual(result["reviews"], [])

    def test_mongodb_book_reviews(self):
        uri = "mongodb://biblio-reviews-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            self.register("mongo-review-author@example.com")
            book = self.request("POST", "/api/books", {
                "title": "Mongo книга отзывов", "author": "Автор", "genre": "Романы",
                "age_rating": "12+", "status": "published",
                "chapters": [{"title": "Глава", "content": "Текст"}],
            })[1]["book"]
            self.request("POST", "/api/logout", {})
            self.register("mongo-review-reader@example.com")
            status, result = self.request("POST", f"/api/books/{book['id']}/reviews", {
                "content": "Хорошая книга!"
            })
            self.assertEqual(status, 200)
            status, result = self.request("GET", f"/api/books/{book['id']}/reviews")
            self.assertEqual(status, 200)
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["my_review"]["content"], "Хорошая книга!")
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            client.close()

    def test_reading_stats_and_personalized_recommendations(self):
        self.register("reading-insights@example.com")
        first = self.request("POST", "/api/books", {
            "title": "Любимая фантастика", "author": "Автор", "genre": "Фантастика",
            "age_rating": "12+", "tags": ["космос", "приключения"], "status": "published",
            "chapters": [{"title": "Глава", "content": "Текст"}],
        })[1]["book"]
        candidate = self.request("POST", "/api/books", {
            "title": "Другая фантастика", "author": "Другой автор", "genre": "Фантастика",
            "age_rating": "12+", "tags": ["космос"], "status": "published",
            "chapters": [{"title": "Глава", "content": "Текст"}],
        })[1]["book"]
        self.request("PUT", f"/api/library/{first['id']}", {
            "status": "completed", "chapter": 0, "is_favorite": True
        })
        status, result = self.request("GET", "/api/reading/stats")
        self.assertEqual(status, 200)
        self.assertEqual(result["books_in_library"], 1)
        self.assertEqual(result["completed_books"], 1)
        self.assertEqual(result["favorite_books"], 1)
        self.assertEqual(result["chapters_read"], 1)
        status, result = self.request("GET", "/api/reading/recommendations")
        self.assertEqual(status, 200)
        self.assertEqual(result["books"][0]["id"], candidate["id"])
        self.assertNotIn(first["id"], [book["id"] for book in result["books"]])

    def test_mongodb_reading_stats_and_recommendations(self):
        uri = "mongodb://biblio-reading-insights-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            self.register("mongo-reading-insights@example.com")
            first = self.request("POST", "/api/books", {
                "title": "Mongo любимая", "author": "Автор", "genre": "Фантастика",
                "age_rating": "12+", "tags": ["космос"], "status": "published",
                "chapters": [{"title": "Глава", "content": "Текст"}],
            })[1]["book"]
            candidate = self.request("POST", "/api/books", {
                "title": "Mongo похожая", "author": "Автор 2", "genre": "Фантастика",
                "age_rating": "12+", "tags": ["космос"], "status": "published",
                "chapters": [{"title": "Глава", "content": "Текст"}],
            })[1]["book"]
            self.request("PUT", f"/api/library/{first['id']}", {
                "status": "completed", "chapter": 0, "is_favorite": True
            })
            status, result = self.request("GET", "/api/reading/stats")
            self.assertEqual(status, 200)
            self.assertEqual(result["completed_books"], 1)
            status, result = self.request("GET", "/api/reading/recommendations")
            self.assertEqual(status, 200)
            self.assertEqual(result["books"][0]["id"], candidate["id"])
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            client.close()

    def test_reader_bookmarks_create_update_delete_and_are_private(self):
        author = self.register("bookmark-author@example.com")
        status, result = self.request("POST", "/api/books", {
            "title": "Книга с закладками",
            "author": "Автор",
            "genre": "Фантастика",
            "age_rating": "12+",
            "status": "published",
            "chapters": [
                {"title": "Глава 1", "content": "Текст 1"},
                {"title": "Глава 2", "content": "Текст 2"},
            ],
        })
        self.assertEqual(status, 201)
        book_id = result["book"]["id"]
        self.request("POST", "/api/logout", {})
        self.register("bookmark-reader@example.com")
        status, result = self.request("POST", f"/api/books/{book_id}/bookmarks", {
            "chapter": 1, "note": "Вернуться к этому моменту"
        })
        self.assertEqual(status, 200)
        self.assertEqual(result["bookmark"]["chapter"], 1)
        status, result = self.request("GET", f"/api/books/{book_id}/bookmarks")
        self.assertEqual(status, 200)
        self.assertEqual(len(result["bookmarks"]), 1)
        self.assertEqual(result["bookmarks"][0]["note"], "Вернуться к этому моменту")
        status, result = self.request("POST", f"/api/books/{book_id}/bookmarks", {
            "chapter": 1, "note": "Обновлённая заметка"
        })
        self.assertEqual(status, 200)
        status, result = self.request("GET", f"/api/books/{book_id}/bookmarks")
        self.assertEqual(result["bookmarks"][0]["note"], "Обновлённая заметка")
        status, result = self.request("DELETE", f"/api/books/{book_id}/bookmarks", {
            "chapter": 1
        })
        self.assertEqual(status, 200)
        status, result = self.request("GET", f"/api/books/{book_id}/bookmarks")
        self.assertEqual(result["bookmarks"], [])
        status, result = self.request("POST", f"/api/books/{book_id}/bookmarks", {
            "chapter": 9, "note": ""
        })
        self.assertEqual(status, 400)

    def test_mongodb_reader_bookmarks(self):
        uri = "mongodb://biblio-bookmarks-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            self.register("mongo-bookmark-author@example.com")
            status, result = self.request("POST", "/api/books", {
                "title": "Mongo bookmark book",
                "author": "Mongo author",
                "genre": "Фантастика",
                "age_rating": "12+",
                "status": "published",
                "chapters": [{"title": "Глава", "content": "Текст"}],
            })
            self.assertEqual(status, 201)
            book_id = result["book"]["id"]
            status, result = self.request("POST", f"/api/books/{book_id}/bookmarks", {
                "chapter": 0, "note": "Заметка"
            })
            self.assertEqual(status, 200)
            status, result = self.request("GET", f"/api/books/{book_id}/bookmarks")
            self.assertEqual(status, 200)
            self.assertEqual(result["bookmarks"][0]["note"], "Заметка")
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            client.close()

    def test_user_library_persists_progress_and_favorites(self):
        user = self.register("library-sync@example.com")
        status, result = self.request("POST", "/api/books", {
            "title": "Синхронизированная книга",
            "author": "Автор",
            "genre": "Фантастика",
            "age_rating": "12+",
            "status": "published",
            "chapters": [
                {"title": "Глава 1", "content": "Первый текст"},
                {"title": "Глава 2", "content": "Второй текст"},
            ],
        })
        self.assertEqual(status, 201)
        book_id = result["book"]["id"]
        status, result = self.request("PUT", f"/api/library/{book_id}", {
            "status": "reading", "chapter": 1, "is_favorite": True
        })
        self.assertEqual(status, 200)
        status, result = self.request("GET", "/api/library")
        self.assertEqual(status, 200)
        self.assertEqual(result["items"][0]["book_id"], book_id)
        self.assertEqual(result["items"][0]["chapter"], 1)
        self.assertTrue(result["items"][0]["is_favorite"])

        self.request("POST", "/api/logout", {})
        self.register("library-sync-reader-two@example.com")
        status, result = self.request("GET", "/api/library")
        self.assertEqual(status, 200)
        self.assertEqual(result["items"], [])

        self.request("POST", "/api/logout", {})
        status, result = self.request("POST", "/api/login", {
            "email": "library-sync@example.com", "password": "secure-pass-123"
        })
        self.assertEqual(status, 200)
        status, result = self.request("PUT", f"/api/library/{book_id}", {
            "status": "completed", "chapter": 1, "is_favorite": False
        })
        self.assertEqual(status, 200)
        self.assertEqual(result["item"]["status"], "completed")
        status, result = self.request("PUT", f"/api/library/{book_id}", {
            "status": "none", "chapter": 0, "is_favorite": False
        })
        self.assertTrue(result["deleted"])
        status, result = self.request("GET", "/api/library")
        self.assertEqual(result["items"], [])

    def test_user_library_rejects_invalid_values_and_private_books(self):
        self.register("library-validation@example.com")
        status, result = self.request("POST", "/api/books", {
            "title": "Черновик",
            "author": "Автор",
            "genre": "Романы",
            "age_rating": "12+",
            "status": "draft",
        })
        self.assertEqual(status, 201)
        book_id = result["book"]["id"]
        status, result = self.request("PUT", f"/api/library/{book_id}", {
            "status": "reading", "chapter": -1, "is_favorite": True
        })
        self.assertEqual(status, 404)
        status, result = self.request("PUT", f"/api/library/999999", {
            "status": "reading", "chapter": 0, "is_favorite": True
        })
        self.assertEqual(status, 404)

    def test_followed_author_publications_appear_in_activity_feed(self):
        author = self.register("feed-author@example.com")
        status, result = self.request("POST", "/api/books", {
            "title": "Новая история в ленте",
            "author": "Автор ленты",
            "genre": "Фантастика",
            "age_rating": "12+",
            "status": "published",
            "chapters": [{"title": "Глава 1", "content": "Начало истории"}],
        })
        self.assertEqual(status, 201)
        self.request("POST", "/api/logout", {})
        reader = self.register("feed-reader@example.com")
        status, result = self.request("GET", "/api/feed")
        self.assertEqual(status, 200)
        self.assertEqual(result["items"], [])
        status, result = self.request("POST", f"/api/users/{author['id']}/follow", {})
        self.assertEqual(status, 200)
        status, result = self.request("GET", "/api/feed")
        self.assertEqual(status, 200)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["book"]["title"], "Новая история в ленте")
        self.assertEqual(result["items"][0]["user"]["id"], author["id"])

    def test_social_routes_require_auth_for_following(self):
        first = self.register("social-auth-first@example.com")
        self.request("POST", "/api/logout", {})
        second = self.register("social-auth-second@example.com")
        self.request("POST", "/api/logout", {})
        status, result = self.request("POST", f"/api/users/{first['id']}/follow", {})
        self.assertEqual(status, 401)
        status, result = self.request("GET", "/api/notifications")
        self.assertEqual(status, 401)

    def test_verification_email_is_sent_through_google_apps_script(self):
        original_url = server.GMAIL_SCRIPT_URL
        original_secret = server.GMAIL_SCRIPT_SECRET
        server.GMAIL_SCRIPT_URL = "https://script.google.com/macros/s/test/exec"
        server.GMAIL_SCRIPT_SECRET = "test-shared-secret"
        try:
            response = type("Response", (), {
                "__enter__": lambda self: self,
                "__exit__": lambda self, *args: None,
                "read": lambda self: b'{"accepted":true}',
            })()
            with patch("server.urllib.request.urlopen", return_value=response) as urlopen:
                result = server.send_verification_email(
                    "reader@example.com", "Тестовый читатель", "123456"
                )
                self.assertEqual(result, {"accepted": True})
                urlopen.assert_called_once()
                request = urlopen.call_args.args[0]
                self.assertEqual(request.full_url, server.GMAIL_SCRIPT_URL)
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(request.get_header("Content-type"), "application/json")
                payload = json.loads(request.data.decode("utf-8"))
                self.assertEqual(payload["secret"], "test-shared-secret")
                self.assertEqual(payload["to"], "reader@example.com")
                self.assertEqual(payload["name"], "Тестовый читатель")
                self.assertIn("123456", payload["text"])
                self.assertIn("123456", payload["html"])
                self.assertEqual(urlopen.call_args.kwargs["timeout"], 20)
        finally:
            server.GMAIL_SCRIPT_URL = original_url
            server.GMAIL_SCRIPT_SECRET = original_secret

    def test_registration_requires_six_digit_email_verification(self):
        original_script_url = server.GMAIL_SCRIPT_URL
        original_script_secret = server.GMAIL_SCRIPT_SECRET
        original_email_code_secret = os.environ.get("EMAIL_CODE_SECRET")
        original_sender = server.send_verification_email
        sent = {}
        os.environ["EMAIL_CODE_SECRET"] = "registration-test-secret-" + ("x" * 40)
        server.GMAIL_SCRIPT_URL = "https://script.google.com/macros/s/test/exec"
        server.GMAIL_SCRIPT_SECRET = "test-shared-secret"
        server.send_verification_email = lambda email, name, code: sent.update(
            {"email": email, "name": name, "code": code}
        )
        try:
            status, result = self.request(
                "POST",
                "/api/register",
                {
                    "email": "verified-reader@example.com",
                    "display_name": "Проверенный читатель",
                    "password": "secure-pass-123",
                },
            )
            self.assertEqual(status, 202)
            self.assertTrue(result["verification_required"])
            self.assertEqual(result["email"], "verified-reader@example.com")
            self.assertEqual(sent["email"], "verified-reader@example.com")
            self.assertEqual(len(sent["code"]), 6)
            self.assertTrue(sent["code"].isdigit())

            status, result = self.request("GET", "/api/me")
            self.assertEqual(status, 200)
            self.assertIsNone(result["user"])

            status, result = self.request(
                "POST",
                "/api/verify-email",
                {"email": "verified-reader@example.com", "code": "000000" if sent["code"] != "000000" else "000001"},
            )
            self.assertEqual(status, 401)

            status, result = self.request(
                "POST",
                "/api/verify-email",
                {"email": "verified-reader@example.com", "code": sent["code"]},
            )
            self.assertEqual(status, 201)
            self.assertEqual(result["user"]["email"], "verified-reader@example.com")
            status, result = self.request("GET", "/api/me")
            self.assertEqual(status, 200)
            self.assertEqual(result["user"]["email"], "verified-reader@example.com")
        finally:
            server.GMAIL_SCRIPT_URL = original_script_url
            server.GMAIL_SCRIPT_SECRET = original_script_secret
            if original_email_code_secret is None:
                os.environ.pop("EMAIL_CODE_SECRET", None)
            else:
                os.environ["EMAIL_CODE_SECRET"] = original_email_code_secret
            server.send_verification_email = original_sender

    def test_mongodb_registration_requires_six_digit_email_verification(self):
        uri = "mongodb://biblio-email-verification-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        original_script_url = server.GMAIL_SCRIPT_URL
        original_script_secret = server.GMAIL_SCRIPT_SECRET
        original_email_code_secret = os.environ.get("EMAIL_CODE_SECRET")
        original_sender = server.send_verification_email
        sent = {}
        os.environ["EMAIL_CODE_SECRET"] = "mongo-registration-test-secret-" + ("x" * 40)
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        server.GMAIL_SCRIPT_URL = "https://script.google.com/macros/s/test/exec"
        server.GMAIL_SCRIPT_SECRET = "test-shared-secret"
        server.send_verification_email = lambda email, name, code: sent.update(
            {"email": email, "name": name, "code": code}
        )
        try:
            server.initialize_db()
            status, result = self.request(
                "POST",
                "/api/register",
                {
                    "email": "mongo-verified-reader@example.com",
                    "display_name": "Mongo читатель",
                    "password": "secure-pass-123",
                },
            )
            self.assertEqual(status, 202)
            self.assertTrue(result["verification_required"])
            self.assertEqual(sent["email"], "mongo-verified-reader@example.com")
            self.assertEqual(len(sent["code"]), 6)
            self.assertTrue(sent["code"].isdigit())

            status, result = self.request(
                "POST",
                "/api/verify-email",
                {"email": "mongo-verified-reader@example.com", "code": sent["code"]},
            )
            self.assertEqual(status, 201)
            self.assertEqual(result["user"]["email"], "mongo-verified-reader@example.com")
            status, result = self.request("GET", "/api/me")
            self.assertEqual(status, 200)
            self.assertEqual(result["user"]["email"], "mongo-verified-reader@example.com")
        finally:
            server.MONGODB_URI = original_uri
            server.GMAIL_SCRIPT_URL = original_script_url
            server.GMAIL_SCRIPT_SECRET = original_script_secret
            if original_email_code_secret is None:
                os.environ.pop("EMAIL_CODE_SECRET", None)
            else:
                os.environ["EMAIL_CODE_SECRET"] = original_email_code_secret
            server.send_verification_email = original_sender
            server._MONGO_CLIENTS.pop(uri, None)
            client.close()

    def test_dnd_combat_tracks_monster_health_damage_healing_and_events(self):
        state = server.game_combat_transition(
            "start",
            {"monsters": ["Гоблин | 14 | 7", "Орк | | 15/18", "Скелет"]},
            [],
        )
        self.assertTrue(state["active"])
        goblin = next(item for item in state["combatants"] if item["name"] == "Гоблин")
        orc = next(item for item in state["combatants"] if item["name"] == "Орк")
        skeleton = next(item for item in state["combatants"] if item["name"] == "Скелет")
        self.assertEqual((goblin["initiative"], goblin["hp"], goblin["max_hp"]), (14, 7, 7))
        self.assertEqual((orc["hp"], orc["max_hp"]), (15, 18))
        self.assertIsNone(skeleton["hp"])

        state = server.game_combat_transition("damage", {"target_id": goblin["id"], "amount": 9}, [], state)
        goblin = next(item for item in state["combatants"] if item["id"] == goblin["id"])
        self.assertEqual(goblin["hp"], 0)
        self.assertIn("0/7)", state["events"][-1]["message"])
        state = server.game_combat_transition("heal", {"target_id": goblin["id"], "amount": 3}, [], state)
        goblin = next(item for item in state["combatants"] if item["id"] == goblin["id"])
        self.assertEqual(goblin["hp"], 3)
        self.assertIn("восстановил здоровье", state["events"][-1]["message"])
        with self.assertRaises(server.APIError):
            server.game_combat_transition("damage", {"target_id": skeleton["id"], "amount": 1}, [], state)
        with self.assertRaises(server.APIError):
            server.game_combat_transition("damage", {"target_id": goblin["id"], "amount": 0}, [], state)

    def test_dnd_combat_attack_roll_uses_armor_class_and_critical_damage(self):
        heroes = [{
            "user_id": 7, "name": "Следопыт", "dexterity": 14,
            "hp": 12, "max_hp": 12, "armor_class": 15,
        }]
        state = server.game_combat_transition(
            "start", {"monsters": ["Гоблин | 12 | 8 | 13"]}, heroes
        )
        hero = next(item for item in state["combatants"] if item["kind"] == "hero")
        goblin = next(item for item in state["combatants"] if item["kind"] == "monster")
        with patch("server.secrets.randbelow", return_value=19):
            state = server.game_combat_transition(
                "attack",
                {"attacker_id": hero["id"], "target_id": goblin["id"], "attack_bonus": 4, "damage": 3},
                heroes,
                state,
            )
        goblin = next(item for item in state["combatants"] if item["id"] == goblin["id"])
        self.assertEqual(goblin["hp"], 2)
        self.assertIn("критическое попадание", state["events"][-1]["message"])
        self.assertIn("6 HP", state["events"][-1]["message"])

    def test_dnd_combat_attack_misses_when_roll_is_one(self):
        state = server.game_combat_transition("start", {"monsters": ["Орк | 10 | 10 | 18"]}, [])
        orc = state["combatants"][0]
        attacker = {"id": "hero-test", "name": "Герой", "kind": "hero"}
        state["combatants"].append(attacker)
        with patch("server.secrets.randbelow", return_value=0):
            state = server.game_combat_transition(
                "attack",
                {"attacker_id": attacker["id"], "target_id": orc["id"], "attack_bonus": 30, "damage": 5},
                [],
                state,
            )
        orc = next(item for item in state["combatants"] if item["id"] == orc["id"])
        self.assertEqual(orc["hp"], 10)
        self.assertIn("промах", state["events"][-1]["message"])

    def test_dnd_spell_slots_are_validated_and_casts_consume_them(self):
        character = {
            "spells": ["Волшебная стрела", "Щит", "Свет"],
            "spell_slots_max": [2, 1, 0, 0, 0, 0, 0, 0, 0],
            "spell_slots": [2, 1, 0, 0, 0, 0, 0, 0, 0],
        }
        first = server.game_character_cast({"spell": "Волшебная стрела", "level": 1}, character)
        self.assertEqual(first["spell_slots"][0], 1)
        second = server.game_character_cast({"spell": "Щит", "level": 1}, {**character, "spell_slots": first["spell_slots"]})
        self.assertEqual(second["spell_slots"][0], 0)
        with self.assertRaises(server.APIError):
            server.game_character_cast({"spell": "Щит", "level": 1}, {**character, "spell_slots": second["spell_slots"]})
        cantrip = server.game_character_cast({"spell": "Свет", "level": 0}, {**character, "spell_slots": second["spell_slots"]})
        self.assertEqual(cantrip["spell_slots"], second["spell_slots"])
        with self.assertRaises(server.APIError):
            server.game_character_cast({"spell": "Неизвестное заклинание", "level": 0}, character)

    def test_dnd_healing_spells_restore_character_hp_without_exceeding_maximum(self):
        character = {
            "spells": ["Лечение ран", "Лечебное слово"],
            "hp": 4, "max_hp": 10,
            "spell_slots_max": [2, 0, 0, 0, 0, 0, 0, 0, 0],
            "spell_slots": [2, 0, 0, 0, 0, 0, 0, 0, 0],
        }
        with patch("server.secrets.randbelow", return_value=7):
            result = server.game_character_cast({"spell": "Лечение ран", "level": 1}, character)
        self.assertEqual(result["effect"], "healing")
        self.assertEqual(result["healing"], 6)
        self.assertEqual(result["hp"], 10)
        self.assertEqual(result["spell_slots"][0], 1)
        with self.assertRaises(server.APIError):
            server.game_character_cast({"spell": "Лечение ран", "level": 0}, character)

        full_health = {**character, "hp": 10, "spell_slots": [2, 0, 0, 0, 0, 0, 0, 0, 0]}
        with patch("server.secrets.randbelow", return_value=0):
            result = server.game_character_cast({"spell": "Лечебное слово", "level": 1}, full_health)
        self.assertEqual(result["healing"], 0)
        self.assertEqual(result["hp"], 10)

        with patch("server.secrets.randbelow", return_value=7):
            upcast = server.game_character_cast(
                {"spell": "Лечение ран", "level": 2},
                {
                    **character, "hp": 1, "max_hp": 20,
                    "spell_slots_max": [2, 1, 0, 0, 0, 0, 0, 0, 0],
                    "spell_slots": [2, 1, 0, 0, 0, 0, 0, 0, 0],
                },
            )
        self.assertEqual(upcast["healing"], 16)
        self.assertEqual(upcast["hp"], 17)

    def test_dnd_spell_slot_configuration_rejects_invalid_counts(self):
        valid = {"spell_slots_max": [2, 1, 0, 0, 0, 0, 0, 0, 0], "spell_slots": [1, 0, 0, 0, 0, 0, 0, 0, 0]}
        result = server.game_character_spell_slots(valid)
        self.assertEqual(result["spell_slots_max"][0], 2)
        with self.assertRaises(server.APIError):
            server.game_character_spell_slots({"spell_slots_max": [1], "spell_slots": [1]})
        with self.assertRaises(server.APIError):
            server.game_character_spell_slots({"spell_slots_max": [1] * 9, "spell_slots": [2] + [0] * 8})

    def test_dnd_combat_rejects_invalid_monster_health(self):
        with self.assertRaises(server.APIError):
            server.game_combat_transition("start", {"monsters": ["Гоблин | 14 | 0/7"]}, [])
        with self.assertRaises(server.APIError):
            server.game_combat_transition("start", {"monsters": ["Гоблин | nope | 7"]}, [])

    def test_report_targets_must_exist_and_be_public(self):
        owner = self.register("report-target-owner@example.com")
        published = self.request("POST", "/api/books", {
            "title": "Книга для жалобы", "author": "Автор", "genre": "Фантастика",
            "age_rating": "12+", "status": "published",
            "chapters": [{"title": "Глава", "content": "Текст"}],
        })[1]["book"]
        draft = self.request("POST", "/api/books", {
            "title": "Черновик для жалобы", "author": "Автор", "genre": "Фантастика",
            "age_rating": "12+", "status": "draft",
            "chapters": [{"title": "Глава", "content": "Текст"}],
        })[1]["book"]
        image_data, _ = make_test_photo_data()
        photo = self.request("POST", "/api/photographers/photos", {
            "image_data": image_data, "title": "Фото для жалобы", "category": "Пейзаж",
        })[1]["photo"]

        self.request("POST", "/api/logout", {})
        reporter = self.register("report-target-reporter@example.com")

        def report(target_type, target_id, details="Проверка жалобы."):
            return self.request("POST", "/api/reports", {
                "target_type": target_type,
                "target_id": target_id,
                "reason": "other",
                "details": details,
            })

        status, result = report("user", owner["id"])
        self.assertEqual(status, 201, result)
        status, result = report("user", reporter["id"])
        self.assertEqual(status, 400)
        status, result = report("user", 999999)
        self.assertEqual(status, 404)
        status, result = report("book", published["id"])
        self.assertEqual(status, 201, result)
        status, result = report("book", draft["id"])
        self.assertEqual(status, 404)
        status, result = report("book", 999999)
        self.assertEqual(status, 404)
        status, result = report("book", published["id"] + 0.5)
        self.assertEqual(status, 400)
        status, result = report("photo", photo["id"])
        self.assertEqual(status, 201, result)
        status, result = report("photo", 999999)
        self.assertEqual(status, 404)
        status, result = report("site", 123456)
        self.assertEqual(status, 201, result)
        with server.connect_db() as db:
            saved = db.execute(
                "SELECT target_id FROM moderation_reports WHERE id=?",
                (result["report_id"],),
            ).fetchone()
            self.assertEqual(saved["target_id"], 0)
        status, result = report("site", 0, "")
        self.assertEqual(status, 400)

    def test_mongodb_report_targets_must_exist_and_be_public(self):
        uri = "mongodb://biblio-report-targets-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            owner = self.register("mongo-report-owner@example.com")
            published = self.request("POST", "/api/books", {
                "title": "Mongo книга для жалобы", "author": "Автор", "genre": "Фантастика",
                "age_rating": "12+", "status": "published",
                "chapters": [{"title": "Глава", "content": "Текст"}],
            })[1]["book"]
            draft = self.request("POST", "/api/books", {
                "title": "Mongo черновик", "author": "Автор", "genre": "Фантастика",
                "age_rating": "12+", "status": "draft",
                "chapters": [{"title": "Глава", "content": "Текст"}],
            })[1]["book"]
            image_data, _ = make_test_photo_data()
            photo = self.request("POST", "/api/photographers/photos", {
                "image_data": image_data, "title": "Mongo фото для жалобы",
                "category": "Пейзаж",
            })[1]["photo"]
            self.request("POST", "/api/logout", {})
            reporter = self.register("mongo-report-reporter@example.com")

            status, result = self.request("POST", "/api/reports", {
                "target_type": "book", "target_id": published["id"],
                "reason": "other", "details": "Проверка.",
            })
            self.assertEqual(status, 201, result)
            status, result = self.request("POST", "/api/reports", {
                "target_type": "book", "target_id": draft["id"],
                "reason": "other", "details": "Проверка.",
            })
            self.assertEqual(status, 404)
            status, result = self.request("POST", "/api/reports", {
                "target_type": "photo", "target_id": photo["id"],
                "reason": "other", "details": "Проверка.",
            })
            self.assertEqual(status, 201, result)
            status, result = self.request("POST", "/api/reports", {
                "target_type": "user", "target_id": owner["id"],
                "reason": "other", "details": "Проверка.",
            })
            self.assertEqual(status, 201, result)
            status, result = self.request("POST", "/api/reports", {
                "target_type": "user", "target_id": reporter["id"],
                "reason": "other", "details": "Проверка.",
            })
            self.assertEqual(status, 400)
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            client.close()

    def test_admin_moderation_search_reports_and_user_deletion(self):
        with patch.dict("os.environ", {"BIBLIO_ADMIN_EMAIL": "owner@example.com"}):
            owner = self.register("owner@example.com")
            status, result = self.request("GET", "/api/admin/me")
            self.assertEqual(status, 200)
            self.assertTrue(result["admin"])

            self.request("POST", "/api/logout", {})
            reporter = self.register("reporter@example.com")
            status, _ = self.request("GET", "/api/admin/me")
            self.assertEqual(status, 403)

            self.request("POST", "/api/logout", {})
            status, owner_login = self.request("POST", "/api/login", {
                "email": "owner@example.com",
                "password": "secure-pass-123",
            })
            self.assertEqual(status, 200, owner_login)

            status, report = self.request("POST", "/api/reports", {
                "target_type": "user",
                "target_id": reporter["id"],
                "reason": "spam",
                "details": "Проверка очереди модерации.",
            })
            self.assertEqual(status, 201, report)

            self.request("POST", "/api/logout", {})
            status, login = self.request("POST", "/api/login", {
                "email": "owner@example.com",
                "password": "secure-pass-123",
            })
            self.assertEqual(status, 200)
            self.assertEqual(login["user"]["id"], owner["id"])

            status, search = self.request("GET", "/api/admin/search?q=reporter")
            self.assertEqual(status, 200)
            self.assertTrue(any(item["type"] == "user" and item["id"] == reporter["id"] for item in search["results"]))

            status, queue = self.request("GET", "/api/admin/reports")
            self.assertEqual(status, 200)
            item = next(item for item in queue["reports"] if item["id"] == report["report_id"])
            self.assertEqual(item["target_title"], reporter["display_name"])
            self.assertEqual(item["status"], "new")

            status, updated = self.request("PATCH", f"/api/admin/reports/{report['report_id']}", {"status": "reviewed"})
            self.assertEqual(status, 200)
            status, queue = self.request("GET", "/api/admin/reports")
            self.assertEqual(status, 200)
            item = next(item for item in queue["reports"] if item["id"] == report["report_id"])
            self.assertEqual(item["status"], "reviewed")

            status, deleted = self.request("DELETE", f"/api/admin/users/{reporter['id']}", {})
            self.assertEqual(status, 200)
            self.assertTrue(deleted["ok"])

            status, queue = self.request("GET", "/api/admin/reports")
            self.assertEqual(status, 200)
            item = next(item for item in queue["reports"] if item["id"] == report["report_id"])
            self.assertEqual(item["target_title"], "Объект удалён")

            status, protected = self.request("DELETE", f"/api/admin/users/{owner['id']}", {})
            self.assertEqual(status, 403)

    def test_achievements_catalog_and_account_progress(self):
        user = self.register()
        status, result = self.request("GET", "/api/achievements")
        self.assertEqual(status, 200)
        self.assertEqual(result["summary"]["total"], 150)
        self.assertEqual(len(result["achievements"]), 150)
        self.assertEqual(
            {tier: sum(1 for item in result["achievements"] if item["tier"] == tier) for tier in range(1, 6)},
            {1: 30, 2: 30, 3: 30, 4: 30, 5: 30},
        )
        self.assertEqual(sum(item["points"] for item in result["achievements"]), 5700)
        self.assertTrue(next(item for item in result["achievements"] if item["id"] == 1)["unlocked"])
        self.assertEqual(result["summary"]["unlocked"], 1)

        today = datetime.datetime.now(datetime.timezone.utc).date()
        with server.connect_db() as db:
            for offset in range(1, 7):
                day = (today - datetime.timedelta(days=offset)).isoformat()
                db.execute(
                    "INSERT OR IGNORE INTO user_activity_days (user_id, activity_date) VALUES (?, ?)",
                    (user["id"], day),
                )
        status, streak_result = self.request("GET", "/api/achievements")
        self.assertEqual(status, 200)
        week_streak = next(item for item in streak_result["achievements"] if item["id"] == 56)
        self.assertTrue(week_streak["enabled"])
        self.assertTrue(week_streak["unlocked"])
        self.assertEqual(week_streak["current"], 7)

        status, refreshed = self.request("GET", "/api/achievements")
        self.assertEqual(status, 200)
        self.assertEqual(refreshed["summary"]["unlocked"], streak_result["summary"]["unlocked"])
        self.assertEqual(refreshed["summary"]["points"], streak_result["summary"]["points"])

    def test_achievements_derive_author_genre_photo_and_tier_metrics(self):
        user = self.register("achievement-metrics@example.com")
        book_ids = []
        for index in range(5):
            status, result = self.request("POST", "/api/books", {
                "title": f"Книга для метрик {index + 1}",
                "author": f"Автор метрик {index + 1}",
                "genre": "Фантастика",
                "age_rating": "12+",
                "status": "published",
                "chapters": [{"title": "Глава", "content": "Текст книги."}],
            })
            self.assertEqual(status, 201, result)
            book_ids.append(result["book"]["id"])

        image_data, _ = make_test_photo_data()
        for category in ("Природа", "Город", "Портрет", "Архитектура", "Улица"):
            status, result = self.request("POST", "/api/photographers/photos", {
                "image_data": image_data,
                "title": "Фото для достижения " + category,
                "category": category,
            })
            self.assertEqual(status, 201, result)

        tier_three_ids = [
            item["id"] for item in server.ACHIEVEMENT_CATALOG if item["tier"] == 3
        ]
        with server.connect_db() as db:
            for book_id in book_ids:
                db.execute(
                    "INSERT INTO user_book_library(user_id,book_id,status,chapter) VALUES(?,?,'completed',0)",
                    (user["id"], book_id),
                )
            for achievement_id in tier_three_ids:
                db.execute(
                    "INSERT OR IGNORE INTO user_achievements(user_id,achievement_id,unlocked_at) VALUES(?,?,?)",
                    (user["id"], achievement_id, server.utc_timestamp()),
                )

        status, result = self.request("GET", "/api/achievements")
        self.assertEqual(status, 200)
        achievements = {item["id"]: item for item in result["achievements"]}
        for achievement_id, expected in (
            (37, 5), (57, 5), (73, 5), (120, 30), (147, 30),
        ):
            with self.subTest(achievement_id=achievement_id):
                self.assertTrue(achievements[achievement_id]["enabled"])
                self.assertEqual(achievements[achievement_id]["current"], expected)
        for achievement_id in (37, 57, 73, 120):
            self.assertTrue(achievements[achievement_id]["unlocked"])

    def test_mongodb_achievements_derive_persisted_metrics(self):
        uri = "mongodb://biblio-achievement-derived-metrics-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            user = self.register("mongo-achievement-metrics@example.com")
            book_ids = []
            for index in range(5):
                status, result = self.request("POST", "/api/books", {
                    "title": f"Mongo книга для метрик {index + 1}",
                    "author": f"Mongo автор {index + 1}",
                    "genre": "Фантастика",
                    "age_rating": "12+",
                    "status": "published",
                    "chapters": [{"title": "Глава", "content": "Текст книги."}],
                })
                self.assertEqual(status, 201, result)
                book_ids.append(result["book"]["id"])
            db = server.get_mongo_database()
            for book_id in book_ids:
                db.user_book_library.insert_one({
                    "user_id": user["id"], "book_id": book_id,
                    "status": "completed", "chapter": 0,
                })

            image_data, _ = make_test_photo_data()
            for category in ("Природа", "Город", "Портрет", "Архитектура", "Улица"):
                status, result = self.request("POST", "/api/photographers/photos", {
                    "image_data": image_data, "title": "Mongo фото " + category,
                    "category": category,
                })
                self.assertEqual(status, 201, result)

            tier_three_ids = [
                item["id"] for item in server.ACHIEVEMENT_CATALOG if item["tier"] == 3
            ]
            db.user_achievements.insert_many([
                {"user_id": user["id"], "achievement_id": achievement_id,
                 "unlocked_at": server.utc_timestamp()}
                for achievement_id in tier_three_ids
            ])
            status, result = self.request("GET", "/api/achievements")
            self.assertEqual(status, 200, result)
            achievements = {item["id"]: item for item in result["achievements"]}
            for achievement_id, expected in (
                (37, 5), (57, 5), (73, 5), (120, 30), (147, 30),
            ):
                with self.subTest(achievement_id=achievement_id):
                    self.assertTrue(achievements[achievement_id]["enabled"])
                    self.assertEqual(achievements[achievement_id]["current"], expected)
            for achievement_id in (37, 57, 73, 120):
                self.assertTrue(achievements[achievement_id]["unlocked"])
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            client.close()

    def test_book_club_topics_messages_notifications_and_achievements(self):
        owner = self.register("club-owner@example.com")
        topic_ids = []
        for index in range(3):
            status, result = self.request("POST", "/api/club/topics", {
                "title": f"Тема обсуждения {index + 1}",
                "body": "Обсудим впечатления от прочитанного.",
                "category": "Чтение",
            })
            self.assertEqual(status, 201, result)
            topic_ids.append(result["topic"]["id"])
        for index in range(5):
            status, result = self.request("POST", f"/api/club/topics/{topic_ids[index % 3]}/messages", {
                "body": f"Сообщение участника {index + 1}",
            })
            self.assertEqual(status, 201, result)

        status, listing = self.request("GET", "/api/club/topics")
        self.assertEqual(status, 200)
        self.assertEqual(listing["total"], 3)
        self.assertEqual(listing["topics"][0]["message_count"], 2)
        status, discussion = self.request("GET", f"/api/club/topics/{topic_ids[0]}/messages")
        self.assertEqual(status, 200)
        self.assertEqual(len(discussion["messages"]), 2)

        self.request("POST", "/api/logout", {})
        self.register("club-replier@example.com")
        status, reply = self.request("POST", f"/api/club/topics/{topic_ids[0]}/messages", {
            "body": "Спасибо за интересную тему!",
        })
        self.assertEqual(status, 201, reply)
        self.request("POST", "/api/logout", {})
        status, login = self.request("POST", "/api/login", {
            "email": "club-owner@example.com", "password": "secure-pass-123",
        })
        self.assertEqual(status, 200, login)
        status, notifications = self.request("GET", "/api/notifications")
        self.assertEqual(status, 200)
        self.assertTrue(any(item["type"] == "club_message" for item in notifications["notifications"]))

        status, result = self.request("GET", "/api/achievements")
        self.assertEqual(status, 200)
        achievements = {item["id"]: item for item in result["achievements"]}
        for achievement_id, expected in ((48, 3), (49, 5), (77, 3), (134, 3)):
            self.assertTrue(achievements[achievement_id]["enabled"])
            self.assertEqual(achievements[achievement_id]["current"], expected)
        for achievement_id in (48, 49, 77):
            self.assertTrue(achievements[achievement_id]["unlocked"])

    def test_mongodb_book_club_topics_messages_and_achievements(self):
        uri = "mongodb://biblio-book-club-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            owner = self.register("mongo-club-owner@example.com")
            topic_ids = []
            for index in range(3):
                status, result = self.request("POST", "/api/club/topics", {
                    "title": f"Mongo тема {index + 1}", "body": "Обсуждение книги.",
                    "category": "Чтение",
                })
                self.assertEqual(status, 201, result)
                topic_ids.append(result["topic"]["id"])
            for index in range(5):
                status, result = self.request("POST", f"/api/club/topics/{topic_ids[index % 3]}/messages", {
                    "body": f"Mongo сообщение {index + 1}",
                })
                self.assertEqual(status, 201, result)
            status, listing = self.request("GET", "/api/club/topics")
            self.assertEqual(status, 200)
            self.assertEqual(listing["total"], 3)
            self.request("POST", "/api/logout", {})
            self.register("mongo-club-replier@example.com")
            status, reply = self.request("POST", f"/api/club/topics/{topic_ids[0]}/messages", {
                "body": "Ответ участника клуба.",
            })
            self.assertEqual(status, 201, reply)
            self.request("POST", "/api/logout", {})
            status, login = self.request("POST", "/api/login", {
                "email": "mongo-club-owner@example.com", "password": "secure-pass-123",
            })
            self.assertEqual(status, 200, login)
            status, notifications = self.request("GET", "/api/notifications")
            self.assertEqual(status, 200)
            self.assertTrue(any(item["type"] == "club_message" for item in notifications["notifications"]))
            status, result = self.request("GET", "/api/achievements")
            self.assertEqual(status, 200, result)
            achievements = {item["id"]: item for item in result["achievements"]}
            for achievement_id, expected in ((48, 3), (49, 5), (77, 3), (134, 3)):
                self.assertTrue(achievements[achievement_id]["enabled"])
                self.assertEqual(achievements[achievement_id]["current"], expected)
            for achievement_id in (48, 49, 77):
                self.assertTrue(achievements[achievement_id]["unlocked"])
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            client.close()

    def test_docker_image_includes_achievement_catalog(self):
        dockerfile = (Path(server.ROOT) / "Dockerfile").read_text(encoding="utf-8")
        self.assertRegex(dockerfile, r"COPY[^\n]*achievements\.json")

    def test_static_site_is_served_by_the_application_server(self):
        request = Request(self.base_url + "/", method="GET")
        with self.client.open(request) as response:
            self.assertEqual(response.status, 200)
            self.assertIn("Biblio", response.read().decode("utf-8"))
        for path in ("/catalog", "/authors", "/photographers", "/club", "/games", "/games/dnd", "/games/dnd/play", "/games/chess", "/games/chess/play", "/library", "/settings", "/community", "/achievements", "/users/123"):
            with self.subTest(path=path), self.client.open(self.base_url + path) as response:
                self.assertEqual(response.status, 200)
                page = response.read().decode("utf-8")
                self.assertIn('data-page-link="catalog"', page)
                self.assertIn('id="settings-page"', page)
        with self.client.open(self.base_url + "/styles.css?v=43") as response:
            self.assertEqual(response.status, 200)
            self.assertIn("text/css", response.headers.get("Content-Type", ""))
            self.assertNotIn(".photographers-page", response.read().decode("utf-8"))
        with self.client.open(self.base_url + "/photographers-theme.css?v=1") as response:
            self.assertEqual(response.status, 200)
            self.assertIn("text/css", response.headers.get("Content-Type", ""))
            photographer_styles = response.read().decode("utf-8")
            self.assertIn(".photographers-page", photographer_styles)
            self.assertIn(".photographers-photo-dialog", photographer_styles)
        for path in ("/server.py", "/data/biblio.sqlite3"):
            with self.subTest(path=path), self.assertRaises(HTTPError) as error:
                self.client.open(self.base_url + path)
            self.assertEqual(error.exception.code, 404)
            error.exception.close()


    def test_dnd_solo_owner_can_create_hero_and_advance_story(self):
        self.register("solo-dnd-owner@example.com")
        status, created = self.request(
            "POST",
            "/api/games",
            {
                "name": "Одиночное приключение",
                "catalog_game_slug": "dnd",
                "game_mode": "solo",
                "scenario_id": "ashfall",
            },
        )
        self.assertEqual(status, 201, created)
        game_id = created["game"]["id"]
        self.assertEqual("solo", created["game"]["game_mode"])

        status, hero = self.request(
            "POST",
            f"/api/games/{game_id}/characters",
            {"name": "Элара", "race": "Эльф", "class_name": "Следопыт"},
        )
        self.assertEqual(status, 201, hero)
        self.assertEqual("Элара", hero["character"]["name"])

        status, story = self.request(
            "POST", f"/api/games/{game_id}/story", {"choice_id": "inspect"}
        )
        self.assertEqual(status, 200, story)
        self.assertEqual(1, story["story_state"]["scene_index"])
        self.assertEqual("Осмотреть следы и колодец", story["story_state"]["history"][0]["choice"])

    def test_dnd_solo_story_rejects_stale_concurrent_choice(self):
        self.register("solo-dnd-race@example.com")
        status, created = self.request(
            "POST",
            "/api/games",
            {
                "name": "Проверка конфликта сцен",
                "catalog_game_slug": "dnd",
                "game_mode": "solo",
                "scenario_id": "ashfall",
            },
        )
        self.assertEqual(status, 201, created)
        game_id = created["game"]["id"]

        status, hero = self.request(
            "POST",
            f"/api/games/{game_id}/characters",
            {"name": "Элара", "race": "Эльф", "class_name": "Следопыт"},
        )
        self.assertEqual(status, 201, hero)

        def simulate_concurrent_story_update(state, choice_id, character):
            newer_state = dict(state)
            newer_state["concurrent_marker"] = "saved by another request"
            with server.connect_db() as db:
                db.execute(
                    "UPDATE games SET story_state = ? WHERE id = ?",
                    (json.dumps(newer_state, ensure_ascii=False), game_id),
                )
            return dict(state)

        with patch("server.dnd_solo_transition", side_effect=simulate_concurrent_story_update):
            status, result = self.request(
                "POST", f"/api/games/{game_id}/story", {"choice_id": "inspect"}
            )

        self.assertEqual(status, 409, result)
        self.assertTrue(any("Сцена уже изменилась" in str(value) for value in result.values()))
        with server.connect_db() as db:
            row = db.execute("SELECT story_state FROM games WHERE id = ?", (game_id,)).fetchone()
        saved_state = json.loads(row["story_state"])
        self.assertEqual(saved_state["concurrent_marker"], "saved by another request")
        self.assertEqual(saved_state["scene_index"], 0)


    def test_bunker_reveal_uses_atomic_counter_update(self):
        class FakeCollection:
            def __init__(self):
                self.call = None

            def update_one(self, query, update, **kwargs):
                self.call = (query, update, kwargs)
                return SimpleNamespace(matched_count=1)

        class FakeDatabase:
            def __init__(self):
                self.bunker_rooms = FakeCollection()

        db = FakeDatabase()
        revealed = {"user_id": 17, "category": "profession", "value": "Врач"}
        self.assertTrue(bunker_reveal_card(db, "AB12CD", 17, "profession", revealed, 1234))

        query, update, kwargs = db.bunker_rooms.call
        self.assertEqual(query["status"], "started")
        self.assertEqual(query["players"], {
            "$elemMatch": {"user_id": 17, "alive": {"$ne": False}}
        })
        self.assertIn("revealed_cards", query)
        self.assertEqual(update["$push"]["revealed_cards"], revealed)
        self.assertEqual(update["$inc"], {"players.$.revealed_count": 1})
        self.assertNotIn("players", update.get("$set", {}))
        self.assertEqual(kwargs, {})

    def test_bunker_reveal_returns_conflict_when_atomic_update_matches_nothing(self):
        class FakeCollection:
            def update_one(self, query, update, **kwargs):
                return SimpleNamespace(matched_count=0)

        class FakeDatabase:
            bunker_rooms = FakeCollection()

        self.assertFalse(bunker_reveal_card(
            FakeDatabase(), "AB12CD", 17, "profession",
            {"user_id": 17, "category": "profession"}, 1234
        ))


    def test_email_change_requires_confirmation_and_resets_sessions(self):
        with patch.dict(os.environ, {"BIBLIO_EMAIL_VERIFICATION": ""}, clear=False):
            user = self.register("email-old@example.com")
        sent = {}
        with patch.dict(os.environ, {
            "BIBLIO_EMAIL_VERIFICATION": "1",
            "EMAIL_CODE_SECRET": "e" * 64,
        }, clear=False), patch.object(
            server, "send_verification_email",
            side_effect=lambda email, name, code: sent.update({"email": email, "code": code}),
        ):
            status, result = self.request(
                "POST", "/api/account/email-change",
                {"email": "email-new@example.com", "current_password": "secure-pass-123"},
            )
            self.assertEqual(status, 202)
            self.assertEqual(sent["email"], "email-new@example.com")
            status, result = self.request(
                "POST", "/api/account/email-change/verify",
                {"code": sent["code"]},
            )
            self.assertEqual(status, 200)
            self.assertEqual(result["user"]["email"], "email-new@example.com")
            status, result = self.request("GET", "/api/me")
            self.assertEqual(status, 200)
            self.assertEqual(result["user"]["email"], "email-new@example.com")
            with server.connect_db() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions WHERE user_id = ?", (user["id"],)).fetchone()[0], 1)

    def test_email_verification_attempts_cannot_exceed_five(self):
        sent = {}
        with patch.dict(os.environ, {
            "BIBLIO_EMAIL_VERIFICATION": "1",
            "EMAIL_CODE_SECRET": "v" * 64,
        }, clear=False), patch.object(
            server, "send_verification_email",
            side_effect=lambda email, name, code: sent.update({"code": code}),
        ):
            status, result = self.request(
                "POST", "/api/register",
                {"email": "attempt-limit@example.com", "display_name": "Проверка", "password": "secure-pass-123"},
            )
            self.assertEqual(status, 202)
            for _ in range(server.EMAIL_CODE_MAX_ATTEMPTS):
                status, _ = self.request(
                    "POST", "/api/verify-email",
                    {"email": "attempt-limit@example.com", "code": "000000" if sent["code"] != "000000" else "000001"},
                )
                self.assertEqual(status, 401)
            status, _ = self.request(
                "POST", "/api/verify-email",
                {"email": "attempt-limit@example.com", "code": sent["code"]},
            )
            self.assertEqual(status, 429)

    def test_login_is_rate_limited_per_client(self):
        for _ in range(10):
            status, _ = self.request(
                "POST", "/api/login",
                {"email": "missing-user@example.com", "password": "wrong-password"},
            )
            self.assertEqual(status, 401)
        status, _ = self.request(
            "POST", "/api/login",
            {"email": "missing-user@example.com", "password": "wrong-password"},
        )
        self.assertEqual(status, 429)

    def test_login_is_rate_limited_per_email_across_client_ips(self):
        with patch.dict(os.environ, {"BIBLIO_TRUST_PROXY_HEADERS": "1"}, clear=False):
            for index in range(10):
                status, _ = self.request(
                    "POST",
                    "/api/login",
                    {"email": "distributed-attempt@example.com", "password": "wrong-password"},
                    headers={"X-Forwarded-For": f"198.51.100.{index + 1}"},
                )
                self.assertEqual(status, 401)
            status, result = self.request(
                "POST",
                "/api/login",
                {"email": "distributed-attempt@example.com", "password": "wrong-password"},
                headers={"X-Forwarded-For": "198.51.100.99"},
            )
            self.assertEqual(status, 429)
            self.assertIn("email", result["error"].lower())

    def test_head_returns_get_status_without_a_body(self):
        for path in ("/", "/health"):
            request = Request(self.base_url + path, method="HEAD")
            with self.subTest(path=path), self.client.open(request) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.read(), b"")
                self.assertEqual(response.headers.get("X-Frame-Options"), "DENY")
                policy = response.headers.get("Content-Security-Policy", "")
                self.assertIn("script-src 'self'", policy)
                script_policy = next(
                    (item.strip() for item in policy.split(";") if item.strip().startswith("script-src ")),
                    "",
                )
                self.assertEqual(script_policy, "script-src 'self'")

    def test_chess_room_uses_long_invitation_code(self):
        self.register("chess-owner@example.com")
        status, result = self.request(
            "POST", "/api/chess/rooms",
            {"name": "Проверка длинного кода", "time_control": "10+0"},
        )
        self.assertEqual(status, 201)
        code = result["room"]["code"]
        self.assertEqual(len(code), 16)
        self.request("POST", "/api/logout", {})
        self.register("chess-guest@example.com")
        status, result = self.request("POST", f"/api/chess/rooms/{code}/join", {})
        self.assertEqual(status, 200)

    def test_bunker_room_uses_long_invitation_code(self):
        uri = "mongodb://biblio-bunker-code-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            self.register("bunker-owner@example.com")
            status, result = self.request(
                "POST", "/api/bunker/rooms",
                {"max_players": 6},
            )
            self.assertEqual(status, 201)
            code = result["room"]["code"]
            self.assertEqual(len(code), 16)
            self.request("POST", "/api/logout", {})
            self.register("bunker-guest@example.com")
            status, result = self.request("POST", f"/api/bunker/rooms/{code}/join", {})
            self.assertEqual(status, 200)
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            client.close()

    def test_mongodb_account_deletion_cleans_game_and_photographer_data(self):
        uri = "mongodb://biblio-account-cleanup-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            user = self.register("mongo-cleanup@example.com")
            status, game = self.request(
                "POST", "/api/games",
                {"name": "Удаляемая кампания", "access": "private", "catalog_game_slug": "dnd"},
            )
            self.assertEqual(status, 201)
            game_id = game["game"]["id"]
            status, chess = self.request("POST", "/api/chess/rooms", {"name": "Удаляемая партия"})
            self.assertEqual(status, 201)
            status, bunker = self.request("POST", "/api/bunker/rooms", {"max_players": 6})
            self.assertEqual(status, 201)
            status, photo = self.request(
                "POST", "/api/photographers/photos",
                {"title": "Удаляемое фото", "description": "", "category": "Тест", "tags": [], "image_data": make_test_photo_data()[0]},
            )
            self.assertEqual(status, 201)
            photo_id = photo["photo"]["id"]
            db = server.get_mongo_database()
            for index, collection in enumerate(("game_characters", "game_sessions", "xp_history")):
                db[collection].insert_one({"id": 999000000 + index, "game_id": game_id, "user_id": user["id"]})
            db.game_catalog_ratings.insert_one({"user_id": user["id"], "game_slug": "dnd"})
            for collection in ("photographer_likes", "photographer_favorites", "photographer_comments"):
                db[collection].insert_one({"user_id": user["id"], "photo_id": photo_id})
            db.newsletter_subscribers.insert_one({"email": user["email"]})
            status, result = self.request("DELETE", "/api/account", {"current_password": "secure-pass-123"})
            self.assertEqual(status, 200)
            self.assertEqual(db.users.count_documents({"id": user["id"]}), 0)
            self.assertEqual(db.games.count_documents({"id": game_id}), 0)
            self.assertEqual(db.chess_rooms.count_documents({"code": chess["room"]["code"]}), 0)
            self.assertEqual(db.bunker_rooms.count_documents({"code": bunker["room"]["code"]}), 0)
            for collection in (
                "game_participants", "game_characters", "game_sessions", "xp_history",
                "game_catalog_ratings", "photographer_profiles", "photographer_photos",
                "photographer_likes", "photographer_favorites", "photographer_comments",
                "sessions", "newsletter_subscribers",
            ):
                self.assertEqual(db[collection].count_documents({}), 0, collection)
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            client.close()

    def test_docker_image_copies_game_pages(self):
        dockerfile = Path(__file__).with_name("Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY --chown=app:app games/ ./games/", dockerfile)



    def test_sqlite_account_deletion_cleans_chess_opponent_identity(self):
        self.register("chess-white@example.com")
        status, result = self.request("POST", "/api/chess/rooms", {"name": "Партия"})
        self.assertEqual(status, 201)
        code = result["room"]["code"]
        self.request("POST", "/api/logout", {})
        self.register("chess-black@example.com")
        status, result = self.request("POST", f"/api/chess/rooms/{code}/join", {})
        self.assertEqual(status, 200)
        status, result = self.request(
            "DELETE", "/api/account",
            {"current_password": "secure-pass-123"},
        )
        self.assertEqual(status, 200)
        with server.connect_db() as db:
            room = db.execute("SELECT black_id, black_name, status FROM chess_rooms WHERE code = ?", (code,)).fetchone()
        self.assertIsNone(room["black_id"])
        self.assertEqual(room["black_name"], "")
        self.assertEqual(room["status"], "finished")



if __name__ == "__main__":
    unittest.main()
