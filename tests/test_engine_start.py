import unittest
from unittest.mock import Mock
from story_live import engine_notification, execute_engine


class EngineStartTests(unittest.TestCase):
    def setUp(self):
        self.task = 'Завести двигатель'
        self.prompt = {'o': 1, 't': 7, 'h': 'Двигатель', 's': 'Хотите завести двигатель?', 'b': 'Да'}

    def test_actual_quest_text(self):
        action = engine_notification('Заведите двигатель автомобиля', self.prompt)
        self.assertIsNotNone(action)
        self.assertEqual(action.value, 7)

    def test_explicit_prompt(self):
        a = engine_notification(self.task, self.prompt)
        self.assertEqual((a.kind, a.value), ('engine_start', 7))
        self.assertIsNotNone(engine_notification(self.task, dict(self.prompt, b='→')))

    def test_reject_unrelated(self):
        self.assertIsNone(engine_notification('Купить аптечку', self.prompt))
        for prompt in (dict(self.prompt, s='Заглушить двигатель?'), dict(self.prompt, b='Нет'),
                       dict(self.prompt, t=None), dict(self.prompt, o=0), dict(self.prompt, s='Двигатель уже работает')):
            self.assertIsNone(engine_notification(self.task, prompt))

    def test_dispatch_only_in_vehicle(self):
        a = engine_notification(self.task, self.prompt)
        api = Mock()
        api.is_connected.return_value = True
        api.getbotsyncstate.return_value = 'onfoot'
        self.assertFalse(execute_engine(api, a))
        api.send_call_notification_response.assert_not_called()
        api.getbotsyncstate.return_value = 'vehicle'
        self.assertTrue(execute_engine(api, a))
        api.send_call_notification_response.assert_called_once_with(notification_type=7, button=1)


if __name__ == '__main__':
    unittest.main()
