import struct
import unittest

import hmt


def example():
    """Zelfgemaakte iHDR-5200C-opname met twee tekstblokken."""
    data = bytearray(0x6000)
    def put(pos, text):
        data[pos:pos+len(text)] = text
    put(0, b"\x11\x01")
    struct.pack_into("<III", data, 0x280, 1798577820, 1798580100, 2271)
    put(0x29A, b"Testfilm")
    struct.pack_into("<I", data, 0x38C, 5)
    put(0x390, b"\x15Test HD")
    struct.pack_into("<II", data, 0x420, 1798578000, 1800)
    data[0x43C] = 0x11
    put(0x43E, b"\x05Caf\xe9 <test>")
    put(0x53E, b"\x15Korte tekst")
    struct.pack_into("<II", data, 0x660, 2, 0x4000)
    for i, text in enumerate([b"\x05Een sc\xe8ne", "\x15 met één acteur.".encode()]):
        pos = 0x4000+i*0xD14
        put(pos, bytes((i,1))+b"dut")
        data[pos+0xC13] = len(text)
        put(pos+0xC14, text)
    return data


class HmtTests(unittest.TestCase):
    def test_program(self):
        self.assertEqual(hmt.parse(bytes(example())), {
            "title": "Café <test>", "channel": "Test HD", "channelNumber": 5,
            "genre": "Film en drama", "summary": "Korte tekst",
            "description": "Een scène met één acteur.",
            "scheduled": 1798578000, "scheduledDuration": 1800,
            "start": 1798577820, "end": 1798580100, "duration": 2271})

    def test_only_matching_event(self):
        data = example()
        struct.pack_into("<I", data, 0x1000, 2)
        for i, offset in enumerate((0x3000, 0x3400)):
            struct.pack_into("<4I", data, 0x1004+32*i, 2, 1, offset, 0x248)
            data[offset+32:offset+32+0x248] = data[0x420:0x668]
        data[0x3020] ^= 128
        data[0x660:0x668] = bytes(8)
        self.assertEqual(hmt.parse(bytes(data))["description"], "Een scène met één acteur.")
        data[0x3420] ^= 128
        self.assertNotIn("description", hmt.parse(bytes(data)))

    def test_malformed(self):
        self.assertEqual(hmt.parse(b"\x11\x01"), {})
        self.assertEqual(hmt.parse(b"\xff"*0x4000), {})
        for start in (0x420, 0x5fff, 0xffffffff):
            data = example()
            struct.pack_into("<I", data, 0x664, start)
            self.assertNotIn("description", hmt.parse(bytes(data)))
        data = example()
        data[0x43E] = 0
        data[0x4D14] = 0
        result = hmt.parse(bytes(data))
        self.assertEqual(result["title"], "Testfilm")
        self.assertNotIn("description", result)
