// Run "node test.mjs [archive.jdm path/to/pgn-directory [sample-count]]".
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {join} from "node:path";
import {createHash} from "node:crypto";
import {JDM} from "./dist/jdm.js";

const fixture = JSON.parse(readFileSync(new URL("fixture.json",import.meta.url)));
const bytes = Buffer.from(fixture.archive, "base64");
const wasm = readFileSync(new URL("dist/core_bg.wasm",import.meta.url));

for (const input of [bytes, new Blob([bytes]), Uint8Array.from(bytes).buffer]) {
    const db = await JDM.open(input,{wasm});
    assert.equal(db.files.length,3);
    for(const {name,count} of db.files) {
        const rows = fixture.expected[name];
        assert.equal(rows.length,count);
        const games = await Promise.all(rows.map((_,i)=>db.get(name,i+1)));
        games.forEach((game,i)=>assert.deepEqual(Buffer.from(game),Buffer.from(rows[i],"base64")));
        await assert.rejects(db.get(name,0),/range/);
        await assert.rejects(db.get(name,count+1),/range/);
    }
    await assert.rejects(db.get("Unknown.pgn",1),/Unknown/);
    db.close();
    await assert.rejects(db.get("Mixed.pgn",1),/closed/);
}

function damaged(at) {
    const data=Buffer.from(bytes);
    data[at]^=1;
    return data;
}
await assert.rejects(JDM.open(damaged(0)), /JDI3/);
await assert.rejects(JDM.open(damaged(5)), /index/);
await assert.rejects(JDM.open(bytes.subarray(0,-1)), /Truncated/);
for(const i of [40+bytes.readUInt32LE(36),bytes.length-1]) {
    const db=await JDM.open(damaged(i));
    await assert.rejects(db.get("Mixed.pgn",1), /Damaged JDI3 page/);
    db.close();
}
console.log("Synthetic JDI3 record, template, binary data, bounds and integrity tests passed.");

const [archive, folder, sampleCount="250"]=process.argv.slice(2);
if (archive) {
    const data=readFileSync(archive);
    const db=await JDM.open(new Blob([data]));
    const records = new Map();
    let total=0;
    const check=async (name,number)=>{
        const got=await db.get(name,number);
        const expected=records.get(name)[number-1];
        assert.deepEqual(Buffer.from(got),expected,name+" #"+number);
    };
    for (const file of db.files) {
        assert.equal(file.name, file.name.split(/[\\/]/).pop());
        const src=readFileSync(join(folder,file.name));
        assert.equal(src.length,file.size);
        assert.equal(createHash("sha256").update(src).digest("hex"),file.sha256);
        const slices=[];
        const text=src.toString("latin1");
        const starts=Array.from(text.matchAll(/^\[Event /gm),m=>m.index);
        if (src.length) starts[0]=0;
        starts.push(src.length);
        for(let i=1;i<starts.length;i++) slices.push(src.subarray(starts[i-1],starts[i]));
        records.set(file.name,slices);
        assert.equal(file.count,slices.length);
        if (file.count) {
            await check(file.name,1);
            await check(file.name,file.count);
        }
        total+=file.count;
    }
    let seed=3197;
    const start=performance.now();
    for(let i=0;i<Number(sampleCount);i++) {
        seed=(Math.imul(seed,1664525)+1013904223)>>>0;
        let address=seed%total;
        for(const file of db.files) {
            if (address<file.count) {
                await check(file.name,address+1);
                break;
            }
            address-=file.count;
        }
    }
    console.log("Verified both ends of each nonempty file in",db.files.length,"files and",
        sampleCount,"random reads across",total,"records in",Math.round(performance.now()-start),"ms");
    db.close();
}
