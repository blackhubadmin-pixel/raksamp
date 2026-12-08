import unittest
from story_pilot import StoryPilot

class FakeAPI:
    def __init__(self):
        self.moves = []
        self.answers = []
        self.dialog = None
    def GetDialog(self): return self.dialog
    def getbotsyncstate(self): return "onfoot"
    def getbotposition(self): return [0, 0, 0]
    def MoveToCoord(self, *args, **kwargs): self.moves.append(args)
    def StopMoveToCoord(self): pass
    def send_npc_dialog_response(self, key): self.answers.append(key)

class StoryTests(unittest.TestCase):
    def test_checkpoint_once(self):
        p, api = StoryPilot(True), FakeAPI()
        for _ in range(2):
            p.tick(api, "Подойти к дяде Славе", (10, 20, 0, 2), None, set(), False)
        self.assertEqual(api.moves, [(10, 20, 0)])
    def test_no_unrelated_quest(self):
        p, api = StoryPilot(True), FakeAPI()
        p.tick(api, "Подойти к магазину", (10, 20, 0, 2), None, set(), False)
        self.assertEqual(api.moves, [])
    def test_npc_once(self):
        p, api = StoryPilot(True), FakeAPI()
        for _ in range(2):
            p.tick(api, "Подойти к дяде Славе", None, ("Дядя Слава", ("Далее (ID 3)",)), {3}, False)
        self.assertEqual(api.answers, [3])
    def test_ambiguous_choice(self):
        p, api = StoryPilot(True), FakeAPI()
        p.tick(api, "Подойти к дяде Славе", None, ("Дядя Слава", ("Да (ID 3)", "Нет (ID 4)")), {3,4}, False)
        self.assertEqual(api.answers, [])

if __name__ == "__main__":
    unittest.main()
