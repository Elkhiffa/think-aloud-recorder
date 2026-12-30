/* Actual recording UI with an explicitly synthetic bridge; no device access.
   Redesign (docs/plans/2026-10-19-redesign.md): while recording, the full-height record block holds the clock
   (#liveClock), the microphone gauge (#liveGauges) under it and the stop bar at the bottom; the right column shows
   only the prompt, in place of the last session. The window is 720×520 at minimum; light appearance only. */
const assert=require('node:assert/strict'),fs=require('node:fs'),http=require('node:http'),path=require('node:path');
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const root=path.resolve(__dirname,'..'),out=path.join(root,'work/microphone-acceptance');
fs.mkdirSync(out,{recursive:true});
const server=http.createServer((req,res)=>{
 const name=path.resolve(root,'.'+decodeURIComponent(new URL(req.url,'http://localhost').pathname));
 if(!name.startsWith(path.join(root,'ui')+path.sep)||!fs.existsSync(name)){res.writeHead(404);res.end();return;}
 res.setHeader('Content-Type',({'.html':'text/html; charset=utf-8','.css':'text/css','.js':'text/javascript'})[path.extname(name)]||'application/octet-stream');res.end(fs.readFileSync(name));
});
(async()=>{
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const browser=await chromium.launch({channel:'msedge',headless:true});
 const page=await browser.newPage({viewport:{width:1240,height:960}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 try{
  await page.addInitScript(()=>{
   window.fixture={calls:0,hold:false,level:{session_id:'synthetic-recording',state:'signal',quiet_seconds:0,level:.72,name:'示例麦克风（合成测试）'},state:{
    config:{game:'麦克风反馈 · 合成测试',vault:'F:\\synthetic-only',configured:true,mic:'synthetic-mic',source:'游戏窗口',transcription_provider:'later'},
    presets:[{id:'synthetic-preset',name:'麦克风反馈 · 合成测试'}],active_preset_id:'synthetic-preset',
    activity:{kind:'recording',busy:false,status:'录制中',active_id:'synthetic-recording',elapsed_seconds:84},
    readiness:{ready:false,checking:false,errors:[]},sessions:[],devices:{mic:[],window:[],monitor:[]},model:{state:'missing'},capabilities:{cloud_key:false}
   }};
   window.pywebview={api:{get_state:async()=>({ok:true,data:structuredClone(fixture.state)}),get_microphone_state:async()=>{
    fixture.calls++;if(fixture.hold)await new Promise(resolve=>fixture.release=resolve);
    return {ok:true,data:structuredClone(fixture.level)};
   }}};
  });
  await page.goto(`http://127.0.0.1:${server.address().port}/ui/index.html`);
  const state=async(value,extra={})=>{
   await page.evaluate(({value,extra})=>Object.assign(fixture.level,{state:value,level:0},extra),{value,extra});
   await page.waitForFunction(v=>document.querySelector('#microphoneMonitor').dataset.state===v,value);
  };
  await page.waitForFunction(()=>document.querySelector('#microphoneMonitor').dataset.state==='signal');
  assert.equal(await page.locator('#microphoneLevel').getAttribute('aria-valuenow'),'72');
  assert.equal(await page.locator('#liveClock').isVisible(),true);assert.equal(await page.locator('#recordingTime').textContent(),'00:01:24');
  assert.equal(await page.locator('#liveGauges').isVisible(),true);assert.equal(await page.locator('#lastSession').isVisible(),false);
  assert.equal(await page.locator('#livePrompt').isVisible(),true);
  assert.equal(await page.locator('#recordButton').isEnabled(),true);
  await page.screenshot({path:path.join(out,'recording-signal.png')});
  const height=await page.locator('#capturePanel').evaluate(el=>el.offsetHeight);
  for(const value of ['quiet','silent','muted','unrouted','unavailable','loud']){
   await state(value);
   assert.equal(await page.locator('#microphoneLevel').getAttribute('aria-valuenow'),'0');
   assert.equal(await page.locator('#recordButton').isEnabled(),true);
   assert.equal(await page.locator('#capturePanel').evaluate(el=>el.offsetHeight),height);
  }
  // 触发路径：用户 → 录制中无声超过 30 秒 → 重新说话 → 看到恢复；无麦克风或断线不会被误报为静音。
  await state('silent',{quiet_seconds:30,no_signal_seconds:30});
  assert.match(await page.locator('#liveAlert').innerText(),/30 秒几乎无声/);
  await state('signal',{level:.4,quiet_seconds:0,no_signal_seconds:0});
  assert.match(await page.locator('#liveClock .live-sub').innerText(),/已收到麦克风声音/);
  for(const v of ['none','unavailable']){
   await state(v,{quiet_seconds:150});
   assert.equal(await page.locator('#liveAlert').isVisible(),false);
  }
  await state('silent',{quiet_seconds:121});await page.waitForFunction(()=>document.querySelector('#homeStatus').classList.contains('microphone-warning'));
  assert.equal(await page.locator('#homeStatus').textContent(),'','what is wrong is said once, on the right');
  assert.match(await page.locator('#liveAlert').innerText(),/没有收到麦克风声音/);assert.equal(await page.locator('#livePrompt').isVisible(),false,'what is wrong takes the place of the prompt');
  const timer=await page.locator('#recordingTime').boundingBox(),button=await page.locator('#recordButton').boundingBox(),meter=await page.locator('#microphoneMonitor').boundingBox();
  const block=await page.locator('#capturePanel').boundingBox();
  // Clock, meter and stop bar stack inside the record block without overlapping.
  for(const rect of [timer,meter,button])assert.ok(rect.x>=block.x-1&&rect.x+rect.width<=block.x+block.width+1&&rect.y>=block.y-1&&rect.y+rect.height<=block.y+block.height+1,'clock, meter and stop bar stay in the record block');
  assert.ok(timer.y+timer.height<=meter.y&&meter.y+meter.height<=button.y,'clock, then meter, then the stop bar');
  await page.screenshot({path:path.join(out,'recording-silent.png')});
  // 720×520 is the main window's minimum size (app.py); narrower windows are not offered.
  for(const [width,height] of [[720,520],[820,620],[3440,1440]]){
   await page.setViewportSize({width,height});
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
   const rect=await page.locator('#microphoneMonitor').boundingBox();assert.ok(rect.x>=0&&rect.x+rect.width<=width+1&&rect.y>=0&&rect.y+rect.height<=height+1);
  }
  await page.setViewportSize({width:720,height:520});
  await page.screenshot({path:path.join(out,'recording-silent-compact.png')});
  // What the engine and the input capture report goes on the same banner, one block each.
  await page.evaluate(()=>Object.assign(fixture.state.activity,{status:'录制中 · 画面正在丢帧 · 操作记录已中断',detail:'操作日志写入失败（合成测试）'}));
  await page.waitForFunction(()=>document.querySelectorAll('#liveAlert .live-title').length===3);
  assert.deepEqual(await page.locator('#liveAlert .live-title').allInnerTexts(),['画面正在丢帧','操作记录已中断','超过 2 分钟没有收到麦克风声音']);
  assert.match(await page.locator('#liveAlert').innerText(),/操作日志写入失败/);
  {const rect=await page.locator('#liveAlert').boundingBox();assert.ok(rect.y>=0&&rect.y+rect.height<=521&&rect.x+rect.width<=721,'the banner stays inside the smallest window');}
  await page.screenshot({path:path.join(out,'recording-alerts-compact.png')});
  // 触发路径：手柄线程打不开一个手柄、写盘线程连续 10 秒写不进，监视循环把两个名字放进状态。
  await page.evaluate(()=>Object.assign(fixture.state.activity,{status:'录制中 · 有手柄没接进操作记录 · 操作记录暂时存不进硬盘',detail:'录制中'}));
  await page.waitForFunction(()=>document.querySelector('#liveAlert .live-title')?.textContent==='有手柄没接进操作记录');
  assert.deepEqual(await page.locator('#liveAlert .live-title').allInnerTexts(),['有手柄没接进操作记录','操作记录暂时存不进硬盘','超过 2 分钟没有收到麦克风声音']);
  assert.match(await page.locator('#liveAlert').innerText(),/重新插一下这个手柄/);assert.match(await page.locator('#liveAlert').innerText(),/保存盘是否还连着/);
  {const rect=await page.locator('#liveAlert').boundingBox();assert.ok(rect.y>=0&&rect.y+rect.height<=521&&rect.x+rect.width<=721,'the banner stays inside the smallest window');}
  await page.screenshot({path:path.join(out,'recording-pad-and-disk-alerts-compact.png')});
  await page.evaluate(()=>Object.assign(fixture.state.activity,{status:'录制中',detail:''}));
  await page.waitForFunction(()=>document.querySelectorAll('#liveAlert .live-title').length===1);
  await state('signal',{level:.4,quiet_seconds:0});
  await page.waitForFunction(()=>!document.querySelector('#homeStatus').classList.contains('microphone-warning'));
  assert.equal(await page.locator('#liveAlert').isVisible(),false);assert.equal(await page.locator('#livePrompt').isVisible(),true);
  assert.equal(await page.locator('#microphoneMonitor').textContent(),'');
  await page.evaluate(()=>fixture.hold=true);
  await page.waitForFunction(()=>typeof fixture.release==='function');
  const calls=await page.evaluate(()=>fixture.calls);
  await page.waitForFunction(()=>document.querySelector('#microphoneMonitor').dataset.state==='unavailable',{},{timeout:6000});
  assert.equal(await page.evaluate(()=>fixture.calls),calls,'one pending request, no queue of meter reads');
  await page.evaluate(()=>{fixture.hold=false;fixture.release();});
  await page.waitForFunction(()=>document.querySelector('#microphoneMonitor').dataset.state==='signal');
  await page.evaluate(()=>{fixture.state.activity={kind:'idle',busy:false,status:'待开始'};});
  await page.waitForFunction(()=>document.querySelector('#microphoneMonitor').classList.contains('hidden'));
  assert.equal(await page.locator('#liveGauges').isVisible(),false);assert.equal(await page.locator('#liveClock').isVisible(),false);
  const stoppedCalls=await page.evaluate(()=>fixture.calls);await page.waitForTimeout(600);
  assert.equal(await page.evaluate(()=>fixture.calls),stoppedCalls,'no microphone polling outside recording');
  await page.evaluate(()=>{fixture.state.activity={kind:'recording',busy:false,active_id:'next-synthetic',status:'录制中'};});
  await page.waitForFunction(()=>!document.querySelector('#microphoneMonitor').classList.contains('hidden'));
  await page.waitForTimeout(500);
  assert.notEqual(await page.locator('#microphoneMonitor').getAttribute('data-state'),'signal','old session response cannot light new meter');
  assert.deepEqual(errors,[]);
  fs.writeFileSync(path.join(out,'browser-result.json'),JSON.stringify({ok:true,states:8,sizes:3,stale_bridge:true,session_isolation:true,page_errors:errors},null,2));
  console.log('Microphone UI passed: states, resize, stale bridge, stop and next-session isolation.');
 }finally{await browser.close();await new Promise(resolve=>server.close(resolve));}
})().catch(error=>{console.error(error);process.exitCode=1;server.close();});
