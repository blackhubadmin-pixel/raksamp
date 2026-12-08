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
    def SendDialogResponse(self, **kwargs):
        self.answers.append(kwargs)
        return True

class StoryTests(unittest.TestCase):
    def test_checkpoint_once(self):
        p, api = StoryPilot(True), FakeAPI()
        for _ in range(2):
            p.tick(api, "Подойти к дяде Славе", (10, 20, 0, 2), None, set(), False)
        self.assertEqual(api.moves, [(10, 20, 0)])
    def test_empty_dialog_does_not_block_checkpoint(self):
        p, api = StoryPilot(True), FakeAPI()
        api.dialog = dict(dialog_id=42, dialog_style=0, dialog_title="",
                          dialog_info="", dialog_button1="", dialog_button2="")
        p.tick(api, "Подойти к дяде Славе", (10, 20, 0, 2), None, set(), False)
        self.assertEqual(api.moves, [(10, 20, 0)])
        self.assertEqual(api.answers, [])

    def test_untitled_continue_once(self):
        p, api = StoryPilot(True), FakeAPI()
        api.dialog = dict(dialog_id=43, dialog_style=0, dialog_title="",
                          dialog_info="Начальное задание", dialog_button1="Далее",
                          dialog_button2="", updated_at=1)
        for _ in range(2):
            p.tick(api, "Подойти к дяде Славе", None, None, set(), False)
        self.assertEqual(api.answers, [dict(r=1, i="")])

    def test_unknown_dialog_does_not_guess(self):
        p, api = StoryPilot(True), FakeAPI()
        api.dialog = dict(dialog_id=44, dialog_style=0, dialog_title="",
                          dialog_info="Выберите вариант", dialog_button1="Да",
                          dialog_button2="Нет")
        p.tick(api, "Подойти к дяде Славе", (10, 20, 0, 2), None, set(), False)
        self.assertEqual(api.answers, [])
        self.assertEqual(api.moves, [])
        self.assertIn("ID=44", p.status)
        self.assertIn("да / нет", p.status)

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
