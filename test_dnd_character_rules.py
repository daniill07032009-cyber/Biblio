import unittest
from unittest.mock import patch

import server


class DndCharacterCreationRulesTests(unittest.TestCase):
    def test_exactly_70_supported_races_are_available(self):
        self.assertEqual(len(server.DND_CHARACTER_RACES), 70)
        for race in server.DND_CHARACTER_RACES:
            self.assertEqual(server.validate_dnd_race(race), race)

    def test_unknown_race_is_rejected(self):
        with self.assertRaises(server.APIError):
            server.validate_dnd_race("Несуществующая раса")

    def test_new_hero_stats_are_randomized_once_with_valid_hp(self):
        with patch("server.secrets.randbelow", side_effect=[5] * 24):
            stats = server.generate_random_character_stats()
        for ability in ("strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma"):
            self.assertEqual(stats[ability], 18)
        self.assertEqual(stats["hp"], 14)
        self.assertEqual(stats["max_hp"], 14)
        self.assertEqual(stats["armor_class"], 10)


if __name__ == "__main__":
    unittest.main()
