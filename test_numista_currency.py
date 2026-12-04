import unittest
from decimal import Decimal
from numista_currency import *
class CurrencyTests(unittest.TestCase):
    def test_peseta(self): self.assertTrue(nominal_matches({'title':'5 Pesetas'},Decimal(5),'Pesetas'))
    def test_wrong_unit(self): self.assertFalse(nominal_matches({'title':'5 Centavos'},Decimal(5),'Pesetas'))
    def test_wrong_value(self): self.assertFalse(nominal_matches({'title':'10 Pesetas'},Decimal(5),'Pesetas'))
    def test_unknown(self): self.assertFalse(supported('T'))
    def test_euro(self): self.assertEqual(denomination(Decimal('.2'),'EUR'),'20 euro cent')
