// A hosted runner may launch .lnk files outside the test environment.
// Start the resolved target directly there and discover the endpoint over HTTP.
const net = require("node:net");
const {once} = require("node:events");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("playwright-core");

module.exports = async function connect(env, start) {
  const home = env.DEPDF_TEST_HOME;
  const profile = path.join(home,"DePDF.Desktop","Profile");
  const portFile = path.join(profile,"EBWebView","DevToolsActivePort");
  fs.rmSync(portFile,{force:true});
  let port;
  if (process.env.GITHUB_ACTIONS === "true") {
    const listener = net.createServer().listen(0,"127.0.0.1");
    await once(listener,"listening");
    port = listener.address().port;
    await new Promise(resolve=>listener.close(resolve));
    env.WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS =
      "--disable-gpu --remote-debugging-address=127.0.0.1 --remote-debugging-port="+port;
  }
  const app = start();
  const deadline = Date.now()+120000;
  while (Date.now()<deadline && app.exitCode===null) {
    if (!port && fs.existsSync(portFile)) port = parseInt(fs.readFileSync(portFile,"utf8"));
    if (port) {
      const url = "http://127.0.0.1:"+port;
      const info = await fetch(url+"/json/version",{signal:AbortSignal.timeout(2000)})
        .then(res=>res.json()).catch(()=>null);
      if (info?.webSocketDebuggerUrl) return chromium.connectOverCDP(url);
    }
    await new Promise(resolve=>setTimeout(resolve,250));
  }
  const errors = path.join(home,"errors.txt");
  if(fs.existsSync(errors)) console.error(fs.readFileSync(errors,"utf8"));
  throw Error("WebView2 not ready. Exit="+app.exitCode+
    " host="+fs.existsSync(path.join(home,"port"))+" profile="+fs.existsSync(profile));
};
