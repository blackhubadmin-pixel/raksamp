import json
import unittest
from unittest.mock import AsyncMock, Mock, patch

import main
from tutorial import kiosk_hint_update, kiosk_marker, kiosk_reopen_marker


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

    def test_native_interaction_can_reuse_location_after_pickup_despawn(self):
        self.assertEqual(kiosk_reopen_marker(self.task, self.confirmed, {}, native_interaction=True),
                         self.confirmed)

    def test_changed_pickup(self):
        for field, value in (("x", 2746), ("model_id", 1273), ("spawn_type", 1)):
            with self.subTest(field=field):
                changed = {2049: dict(self.pickups[2049], **{field: value})}
                self.assertIsNone(kiosk_reopen_marker(self.task, self.confirmed, changed))
                self.assertIsNone(kiosk_reopen_marker(self.task, self.confirmed, changed,
                                                       native_interaction=True))

    def test_wrong_quest(self):
        self.assertIsNone(kiosk_reopen_marker("Вернуться к дяде Славе", self.confirmed, self.pickups))
        self.assertIsNone(kiosk_reopen_marker("Вернуться к дяде Славе", self.confirmed, {},
                                               native_interaction=True))

    def test_no_previous_confirmation(self):
        self.assertIsNone(kiosk_reopen_marker(self.task, None, self.pickups))
        self.assertIsNone(kiosk_reopen_marker(self.task, None, {}, native_interaction=True))


class KioskHintTest(unittest.TestCase):
    def test_only_food_hint_opens_kiosk_modal(self):
        self.assertEqual(kiosk_hint_update({"o": 1, "id": 23}), "open")
        for data in ({"o": 1, "id": 24}, {"o": 1, "id": "23"}, {"o": 1}):
            with self.subTest(data=data):
                self.assertIsNone(kiosk_hint_update(data))

    def test_server_close_may_omit_hint_id(self):
        self.assertEqual(kiosk_hint_update({"c": 1}), "close")
        self.assertEqual(kiosk_hint_update({"c": 1, "id": 23}), "close")
        self.assertIsNone(kiosk_hint_update({"c": 1, "id": 24}))


class KioskTestMonitor(unittest.IsolatedAsyncioTestCase):
    async def test_report_includes_delayed_menu_after_hint_reopens(self):
        task = "Перекусить в уличном киоске"
        hint = {"tutorial_task": task, "tutorial": "kiosk_hint_reopened"}
        menu = {"tutorial_task": task, "tutorial": "kiosk_menu_open"}
        process = Mock()
        process.poll.side_effect = [None, 0]
        chat = Mock(send_document=AsyncMock())
        shared = {"stop_launch": False, "bots": {}}

        with (
            patch.object(main, "resource_snapshot", return_value=None),
            patch.object(main.asyncio, "to_thread", new_callable=AsyncMock, return_value=(process, None)),
            patch.object(main, "read_status", side_effect=[hint, menu, menu, menu]),
            patch.object(main, "stop_process", new_callable=AsyncMock),
            patch.object(main.asyncio, "sleep", new_callable=AsyncMock),
        ):
            await main.run_slava_test(shared, chat, "127.0.0.1", 5125, "Test_Bot")

        chat.send_document.assert_awaited_once()
        report = json.load(chat.send_document.await_args.kwargs["document"])
        self.assertEqual(report["result"], "process_exited")
        self.assertEqual([item["status"] for item in report["snapshots"]], [hint, menu])


if __name__ == "__main__":
    unittest.main()
