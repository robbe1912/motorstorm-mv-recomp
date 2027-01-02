"""Check the scan of the disc for shaders (MS_DISC_SHADERS, src/motorstorm/disc_shaders.cpp)

1. The unpacker of the game's blocks (evo_pack.h) against a packer that is written here: random and repeated data, long
   copies, all distances, several groups, stored blocks, and damaged or cut blocks.
2. The scan of an authored packed file: programs of both kinds inside a block, over the edge of two blocks and of two
   runs, more than once, beside marks that start no program. Then a second start from the list of the first, and lists
   that are torn, old or of another disc.
Each mutant changes one place of the sources, and the check must fail with it. No game runs and no game file is read.

Run: python scripts/check_disc_shaders.py
"""

import heapq
import os
from pathlib import Path
import random
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "src/motorstorm"
FIXTURE = ROOT / "scripts/fixtures/disc_shaders.cpp"
FILES = ("disc_shaders.cpp", "disc_shaders.h", "evo_pack.h", "shader_blob.h")
BLOCK = 0x8000
MUTANTS = (
    ("evo_pack.h", "const unsigned symbol = in.field(3) + 1,", "const unsigned symbol = 8,"),
    ("evo_pack.h", "length = in.field(3) + 1;", "length = in.field(3) + 2;"),
    ("evo_pack.h", "if (last) code >>= last - bits;", ""),
    ("evo_pack.h", "value = value << 1 | bit()", "value = (value | bit()) << 1"),
    ("evo_pack.h", "bits_ >>= 1;", "bits_ = bits_ << 1 | bits_ >> 7;"),
    ("evo_pack.h", "length += 255; }", "length += 256; }"),
    ("evo_pack.h", "length = in.field(2) << 8;", "length = in.field(2);"),
    ("evo_pack.h", "if (block[13]) {", "if (block[12]) {"),
    ("evo_pack.h", "(1u << (bits - 1) | in.field(bits - 1))", "in.field(bits)"),
    ("evo_pack.h", ": bits) + std::size_t(1);", ": bits);"),
    ("evo_pack.h", "if (!length) continue;", ""),
    ("evo_pack.h", "if (!lengths.read(in) || !literals.read(in) || !distances.read(in)) return 0;", "if (!literals.read(in) || !lengths.read(in) || !distances.read(in)) return 0;"),
    ("evo_pack.h", "if (back > done || length > want - done) return 0;", "if (back > done) return 0;"),
    ("evo_pack.h", "if (!from || run > want - done) return 0;", "if (!from) return 0;"),
    ("evo_pack.h", "if (!want || want > room) return 0;", "if (!want) return 0;"),
    ("evo_pack.h", "return done == want && !in.bad() ? done : 0;", "return done;"),
    ("shader_blob.h", "if (end - p >= 4 && be32(p) == kMagic) return p;", "if (end - p >= 4 && be32(p) == kMagic + 1) return p;"),
    ("shader_blob.h", "        ++p;\n", "        p += 2;\n"),
    ("shader_blob.h", "return end <= left - gpu ?", "return end ?"),
    ("shader_blob.h", "if (!bytes || be16(p + gpu + 18) + bytes != end) return 0;", "if (!bytes) return 0;"),
    ("shader_blob.h", "bytes < 16 || bytes % 16 || ", "bytes < 16 || "),
    ("disc_shaders.cpp", "count = std::min(own + 1, pack_.blocks() - first);", "count = own;"),
    ("disc_shaders.cpp", "find(out, std::size_t(own) * kBlock,", "find(out, std::size_t(own - 1) * kBlock,"),
    ("disc_shaders.cpp", "                    continue;\n", ""),
    ("disc_shaders.cpp", "std::min(places_[entry->second].at, at);", "std::max(places_[entry->second].at, at);"),
    ("disc_shaders.cpp", "std::sort(places_.begin(), places_.end(), [](const Place& a, const Place& b) { return a.at < b.at; });", ""),
    ("disc_shaders.cpp", "    void work() {\n        rsx_shader_prepare_ahead(1);", "    void work() {"),
    ("disc_shaders.cpp", "    rsx_shader_prepare_ahead(1);\n    std::vector<Place> places = read_list", "    std::vector<Place> places = read_list"),
    ("disc_shaders.cpp", "identity != pack.identity() || ", ""),
    ("disc_shaders.cpp", "return places.size() == count && std::getline(file, line) && line == \"end\" ? places : std::vector<Place>();", "return places;"),
    ("disc_shaders.cpp", "|| at >= end || size > end - at", ""),
    ("disc_shaders.cpp", "if (shader_blob::size(p, place.size) != place.size) return false;", ""),
    ("disc_shaders.cpp", "|| to >= first + count", ""),
    ("disc_shaders.cpp", "if (!known) {", "if (true) {"),
    ("disc_shaders.cpp", "if (!places.empty() && scan.whole()) write_list(list, pack, places);", ""),
    ("disc_shaders.cpp", "!places.empty() && scan.whole()", "!places.empty()"),
    ("disc_shaders.cpp", "        if (damaged) damaged_ = true;\n", ""),
    ("disc_shaders.cpp", "if (!mode || std::strcmp(mode, \"1\")) return;", ""),
    ("disc_shaders.cpp", "!= at_.back() || error", "== 0 || error"),
    ("disc_shaders.cpp", "                std::memset(block, 0, kBlock);\n", ""),
    ("disc_shaders.cpp", "if (!std::filesystem::exists(disc / \"cache_ps3.cnk\", error) && std::filesystem::exists(flat / \"cache_ps3.cnk\", error)) return flat;", ""),
    ("disc_shaders.cpp", "SEEK_SET)) return false;\n#else", "SEEK_CUR)) return false;\n#else") if os.name == "nt" else
    ("disc_shaders.cpp", "SEEK_SET)) return false;\n#endif", "SEEK_CUR)) return false;\n#endif"),
)


def fnv(data):
    h = 14695981039346656037
    for byte in data:
        h = (h ^ byte) * 1099511628211 & 0xFFFFFFFFFFFFFFFF
    return h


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
    text = b"".join(rng.choice(words) for _ in range(2400))[:30000]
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
              ("more than 32 KB", pack(noise(BLOCK + 100)), None), ("more than 32 KB stored", store(noise(BLOCK + 100)), None),
              ("literals past the end", header(BLOCK, 9, 0) + pack(noise(BLOCK + 100))[16:], None),
              ("a copy past the end", header(BLOCK, 9, 0) + pack(bytes(BLOCK + 100))[16:], None),
              ("a stored block cut", store(far)[:-1], None), ("nothing", header(0, 0, 0) + b"\0", None)]
    for i in range(300):                                      # damaged: any answer but a wrong access
        broken = bytearray(good)
        for _ in range(rng.randrange(1, 4)):
            broken[rng.randrange(16, len(broken))] = rng.randrange(256)
        cases.append((f"damaged {i}", bytes(broken), "any"))
    return cases


def vertex(rng, count, slot=0):
    code = bytes(rng.randrange(256) for _ in range(16 * count))
    head = struct.pack(">IIIHHHHHH", 0x53484F08, 0, 1, 1, 0, 0x18, 0x18, 0x18, 0x24)
    return head + bytes(12) + struct.pack(">HHIIIHH", count, slot, 1, 1, 1, 0x20 + 16 * count, 0x20) + bytes(12) + code


def fragment(rng, count):
    code = bytes(rng.randrange(256) for _ in range(16 * count))
    head = struct.pack(">IIIHHHHHH", 0x53484F08, 1, 1, 0, 1, 0x18, 0x18, 0x18, 0x20)
    return head + struct.pack(">IHH", 0x1234, 0, 3) + struct.pack(">IIIII", 16 * count, 1, 0x400, 0, 0x20) + bytes(12) + code


def disc(rng):
    """The unpacked bytes of 200 blocks, and the programs in them."""
    data = bytearray(b"some other file of the disc, " * (200 * BLOCK // 29 + 1))[:200 * BLOCK]
    programs = []

    def put(at, program, new=True):
        data[at:at + len(program)] = program
        if new:
            programs.append(program)
    put(0, vertex(rng, 5))
    put(1001, fragment(rng, 3))                               # any alignment
    put(3 * BLOCK - 40, vertex(rng, 30, 40))                  # over the edge of two blocks
    put(64 * BLOCK - 100, fragment(rng, 200))                 # over the edge of two runs
    put(128 * BLOCK, vertex(rng, 11))                         # the first bytes of a run
    put(128 * BLOCK + 5000, programs[1], new=False)           # again
    put(20 * BLOCK + 7, programs[0], new=False)
    put(150 * BLOCK + 10, b"S" + fragment(rng, 8))            # the mark behind its own first letter
    programs[-1] = programs[-1][1:]
    put(151 * BLOCK, vertex(rng, 12) + fragment(rng, 2))      # one behind the other
    both = programs.pop()
    programs += [both[:-len(fragment(rng, 2))], both[-len(fragment(rng, 2)):]]
    odd = bytearray(vertex(rng, 5))
    odd[0x24 + 16:0x24 + 18] = struct.pack(">H", 0x20)        # the two lengths differ
    put(160 * BLOCK, bytes(odd), new=False)
    odd = bytearray(fragment(rng, 5))
    odd[0x20:0x24] = struct.pack(">I", 72)                    # no whole number of instructions
    put(161 * BLOCK, bytes(odd), new=False)
    odd = bytearray(fragment(rng, 5))
    odd[4:8] = struct.pack(">I", 2)                           # no such kind
    put(162 * BLOCK, bytes(odd), new=False)
    put(163 * BLOCK, b"SHO\x08", new=False)
    put(200 * BLOCK - 60, fragment(rng, 9)[:60], new=False)   # cut by the end of the disc
    return bytes(data[:200 * BLOCK]), programs


def write_disc(folder, data, damage=(), late=()):
    """`damage`: blocks that break at their start. `late`: blocks that break at their last byte."""
    usrdir = folder / "PS3_GAME/USRDIR"
    usrdir.mkdir(parents=True)
    blocks = []
    known = {}
    for i in range(0, len(data), BLOCK):
        raw = data[i:i + BLOCK]
        if raw not in known:
            known[raw] = store(raw) if i // BLOCK % 5 == 4 else pack(raw)
        block = known[raw]
        if i // BLOCK in damage:
            block = block[:20] + b"\xff" * (len(block) - 20)
        if i // BLOCK in late:
            block = block[:4] + struct.pack(">I", BLOCK - 1) + block[8:]
        blocks.append(block)
    (usrdir / "cache_ps3.dat").write_bytes(b"".join(blocks))
    (usrdir / "cache_ps3.cnk").write_bytes(struct.pack(f">{len(blocks) + 1}I", len(blocks), *map(len, blocks)))
    return usrdir


def compiler():
    name = os.environ.get("MV_CLANG") or os.environ.get("CXX") or shutil.which("clang-cl" if os.name == "nt" else "c++")
    if not name:
        raise SystemExit("no C++ compiler: set MV_CLANG or CXX")
    return name, Path(name).name.lower() in {"cl", "cl.exe", "clang-cl", "clang-cl.exe"}


def build(folder, texts, strict=True):
    name, windows = compiler()
    folder.mkdir()
    for file, text in texts.items():
        (folder / file).write_text(text, encoding="utf-8", newline="\n")
    shutil.copyfile(FIXTURE, folder / "fixture.cpp")
    target = folder / "fixture.exe"
    files = [str(folder / "fixture.cpp"), str(folder / "disc_shaders.cpp")]
    if windows:
        command = [name, "/nologo", "/std:c++17", "/O2", "/EHsc", *(["/W4", "/WX"] if strict else ["/w"]), "/D_CRT_SECURE_NO_WARNINGS",
                   "/D_SILENCE_ALL_CXX17_DEPRECATION_WARNINGS", f"/I{folder}", *files, f"/Fo{folder}{os.sep}", f"/Fe:{target}"]
    else:
        command = [name, "-std=c++17", "-O2", *(["-Wall", "-Wextra", "-Werror"] if strict else ["-w"]), f"-I{folder}", *files, "-pthread", "-o", str(target)]
    built = subprocess.run(command, cwd=folder, capture_output=True, text=True)
    if built.returncode:
        raise SystemExit(f"build failed\n{built.stdout}{built.stderr}")
    return target


class Test:
    def __init__(self, folder):
        rng = random.Random(28)
        self.folder = folder
        self.blocks = block_cases(rng)
        self.blocks_file = folder / "blocks.bin"
        self.blocks_file.write_bytes(b"".join(struct.pack(">I", len(block)) + block for _, block, _ in self.blocks))
        data, self.programs = disc(rng)
        self.disc = folder / "disc"
        self.usrdir = write_disc(self.disc, data)
        self.flat = folder / "flat"
        shutil.copytree(self.usrdir, self.flat / "USRDIR")
        self.places = {program: data.index(program) for program in self.programs}
        self.damaged = folder / "damaged"
        write_disc(self.damaged, data, damage=(2, 150), late=(128,))
        self.empty = folder / "empty"
        write_disc(self.empty, bytes(3 * BLOCK))
        self.small = folder / "small"                         # another disc: fewer blocks
        write_disc(self.small, data[:3 * BLOCK])
        self.runs = 0

    def start(self, target, disc, cache, mode="1", wait="wait"):
        """The programs in the order of the calls, whether all of them had no hurry, and the log."""
        self.runs += 1
        log = self.folder / f"log{self.runs}.txt"
        environment = {key: text for key, text in os.environ.items() if key != "MS_DISC_SHADERS"}
        if mode is not None:
            environment["MS_DISC_SHADERS"] = mode
        with open(log, "w") as stream:
            run = subprocess.run([str(target), str(disc), str(cache), wait], env=dict(environment, DISC_SHADERS_LOG=str(log)), stdout=subprocess.PIPE, stderr=stream,
                                 text=True, timeout=120)
        lines = [line.split() for line in run.stdout.splitlines()]
        self.reads = next((int(line[1]) for line in lines if line[0] == "reads"), None)
        lines = [line for line in lines if line[0] == "program"]
        return [(line[1], int(line[2])) for line in lines], run.returncode == 0 and all(line[3] == "1" for line in lines), log.read_text()

    def failure(self, target, folder):
        """The first thing that is wrong, or None."""
        run = subprocess.run([str(target), "unpack", str(self.blocks_file)], capture_output=True, text=True, timeout=120)
        lines = run.stdout.splitlines()
        if run.returncode or len(lines) != len(self.blocks):
            return f"unpack: exit {run.returncode}, {len(lines)} lines"
        for (name, _, wanted), line in zip(self.blocks, lines):
            if wanted != "any" and line != ("bad" if wanted is None else f"{len(wanted)} {fnv(wanted):016x}"):
                return f"block {name!r}: {line}"
        wanted = sorted((f"{fnv(program):016x}", len(program)) for program in self.programs)
        in_order = [(f"{fnv(program):016x}", len(program)) for program in sorted(self.programs, key=self.places.get)]
        cache = folder / "cache"
        found, calm, log = self.start(target, self.disc, cache, wait="hold")
        if sorted(found) != wanted or not calm or "from all blocks" not in log:
            return f"first start: {len(found)} programs, wanted {len(wanted)}; {calm} {log}"
        if self.reads is None or self.reads > 24:             # 4 runs of 64 blocks, the table, the list, and what a new thread loads
            return f"first start: {self.reads} reads of files"
        listed = cache / "disc-shaders.txt"
        text = listed.read_text()
        for name, change in (("second start", None), ("a torn list", lambda t: t[:-4]), ("a list cut in a line", lambda t: t[:len(t) // 2]),
                             ("an old version", lambda t: t.replace("shaders 1", "shaders 0")), ("another disc", lambda t: t.replace(t.split()[2], "0123456789abcdef")),
                             ("a place without a program", lambda t: t.replace(t.splitlines()[3], "20 40")),
                             ("a place behind the disc", lambda t: t.replace(t.splitlines()[-2], f"{200 * BLOCK:x} 40"))):
            if change:
                broken = change(text)
                assert broken != text, name
                listed.write_text(broken)
            found, calm, log = self.start(target, self.disc, cache)
            if not calm or ("from the list" in log) != (change is None) or (found != in_order if change is None else set(found) != set(wanted)):
                return f"{name}: {len(found)} programs; {calm} {log}"
            if listed.read_text() != text or list(cache.iterdir()) != [listed]:
                return f"{name}: the list changed"
        found, calm, log = self.start(target, self.disc / "PS3_GAME", folder / "cache5")   # the launcher config: the root is PS3_GAME
        if sorted(found) != wanted or not calm or "from all blocks" not in log:
            return f"PS3_GAME as the root: {len(found)} programs; {calm} {log}"
        found, calm, log = self.start(target, self.flat, folder / "cache6")   # a tree without PS3_GAME
        if sorted(found) != wanted or not calm:
            return f"a tree without PS3_GAME: {len(found)} programs; {calm} {log}"
        found, calm, log = self.start(target, self.damaged, folder / "cache2")
        lost = {f"{fnv(program):016x}" for program in self.programs if self.places[program] // BLOCK in (2, 128, 150)}
        if len(lost) != 3 or {h for h, _ in found} != {h for h, _ in wanted} - lost:
            return f"damaged blocks: {len(found)} programs; {log}"
        if (folder / "cache2").exists():
            return "damaged blocks: the places are a list for later starts"
        found, calm, log = self.start(target, self.empty, folder / "cache3")
        if found or "0 programs" not in log or (folder / "cache3").exists():
            return f"no program: {len(found)}; {log}"
        for mode in (None, "0", "2"):
            if self.start(target, self.disc, cache, mode, "short")[::2] != ([], ""):
                return f"MS_DISC_SHADERS={mode} does something"
        for disc_folder, cache_folder in (("-", cache), (self.disc, "-")):
            found, calm, log = self.start(target, disc_folder, cache_folder)
            if found or "off" not in log:
                return f"without a folder: {log}"
        for name, file, change in (("a table that is too short", "cache_ps3.cnk", lambda b: b[:-4]), ("a data file that is too short", "cache_ps3.dat", lambda b: b[:-1]),
                                   ("no table", "cache_ps3.cnk", lambda b: b"")):
            other = folder / f"other-{file}-{len(name)}"
            shutil.copytree(self.small, other)
            path = other / "PS3_GAME/USRDIR" / file
            path.write_bytes(change(path.read_bytes()))
            found, calm, log = self.start(target, other, folder / "cache4")
            if found or "no packed file" not in log:
                return f"{name}: {len(found)} programs; {log}"
        return None


def check_launcher():
    """--disc-shaders 1 needs a program with the hook that starts the scan."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import native_game_binding as binding
    import run
    if (ROOT / "scripts/run.py").read_text(encoding="utf-8").count("    require_disc_shaders(args.disc_shaders,admitted['build_identity'])\n") != 1:
        raise SystemExit("scripts/run.py does not look at the program")
    entry = {"symbol": binding.PROGRAM_READ.symbol, "reference_body_sha256": binding.PROGRAM_READ.body_sha256}
    complete = {"native_world_binding": {"bindings": [{"symbol": "other"}, entry]}}
    lacking = [{}, {"native_world_binding": None}, {"native_world_binding": {"bindings": None}}, {"native_world_binding": {"bindings": [{"symbol": "other"}]}},
               {"native_world_binding": {"bindings": [{**entry, "reference_body_sha256": "0"}]}}]
    for option, identity, good in (("1", complete, True), *(("0", identity, True) for identity in lacking), *(("1", identity, False) for identity in lacking)):
        try:
            run.require_disc_shaders(option, identity)
            accepted = True
        except SystemExit as stop:
            accepted = False
            if "no process launched" not in str(stop):
                raise SystemExit(f"the launcher gives another reason: {stop}")
        if accepted != good:
            raise SystemExit(f"the launcher is wrong with --disc-shaders {option}, {identity}")


def main():
    check_launcher()
    texts = {file: (SOURCES / file).read_text(encoding="utf-8") for file in FILES}
    if (SOURCES / "native_world.cmake").read_text(encoding="utf-8").count("/disc_shaders.cpp") != 1:
        raise SystemExit("the module is not in the build")
    with tempfile.TemporaryDirectory(prefix="disc-shaders-") as folder:
        folder = Path(folder)
        test = Test(folder)
        wrong = test.failure(build(folder / "good", texts), folder / "good")
        if wrong:
            raise SystemExit(wrong)
        print(f"{len(test.blocks)} blocks, {len(test.programs)} programs: passed")
        for number, (file, old, new) in enumerate(MUTANTS):
            if old.startswith("std::sort(places_") and (os.cpu_count() or 1) < 4:   # one thread finds them in order
                print(f"mutant {number} needs two threads: skipped")
                continue
            if texts[file].count(old) != 1:
                raise SystemExit(f"mutant {number}: {old!r} occurs {texts[file].count(old)} times in {file}")
            place = folder / f"m{number}"
            target = build(place, {**texts, file: texts[file].replace(old, new)}, strict=False)
            try:
                wrong = test.failure(target, place)
            except (subprocess.TimeoutExpired, OSError, IndexError) as error:
                wrong = repr(error)
            if not wrong:
                raise SystemExit(f"mutant {number} passed: {old!r} -> {new!r}")
    print(f"PASS disc shaders: {len(MUTANTS)} mutants fail")
    return 0


if __name__ == "__main__":
    sys.exit(main())
