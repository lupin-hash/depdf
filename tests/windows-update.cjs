/* Use an isolated install and serve the actual signed release over a test-only loopback feed. */
const { spawn, execFileSync } = require("node:child_process");
const { once } = require("node:events");
const fs = require("node:fs"), path = require("node:path"), http = require("node:http");
const assert = require("node:assert/strict");
const connect = require("./desktop-cdp.cjs");
const home = fs.mkdtempSync(path.resolve(process.env.GITHUB_ACTIONS==="true"?process.env.LOCALAPPDATA:"build","update test "));
const dir = path.join(home,"Custom Folder","DePDF Desktop");
const app = path.join(dir,"DePDF.exe");
const profile = path.join(home,"DePDF.Desktop");
const staged = path.join(profile,"Update.exe");
const env = { ...process.env, DEPDF_TEST_HOME:home, WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS:"--remote-debugging-port=0" };
delete env.DEPDF_UPDATE_KEY;
delete env.JAVA_HOME; delete env.ANDROID_HOME; delete env.DEPDF_PYTHON;
env.PATH = process.env.SystemRoot+"\\System32;"+process.env.SystemRoot;
const bytes=fs.readFileSync("dist/DePDF-Setup.exe"), manifest=fs.readFileSync("dist/desktop.txt","utf8");
const version=manifest.split(" ")[0];
let resumed=false, retried=false;
let mode="invalid", downloads=0, checks=0, proc, browser;
const server=http.createServer((req,res)=>{
  if(req.url==="/desktop.txt"){
    checks++;
    res.end(mode==="invalid"?manifest.slice(0,-8)+"tampered":manifest);
  } else if(req.url==="/DePDF-Setup.exe"){
    downloads++;
    if(mode==="corrupt") return res.end(Buffer.from("corrupt installer"));
    if(mode==="interrupt"){
      res.writeHead(200,{"Content-Length":bytes.length});
      res.write(bytes.subarray(0,1048576));
      return; // Simulate closing the app during a download.
    }
    const start=Number(req.headers.range?.match(/^bytes=(\d+)-$/)?.[1]);
    if(start===1048576){
      resumed=true;
      if(!retried){retried=true;res.writeHead(503);return res.end();}
      res.writeHead(206,{"Content-Range":"bytes "+start+"-"+(bytes.length-1)+"/"+bytes.length});
      return res.end(bytes.subarray(start));
    }
    res.end(bytes);
  } else res.writeHead(404).end();
});
const delay=ms=>new Promise(r=>setTimeout(r,ms));
async function wait(fn,timeout=120000){
  const end=Date.now()+timeout;
  while(Date.now()<end){if(fn())return;await delay(200);}
  throw Error("Timeout "+fn);
}
function ps(script){return execFileSync("powershell.exe",["-NoProfile","-Command",script],{encoding:"utf8"}).trim()}
function installedVersion(){
  return ps("[Reflection.AssemblyName]::GetAssemblyName('"+app.replaceAll("'","''")+"').Version.ToString()");
}
async function launch(){
  fs.rmSync(path.join(home,"exit-test"),{force:true});
  browser=await connect(env,()=>proc=spawn(app,[],{env,stdio:"ignore"}));
  await wait(()=>browser.contexts()[0]?.pages().length);
  const page=browser.contexts()[0].pages()[0];
  await page.waitForSelector('html[data-engine] #app:not([hidden])',{timeout:240000});
  const engine=await page.locator("html").getAttribute("data-engine");
  assert.ok(["windows","wasm"].includes(engine));
  console.log("App ready",engine);
  if(await page.isVisible("#md-ok")) await page.evaluate(()=>{let b=document.querySelector("#md-ok");b.disabled=false;b.click()});
  return page;
}
async function close(){
  fs.writeFileSync(path.join(home,"exit-test"),"");
  if(browser) {await browser.close();browser=null}
  if(proc && proc.exitCode===null){
    ps("if(!(Get-Process -Id "+proc.pid+").CloseMainWindow()){exit 1}");
    await wait(()=>proc.exitCode!==null);
  }
}
async function main(){
  server.listen(0,"127.0.0.1");await once(server,"listening");
  env.DEPDF_TEST_PORT=String(server.address().port);
  console.log("Isolated Windows profile",home);
  execFileSync(path.resolve("build/exe/previous.exe"),["--test"],{env,timeout:300000});
  const initial=installedVersion();
  assert.notEqual(initial,version);
  fs.writeFileSync(path.join(dir,"unrelated.pdf"),"preserve");
  await launch();await wait(()=>checks===1); await delay(800);
  assert.equal(downloads,0);await close();
  console.log("Invalid signature rejected before download");
  mode="corrupt";
  const prompt=await launch();
  await prompt.click("#du-later");
  await prompt.waitForSelector("#upd-top");
  assert.equal(downloads,0);
  assert.ok(await prompt.evaluate(()=>{
    const rect=id=>document.querySelector(id).getBoundingClientRect();
    const top=rect("#upd-top");
    return top.top>=rect("#m-settings").bottom && Math.abs(top.width-rect(".menu").width)<2;
  }));
  console.log("Later deferred download and displayed full-width update action");
  await prompt.click("#upd-top");await wait(()=>downloads===1);await delay(800);await close();
  assert.ok(!fs.existsSync(staged));assert.equal(installedVersion(),initial);
  console.log("Corrupt download rejected");
  mode="interrupt";await (await launch()).click("#du-now");
  const partial=path.join(profile,"Update-"+manifest.split(" ")[1]+".part");
  await wait(()=>fs.existsSync(partial)&&fs.statSync(partial).size===1048576);
  await close();
  assert.ok(!fs.existsSync(staged));
  console.log("Partial download retained without installation");
  mode="valid";const valid=await launch();await valid.click("#du-now");await wait(()=>fs.existsSync(staged)&&fs.statSync(staged).size===bytes.length);
  assert.ok(resumed && retried); assert.equal(installedVersion(),initial);
  await valid.waitForFunction(()=>document.querySelector("#upd-top-title").textContent==="Exit and install");
  await valid.click("#upd-top").catch(e=>{if(!valid.isClosed())throw e;});
  await wait(()=>proc.exitCode!==null);
  await close();
  const reg="HKCU:\\Software\\DePDFTests\\DePDF.Test."+path.basename(home);
  await wait(()=>ps("(Get-ItemProperty -LiteralPath '"+reg+"' -Name DisplayVersion).DisplayVersion")===version,300000);
  assert.equal(installedVersion(),version);
  console.log("Updated on close",initial,"to",version);
  server.close();
  await launch();await close();
  console.log("Relaunch with unavailable update feed and restricted PATH passed");
}
main().catch(e=>{console.error(e.message);process.exitCode=1}).finally(async()=>{
  server.close();
  await close();
  if(fs.existsSync(path.join(dir,"Remove.exe"))){
    execFileSync(path.join(dir,"Remove.exe"),["--uninstall"],{env,stdio:"ignore"});
    await wait(()=>!fs.existsSync(app)&&!fs.existsSync(path.join(home,"Programs","DePDF.lnk")));
    assert.equal(fs.readFileSync(path.join(dir,"unrelated.pdf"),"utf8"),"preserve");
    console.log("Uninstalled and retained unrelated PDF");
  }
});
