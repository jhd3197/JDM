/**
 * Just Decode Moves, version 1. Reads JDI3 from a browser Blob or in-memory bytes.
 * One lookup reads at most one header page and one move page, plus the index.
 */
import init, {san, unxz} from "./core.js";

const HEADERS = 2048;
const MOVES = 1024;
const PAGE_LIMIT = 16 * 1024 * 1024;
const TAGS = ["Event", "Site", "Date", "Round", "White", "Black",
              "Result", "WhiteElo", "BlackElo", "ECO"];
const encoder = new TextEncoder();
const ascii = value => encoder.encode(value);
const prefix = TAGS.map(tag => ascii("[" + tag + ' "'));
const space = ascii(" ");
const tail = ascii('"]');
const lf = ascii("\n");
const crlf = ascii("\r\n");

function check(ok, reason = "Invalid JDI3 data") {
    if (!ok) throw new Error(reason);
}

function join(parts) {
    const length = parts.reduce((sum, part) => sum + part.length, 0);
    check(length <= PAGE_LIMIT, "PGN record exceeds web limit");
    const bytes = new Uint8Array(length);
    let at = 0;
    for (const part of parts) {
        bytes.set(part, at);
        at += part.length;
    }
    return bytes;
}

function split(bytes, separator) {
    const parts = [];
    let start = 0;
    for (let i = 0; i < bytes.length; i++) {
        if (bytes[i] === separator) {
            parts.push(bytes.subarray(start, i));
            start = i + 1;
        }
    }
    parts.push(bytes.subarray(start));
    return parts;
}

function word(bytes, offset = 0) {
    return new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength).getUint32(offset, true);
}

class Reader {
    constructor(bytes) {
        this.bytes = bytes;
        this.at = 0;
    }

    read(length) {
        const start = this.at;
        this.at += length;
        check(this.at <= this.bytes.length, "Truncated JDI3 data");
        return this.bytes.subarray(start, this.at);
    }

    section() {
        return this.read(word(this.read(4)));
    }

    finish() {
        check(this.at === this.bytes.length, "Trailing JDI3 data");
    }
}

async function validate(bytes, expected, section) {
    const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
    check(expected.every((b, i) => hash[i] === b), "Damaged JDI3 " + section);
}

function parseHeaderPage(page, count, distinct) {
    const src = new Reader(unxz(page));
    const order = src.section();
    const styles = src.section();
    check(styles.length === count && order.length % 3 === 0);
    const n = order.length / 3;
    const rows = [];
    const main = [];
    let at = 0;
    for (const style of styles) {
        check(style < 8 || style === 254 || style === 255);
        const row = {style};
        if (style !== 255) {
            check(at < n);
            row.id = order[at] + 256 * order[at+n] + 65536 * order[at+2*n];
            check(row.id < distinct, "Invalid move reference");
            at++;
        }
        if (style < 8) {
            row.slot = main.length;
            main.push(row);
        }
        rows.push(row);
    }
    check(at === n);

    // ECO was sorted stably by main line, other tags remain in record order.
    main.sort((a, b) => a.id - b.id || a.slot - b.slot);
    main.forEach((row, index) => { row.eco = index; });
    const columns = [];
    for (const group of [1, 1, 1, 1, 2, 1, 2, 1]) {
        const raw = src.section();
        const indices = src.section();
        const vocab = split(raw, 0);
        check(vocab.pop().length === 0 && vocab.length <= group * main.length);
        const width = vocab.length > 256 ? 2 : 1;
        check(indices.length === group * width * main.length);
        for (let i = 0; i < group; i++) {
            const base = i * width * main.length;
            columns.push(slot => {
                const key = base + width * slot;
                const code = width === 1 ? indices[key] : indices[key] + 256 * indices[key+1];
                check(code < vocab.length, "Invalid PGN tag reference");
                return vocab[code];
            });
        }
    }
    for (const row of rows) {
        if (row.style >= 254) row.data = src.section();
    }
    src.finish();
    return slot => {
        const row = rows[slot];
        if (row.style >= 254) return row;
        const tags = columns.slice(0, 9 + (row.style >> 2)).map(
            (value, i) => value(i === 9 ? row.eco : row.slot));
        return {...row, tags};
    };
}

// Prefix lengths, suffix flags and arithmetic block lengths are stored as
// four byte planes. Literal SAN may make the final four-byte group partial.
function unstripe(bytes) {
    const out = new Uint8Array(bytes.length);
    let at = 0;
    for (let i = 0; i < 4; i++) {
        for (let j = i; j < out.length; j += 4) out[j] = bytes[at++];
    }
    return out;
}

function parseMovePage(page, count, interval) {
    const payload = new Reader(page);
    const control = new Reader(unxz(payload.section()));
    const lengths = unstripe(control.read(4 * Math.ceil(count / interval)));
    const rows = unstripe(control.bytes.subarray(control.at));
    const blocks = [];
    for (let i = 0; i < lengths.length; i += 4) {
        const length = word(lengths, i);
        check(length > 0);
        blocks.push(payload.read(length));
    }
    payload.finish();
    const offsets = [0];
    let at = 0;
    for (let i = 0; i < count; i++) {
        check(at + 4 <= rows.length);
        const row = word(rows, at);
        at += 4 + ((row & 65535) === 65535 ? row >>> 16 : 0);
        offsets.push(at);
    }
    check(at === rows.length);
    return (slot, weights) => {
        const b = Math.floor(slot / interval);
        const part = rows.subarray(offsets[b * interval], offsets[slot + 1]);
        return san(weights, part, blocks[b]);
    };
}

function render(row, moves) {
    if (row.style === 255) return row.data.slice();
    const tokens = moves.length ? split(moves, 32) : [];
    const parts = [];
    if (row.style === 254) {
        const spans = split(row.data, 0);
        check(spans.length === tokens.length + 1, "PGN template mismatch");
        parts.push(spans[0]);
        tokens.forEach((move, i) => parts.push(move, spans[i+1]));
        return join(parts);
    }

    const nl = row.style & 1 ? crlf : lf;
    row.tags.forEach((tag, i) => parts.push(prefix[i], tag, tail, nl));
    parts.push(nl);
    let length = 0;
    for (let i = 0; i < tokens.length; i += 2) {
        if (length >= 72) {
            parts.push(nl);
            length = 0;
        }
        if (length) {
            parts.push(space);
            length++;
        }
        const number = ascii((i / 2 + 1) + ".");
        parts.push(number, tokens[i]);
        length += number.length + tokens[i].length;
        if (i + 1 < tokens.length) {
            parts.push(space, tokens[i+1]);
            length += 1 + tokens[i+1].length;
        }
    }
    parts.push(space, space, row.tags[6], nl);
    if (row.style & 2) parts.push(nl);
    return join(parts);
}

let ready;
export class JDM {
    #source;
    #cache = new Map();
    #directory = [];
    #byName = new Map();
    #total = 0;
    #moves;
    #weights;
    #interval;
    #first;
    #read = 0;

    /** Input may be a File, Blob, Uint8Array or ArrayBuffer. */
    static async open(input, { wasm } = {}) {
        check(globalThis.crypto?.subtle, "JDM requires a secure context with Web Crypto");
        if (input instanceof ArrayBuffer) input = new Uint8Array(input);
        check(input instanceof Uint8Array || input instanceof Blob, "Expected a file or bytes");
        const size = input instanceof Uint8Array ? input.length : input.size;
        check(size >= 40 && size <= 576 * 1024 * 1024, "Invalid JDI3 archive size");
        const archive = new JDM();
        archive.#source = input;
        const head = await archive.#slice(0, 40);
        check(word(head) === 0x3349444a, "Expected an indexed JDI3 archive");
        const index = await archive.#slice(40, word(head, 36));
        await validate(index, head.subarray(4, 36), "index");
        ready ??= init(wasm === undefined ? undefined : {module_or_path: wasm})
            .catch(error => { ready = undefined; throw error; });
        await ready;
        archive.#loadIndex(index, size);
        return archive;
    }

    async #slice(start, size) {
        check(size <= PAGE_LIMIT, "Page exceeds 16 MiB web limit");
        const part = this.#source instanceof Uint8Array
            ? new Uint8Array(this.#source.subarray(start, start + size))
            : new Uint8Array(await this.#source.slice(start, start + size).arrayBuffer());
        check(part.length === size, "Truncated JDI3 archive");
        this.#read += size;
        return part;
    }

    #loadIndex(index, size) {
        const data = new Reader(unxz(index));
        const [interval, distinct, files] = JSON.parse(
            new TextDecoder("utf-8", {fatal: true}).decode(data.section()));
        check([1,4,8,16,32,64,128].includes(interval));
        check(Number.isSafeInteger(distinct) && distinct >= 0 && Array.isArray(files));
        this.#interval = interval;
        this.#moves = distinct;
        this.#weights = data.section();
        check(this.#weights.length === (distinct ? 6144 : 0));
        this.files = Object.freeze(files.map(([name, count, length, sha256]) => {
            check(typeof name === "string" && !this.#byName.has(name));
            check(Number.isSafeInteger(count) && count >= 0 && Number.isSafeInteger(length) && length >= 0);
            check(typeof sha256 === "string" && /^[a-f0-9]{64}$/.test(sha256));
            this.#byName.set(name, {base: this.#total, count});
            this.#total += count;
            return Object.freeze({name, count, size: length, sha256});
        }));
        check(this.#total <= 1_000_000 && this.#moves <= this.#total);
        this.#first = Math.ceil(this.#total / HEADERS);
        const pages = this.#first + Math.ceil(distinct / MOVES);
        let start = 40 + index.length;
        for (let i = 0; i < pages; i++) {
            const length = word(data.read(4));
            this.#directory.push({start, length, digest: data.read(16)});
            start += length;
        }
        data.finish();
        check(start === size, "Truncated archive or trailing bytes");
    }

    get bytesRead() { return this.#read; }

    async #readPage(i) {
        const {start, length, digest} = this.#directory[i];
        const data = await this.#slice(start, length);
        await validate(data, digest, "page " + i);
        if (i < this.#first) {
            return parseHeaderPage(data, Math.min(HEADERS, this.#total - i*HEADERS), this.#moves);
        }
        const count = Math.min(MOVES, this.#moves - (i - this.#first) * MOVES);
        return parseMovePage(data, count, this.#interval);
    }

    #page(i) {
        check(this.#source, "JDM reader is closed");
        let pending = this.#cache.get(i);
        if (pending) this.#cache.delete(i);
        else pending = this.#readPage(i);
        this.#cache.set(i, pending);
        if (this.#cache.size > 4) this.#cache.delete(this.#cache.keys().next().value);
        return pending;
    }

    /** Read the original PGN bytes. Numbers start at one in each file. */
    async get(name, number) {
        const file = this.#byName.get(name);
        check(file, "Unknown PGN file");
        check(Number.isSafeInteger(number) && number >= 1 && number <= file.count,
              "Game number out of range");
        const address = file.base + number - 1;
        const headers = await this.#page(Math.floor(address / HEADERS));
        const row = headers(address % HEADERS);
        if (row.style === 255) return render(row);
        const movePage = await this.#page(this.#first + Math.floor(row.id / MOVES));
        return render(row, movePage(row.id % MOVES, this.#weights));
    }

    close() {
        this.#cache.clear();
        this.#source = null;
    }
}
