// Run the shipped worker handlers with local asset loading and no browser cache.
const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { createInterface } = require("node:readline");
const root = path.resolve(__dirname, "../www");
const runtime = path.join(root, "vendor/pyodide");
const bundle = require(path.join(runtime, "pyodide.js"));
const self = { location: pathToFileURL(path.join(root, "worker.js")), postMessage() {} };
const { handlers, evaluate } = new Function("self", "importScripts", "loadPyodide", "fetch",
  fs.readFileSync(path.join(root, "worker.js"), "utf8") +
  "\nreturn {handlers, evaluate: code => py.runPython(code)}")(
    self, () => {}, () => bundle.loadPyodide({ indexURL: runtime + path.sep, stdout() {}, stderr() {} }),
    async url => new Response(fs.readFileSync(new URL(url)))
  );
const send = data => process.stdout.write(JSON.stringify(data) + "\n");
async function main() {
  const { version } = await handlers.init();
  evaluate(fs.readFileSync(path.join(__dirname, "phases.py"), "utf8"));
  send({ version, node: process.version, pyodide: bundle.version, python: evaluate("sys.version") });
  for await (const line of createInterface({input: process.stdin})) {
    const { source, dest, job } = JSON.parse(line);
    let start = performance.now();
    const result = {};
    if (source) {
      const buffer = Uint8Array.from(fs.readFileSync(source)).buffer;
      handlers.put({path: job.input, buffer});
    }
    result.put = (performance.now() - start) / 1000;
    evaluate("times.clear()");
    start = performance.now();
    const { report } = handlers.job({job});
    result.process = (performance.now() - start) / 1000;
    result.phases = JSON.parse(evaluate("json.dumps(times)"));
    start = performance.now();
    const { buffer } = handlers.get({path: job.output, discard: job.kind === "clean"});
    handlers.rm({paths: [job.input]});
    result.get = (performance.now() - start) / 1000;
    start = performance.now();
    fs.writeFileSync(dest, new Uint8Array(buffer), {flag:"wx"});
    result.save = (performance.now() - start) / 1000;
    send({...result, report, peak: process.resourceUsage().maxRSS * 1024});
  }
}
main().catch(error => { console.error(error.name); process.exitCode = 1; });
