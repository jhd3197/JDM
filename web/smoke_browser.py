"""Optional Chromium smoke test. Intercept all requests with local fixture files."""

import json
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent


def serve(route):
    name = route.request.url.removeprefix("https://jdm.example/")
    if name == "":
        route.fulfill(content_type="text/html", body="<title>JDM browser test</title>")
    elif name in ("core.js", "jdm.js", "core_bg.wasm"):
        mime = "application/wasm" if name.endswith(".wasm") else "text/javascript"
        route.fulfill(path=ROOT / "dist" / name, content_type=mime)
    else:
        route.abort()


def smoke_browser():
    fixture = json.loads((ROOT / "fixture.json").read_bytes())
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, timeout=15000)
        try:
            page = browser.new_page()
            page.route("**/*", serve)
            page.goto("https://jdm.example/", timeout=10000)
            n = page.evaluate(
                """async fixture => {
                const {JDM}=await import("/jdm.js");
                const bytes=Uint8Array.from(atob(fixture.archive),c=>c.charCodeAt(0));
                const archive=await JDM.open(new File([bytes],"sample.jdm"));
                let count=0;
                for(const file of archive.files) {
                    for(let i=0; i<file.count;i++) {
                        const data=await archive.get(file.name,i+1);
                        if(btoa(String.fromCharCode(...data))!==fixture.expected[file.name][i]) {
                            throw new Error("PGN mismatch");
                        }
                        count++;
                    }
                }
                archive.close();
                return count;
            }""",
                fixture,
            )
            assert n == sum(map(len, fixture["expected"].values()))
            print(browser.version, n, "records verified in Chromium")
        finally:
            browser.close()


if __name__ == "__main__":
    smoke_browser()
