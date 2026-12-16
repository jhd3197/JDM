# Just Decode Moves measurements

## Results for 1.0

JDM saved the most space in multi-game archives. Gzip won the one-game test. The indexed reader trades some storage for direct access to a single game. Byte counts below include the entire JDM archive with names, layout, order, predictor, checksums and any fallback data.

| Source | Raw PGN | gzip 6 | XZ 6 | Compact | Dense | Indexed |
|---|---:|---:|---:|---:|---:|---:|
| 109,145 master records | 76,004,986 | 23,482,549 | 15,704,972 | 3,776,779 | **3,635,971** | 4,187,316 |
| First record per distinct master line | 68,503,327 | 21,231,929 | 14,425,836 | — | **3,595,743** | — |
| First 25 per file, 1,131 records | 723,866 | 227,845 | 181,440 | 54,917 | **54,036** | — |
| 100 Lichess games | 75,957 | 21,907 | 18,640 | 11,380 | **11,312** | 11,362 |
| Same 100 with generated clocks | 222,345 | 49,747 | 38,432 | 28,028 | **27,960** | 28,006 |
| Same 100 with generated variations | 101,013 | 25,530 | 21,000 | 13,228 | **13,160** | 13,214 |
| First Lichess game | 527 | **364** | 432 | 488 | 488 | 1,431 |

All reported outputs were decoded and compared to the corresponding input bytes. Dashes denote unmeasured combinations. On the full master set, Zstandard 1.5.7 level 19 via Node 22.17.0 used 16,410,699 bytes. XZ was the smallest general compressor tested here. General compressors used one stream over concatenated files, with no extra cost for filenames, boundaries or random access. These are stored bytes. They exclude the decoder, source checkout, runtime, filesystem allocation, temporary workspace and any engine analysis.

### Is the gain just repeated games?

The dense master archive took 95.22% less than PGN and 76.85% less than XZ. To isolate repetition, we kept only the first complete record per distinct SAN main line in case-insensitive filename order. This left 98,597 records and 8,527,766 half-moves. **Dense still saved 75.07% compared with XZ.** This control deliberately discards other records for the benchmark. Normal archives always preserve them.

### What changed with the larger predictor?

JDP5 used 140,808 fewer bytes than JDP2 on the same full collection, a further 3.73% reduction. It took about 17 seconds to pack and 9 seconds to decode in memory on this Windows machine. Its metadata occupied 545,184 bytes, arithmetic blocks and lengths 2,708,503 bytes, compressed model, order and other side data 382,204 bytes, and wrappers 80 bytes. The average was 33.31 bytes per game including file metadata. This average depends on sharing across games.

| Move stream only | JDM1 | JDM2 | JDM5 | JDM5 bits per half-move |
|---|---:|---:|---:|---:|
| 1,131 records | 70,264 | 38,465 | **37,584** | 3.393 |
| 109,145 records | 7,368,764 | 3,231,555 | **3,090,747** | 2.612 |
| 98,597 distinct lines | 6,643,617 | 3,212,535 | **3,071,915** | 2.882 |

The move stream includes its own order, model and framing. The two-bit goal remains open. Even the 2,708,503-byte block stream by itself exceeds two bits per original half-move. The full storage comparison uses complete PGNs in every column.

### Independent games and limitations

The second input is the 100-game `benchmarks/benchmark.pgn` from chess.js 1.4.0. Its unchanged contents, a single record and two synthetic stress tests were measured separately. The clock test uses seed 3197 and the variation test adds a legal alternative with a fixed comment every 12 half-moves where possible. Those repeated comments compress well. They cannot represent all real annotated studies. A previous literal-only encoding of the variation sample took 21,096 bytes. Preserving annotations around main-line placeholders brought that down to 13,160 bytes. For the first game both pack modes chose JDX2, whose metadata made it larger than plain XZ.

The archive learns from its input and includes the resulting weights. The tests measure exact storage and retrieval. They do not establish universal compression superiority or measure a pretrained model on unseen positions.

### Engine reviews and web access

On a **separate** 24-game, 1,748-half-move test with Stockfish 19, the [compact review sidecar](analysis/README.md) restored every analysis row and review file without rerunning the engine. It took 32,642 bytes compared with 116,328 bytes for XZ. Counting required game data on both sides gave 39,230 versus 122,084 bytes, a 67.9% saving. Compact replay also requires matching scoring code and runtime. The self-contained portable sidecar took 169,813 bytes. These results should not be multiplied by the master collection size.

The [WASM reader](web/README.md) matched 500 seeded lookups and both ends of each of the 46 master files against the source. The synthetic browser fixture covers 11 records, including binary data. Browser support applies to JDI3 only.

### Reproduce the 1.0 runs

Build from the [README](README.md). The Zstandard option uses Node 22.17+ with zstd support. The mixed-layout benchmark uses the Python `chess` module 1.11.2. Supply the input PGNs separately.

```sh
python benchmark.py ./games --dense --v1 --unique --zstd
python benchmark.py ./games --dense --first-lines
python benchmark.py ./games --per-file 25 --dense --v1
python benchmark_mix.py ./node_modules/chess.js/benchmarks/benchmark.pgn
node web/test.mjs ./library.jdm ./games 500
```

SHA-256 identifies these runs. The indexed and compact digests appear with their original measurements below.

```text
Dense JDP5           3660cfe9e1d780249c9880a24f5a009df113acccc24ddc0f40ba414596e4c8f9
Distinct-line PGNs   8080bb84a4bc8b8ea75da72c6ef133d065af5f61a54edefc629d24c21daff0eb
Lichess PGN          2ce3fbe0769ca6d824a40766cdc246f1c4c6af6973984af88c8e7950a9c89f32
```

## Indexed archives in v0.3

The indexed version stores the same PGNs as the compact archive. The caller supplies a file name and a one-based game number. A smaller block reduces how many earlier lines the reader needs to replay.

| Lines per block | Archive bytes | Median lookup | 95th percentile | Mean requested bytes |
|---:|---:|---:|---:|---:|
| 4 | 4,304,333 | 5.56 ms | 8.62 ms | 52,555 |
| **16** | **4,187,316** | **6.20 ms** | **10.30 ms** | **51,363** |
| 64 | 4,154,779 | 13.49 ms | 25.28 ms | 51,030 |

The default of 16 saved 117,017 bytes over blocks of four while adding 0.64 ms to the median. Increasing to 64 saved another 32,537 bytes and more than doubled the median. The default archive adds 410,537 bytes over compact mode, or 10.87%.

Each run used the same 500 uniformly sampled record numbers with replacement and random seed 3197 after a separate first query. Timings cover the Python reader and local Rust worker, with up to four cached pages. They exclude interpreter startup, source comparison and network latency. Bytes requested are logical file reads. Operating system caches were left intact. Every sampled result was checked byte for byte. Each run also checked both ends of every nonempty PGN and restored all files.

The default run read 8,164 bytes on open in 1.74 ms. Its first lookup read another 52,068 bytes in 86.12 ms including worker startup. The measured full decode took 4.95 seconds. Startup varied considerably between runs. These are local observations, not latency guarantees.

```sh
python jdm.py index ./games ./four.jdm --block 4
python jdm.py index ./games ./sixteen.jdm --block 16
python jdm.py index ./games ./sixty-four.jdm --block 64
python benchmark_index.py ./games ./four.jdm ./sixteen.jdm ./sixty-four.jdm
```

The default indexed archive had SHA-256 `181c2d156e0da348d1baf3053aa99ac9a77421bc6396ee11a8816baa27358eca`.

## Original v0.2 and v0.3 full PGN comparison

46 local master PGNs contained 109,145 records and 9,466,173 half-moves. The collection includes repeated encounters across player files. This is a test of scoresheet storage. It excludes account data and engine analysis.

| Entire collection | Bytes |
|---|---:|
| Original PGN | 76,004,986 |
| gzip level 6 | 23,482,549 |
| XZ preset 6 | 15,704,972 |
| **JDM2 compact** | **3,776,779** |

The complete JDM archive used 95.03% less space than plain PGN and 75.95% less than XZ. All 46 file names and contents matched the originals. A local Windows run took 11.57 seconds to encode and about 7 seconds to restore in memory. These are single-machine observations.

| Counted in JDM2 | Bytes |
|---|---:|
| Arithmetic-coded moves and block lengths | 2,852,359 |
| Compressed lengths, model, literal SAN and original order | 379,156 |
| Inner envelope and section length | 40 |
| Compressed PGN metadata, file information and layout | 545,184 |
| Outer envelope and section length | 40 |
| **Total** | **3,776,779** |

The transform represented all records. Thirteen distinct lines needed literal SAN. It shared 1,309,777 half-moves through common prefixes. An earlier run using a simpler predictor and raw header columns took 4,257,737 bytes. Adding tactical features brought it to 4,050,966. Dictionary and layout improvements brought it to the final size.

## Original JDM1 and JDM2 moves comparison

All three columns exclude the original file layout and tags. JDM2 includes record order and its model. JDM1 uses the old 10-byte per-game header and checksum and a fixed-width legal-move index at each position. Both assume the normal starting board here.

| Input | JDM1 | gzip on JDM1 | JDM2 |
|---|---:|---:|---:|
| Original sample, 1,131 games | 70,264 | 63,959 | **38,465** |
| All 109,145 records | 7,368,764 | 6,606,114 | **3,231,555** |
| 98,597 distinct main lines | 6,643,617 | 5,964,331 | **3,212,535** |

The full set used 2.73 bits per half-move. Retaining just the first occurrence of each SAN line left 8,527,766 half-moves and raised the rate to 3.01 bits. JDM2 still used 46.1% fewer bytes than gzip on JDM1. The pure move count and the byte-identical PGN record count differ because the same game moves can have different metadata.

The original sample took the first 25 games from each file, or all games when fewer were present. This gave 88,610 half-moves. The reimplemented JDM1 encoder matched the earlier Python output byte for byte. The 723,866-byte sample of complete PGNs took 181,440 bytes in XZ or 54,917 bytes in JDM2.

## Small collections

The first records in Carlsen.pgn illustrate the cost of model and file metadata. At one and ten games the CLI chose an XZ container. Its file name and checksum made it larger than compressing the raw text alone.

| Records | PGN bytes | XZ bytes | JDM archive bytes |
|---:|---:|---:|---:|
| 1 | 470 | 396 | 452 |
| 10 | 5,429 | 2,056 | 2,104 |
| 100 | 63,425 | 18,612 | 7,983 |
| 1,000 | 688,235 | 169,036 | 47,069 |

One thousand games per independent batch is a candidate for future tests. The archive-wide result cannot be assumed for a user's live game, a heavily annotated study or an engine review.

## Reproduce

Build the release helper as described in the [README](README.md). Use your own PGN files. The source package contains no master collections.

```sh
python benchmark.py ./games --per-file 25 --v1
python benchmark.py ./games --unique --v1
python benchmark.py ./games/Carlsen.pgn --per-file 100
```

The comparison uses one gzip stream and one XZ stream over the unmodified files in case-insensitive filename order, without charging those baselines for filenames or boundaries. Both baselines are decompressed and compared. All reported JDM sizes include container bytes. The archive learns on the input itself and carries the learned weights. This measures serialized size and exact reconstruction, not generalization to unseen moves. Different platform versions may change training and XZ output. The `--v1` option assumes legal standard games. Omit it when testing annotated or nonstandard PGNs.

Python 3.11.7 and Rust 1.85.0 were used for the primary run. The SHA-256 digests identify the local data and output.

```text
Concatenated PGN   87a9deae6e9bbe2204d847a5a5b901c2f4dc7e105672faffc895a660130a20cb
Full JDM archive   1127f93c27e96f5ab490a5360e7af8b2e58f7aa118d9d11434c8ecb1260b464c
JDM1 sample        17ed1e3a659ec0df63e88633235a3fc8577117e4f7e21c072c751ac7b966d81f
```
