// A hosted runner may launch .lnk files outside the test environment.
// Start the resolved target directly there and discover the endpoint over HTTP.
const {execFileSync} = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("playwright-core");

module.exports = async function connect(env, start) {
  const home = env.DEPDF_TEST_HOME;
  const profile = path.join(home,"DePDF.Desktop","Profile");
  const portFile = path.join(profile,"EBWebView","DevToolsActivePort");
  fs.rmSync(portFile,{force:true});
  let port;
  const app = start();
  const deadline = Date.now()+90000;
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
  if(process.env.GITHUB_ACTIONS==="true" && app.exitCode===null){
    console.error("Profile entries",fs.existsSync(profile)?fs.readdirSync(profile):[]);
    console.error(execFileSync("powershell.exe",["-NoProfile","-Command",`
      Get-Process -Id ${app.pid} | Format-List MainWindowTitle,Responding,SessionId
      Get-CimInstance Win32_Process -Filter "Name='msedgewebview2.exe'" | ForEach-Object {
        [pscustomobject]@{ PID=$_.ProcessId; Parent=$_.ParentProcessId;
          DebugPort=[regex]::Match($_.CommandLine,'--remote-debugging-port=[0-9]+').Value;
          Type=[regex]::Match($_.CommandLine,'--type=[a-z-]+').Value }
      } | Format-Table
      Get-ItemProperty 'HKLM:\\SOFTWARE\\Policies\\Microsoft\\Edge' -Name RemoteDebuggingAllowed -ErrorAction SilentlyContinue | Select-Object RemoteDebuggingAllowed
      exit 0`],{encoding:"utf8"}));
  }
  throw Error("WebView2 not ready. Exit="+app.exitCode+
    " host="+fs.existsSync(path.join(home,"port"))+" profile="+fs.existsSync(profile));
};
