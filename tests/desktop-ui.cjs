const {spawn,execFileSync}=require('node:child_process'),connect=require('./desktop-cdp.cjs'),fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const home=fs.mkdtempSync(path.resolve('build','ui-test-'));
const dir=path.resolve('dist/desktop');
const env={...process.env,DEPDF_TEST_PORT:'',DEPDF_TEST_HOME:home,WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS:'--remote-debugging-port=0'};
let app,browser;
(async()=>{
  browser=await connect(env,()=>app=spawn(path.join(dir,'DePDF.exe'),[],{env,stdio:'ignore'}));
  const page=browser.contexts()[0].pages()[0];
  page.on('pageerror',e=>console.log(e.message));
  await page.waitForSelector('#app:not([hidden])',{timeout:180000});
  await page.evaluate(()=>{let b=document.querySelector('#md-ok');b.disabled=false;b.click()});
  await page.click('#m-settings');
  await page.waitForFunction(()=>document.querySelector('#app-ver').textContent.startsWith('Version'));
  await page.click('#upd-check');
  await page.waitForFunction(()=>!document.querySelector('#upd-check').disabled);
  assert.match(await page.innerText('#upd-status'),/Test feed unavailable/);
  await page.locator('.theme-chip').nth(2).click();
  await page.waitForFunction(()=>document.documentElement.dataset.theme==='dark');
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  console.log('Settings, update bridge and dark theme passed');
  await page.click('#back-btn');
  // Hold the test folder response until X has hidden the window, then run a real export.
  const py=code=>execFileSync(path.join(dir,'runtime/python.exe'),['-I','-B','-c',code]);
  const sample=py("import pymupdf as p,sys; d=p.open(); [d.new_page().insert_text((40,60),'Tray test') for i in range(12)]; sys.stdout.buffer.write(d.tobytes())");
  await page.setInputFiles('#file-input',{name:'tray.pdf',mimeType:'application/pdf',buffer:sample});
  await page.waitForFunction(()=>document.querySelector('#prev-img').naturalWidth>0 && !document.querySelector('#btn-clean').disabled);
  await page.evaluate(()=>{
    const fetchNative=window.fetch;
    window.fetch=async(url,...args)=>{
      const response=await fetchNative(url,...args);
      if(String(url).endsWith('/desktop/pick')) await new Promise(resolve=>window.resumeExport=resolve);
      return response;
    };
    document.querySelector('#btn-clean').click();
    document.querySelector('#nm-save').click();
  });
  await page.waitForFunction(()=>!!window.resumeExport);
  // Send the caption X command (WM_SYSCOMMAND / SC_CLOSE), not Task Manager's WM_CLOSE.
  execFileSync('powershell.exe',['-NoProfile','-Command',`
    Add-Type -Namespace TrayTest -Name Window -MemberDefinition '[System.Runtime.InteropServices.DllImport("user32.dll")] public static extern bool PostMessage(System.IntPtr h,int msg,int wp,int lp);'
    if(![TrayTest.Window]::PostMessage((Get-Process -Id ${app.pid}).MainWindowHandle,0x112,0xf060,0)){exit 1}
  `]);
  const visible=()=>execFileSync("powershell.exe",["-NoProfile","-Command","(Get-Process -Id "+app.pid+").MainWindowHandle.ToInt64()"]).toString().trim()!=="0";
  assert.equal(visible(),false);
  console.log("Window sent to tray");
  await page.evaluate(()=>window.resumeExport());
  const exported=path.join(home,'exports','tray_clean.pdf');
  for(let i=0;i<600 && !fs.existsSync(exported);i++) await new Promise(r=>setTimeout(r,200));
  assert.ok(fs.existsSync(exported));
  assert.equal(visible(),false);
  py("import pymupdf as p; assert len(p.open("+JSON.stringify(exported)+"))==12");
  execFileSync(path.join(dir,'DePDF.exe'),[],{env,timeout:30000});
  assert.equal(visible(),true);
  console.log('Hidden PDF export and second-launch restore passed');
  await page.reload();
  await page.waitForSelector('#app:not([hidden])',{timeout:120000});
  await page.click('#m-batch');
  const names=['Math-Questionnaire.pdf','Math-AnswerKey.pdf','Chapter.3.pdf'];
  const files=names.map((name,i)=>({name,mimeType:'application/pdf',buffer:execFileSync(path.join(dir,'runtime/python.exe'),['-I','-B','-c',
    'import pymupdf as p,sys;d=p.open();d.new_page();sys.stdout.buffer.write(d.tobytes(encryption=p.PDF_ENCRYPT_AES_256,user_pw=sys.argv[1],owner_pw="owner"))',['one-a','two.b','three:c'][i]])}));
  await page.setInputFiles('#batch-input',files);
  await page.waitForSelector('#bpw-import');
  await page.fill('#bpw-import','1.Math-Questionnaire - one-a\n1\\. Math-AnswerKey.two.b\nChapter.3.pdf: three:c\nUnknown - skipped');
  assert.equal(await page.inputValue('#bpw-import'),'');
  assert.deepEqual(await page.locator('.bpw-main input').evaluateAll(inputs=>inputs.map(i=>i.value).sort()),['one-a','three:c','two.b']);
  await page.click('#bpw-ok');
  await page.waitForSelector('#modal-bpw',{state:'hidden'});
  console.log('All three encrypted PDFs unlocked');
})().catch(e=>{console.error(e);process.exitCode=1}).finally(async()=>{await browser?.close();app?.kill()});
