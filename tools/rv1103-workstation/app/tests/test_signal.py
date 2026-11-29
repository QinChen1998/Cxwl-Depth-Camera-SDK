import struct
import unittest
from protocol import HEADER,decode_packet

class SignalTests(unittest.TestCase):
    def packet(self):
        packet=bytearray(10995)
        HEADER.pack_into(packet,0,0x39464D54,5,HEADER.size,len(packet),1,100,1,32,48,1,0,1,0,0)
        struct.pack_into('<1536H',packet,7922,*range(1536))
        packet[10994]=1
        return packet

    def test_signal_16bit_and_presence(self):
        p=self.packet()
        struct.pack_into('<H',p,7922,65535)
        f=decode_packet(p)
        self.assertTrue(f['signal_present'])
        self.assertEqual(f['signal'][0],65535)
        self.assertEqual(f['signal'][-1],1535)
        p[10994]=0
        self.assertIsNone(decode_packet(p)['signal'])

    def test_truncation_and_flag_rejected(self):
        p=self.packet()
        with self.assertRaises(ValueError): decode_packet(p[:-1])
        p[10994]=2
        with self.assertRaises(ValueError): decode_packet(p)
