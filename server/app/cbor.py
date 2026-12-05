"""A small CBOR (RFC 8949) decoder.

Newer Auctionator versions pack each realm's price database into one string with WoW's
C_EncodingUtil.SerializeCBOR, so the game loads faster. This reads that string back.
Byte strings come back as str (UTF-8, or Latin-1 if they are not valid UTF-8).
"""
import struct


class CBORError(ValueError):
    pass


_BREAK = object()


def _text(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


class _Reader:
    def __init__(self, data):
        self.d = data
        self.i = 0

    def byte(self):
        if self.i >= len(self.d):
            raise CBORError("data ends too early")
        b = self.d[self.i]
        self.i += 1
        return b

    def take(self, n):
        j = self.i + n
        if j > len(self.d):
            raise CBORError("data ends too early")
        out = self.d[self.i:j]
        self.i = j
        return out

    def length(self, info):
        if info < 24:
            return info
        if info == 24:
            return self.byte()
        if info == 25:
            return int.from_bytes(self.take(2), "big")
        if info == 26:
            return int.from_bytes(self.take(4), "big")
        if info == 27:
            return int.from_bytes(self.take(8), "big")
        if info == 31:
            return None               # indefinite length
        raise CBORError(f"bad length code {info} at offset {self.i}")

    def chunks(self, major):
        out = bytearray()
        while True:
            item = self.value()
            if item is _BREAK:
                return bytes(out)
            if not isinstance(item, (str, bytes)):
                raise CBORError("bad chunk in an indefinite-length string")
            out += item.encode("utf-8") if isinstance(item, str) else item

    def value(self):
        ib = self.byte()
        major, info = ib >> 5, ib & 31
        if major == 0:
            return self.length(info)
        if major == 1:
            return -1 - self.length(info)
        if major in (2, 3):
            n = self.length(info)
            raw = self.chunks(major) if n is None else bytes(self.take(n))
            return _text(raw)
        if major == 4:
            n = self.length(info)
            out = []
            while n is None or len(out) < n:
                item = self.value()
                if item is _BREAK and n is None:
                    break
                out.append(item)
            return out
        if major == 5:
            n = self.length(info)
            out = {}
            count = 0
            while n is None or count < n:
                key = self.value()
                if key is _BREAK and n is None:
                    break
                if isinstance(key, (list, dict)):
                    key = repr(key)
                out[key] = self.value()
                count += 1
            return out
        if major == 6:
            self.length(info)         # tag number: ignored, the tagged value is what we want
            return self.value()
        # major 7: simple values and floats
        if info == 20:
            return False
        if info == 21:
            return True
        if info in (22, 23):
            return None
        if info == 25:
            return struct.unpack(">e", self.take(2))[0]
        if info == 26:
            return struct.unpack(">f", self.take(4))[0]
        if info == 27:
            return struct.unpack(">d", self.take(8))[0]
        if info == 31:
            return _BREAK
        if info == 24:
            self.byte()
            return None
        return None


def loads(data):
    """Decodes one CBOR value from bytes."""
    r = _Reader(memoryview(bytes(data)))
    out = r.value()
    if out is _BREAK:
        raise CBORError("unexpected break")
    return out
