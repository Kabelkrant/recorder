"""Programmagegevens van de iHDR-5200C, HMT-versie 0x0111 (little endian)."""
import os
import stat
import struct
import unicodedata


GENRES = {
    1: "Film en drama", 2: "Nieuws en actualiteiten", 3: "Amusement",
    4: "Sport", 5: "Kinderen en jeugd", 6: "Muziek en dans",
    7: "Kunst en cultuur", 8: "Maatschappij en politiek",
    9: "Educatie en wetenschap", 10: "Vrije tijd",
}


def decode(data):
    """DVB-tekst. Behoud spaties aan de grenzen tussen tekstblokken."""
    encoding = "utf-8"
    if data and 0 < data[0] < 32:
        tag, data = data[0], data[1:]
        if 1 <= tag <= 11:
            encoding = f"iso8859-{tag+4}"
        elif tag == 16 and len(data) >= 2:
            encoding, data = f"iso8859-{int.from_bytes(data[:2], 'big')}", data[2:]
        elif tag == 17:
            encoding = "utf-16-be"
    if encoding != "utf-16-be":
        data = data.split(b"\0", 1)[0]
    try:
        text = data.decode(encoding)
    except (LookupError, UnicodeError):
        text = data.decode("latin-1")
    return "".join(c for c in text.split("\0", 1)[0].replace("\x8a", " ")
                   if not unicodedata.category(c).startswith("C"))


def description(data, event):
    # De header verwijst zelf naar de uitgebreide tekst van het gekozen programma.
    # In dezelfde HMT staan vaak ook de vorige en volgende uitzending.
    count, start = struct.unpack_from("<II", data, event+0x240)
    stride = 0xD14
    if not 1 <= count <= 16 or start < 0x3000 or start+count*stride > len(data):
        return ""
    parts = []
    for i in range(count):
        pos = start+i*stride
        if data[pos] != i or data[pos+1] != count-1:
            return ""
        length = data[pos+0xC13]
        parts.append(decode(data[pos+0xC14:pos+0xC14+length]))
    return "".join(parts).strip()


def valid_time(value):
    return type(value) is int and 946684800 <= value < 4102444800


def parse(data):
    if len(data) < 0x668 or data[:2] != b"\x11\x01":
        return {}
    start, end, duration = struct.unpack_from("<III", data, 0x280)
    channel = struct.unpack_from("<I", data, 0x38C)[0]
    event = 0x420
    scheduled, length = struct.unpack_from("<II", data, event)
    title = decode(data[0x43E:0x53E]).strip() or decode(data[0x29A:0x31C]).strip()
    short = decode(data[0x53E:0x63E]).strip()
    synopsis = description(data, event)
    # Sommige bestanden hebben alleen een verwijzing in de EPG-tabel.
    if not synopsis and scheduled and len(data) >= 0x3000:
        count = struct.unpack_from("<I", data, 0x1000)[0]
        for i in range(min(count, 255)):
            kind, _, offset, size = struct.unpack_from("<4I", data, 0x1004+32*i)
            pos = offset+32
            if (kind == 2 and offset >= 0x3000 and size >= 0x248 and pos+size <= len(data)
                    and data[pos:pos+8] == data[event:event+8]):
                synopsis = description(data, pos)
                if synopsis:
                    break
    result = {
        "title": title,
        "channel": decode(data[0x390:0x3BC]).strip(),
        "channelNumber": channel if channel <= 99999 else None,
        "genre": GENRES.get(data[0x43C] >> 4),
        "summary": short if short and short != synopsis else None,
        "description": synopsis,
        "start": start if valid_time(start) else None,
        "end": end if start and 0 < end-start <= 604800 else None,
        "duration": duration if duration <= 604800 else None,
        "scheduled": scheduled if valid_time(scheduled) else None,
        "scheduledDuration": length if length <= 604800 else None,
    }
    return {key: value for key, value in result.items() if value}


def read(path, stamp):
    if not 0x668 <= stamp[0] <= 4*1024*1024:
        return {}
    with open(path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or [info.st_size, info.st_mtime_ns] != stamp:
            return {}
        return parse(f.read(stamp[0]))
