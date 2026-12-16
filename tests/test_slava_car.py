import unittest
from unittest.mock import Mock
from story_live import (ReturnCar, slava_car_task, slava_car_candidate,
                        return_car_task, return_car_candidate)
from story_styling import ROUTE, StylingDrive


class SlavaCarTests(unittest.TestCase):
    def setUp(self):
        self.task = 'Сесть в “ласточку” дяди Славы'
        self.position = (100., 100., 20.)
        self.car = {17: {'x': 103., 'y': 101., 'z': 20.}}

    def test_exact_task(self):
        self.assertTrue(slava_car_task(self.task))
        self.assertTrue(slava_car_task('Сесть в «ласточку» дяди Славы'))
        self.assertFalse(slava_car_task('Сесть в автомобиль'))

    def test_unique_vehicle(self):
        self.assertEqual(slava_car_candidate(self.task, self.car, self.position), (17, (103., 101., 20.)))

    def test_ambiguous(self):
        self.assertIsNone(slava_car_candidate(self.task, dict(self.car, **{}) | {18: {'x': 104., 'y': 101., 'z': 20.}}, self.position))

    def test_absent_far_invalid(self):
        for cars in ({}, {17: {'x': 200., 'y': 100., 'z': 20.}}, {17: {'x': float('nan'), 'y': 100., 'z': 20.}}):
            self.assertIsNone(slava_car_candidate(self.task, cars, self.position))

    def test_return_car_uses_only_parked_id(self):
        task = "Сесть в автомобиль"
        cars = self.car | {18: {"x": 104., "y": 101., "z": 20.}}
        self.assertTrue(return_car_task(task))
        self.assertEqual(return_car_candidate(task, cars, self.position, 17), (17, (103., 101., 20.)))
        self.assertIsNone(return_car_candidate(task, cars, self.position, None))
        self.assertIsNone(return_car_candidate(task, cars, self.position, 19))
        for point in ({"x": 150., "y": 100., "z": 20.}, {"x": 100., "y": 100., "z": 25.}):
            self.assertIsNone(return_car_candidate(task, {17: point}, self.position, 17))

    def test_return_does_not_board_inside_or_select_another_car(self):
        step, api = ReturnCar(), Mock()
        api.getbotinterior.return_value = 1
        api.getbotsyncstate.return_value = "onfoot"
        api.getbotposition.return_value = self.position
        api.getallvehicles.return_value = self.car
        api.getbottargetposition.return_value = None
        self.assertEqual(step.step(api, "Сесть в автомобиль", 17, 0)[0], "car_wait_outside")
        api.getbotinterior.return_value = 0
        self.assertEqual(step.step(api, "Сесть в автомобиль", 19, 1)[0], "car_wait_assignment")
        api.setbotvehicle.assert_not_called()

    def test_return_approaches_and_retries_only_the_same_car(self):
        step, api = ReturnCar(), Mock()
        task = "Сесть в автомобиль"
        api.getbotinterior.return_value = 0
        api.getbotsyncstate.return_value = "onfoot"
        api.getbotposition.return_value = (90., 100., 20.)
        api.getallvehicles.return_value = self.car
        api.getbottargetposition.return_value = None
        api.setbotvehicle.return_value = True
        self.assertEqual(step.step(api, task, 17, 0)[0], "car_walk_started")
        self.assertEqual(step.step(api, task, 17, 1)[0], "car_walk_started")
        api.MoveToCoord.assert_called_once_with(103., 101., 20., mode="walk",
                                                completion_distance=1.5, stop_on_dialog=True)
        api.getbotposition.return_value = self.position
        self.assertEqual(step.step(api, task, 17, 2)[0], "car_entry_requested")
        self.assertEqual(step.step(api, task, 17, 6)[0], "car_entry_requested")
        api.setbotvehicle.assert_called_once_with(17, seat_id=0)
        step.step(api, task, 17, 7)
        self.assertEqual(api.setbotvehicle.call_count, 2)
        self.assertEqual(step.step(api, task, 17, 12)[0], "car_entry_failed")
        self.assertEqual(api.setbotvehicle.call_count, 2)

    def test_styling_starts_only_after_quest_and_with_parked_car(self):
        task = "Сесть в автомобиль"
        step, drive, api, session = ReturnCar(), StylingDrive(), Mock(), Mock()
        pos = ROUTE[0]
        api.is_connected.return_value = True
        api.getbotinterior.return_value = 0
        api.getbotsyncstate.return_value = "onfoot"
        api.getallvehicles.return_value = {17: dict(zip(("x", "y", "z"), pos))}
        api.getbotposition.return_value = pos
        api.getbottargetposition.return_value = None
        api.setbotvehicle.return_value = True
        step.step(api, task, 17, 0)
        api.getbotsyncstate.return_value = "vehicle"
        self.assertEqual(step.step(api, task, 17, 7)[0], "car_wait_server_task")
        self.assertEqual(api.setbotvehicle.call_count, 1)
        drive.quest(task)
        self.assertFalse(drive.active)
        api.MoveToCoord.assert_not_called()
        drive.quest("Отправиться в Стайлинг-центр")
        self.assertTrue(drive.active)
        self.assertEqual(drive.tick(api, session, {}, False, False, 8, driver_matches=False)[0],
                         "styling_wait_car")
        api.MoveToCoord.assert_not_called()
        self.assertEqual(drive.tick(api, session, {}, False, False, 9)[0], "styling_moving")
        self.assertEqual(api.MoveToCoord.call_args.args, ROUTE[1])

    def test_wrong_task(self):
        self.assertIsNone(slava_car_candidate('Подойти к парковке автомобилей', self.car, self.position))


if __name__ == '__main__':
    unittest.main()
