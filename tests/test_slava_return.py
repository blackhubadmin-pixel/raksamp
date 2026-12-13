import unittest
from tutorial import slava_return_target, walk_target

class SlavaReturnTests(unittest.TestCase):
    def setUp(self):
        self.task = "Вернуться к дяде Славе"
        self.origin = (0, 0, 20)
        self.npc = (50, 0, 20)
        self.icons = {0: {"position": self.npc, "type": 85, "style": 0}}
    def test_return_range_only(self):
        self.assertEqual(walk_target(self.task, self.npc, self.origin, "onfoot", False), self.npc)
        self.assertIsNone(walk_target("Подойти к дяде Славе", self.npc, self.origin, "onfoot", False))
    def test_live_label(self):
        labels = [{"text": "Дядя Слава\nПодойдите для взаимодействия", "position": self.npc}]
        self.assertEqual(slava_return_target(self.task, self.icons, labels, self.origin, "onfoot", False), self.npc)
    def test_confirmed_previous_npc_and_live_marker(self):
        self.assertEqual(slava_return_target(self.task, self.icons, [], self.origin, "onfoot", False, self.npc), self.npc)
        self.assertIsNone(slava_return_target(self.task, {}, [], self.origin, "onfoot", False, self.npc))
        self.assertIsNone(slava_return_target(self.task, self.icons, [], self.origin, "onfoot", False, (30, 0, 20)))
        self.assertIsNone(slava_return_target(self.task, self.icons, [], self.origin, "onfoot", True, self.npc))
