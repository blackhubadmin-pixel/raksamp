import unittest
from tutorial import kiosk_marker, kiosk_reopen_marker


class KioskReopenTest(unittest.TestCase):
    def setUp(self):
        self.task = "Перекусить в уличном киоске"
        self.pickups = {2049: {"model_id": 19132, "spawn_type": 23,
                               "x": 2744.1936, "y": -2429.0784, "z": 21.8216}}
        self.icons = {0: {"type": 85, "style": 0,
                          "position": (2744.1936, -2429.0784, 21.8216)}}
        self.confirmed = kiosk_marker(self.task, self.icons, self.pickups)

    def test_removed_map_marker(self):
        self.assertIsNotNone(self.confirmed)
        self.assertIsNone(kiosk_marker(self.task, {}, self.pickups))
        self.assertEqual(kiosk_reopen_marker(self.task, self.confirmed, self.pickups),
                         self.confirmed)

    def test_missing_pickup(self):
        self.assertIsNone(kiosk_reopen_marker(self.task, self.confirmed, {}))

    def test_changed_pickup(self):
        for field, value in (("x", 2746), ("model_id", 1273), ("spawn_type", 1)):
            with self.subTest(field=field):
                changed = {2049: dict(self.pickups[2049], **{field: value})}
                self.assertIsNone(kiosk_reopen_marker(self.task, self.confirmed, changed))

    def test_wrong_quest(self):
        self.assertIsNone(kiosk_reopen_marker("Вернуться к дяде Славе", self.confirmed, self.pickups))

    def test_no_previous_confirmation(self):
        self.assertIsNone(kiosk_reopen_marker(self.task, None, self.pickups))


if __name__ == "__main__":
    unittest.main()
