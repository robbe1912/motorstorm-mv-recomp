"""Blocks in the format of evo::Unpack (src/motorstorm/evo_pack.h), packed by an authored packer, for checks. No game data."""
import heapq
import struct

BLOCK = 32768


class Bits:
    """The stream of the format: a byte for bits is opened when one is needed, whole bytes go behind it."""
    def __init__(self):
        self.out, self.at, self.left = bytearray(), 0, 0

    def bit(self, value):
        if not self.left:
            self.at, self.left = len(self.out), 8
            self.out.append(0)
        self.out[self.at] |= value << (8 - self.left)
        self.left -= 1

    def field(self, value, width):
        for i in reversed(range(width)):
            self.bit(value >> i & 1)


def codes(symbols):
    """The table of the format for the symbols that a group uses: (symbol, length) with the longest code first, and the code of each."""
    counts = {}
    for symbol in symbols:
        counts[symbol] = counts.get(symbol, 0) + 1
    heap = [(count, i, [symbol]) for i, (symbol, count) in enumerate(sorted(counts.items()))]
    lengths, order = dict.fromkeys(counts, 1 if len(counts) == 1 else 0), len(heap)
    heapq.heapify(heap)
    while len(heap) > 1:
        (a, _, x), (b, _, y) = heapq.heappop(heap), heapq.heappop(heap)
        for symbol in x + y:
            lengths[symbol] += 1
        heapq.heappush(heap, (a + b, order, x + y))
        order += 1
    table = sorted(lengths.items(), key=lambda entry: (-entry[1], entry[0]))
    code, last, book = 0, table[0][1], {}
    for symbol, length in table:
        code >>= last - length
        book[symbol] = (code, length)
        code, last = code + 1, length
    return table, book


def copies_of(data):
    """(literals, length, distance) with a search in the last 32 KB. The last copies of a group may have length 0."""
    found, at, start, out = {}, 0, 0, []
    while at < len(data):
        best = (0, 0)
        for place in reversed(found.get(data[at:at + 3], [])[-24:]):
            length = 0
            while length < 1278 and at + length < len(data) and data[place + length] == data[at + length]:
                length += 1
            best = max(best, (length, place - at))
        step = best[0] if best[0] >= 3 else 1
        if step >= 3:
            out.append((data[start:at], step, -best[1]))
        for i in range(at, min(at + step, len(data) - 2)):
            found.setdefault(data[i:i + 3], []).append(i)
        at += step
        if step >= 3:
            start = at
    if start < len(data):
        out.append((data[start:], 0, 0))
    split = []
    for literals, length, distance in out:
        while len(literals) > 255:
            split.append((literals[:255], 0, 0))
            literals = literals[255:]
        split.append((literals, length, distance))
    return split


def pack(data, group=65535):
    """One packed block. `group`: copies per group."""
    bits, copies = Bits(), copies_of(data)
    for first in range(0, len(copies), group):
        part = copies[first:first + group]
        far = [distance.bit_length() if distance > 1 else distance for distance in (d - 1 for _, length, d in part if length)] or [0]
        tables = [codes([min(length, 255) for _, length, _ in part]), codes([len(literals) for literals, _, _ in part]), codes(far)]
        bits.bit(1)
        bits.out += struct.pack(">H", len(part))
        for table, _ in tables:
            wide, long = max(1, max(s for s, _ in table).bit_length()), max(1, max(n - 1 for _, n in table).bit_length())
            bits.out.append(len(table))
            bits.field(wide - 1, 3)
            bits.field(long - 1, 3)
            for symbol, length in table:
                bits.field(symbol, wide)
                bits.field(length - 1, long)
        lengths, runs, distances = (book for _, book in tables)
        for literals, length, distance in part:
            bits.field(*runs[len(literals)])
            bits.out += literals
            bits.field(*lengths[min(length, 255)])
            if length >= 255:
                bits.field(length - 255 >> 8, 2)
                bits.out.append(length - 255 & 255)
            if length:
                value = distance - 1
                wide = value.bit_length() if value > 1 else value
                bits.field(*distances[wide])
                if value > 1:
                    bits.field(value - (1 << wide - 1), wide - 1)
    bits.bit(0)
    return header(len(data), len(bits.out), 0) + bytes(bits.out)


def header(size, packed, stored):
    return b"RA\0\5" + struct.pack(">II4B", size, packed, 0, stored, 0, 0)


def store(data):
    return header(len(data), len(data), 1) + data


def block_cases(rng):
    """(name, block, unpacked bytes or None)"""
    noise = lambda n: bytes(rng.randrange(256) for _ in range(n))
    words = [noise(rng.randrange(2, 40)) for _ in range(60)]
    text = b"".join(rng.choice(words) for _ in range(2400))[:BLOCK]
    far = noise(9000)
    cases = [("one byte", pack(b"x"), b"x"), ("zeros", pack(bytes(BLOCK)), bytes(BLOCK)), ("words", pack(text), text),
             ("words in small groups", pack(text, 7), text), ("noise", pack(far), far), ("stored", store(far), far)]
    for gap in (0, 1, 2, 3, 100, 8000, 23000):
        data = far + bytes(i * 7 % 251 for i in range(gap)) + far[:700]
        cases.append((f"copy over {len(far) + gap}", pack(data), data))
    for length in (3, 254, 255, 256, 510, 511, 767, 1277, 1278, 1279, 4000):
        data = b"ab" * (length // 2 + 1)
        cases.append((f"run of {length}", pack(data), data))
    good = pack(text)
    cases += [("cut", good[:-1], None), ("only a header", good[:16], None), ("half a header", good[:9], None), ("another mark", b"RB" + good[2:], None),
              ("another version", good[:3] + b"\6" + good[4:], None), ("too large", header(BLOCK + 1, 9, 0) + good[16:], None),
              ("one byte more promised", header(len(text) + 1, 9, 0) + good[16:], None), ("one byte less promised", header(len(text) - 1, 9, 0) + good[16:], None),
              ("a stored block cut", store(far)[:-1], None), ("nothing", header(0, 0, 0) + b"\0", None)]
    for i in range(300):                                      # damaged: any answer but a wrong access
        broken = bytearray(good)
        for _ in range(rng.randrange(1, 4)):
            broken[rng.randrange(16, len(broken))] = rng.randrange(256)
        cases.append((f"damaged {i}", bytes(broken), "any"))
    return cases
