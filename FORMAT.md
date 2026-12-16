# Just Decode Moves 1.0 · Reader contract

The first four ASCII bytes select the format. The CLI version and these identifiers evolve independently. A future incompatible change to move ordering, prediction, notation, framing or checksums needs a new identifier. A reader must reject unrecognized versions. The reference implementations and saved fixtures in this source tree define the exact decoding behavior. Encoders may change training and compression while preserving that behavior.

| ID | Purpose | Reader |
|---|---|---|
| JDP2, JDP5 | Full PGN archives using JDM2 or JDM5, respectively | Python and native Rust |
| JDX2 | Whole-file fallback | Python |
| JDI3 | Indexed PGN archive, JDM2 prediction | Python and native Rust, or JavaScript and WASM |
| JDM2, JDM5 | Internal main-line streams | Python and native Rust |
| JDM1 | Legacy single line with external board | `legacy_jdm1.py` |
| JDE2 | Separate Torre review sidecar | [Evidence reader](analysis/README.md) |

## Common primitives

All counts and integers are unsigned little-endian unless specified. Concatenation is written `+`. A section `S(x)` contains a u32 byte count and exactly those bytes. `H(x)` is raw SHA-256. `E(id,x)` is `id + H(x) + x`. `X(x)` is a single XZ stream, currently preset 6. `T(n,x)` concatenates the bytes at offsets 0,n,2n,… then 1,1+n,… through n−1, without padding. JSON is UTF-8. Manifest entries are ordered arrays of filename, record count, original byte count and lowercase hexadecimal SHA-256. Filenames are safe single PGN basenames with no case-folding collisions.

## Full archives

- JDX2 is `E("JDX2", X(S(names) + contents))`. Names is a JSON array of [filename, size] pairs. Split concatenated contents by these lengths.
- JDP2 is `E("JDP2", S(X(S(manifest) + catalog)) + JDM2)`. JDP5 substitutes JDP5 and JDM5 in both places. A mismatch fails decoding.
- Restore catalog rows in sequence. Split files by manifest counts, validate byte sizes and hashes, and reject unconsumed entries. The compact encoder may split a preamble into a separate row. Only the indexed format defines game addressing.

### Catalog

A catalog is `S(styles) + dictionaries + exceptions`. There is one style byte per row. Styles 0–7 have tag columns and a main line. Style 254 has a main line and an exact byte template. Style 255 has only the original record. Other values are reserved.

For styles 0–7, use these ordered groups of columns, sharing one dictionary within each group.

```text
(Event) (Site) (Date) (Round) (White, Black) (Result) (WhiteElo, BlackElo) (ECO)
```

Each group is `S(vocabulary) + S(indices)`. Each byte string ends with a NUL. The encoder uses sorted distinct values and zero-based IDs, using the minimum whole bytes for the largest ID, at least one. Indices are column-major over styles 0–7. ECO alone uses a stable sort of those rows by main-line byte string, equivalent to their lexical rank. Missing ECO has an empty placeholder.

Style bit 0 selects CRLF instead of LF. Bit 1 adds a second terminal newline. Bit 2 includes ECO. Concatenate tags as `[Name "value"]` followed by a newline, then a blank line. Render move pairs as a decimal number, period, White SAN, and, when present, one space followed by Black SAN. Start at 1. Before each pair, if the current line already has at least 72 bytes, start a new line. Separate pairs on a line by a space. Append two spaces, Result and the terminal newline sequence. Only use a structured encoding when this reproduces the exact bytes.

Exceptions appear in row order, one section for each 254 or 255. For 254, replace each NUL with one successive main-line token. Preserve every other byte, including annotations and variations. For 255, copy the bytes verbatim.

## Main-line streams

A distinct line is a byte string of Standard Algebraic Notation (SAN) tokens separated by single spaces. Sort unique strings lexicographically by bytes. The order vector lists a u24 rank per row except style 255. Keep duplicates.

```text
JDM2 or JDM5 = E(id, S(X(S(T(3,order)) + T(4,aux))) + blocks)
aux          = u32 distinct_count + row_descriptors + weights
blocks       = S(first_arithmetic_stream) + S(second_arithmetic_stream) + ...
```

Each distinct line has a u16 prefix count and u16 suffix field. Prefix 65535 means the entire suffix field is a byte count followed immediately by literal SAN. A literal clears the reusable prefix. Otherwise copy that many plies from the previous decoded line in this block. The low 14 suffix bits give the number of new plies. Render the reconstructed line with the reference SAN writer. The top two bits indicate canonical spelling (0), final mate written as check (1) or with its suffix omitted (2). Value 3 is reserved. Compact blocks restart after 1,024 distinct lines. The first prefix at a restart is zero unless the row is literal.

### Deterministic prediction and arithmetic coding

Each coded line begins on the standard starting board. Replay the shared prefix and retain its history. For each suffix ply generate all legal moves and sort by ascending `from * 512 + to * 8 + promotion`, with a1 = 0 and h8 = 63. Castling uses the rook square as the destination. Promotion uses 0 for none and 2, 3, 4, 5 for knight, bishop, rook, queen. Move generation and SAN follow shakmaty 0.27.3.

JDM2 uses 6,144 signed i8 weights with 28 active keys per candidate from [model.rs](src/model.rs). JDM5 uses 14,080 signed i8 weights with 69 keys from [model_v5.rs](src/model_v5.rs). The versioned feature functions are normative. Sum the corresponding weights. Subtract each score from the maximum, capped at 399. For table index i start with v = 2^32, iterate `v = (v * 63520) >> 16` i times and return frequency `1 + (v >> 16)`. Build an ascending cumulative distribution from zero in move order.

[The integer coder](src/coder.rs) uses an inclusive 32-bit interval, MSB-first bits and wide intermediate products. Begin with the full interval and load 32 bits, extending the block with zero bits if needed. For range width w, value v and total frequency t, find the symbol containing `floor(((v-lo+1)*t-1)/w)`. Update to `[lo+floor(w*start/t), lo+floor(w*end/t)-1]`. Renormalize while the interval lies in the lower half, upper half or middle two quarters, in that order. Subtract the corresponding origin (0, half, quarter) from endpoints and value, double each, then add 1 to the upper endpoint and the next bit to the value. Counts in the descriptors terminate decoding. Check the source digests after full reconstruction.

## Indexed JDI3

```text
file       = "JDI3" + H(index) + S(index) + header_pages + move_pages
index      = X(S(description) + S(weights) + entries)
description = JSON [restart, distinct_count, manifest]
entry      = u32 compressed_page_bytes + H(page)[0:16]
```

Restart is one of 1, 4, 8, 16, 32, 64, 128, default 16. Use JDM2 weights, empty when there are no distinct lines. There is one directory entry per physical page in storage order. Compute offsets cumulatively. The first page begins at byte 40 plus the compressed index length. A truncated or extended file is invalid.

- Header pages cover up to 2,048 records each in original order across file boundaries. A page is `X(S(T(3,order)) + catalog)` with global ranks, page-local tag dictionaries and page-local ECO sorting.
- Move pages cover up to 1,024 distinct lines each. Let k be the ceiling of page row count divided by restart. The page is `S(X(T(4,lengths) + T(4,row_descriptors))) + streams`. The lengths are k u32 sizes, so the first 4k expanded bytes encode lengths. Streams are k raw arithmetic blocks concatenated without length prefixes.
- Map a one-based game number to the global record index using the manifest. Check and decode the corresponding header page. For a nonliteral row, find its move page and restart block by rank. Check that page and decode from the restart through the selected line. Full verification also checks every file against its original digest.

## Compatibility checks

`fixture.b64` and `fixture5.b64` hold frozen JDM2 and JDM5 streams. `web/fixture.json` contains a JDI3 archive and expected binary PGN records for both readers. The legacy JDM1 test uses a fixed record. Keep these fixtures when changing encoders. A byte-compatible reader must decode old examples even if new encoders would choose another representation. The review sidecar's [runtime and input restrictions](analysis/README.md) remain independent of this PGN contract.
