# JDM user guide

[Overview](../README.md) · [Torre](TORRE.md) · [Benchmarks](../BENCHMARKS.md) · [File format](../FORMAT.md)

## First archive

Use Python 3.11+ and build the helper with Rust 1.85+ and Cargo. The main CLI uses only the Python standard library. Cargo fetches the locked dependencies on first build. Run these commands in the JDM project root using new output names.

```sh
cargo build --release --locked
python jdm.py --version
python jdm.py pack ./games ./backup.jdm --dense
python jdm.py verify ./backup.jdm ./games
python jdm.py unpack ./backup.jdm ./restored
```

Supply one PGN file or a directory containing PGNs. Packing decodes the archive in memory and matches it against the inputs before creating the output. Verification compares an existing archive with its sources. Unpack requires a new directory. File dates, permissions and subdirectories are outside the format.

## Read one game

```sh
python jdm.py index ./games ./library.jdm
python jdm.py list ./library.jdm
python jdm.py get ./library.jdm Carlsen.pgn 42 -o ./game-42.pgn
python jdm.py verify ./library.jdm ./games
```

Choose an exact filename from the list and a **one-based** game number within that file. Omit `-o` to emit bytes to standard output. To convert a compact backup to an indexed archive, unpack it to a new directory and run `index` on that directory.

```python
from indexed import Archive

with Archive("library.jdm") as games:
    first = games.get("Carlsen.pgn", 1)
    another = games.get("Carlsen.pgn", 42)
```

An open reader caches up to four pages and uses one persistent local Rust worker. Use separate readers for concurrent callers. The default restart interval of 16 gave a median 6.20 ms per lookup over 500 local queries. The first query took 86.12 ms including worker startup. Browser and network timings differ.

## Version history and tests

| Milestone | Included work |
|---|---|
| 0.1 | Legacy single-line encoder and decoder in `legacy_jdm1.py`, requiring the chess package and starting board |
| 0.2 | Complete compact PGN archives and literal fallback |
| 0.3 | Indexed archives with page checksums and individual game lookup |
| 0.4 | Indexed Torre review evidence and exact replay checks |
| 0.5 | Larger tactical predictor for dense backups |
| 0.6 | Read-only JavaScript and WebAssembly access to indexed files |
| 1.0 | Versioned reader contract, compatibility fixtures, nested annotation handling and optional Torre integration |

```sh
cargo test --release --locked
python -B -m unittest -v
node web/test.mjs
```

The Node tests require the built browser distribution. The optional legacy and analysis checks use the Python `chess` module. Set `JDM_TEST_TORRE` to a matching trusted checkout to run replay checks. The benchmark scripts accept your own inputs. No master games or private review data ship with the source.

## Limits

Keep original PGNs and this decoder while evaluating JDM. Use trusted local inputs. Checksums detect accidental changes and provide no confidentiality or proof of authorship. Whole-archive operations use memory and accept at most 512 MiB of source data. Indexed mode handles up to one million records. The native helper accepts at most 50 million distinct-line half-moves per batch. The [browser reader](../web/README.md) has additional memory limits.

Indexed numbering follows lines beginning with `[Event `. A preamble belongs to the first record. A nonempty file without these markers occupies one slot. Tag-like lines in unusual comments can affect numbering. A single lookup checks only the pages it reads. Run `verify` for the entire archive.
