import http.cookiejar
import json
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPCookieProcessor, Request, build_opener

import server
import mongomock


class BiblioServerTests(unittest.TestCase):
    def setUp(self):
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

    def request(self, method, path, payload=None):
        body = json.dumps(payload).encode() if payload is not None else None
        request = Request(
            self.base_url + path,
            data=body,
            method=method,
            headers={"Content-Type": "application/json"} if body else {},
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
        status, result = self.request("GET", "/api/stats")
        self.assertEqual(status, 200)
        self.assertEqual(result["registered_accounts"], 2)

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
            status, result = self.request(
                "POST",
                "/api/books",
                {
                    "title": "Книга в MongoDB",
                    "author": "Автор",
                    "genre": "Фантастика",
                    "age_rating": "12+",
                    "status": "published",
                    "chapters": [{"title": "Глава", "content": "Текст главы"}],
                },
            )
            self.assertEqual(status, 201)
            book_id = result["book"]["id"]
            self.assertEqual(result["book"]["chapter_count"], 1)
            self.assertEqual(result["book"]["chapters"][0]["position"], 1)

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
                "join_code": "RAID-42",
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

        status, result = self.request(
            "POST",
            f"/api/games/{game_id}/characters",
            {
                "name": "Элин",
                "class_name": "Воин",
                "race": "Человек",
                "strength": 16,
                "hp": 18,
                "max_hp": 22,
                "armor_class": 15,
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(result["character"]["name"], "Элин")
        self.assertEqual(result["character"]["race"], "Человек")
        for ability in ("strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma"):
            self.assertGreaterEqual(result["character"][ability], 3)
            self.assertLessEqual(result["character"][ability], 18)
        self.assertEqual(result["character"]["hp"], result["character"]["max_hp"])
        self.assertEqual(result["character"]["hp"], max(1, 10 + (result["character"]["constitution"] - 10) // 2))
        self.assertEqual(result["character"]["armor_class"], 10)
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
                    "join_code": "MONGO-1",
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
            status, result = self.request(
                "POST",
                f"/api/games/{game_id}/characters",
                {"name": "Свет", "class_name": "Маг", "race": "Эльф", "wisdom": 14},
            )
            self.assertEqual(status, 201)
            self.assertGreaterEqual(result["character"]["wisdom"], 3)
            self.assertLessEqual(result["character"]["wisdom"], 18)
            self.assertEqual(result["character"]["hp"], result["character"]["max_hp"])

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
            status, result = self.request(
                "POST",
                f"/api/games/{game_id}/sessions",
                {"user_id": guest["id"], "title": "Бой", "xp_awarded": 120},
            )
            self.assertEqual(status, 201)
            status, result = self.request("GET", f"/api/games/{game_id}")
            self.assertEqual(status, 200)
            self.assertEqual(result["game"]["heroes"][0]["xp"], 120)
            self.assertEqual(result["game"]["heroes"][0]["level"], 2)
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

    def test_changing_email_requires_password_and_updates_profile(self):
        self.register()
        status, _ = self.request(
            "PATCH",
            "/api/account",
            {
                "display_name": "Новое имя",
                "email": "new@example.com",
                "current_password": "",
            },
        )
        self.assertEqual(status, 401)
        status, result = self.request(
            "PATCH",
            "/api/account",
            {
                "display_name": "Новое имя",
                "email": "new@example.com",
                "current_password": "secure-pass-123",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["user"]["display_name"], "Новое имя")
        self.assertEqual(result["user"]["email"], "new@example.com")
        status, result = self.request("GET", "/api/me")
        self.assertEqual(status, 200)
        self.assertEqual(result["user"]["email"], "new@example.com")

    def test_profile_bio_and_avatar_round_trip(self):
        self.register()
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
        self.assertEqual(result["user"]["avatar_url"], avatar)

        status, result = self.request("GET", "/api/me")
        self.assertEqual(status, 200)
        self.assertEqual(result["user"]["bio"], "Люблю книги и фотографию.")
        self.assertEqual(result["user"]["avatar_url"], avatar)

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

        image_data = "data:image/png;base64,aGVsbG8="
        status, result = self.request("POST", "/api/photographers/photos", {
            "image_data": image_data,
            "title": "Утренний свет",
            "description": "Первый кадр портфолио.",
            "category": "Природа",
            "tags": ["утро", "свет"],
        })
        self.assertEqual(status, 201)
        photo_id = result["photo"]["id"]
        self.assertNotIn("image_data", result["photo"])
        self.assertTrue(result["photo"]["image_url"].endswith(f"/{photo_id}/image"))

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

        status, result = self.request("POST", "/api/photographers/albums", {
            "title": "Пейзажи", "description": "Лучшие виды"
        })
        self.assertEqual(status, 201)
        album_id = result["album"]["id"]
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
            self.assertEqual(response.read(), b"hello")

        self.request("POST", "/api/logout", {})
        self.register("photo-outsider@example.com")
        status, _ = self.request("DELETE", f"/api/photographers/photos/{photo_id}", {})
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
            photographer = self.register("mongo-photographer@example.com")
            status, result = self.request("PATCH", "/api/photographers/profile", {
                "bio": "Снимаю город и природу.",
                "specialty": "Репортаж",
                "location": "Кишинёв",
                "website": "https://example.com",
            })
            self.assertEqual(status, 200)
            self.assertEqual(result["profile"]["specialty"], "Репортаж")

            status, result = self.request("POST", "/api/photographers/photos", {
                "image_data": "data:image/png;base64,aGVsbG8=",
                "title": "Город просыпается",
                "description": "Утренний репортаж.",
                "category": "Город",
                "tags": ["город"],
            })
            self.assertEqual(status, 201)
            photo_id = result["photo"]["id"]
            self.assertNotIn("image_data", result["photo"])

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
            self.assertEqual(result["photos"][0]["title"], "Город просыпается")

            request = Request(self.base_url + f"/api/photographers/photos/{photo_id}/image")
            with self.client.open(request) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.read(), b"hello")
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)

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

    def test_reading_goal_and_history_persist_in_sqlite(self):
        self.register("reading-goal-reader@example.com")
        status, result = self.request("POST", "/api/books", {
            "title": "Книга для истории", "author": "Автор", "genre": "Фантастика",
            "age_rating": "12+", "status": "published",
            "chapters": [{"title": "Глава 1", "content": "Текст 1"}, {"title": "Глава 2", "content": "Текст 2"}],
        })
        self.assertEqual(status, 201)
        book_id = result["book"]["id"]
        status, default_goal = self.request("GET", "/api/reading/goal")
        self.assertEqual(status, 200)
        self.assertEqual(default_goal["target_books"], 12)
        status, goal = self.request("PUT", "/api/reading/goal", {"target_books": 24})
        self.assertEqual(status, 200)
        self.assertEqual(goal["target_books"], 24)
        status, saved_goal = self.request("GET", "/api/reading/goal")
        self.assertEqual(saved_goal["target_books"], 24)
        status, invalid = self.request("PUT", "/api/reading/goal", {"target_books": 0})
        self.assertEqual(status, 400)
        status, _ = self.request("PUT", f"/api/library/{book_id}", {
            "status": "completed", "chapter": 1, "is_favorite": False
        })
        self.assertEqual(status, 200)
        status, annual_goal = self.request("GET", "/api/reading/goal")
        self.assertEqual(annual_goal["completed_books"], 1)
        status, history = self.request("GET", "/api/reading/history")
        self.assertEqual(status, 200)
        self.assertEqual(len(history["items"]), 1)
        self.assertEqual(history["items"][0]["book_id"], book_id)
        self.assertEqual(history["items"][0]["chapter"], 1)
        self.request("POST", "/api/logout", {})
        self.register("reading-goal-other@example.com")
        status, other_goal = self.request("GET", "/api/reading/goal")
        self.assertEqual(other_goal["target_books"], 12)
        status, other_history = self.request("GET", "/api/reading/history")
        self.assertEqual(other_history["items"], [])

    def test_reading_goal_and_history_persist_in_mongodb(self):
        uri = "mongodb://biblio-reading-goal-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            self.register("mongo-reading-goal-reader@example.com")
            status, created = self.request("POST", "/api/books", {
                "title": "Mongo reader history", "author": "Mongo author",
                "genre": "Фантастика", "age_rating": "12+", "status": "published",
                "chapters": [{"title": "Глава 1", "content": "Текст 1"}, {"title": "Глава 2", "content": "Текст 2"}],
            })
            self.assertEqual(status, 201)
            book_id = created["book"]["id"]
            status, goal = self.request("PUT", "/api/reading/goal", {"target_books": 18})
            self.assertEqual(status, 200)
            self.assertEqual(goal["target_books"], 18)
            status, _ = self.request("PUT", f"/api/library/{book_id}", {
                "status": "completed", "chapter": 1, "is_favorite": False
            })
            self.assertEqual(status, 200)
            status, annual_goal = self.request("GET", "/api/reading/goal")
            self.assertEqual(annual_goal["completed_books"], 1)
            status, history = self.request("GET", "/api/reading/history")
            self.assertEqual(status, 200)
            self.assertEqual(history["items"][0]["title"], "Mongo reader history")
            self.assertEqual(history["items"][0]["status"], "completed")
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
        status, result = self.request("POST", f"/api/books/{book_id}/quotes", {
            "chapter": 1, "quote": "Это важный фрагмент текста."
        })
        self.assertEqual(status, 201)
        quote_id = result["quote"]["id"]
        status, result = self.request("GET", f"/api/books/{book_id}/quotes")
        self.assertEqual(status, 200)
        self.assertEqual(result["quotes"][0]["quote"], "Это важный фрагмент текста.")
        self.request("POST", "/api/logout", {})
        self.register("another-reader@example.com")
        status, result = self.request("GET", f"/api/books/{book_id}/quotes")
        self.assertEqual(status, 200)
        self.assertEqual(result["quotes"], [])
        status, result = self.request("DELETE", f"/api/books/{book_id}/quotes", {"id": quote_id})
        self.assertEqual(status, 200)
        status, result = self.request("POST", f"/api/books/{book_id}/quotes", {
            "chapter": 1, "quote": "x" * 1201
        })
        self.assertEqual(status, 400)
        self.request("POST", "/api/logout", {})
        self.register("bookmark-reader@example.com")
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
            status, result = self.request("POST", f"/api/books/{book_id}/quotes", {
                "chapter": 0, "quote": "Mongo quote fragment"
            })
            self.assertEqual(status, 201)
            quote_id = result["quote"]["id"]
            status, result = self.request("GET", f"/api/books/{book_id}/quotes")
            self.assertEqual(status, 200)
            self.assertEqual(result["quotes"][0]["quote"], "Mongo quote fragment")
            status, result = self.request("DELETE", f"/api/books/{book_id}/quotes", {"id": quote_id})
            self.assertEqual(status, 200)
            status, result = self.request("GET", f"/api/books/{book_id}/quotes")
            self.assertEqual(result["quotes"], [])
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
        original_sender = server.send_verification_email
        sent = {}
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
            server.send_verification_email = original_sender

    def test_mongodb_registration_requires_six_digit_email_verification(self):
        uri = "mongodb://biblio-email-verification-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        original_script_url = server.GMAIL_SCRIPT_URL
        original_script_secret = server.GMAIL_SCRIPT_SECRET
        original_sender = server.send_verification_email
        sent = {}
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

    def test_static_site_is_served_by_the_application_server(self):
        request = Request(self.base_url + "/", method="GET")
        with self.client.open(request) as response:
            self.assertEqual(response.status, 200)
            self.assertIn("Biblio", response.read().decode("utf-8"))
        for path in ("/catalog", "/authors", "/club", "/games/dnd", "/games/dnd/play", "/library", "/settings", "/community", "/users/123"):
            with self.subTest(path=path), self.client.open(self.base_url + path) as response:
                self.assertEqual(response.status, 200)
                page = response.read().decode("utf-8")
                self.assertIn('data-page-link="catalog"', page)
                self.assertIn('id="settings-page"', page)
        for path in ("/server.py", "/data/biblio.sqlite3"):
            with self.subTest(path=path), self.assertRaises(HTTPError) as error:
                self.client.open(self.base_url + path)
            self.assertEqual(error.exception.code, 404)
            error.exception.close()


    def test_expanded_card_catalog_sizes_and_uniqueness(self):
        self.assertEqual(server.BUNKER_CARD_COUNTS, server.EXPECTED_CARD_COUNTS)
        for category, (positive, negative) in server.BUNKER_CARD_POOLS.items():
            self.assertEqual(len(positive) + len(negative), server.EXPECTED_CARD_COUNTS[category])
            self.assertEqual(len(set(positive + negative)), len(positive) + len(negative))
            self.assertTrue(positive)
            self.assertTrue(negative)

    def test_age_generation_supports_normal_and_rare_ranges(self):
        normal_age = server.bunker_random_age(negative=False, rare_roll=1, age_roll=0)
        self.assertGreaterEqual(normal_age, 16)
        self.assertLessEqual(normal_age, 79)
        with patch("secrets.randbelow", side_effect=[2500]):
            rare_age = server.bunker_random_age(negative=False, rare_roll=0)
        self.assertGreaterEqual(rare_age, 500)
        self.assertLessEqual(rare_age, 3000)

    def test_bunker_rooms_accept_only_real_biblio_accounts(self):
        uri = "mongodb://bunker-human-only-test/"
        mongo_client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        original_client = self.client
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = mongo_client
        try:
            server.initialize_db()
            host = self.register("bunker-human-host@example.com")
            host_client = self.client
            status, created = self.request(
                "POST", "/api/bunker/rooms", {"max_players": 6, "bot_count": 4}
            )
            self.assertEqual(status, 201)
            code = created["room"]["code"]
            self.assertEqual(len(created["room"]["members"]), 1)
            self.assertFalse(any(member.get("is_bot") for member in created["room"]["members"]))
            status, blocked = self.request(
                "POST", f"/api/bunker/rooms/{code}/start",
                {"scenario": "classic", "difficulty": "normal"},
            )
            self.assertEqual(status, 409)

            guest_jar = http.cookiejar.CookieJar()
            guest_client = build_opener(HTTPCookieProcessor(guest_jar))
            self.client = guest_client
            guest = self.register("bunker-human-guest@example.com")
            status, joined = self.request("POST", f"/api/bunker/rooms/{code}/join", {})
            self.assertEqual(status, 200)
            status, ready = self.request(
                "POST", f"/api/bunker/rooms/{code}/ready", {"ready": True}
            )
            self.assertEqual(status, 200)

            self.client = host_client
            status, started = self.request(
                "POST", f"/api/bunker/rooms/{code}/start",
                {"scenario": "classic", "difficulty": "normal"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(len(started["room"]["players"]), 2)
            self.assertEqual(len(started["room"]["my_cards"]), 6)
            self.assertFalse(any(player.get("is_bot") for player in started["room"]["players"]))
            self.assertFalse(any(member.get("is_bot") for member in started["room"]["members"]))
            self.assertNotIn("private_cards", started["room"])

            self.client = guest_client
            status, guest_room = self.request("GET", f"/api/bunker/rooms/{code}")
            self.assertEqual(status, 200)
            self.assertEqual(len(guest_room["room"]["my_cards"]), 6)
            self.assertNotEqual(started["room"]["my_cards"], guest_room["room"]["my_cards"])
            self.assertNotIn("private_cards", guest_room["room"])
            self.assertTrue(all(player["user_id"] > 0 for player in guest_room["room"]["players"]))
        finally:
            self.client = original_client
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            mongo_client.close()

    def test_bunker_rooms_use_biblio_accounts_and_private_cards(self):
        uri = "mongodb://bunker-test/"
        mongo_client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        original_client = self.client
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = mongo_client
        try:
            server.initialize_db()
            host = self.register("bunker-host@example.com")
            host_client = self.client
            status, created = self.request("POST", "/api/bunker/rooms", {"max_players": 6})
            self.assertEqual(status, 201)
            code = created["room"]["code"]
            self.assertEqual(len(created["room"]["members"]), 1)
            self.assertEqual(created["room"]["members"][0]["user_id"], host["id"])

            guest_jar = http.cookiejar.CookieJar()
            guest_client = build_opener(HTTPCookieProcessor(guest_jar))
            self.client = guest_client
            guest = self.register("bunker-guest@example.com")
            status, joined = self.request("POST", f"/api/bunker/rooms/{code}/join", {})
            self.assertEqual(status, 200)
            self.assertEqual(len(joined["room"]["members"]), 2)
            self.assertEqual({m["user_id"] for m in joined["room"]["members"]}, {host["id"], guest["id"]})
            self.assertFalse(joined["room"]["members"][1]["ready"])
            self.client = host_client
            status, blocked = self.request(
                "POST", f"/api/bunker/rooms/{code}/start",
                {"scenario": "nuclear", "difficulty": "extreme"},
            )
            self.assertEqual(status, 409)
            self.client = guest_client
            status, ready = self.request("POST", f"/api/bunker/rooms/{code}/ready", {"ready": True})
            self.assertEqual(status, 200)
            self.assertTrue(ready["room"]["my_ready"])

            self.client = host_client
            status, lobby = self.request("GET", f"/api/bunker/rooms/{code}")
            self.assertEqual(status, 200)
            self.assertEqual(lobby["room"]["my_user_id"], host["id"])
            status, started = self.request(
                "POST", f"/api/bunker/rooms/{code}/start",
                {"scenario": "nuclear", "difficulty": "extreme"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(started["room"]["status"], "started")
            self.assertEqual(started["room"]["scenario"]["id"], "nuclear")
            self.assertEqual(started["room"]["difficulty"]["negative_card_chance"], 0.68)
            host_cards = started["room"]["my_cards"]
            self.assertEqual(len(host_cards), 6)

            self.client = guest_client
            status, guest_state = self.request("GET", f"/api/bunker/rooms/{code}")
            self.assertEqual(status, 200)
            self.assertEqual(guest_state["room"]["my_user_id"], guest["id"])
            guest_cards = guest_state["room"]["my_cards"]
            self.assertEqual(len(guest_cards), 6)
            self.assertNotIn("private_cards", guest_state["room"])
            self.assertNotIn("private_cards", started["room"])
            status, revealed = self.request(
                "POST", f"/api/bunker/rooms/{code}/action",
                {"type": "reveal", "category": guest_cards[0]["category"]},
            )
            self.assertEqual(status, 200)
            self.assertEqual(revealed["room"]["revealed_cards"][0]["user_id"], guest["id"])
            self.assertEqual(len(revealed["room"]["my_cards"]), 6)

            self.client = host_client
            status, host_state = self.request("GET", f"/api/bunker/rooms/{code}")
            self.assertEqual(status, 200)
            self.assertEqual(len(host_state["room"]["revealed_cards"]), 1)
            self.assertEqual(host_state["room"]["revealed_cards"][0]["value"], guest_cards[0]["value"])
            self.assertEqual(host_state["room"]["my_cards"], host_cards)

            self.client = guest_client
            self.request("POST", f"/api/bunker/rooms/{code}/action", {"type": "chat", "message": "Всем привет!"})
            self.client = host_client
            status, host_state = self.request("GET", f"/api/bunker/rooms/{code}")
            self.assertEqual(status, 200)
            self.assertTrue(any(message["text"] == "Всем привет!" for message in host_state["room"]["chat"]))

            self.request("POST", f"/api/bunker/rooms/{code}/action", {"type": "vote_start"})
            self.client = guest_client
            status, vote = self.request(
                "POST", f"/api/bunker/rooms/{code}/action",
                {"type": "vote", "target_user_id": host["id"]},
            )
            self.assertEqual(status, 200)
            self.client = host_client
            status, vote = self.request(
                "POST", f"/api/bunker/rooms/{code}/action",
                {"type": "vote", "target_user_id": guest["id"]},
            )
            self.assertEqual(status, 200)
            status, resolved = self.request(
                "POST", f"/api/bunker/rooms/{code}/action", {"type": "resolve_vote"}
            )
            self.assertEqual(status, 200)
            self.assertTrue(resolved["room"]["voting"]["open"])
            self.assertEqual(set(resolved["room"]["voting"]["tied_targets"]), {host["id"], guest["id"]})
            status, resolved = self.request("POST", f"/api/bunker/rooms/{code}/action", {"type": "tie_break", "target_user_id": guest["id"]})
            self.assertEqual(status, 200)
            self.assertEqual(resolved["room"]["status"], "finished")
            host_player = next(p for p in resolved["room"]["players"] if p["user_id"] == host["id"])
            guest_player = next(p for p in resolved["room"]["players"] if p["user_id"] == guest["id"])
            self.assertTrue(host_player["alive"])
            self.assertFalse(guest_player["alive"])
            self.assertEqual(resolved["room"]["survivors"][0]["user_id"], host["id"])
            self.assertIsNotNone(resolved["room"]["finished_at"])
        finally:
            self.client = original_client
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            mongo_client.close()

    def test_bunker_match_finishes_after_multiple_elimination_rounds(self):
        uri = "mongodb://bunker-multi-round-test/"
        mongo_client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        original_client = self.client
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = mongo_client
        try:
            server.initialize_db()
            players = []
            clients = []
            for index in range(4):
                jar = http.cookiejar.CookieJar()
                client = build_opener(HTTPCookieProcessor(jar))
                self.client = client
                user = self.register(f"bunker-round-{index}@example.com")
                players.append(user)
                clients.append(client)

            self.client = clients[0]
            status, created = self.request("POST", "/api/bunker/rooms", {"max_players": 4})
            self.assertEqual(status, 201)
            code = created["room"]["code"]

            for index in range(1, 4):
                self.client = clients[index]
                status, joined = self.request("POST", f"/api/bunker/rooms/{code}/join", {})
                self.assertEqual(status, 200)
                status, ready = self.request("POST", f"/api/bunker/rooms/{code}/ready", {"ready": True})
                self.assertEqual(status, 200)

            self.client = clients[0]
            categories = [
                ("profession", "Профессия"), ("age", "Возраст"), ("health", "Здоровье"),
                ("hobby", "Хобби"), ("baggage", "Багаж"), ("fact", "Особенность"),
            ]
            def bot_cards(profession, negative):
                values = {
                    "profession": profession, "age": "34 года", "health": "Полностью здоров",
                    "hobby": "Ориентирование", "baggage": "Набор инструментов",
                    "fact": "Сохраняет спокойствие в кризисе",
                }
                return [{"category": category, "label": label, "value": values[category],
                         "negative": negative if category == "profession" else False,
                         "revealed": False} for category, label in categories]
            # Deterministic dossiers make the bot decisions reproducible and auditable.
            prepared_cards = [
                bot_cards("Врач с поддельным дипломом", True),
                bot_cards("Инженер, уволенный за грубую ошибку", True),
                bot_cards("Системный администратор", False),
                bot_cards("Спасатель", False),
            ]
            with patch("bunker_online_api.bunker_make_cards", side_effect=prepared_cards):
                status, started = self.request("POST", f"/api/bunker/rooms/{code}/start", {"scenario": "classic", "difficulty": "normal"})
            self.assertEqual(status, 200)
            self.assertEqual(started["room"]["capacity"], 2)

            # Four independent test accounts act as bots with different survival priorities.
            bot_names = ["Ирина · врач", "Максим · инженер", "Алиса · биолог", "Денис · механик"]
            print("\n=== BUNKER BOT MATCH: CLASSIC / NORMAL ===")
            print("Комната:", code, "| Игроков: 4 | Мест в бункере: 2")
            print("Боты:", " · ".join(bot_names))
            discussion = [
                "Я врач. В кризисе критично лечить травмы и инфекции. Оценивайте навыки, а не только возраст.",
                "Я инженер. Без энергии, фильтрации и ремонта убежище долго не продержится. Нужны технические руки.",
                "Я биолог. Могу оценить воду, пищу и заражение. Но решение должно учитывать совместимость команды.",
                "Я механик. Умею чинить транспорт и генераторы. Не исключайте меня только из-за одного слабого параметра.",
            ]
            for client, message, bot in zip(clients, discussion, bot_names):
                self.client = client
                status, _ = self.request("POST", f"/api/bunker/rooms/{code}/action", {"type": "chat", "message": message})
                self.assertEqual(status, 200)
                print(bot + ":", message)

            print("\nРАСКРЫТИЕ ДОСЬЕ:")
            for client, bot in zip(clients, bot_names):
                self.client = client
                status, own_room = self.request("GET", f"/api/bunker/rooms/{code}")
                self.assertEqual(status, 200)
                profession = next(card for card in own_room["room"]["my_cards"] if card["category"] == "profession")
                status, _ = self.request("POST", f"/api/bunker/rooms/{code}/action", {"type": "reveal", "category": "profession"})
                self.assertEqual(status, 200)
                print(f"{bot}: {profession['label']} — {profession['value']}" + (" [негативная карта]" if profession["negative"] else ""))
            self.client = clients[0]
            with patch("server.secrets.choice", return_value=server.BUNKER_EVENTS[0]):
                status, _ = self.request("POST", f"/api/bunker/rooms/{code}/action", {"type": "event"})
            self.assertEqual(status, 200)
            status, event_room = self.request("GET", f"/api/bunker/rooms/{code}")
            self.assertEqual(status, 200)
            event = event_room["room"]["event"]
            print("\nСОБЫТИЕ:", event["title"], "—", event["description"])

            # Round one: bots discuss the profiles and vote out the weakest fit.
            print("\nРАУНД 1 — первое голосование:")
            self.request("POST", f"/api/bunker/rooms/{code}/action", {"type": "vote_start"})
            first_targets = [players[1]["id"], players[0]["id"], players[1]["id"], players[1]["id"]]
            for client, target in zip(clients, first_targets):
                self.client = client
                status, vote = self.request("POST", f"/api/bunker/rooms/{code}/action", {"type": "vote", "target_user_id": target})
                self.assertEqual(status, 200)
            self.client = clients[0]
            status, first_result = self.request("POST", f"/api/bunker/rooms/{code}/action", {"type": "resolve_vote"})
            self.assertEqual(status, 200)
            self.assertEqual(first_result["room"]["status"], "started")
            self.assertEqual(sum(1 for player in first_result["room"]["players"] if player["alive"]), 3)
            print("Голоса: Ирина → Максим; Максим → Ирина; Алиса → Максим; Денис → Максим.")
            print("Итог: Максим выбывает большинством 3:1: инженерный навык есть, но раскрыта грубая профессиональная ошибка. В игре осталось 3.")

            # Round two: two votes eliminate player two, leaving exactly two seats filled.
            self.request("POST", f"/api/bunker/rooms/{code}/action", {"type": "vote_start"})
            second_targets = [players[2]["id"], players[0]["id"], players[0]["id"]]
            for index, target in zip((0, 2, 3), second_targets):
                self.client = clients[index]
                status, vote = self.request("POST", f"/api/bunker/rooms/{code}/action", {"type": "vote", "target_user_id": target})
                self.assertEqual(status, 200)
            self.client = clients[0]
            status, final_state = self.request("POST", f"/api/bunker/rooms/{code}/action", {"type": "resolve_vote"})
            self.assertEqual(status, 200)
            self.assertEqual(final_state["room"]["status"], "finished")
            self.assertEqual(len(final_state["room"]["survivors"]), 2)
            self.assertEqual({player["user_id"] for player in final_state["room"]["survivors"]}, {players[2]["id"], players[3]["id"]})
            self.assertIsNotNone(final_state["room"]["finished_at"])
            self.assertIn("Бункер укомплектован", final_state["room"]["result"])
            print("\nРАУНД 2 — финальное голосование:")
            print("Голоса: Ирина → Алиса; Алиса → Ирина; Денис → Ирина.")
            print("Итог: Ирина выбывает большинством 2:1: медицинская компетенция не подтверждена из-за поддельного диплома.")
            print("ФИНАЛ:", final_state["room"]["result"])
            print("СТАТУС:", final_state["room"]["status"], "| ВЫЖИВШИЕ: Алиса · системный администратор и Денис · спасатель")
            print("Проверки: игра закрыта; 2 места заняты; выжившие сохранены; время завершения записано.")
            # A completed match must reject further game-changing actions.
            self.client = clients[0]
            status, _ = self.request("POST", f"/api/bunker/rooms/{code}/action", {"type": "vote_start"})
            self.assertEqual(status, 409)
            print("Контроль после финала: повторный запуск голосования отклонён (409).")
            print("=== MATCH COMPLETE ===")
        finally:
            self.client = original_client
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            mongo_client.close()

    def test_dnd_solo_mode_creates_owner_hero_and_advances_scenario(self):
        owner = self.register("solo-dnd@example.com")
        status, created = self.request("POST", "/api/games", {
            "name": "Одинокий путь",
            "description": "Приключение без ведущего.",
            "access": "public",
            "catalog_game_slug": "dnd",
            "game_mode": "solo",
            "scenario_id": "ashfall",
        })
        self.assertEqual(status, 201)
        game_id = created["game"]["id"]
        self.assertEqual(created["game"]["game_mode"], "solo")
        self.assertEqual(created["game"]["access"], "private")
        self.assertEqual(created["game"]["story_state"]["scene_index"], 0)

        status, hero = self.request("POST", f"/api/games/{game_id}/characters", {
            "name": "Элиан",
            "race": "Эльф",
        })
        self.assertEqual(status, 201)
        self.assertEqual(hero["character"]["name"], "Элиан")

        status, advanced = self.request("POST", f"/api/games/{game_id}/story", {
            "choice_id": "inspect",
        })
        self.assertEqual(status, 200)
        self.assertEqual(advanced["story_state"]["scene_index"], 1)
        self.assertEqual(len(advanced["story_state"]["history"]), 1)
        self.assertEqual(advanced["story_state"]["current_scene"]["title"], "Под часовней")

        status, refreshed = self.request("GET", f"/api/games/{game_id}")
        self.assertEqual(status, 200)
        self.assertEqual(refreshed["game"]["story_state"]["scene_index"], 1)

    def test_dnd_solo_mode_rejects_invalid_scenario_and_other_players(self):
        owner = self.register("solo-owner@example.com")
        status, _ = self.request("POST", "/api/games", {
            "name": "Неверный сценарий",
            "catalog_game_slug": "dnd",
            "game_mode": "solo",
            "scenario_id": "missing-scenario",
        })
        self.assertEqual(status, 400)

        status, created = self.request("POST", "/api/games", {
            "name": "Закрытое приключение",
            "catalog_game_slug": "dnd",
            "game_mode": "solo",
            "scenario_id": "wild-road",
        })
        self.assertEqual(status, 201)
        game_id = created["game"]["id"]
        self.request("POST", "/api/logout", {})
        guest = self.register("solo-guest@example.com")
        status, _ = self.request("POST", f"/api/games/{game_id}/join", {})
        self.assertIn(status, (403, 404))

    def test_chess_room_requires_two_real_players_and_enforces_legal_turns(self):
        white = self.register("chess-white@example.com")
        status, created = self.request("POST", "/api/chess/rooms", {"name": "Вечерняя партия", "time_control": "3+2"})
        self.assertEqual(status, 201)
        code = created["room"]["code"]
        self.assertEqual(created["room"]["status"], "waiting")
        self.assertEqual(created["room"]["legal_moves"], [])

        status, rooms = self.request("GET", "/api/chess/rooms")
        self.assertEqual(status, 200)
        self.assertIn(code, [room["code"] for room in rooms["rooms"]])

        self.request("POST", "/api/logout", {})
        black = self.register("chess-black@example.com")
        status, joined = self.request("POST", f"/api/chess/rooms/{code}/join", {})
        self.assertEqual(status, 200)
        self.assertEqual(joined["room"]["status"], "active")
        self.assertEqual(joined["room"]["black"]["id"], black["id"])
        self.assertEqual(joined["room"]["time_control"], "3+2")
        self.assertEqual(joined["room"]["clock"]["white_ms"], 180000)
        self.assertEqual(joined["room"]["clock"]["black_ms"], 180000)
        self.assertEqual(joined["room"]["legal_moves"], [])

        self.request("POST", "/api/logout", {})
        self.request("POST", "/api/login", {"email": white["email"], "password": "secure-pass-123"})
        status, white_room = self.request("GET", f"/api/chess/rooms/{code}")
        self.assertEqual(status, 200)
        self.assertIn("e2e4", white_room["room"]["legal_moves"])
        status, moved = self.request("POST", f"/api/chess/rooms/{code}/move", {"move": "e2e4"})
        self.assertEqual(status, 200)
        self.assertEqual(moved["room"]["moves"][-1]["san"], "e4")
        self.assertIn("fen_after", moved["room"]["moves"][-1])
        self.assertEqual(moved["room"]["turn"], "black")

        status, _ = self.request("POST", f"/api/chess/rooms/{code}/move", {"move": "e2e5"})
        self.assertEqual(status, 409)
        self.request("POST", "/api/logout", {})
        self.request("POST", "/api/login", {"email": black["email"], "password": "secure-pass-123"})
        status, moved = self.request("POST", f"/api/chess/rooms/{code}/move", {"move": "e7e5"})
        self.assertEqual(status, 200)
        self.assertEqual([move["san"] for move in moved["room"]["moves"]], ["e4", "e5"])

    def test_chess_draw_agreement_and_resignation_finish_games(self):
        white = self.register("chess-draw-white@example.com")
        status, created = self.request("POST", "/api/chess/rooms", {"name": "Ничья"})
        self.assertEqual(status, 201)
        code = created["room"]["code"]
        self.request("POST", "/api/logout", {})
        black = self.register("chess-draw-black@example.com")
        status, _ = self.request("POST", f"/api/chess/rooms/{code}/join", {})
        self.assertEqual(status, 200)

        status, _ = self.request("POST", f"/api/chess/rooms/{code}/draw", {"action": "offer"})
        self.assertEqual(status, 200)
        self.request("POST", "/api/logout", {})
        self.request("POST", "/api/login", {"email": white["email"], "password": "secure-pass-123"})
        status, accepted = self.request("POST", f"/api/chess/rooms/{code}/draw", {"action": "accept"})
        self.assertEqual(status, 200)
        self.assertEqual(accepted["room"]["status"], "finished")
        self.assertIn("Ничья", accepted["room"]["result"])

        status, new_room = self.request("POST", "/api/chess/rooms", {"name": "Сдача"})
        self.assertEqual(status, 201)
        new_code = new_room["room"]["code"]
        self.request("POST", "/api/logout", {})
        self.request("POST", "/api/login", {"email": black["email"], "password": "secure-pass-123"})
        self.request("POST", f"/api/chess/rooms/{new_code}/join", {})
        status, _ = self.request("POST", f"/api/chess/rooms/{new_code}/resign", {})
        self.assertEqual(status, 200)
        self.assertEqual(_["room"]["status"], "finished")
        self.assertIn("Сдача", _["room"]["result"])

    def test_game_assets_and_bunker_route_are_served(self):
        for path, marker in (
            ("/chess.js", "BiblioChess"),
            ("/dnd-theme.css", "critical-dnd"),
            ("/games/bunker-online.html", "BunkerOnline"),
            ("/games/bunker-online/play", "BunkerOnline"),
        ):
            with self.subTest(path=path), self.client.open(self.base_url + path) as response:
                self.assertEqual(response.status, 200)
                self.assertIn(marker, response.read().decode("utf-8"))


    def test_dnd_character_creation_races_and_random_stats(self):
        self.assertEqual(len(server.DND_CHARACTER_RACES), 70)
        self.assertEqual(len(set(server.DND_CHARACTER_RACES)), 70)
        self.assertEqual(server.validate_dnd_race("Эльф"), "Эльф")
        with self.assertRaises(server.APIError):
            server.validate_dnd_race("Несуществующая раса")
        with patch("server.secrets.randbelow", return_value=5):
            stats = server.generate_random_character_stats()
        for ability in ("strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma"):
            self.assertEqual(stats[ability], 18)
        self.assertEqual(stats["hp"], 14)
        self.assertEqual(stats["max_hp"], 14)
        self.assertEqual(stats["armor_class"], 10)



    def test_mongodb_chess_room_supports_legal_turns(self):
        uri = "mongodb://biblio-mongo-chess-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            white = self.register("mongo-chess-white@example.com")
            status, created = self.request("POST", "/api/chess/rooms", {"name": "Mongo chess", "time_control": "3+2"})
            self.assertEqual(status, 201)
            code = created["room"]["code"]
            self.request("POST", "/api/logout", {})
            black = self.register("mongo-chess-black@example.com")
            status, joined = self.request("POST", f"/api/chess/rooms/{code}/join", {})
            self.assertEqual(status, 200)
            self.assertEqual(joined["room"]["status"], "active")
            self.request("POST", "/api/logout", {})
            self.request("POST", "/api/login", {"email": white["email"], "password": "secure-pass-123"})
            status, moved = self.request("POST", f"/api/chess/rooms/{code}/move", {"move": "e2e4"})
            self.assertEqual(status, 200)
            self.assertEqual(moved["room"]["turn"], "black")
            self.request("POST", "/api/logout", {})
            self.request("POST", "/api/login", {"email": black["email"], "password": "secure-pass-123"})
            status, moved = self.request("POST", f"/api/chess/rooms/{code}/move", {"move": "e7e5"})
            self.assertEqual(status, 200)
            self.assertEqual([move["san"] for move in moved["room"]["moves"]], ["e4", "e5"])
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            client.close()

    def test_mongodb_dnd_solo_story_persists_and_advances(self):
        uri = "mongodb://biblio-mongo-dnd-solo-test/"
        client = mongomock.MongoClient()
        original_uri = server.MONGODB_URI
        server.MONGODB_URI = uri
        server._MONGO_CLIENTS[uri] = client
        try:
            server.initialize_db()
            self.register("mongo-solo-dnd@example.com")
            status, created = self.request("POST", "/api/games", {
                "name": "Mongo solo journey",
                "access": "public",
                "catalog_game_slug": "dnd",
                "game_mode": "solo",
                "scenario_id": "ashfall",
            })
            self.assertEqual(status, 201)
            game_id = created["game"]["id"]
            self.assertEqual(created["game"]["game_mode"], "solo")
            self.assertEqual(created["game"]["access"], "private")
            status, hero = self.request("POST", f"/api/games/{game_id}/characters", {"name": "Элиан", "race": "Эльф"})
            self.assertEqual(status, 201)
            self.assertEqual(hero["character"]["race"], "Эльф")
            state = created["game"]["story_state"]
            choice_id = state["current_scene"]["choices"][0]["id"]
            status, advanced = self.request("POST", f"/api/games/{game_id}/story", {"choice_id": choice_id})
            self.assertEqual(status, 200)
            self.assertEqual(advanced["story_state"]["scene_index"], 1)
            status, refreshed = self.request("GET", f"/api/games/{game_id}")
            self.assertEqual(status, 200)
            self.assertEqual(refreshed["game"]["story_state"]["scene_index"], 1)
        finally:
            server.MONGODB_URI = original_uri
            server._MONGO_CLIENTS.pop(uri, None)
            client.close()



if __name__ == "__main__":
    unittest.main()
