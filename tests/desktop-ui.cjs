const {spawn,execFileSync}=require('node:child_process'),connect=require('./desktop-cdp.cjs'),fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const home=fs.mkdtempSync(path.resolve('build','ui-test-'));
const dir=path.resolve('dist/desktop');
const testArgs=process.env.DEPDF_TEST_SINGLE_PROCESS==='1' ? ' --disable-gpu --in-process-gpu --single-process --disable-extensions' : '';
const env={...process.env,DEPDF_TEST_PORT:'',DEPDF_TEST_HOME:home,WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS:'--remote-debugging-port=0'+testArgs};
let app,browser;
(async()=>{
  browser=await connect(env,()=>app=spawn(path.join(dir,'DePDF.exe'),[],{env,stdio:'ignore'}));
  const context=browser.contexts()[0];
  const page=context.pages()[0] || await context.waitForEvent('page',{timeout:60000});
  page.setDefaultTimeout(60000);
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
  const handle=execFileSync('powershell.exe',['-NoProfile','-Command',`
    Add-Type -Namespace TrayTest -Name Window -MemberDefinition '
      [System.Runtime.InteropServices.DllImport("user32.dll")] public static extern bool PostMessage(System.IntPtr h,int msg,int wp,int lp);
      [System.Runtime.InteropServices.DllImport("user32.dll", CharSet=System.Runtime.InteropServices.CharSet.Unicode)] public static extern System.IntPtr FindWindowEx(System.IntPtr parent,System.IntPtr after,string cls,string title);
      [System.Runtime.InteropServices.DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(System.IntPtr h,out uint process);'
    $h=[IntPtr]::Zero
    do {
      $h=[TrayTest.Window]::FindWindowEx([IntPtr]::Zero,$h,[NullString]::Value,'DePDF')
      if(!$h.ToInt64()){exit 1}
      [uint32]$owner=0
      [void][TrayTest.Window]::GetWindowThreadProcessId($h,[ref]$owner)
    } while($owner -ne ${app.pid})
    if(!$h.ToInt64() -or ![TrayTest.Window]::PostMessage($h,0x112,0xf060,0)){exit 1}
    $h.ToInt64()
  `]).toString().trim();
  assert.match(handle,/^\d+$/);
  // A notification window can become MainWindowHandle after the form hides.
  const visible=()=>execFileSync("powershell.exe",["-NoProfile","-Command",`
    Add-Type -Namespace TrayTest -Name Window -MemberDefinition '[System.Runtime.InteropServices.DllImport("user32.dll")] public static extern bool IsWindowVisible(System.IntPtr h);'
    [TrayTest.Window]::IsWindowVisible([IntPtr]${handle})
  `]).toString().trim()==="True";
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
    'import pymupdf as p,sys;d=p.open();page=d.new_page();page.insert_text((60,60),"Header annual summary");page.insert_text((60,400),"Keep this body");page.insert_text((60,500),"Private confidential copy");page.insert_text((60,790),"Footer sample company");sys.stdout.buffer.write(d.tobytes(encryption=p.PDF_ENCRYPT_AES_256,user_pw=sys.argv[1],owner_pw="owner"))',['one-a','two.b','three:c'][i]])}));
  await page.setInputFiles('#batch-input',files);
  await page.click('#bpw-toggle');
  await page.waitForSelector('#bpw-import');
  const box=page.locator('#bpw-import');
  const chapter=page.locator('.bpw-main').filter({hasText:'Chapter.3.pdf'}).locator('input');
  await box.pressSequentially('Chapter.3.pdf');
  assert.equal(await chapter.inputValue(),'');
  await box.pressSequentially(': three:c');
  assert.equal(await chapter.inputValue(),'three:c');
  await box.fill('Chapter.3.pdf = a\nChapter.3.pdf = b');
  assert.equal(await chapter.inputValue(),'');
  const list='1.Math-Questionnaire - one-a\n1\\. Math-AnswerKey.two.b\nChapter.3.pdf: three:c\nUnknown - skipped';
  await box.fill(list);
  assert.equal(await box.inputValue(),list);
  assert.match(await page.innerText('#bpw-report'),/3 of 3 PDFs filled.*lines 4/);
  assert.deepEqual(await page.locator('.bpw-main input').evaluateAll(inputs=>inputs.map(i=>i.value).sort()),['one-a','three:c','two.b']);
  await box.fill('Math Questionaire = one-a\n\n \nMath Answer Key.pdf\n\nPassword: two.b\n\nChapter 3 = three:c');
  assert.deepEqual(await page.locator('.bpw-main input').evaluateAll(inputs=>inputs.map(i=>i.value).sort()),['one-a','three:c','two.b']);
  await page.click('#bpw-ok');
  await page.waitForSelector('#modal-bpw',{state:'hidden'});
  assert.equal(await box.inputValue(),'');
  console.log('All three encrypted PDFs unlocked');
  await page.evaluate(()=>{
    document.querySelector('#header-text').value='Anual Summary';
    document.querySelector('#footer-text').value='Sample Compny';
    document.querySelector('#watermark').value='Confidntial';
    document.querySelector('#whole-margin-lines').click();
    document.querySelector('#whole-watermark-lines').click();
    document.querySelector('#o-analyze').click();
  });
  await page.waitForSelector('#modal-analysis:not([hidden])');
  await page.click('#an-clean');
  await page.click('#nm-save');
  await page.waitForSelector('#modal-confirm:not([hidden])');
  assert.match(await page.innerText('#mc-title'), /3 of 3 saved/);
  for(const name of names){
    const file=path.join(home,'exports',name.replace(/\.pdf$/, '_clean.pdf'));
    py("import pymupdf as p; d=p.open("+JSON.stringify(file)+"); assert not d.is_repaired and d[0].get_text().strip()=='Keep this body'; assert d[0].get_pixmap().width");
  }
  console.log('Whole-line batch exports opened and retained only the intended body');
})().catch(e=>{console.error(e);process.exitCode=1}).finally(async()=>{await browser?.close();app?.kill()});
