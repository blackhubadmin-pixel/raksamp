import unittest
from unittest.mock import patch
from bronline import check, build_report

class BRTests(unittest.TestCase):
    def test_zero_is_green(self):
        with patch('bronline.query', return_value=(0,1300)):
            self.assertEqual(check({'name':'test','ip':'192.0.2.1','port':7010}), ('🟢 test — 0/1300', 0))
    def test_no_answer(self):
        with patch('bronline.query', side_effect=TimeoutError):
            self.assertEqual(check({'name':'test','ip':'192.0.2.1','port':7010}), ('🔴 test — нет ответа', None))
    def test_missing_port(self):
        with patch('bronline.query') as query:
            self.assertEqual(check({'name':'test','ip':'192.0.2.1','port':None}), ('⚪ test — порт не указан', None))
            query.assert_not_called()
    def test_total(self):
        self.assertIn('Общий онлайн ответивших: 10', build_report([('green',10),('red',None)]))
        self.assertIn('Общий онлайн: нет данных', build_report([('red',None)]))
