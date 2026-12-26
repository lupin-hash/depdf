const { test } = require("node:test");
const assert = require("node:assert/strict");
const { spawn, execFileSync } = require("node:child_process");
const { once } = require("node:events");
const { chromium } = require("playwright-core");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const python = process.env.DEPDF_PYTHON || "python";
for (const mode of ["local Windows engine", "forced worker fallback", "missing native dependencies"]) {
  const native = mode === "local Windows engine";
  const missing = mode === "missing native dependencies";
  test(mode, {timeout: 120000}, async t => {
    const base = fs.mkdtempSync(path.join(os.tmpdir(), "depdf-host-"));
    const host = spawn(python, ["-I", ...(missing ? ["-S"] : []), "windows/host.py", "--no-browser", "--port", "0", ...(native || missing ? [] : ["--fallback"])],
      {env:{...process.env, LOCALAPPDATA:base}, stdio:["ignore", "pipe", "inherit"]});
    t.after(async () => {
      if (host.exitCode === null) { host.kill(); await once(host, "exit"); }
      fs.rmSync(base, {recursive:true, force:true, maxRetries:5});
    });
    const url = String((await once(host.stdout, "data"))[0]).trim();
    assert.equal((await fetch(url + "/api/v1/init", { method:"POST" })).status, 403);
    const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH});
    try {
      const page = await browser.newPage();
      await page.route("**/*", route => new URL(route.request().url()).origin === url
        ? route.continue() : route.abort());
      await page.route("**/windows-backend.js", async route => {
        const response = await route.fetch();
        await route.fulfill({response, body: await response.text() +
          "\nconst probe=window.windowsBackend;window.windowsBackend=async()=>window.localEngine=await probe();"});
      });
      await page.route("**/app.js", async route => {
        const response = await route.fetch();
        const body = (await response.text()).replace("  loadSettings();", `
          window.batchTest = {addBatchFiles, unlockItem, snapOptions, runBatch, batch};
          window.saved = [];
          saveBlob = async (blob,name) => window.saved.push({blob,name});
          loadSettings();`);
        await route.fulfill({response,body});
      });
      await page.goto(url);
      await page.waitForSelector("#app:not([hidden])", {timeout:60000});
      assert.equal(await page.locator("html").getAttribute("data-engine"), native ? "windows" : "wasm");
      const buffer = execFileSync(python, ["-c", [
        "import pymupdf as f, sys", "d=f.open()", "p=d.new_page()", "p.insert_text((50,100),'Example')",
        "sys.stdout.buffer.write(d.tobytes(encryption=f.PDF_ENCRYPT_AES_256,user_pw='test',owner_pw='owner'))"
      ].join(";")]);
      if (native) {
        const plain = execFileSync(python, ["-c",
          "import pymupdf as f,sys;d=f.open();d.new_page().insert_text((50,100),'Example');sys.stdout.buffer.write(d.tobytes())"]);
        await page.evaluate(async inputs => {
          const {addBatchFiles, unlockItem, snapOptions, runBatch, batch} = window.batchTest;
          await addBatchFiles(inputs.map(bytes => new File([new Uint8Array(bytes)],"same.pdf",{type:"application/pdf"})));
          const locked = batch.items.find(item => item.locked);
          await unlockItem(locked, "test");
          document.querySelector("#modal-bpw").hidden = true;
          batch.items[0].opts = {...snapOptions(), customText:"Example"};
          void runBatch("_clean","Downloads","");
        }, [Array.from(plain), Array.from(buffer)]);
        await page.waitForSelector("#modal-confirm:not([hidden])");
        const saved = await page.evaluate(() => Promise.all(window.saved.map(async ({name,blob}) =>
          [name,Array.from(new Uint8Array(await blob.arrayBuffer()))])));
        assert.deepEqual(saved.map(([name])=>name), ["same_clean.pdf","same_clean_2.pdf"]);
        for (const [i, [,bytes]] of saved.entries()) {
          const text = execFileSync(python, ["-c",
            "import pymupdf as f,sys;d=f.open(stream=sys.stdin.buffer.read(),filetype='pdf');print(d[0].get_text())"],
            {input:Buffer.from(bytes)}).toString();
          assert.equal(text.includes("Example"), i === 1);
        }
        await page.locator("#mc-ok").click();
      }
      if (!native) await page.locator("#file-input").setInputFiles({name:"test.pdf", mimeType:"application/pdf", buffer});
      if (!native) await page.waitForSelector("#modal-password:not([hidden])");
      if (!native) return;
      const checks = await page.evaluate(async bytes => {
        const w = window.localEngine;
        let seq=0;
        const rpc = (cmd, data) => new Promise(resolve => {
          const id=++seq;
          w.onmessage = e => { if(e.data.id===id) resolve(e.data); };
          w.postMessage({cmd, id, ...data});
        });
        const path = "/in/source.pdf", output = "/out/test.pdf", password = "test";
        await rpc("put", {path, buffer:new Uint8Array(bytes).buffer});
        const preview = await rpc("preview", {path,password});
        const job = {kind:"clean", input:path, output, password, options:{}};
        const results = [
          (await rpc("protected",{path})).protected,
          !(await rpc("preview",{path})).ok,
          !(await rpc("preview",{path,password:"wrong"})).ok,
          preview.pages === 1 && preview.png.byteLength > 0 && preview.w > 0,
          (await rpc("words",{path,password})).json.includes("Example"),
          (await rpc("job",{job:{...job,kind:"analyze"}})).ok,
          (await rpc("job",{job})).report?.includes(output),
          (await rpc("get",{path:output,discard:true})).buffer?.byteLength > 0,
          !(await rpc("get",{path:output})).ok,
          (await rpc("job",{job:{...job,kind:"unlock"}})).ok,
          (await rpc("rm",{paths:[path,output]})).ok,
        ];
        await w.terminate();
        const next = await window.windowsBackend();
        results.push(!!next);
        await next.terminate();
        return results;
      }, Array.from(buffer));
      assert.deepEqual(checks, Array(12).fill(true));
      assert.deepEqual(fs.readdirSync(path.join(base,"DePDF","jobs-v1")), []);
    } finally { await browser.close(); }
  });
}
