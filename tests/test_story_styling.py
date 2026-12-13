import unittest
from unittest.mock import Mock
from story_styling import StylingDrive, ROUTE, DESTINATION, is_task

class StylingTests(unittest.TestCase):
    def test_exact_task(self):
        self.assertTrue(is_task("Отправиться в Стайлинг-центр"))
        self.assertFalse(is_task("Отправиться в магазин 24/7"))

    def test_path(self):
        d = StylingDrive()
        d.quest("Отправиться в Стайлинг-центр")
        p = ROUTE[0]
        d.target({0: {"position": DESTINATION, "type": 85, "style": 0}})
        for target in (*ROUTE[1:-1], DESTINATION):
            self.assertEqual(d.next_point(p, False), target)
            self.assertIsNone(d.next_point(p, True))
            p = target
        self.assertIsNone(d.next_point(p, False))
        self.assertEqual(d.index, len(ROUTE))

    def test_bad_start(self):
        d = StylingDrive()
        self.assertIsNone(d.next_point((0,0,0), False))
        self.assertIsNotNone(d.error)

    def test_progress_and_line(self):
        d = StylingDrive()
        d.quest("Отправиться в Стайлинг-центр")
        api = Mock()
        api.is_connected.return_value = True
        session = Mock()
        session.send_json.return_value = True
        d.ui(114, {"o":1, "d":8, "t":"Дядя Слава: Алло! Только это, цвет посолидней подбери."}, 0, 0, ROUTE[0])
        self.assertEqual(d.line_due, 8)
        d.tick(api, session, {}, True, False, 8)
        session.send_json.assert_called_with(114, {"c":1}, packet_name="interface_npc_dialog_response")
        d.ui(13, {"o":1,"t":3,"i":"Прогресс сохранен","s":-1,"b":0}, 9, 0, ROUTE[0])
        self.assertFalse(d.arrival_seen)
        d.ui(13, {"o":1,"t":3,"i":"Прогресс сохранен","s":-1,"b":0}, 9, 0, DESTINATION)
        self.assertTrue(d.arrival_seen)
        d.tick(api, session, {}, True, False, 13)
        session.send_json.assert_called_with(13, {"b":0,"s":-1,"t":1}, packet_name="interface_notification_response")
        d.ui(28, {"o":1}, 15, 1, (1000,1502,1497))
        self.assertTrue(d.garage_seen)
        self.assertEqual(d.tick(api,session,{},True,False,16)[0],"styling_inside")

if __name__ == "__main__":
    unittest.main()
