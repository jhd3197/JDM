# Just Decode Moves in JavaScript

The JDI3 reader opens an indexed archive in a browser or Node.js. JavaScript loads the directory and verifies SHA-256 checksums. WebAssembly decompresses the requested XZ pages and decodes the chess line using the same arithmetic decoder and model as the native CLI. No chess engine, Python process or archive upload is needed at runtime.

## Build

Use Node.js 22 or newer, Rust stable with the WASM target installed and the wasm-bindgen CLI matching Cargo.lock. Run these commands from `web/` in a complete source checkout.

```sh
rustup target add wasm32-unknown-unknown
cargo install wasm-bindgen-cli --version 0.2.129 --locked
node build.mjs
node test.mjs
```

There are no npm dependencies. Build with the Cargo on the PATH belonging to the Rust toolchain where the WASM target is installed. The build writes `dist/jdm.js`, `dist/core.js` and `dist/core_bg.wasm`. Deploy these three files together. Enable HTTP compression and serve the WASM file with the `application/wasm` content type. The browser requires Web Crypto on HTTPS or localhost. Use ES modules.

## Browser

This example expects an HTML file input named `archive` and a `pre` element named `score`. The browser slices the local File and never uploads its contents. Only the reader's JavaScript and WASM assets need to be served.

```js
import { JDM } from "./dist/jdm.js";

document.querySelector("#archive").addEventListener("change", async (event) => {
  const selected = event.target.files[0];
  if (!selected) return;
  const archive = await JDM.open(selected);
  try {
    const first = archive.files.find(file => file.count > 0);
    if (!first) return;
    const pgnBytes = await archive.get(first.name, 1);
    document.querySelector("#score").textContent =
      new TextDecoder("utf-8").decode(pgnBytes);
  } finally {
    archive.close();
  }
});
```

Keep the reader open for repeated lookups. To preserve a record exactly, write the returned bytes directly. For display, choose the original PGN encoding. Some historical files use Latin-1. Treat archive names and PGN text as plain text.

## Node.js

```js
import { readFile } from "node:fs/promises";
import { JDM } from "./dist/jdm.js";

const wasm = await readFile("./dist/core_bg.wasm");
const archive = await JDM.open(await readFile("./library.jdm"), { wasm });
try {
  const pgn = await archive.get("Carlsen.pgn", 42);
  process.stdout.write(pgn);
} finally {
  archive.close();
}
```

## API and scope

- `JDM.open(input, { wasm })` accepts a File, Blob, Uint8Array or ArrayBuffer. Supply `wasm` bytes when the browser cannot fetch the module. The compiled WASM module is shared between readers.
- `archive.files` is an array of frozen objects with `name`, `count`, `size` in bytes and a hexadecimal `sha256` digest for each original PGN.
- `await archive.get(filename, gameNumber)` returns a Uint8Array with the original record. Numbers start at one within each file. Requests verify the directory and accessed pages. Use the native CLI to verify an entire archive.
- `archive.bytesRead` counts requested source bytes. The reader caches four pages. `archive.close()` releases the source and cache.
- This reader accepts indexed JDI3 archives built by the CLI. Use `python jdm.py index` to make one. Compact archives (JDP2, JDP5 or JDX2) and analysis sidecars require the local CLI tools. The reader does not encode games. For browser memory limits, individual compressed pages, decompressed sections and rendered records are limited to 16 MiB and the archive to 576 MiB. Use trusted archives. Checksums detect damage and provide no guarantee of authorship.

## Verify

`node test.mjs` checks the included synthetic fixture against expected binary PGN records, including clock annotations, variations, literal SAN, castling, underpromotion, duplicate move lines, non-UTF-8 data and a raw Chess960 record. It also checks bounds, truncated archives, directory and page corruption. Regenerate this fixture with `python -B fixture.py` after building the native CLI.

For an additional independent cross-check against original PGNs, supply an indexed archive, its source directory and the desired number of random reads.

```sh
node test.mjs ../library.jdm ../games 500
```

One local Node.js run matched all 500 random records plus the first and last record of each of 46 files in a 109,145-game archive. That test also checked each original file's size and SHA-256 digest against the archive directory. The source collection is excluded from the distribution.

With Python Playwright and its Chromium binary installed, run `python -B smoke_browser.py` for the optional browser check. It intercepts all requests and supplies the module and fixture locally. A Chromium 123 run verified all 11 synthetic records through the browser File API.
