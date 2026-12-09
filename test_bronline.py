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
        self.assertIn('Общий онлайн: 10', build_report([('green',10),('red',None)]))
        self.assertIn('Общий онлайн: нет данных', build_report([('red',None)]))

    def test_total_over_1000(self):
        result = build_report([('🟢 A — 1200/1500', 1200), ('🟢 B — 500/1500', 500), ('🔴 C — нет ответа', None)])
        self.assertEqual(result, 'Online:\n\n🟢 A — 1200/1500\n🟢 B — 500/1500\n🔴 C — нет ответа\n\nОбщий онлайн: 1700\n\n\ntg: @dyrkatesta')

    def test_snapshot_shared(self):
        import bronline
        from unittest.mock import patch
        bronline._cache = None
        try:
            with patch('bronline.query', return_value=(123,1500)) as q:
                s = bronline.snapshot()
                self.assertEqual(s['total'], 123 * len(s['servers']))
                self.assertEqual(s['answered'], len(s['servers']))
                self.assertEqual(bronline.online_report(), s['report'])
                self.assertEqual(q.call_count, len(s['servers']))
        finally:
            bronline._cache = None
