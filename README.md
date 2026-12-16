<p align="center">
  <img src="docs/images/jdm.png" width="100%" alt="JDM · Just Decode Moves. Torre’s rook sits on a stack of chess scoresheets." />
</p>

<h1 align="center">Just Decode Moves</h1>

<p align="center"><strong>A lossless chess archive built for <a href="https://github.com/jhd3197/Torre">Torre</a>.</strong><br />
Keep a whole PGN library in one file. Open a single game when you need it.</p>

<p align="center">
  <a href="https://github.com/jhd3197/JDM/releases"><img src="https://img.shields.io/badge/JDM-1.0.0-f7be4f?style=flat-square&amp;labelColor=0a3026" alt="JDM 1.0.0" /></a>
  <a href="https://github.com/jhd3197/Torre"><img src="https://img.shields.io/badge/built_for-Torre-f7be4f?style=flat-square&amp;labelColor=0a3026" alt="Built for Torre" /></a>
  <a href="web/README.md"><img src="https://img.shields.io/badge/reader-WebAssembly-79dbb4?style=flat-square&amp;labelColor=0a3026" alt="WebAssembly reader" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL--3.0-79dbb4?style=flat-square&amp;labelColor=0a3026" alt="GPL version 3 only" /></a>
</p>

<p align="center">
  <strong><a href="#quick-start">Quick start</a></strong> ·
  <a href="#jdm-in-torre">JDM in Torre</a> ·
  <a href="BENCHMARKS.md">Benchmarks</a> ·
  <a href="FORMAT.md">File format</a> ·
  <a href="docs/README.es.md">Español</a>
</p>

[Torre](https://torre.sh) is a chess study app. When you want to replay one of its 109,145 master games, you shouldn't have to unpack the entire library. We built JDM to open that one scoresheet and preserve every comment, clock reading and line break in the collection.

JDM gives you two ways to store those games. **Dense** packed 76.00 MB of PGN into **3.64 MB**. **Indexed** used **4.19 MB** and returned a game in **6.2 ms** at the median across 500 local lookups with an open reader. Both restored every file byte for byte. You can use JDM on its own with any PGN collection.

<a href="BENCHMARKS.md"><img src="docs/images/size.svg" width="100%" alt="109,145 game records. PGN 76.00 MB, gzip 23.48 MB, Zstandard 16.41 MB, XZ 15.70 MB, indexed JDM 4.19 MB and dense JDM 3.64 MB." /></a>

<sub>One local collection, with duplicates preserved. After keeping just the first record of each distinct main line, dense JDM still used 75.1% less space than XZ. Gzip won the one-game test. [See inputs, checksums and timings](BENCHMARKS.md).</sub>

## Quick start

You need Python 3.11+, Rust 1.85+ and Cargo. The archive CLI uses the Python standard library. Cargo fetches the Rust dependencies on the first build.

```sh
git clone https://github.com/jhd3197/JDM.git
cd JDM
cargo build --release --locked
```

Try **game 42** from a fictional chess club. The [example generator](examples/club.py) writes two PGN files with 112 short scoresheets. The games repeat three openings so you can check the results by eye.

```sh
python examples/club.py
python jdm.py index club-games chess-club.jdm
python jdm.py list chess-club.jdm
python jdm.py get chess-club.jdm "Club League.pgn" 42
python jdm.py verify chess-club.jdm club-games
```

The moves in game 42 should read `1. c4 Nf6 2. Nc3 g6 3. g3 Bg7 4. Bg2 *`. Game numbers start at one within each PGN file.

### Archive your own games

| Goal | Run from the JDM directory |
|---|---|
| Make a dense backup | `python jdm.py pack games backup.jdm --dense` |
| Pack faster with the smaller predictor | `python jdm.py pack games compact.jdm` |
| Look up individual games | `python jdm.py index games library.jdm` |
| Compare a backup with its source | `python jdm.py verify backup.jdm games` |
| Restore every file | `python jdm.py unpack backup.jdm restored` |

Replace `games` with one PGN file or a folder of PGNs. Choose new output paths. JDM checks the decoded files against the input before writing the archive. Keep your originals while evaluating it. [Read the user guide](docs/USAGE.md).

## JDM in Torre

You can use the [public Torre app](https://torre.sh) today by saving a single game as PGN and choosing that file in **Import**.

```sh
python jdm.py get chess-club.jdm "Club League.pgn" 42 -o game-42.pgn
```

**Direct JDM import is a development preview.** In a Torre build with the optional reader, open an indexed archive, choose the PGN and game number, and select **Add game to list**. When you choose **Read games**, the browser sends just the selected PGN text to the preview. The archive stays on your device.

<p align="center">
  <a href="docs/images/torre-import.png"><img src="docs/images/torre-import.png" width="510" alt="Torre’s Import screen with game 42 from Club League.pgn selected inside a local JDM archive." /></a><br />
  <sub>Local Torre development build using the fictional club archive and a simulated preview service.</sub>
</p>

[Set up the Torre integration](docs/TORRE.md) · [Use the browser reader](web/README.md) · [Explore Torre on GitHub](https://github.com/jhd3197/Torre)

## How it works

The Italian Game, the Ruy Lopez and the Scotch Game can all start with the same four half-moves. Once the decoder has played them, it already knows which pieces can move next.

<img src="docs/images/openings.svg" width="100%" alt="After 1.e4 e5 2.Nf3 Nc6 the same position branches into 3.Bb5, 3.Bc4 and 3.d4." />

1. **Share openings.** JDM sorts distinct move lists so neighboring lines can reuse an opening within a block. References preserve duplicates and the original game order.
2. **Encode the choice.** A small model stored in the archive assigns shorter codes to likely legal moves. When only one move is legal, the decoder needs zero bits to choose it.
3. **Rebuild the scoresheet.** JDM puts the moves back between the original tags, comments, clocks and variations. It stores unfamiliar layouts literally when needed.
4. **Read one game.** Indexed archives provide checkpoints. The reader can start near the requested game and check the pages it uses. Full verification checks every original file.

No chess engine or online service is needed to decode a game. The [format specification](FORMAT.md) covers the binary layout and compatibility fixtures.

<details>
<summary><strong>What about Stockfish reviews?</strong></summary>

A PGN archive stores scoresheets. Torre’s engine reviews and player data are separate. The optional [review experiment](analysis/README.md) stores engine results and rebuilds supported reviews without another search. Across 24 games, compact review storage plus the required game rows took 39,230 bytes, compared with 122,084 bytes in XZ. Replay needs the original game rows and matching Torre code.

</details>

<details>
<summary><strong>Limits and verification</strong></summary>

Use trusted files. Checksums detect damage. Archives are unencrypted. The current CLI accepts up to 512 MiB of source PGNs per batch. Indexed mode handles up to one million records. Game boundaries follow lines beginning with `[Event `. File permissions, timestamps and subdirectories are outside the format.

The first measured lookup took 86.12 ms including worker startup. The 6.2 ms median above is for later queries with the reader open. Browser timings vary. [Reproduce the measurements](BENCHMARKS.md).

</details>

## Development

After the release build, run the native and Python tests. The [web guide](web/README.md) covers the JavaScript and WebAssembly build. The [user guide](docs/USAGE.md) lists optional tests and the version history.

```sh
cargo test --release --locked
python -B -m unittest -v
```

## License

JDM is licensed under the [GNU General Public License v3.0 only](LICENSE), matching [Torre](https://github.com/jhd3197/Torre). Its Rust chess move generator is [shakmaty](https://github.com/niklasf/shakmaty).
