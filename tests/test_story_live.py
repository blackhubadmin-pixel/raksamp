import unittest
from unittest.mock import Mock
from story_live import (Action, food_action, vehicle_dialog_action, execute,
                        preserve_kiosk_task, close_kiosk_hint, tutorial_control_delay)


class StoryLiveTests(unittest.TestCase):
    def test_fast_tutorial_controller_only(self):
        opts = dict(test_mode=True, authenticated=True, active=True)
        self.assertEqual(tutorial_control_delay(1.0, **opts), 0.25)
        self.assertEqual(tutorial_control_delay(0.15, **opts), 0.15)
        for flag in opts:
            self.assertEqual(tutorial_control_delay(1.0, **dict(opts, **{flag: False})), 1.0)

    def test_food(self):
        self.assertEqual(food_action('Перекусить в уличном киоске', {'o': 1, 'items': [{'name': 'Чай', 'id': 42, 'price': 30}]}), Action('food', 42))

    def test_food_unknown_id_or_price(self):
        for item in ({'name': 'Чай', 'price': 30}, {'name': 'Чай', 'id': 42, 'price': 80}, {'name': 'Чай', 'id': True, 'price': 30}):
            self.assertIsNone(food_action('Перекусить в уличном киоске', {'o': 1, 'items': [item]}))

    def test_ambiguous_food(self):
        self.assertIsNone(food_action('Перекусить в уличном киоске', {'o': 1, 'items': [{'name': 'Чай', 'id': i, 'price': 30} for i in (42, 43)]}))

    def test_captured_kiosk_menu(self):
        task = 'Перекусить в уличном киоске'
        self.assertEqual(food_action(task, {'o': 1, 'm': 100000}), Action('food', 32))
        for data in ({'o': 1}, {'o': 1, 'm': 29}, {'o': 1, 'm': True},
                     {'o': 0, 'm': 100000}, {'o': 1, 'm': 100000, 'items': []}):
            self.assertIsNone(food_action(task, data))
        self.assertIsNone(food_action('Вернуться к дяде Славе', {'o': 1, 'm': 100000}))

    def test_kiosk_close_uses_distinct_delivery_profile(self):
        session = Mock()
        session.send_json.return_value = True
        self.assertTrue(close_kiosk_hint(session))
        session.send_json.assert_called_once_with(87, {'c': 1}, packet_name='interface_kiosk_hint_close')
        session.send_json.return_value = False
        self.assertFalse(close_kiosk_hint(session))

    def test_kiosk_hud_close_before_menu(self):
        task = 'Перекусить в уличном киоске'
        self.assertTrue(preserve_kiosk_task(task, 'kiosk_hint_close_requested'))
        self.assertTrue(preserve_kiosk_task(task, 'kiosk_hint_closed'))
        self.assertFalse(preserve_kiosk_task(task, 'waiting_checkpoint'))
        self.assertFalse(preserve_kiosk_task('Вернуться к дяде Славе', 'kiosk_hint_closed'))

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
