import unittest
from main import parse_page

class ParserTest(unittest.TestCase):
    def test_table(self):
        html = """<table><tr><th>Название</th><th>Игроки</th><th>IP:Порт</th></tr>
        <tr><td><a>BLACK RUSSIA | TEST</a></td><td>12&nbsp;/&nbsp;1300</td><td>192.0.2.1:7777</td></tr>
        <tr><td>BLACK RUSSIA | RIO</td><td>4 / 100</td><td>192.0.2.2:7777</td></tr>
        <tr><td>BLACK RUSSIA | TEST</td><td>0 / 1500</td><td>192.0.2.3:7777</td></tr></table>"""
        self.assertEqual(parse_page(html), {"192.0.2.1:7777": (12, 1300), "192.0.2.3:7777": (0, 1500)})
    def test_empty(self):
        self.assertEqual(parse_page("<table><tr><th>Название</th><th>Игроки</th><th>IP:Порт</th></tr></table>"), {})
    def test_error(self):
        with self.assertRaises(ValueError):
            parse_page("<html>Access denied</html>")
