// A hosted runner may launch .lnk files outside the test environment.
// Start the resolved target directly there and discover the endpoint over HTTP.
const {execFileSync,spawnSync} = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("playwright-core");

module.exports = async function connect(env, start) {
  const home = env.DEPDF_TEST_HOME;
  const profile = path.join(home,"DePDF.Desktop","Profile");
  const portFile = path.join(profile,"EBWebView","DevToolsActivePort");
  fs.rmSync(portFile,{force:true});
  // Elevated WebView2 ignores WEBVIEW2_* variables. Limit the documented
  // machine override to this app on disposable GitHub-hosted Windows VMs.
  const key = "HKLM\\Software\\Policies\\Microsoft\\Edge\\WebView2\\AdditionalBrowserArguments";
  const configured=[];
  try {
    if(process.env.GITHUB_ACTIONS==="true" && process.env.RUNNER_ENVIRONMENT==="github-hosted"){
      for(const id of ["DePDF.Test."+path.basename(home),"DePDF.exe"]){
        if(spawnSync("reg.exe",["query",key,"/v",id]).status!==1)
          throw Error("Cannot safely configure test-only WebView2 arguments");
        execFileSync("reg.exe",["add",key,"/v",id,"/t","REG_SZ","/d","--remote-debugging-port=0"]);
        configured.push(id);
      }
    }
    return await connectToWindow(start(),home,profile,portFile);
  } finally {
    for(const id of configured) execFileSync("reg.exe",["delete",key,"/v",id,"/f"]);
  }
};

async function connectToWindow(app,home,profile,portFile) {
  let port;
  const deadline = Date.now()+90000;
  while (Date.now()<deadline && app.exitCode===null) {
    if (!port) {
      // WebView2 briefly holds an exclusive lock while publishing its endpoint.
      try {
        const line = fs.readFileSync(portFile,"utf8").split(/\r?\n/)[0];
        if (/^\d{1,5}$/.test(line) && Number(line) <= 65535) port = Number(line);
      } catch (error) {
        if (!["ENOENT","EBUSY"].includes(error.code)) throw error;
      }
    }
    if (port) {
      const url = "http://127.0.0.1:"+port;
      const info = await fetch(url+"/json/version",{signal:AbortSignal.timeout(2000)})
        .then(res=>res.json()).catch(()=>null);
      if (info?.webSocketDebuggerUrl) {
        try {
          return await chromium.connectOverCDP(info.webSocketDebuggerUrl, {timeout:60000});
        } catch (error) {
          if (Date.now() >= deadline || !/ECONNRESET|ECONNREFUSED|disconnected/i.test(error.message)) throw error;
          port = undefined;
        }
      }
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
