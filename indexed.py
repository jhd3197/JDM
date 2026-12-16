"""Just Decode Moves, indexed variant. Byte offsets index two independent sets
of pages, in source-game order for PGN headers and opening order for moves.
"""

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import io
import json
from pathlib import Path
import struct
import subprocess

import jdm
from jdm import require, section, split_section, U32, transpose, untranspose

MAGIC = b"JDI3"
WEIGHTS = 6144
PAGE = 1024
RECORDS = 2048
BLOCKS = (1, 4, 8, 16, 32, 64, 128)
DEFAULT = 16
ROW = struct.Struct("<HH")
ENTRY = struct.Struct("<I16s")


def fingerprint(data):
    return hashlib.sha256(data).digest()[:16]


def split_rows(data, count):
    starts = [0]
    for _ in range(count):
        start = starts[-1]
        require(start + 4 <= len(data))
        prefix, suffix = ROW.unpack_from(data, start)
        end = start + 4 + (suffix if prefix == 65535 else 0)
        require(end <= len(data))
        starts.append(end)
    require(starts[-1] == len(data))
    return starts


def source_records(data):
    # A preamble (including a UTF-8 BOM) belongs to the first record.
    # Tagless inputs are opaque and occupy one record per nonempty file.
    chunks = jdm.records(data.removeprefix(b"\xef\xbb\xbf"))
    if len(chunks) > 1 and not chunks[0].startswith(b"[Event "):
        chunks[:2] = [chunks[0] + chunks[1]]
    if data.startswith(b"\xef\xbb\xbf"):
        if not chunks:
            return [data]
        chunks[0] = b"\xef\xbb\xbf" + chunks[0]
    return chunks


def collect(files):
    jdm.validate_names(files)
    require(sum(map(len, files.values())) <= jdm.LIMIT, "input too large")
    manifest = []
    chunks = []
    for name, data in files.items():
        records = source_records(data)
        manifest.append(
            [name, len(records), len(data), hashlib.sha256(data).hexdigest()]
        )
        chunks.extend(records)
    require(len(chunks) <= 1_000_000, "too many PGN records")
    catalogs = []
    lines = []
    for i in range(0, len(chunks), RECORDS):
        catalog, san, _ = jdm.encode_records(chunks[i : i + RECORDS])
        catalogs.append((catalog, len(san)))
        lines.extend(san)
    unique = sorted(set(lines))
    ids = {s: i.to_bytes(3, "little") for i, s in enumerate(unique)}
    offset = 0
    headers = []
    for catalog, n in catalogs:
        order = b"".join(ids[s] for s in lines[offset : offset + n])
        headers.append(jdm.xz(section(transpose(order, 3)) + catalog))
        offset += n
    return manifest, headers, unique


def encode_moves(unique, block):
    if not unique:
        return b"", []
    raw = jdm.native("pack", b"".join(s + b"\n" for s in unique), block)
    meta, stream = split_section(memoryview(raw))
    require(U32.unpack_from(meta)[0] == len(unique))
    weights = bytes(meta[-WEIGHTS:])
    rows = meta[4:-WEIGHTS]
    starts = split_rows(rows, len(unique))
    pages = []
    for low in range(0, len(unique), PAGE):
        stop = min(len(unique), low + PAGE)
        side = bytes(rows[starts[low] : starts[stop]])
        # Mini-blocks restart inside the page. Merge their lengths into the
        # same compressed side section as the prefix and suffix lengths.
        lengths = bytearray()
        payload = bytearray()
        for _ in range(low, stop, block):
            buf, stream = split_section(stream)
            lengths.extend(U32.pack(len(buf)))
            payload.extend(buf)
        control = transpose(lengths, 4) + transpose(side, 4)
        pages.append(section(jdm.xz(control)) + payload)
    require(not stream)
    return weights, pages


def assemble(manifest, headers, unique, block=DEFAULT):
    require(block in BLOCKS, "unsupported block size")
    weights, moves = encode_moves(unique, block)
    pages = headers + moves
    desc = json.dumps([block, len(unique), manifest], separators=(",", ":")).encode()
    directory = b"".join(ENTRY.pack(len(p), fingerprint(p)) for p in pages)
    index = jdm.xz(section(desc) + section(weights) + directory)
    archive = MAGIC + hashlib.sha256(index).digest() + section(index) + b"".join(pages)
    require(len(archive) <= jdm.SECTION_LIMIT, "indexed archive too large")
    print(
        f"JDI3, {block} lines/block | index {40 + len(index):,} B | headers {sum(map(len, headers)):,} B | moves {sum(map(len, moves)):,} B"
    )
    return archive


def pack(files, block=DEFAULT):
    return assemble(*collect(files), block)


class StandardHeaders:
    """Select ten tag values without materializing every header in the page."""

    def __init__(self, styles, indices, rest):
        self.styles = styles
        self.ids = indices
        self.columns, remaining = jdm.column_views(rest, len(styles))
        require(not remaining)
        self.eco_rows = [0] * len(styles)
        for rank, i in enumerate(sorted(range(len(indices)), key=indices.__getitem__)):
            self.eco_rows[i] = rank

    def __getitem__(self, i):
        style = self.styles[i]
        tags = []
        for col, (vocab, block, width) in enumerate(self.columns):
            row = self.eco_rows[i] if col == 9 else i
            at = width * row
            code = (
                block[at]
                if width == 1
                else int.from_bytes(block[at : at + width], "little")
            )
            tags.append(vocab[code])
        return style, tags[: 9 + (style >> 2)], self.ids[i]


def header_rows(data, expected, distinct):
    order, data = split_section(memoryview(jdm.unxz(data)))
    styles, rest = split_section(data)
    require(len(styles) == expected and len(order) % 3 == 0)
    n = len(order) // 3
    indices = [
        x + (y << 8) + (z << 16)
        for x, y, z in zip(order[:n], order[n : 2 * n], order[2 * n :])
    ]
    require(max(indices, default=-1) < distinct)
    if max(styles, default=0) < 8:
        require(n == expected)
        return StandardHeaders(styles, indices, rest)
    require(n == sum(s != 255 for s in styles))
    # Lexicographic ranks preserve the ordering used when compressing ECO.
    keys = [i for i, s in zip(indices, (s for s in styles if s != 255)) if s < 254]
    columns, rest = jdm.decode_columns(rest, keys)
    tags = zip(*columns)
    it = iter(indices)
    rows = []
    for style in styles:
        rank = next(it) if style != 255 else None
        if style >= 254:
            value, rest = split_section(rest)
            value = bytes(value)
        else:
            require(style < 8)
            value = next(tags)[: 9 + (style >> 2)]
        rows.append((style, value, rank))
    require(not rest)
    return rows


def render(row, san):
    style, value, _ = row
    if style == 255:
        return value
    if style == 254:
        return jdm.fill_template(value, san)
    return jdm.pgn_record(value, san, style & 3)


@dataclass
class MovePage:
    rows: bytes
    offsets: list
    streams: list

    @classmethod
    def read(cls, data, count, block):
        info, payload = split_section(data)
        control = jdm.unxz(info)
        n = 4 * ((count + block - 1) // block)
        require(len(control) >= n)
        lengths = untranspose(control[:n], 4)
        rows = untranspose(control[n:], 4)
        starts = split_rows(rows, count)
        streams = []
        at = 0
        for (size,) in struct.iter_unpack("<I", lengths):
            streams.append(payload[at : at + size])
            at += size
        require(at == len(payload))
        return cls(rows, starts, streams)

    def request(self, slot, block, weights):
        start = (slot // block) * block
        part = self.rows[self.offsets[start] : self.offsets[slot + 1]]
        meta = U32.pack(slot + 1 - start) + part + weights
        return section(meta) + section(self.streams[slot // block])


def read_exact(f, n):
    data = f.read(n)
    require(len(data) == n, "short read")
    return data


class Archive:
    """Single-reader context manager. Use one instance per concurrent client."""

    def __init__(self, source, cache=4):
        self.fp = (
            io.BytesIO(source) if isinstance(source, bytes) else Path(source).open("rb")
        )
        self.worker = None
        self.cache = OrderedDict()
        self.capacity = cache
        self.bytes_read = 0
        self.read_pages = 0
        try:
            self._load_index()
        except BaseException:
            self.close()
            raise

    def _load_index(self):
        length = self.fp.seek(0, 2)
        require(40 <= length <= jdm.SECTION_LIMIT)
        self.fp.seek(0)
        head = read_exact(self.fp, 40)
        require(head[:4] == MAGIC, "requires an indexed JDI3 archive")
        n = U32.unpack_from(head, 36)[0]
        require(n <= length - 40)
        index = read_exact(self.fp, n)
        self.bytes_read = 40 + n
        require(hashlib.sha256(index).digest() == head[4:36], "damaged index")
        desc, rest = split_section(jdm.unxz(index))
        self.weights, table = split_section(rest)
        self.block, self.distinct, self.files = json.loads(desc)
        require(self.block in BLOCKS and 0 <= self.distinct <= 1_000_000)
        require(len(self.weights) == (WEIGHTS if self.distinct else 0))
        jdm.validate_names([row[0] for row in self.files])
        self.offsets = {}
        self.total = 0
        size = 0
        for name, count, length_bytes, digest in self.files:
            require(
                type(count) is int
                and count >= 0
                and 0 <= length_bytes <= jdm.LIMIT - size
            )
            self.offsets[name] = (self.total, count)
            self.total += count
            size += length_bytes
        require(self.distinct <= self.total <= 1_000_000)
        self.first_move = (self.total + RECORDS - 1) // RECORDS
        self.pages = []
        offset = self.bytes_read
        require(
            len(table)
            == ENTRY.size * (self.first_move + (self.distinct + PAGE - 1) // PAGE)
        )
        for size, stamp in ENTRY.iter_unpack(table):
            self.pages.append((offset, size, stamp))
            offset += size
        require(offset == length, "truncated archive or trailing data")

    def _page(self, i):
        if i in self.cache:
            self.cache.move_to_end(i)
            return self.cache[i]
        at, n, stamp = self.pages[i]
        self.fp.seek(at)
        data = read_exact(self.fp, n)
        self.bytes_read += n
        self.read_pages += 1
        require(fingerprint(data) == stamp, f"damaged archive page {i}")
        if i < self.first_move:
            value = header_rows(
                data, min(RECORDS, self.total - i * RECORDS), self.distinct
            )
        else:
            count = min(PAGE, self.distinct - (i - self.first_move) * PAGE)
            value = MovePage.read(data, count, self.block)
        if self.capacity > 0:
            self.cache[i] = value
            if len(self.cache) > self.capacity:
                self.cache.popitem(last=False)
        return value

    def _decode(self, request):
        if self.worker is None:
            self.worker = subprocess.Popen(
                [str(jdm.EXE), "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
            )
        p = self.worker
        p.stdin.write(section(request))
        p.stdin.flush()
        size = U32.unpack(read_exact(p.stdout, 4))[0]
        require(size <= 65535)
        return read_exact(p.stdout, size)

    def get(self, name, number):
        """Get one original record, numbered from one within its PGN."""
        require(name in self.offsets, "unknown PGN")
        base, count = self.offsets[name]
        require(
            type(number) is int and 1 <= number <= count, "game number out of range"
        )
        group, slot = divmod(base + number - 1, RECORDS)
        row = self._page(group)[slot]
        if row[2] is None:
            return render(row, None)
        page, slot = divmod(row[2], PAGE)
        chunk = self._page(self.first_move + page)
        return render(row, self._decode(chunk.request(slot, self.block, self.weights)))

    def unpack(self):
        """Bulk decode through the parallel Rust path, validating every file."""
        lines = []
        if self.distinct:
            meta = bytearray(U32.pack(self.distinct))
            data = bytearray()
            for i in range(self.first_move, len(self.pages)):
                page = self._page(i)
                meta.extend(page.rows)
                for stream in page.streams:
                    data.extend(section(stream))
            meta.extend(self.weights)
            decoded = jdm.native("unpack", section(meta) + data, self.block)
            lines = decoded.splitlines()
            require(len(lines) == self.distinct)
        rows = (r for i in range(self.first_move) for r in self._page(i))
        result = {}
        for name, count, n, digest in self.files:
            out = bytearray()
            for _ in range(count):
                row = next(rows)
                out.extend(render(row, lines[row[2]] if row[2] is not None else None))
                require(len(out) <= n)
            require(
                len(out) == n and hashlib.sha256(out).hexdigest() == digest,
                "restored PGN differs",
            )
            result[name] = bytes(out)
        return result

    def close(self):
        self.fp.close()
        if self.worker is not None:
            p = self.worker
            self.worker = None
            try:
                p.stdin.write(U32.pack(0))
                p.stdin.close()
                p.wait(timeout=5)
            except (BrokenPipeError, subprocess.TimeoutExpired):
                p.kill()
                p.wait()
            finally:
                p.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
