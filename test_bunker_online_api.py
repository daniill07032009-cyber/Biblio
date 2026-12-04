import unittest
from unittest.mock import patch
from http import HTTPStatus

import mongomock

from bunker_online_api import dispatch_bunker_api


class TestAPIError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class FakeHandler:
    def __init__(self, user, payload=None):
        self.user = user
        self.payload = payload or {}

    def current_user_mongo(self, db, required=False):
        return self.user

    def read_json(self):
        return self.payload


class BunkerOnlineAPITests(unittest.TestCase):
    def setUp(self):
        server._RATE_LIMITS.clear()
        self.db = mongomock.MongoClient().biblio
        self.host = {"id": 101, "display_name": "Ведущий", "avatar_url": ""}
        self.player = {"id": 202, "display_name": "Игрок", "avatar_url": ""}

    def call_api(self, user, method, path, payload=None):
        handler = FakeHandler(user, payload)
        return dispatch_bunker_api(handler, self.db, method, path, TestAPIError, True)

    def create_two_player_room(self):
        created, status, _ = self.call_api(
            self.host, "POST", "/api/bunker/rooms", {"max_players": 6, "bot_count": 4}
        )
        self.assertEqual(HTTPStatus.CREATED, status)
        code = created["room"]["code"]
        self.assertEqual([101], [m["user_id"] for m in created["room"]["members"]])
        joined, status, _ = self.call_api(
            self.player, "POST", f"/api/bunker/rooms/{code}/join", {}
        )
        self.assertEqual(HTTPStatus.OK, status)
        ready, status, _ = self.call_api(
            self.player, "POST", f"/api/bunker/rooms/{code}/ready", {"ready": True}
        )
        self.assertEqual(HTTPStatus.OK, status)
        self.assertEqual(2, len(ready["room"]["members"]))
        return code

    def test_room_requires_two_real_accounts_and_ignores_bot_request(self):
        created, _, _ = self.call_api(
            self.host, "POST", "/api/bunker/rooms", {"max_players": 4, "bot_count": 3}
        )
        code = created["room"]["code"]
        self.assertEqual(1, len(created["room"]["members"]))
        with self.assertRaises(TestAPIError) as raised:
            self.call_api(
                self.host, "POST", f"/api/bunker/rooms/{code}/start",
                {"scenario": "classic", "difficulty": "normal"},
            )
        self.assertEqual(HTTPStatus.CONFLICT, raised.exception.status)

    def test_private_cards_are_returned_only_to_their_owner(self):
        code = self.create_two_player_room()
        started, status, _ = self.call_api(
            self.host, "POST", f"/api/bunker/rooms/{code}/start",
            {"scenario": "classic", "difficulty": "normal"},
        )
        self.assertEqual(HTTPStatus.OK, status)
        self.assertEqual(6, len(started["room"]["my_cards"]))
        self.assertNotIn("private_cards", started["room"])
        host_cards = self.db.bunker_rooms.find_one({"code": code})["private_cards"]["101"]
        player_room, status, _ = self.call_api(self.player, "GET", f"/api/bunker/rooms/{code}")
        self.assertEqual(HTTPStatus.OK, status)
        player_cards = player_room["room"]["my_cards"]
        self.assertEqual(
            player_cards,
            self.db.bunker_rooms.find_one({"code": code})["private_cards"]["202"],
        )
        self.assertNotEqual(host_cards, player_cards)
        self.assertNotIn("private_cards", player_room["room"])
        self.assertTrue(all("is_bot" not in member for member in player_room["room"]["members"]))
        self.assertTrue(all("is_bot" not in player for player in player_room["room"]["players"]))

    def test_legacy_bot_members_are_hidden_from_existing_rooms(self):
        code = "LEGACY"
        self.db.bunker_rooms.insert_one({
            "code": code, "host_id": 101, "status": "started", "max_players": 4,
            "members": [
                {"user_id": 101, "name": "Ведущий", "role": "host", "ready": True},
                {"user_id": -1, "name": "Старый бот", "role": "bot", "is_bot": True},
            ],
            "players": [
                {"user_id": 101, "name": "Ведущий", "alive": True},
                {"user_id": -1, "name": "Старый бот", "alive": True, "is_bot": True},
            ],
            "revealed_cards": [
                {"user_id": 101, "name": "Ведущий", "category": "age", "value": "30 лет"},
                {"user_id": -1, "name": "Старый бот", "category": "age", "value": "40 лет", "is_bot": True},
            ],
            "chat": [
                {"name": "Ведущий", "text": "Привет"},
                {"name": "Старый бот", "text": "Автоматическое сообщение", "is_bot": True},
            ],
            "voting": {"open": True, "votes": {"101": -1, "-1": 101}, "tied_targets": [-1]},
            "private_cards": {"101": [{"category": "age", "label": "Возраст", "value": "30 лет"}],
                              "-1": [{"category": "age", "label": "Возраст", "value": "40 лет"}]},
            "capacity": 1, "round": 1,
        })
        result, status, _ = self.call_api(self.host, "GET", f"/api/bunker/rooms/{code}")
        self.assertEqual(HTTPStatus.OK, status)
        room = result["room"]
        self.assertEqual([101], [member["user_id"] for member in room["members"]])
        self.assertEqual([101], [player["user_id"] for player in room["players"]])
        self.assertEqual([101], [card["user_id"] for card in room["revealed_cards"]])
        self.assertEqual(["Привет"], [message["text"] for message in room["chat"]])
        self.assertEqual({}, room["voting"]["votes"])
        self.assertEqual([], room["voting"]["tied_targets"])
        self.assertEqual(1, len(room["my_cards"]))
        self.assertNotIn("private_cards", room)

        persisted = self.db.bunker_rooms.find_one({"code": code})
        self.assertEqual([101], [member["user_id"] for member in persisted["members"]])
        self.assertEqual([101], [player["user_id"] for player in persisted["players"]])
        self.assertEqual([101], [card["user_id"] for card in persisted["revealed_cards"]])
        self.assertEqual(["Привет"], [message["text"] for message in persisted["chat"]])
        self.assertEqual({"101"}, set(persisted["private_cards"]))

    def test_voting_uses_unique_session_and_rejects_stale_vote_requests(self):
        code = self.create_two_player_room()
        self.call_api(
            self.host, "POST", f"/api/bunker/rooms/{code}/start",
            {"scenario": "classic", "difficulty": "normal"},
        )
        self.call_api(
            self.host, "POST", f"/api/bunker/rooms/{code}/action",
            {"type": "vote_start"},
        )
        voting = self.db.bunker_rooms.find_one({"code": code})["voting"]
        session_id = voting["id"]
        self.assertTrue(session_id)

        original_update = self.db.bunker_rooms.update_one

        def rotate_session_before_vote(query, update, **kwargs):
            if query.get("voting.id") == session_id:
                original_update(
                    {"code": code},
                    {"$set": {"voting.id": "newer-session"}},
                )
            return original_update(query, update, **kwargs)

        with patch.object(
            self.db.bunker_rooms, "update_one", side_effect=rotate_session_before_vote
        ):
            with self.assertRaises(TestAPIError) as raised:
                self.call_api(
                    self.player, "POST", f"/api/bunker/rooms/{code}/action",
                    {"type": "vote", "target_user_id": 101},
                )

        self.assertEqual(HTTPStatus.CONFLICT, raised.exception.status)
        persisted = self.db.bunker_rooms.find_one({"code": code})
        self.assertEqual("newer-session", persisted["voting"]["id"])
        self.assertEqual({}, persisted["voting"]["votes"])

    def test_starting_an_already_open_vote_is_rejected(self):
        code = self.create_two_player_room()
        self.call_api(
            self.host, "POST", f"/api/bunker/rooms/{code}/start",
            {"scenario": "classic", "difficulty": "normal"},
        )
        self.call_api(
            self.host, "POST", f"/api/bunker/rooms/{code}/action",
            {"type": "vote_start"},
        )
        first_session = self.db.bunker_rooms.find_one({"code": code})["voting"]["id"]
        with self.assertRaises(TestAPIError) as raised:
            self.call_api(
                self.host, "POST", f"/api/bunker/rooms/{code}/action",
                {"type": "vote_start"},
            )
        self.assertEqual(HTTPStatus.CONFLICT, raised.exception.status)
        self.assertEqual(
            first_session,
            self.db.bunker_rooms.find_one({"code": code})["voting"]["id"],
        )

    def test_finished_vote_persists_survivors_and_rejects_duplicate_resolution(self):
        code = self.create_two_player_room()
        third = {"id": 303, "display_name": "Игрок 3", "avatar_url": ""}
        self.call_api(third, "POST", f"/api/bunker/rooms/{code}/join", {})
        self.call_api(third, "POST", f"/api/bunker/rooms/{code}/ready", {"ready": True})
        self.call_api(
            self.host, "POST", f"/api/bunker/rooms/{code}/start",
            {"scenario": "classic", "difficulty": "normal"},
        )
        self.call_api(self.host, "POST", f"/api/bunker/rooms/{code}/action", {"type": "vote_start"})
        self.call_api(self.host, "POST", f"/api/bunker/rooms/{code}/action",
                      {"type": "vote", "target_user_id": 202})
        self.call_api(self.player, "POST", f"/api/bunker/rooms/{code}/action",
                      {"type": "vote", "target_user_id": 303})
        self.call_api(third, "POST", f"/api/bunker/rooms/{code}/action",
                      {"type": "vote", "target_user_id": 202})

        resolved, status, _ = self.call_api(
            self.host, "POST", f"/api/bunker/rooms/{code}/action", {"type": "resolve_vote"}
        )
        self.assertEqual(HTTPStatus.OK, status)
        self.assertEqual("finished", resolved["room"]["status"])
        self.assertEqual([101, 303], sorted(p["user_id"] for p in resolved["room"]["survivors"]))
        self.assertIsNotNone(resolved["room"]["finished_at"])
        self.assertFalse(resolved["room"]["voting"]["open"])

        refreshed, status, _ = self.call_api(self.player, "GET", f"/api/bunker/rooms/{code}")
        self.assertEqual(HTTPStatus.OK, status)
        self.assertEqual("finished", refreshed["room"]["status"])
        self.assertEqual(
            [101, 303], sorted(p["user_id"] for p in refreshed["room"]["survivors"])
        )
        persisted = self.db.bunker_rooms.find_one({"code": code})
        self.assertEqual("finished", persisted["status"])
        self.assertEqual([101, 303], sorted(p["user_id"] for p in persisted["survivors"]))

        with self.assertRaises(TestAPIError) as raised:
            self.call_api(
                self.host, "POST", f"/api/bunker/rooms/{code}/action", {"type": "resolve_vote"}
            )
        self.assertEqual(HTTPStatus.CONFLICT, raised.exception.status)

    def test_host_leaving_started_game_finishes_and_preserves_results(self):
        code = self.create_two_player_room()
        self.call_api(
            self.host, "POST", f"/api/bunker/rooms/{code}/start",
            {"scenario": "classic", "difficulty": "normal"},
        )
        self.call_api(
            self.host, "POST", f"/api/bunker/rooms/{code}/action",
            {"type": "vote_start"},
        )

        left, status, _ = self.call_api(
            self.host, "POST", f"/api/bunker/rooms/{code}/leave", {}
        )
        self.assertEqual(HTTPStatus.OK, status)
        self.assertTrue(left["left"])

        persisted = self.db.bunker_rooms.find_one({"code": code})
        self.assertIsNotNone(persisted)
        self.assertEqual("finished", persisted["status"])
        self.assertEqual("Ведущий покинул партию. Игра завершена досрочно.", persisted["result"])
        self.assertIsNotNone(persisted["finished_at"])
        self.assertEqual([202], [m["user_id"] for m in persisted["members"]])
        self.assertEqual([202], [p["user_id"] for p in persisted["survivors"]])
        self.assertFalse(persisted["voting"]["open"])
        self.assertEqual({}, persisted["voting"]["votes"])
        self.assertNotIn("101", persisted["private_cards"])

        viewed, status, _ = self.call_api(
            self.player, "GET", f"/api/bunker/rooms/{code}"
        )
        self.assertEqual(HTTPStatus.OK, status)
        self.assertEqual("finished", viewed["room"]["status"])
        self.assertEqual([202], [p["user_id"] for p in viewed["room"]["survivors"]])

    def test_host_leaving_removes_room_and_prevents_stale_reentry(self):
        code = self.create_two_player_room()
        result, status, _ = self.call_api(
            self.host, "POST", f"/api/bunker/rooms/{code}/leave", {}
        )
        self.assertEqual(HTTPStatus.OK, status)
        self.assertTrue(result["left"])
        self.assertIsNone(self.db.bunker_rooms.find_one({"code": code}))
        with self.assertRaises(TestAPIError) as raised:
            self.call_api(self.player, "GET", f"/api/bunker/rooms/{code}")
        self.assertEqual(HTTPStatus.NOT_FOUND, raised.exception.status)

    def test_existing_player_can_reconnect_after_game_starts(self):
        code = self.create_two_player_room()
        self.call_api(
            self.host, "POST", f"/api/bunker/rooms/{code}/start",
            {"scenario": "classic", "difficulty": "normal"},
        )
        before = self.db.bunker_rooms.find_one({"code": code})
        original_cards = before["private_cards"]["202"]
        self.db.bunker_rooms.update_one(
            {"code": code, "members.user_id": 202},
            {"$set": {"members.$.last_seen": 1}},
        )

        reconnected, status, _ = self.call_api(
            self.player, "POST", f"/api/bunker/rooms/{code}/join", {}
        )
        self.assertEqual(HTTPStatus.OK, status)
        self.assertEqual("started", reconnected["room"]["status"])
        self.assertEqual(2, len(reconnected["room"]["members"]))
        self.assertEqual(original_cards, reconnected["room"]["my_cards"])
        persisted = self.db.bunker_rooms.find_one({"code": code})
        player_member = next(m for m in persisted["members"] if m["user_id"] == 202)
        self.assertGreater(player_member["last_seen"], 1)

    def test_room_poll_refreshes_presence_for_online_badge(self):
        code = self.create_two_player_room()
        self.db.bunker_rooms.update_one(
            {"code": code, "members.user_id": 202},
            {"$set": {"members.$.last_seen": 1}},
        )

        result, status, _ = self.call_api(
            self.player, "GET", f"/api/bunker/rooms/{code}"
        )

        self.assertEqual(HTTPStatus.OK, status)
        persisted = self.db.bunker_rooms.find_one({"code": code})
        player_member = next(m for m in persisted["members"] if m["user_id"] == 202)
        self.assertGreater(player_member["last_seen"], 1)
        public_member = next(m for m in result["room"]["members"] if m["user_id"] == 202)
        self.assertTrue(public_member["online"])

    def test_new_player_cannot_join_started_game(self):
        code = self.create_two_player_room()
        self.call_api(
            self.host, "POST", f"/api/bunker/rooms/{code}/start",
            {"scenario": "classic", "difficulty": "normal"},
        )
        outsider = {"id": 303, "display_name": "Новый игрок", "avatar_url": ""}
        with self.assertRaises(TestAPIError) as raised:
            self.call_api(outsider, "POST", f"/api/bunker/rooms/{code}/join", {})
        self.assertEqual(HTTPStatus.CONFLICT, raised.exception.status)
        persisted = self.db.bunker_rooms.find_one({"code": code})
        self.assertNotIn(303, [m["user_id"] for m in persisted["members"]])

    def test_revealing_a_card_publishes_only_that_card(self):
        code = self.create_two_player_room()
        self.call_api(
            self.host, "POST", f"/api/bunker/rooms/{code}/start",
            {"scenario": "zombie", "difficulty": "hard"},
        )
        host_cards = self.db.bunker_rooms.find_one({"code": code})["private_cards"]["101"]
        category = host_cards[0]["category"]
        result, status, _ = self.call_api(
            self.host, "POST", f"/api/bunker/rooms/{code}/action",
            {"type": "reveal", "category": category},
        )
        self.assertEqual(HTTPStatus.OK, status)
        self.assertEqual(1, len(result["room"]["revealed_cards"]))
        self.assertEqual(category, result["room"]["revealed_cards"][0]["category"])
        player_result, _, _ = self.call_api(
            self.player, "GET", f"/api/bunker/rooms/{code}"
        )
        self.assertEqual(1, len(player_result["room"]["revealed_cards"]))
        self.assertEqual(6, len(player_result["room"]["my_cards"]))


    def test_leaving_started_game_removes_all_player_state(self):
        code = "LEAVE01"
        self.db.bunker_rooms.insert_one({
            "code": code, "host_id": 101, "status": "started", "max_players": 4,
            "members": [
                {"user_id": 101, "name": "Ведущий", "role": "host", "ready": True},
                {"user_id": 202, "name": "Игрок", "role": "player", "ready": True},
            ],
            "players": [
                {"user_id": 101, "name": "Ведущий", "alive": True},
                {"user_id": 202, "name": "Игрок", "alive": True},
            ],
            "revealed_cards": [
                {"user_id": 202, "name": "Игрок", "category": "age", "value": "30 лет"},
            ],
            "survivors": [{"user_id": 202, "name": "Игрок", "alive": True}],
            "private_cards": {
                "101": [{"category": "age", "value": "40 лет"}],
                "202": [{"category": "age", "value": "30 лет"}],
            },
            "voting": {"open": True, "votes": {"101": 202, "202": 101}, "tied_targets": [202]},
        })

        result, status, _ = self.call_api(
            self.player, "POST", f"/api/bunker/rooms/{code}/leave", {}
        )

        self.assertEqual(HTTPStatus.OK, status)
        self.assertTrue(result["left"])
        persisted = self.db.bunker_rooms.find_one({"code": code})
        self.assertEqual([101], [member["user_id"] for member in persisted["members"]])
        self.assertEqual([101], [player["user_id"] for player in persisted["players"]])
        self.assertEqual([], persisted["revealed_cards"])
        # The departing player leaves one survivor for a one-person bunker;
        # the round must finish and retain that survivor as the final result.
        self.assertEqual([101], [player["user_id"] for player in persisted["survivors"]])
        self.assertEqual("finished", persisted["status"])
        self.assertIsNotNone(persisted["finished_at"])
        self.assertEqual({"101"}, set(persisted["private_cards"]))
        self.assertEqual({}, persisted["voting"]["votes"])
        self.assertEqual([], persisted["voting"]["tied_targets"])

    def test_player_leaving_finishes_game_when_capacity_is_met(self):
        code = "LEAVECAP"
        self.db.bunker_rooms.insert_one({
            "code": code, "host_id": 101, "status": "started", "capacity": 1,
            "members": [
                {"user_id": 101, "name": "Ведущий", "role": "host", "ready": True},
                {"user_id": 202, "name": "Игрок", "role": "player", "ready": True},
            ],
            "players": [
                {"user_id": 101, "name": "Ведущий", "alive": True},
                {"user_id": 202, "name": "Игрок", "alive": True},
            ],
            "revealed_cards": [],
            "survivors": [],
            "private_cards": {"101": [], "202": []},
            "voting": {"open": True, "votes": {"101": 202, "202": 101}, "tied_targets": []},
        })

        result, status, _ = self.call_api(
            self.player, "POST", f"/api/bunker/rooms/{code}/leave", {}
        )

        self.assertEqual(HTTPStatus.OK, status)
        self.assertTrue(result["left"])
        persisted = self.db.bunker_rooms.find_one({"code": code})
        self.assertEqual("finished", persisted["status"])
        self.assertEqual([101], [p["user_id"] for p in persisted["survivors"]])
        self.assertEqual([101], [p["user_id"] for p in persisted["players"]])
        self.assertEqual([101], [m["user_id"] for m in persisted["members"]])
        self.assertEqual({}, persisted["voting"]["votes"])
        self.assertFalse(persisted["voting"]["open"])
        self.assertEqual([], persisted["voting"]["tied_targets"])
        self.assertIsNotNone(persisted["finished_at"])
        self.assertNotIn("202", persisted["private_cards"])

        refreshed, status, _ = self.call_api(
            self.host, "GET", f"/api/bunker/rooms/{code}"
        )
        self.assertEqual(HTTPStatus.OK, status)
        self.assertEqual("finished", refreshed["room"]["status"])
        self.assertEqual([101], [p["user_id"] for p in refreshed["room"]["survivors"]])

    def test_leaving_tie_candidate_restarts_regular_voting(self):
        code = "TIEEXIT1"
        self.db.bunker_rooms.insert_one({
            "code": code, "host_id": 101, "status": "started", "capacity": 1,
            "members": [
                {"user_id": 101, "name": "Ведущий", "role": "host", "ready": True},
                {"user_id": 202, "name": "Игрок", "role": "player", "ready": True},
                {"user_id": 303, "name": "Игрок 2", "role": "player", "ready": True},
            ],
            "players": [
                {"user_id": 101, "name": "Ведущий", "alive": True},
                {"user_id": 202, "name": "Игрок", "alive": True},
                {"user_id": 303, "name": "Игрок 2", "alive": True},
            ],
            "revealed_cards": [], "survivors": [],
            "private_cards": {"101": [], "202": [], "303": []},
            "voting": {"open": True, "votes": {}, "tied_targets": [202, 303]},
            "result": "Ничья! Старое сообщение.",
        })

        result, status, _ = self.call_api(
            self.player, "POST", f"/api/bunker/rooms/{code}/leave", {}
        )

        self.assertEqual(HTTPStatus.OK, status)
        persisted = self.db.bunker_rooms.find_one({"code": code})
        self.assertTrue(persisted["voting"]["open"])
        self.assertEqual([], persisted["voting"]["tied_targets"])
        self.assertEqual({}, persisted["voting"]["votes"])
        self.assertIsNone(persisted["result"])

        voted, status, _ = self.call_api(
            self.host, "POST", f"/api/bunker/rooms/{code}/action",
            {"type": "vote", "target_user_id": 303},
        )
        self.assertEqual(HTTPStatus.OK, status)
        self.assertEqual(303, self.db.bunker_rooms.find_one({"code": code})["voting"]["votes"]["101"])

    def test_join_succeeds_after_legacy_bot_is_purged_from_full_lobby(self):
        code = "BOTFULL"
        self.db.bunker_rooms.insert_one({
            "code": code, "host_id": 101, "status": "lobby", "max_players": 2,
            "members": [
                {"user_id": 101, "name": "Ведущий", "role": "host", "ready": True},
                {"user_id": -1, "name": "Старый бот", "role": "player", "ready": True, "is_bot": True},
            ],
            "players": [], "revealed_cards": [], "chat": [], "private_cards": {},
        })

        joined, status, _ = self.call_api(
            self.player, "POST", f"/api/bunker/rooms/{code}/join", {}
        )

        self.assertEqual(HTTPStatus.OK, status)
        self.assertEqual([101, 202], [m["user_id"] for m in joined["room"]["members"]])
        persisted = self.db.bunker_rooms.find_one({"code": code})
        self.assertEqual([101, 202], [m["user_id"] for m in persisted["members"]])
        self.assertEqual(2, len(persisted["members"]))


if __name__ == "__main__":
    unittest.main()
