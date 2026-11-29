import unittest
from latest_value import LatestValue

class LatestTests(unittest.TestCase):
    def test_slow_ui_only_sees_latest(self):
        slot=LatestValue()
        for i in range(100): slot.publish(i)
        self.assertEqual(slot.take(),99)
        self.assertIsNone(slot.take())
        slot.publish(100); slot.clear()
        self.assertIsNone(slot.take())
