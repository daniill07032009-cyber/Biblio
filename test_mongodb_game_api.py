import unittest
from http import HTTPStatus

import mongomock

import server
from chess_online_api import dispatch_chess_api
from dnd_solo import dnd_solo_initial_state


class MongoAPIError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class FakeMongoHandler:
    def __init__(self, user, payload=None, path=""):
        self.user = user
        self.payload = payload or {}
        self.path = path

    def current_user_mongo(self, db, required=False):
        return self.user

    def read_json(self):
        return self.payload

    valid_text = staticmethod(server.BiblioHandler.valid_text)


class MongoGameApiTests(unittest.TestCase):
    def setUp(self):
        self.client = mongomock.MongoClient()
        self.db = self.client.biblio_staging_test
        self.white = {"id": 101, "display_name": "White", "avatar_url": "white-avatar"}
        self.black = {"id": 202, "display_name": "Black", "avatar_url": "black-avatar"}
        self.db.users.insert_many([self.white, self.black])

    def chess_call(self, user, method, path, payload=None):
        handler = FakeMongoHandler(user, payload, path)
        return dispatch_chess_api(handler, self.db, method, path, MongoAPIError, True)

    def test_chess_room_create_join_move_and_avatar_sync_on_mongodb(self):
        created, status, _ = self.chess_call(
            self.white, "POST", "/api/chess/rooms",
            {"name": "Mongo two-player test", "time_control": "10+0"},
        )
        self.assertEqual(HTTPStatus.CREATED, status)
        code = created["room"]["code"]
        self.assertEqual("waiting", created["room"]["status"])

        joined, status, _ = self.chess_call(
            self.black, "POST", f"/api/chess/rooms/{code}/join", {},
        )
        self.assertEqual(HTTPStatus.OK, status)
        self.assertEqual("active", joined["room"]["status"])
        self.assertEqual("white-avatar", joined["room"]["white"]["avatar_url"])
        self.assertEqual("black-avatar", joined["room"]["black"]["avatar_url"])

        moved, status, _ = self.chess_call(
            self.white, "POST", f"/api/chess/rooms/{code}/move", {"move": "e2e4"},
        )
        self.assertEqual(HTTPStatus.OK, status)
        self.assertEqual("e2e4", moved["room"]["moves"][-1]["uci"])
        self.assertEqual(moved["room"]["fen"], self.db.chess_rooms.find_one({"code": code})["fen"])

        opponent, status, _ = self.chess_call(self.black, "GET", f"/api/chess/rooms/{code}")
        self.assertEqual(HTTPStatus.OK, status)
        self.assertTrue(opponent["room"]["is_my_turn"])
        self.assertIn("e7e5", opponent["room"]["legal_moves"])

    def test_chess_mongodb_rejects_out_of_turn_and_non_member_access(self):
        created, _, _ = self.chess_call(
            self.white, "POST", "/api/chess/rooms", {"name": "Access test"},
        )
        code = created["room"]["code"]
        self.chess_call(self.black, "POST", f"/api/chess/rooms/{code}/join", {})
        before = self.db.chess_rooms.find_one({"code": code})["fen"]

        with self.assertRaises(MongoAPIError) as raised:
            self.chess_call(self.white, "POST", f"/api/chess/rooms/{code}/move", {"move": "e7e5"})
        self.assertEqual(HTTPStatus.CONFLICT, raised.exception.status)
        self.assertEqual(before, self.db.chess_rooms.find_one({"code": code})["fen"])

        outsider = {"id": 303, "display_name": "Outsider", "avatar_url": ""}
        with self.assertRaises(MongoAPIError) as raised:
            self.chess_call(outsider, "GET", f"/api/chess/rooms/{code}")
        self.assertEqual(HTTPStatus.FORBIDDEN, raised.exception.status)

    def test_dnd_solo_story_is_saved_to_mongodb_and_owner_only(self):
        state = dnd_solo_initial_state("ashfall")
        self.db.games.insert_one({
            "id": 9001, "owner_id": self.white["id"], "catalog_game_slug": "dnd",
            "game_mode": "solo", "scenario_id": "ashfall", "story_state": state,
        })
        self.db.game_characters.insert_one({
            "game_id": 9001, "user_id": self.white["id"],
            "wisdom": 18, "strength": 12, "constitution": 12,
        })

        handler = FakeMongoHandler(self.white, {"choice_id": "inspect"})
        result, status, _ = server.dispatch_dnd_solo_story(
            handler, self.db, "POST", "/api/games/9001/story", MongoAPIError, True,
        )
        self.assertEqual(HTTPStatus.OK, status)
        self.assertEqual(1, result["story_state"]["scene_index"])
        stored = self.db.games.find_one({"id": 9001})
        self.assertEqual(result["story_state"], stored["story_state"])

        with self.assertRaises(MongoAPIError) as raised:
            server.dispatch_dnd_solo_story(
                FakeMongoHandler(self.black, {"choice_id": "inspect"}),
                self.db, "POST", "/api/games/9001/story", MongoAPIError, True,
            )
        self.assertEqual(HTTPStatus.FORBIDDEN, raised.exception.status)


if __name__ == "__main__":
    unittest.main()
