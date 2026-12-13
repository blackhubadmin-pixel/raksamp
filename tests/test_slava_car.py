import unittest
from story_live import slava_car_task, slava_car_candidate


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

    def test_wrong_task(self):
        self.assertIsNone(slava_car_candidate('Подойти к парковке автомобилей', self.car, self.position))


if __name__ == '__main__':
    unittest.main()
