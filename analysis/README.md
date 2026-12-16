# JDM review storage

The optional **JDE2** sidecar stores Torre's `analysis.jsonl` and `review-lines/<hash>.json` files. Keep the original `games.jsonl` separately. The main JDM game archive and this sidecar are independent. PGN alone can lack the original player perspective, clocks, identifiers or source formatting needed to replay a review.

The default encoder checks each supported review by rebuilding it from the engine evidence. A grade row and its cache enter compact storage only if both outputs match their original bytes. Unsupported rows stay literal. The CLI restores the entire new sidecar and compares it with the input before writing the destination.

## Use the sidecar

Run the following commands from the JDM project root with Python 3.11+. Substitute a snapshot of one player's data folder for `./data` and a trusted Torre checkout for `../Torre`. Use a consistent, offline snapshot. The tools create new output files and directories and leave the originals intact.

```sh
python -B -m analysis.evidence pack ./data ./reviews.jde --torre ../Torre
python -B -m analysis.evidence verify ./reviews.jde ./data --torre ../Torre
python -B -m analysis.evidence get ./reviews.jde ./data GAME_ID ./one-review --torre ../Torre
python -B -m analysis.evidence restore ./reviews.jde ./data ./rebuilt --torre ../Torre
```

The `get` command accepts Torre's game ID. It writes one analysis row and its associated cache when available. For duplicate IDs it returns the last physical row. Full restoration preserves original order, including earlier duplicate rows, blank lines and orphaned caches. Only expected cache filenames containing 64 lowercase hexadecimal characters are accepted.

Choose a storage mode during packing.

| Mode | Behavior |
|---|---|
| `auto` | Try compact replay if the caller supplied a trusted Torre checkout. Store other records literally. |
| `strict` | Fail on the first analysis row that cannot be reproduced exactly from engine evidence. Unlinked caches remain literal. |
| `portable` | Store compressed literal bytes. No Torre code, game data or chess dependency is needed to restore. |

The indexed reader can stay open across requests. Each reader should have a single caller.

```python
from pathlib import Path
from analysis.evidence import Evidence, read_games

games = read_games(Path("data"))
with Evidence("reviews.jde", games, torre="../Torre") as reviews:
    row_bytes, optional_cache_bytes = reviews.get("GAME_ID")
```

Compact replay runs a local Python worker with isolated imports and no Stockfish process. Supply the Torre path yourself. The worker uses that checkout's scoring code, the same Python and chess versions, the exact game row and the opening labels preserved at pack time. The file includes fingerprints to reject changed inputs and code. Keep the matching runtime, source data and original reviews. Use portable mode when those dependencies cannot be retained.

The replay fingerprint covers Torre's analysis, scoring, review cache, badges, phases, move timing, game parsing, opening and novelty modules, its path definitions and grading configuration. The indexed benchmark also records a separate generation fingerprint for the importer and engine formatter. Those two modules produce input records before packing. Replay checks the source game and the regenerated JSON byte digests independently.

## Indexed benchmark

The local run used the first game from each of the first 24 master PGNs by sorted filename, alternating White and Black perspectives. It included 1,748 half-moves. Stockfish 19 ran one thread with 64 MiB hash, depth 12 and at most two principal variations per position. The worker preserved up to seven half-moves per variation. All 24 analysis rows and all 24 cache files were recovered byte for byte. The benchmark also checked individual lookups in reverse order.

| Review data | Bytes |
|---|---:|
| Original analysis and review caches | 1,138,800 |
| gzip level 6 | 150,292 |
| XZ preset 6 | 116,328 |
| Portable indexed sidecar | 169,813 |
| **Compact indexed sidecar, including provenance** | **32,642** |
| Original game rows and review data together, XZ preset 6 | 122,084 |
| Original game rows in XZ plus the compact sidecar | 39,230 |

Compact storage saved 71.9% against XZ for the reviews, or 67.9% when both sides include the original game rows. Portable storage used 46.0% more than archive-wide XZ here. The two general compressors received one concatenated byte stream in sorted relative filename order. The indexed sidecars include all names, frames, lookup entries and checksums. Filesystem allocation, software and unrelated player files are excluded. These figures are measurements of one small sample.

The engine searches took 171.47 seconds. Encoding and checking took 4.06 seconds. Rebuilding the entire sidecar took 2.98 seconds and subsequent single-review requests took a median 115.8 ms with the replay worker open. Packing and rebuilding used saved search results after Stockfish exited. New searches can produce different lines and sizes. These SHA-256 fingerprints identify the run.

```text
JDE2 file   9b869cfc6de41c160b8e77a19dc46d281a7bcda6a7200d1b17951e5c5ee4a8ba
Replay      627ca8569d6a984081ebd571082f9d05de3240adf125c61305b937bb69ea31a8
Generation  f9b5ba14a3305227627e1c9e1dfbb3ea40482b0a41365cf6154560f4eb2e0198
Stockfish   45bc8e4969147db9c2eb533810637994619bff0eacc81ccfd9854394901bcbd0
```

Reproduce the benchmark from the JDM root. Use Python 3.11.7, chess 1.11.2, Torre scoring v5, review cache v1 and the engine version below. Install the chess dependency in the interpreter's environment so the isolated worker can import it. The benchmark requires a trusted Stockfish executable. It generates review rows in memory. It includes the engine fingerprint because it controls that engine run. The normal CLI does not guess which engine produced existing data.

```sh
python -B -m analysis.benchmark_evidence --torre ../Torre --stockfish ../stockfish/stockfish
python -B -m unittest -v test_evidence
```

Set the `JDM_TEST_TORRE` environment variable to a trusted checkout to enable the three optional replay tests. They generate legal variations without invoking an engine. The other four tests use the Python standard library.

## Contract and limits

JDE2 starts with four magic bytes, the little-endian 32-bit compressed index size, SHA-256 of the compressed index, then the index and independent zlib frames. The index retains the rules fingerprint, optional search provenance, file links, frame lengths, SHA-256 hashes, profile names and line endings. Each compact payload retains the original JDE1 evidence fields described below. Its exact output digest also protects against changes in dependencies outside the rules fingerprint. A lookup checks its frame. Full verification checks all frames and all original bytes. Checksums provide neither encryption nor authentication.

The specialized path supports the usual starting board, up to 4,096 half-moves and Torre profiles of the form `depth-N-pv2` or `review-150ms`. The reader preserves the engine's recorded depth for each line. Unknown fields, unsupported situations and noncanonical formatting fall back to literal storage in auto mode. The prototype uses trusted local inputs and in-memory packing. The data limit is 512 MiB per batch and 64 MiB per uncompressed frame or index. Each sidecar is player-specific and may contain identifying information. Keep it private.

## Earlier sequential experiment

This optional experiment tests a separate storage decision from the JDM game codec. It keeps Torre’s imported game record unchanged and checks how much additional data a full review needs. It never writes a game, a review or a cache file.

### Reproduce the original eight-game run

Use Python 3.11+ with the `chess` module at 1.11.2 (the `python-chess` 1.999 distribution), a trusted Torre source checkout with review cache v1 and scoring v5, the local master PGNs, and a local Stockfish 19 executable. The script imports Torre's Python modules and starts that executable. No game data or binaries are included. Run from this experiment's directory, substituting your own paths.

```sh
python -B benchmark.py --torre ../../Torre --stockfish ../../stockfish/stockfish
```

By default it reads `data/masters/pgn` under the Torre checkout. Use `--pgn-dir` to supply another folder. The first game from each of these eight files is scored from White’s perspective in the listed order.

```text
Carlsen.pgn  Fischer.pgn  Morphy.pgn  Nakamura.pgn
Anand.pgn    Karpov.pgn   Ding.pgn    Tal.pgn
```

The script reads the PGNs as Latin-1 and uses Torre’s `pgn_games` importer. The benchmark begins with those imported rows. Import can normalize formatting and discard PGN comments and variations. Preserve original files when those matter.

### Original measurement

The sample contained 644 half-moves across eight games. One Stockfish process searched the initial board and each following nonterminal position with depth 12, up to two variations, one thread, and 64 MiB hash. The engine kept its hash between searches. Torre kept up to seven half-moves per variation.

| Data | Raw | gzip | XZ |
| --- | ---: | ---: | ---: |
| Imported game rows | 8,167 | 2,855 | 2,756 |
| Analysis JSON | 215,574 | 17,897 | 13,620 |
| Review cache | 202,232 | 38,716 | 31,600 |
| Analysis and review cache | 417,806 | 56,938 | 44,784 |
| Compact evidence | 16,973 | 10,761 | 9,728 |
| Games, analysis and review cache | 425,973 | 59,775 | 47,180 |
| Games and compact evidence | 25,140 | 14,069 | 12,388 |

With XZ, the review data shrank by 78.3%. Including the unchanged games reduced total savings to 73.7%. The engine pass took 29.37 seconds. Decoding and regrading with warm modules took 0.90 seconds. These measurements exclude program startup, compression and disk I/O.

The original sequential run used Python 3.11.7 and chess 1.11.2. These SHA-256 values identify that earlier run. The current benchmark records generation and replay fingerprints independently, so its header sizes and digests can differ.

```text
Torre rules  6d1da1def14c9f6988eb10ad8d2133926cb3355b2f840c333c8323078825a56a
Stockfish    45bc8e4969147db9c2eb533810637994619bff0eacc81ccfd9854394901bcbd0
```

All entries are bytes. Each row uses a single batch for each compressor. The baseline concatenates Torre's LF-terminated analysis JSON lines, then all minified review-cache JSON documents with their original checksums. The last two rows prepend the very same LF-terminated game records. Compression uses Python gzip level 6 and XZ preset 6. The trial excludes filesystem allocation, directory names, backups, unrelated position caches and runtime code on both sides. The batch is sequential and has no random-access index.

### What the evidence retains

- The shared header records the format, game count, Python and chess versions, grading and review versions, search profile, thread and hash settings, and SHA-256 fingerprints of key Torre modules, grading rules and the engine executable.
- Each game carries a digest of its complete source record, the original novelty half-move and one opening-book flag per played half-move. These labels can otherwise change when new master games or book entries appear.
- Each position stores a line count. Every line keeps its centipawn score, mate distance, depth, length and each move's index in lexicographically sorted legal UCI moves. Each index uses a byte in this experiment.
- Each game includes a SHA-256 digest of the exact pair of original JSON outputs. Both digests and the shared header are included in the evidence byte count.

After Stockfish exits, the decoder replays the moves, reconstructs algebraic notation and best moves, then passes the reconstructed lines to Torre's `analyze_game`. It supplies the saved opening and novelty labels for this replay. It regenerates evaluations, badges, graphs’ input data, summary statistics, review checksums and grades. The test compares both serialized JSON outputs byte for byte and checks rejection of truncation, trailing bytes and an altered digest.

### Limits of the sequential experiment

This is a small in-memory benchmark for standard chess from the usual initial position. It does not implement an archival reader, a production migration or support for other review profiles. Its private python-chess UCI parser and Torre hooks depend on the tested versions. The simple binary fields require signed 16-bit centipawns, mate distances from −127 through 127, and one-byte search depth. The experiment keeps the review lines as Torre stores them, including both variations. It does not claim to recover deeper engine calculations or the full search tree.

The original game row, player perspective, clock data, and compatible scoring code remain necessary. Fingerprints detect changes but cannot reconstruct code. Keep the exact software and inputs for historical replay, or keep the original review if that guarantee is essential. This experiment verifies matching bytes on the same runtime and treats any mismatch as failure. The small master sample and the local machine's engine speed do not predict hosted storage or latency.
