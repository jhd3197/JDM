// Optional baseline. Use Node 22.17+ with zstd support.
// This reads the untouched concatenation produced by benchmark.py on stdin.
import {readFileSync} from "node:fs";
import {strict as assert} from "node:assert";
import {constants, zstdCompressSync, zstdDecompressSync} from "node:zlib";

const source = readFileSync(0);
const zstd = zstdCompressSync(source, {
  params: {[constants.ZSTD_c_compressionLevel]: 19}
});
assert.deepEqual(zstdDecompressSync(zstd), source);
console.log("Zstandard", process.versions.zstd, "level 19,", zstd.length, "bytes");
