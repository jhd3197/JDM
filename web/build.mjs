// Build from web/ with the same Rust toolchain that owns the WASM target.
import {spawnSync} from "node:child_process";
import {copyFileSync, readFileSync} from "node:fs";
import {homedir} from "node:os";
import {resolve} from "node:path";

const env = {...process.env};
const roots = [homedir(), process.env.CARGO_HOME, resolve("..")].filter(Boolean);
const remap = roots.map(path => "--remap-path-prefix=" + path + "=/source");
env.CARGO_ENCODED_RUSTFLAGS = [...remap].join("\x1f");

function run(command,args) {
    const result = spawnSync(command,args,{env,stdio:"inherit"});
    if (result.error) throw result.error;
    if (result.status !== 0) process.exit(result.status ?? 1);
}

run("cargo",["build","--locked","--release","--target","wasm32-unknown-unknown"]);
run("wasm-bindgen",["--target","web","--out-name","core","--out-dir","dist",
    "target/wasm32-unknown-unknown/release/jdm_web.wasm"]);
const binary=readFileSync("dist/core_bg.wasm");
for(const path of roots) {
    if (path.length > 3 && binary.includes(path)) throw new Error("Local build path found in module");
}
copyFileSync("jdm.js","dist/jdm.js");
