import unittest
from unittest.mock import Mock, patch
from main import handle, _bronline_last


class MonitorTests(unittest.TestCase):
    def setUp(self):
        _bronline_last.clear()

    def test_command(self):
        tg = Mock()
        msg = {'message': {'chat': {'type': 'private', 'id': 1}, 'text': '/bronline'}}
        with patch('main.online_report', return_value='Online:') as report:
            handle(tg, None, msg)
            handle(tg, None, msg)
        report.assert_called_once()
        tg.send.assert_called_once_with(1, 'Online:', True)
