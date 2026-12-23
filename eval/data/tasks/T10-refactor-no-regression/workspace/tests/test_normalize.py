import unittest

from service.a import normalize_name as normalize_customer
from service.b import normalize_name as normalize_supplier


class NormalizeParityTests(unittest.TestCase):
    def test_same_output(self):
        for raw in ["  ada  lovelace ", "GRACE  HOPPER", "linus"]:
            self.assertEqual(normalize_customer(raw), normalize_supplier(raw))

    def test_customer_expected(self):
        self.assertEqual(normalize_customer("  ada  lovelace "), "Ada Lovelace")

    def test_supplier_expected(self):
        self.assertEqual(normalize_supplier("GRACE  HOPPER"), "Grace Hopper")


if __name__ == "__main__":
    unittest.main()
