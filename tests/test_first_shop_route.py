import unittest
from story_route import FIRST_SHOP_ROUTE, FirstShopDrive, first_shop_task


class FirstShopDriveTests(unittest.TestCase):
    def test_exact_task(self):
        self.assertTrue(first_shop_task('Отправиться в магазин «24/7»'))
        self.assertTrue(first_shop_task('Отправьтесь в магазин 24/7'))
        self.assertFalse(first_shop_task('Войти в магазин 24/7'))

    def test_full_path(self):
        route = FirstShopDrive()
        position = FIRST_SHOP_ROUTE[0]
        for target in FIRST_SHOP_ROUTE[1:]:
            self.assertEqual(route.next_point(position, False), target)
            self.assertIsNone(route.next_point(position, True))
            position = target
        self.assertIsNone(route.next_point(position, False))
        self.assertTrue(route.done)

    def test_wrong_spawn(self):
        route = FirstShopDrive()
        self.assertIsNone(route.next_point((0, 0, 0), False))
        self.assertEqual(route.failed, 'wrong_spawn')

    def test_stopped_before_arrival(self):
        route = FirstShopDrive()
        position = FIRST_SHOP_ROUTE[0]
        route.next_point(position, False)
        self.assertIsNone(route.next_point(position, False))
        self.assertEqual(route.failed, 'waypoint_not_reached')


if __name__ == '__main__':
    unittest.main()
