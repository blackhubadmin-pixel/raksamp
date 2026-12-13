import unittest
from unittest.mock import Mock
from story_live import Action, food_action, vehicle_dialog_action, execute


class StoryLiveTests(unittest.TestCase):
    def test_food(self):
        self.assertEqual(food_action('Перекусить в уличном киоске', {'o': 1, 'items': [{'name': 'Чай', 'id': 42, 'price': 30}]}), Action('food', 42))

    def test_food_unknown_id_or_price(self):
        for item in ({'name': 'Чай', 'price': 30}, {'name': 'Чай', 'id': 42, 'price': 80}, {'name': 'Чай', 'id': True, 'price': 30}):
            self.assertIsNone(food_action('Перекусить в уличном киоске', {'o': 1, 'items': [item]}))

    def test_ambiguous_food(self):
        self.assertIsNone(food_action('Перекусить в уличном киоске', {'o': 1, 'items': [{'name': 'Чай', 'id': i, 'price': 30} for i in (42, 43)]}))

    def test_vehicle(self):
        d = {'dialog_id': 7, 'dialog_style': 5, 'dialog_title': 'Вызов транспорта', 'dialog_button1': 'Выбрать', 'dialog_info': 'Номер\tНазвание\tСтоимость\n1\tЛасточка дяди Славы\tБесплатно'}
        self.assertEqual(vehicle_dialog_action('Подойти к парковке автомобилей', d), Action('transport', 0))
        self.assertIsNone(vehicle_dialog_action('Войти в шахту', d))
        d['dialog_info'] = d['dialog_info'].replace('Бесплатно', '1000')
        self.assertIsNone(vehicle_dialog_action('Подойти к парковке автомобилей', d))

    def test_dispatch(self):
        api = Mock()
        api.is_connected.return_value = True
        api.SendDialogResponse.return_value = True
        self.assertTrue(execute(api, Action('food', 42)))
        api.setbotfood.assert_called_once_with(42)
        self.assertTrue(execute(api, Action('transport', 0)))
        api.SendDialogResponse.assert_called_once_with(r=1, l=0)

    def test_disconnected(self):
        api = Mock()
        api.is_connected.return_value = False
        self.assertFalse(execute(api, Action('food', 42)))
        api.setbotfood.assert_not_called()
