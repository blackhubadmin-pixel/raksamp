import unittest
from story_pilot import StoryPilot, select_story_target, stage_kind

class FakeAPI:
    def __init__(self):
        self.moves = []
        self.answers = []
        self.dialog = None
        self.pickups = {}
        self.interactions = []
    def GetDialog(self): return self.dialog
    def getallpickups(self): return self.pickups
    def pickup_interact(self, key): self.interactions.append(("pickup", key))
    def sendClickTextdraw(self, key): self.interactions.append(("textdraw", key))
    def getbotsyncstate(self): return "onfoot"
    def getbotposition(self): return [0, 0, 0]
    def MoveToCoord(self, *args, **kwargs): self.moves.append(args)
    def StopMoveToCoord(self): pass
    def send_npc_dialog_response(self, key): self.answers.append(key)
    def SendDialogResponse(self, **kwargs):
        self.answers.append(kwargs)
        return True

class StoryTests(unittest.TestCase):
    def test_target_sources(self):
        task = "Подойти к дяде Славе"
        self.assertEqual(select_story_target(task, [1,2,3,4], [5,6,7,8], []),
                         ((1,2,3,4), "checkpoint"))
        self.assertEqual(select_story_target(task, None, [5,6,7,8], []),
                         ((5,6,7,8), "race checkpoint"))
        label = {"text": "{FFFFFF}Дядя Слава", "position": [11,22,33], "attached": False}
        self.assertEqual(select_story_target(task, None, None, [label]),
                         ((11,22,33,2.0), "3D-подпись Дядя Слава"))
        self.assertEqual(select_story_target(task, None, None, [dict(label, attached=True)]),
                         (None, None))
        self.assertEqual(select_story_target(task, None, None, [label, dict(label, position=[1,2,3])]),
                         (None, None))
        self.assertEqual(select_story_target("Подойти к магазину", None, None, [label]),
                         (None, None))

    def test_slava_marker_matches_multiline_label(self):
        labels = [
            {"text": "{ffff00}Дядя Слава\n{ffffff}Подойдите для взаимодействия",
             "position": p, "attached": False}
            for p in ([1792.5189,2530.3308,14.5505],
                      [2751.7431640625,-2441.91943359375,21.813438415527344],
                      [-2169.1899,1548.7900,9.88])
        ]
        marker = [2749.426025390625,-2441.76904296875,21.813438415527344]
        pos = [2742.06298828125,-2445.180419921875,21.813438415527344]
        result = select_story_target("Подойти к дяде Славе", None, None,
                                     labels, [{"type":85,"position":marker}], pos)
        self.assertEqual(result, ((*marker, 0.75), "метка карты 85 — Дядя Слава"))
        npc = labels[1]["position"]
        for current in (marker, [(a+b)/2 for a,b in zip(marker,npc)], npc):
            self.assertEqual(select_story_target("Подойти к дяде Славе", None, None,
                             labels, [{"type":85,"position":marker}], current),
                             ((*npc, 0.5), "подход непосредственно к Дяде Славе"))
        self.assertEqual(select_story_target("Подойти к дяде Славе", None, None,
                         labels, [{"type":85,"position":[0,0,0]}], None), (None,None))

    def test_observed_stages(self):
        self.assertEqual(stage_kind("Сесть в «ласточку» Дяди Славы"), "vehicle_entry")
        self.assertEqual(stage_kind("Отправиться в Арзамас"), "drive")
        self.assertEqual(stage_kind("Перекусить в уличном киоске"), "walk")
        self.assertEqual(stage_kind("Сдайте руду на ленту"), "work")

    def test_observed_pedestrian_marker(self):
        icon = {"type": 85, "position": [10, 0, 0]}
        args = ("Перекусить в уличном киоске", None, None, [])
        self.assertEqual(select_story_target(*args, [icon], [0,0,0]),
                         ((10,0,0,0.75), "ближняя метка карты 85"))
        self.assertEqual(select_story_target(*args, [icon], [100,0,0]), (None,None))
        self.assertEqual(select_story_target(*args, [icon, dict(icon, position=[11,0,0])], [0,0,0]), (None,None))

    def test_drive_not_straight_line(self):
        p, api = StoryPilot(True), FakeAPI()
        p.tick(api, "Подойти к дяде Славе", None, None, set(), False)
        p.tick(api, "Отправиться в Арзамас", (100,200,0,2), None, set(), False)
        self.assertEqual(api.moves, [])
        self.assertIn("дорожный маршрут", p.status)

    def test_slava_pickup_once(self):
        p, api = StoryPilot(True), FakeAPI()
        api.pickups = {19: {"x": 1, "y": 0, "z": 0, "model_id": 123}}
        for _ in range(2):
            p.tick(api, "Подойти к дяде Славе", (0,0,0,0.5), None, set(), False,
                   "подход непосредственно к Дяде Славе")
        self.assertEqual(api.interactions, [("pickup", 19)])

    def test_slava_ambiguous_pickup(self):
        p, api = StoryPilot(True), FakeAPI()
        api.pickups = {19: {"x": 1, "y": 0, "z": 0}, 20: {"x": 0, "y": 1, "z": 0}}
        p.tick(api, "Подойти к дяде Славе", (0,0,0,0.5), None, set(), False,
               "подход непосредственно к Дяде Славе")
        self.assertEqual(api.interactions, [])

    def test_slava_explicit_button(self):
        p, api = StoryPilot(True), FakeAPI()
        p.tick(api, "Подойти к дяде Славе", (0,0,0,0.5), None, set(), False,
               "подход непосредственно к Дяде Славе", [(12,"Поговорить",True)])
        self.assertEqual(api.interactions, [("textdraw",12)])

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
