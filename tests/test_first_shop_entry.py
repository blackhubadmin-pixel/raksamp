import unittest
from story_route import (FIRST_SHOP_ROUTE, FIRST_SHOP_ENTRANCE, FirstShopEntry,
                         first_shop_entry_task, first_shop_entry_marker)


class FirstShopEntryTests(unittest.TestCase):
    def setUp(self):
        self.park = FIRST_SHOP_ROUTE[-1]
        self.marker = {"position": FIRST_SHOP_ENTRANCE, "type": 85, "style": 0}

    def test_exact_entry_task(self):
        self.assertTrue(first_shop_entry_task("Войти в магазин «24/7»"))
        self.assertTrue(first_shop_entry_task("Войдите в магазин 24/7"))
        self.assertFalse(first_shop_entry_task("Выйти из магазина 24/7"))

    def test_gps_only_near_door(self):
        self.assertEqual(first_shop_entry_marker({0:self.marker}, self.park), FIRST_SHOP_ENTRANCE)
        self.assertIsNone(first_shop_entry_marker({0:dict(self.marker, position=self.park)}, self.park))
        self.assertIsNone(first_shop_entry_marker({0:dict(self.marker, type=1)}, self.park))
        self.assertIsNone(first_shop_entry_marker({0:self.marker}, (0,0,0)))
        self.assertIsNone(first_shop_entry_marker({}, self.park))

    def test_ambiguous_marker(self):
        x,y,z = FIRST_SHOP_ENTRANCE
        self.assertIsNone(first_shop_entry_marker({0:self.marker,1:dict(self.marker,position=(x+1,y,z))}, self.park))

    def test_interior_transition(self):
        entry = FirstShopEntry()
        self.assertFalse(entry.begin((0,0,0), 0))
        self.assertTrue(entry.begin(self.park, 0))
        self.assertFalse(entry.entered(0))
        self.assertTrue(entry.entered(17))
        entry.reset()
        self.assertFalse(entry.entered(17))


if __name__ == "__main__":
    unittest.main()
