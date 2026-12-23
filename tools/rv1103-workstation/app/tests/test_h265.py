import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from h265 import WIRE, parse_header


class H265Tests(unittest.TestCase):
    def test_header_retains_sequence_and_timestamp(self):
        header = WIRE.pack(0x35363248, 1, 24, 12000, 123, 987654321)
        self.assertEqual(parse_header(header), (12000, 123, 987654321))

    def test_incompatible_or_unbounded_header_is_rejected(self):
        for header in (b"", WIRE.pack(0,1,24,1,1,1), WIRE.pack(0x35363248,2,24,1,1,1),
                       WIRE.pack(0x35363248,1,24,0,1,1), WIRE.pack(0x35363248,1,24,5000000,1,1)):
            with self.subTest(header=header), self.assertRaises(ValueError):
                parse_header(header)


if __name__ == "__main__": unittest.main()
