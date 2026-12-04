import unittest
from numista_match import choose
class MatchTests(unittest.TestCase):
    def test_translation(self): self.assertEqual(choose({1:'2 Euros (Treaty of Rome)',2:'2 Euros (2nd map)'},'Tratado de Roma'),1)
    def test_ambiguity(self): self.assertIsNone(choose({1:'2 Euros Hamburg',2:'2 Euros Hamburg II'},'Hamburg'))
    def test_missing_description(self): self.assertIsNone(choose({1:'2 Euros Hamburg',2:'2 Euros (2nd map)'},''))
    def test_pattern(self): self.assertIsNone(choose({1:'2 Euros Pattern'},''))
    def test_wrong_description(self): self.assertIsNone(choose({1:'2 Euros Berlin'},'Hamburg'))
    def test_unique(self): self.assertEqual(choose({1:'2 Euros (2nd map)'},''),1)
if __name__=='__main__': unittest.main()
