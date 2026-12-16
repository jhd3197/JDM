# Using JDM with Torre

[Torre](https://github.com/jhd3197/Torre) is a chess study app. JDM grew out of a question about its game library. How little data does Torre need to keep if a reader already knows the rules of chess?

## Use PGN with any Torre build

Build JDM and follow the [quick start](../README.md#quick-start). From the JDM directory, save one scoresheet from the sample archive.

```sh
python jdm.py get chess-club.jdm "Club League.pgn" 42 -o game-42.pgn
```

Open **Import** in Torre and choose the PGN file. The example uses fictional players and unfinished opening lines to demonstrate storage. For your own games, use the exact member name shown by `python jdm.py list library.jdm` and the game number within that file. To recover a compact archive, run `python jdm.py unpack backup.jdm restored` before choosing a PGN.

## Direct import preview

The following commands require a separate Torre development build with JDM support. Check that `torre import --help` lists `--member` and `--game` before trying them. With the projects side by side, start in the **Torre** directory in PowerShell.

```powershell
..\JDM\use-torre.ps1
.\torre.cmd export games.jdm
.\torre.cmd import games.jdm --member games.pgn --game 1 --username YourPlayerName --dry-run
```

The script sets environment variables for this shell only. It points `TORRE_JDM` at the absolute path to `jdm.py` and, if built, `TORRE_JDM_WEB` at the reader's `web/dist` directory. You can set those variables yourself. Use only trusted checkouts.

- Export writes PGNs saved for imported games in `games.jsonl`. Choose a `.pgn` destination for text, `.jdm` for indexed storage, or add `--compact` for JDP2 with automatic XZ fallback. For dense storage, export PGN and run `pack --dense`.
- A numbered selection needs an indexed archive. Omit the game number to read a whole member or omit both selectors to import all members. Review the dry run before importing. The bridge tries UTF-8 first and uses a Windows-1252 fallback for older text. Some legacy names can still display incorrectly. Use JDM's `get` or `unpack` for the original bytes.
- For browser import, [build the reader](../web/README.md) if needed, run the script above, then build Torre using `npm --prefix web run build`. In **Import**, choose an indexed archive, select a member and number, then choose **Add game to list**. **Read games** sends the selected PGN text to the normal preview endpoint. The archive stays local.
- Keep the original player library. Sessions, settings and engine reviews are separate. The optional [JDE2 sidecar](../analysis/README.md) can reconstruct supported reviews without a new engine search. Its compact mode requires the original game rows and compatible scoring code.

## What the browser reads

The browser uses the [JavaScript and WebAssembly reader](../web/README.md) to open a local file, verify the directory and read the pages needed for a selection. Requesting game 42 in one file does not require extracting the other files. The preview receives the selected PGN text, which can contain names, notes and timestamps.

The [README screenshot](images/torre-import.png) uses a local development build and a simulated preview service. The archive comes from [the fictional club example](../examples/club.py). The browser decoded game 42 and sent only the selected 158-byte PGN in the preview's file list. No master games or account data appear in that example.

## Reviews and player data

The PGN archive is a scoresheet backup. A full Torre account backup also needs its library, settings and other files. The [review experiment](../analysis/README.md) uses a separate `.jde` file. In a 24-game test it rebuilt analysis and review caches from stored engine results, original game rows and matching Torre code without another Stockfish search. Keep your original data and matching software if you try compact replay.
