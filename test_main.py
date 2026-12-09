import unittest
from main import parse_servers, open_db, update_snapshot, report

class MonitorTests(unittest.TestCase):
    def test_parse(self):
        html = '''<table><tr><td>BLACK RUSSIA | TEST</td><td>4 / 1300</td><td>192.0.2.1:7010</td></tr><tr><td>BLACK RUSSIA | RIO</td><td>2/1500</td><td>192.0.2.2:7020</td></tr><tr><td><a>BLACK RUSSIA | TEST</a>&nbsp;</td><td>0&nbsp;/&nbsp;1500</td><td>192.0.2.3:7030</td></tr></table>'''
        self.assertEqual(parse_servers(html), {'192.0.2.1:7010':(4,1300),'192.0.2.3:7030':(0,1500)})
    def test_invalid(self):
        with self.assertRaises(ValueError): parse_servers('<html>error</html>')
    def test_transitions(self):
        db = open_db(':memory:')
        a,b='192.0.2.1:7010','192.0.2.2:7020'
        self.assertEqual(update_snapshot(db,{a:(0,100),b:(1,100)}),[])
        self.assertEqual(len(update_snapshot(db,{a:(4,100),b:(0,100)})),2)
        self.assertIn('Общий онлайн: 4',report(db))
        self.assertEqual(update_snapshot(db,{a:(4,100)}),[])
        self.assertIn('отсутствует',update_snapshot(db,{a:(4,100)})[0])
        self.assertIn('Снова виден',update_snapshot(db,{a:(4,100),b:(3,100)})[0])
        db.close()

if __name__ == '__main__': unittest.main()
