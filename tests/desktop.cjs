const {spawn,execFileSync}=require("node:child_process");
const fs=require("node:fs"), path=require("node:path"), assert=require("node:assert/strict");
const connect=require("./desktop-cdp.cjs");
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const home=fs.mkdtempSync(path.resolve(process.env.GITHUB_ACTIONS==="true"?process.env.LOCALAPPDATA:"build","desktop test "));
const env={...process.env,DEPDF_TEST_HOME:home,WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS:"--remote-debugging-port=0"};
const setup=path.resolve("dist/DePDF-Setup.exe");
const dir=path.join(home,"Custom Folder/DePDF Desktop");
const exe=path.join(dir,"DePDF.exe");
const ps=script=>execFileSync("powershell.exe",["-NoProfile","-Command",script],{env,encoding:"utf8"});
const install=arg=>execFileSync(setup,[arg],{env,timeout:240000});
let launches=0;
const output=path.join(home,"exports");
const py=code=>execFileSync(path.resolve("dist/desktop/runtime/python.exe"),["-I","-B","-c",code]);
async function wait(fn,n=300){
  for(let i=0;i<n;i++){try{const v=await fn();if(v)return v}catch{} await sleep(100)}
  throw Error("Timeout "+fn);
}
let app, browser, page;
function launch(args){
  if(!args.length){
    const link=path.join(home,launches++?"Programs":"Desktop","DePDF.lnk");
    if(process.env.GITHUB_ACTIONS==="true"){
      const target=ps("(New-Object -ComObject WScript.Shell).CreateShortcut('"+link.replaceAll("'","''")+"').TargetPath").trim();
      assert.equal(target.toLowerCase(),exe.toLowerCase());
      return spawn(target,[],{env,stdio:"ignore"});
    }
    const pid=Number(ps("(Start-Process -FilePath '"+link.replaceAll("'","''")+"' -PassThru).Id"));
    assert.ok(pid>0);
    return {pid,get exitCode(){try{process.kill(pid,0);return null}catch{return 0}}};
  }
  return spawn(exe,args,{env,stdio:"ignore"});
}
async function start(args=[]){
  fs.rmSync(path.join(home,"exit-test"),{force:true});
  browser=await connect(env,()=>app=launch(args));
  page=await wait(()=>browser.contexts()[0].pages()[0]);
  page.setDefaultTimeout(30000);
  page.on('pageerror',e=>console.log(e.message));
  await page.waitForSelector("#app:not([hidden])",{timeout:60000});
  const mode=await page.locator("html").getAttribute("data-engine");
  console.log("engine",mode);
  if(await page.isVisible("#md-ok")) await page.evaluate(()=>{let b=document.querySelector("#md-ok");b.disabled=false;b.click()});
  assert.equal(mode,args.length?"wasm":"windows");
}
async function close(){
  fs.writeFileSync(path.join(home,"exit-test"),"");
  if(browser) await browser.close();
  if(app && app.exitCode===null){
    execFileSync("powershell.exe",["-NoProfile","-Command","(Get-Process -Id "+app.pid+").CloseMainWindow()"]);
    await wait(()=>app.exitCode!==null,120);
  }
}
async function run(){
  console.log(home);
  install("--test");
  console.log("Installed");
  const jobs=path.join(home,"DePDF/jobs-v1");
  function tree(){
    // Hosted Windows may also attach a console host to a no-window process.
    const script="import psutil,json,os; p=psutil.Process("+app.pid+"); "+
      "h=next(c for c in p.children() if c.name().lower()=='python.exe'); "+
      "w,=[c for c in h.children() if c.name().lower()=='python.exe' and os.path.samefile(c.exe(),h.exe())]; "+
      "print(json.dumps([h.pid,w.pid]))";
    return [...JSON.parse(execFileSync(process.env.DEPDF_PYTHON||"python",["-c",script])),Number(fs.readFileSync(path.join(home,"port"),"utf8"))];
  }
  async function stopped([host,worker,port]){
    await wait(()=>[host,worker].every(id=>{try{process.kill(id,0);return false}catch{return true}}));
    await assert.rejects(fetch("http://127.0.0.1:"+port));
  }
  fs.writeFileSync(path.join(dir,"keep.pdf"),"unrelated");
  await start();
  const buffer=py("import pymupdf as f,sys;d=f.open();d.new_page().insert_text((50,100),'Example');sys.stdout.buffer.write(d.tobytes(encryption=f.PDF_ENCRYPT_AES_256,user_pw='test',owner_pw='owner'))");
  const open=()=>page.locator("#file-input").setInputFiles({name:"test.pdf",mimeType:"application/pdf",buffer});
  await open();
  for(const password of ["","wrong","test"]){
    await page.fill("#mp-input",password);await page.click("#mp-ok");
    if(password!=="test") await page.waitForFunction(p=>document.querySelector("#mp-err").textContent.includes(p),password?"Wrong":"Enter");
  }
  await page.waitForFunction(()=>document.querySelector("#prev-img").naturalWidth>0);
  await page.waitForFunction(()=>!document.querySelector("#btn-analyze").disabled);
  console.log("preview passed");
  const click=id=>page.evaluate(id=>document.querySelector("#"+id).click(),id);
  await click("btn-analyze");
  await page.waitForSelector("#modal-analysis:not([hidden])");
  await click("an-clean");
  fs.writeFileSync(path.join(home,"cancel"),"");
  await click("nm-save"); await sleep(500);
  assert.ok(await page.isVisible("#modal-name"));
  fs.unlinkSync(path.join(home,"cancel"));
  for(const suffix of ["clean","unlocked","clean (2)"]){
    if(suffix!=="clean") await click(suffix==="unlocked"?"btn-unlock":"btn-clean");
    await page.click("#nm-save");
    const file=path.join(output,"test_"+suffix+".pdf");
    await wait(()=>fs.existsSync(file),150);
    py("import pymupdf as f; d=f.open("+JSON.stringify(file)+");assert not d.needs_pass and len(d)==1 and 'Example' in d[0].get_text()");
    console.log("verified",suffix);
    await sleep(300);
  }
  await page.evaluate(()=>localStorage.setItem("restart","yes"));
  const first=tree();
  assert.equal((await fetch("http://127.0.0.1:"+first[2])).status,403);
  execFileSync(exe,[],{env,timeout:30000});
  assert.deepEqual(tree(),first);
  await close();
  await stopped(first);
  assert.deepEqual(fs.readdirSync(jobs),[]);
  const old=fs.readFileSync(exe);
  fs.writeFileSync(path.join(home,"fail"),"");
  assert.throws(()=>install("--update"));
  fs.unlinkSync(path.join(home,"fail"));
  assert.deepEqual(fs.readFileSync(exe),old);
  install("--update");
  console.log("rollback and upgrade");
  await start();
  assert.equal(await page.evaluate(()=>localStorage.getItem("restart")),"yes");
  await open();
  await page.waitForFunction(()=>document.querySelector("#prev-img").naturalWidth>0);
  await click("m-settings");
  await page.waitForFunction(()=>!document.querySelector("#uc-clear").disabled);
  await click("uc-clear"); await page.click("#mc-ok");
  await page.waitForFunction(()=>document.querySelector("#uc-clear").disabled);
  console.log("forgot copies");
  const second=tree();
  process.kill(second[0]);
  await stopped(second);
  console.log("host crash containment");
  await close();
  await start();
  assert.equal(fs.readdirSync(jobs).length,1);
  const third=tree();
  const plain=py("import pymupdf as f,sys;d=f.open();d.new_page().insert_text((50,100),'Example');sys.stdout.buffer.write(d.tobytes())");
  await page.locator("#batch-input").setInputFiles([plain,buffer].map(buffer=>({name:"mixed.pdf",mimeType:"application/pdf",buffer})));
  await page.fill("#bpw-all","test"); await page.click("#bpw-ok");
  await page.waitForSelector("#modal-bpw",{state:"hidden"});
  await page.locator("#batch-list li").first().click();
  await page.waitForFunction(()=>document.querySelector("#prev-img").naturalWidth>0 && !document.querySelector("#bubble").disabled);
  await page.evaluate(()=>{document.querySelector("#custom-text").value="Example"});
  await click("viewer-back");
  await page.waitForFunction(()=>document.querySelector("#batch-list").innerText.includes("Custom options"));
  await click("o-analyze");
  await page.waitForSelector("#modal-analysis:not([hidden])");
  await click("an-clean");
  await page.click("#nm-save");
  await page.waitForSelector("#modal-confirm:not([hidden])");
  for(const [i,name] of ["mixed_clean.pdf","mixed_clean_2.pdf"].entries()){
    const file=path.join(output,name);
    const text=py("import pymupdf as f;d=f.open("+JSON.stringify(file)+");print(d[0].get_text())").toString();
    assert.equal(text.includes("Example"),i===1);
  }
  console.log("mixed batch with per-file options verified");
  await click("mc-ok");
  const big=py("import pymupdf as f,sys; d=f.open();d.new_page().insert_text((50,100),'Example');[d.new_page().insert_text((50,100),'Example') for i in range(110)];sys.stdout.buffer.write(d.tobytes())");
  await page.locator("#file-input").setInputFiles({name:"big.pdf",mimeType:"application/pdf",buffer:big});
  await page.waitForFunction(()=>document.querySelector("#prev-img").naturalWidth>0);
  await page.waitForFunction(()=>!document.querySelector("#btn-clean").disabled);
  await click("btn-clean");
  await page.waitForSelector("#nm-save");
  // Keep the test worker busy until shutdown, even on a fast runner. Only
  // suspend the verified child of this test's private Python host.
  const workerControl=action=>execFileSync(process.env.DEPDF_PYTHON||"python",["-c",
    "import psutil,sys,os; w=psutil.Process(int(sys.argv[1])); h=w.parent(); "+
    "assert h.pid==int(sys.argv[2]) and h.ppid()==int(sys.argv[3]) and os.path.samefile(w.exe(),sys.argv[4]); "+
    "w."+action+"()",String(third[1]),String(third[0]),String(app.pid),path.join(dir,"runtime/python.exe")]);
  await page.waitForLoadState("networkidle");
  workerControl("suspend");
  try {
    const busy=page.waitForResponse(async r=>r.url().endsWith("/api/v1/status") &&
      r.request().method()==="POST" && r.ok() && (await r.json()).busy);
    await Promise.all([busy,page.click("#nm-save")]);
    await close();
  } finally {
    if(app.exitCode===null) workerControl("resume");
  }
  await stopped(third);
  assert.ok(!fs.existsSync(path.join(output,"big_clean.pdf")));
  assert.deepEqual(fs.readdirSync(jobs),[]);
  console.log("shutdown during clean");
  await start(["--fallback"]);
  await close();
  execFileSync(path.join(dir,"Remove.exe"),["--uninstall"],{env,stdio:"ignore"});
  await wait(()=>!fs.existsSync(path.join(home,"Programs/DePDF.lnk")) && !fs.existsSync(path.join(home,"DePDF.Desktop/Profile")),600);
  assert.equal(fs.readFileSync(path.join(dir,"keep.pdf"),"utf8"),"unrelated");
  assert.ok(!fs.existsSync(exe));
  assert.deepEqual(fs.readdirSync(path.dirname(dir)),["DePDF Desktop"]);
  console.log("Uninstalled");
}
run().catch(async e=>{
  console.error(e.message);

  if(fs.existsSync(path.join(home,"errors.txt"))) console.log(fs.readFileSync(path.join(home,"errors.txt"),"utf8"));
  process.exitCode=1;
}).finally(close);


