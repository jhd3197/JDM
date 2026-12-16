"""JDM (Just Decode Moves). Lossless chess archives and indexed game retrieval."""

from __future__ import annotations
import argparse
from itertools import chain
import hashlib
import json
import lzma
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import time

EXE = (
    Path(__file__).resolve().parent
    / "target"
    / "release"
    / ("jdm.exe" if os.name == "nt" else "jdm")
)
TAGS = [
    b"Event",
    b"Site",
    b"Date",
    b"Round",
    b"White",
    b"Black",
    b"Result",
    b"WhiteElo",
    b"BlackElo",
    b"ECO",
]
MARKER = re.compile(rb"(?m)(?=^\[Event )")
NUMBER = re.compile(rb"(?<!\S)\d+\.")
U32 = struct.Struct("<I")
LIMIT = 512 * 1024**2
SECTION_LIMIT = LIMIT + 64 * 1024**2
GROUPS = [(0,), (1,), (2,), (3,), (4, 5), (6,), (7, 8), (9,)]


def require(condition, message="invalid JDM archive"):
    if not condition:
        raise ValueError(message)


def native(mode, data, *args):
    if not EXE.is_file():
        raise RuntimeError(
            "Run cargo build --release --locked in the project folder first."
        )
    return subprocess.run(
        [str(EXE), mode, *map(str, args)],
        input=data,
        stdout=subprocess.PIPE,
        check=True,
    ).stdout


def section(data):
    return U32.pack(len(data)) + data


def split_section(data):
    require(len(data) >= 4)
    n = U32.unpack_from(data)[0]
    require(4 + n <= len(data))
    return data[4 : 4 + n], data[4 + n :]


def envelope(magic, data):
    return magic + hashlib.sha256(data).digest() + data


def open_envelope(magic, data):
    require(
        data.startswith(magic) and hashlib.sha256(data[36:]).digest() == data[4:36],
        "wrong version or damaged archive",
    )
    return data[36:]


def xz(data):
    return lzma.compress(data, preset=6)


def unxz(data):
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=128 * 1024**2)
    out = decoder.decompress(data, max_length=SECTION_LIMIT)
    require(decoder.eof and not decoder.unused_data, "unexpected XZ stream length")
    return out


def pgn_record(tags, san, style):
    nl = b"\r\n" if style & 1 else b"\n"
    header = nl.join(b"[" + tag + b' "' + val + b'"]' for tag, val in zip(TAGS, tags))
    moves = san.split()
    lines, line = [], bytearray()
    for i in range(0, len(moves), 2):
        if len(line) >= 72:
            lines.append(bytes(line))
            line.clear()
        if line:
            line.append(32)
        line.extend(str(i // 2 + 1).encode() + b"." + moves[i])
        if i + 1 < len(moves):
            line.extend(b" " + moves[i + 1])
    lines.append(bytes(line))
    return header + nl * 2 + nl.join(lines) + b"  " + tags[6] + nl * (1 + (style >> 1))


def recognize(record):
    # Only use the chess transform when the exact original spelling can be
    # regenerated. Arbitrary PGN, other variants or annotations stay verbatim.
    nl = b"\r\n" if b"\r\n" in record else b"\n"
    head, sep, body = record.partition(nl * 2)
    fields = head.split(nl)
    if not sep or len(fields) not in (9, 10) or b"\x00" in record:
        return None
    tags = [f[len(tag) + 3 : -2] for f, tag in zip(fields, TAGS)]
    end = body.rstrip(b"\r\n")
    if not end.endswith(b"  " + tags[6]):
        return None
    main = end[: -2 - len(tags[6])]
    if (
        not main.isascii()
        or len(main) > 65535
        or any(c in main for c in (b"{", b"(", b";", b"$"))
    ):
        return None
    san = b" ".join(NUMBER.sub(b"", main).split())
    style = int(nl == b"\r\n") + 2 * record.endswith(nl * 2)
    if pgn_record(tags, san, style) != record:
        return None
    return tags, san, style


def validate_names(names):
    for name in names:
        require(
            isinstance(name, str)
            and re.fullmatch(r'[^\\/:*?"<>|\x00-\x1f]+\.pgn', name, re.I)
            and not re.match(
                r"(?i)^(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]) *\.", name
            ),
            "unsafe filename",
        )
    require(len(set(s.casefold() for s in names)) == len(names), "filename collision")


def load_files(folder):
    paths = (
        [folder]
        if folder.is_file()
        else sorted(
            (p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".pgn"),
            key=lambda p: p.name.casefold(),
        )
    )
    require(paths, "no PGNs found")
    validate_names([p.name for p in paths])
    require(
        sum(p.stat().st_size for p in paths) <= LIMIT,
        "experimental input limited to 512 MiB",
    )
    files = {path.name: path.read_bytes() for path in paths}
    require(
        sum(map(len, files.values())) <= LIMIT, "experimental input limited to 512 MiB"
    )
    return files


def records(data):
    return [r for r in MARKER.split(data) if r]


TOKEN = re.compile(rb"\{[^}]*\}|;[^\r\n]*|\$\d+|\d+\.{1,3}|[(){}]|[^\s{};$()]+")


def template(record):
    """Keep the original layout of standard games including clock comments."""
    if b"\0" in record or not record.startswith(b"[Event "):
        return None
    header_end = re.search(rb"\r?\n\r?\n", record)
    if not header_end:
        return None
    head = record[: header_end.end()]
    if b"[FEN " in head or b"[Variant " in head:
        return None
    body = record[len(head) :]
    tokens = []
    depth = 0

    def replace(m):
        nonlocal depth
        s = m[0]
        if s == b"(":
            depth += 1
            return s
        if s == b")":
            if not depth:
                raise ValueError("unmatched variation")
            depth -= 1
            return s
        if s in (b"{", b"}"):
            raise ValueError("unmatched comment")
        if depth or s[:1] in (b"{", b";", b"$") or s[:1].isdigit() or s == b"*":
            return s
        move = s.rstrip(b"!?")
        if not move:
            return s
        tokens.append(move)
        return b"\x00" + s[len(move) :]

    try:
        pattern = head + TOKEN.sub(replace, body)
    except ValueError:
        return None
    if depth:
        return None
    san = b" ".join(tokens)
    if not san or len(san) > 65535 or not san.isascii():
        return None
    return san, pattern


def fill_template(pattern, san):
    chunks = bytes(pattern).split(b"\0")
    tokens = san.split()
    require(len(tokens) + 1 == len(chunks))
    return chunks[0] + b"".join(a + b for a, b in zip(tokens, chunks[1:]))


def encode_columns(columns, mainlines):
    # Putting equal names and ratings from either side in one dictionary
    # lets a player change colors without needing a second copy of the name.
    columns[9] = [
        columns[9][i] for i in sorted(range(len(mainlines)), key=mainlines.__getitem__)
    ]
    out = bytearray()
    for group in GROUPS:
        values = list(chain.from_iterable(columns[k] for k in group))
        vocab = sorted(set(values))
        width = max(1, ((len(vocab) - 1).bit_length() + 7) // 8)
        ids = {s: i.to_bytes(width, "little") for i, s in enumerate(vocab)}
        out.extend(section(b"".join(s + b"\0" for s in vocab)))
        out.extend(section(b"".join(map(ids.__getitem__, values))))
    return out


def column_views(data, n):
    columns = []
    for group in GROUPS:
        words, data = split_section(data)
        indices, data = split_section(data)
        vocab = bytes(words).split(b"\0")
        require(vocab.pop() == b"")
        width = max(1, ((len(vocab) - 1).bit_length() + 7) // 8)
        require(len(indices) == width * n * len(group))
        for k in range(len(group)):
            block = indices[k * n * width : (k + 1) * n * width]
            columns.append((vocab, block, width))
    return columns, data


def decode_columns(data, mainlines):
    n = len(mainlines)
    views, data = column_views(data, n)
    columns = []
    for vocab, block, width in views:
        if width == 1:
            values = [vocab[i] for i in block]
        elif width == 2:
            values = [vocab[i] for (i,) in struct.iter_unpack("<H", block)]
        else:
            values = [
                vocab[int.from_bytes(block[i : i + width], "little")]
                for i in range(0, len(block), width)
            ]
        columns.append(values)
    eco = columns[9].copy()
    for code, i in zip(eco, sorted(range(n), key=mainlines.__getitem__)):
        columns[9][i] = code
    return [iter(c) for c in columns], data


def encode_records(chunks):
    styles, literals, lines = bytearray(), bytearray(), []
    columns = [[] for _ in TAGS]
    mainlines = []
    for chunk in chunks:
        candidate = recognize(chunk)
        if candidate is None:
            generic = template(chunk)
            if generic is None:
                styles.append(255)
                literals.extend(section(chunk))
            else:
                san, pattern = generic
                styles.append(254)
                literals.extend(section(pattern))
                lines.append(san)
            continue
        tags, san, style = candidate
        styles.append(style + 4 * (len(tags) == 10))
        lines.append(san)
        mainlines.append(san)
        if len(tags) == 9:
            tags.append(b"")
        for column, value in zip(columns, tags):
            column.append(value)
    catalog = section(styles) + encode_columns(columns, mainlines) + literals
    return catalog, lines, styles.count(255)


def analyze(files):
    manifest, rows = [], []
    for name, data in files.items():
        chunks = records(data)
        manifest.append(
            [name, len(chunks), len(data), hashlib.sha256(data).hexdigest()]
        )
        rows.extend(chunks)
    info, lines, raw = encode_records(rows)
    return (
        section(json.dumps(manifest, separators=(",", ":")).encode()) + info,
        lines,
        raw,
    )


def transpose(data, n):
    return b"".join(data[i::n] for i in range(n))


def untranspose(data, n):
    out = bytearray(len(data))
    at = 0
    for i in range(n):
        size = len(range(i, len(data), n))
        out[i::n] = data[at : at + size]
        at += size
    return bytes(out)


def pack_moves(lines, *, dense=False):
    unique = sorted(set(lines))
    index = {s: i for i, s in enumerate(unique)}
    order = b"".join(index[s].to_bytes(3, "little") for s in lines)
    aux, stream = split_section(
        native("pack5" if dense else "pack", b"".join(s + b"\n" for s in unique))
    )
    # Lengths, weights and original record order are always included.
    side = xz(section(transpose(order, 3)) + transpose(aux, 4))
    print(
        f"model, lengths and order {len(side):,} B | entropy stream {len(stream):,} B"
    )
    return envelope(b"JDM5" if dense else b"JDM2", section(side) + stream)


def unpack_moves(data):
    dense = data.startswith(b"JDM5")
    side, stream = split_section(open_envelope(b"JDM5" if dense else b"JDM2", data))
    order, aux = split_section(unxz(side))
    order, aux = untranspose(order, 3), untranspose(aux, 4)
    require(len(order) % 3 == 0)
    raw = native("unpack5" if dense else "unpack", section(aux) + stream)
    rows = raw.splitlines()
    require(len(rows) == U32.unpack_from(aux)[0])
    return [
        rows[int.from_bytes(order[i : i + 3], "little")]
        for i in range(0, len(order), 3)
    ]


def passthrough(files):
    names = json.dumps([[k, len(v)] for k, v in files.items()]).encode()
    data = section(names) + b"".join(files.values())
    require(len(data) < SECTION_LIMIT, "too much metadata")
    return envelope(b"JDX2", xz(data))


def pack(files, *, dense=False):
    validate_names(files)
    require(sum(map(len, files.values())) <= LIMIT, "input too large")
    catalog, lines, raw = analyze(files)
    print(f"{len(lines):,} structured records | {raw:,} verbatim chunks")
    if (
        not lines
        or len(catalog) >= SECTION_LIMIT
        or len(lines) > 1_000_000
        or sum(s.count(b" ") + 1 for s in lines) > 50_000_000
    ):
        return passthrough(files), lines, None
    moves = pack_moves(lines, dense=dense)
    info = xz(catalog)
    body = section(info) + moves
    print(f"PGN metadata and raw exceptions {len(info):,} B | moves {len(moves):,} B")
    result = envelope(b"JDP5" if dense else b"JDP2", body)
    # For unrecognized input, or a tiny dataset where the model doesn't pay
    # for itself, also allow an all-literal catalog with no Rust payload.
    if len(result) > sum(map(len, files.values())) // 8:
        plain = passthrough(files)
        if len(plain) < len(result):
            result = plain
    return result, lines, moves


def unpack(data):
    if data.startswith(b"JDI3"):
        from indexed import Archive

        with Archive(data) as archive:
            return archive.unpack()
    files = {}
    if data.startswith(b"JDX2"):
        names, body = split_section(unxz(open_envelope(b"JDX2", data)))
        offset = 0
        for name, size in json.loads(names):
            require(0 <= size <= len(body) - offset and name not in files)
            files[name] = body[offset : offset + size]
            offset += size
        require(offset == len(body) and offset <= LIMIT)
        validate_names(files)
        return files
    dense = data.startswith(b"JDP5")
    info, moves = split_section(open_envelope(b"JDP5" if dense else b"JDP2", data))
    require(moves.startswith(b"JDM5" if dense else b"JDM2"), "move codec mismatch")
    all_lines = unpack_moves(moves)
    lines = iter(all_lines)
    names, rest = split_section(unxz(info))
    styles, rest = split_section(rest)
    structured = [s for s in styles if s != 255]
    require(len(structured) == len(all_lines))
    mainlines = [s for s, t in zip(all_lines, structured) if t != 254]
    columns, rest = decode_columns(memoryview(rest), mainlines)
    # Avoid repeatedly copying the remainder when there are many exceptions.
    rest = memoryview(rest)
    styles = iter(styles)
    total = 0
    for name, count, size, digest in json.loads(names):
        require(name not in files and count >= 0 and 0 <= size <= LIMIT - total)
        out = bytearray()
        for _ in range(count):
            style = next(styles)
            if style >= 254:
                raw, rest = split_section(rest)
                out.extend(raw if style == 255 else fill_template(raw, next(lines)))
            else:
                require(style < 8)
                tags = [next(col) for col in columns][: 9 + (style >> 2)]
                out.extend(pgn_record(tags, next(lines), style & 3))
            require(len(out) <= size)
        require(
            len(out) == size and hashlib.sha256(out).hexdigest() == digest,
            "PGN digest mismatch",
        )
        files[name] = bytes(out)
        total += size
    require(
        not rest and all(next(it, None) is None for it in [styles, lines, *columns])
    )
    validate_names(files)
    return files


def save(files, folder):
    # Never overwrite existing output or allow a stored name to create paths.
    validate_names(files)
    folder.mkdir(parents=True, exist_ok=False)
    for name, data in files.items():
        with (folder / name).open("xb") as f:
            f.write(data)


def main():
    import indexed

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--version", action="version", version="JDM 1.0.0 (Just Decode Moves)"
    )
    commands = cli.add_subparsers(dest="action", required=True)
    for action, help_text in [
        ("pack", "compress a PGN or directory into a compact archive"),
        ("index", "create an indexed JDI3 archive from a PGN or directory"),
        ("unpack", "restore all files to a new folder"),
        ("verify", "compare an archive with the original PGNs"),
        ("list", "list indexed files and game counts"),
        ("get", "extract one game from an indexed archive"),
    ]:
        cmd = commands.add_parser(action, help=help_text, description=help_text)
        cmd.add_argument("source", type=Path)
        if action == "get":
            cmd.add_argument("filename", help="exact PGN name in the archive")
            cmd.add_argument(
                "number", type=int, help="one-based game number within this PGN"
            )
            cmd.add_argument(
                "-o", "--output", type=Path, help="new PGN file, defaults to stdout"
            )
        elif action != "list":
            cmd.add_argument("destination", type=Path)
        if action == "pack":
            cmd.add_argument(
                "--dense",
                action="store_true",
                help="use the larger tactical model for big collections",
            )
        if action == "index":
            cmd.add_argument(
                "--block",
                type=int,
                choices=indexed.BLOCKS,
                default=indexed.DEFAULT,
                help="maximum number of lines replayed per query",
            )
    args = cli.parse_args()
    t = time.perf_counter()
    if args.action in ("get", "list"):
        with indexed.Archive(args.source) as archive:
            if args.action == "list":
                for name, count, _, _ in archive.files:
                    print(f"{name}\t{count}")
            else:
                record = archive.get(args.filename, args.number)
                if args.output is None:
                    sys.stdout.buffer.write(record)
                else:
                    with args.output.open("xb") as f:
                        f.write(record)
        return
    if args.action in ("pack", "index"):
        files = load_files(args.source)
        if args.action == "index":
            archive = indexed.pack(files, args.block)
        else:
            archive, _, _ = pack(files, dense=args.dense)
        print(
            f"{sum(map(len, files.values())):,} -> {len(archive):,} bytes in {time.perf_counter() - t:.2f}s"
        )
        require(unpack(archive) == files, "round-trip failed")
        with args.destination.open("xb") as f:
            f.write(archive)
    else:
        require(args.source.stat().st_size <= SECTION_LIMIT, "archive too large")
        files = unpack(args.source.read_bytes())
        if args.action == "unpack":
            save(files, args.destination)
        else:
            require(files == load_files(args.destination), "folder differs")
    print(f"{len(files)} files verified in {time.perf_counter() - t:.2f}s total")


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        ValueError,
        RuntimeError,
        subprocess.CalledProcessError,
        lzma.LZMAError,
    ) as exc:
        sys.exit(f"JDM: {exc}")
