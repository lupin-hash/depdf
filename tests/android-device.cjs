/* Run against a disposable emulator only. Requires a debuggable APK and Node 22+. */
const {execFileSync}=require("node:child_process");
const fs=require("node:fs"), assert=require("node:assert/strict");
const serial=process.argv[2];
assert.match(serial,/^emulator-\d+$/);
const adb=(...args)=>execFileSync(process.env.ADB||"adb",["-s",serial,...args],{encoding:"utf8",timeout:120000}).trim();
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function wait(fn,ms=120000){
  const deadline=Date.now()+ms;
  let last;
  while(Date.now()<deadline){
    try {const result=await fn();if(result)return result;}catch(e){last=e}
    await sleep(400);
  }
  throw last||Error("Timeout "+fn);
}
async function run(){
  const pkg="com.pdfcleaner.app";
  adb("shell","am","start","-W","-n",pkg+"/.MainActivity");
  const pid=await wait(()=>adb("shell","pidof",pkg));
  assert.match(pid,/^\d+$/);
  const port=adb("forward","tcp:0","localabstract:webview_devtools_remote_"+pid);
  let socket;
  try{
    const page=await wait(async()=>(await (await fetch("http://127.0.0.1:"+port+"/json/list",{signal:AbortSignal.timeout(10000)})).json())
      .find(item=>item.url.startsWith("https://appassets.androidplatform.net/") &&
        (!item.description || JSON.parse(item.description).attached !== false)));
    socket=new WebSocket(page.webSocketDebuggerUrl.replace(/^ws:\/\/[^/]+/,"ws://127.0.0.1:"+port));
    await new Promise((resolve,reject)=>{socket.onopen=resolve;socket.onerror=reject});
    let id=0;
    function evaluate(expression){
      return new Promise((resolve,reject)=>{
        const seq=++id;
        const timer=setTimeout(()=>reject(Error("WebView did not respond")),90000);
        socket.onmessage=event=>{
          const msg=JSON.parse(event.data);if(msg.id!==seq)return;
          clearTimeout(timer);
          if(msg.error||msg.result.exceptionDetails)return reject(Error("Android WebView evaluation failed"));
          resolve(msg.result.result.value);
        };
        socket.send(JSON.stringify({id:seq,method:"Runtime.evaluate",params:{expression,returnByValue:true}}));
      });
    }
    await wait(()=>evaluate("!!document.querySelector('#app:not([hidden])')"),300000);
    assert.equal(await evaluate("typeof AndroidBridge==='object' && document.documentElement.dataset.engine==='wasm'"),true);
    console.log("Android bridge and bundled WebAssembly ready");
    const fixture=fs.readFileSync(process.argv[3]).toString("base64");
    await evaluate('(()=>{const b=document.querySelector("#md-ok"); if(b){b.disabled=false;b.click()} const d=new DataTransfer();d.items.add(new File([Uint8Array.from(atob("'+fixture+'"),c=>c.charCodeAt(0))],"sample.pdf",{type:"application/pdf"}));const i=document.querySelector("#file-input");i.files=d.files;i.dispatchEvent(new Event("change"))})()');
    await wait(()=>evaluate("!!document.querySelector('#modal-password:not([hidden])')"));
    for(const pw of ["wrong","test"]){
      await evaluate('document.querySelector("#mp-input").value="'+pw+'";document.querySelector("#mp-ok").click()');
      if(pw==="wrong")await wait(()=>evaluate("document.querySelector('#mp-err').textContent.includes('Wrong')"));
    }
    await wait(()=>evaluate("document.querySelector('#prev-img').naturalWidth>0 && !document.querySelector('#btn-analyze').disabled"));
    await evaluate("document.querySelector('#btn-analyze').click()");
    await wait(()=>evaluate("!!document.querySelector('#modal-analysis:not([hidden])')"));
    console.log("Android password rejection, unlock, preview and analysis passed");
    // Use distinct bytes so the unlocked single-file cache cannot skip the dialog.
    await evaluate(`(()=>{
      document.querySelector('#modal-analysis [data-close]').click();
      const d=new DataTransfer(), bytes=Uint8Array.from(atob('${fixture}'),c=>c.charCodeAt(0));
      for(const name of ['14.-Math-Questionnaire.pdf','15.-Math-AnswerKey.pdf']){
        d.items.add(new File([bytes,'\\n% '+name],name,{type:'application/pdf'}));
      }
      const input=document.querySelector('#batch-input');
      input.files=d.files;input.dispatchEvent(new Event('change'));
    })()`);
    await wait(()=>evaluate("!!document.querySelector('#modal-bpw:not([hidden])')"));
    assert.equal(await evaluate("document.querySelector('#bpw-panel').hidden"),true);
    // Android grants clipboard reads only while our app has focus.
    console.log("Waiting for the password dialog to have clipboard focus");
    await wait(()=>evaluate("document.hasFocus()"),240000);
    await evaluate("document.querySelector('#bpw-toggle').click();AndroidBridge.copyText('14 Math Questionaire = test\\n\\n \\n15 Math Answer Key.pdf\\n\\nPassword: wrong');document.querySelector('#bpw-paste-list').click()");
    await wait(()=>evaluate("document.querySelector('#bpw-report').textContent.startsWith('2 of 2')"));
    assert.deepEqual(await evaluate("Array.from(document.querySelectorAll('.bpw-main input'), field=>field.value).sort()"),["test","wrong"]);
    console.log("Both close filename matches populated the password fields");
    await evaluate("document.querySelector('#bpw-ok').click()");
    await wait(()=>evaluate("!document.querySelector('#bpw-ok').disabled && document.querySelectorAll('.bpw-main input:disabled').length===1"));
    await wait(()=>evaluate("document.hasFocus()"),240000);
    await evaluate("AndroidBridge.copyText('test');document.querySelector('#bpw-paste').click()");
    await wait(()=>evaluate("document.querySelector('#bpw-all').value==='test'"));
    await evaluate("document.querySelector('#bpw-ok').click()");
    await wait(()=>evaluate("document.querySelector('#modal-bpw').hidden"));
    assert.equal(await evaluate("document.querySelector('#bpw-import').value.length + document.querySelector('#bpw-all').value.length"),0);
    console.log("Android native list paste, partial unlock, shared password paste and clearing passed");
  }finally{
    socket?.close();
    adb("forward","--remove","tcp:"+port);
  }
}
run().catch(e=>{console.error(e.message||"WebView connection failed");process.exitCode=1});
