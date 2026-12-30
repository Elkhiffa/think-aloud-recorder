(function(root) {
  'use strict';
  function formatTime(seconds) {
    const total=Math.max(0,Math.floor(Number(seconds)||0));
    return [Math.floor(total/3600),Math.floor(total/60)%60,total%60].map(n=>String(n).padStart(2,'0')).join(':');
  }
  function activeSegment(segments,time) {
    let lo=0,hi=segments.length;
    while(lo<hi){const mid=(lo+hi)>>>1;if(segments[mid].start<=time)lo=mid+1;else hi=mid;}
    const i=lo-1;return i>=0&&time<segments[i].end?i:-1;
  }
  function splitBounds(available, firstMin, secondMin, requested) {
    if(!(available>0))return {min:0.5,max:0.5,value:0.5};
    const scale=Math.min(1,available/(firstMin+secondMin));
    const min=firstMin*scale/available,max=Math.max(min,1-secondMin*scale/available);
    return {min,max,value:Math.max(min,Math.min(max,Number.isFinite(requested)?requested:0.5))};
  }
  function sourceFit({available,height,videoWidth,videoHeight,chromeHeight=0,chromeWidth=0,videoMin=240,textMin=320}) {
    if(![available,height,videoWidth,videoHeight].every(value=>Number.isFinite(value)&&value>0))return null;
    const aspect=videoWidth/videoHeight,slotHeight=Math.max(0,height-chromeHeight);
    // Give the player the available viewport, reserving a readable sidebar.
    // Source aspect and available height cap the picture, not fixed pixels.
    const sidebar=Math.max(textMin,Math.min(480,available*.26));
    const targetWidth=Math.min(available-sidebar,slotHeight*aspect+chromeWidth);
    const bounds=splitBounds(available,videoMin,textMin,targetWidth/available);
    const width=available*bounds.value,slotWidth=Math.min(Math.max(0,width-chromeWidth),slotHeight*aspect);
    return {...bounds,width,slotWidth,slotHeight:slotWidth/aspect};
  }
  function videoFrame(display,width,height,original=false){
    const full={source_width:width,source_height:height,left:0,top:0,width,height};
    if(original||!display||display.version!==1||display.source_width!==width||display.source_height!==height)return full;
    const {left:x,top:y,width:w,height:h}=display;
    if(![x,y,w,h].every(Number.isInteger)||x<0||y<0||w<16||h<16||x+w>width||y+h>height)return full;
    return {...full,left:x,top:y,width:w,height:h};
  }
  function videoPlacement(frame,width,height){
    if(!(frame.width>0&&frame.height>0&&width>0&&height>0))return null;
    const scale=Math.min(width/frame.width,height/frame.height);
    return {width:frame.source_width*scale,height:frame.source_height*scale,
      left:(width-frame.width*scale)/2-frame.left*scale,top:(height-frame.height*scale)/2-frame.top*scale,
      clip:[frame.top,frame.source_width-frame.left-frame.width,frame.source_height-frame.top-frame.height,frame.left].map(v=>v*scale)};
  }
  const inputGroup=device=>device==='mouse'?'keyboard':device;
  function axisDirection(x,y){if(!Number.isFinite(x)||!Number.isFinite(y)||Math.hypot(x,y)<.01)return '';return ['→','↘','↓','↙','←','↖','↑','↗'][(Math.round(Math.atan2(y,x)/(Math.PI/4))+8)%8];}
  function inputChannel(item){return /^D[Pp]ad/.test(item.code)?'dpad':item.code==='LeftStick'||(item.device==='keyboard'&&['W','A','S','D','KeyW','KeyA','KeyS','KeyD'].includes(item.code))?'direction':['MouseMove','RightStick'].includes(item.code)?'pointing':'other';}
  function startupPreparation(source,gap){return source?.state==='complete'&&!source.error&&gap?.type==='capture'&&gap.start===0&&gap.end>0&&gap.end<source.duration&&gap.reason==='录像启动确认前尚未采集操作';}
  function compactGaps(gaps){
    const rows=gaps.map(gap=>({...gap})).sort((a,b)=>a.start-b.start),covers=rows.filter(gap=>gap.end>gap.start&&!gap.device&&['focus','capture'].includes(gap.type));
    const kept=[];let cursor=0,cover=null;
    for(const row of rows){
      if(row.start===row.end&&row.type==='capture'&&row.reason==='前台归属无法确认，此次输入未记录'){
        while(cursor<covers.length&&covers[cursor].start<=row.start){const candidate=covers[cursor++];if(!cover||candidate.end>cover.end)cover=candidate;}
        if(cover&&cover.end>=row.end){cover.discarded_events=(cover.discarded_events||0)+(row.discarded_events||1);if(cover.type==='focus'){cover.type='capture';cover.reason='前台状态校验异常，此区间没有可靠操作记录';}continue;}
      }
      kept.push(row);
    }
    const result=[],last=new Map();
    for(const row of kept){const key=JSON.stringify([row.type,row.reason,row.device,row.preparation]),previous=last.get(key);
      if(previous&&row.start<=previous.end+1e-6&&row.reason!=='录像启动确认前尚未采集操作'){previous.end=Math.max(previous.end,row.end);const count=(previous.discarded_events||0)+(row.discarded_events||0);if(count)previous.discarded_events=count;}
      else{result.push(row);last.set(key,row);}
    }
    return result;
  }
  function gapVisualBands(gaps,start,end,scale){
    // Clip spanning gaps to the viewport and merge marks smaller than one
    // screen pixel. Keep exact gaps separately for playhead state and counts.
    const result=[],last=new Map(),pixel=1/scale;
    for(const gap of gaps){
      const row={...gap,start:Math.max(start,gap.start),end:Math.min(end,Math.max(gap.end,gap.start+pixel))};
      const key=JSON.stringify([gap.device,gap.preparation]),previous=last.get(key);
      if(previous&&row.start<=previous.end+pixel){previous.end=Math.max(previous.end,row.end);if(previous.reason!==row.reason){previous.type='capture';previous.reason='多次操作采集缺口（已合并显示）';}}
      else{result.push(row);last.set(key,row);}
    }
    return result;
  }
  function normalizeInputs(source,override=null){
    if(!source)return {state:'missing',intervals:[],gaps:[],duration:0};
    const valid=item=>item&&Number.isFinite(item.start)&&Number.isFinite(item.end)&&item.start>=0&&item.end>=item.start;
    const candidate=override??source.alignment?.offset_seconds,offset=Number.isFinite(candidate)&&Math.abs(candidate)<=30?candidate:0;
    const limit=Number.isFinite(source.video_duration)&&source.video_duration>0?source.video_duration:Infinity;
    const shift=(item,leading=false)=>({...item,start:leading&&item.start===0?0:Math.max(0,item.start+offset),end:Math.min(limit,Math.max(0,item.end+offset))});
    const inside=item=>valid(item)&&item.end+offset>=0&&item.start+offset<limit;
    return {...source,state:String(source.state||'ready'),duration:Number.isFinite(limit)?limit:Math.max(0,(Number(source.duration)||0)+offset),
      intervals:(Array.isArray(source.intervals)?source.intervals:[]).filter(inside).map((item,i)=>({...shift(item),id:String(item.id??i),direction:item.direction||axisDirection(item.x,item.y)})).sort((a,b)=>a.start-b.start||b.end-a.end||a.id.localeCompare(b.id)),
      window_states:normalizeWindowStates((Array.isArray(source.window_states)?source.window_states:[]).filter(inside).map(item=>shift(item,true))),
      gaps:compactGaps((Array.isArray(source.gaps)?source.gaps:[]).filter(inside).map(item=>({...shift(item,true),preparation:startupPreparation(source,item)})))};
  }
  function filterInputScope(source,scope){
    if(scope!=='foreground'||source.recording_scope!=='all')return source;
    const states=intervalIndex(normalizeWindowStates(source.window_states||[]).filter(row=>row.state==='foreground')),items=[];
    for(const item of source.intervals){
      for(const [i,window] of intervalsInRange(states,item.start,item.end+1e-9).entries()){
        const start=Math.max(item.start,window.start),end=Math.min(item.end,window.end);
        if(end>start||(item.start===item.end&&window.start<=item.start&&item.start<window.end))items.push({...item,start,end,id:item.id+'@'+i});
      }
    }
    return {...source,intervals:items.sort((a,b)=>a.start-b.start||b.end-a.end||a.id.localeCompare(b.id))};
  }
  function windowStateAt(index,time){
    const states=new Set(intervalsInRange(index,time,time+1e-9).filter(row=>row.start<=time&&time<row.end).map(row=>['foreground','background'].includes(row.state)?row.state:'unknown'));
    return states.size===1?[...states][0]:'unknown';
  }
  function normalizeWindowStates(rows){
    const valid=rows.filter(row=>Number.isFinite(row.start)&&Number.isFinite(row.end)&&row.end>row.start);
    if(!valid.length)return [];
    const start=valid.reduce((value,row)=>Math.min(value,row.start),Infinity),end=valid.reduce((value,row)=>Math.max(value,row.end),-Infinity);
    return windowStateBands(intervalIndex(valid),start,end);
  }
  function windowStateBands(index,start,end){
    // Resolve each boundary together. Overlapping agreement stays usable;
    // contradictory ownership is unknown, never an arbitrary first row.
    if(!(end>start))return [];
    const result=[],events=new Map([[start,[]],[end,[]]]),counts={foreground:0,background:0,unknown:0};
    const append=(from,to,state)=>{if(to<=from)return;const previous=result.at(-1);if(previous&&previous.state===state&&previous.end===from)previous.end=to;else result.push({start:from,end:to,state});};
    for(const row of intervalsInRange(index,start,end)){
      const from=Math.max(start,row.start),to=Math.min(end,row.end),state=['foreground','background'].includes(row.state)?row.state:'unknown';
      if(to<=from)continue;
      for(const [time,delta] of [[from,1],[to,-1]]){if(!events.has(time))events.set(time,[]);events.get(time).push([state,delta]);}
    }
    const times=[...events.keys()].sort((a,b)=>a-b);
    for(let i=0;i<times.length-1;i++){
      for(const [state,delta] of events.get(times[i]))counts[state]+=delta;
      const state=counts.unknown||Boolean(counts.foreground)===Boolean(counts.background)?'unknown':counts.foreground?'foreground':'background';
      append(times[i],times[i+1],state);
    }
    return result;
  }
  function inputBackgroundMask(item,index){
    // The display can pad a tap for legibility. Its padding inherits the last
    // real state, never the state at a later time that the press did not span.
    const end=Math.max(item.start,item.end),displayEnd=Math.max(end,item.displayEnd??end);
    if(end===item.start)return windowStateAt(index,item.start)==='background'?'linear-gradient(rgba(0,0,0,.75),rgba(0,0,0,.75))':'';
    const ranges=windowStateBands(index,item.start,end);
    if(!ranges.some(row=>row.state==='background'))return '';
    const height=displayEnd-item.start,stops=[];
    for(const [i,row] of ranges.entries()){
      const color=row.state==='background'?'rgba(0,0,0,.75)':'#000',to=i===ranges.length-1?displayEnd:row.end;
      stops.push(`${color} ${(row.start-item.start)/height*100}%`,`${color} ${(to-item.start)/height*100}%`);
    }
    return `linear-gradient(to bottom,${stops.join(',')})`;
  }
  function initialReviewTime(source,videoDuration){
    const alignment=source?.alignment;
    if(!['measured','manual'].includes(alignment?.source)||!Number.isFinite(alignment.offset_seconds)||Math.abs(alignment.offset_seconds)>30||!(videoDuration>0))return null;
    // The initial seek only needs aligned gaps, never the full input timeline.
    const prepared=normalizeInputs({...source,intervals:[],window_states:[]}).gaps.filter(gap=>gap.preparation);
    if(prepared.length!==1)return null;
    const time=prepared[0].end;
    return time>0&&time<videoDuration-.05?time:null;
  }
  function inputLabel(item){return ({ControlLeft:'Ctrl',ControlRight:'Ctrl',ShiftLeft:'Shift',ShiftRight:'Shift',AltLeft:'Alt',AltRight:'Alt',WinLeft:'Win',WinRight:'Win',Space:'␣',Backspace:'⌫',Escape:'Esc',ArrowUp:'↑',ArrowDown:'↓',ArrowLeft:'←',ArrowRight:'→',DPadUp:'↑',DPadDown:'↓',DPadLeft:'←',DPadRight:'→',DpadUp:'↑',DpadDown:'↓',DpadLeft:'←',DpadRight:'→',Cross:'×',Square:'□',Triangle:'△',Circle:'○'}[item.code])||item.label||item.code;}
  // These are display groups, not inferred physical presses. Original samples
  // remain intact for exact playback state and pointer-time inspection.
  function inputVisualBands(intervals,gaps=[]){
    const result=[],last=new Map(),gapIndex=intervalIndex(gaps),epsilon=1e-6;
    for(const item of intervals){
      const channel=inputChannel(item),fixed=channel!=='other';
      if(fixed&&['axis','motion'].includes(item.kind)&&(item.value??1)<=0){last.delete(channel);continue;}
      const key=fixed?channel:item.device+'/'+item.code,continuous=fixed||(['axis','motion','trigger'].includes(item.kind)&&(item.value??1)>0);
      const previous=last.get(key),blocked=previous&&intervalsInRange(gapIndex,previous.end-epsilon,item.start+epsilon).some(gap=>!gap.device||gap.device===item.device);
      // D-pad focus navigation is a burst, not a held key. Motion sampling may
      // briefly return to neutral. Keep every physical interval inside the band.
      const joinGap=channel==='dpad'?.65:fixed&&['axis','motion'].includes(item.kind)?.12:epsilon;
      if(continuous&&previous&&(fixed||previous.kind===item.kind)&&!item.resumed&&!blocked&&item.start<=previous.end+joinGap){
        previous.end=Math.max(previous.end,item.end);previous.samples.push(item);
        if(previous.changes.at(-1)?.direction!==item.direction)previous.changes.push(item);
      }else{
        const band={...item,fixed};if(continuous){band.samples=[item];band.changes=[item];last.set(key,band);}else last.delete(key);result.push(band);
      }
    }
    for(const band of result)if(band.samples){
      band.sampleIndex=intervalIndex(band.samples);
      band.marks=band.samples.filter((sample,i)=>sample.kind==='button'||!i||sample.start>band.samples[i-1].end+1e-6||sample.device!==band.samples[i-1].device);
      band.markIndex=intervalIndex(band.marks);
      band.activity=band.samples.length>1||['axis','motion'].includes(band.kind);
    }
    return result;
  }
  function inputSampleAt(item,time){
    if(time<item.start||time>=item.end)return null;
    if(!item.samples)return item;
    let lo=0,hi=item.samples.length;while(lo<hi){const mid=(lo+hi)>>>1;if(item.samples[mid].start<=time)lo=mid+1;else hi=mid;}
    const sample=item.samples[lo-1];
    if(inputChannel(item)==='dpad')return sample||null;
    const active=intervalsInRange(item.sampleIndex||intervalIndex(item.samples),time,time+1e-9).filter(value=>value.start<=time&&time<value.end);
    if(!active.length)return null;
    const latest=active.at(-1);
    if(inputChannel(item)==='direction'&&latest.device==='keyboard'){
      const keys=active.filter(value=>value.device==='keyboard').map(value=>value.code.replace(/^Key/,''));
      const direction=axisDirection(Number(keys.includes('D'))-Number(keys.includes('A')),Number(keys.includes('S'))-Number(keys.includes('W')));
      return {...latest,code:keys.join('+'),label:keys.join(' + '),direction,movement:true};
    }
    return latest;
  }
  function packInputIntervals(intervals,{scale=64,minHeight=28,gap=4}={}){
    const ends={},counts={direction:0,pointing:0,dpad:0,other:0},widths={direction:[],pointing:[],dpad:[],other:[]};
    const items=intervals.map(item=>{
      const channel=inputChannel(item),lanes=ends[channel]||(ends[channel]=[]);let lane=lanes.findIndex(end=>end<=item.start+1e-9);if(lane<0)lane=lanes.length;
      if(item.fixed)lane=0;
      const displayEnd=item.fixed?Math.max(item.end,item.start+1/scale):Math.max(item.end,item.start+minHeight/scale);lanes[lane]=displayEnd+gap/scale;counts[channel]=lanes.length;
      const label=inputLabel(item),width=['axis','motion'].includes(item.kind)||/^D[Pp]ad/.test(item.code)||item.device==='mouse'?36:Math.max(36,Math.ceil([...label].reduce((n,c)=>n+(c.charCodeAt(0)>255?12:7.5),16)));
      widths[channel][lane]=Math.max(widths[channel][lane]||0,width);
      return {...item,channel,lane,displayEnd};
    });
    // One shared grid for ordinary keys: a longer name must not widen only its lane.
    const keyWidth=widths.other.reduce((largest,width)=>Math.max(largest,width),36);
    widths.other=widths.other.map(()=>keyWidth);
    return {items,counts,widths};
  }
  function intervalIndex(items,endKey='end'){
    // A spanning hold must not force a backwards scan through every old tap.
    // Each tree node bounds only its own contiguous range of sorted starts.
    let size=1;while(size<items.length)size*=2;
    const maxEnds=new Float64Array(size*2).fill(-Infinity);
    for(let i=0;i<items.length;i++)maxEnds[size+i]=items[i][endKey];
    for(let i=size-1;i>0;i--)maxEnds[i]=Math.max(maxEnds[i*2],maxEnds[i*2+1]);
    return {items,endKey,size,maxEnds};
  }
  function intervalsInRange(index,start,end){
    let lo=0,hi=index.items.length;while(lo<hi){const mid=(lo+hi)>>>1;if(index.items[mid].start<end)lo=mid+1;else hi=mid;}
    const found=[],limit=lo;
    function visit(node,left,right){
      if(left>=limit||index.maxEnds[node]<start)return;
      if(right-left===1){const item=index.items[left],finish=item[index.endKey];if(finish>start||(item.start===finish&&item.start>=start))found.push(item);return;}
      const middle=(left+right)>>>1;visit(node*2,left,middle);visit(node*2+1,middle,right);
    }
    if(limit)visit(1,0,index.size);return found;
  }
  function meaningfulDevice(intervals,time){let lo=0,hi=intervals.length;while(lo<hi){const mid=(lo+hi)>>>1;if(intervals[mid].start<=time)lo=mid+1;else hi=mid;}for(let i=lo-1;i>=0;i--){const item=intervals[i];if(item.kind==='button'||(item.value??1)>=.18)return inputGroup(item.device);}return 'keyboard';}
  function recentInputs(index,time,retention=2){
    const result=[],analog=new Map();
    for(const item of intervalsInRange(index,time-retention,time+1e-9)){
      if(item.start>time||item.end+retention<=time)continue;
      const value={...item,active:item.start<=time&&time<item.end};
      if(['axis','motion','trigger'].includes(item.kind))analog.set(item.device+'/'+item.code,value);
      else result.push(value);
    }
    return [...result,...analog.values()].sort((a,b)=>a.start-b.start||a.id.localeCompare(b.id));
  }
  function anchoredZoom({scale,delta,viewStart,pointerY,duration,height}){const next=Math.max(12,Math.min(240,scale*Math.exp(-Math.max(-240,Math.min(240,delta))*.0025)));const anchor=viewStart+pointerY/scale;return {scale:next,viewStart:Math.max(0,Math.min(Math.max(0,duration-height/next),anchor-pointerY/next))};}
  function timelinePointerTime({viewStart,scale,top,duration},clientY){return Math.max(0,Math.min(duration,viewStart+(clientY-top)/scale));}
  function timelineGesture(dx,dy,threshold=4){return Math.max(Math.abs(dx),Math.abs(dy))<=threshold?'pending':Math.abs(dy)>Math.abs(dx)?'vertical':'horizontal';}
  function isLongPress(item){
    // Display padding and grouped navigation are not evidence of a held key.
    return ['button','trigger'].includes(item.kind)&&!item.activity&&item.end-item.start>.5+1e-9;
  }
  function playheadDirection(time,viewStart,span){return time<viewStart-1e-6?-1:time>viewStart+span+1e-6?1:0;}
  function visibleLabelTop(start,end,viewStart,scale,height=28){return Math.max(0,Math.min((viewStart-start)*scale,Math.max(0,(end-start)*scale-height)));}
  function inputHighlight(item,time){if(!item||time<item.start)return 0;return time<item.end?1:Math.max(0,1-(time-item.end)/2)*.7;}
  if(typeof module==='object'&&module.exports){module.exports={formatTime,activeSegment,splitBounds,sourceFit,videoFrame,videoPlacement,inputChannel,axisDirection,compactGaps,gapVisualBands,normalizeInputs,filterInputScope,windowStateAt,windowStateBands,inputBackgroundMask,startupPreparation,initialReviewTime,inputLabel,inputVisualBands,inputSampleAt,packInputIntervals,intervalIndex,intervalsInRange,meaningfulDevice,recentInputs,anchoredZoom,timelinePointerTime,timelineGesture,isLongPress,playheadDirection,visibleLabelTop,inputHighlight};return;}
  const data=JSON.parse(document.getElementById('review-data').textContent);
  if(data.video_includes_mic_track)document.querySelector('[data-copy="video"]').textContent='复制视频路径（含独立口述）';
  const $=id=>document.getElementById(id),video=$('video'),lines=$('lines'),Findings=root.ThinkAloudFindings;
  let segments=Array.isArray(data.segments)?data.segments:[],nodes=[],inputUI=null;
  let previewInputOffset=null;
  function frameColor(){const paper=getComputedStyle(document.documentElement).getPropertyValue('--paper').trim();try{window.pywebview?.api?.win_set_frame_color?.(paper)?.catch?.(()=>{});}catch(_){}}
  frameColor();
  window.addEventListener('pywebviewready',frameColor);
  for(const [id,name] of [['winMin','win_minimize'],['winMax','win_toggle_maximize'],['winClose','win_close']])$(id).addEventListener('click',()=>{try{window.pywebview?.api?.[name]?.()?.catch?.(()=>{});}catch(_){}});
  const copySplit=$('copySplit'),fileActions=$('fileActions'),fileActionsToggle=$('fileActionsToggle');
  document.body.append(fileActions);
  const menuButtons=[...fileActions.querySelectorAll('button')];
  function closeFileActions(restoreFocus=false){fileActions.hidden=true;fileActionsToggle.setAttribute('aria-expanded','false');if(restoreFocus)fileActionsToggle.focus();}
  function positionFileActions(){
    if(fileActions.hidden)return;
    const anchor=copySplit.getBoundingClientRect(),margin=16,gap=8;
    const above=Math.max(0,anchor.top-gap-margin),below=Math.max(0,root.innerHeight-anchor.bottom-gap-margin);
    const opensAbove=above>=below;
    fileActions.style.maxHeight=Math.max(above,below)+'px';
    const menu=fileActions.getBoundingClientRect();
    fileActions.style.left=Math.max(margin,Math.min(root.innerWidth-menu.width-margin,anchor.right-menu.width))+'px';
    fileActions.style.top=(opensAbove?anchor.top-gap-menu.height:anchor.bottom+gap)+'px';
  }
  function openFileActions(){fileActions.hidden=false;fileActionsToggle.setAttribute('aria-expanded','true');positionFileActions();}
  fileActionsToggle.addEventListener('click',()=>fileActions.hidden?openFileActions():closeFileActions());
  document.addEventListener('click',event=>{if(!copySplit.contains(event.target)&&!fileActions.contains(event.target))closeFileActions();});
  for(const element of [copySplit,fileActions])element.addEventListener('focusout',event=>{if(!copySplit.contains(event.relatedTarget)&&!fileActions.contains(event.relatedTarget))closeFileActions();});
  function fileMenuKeydown(event){
    if(event.key==='Escape'&&!fileActions.hidden){event.preventDefault();event.stopPropagation();closeFileActions(true);return;}
    if(event.target===fileActionsToggle&&['ArrowDown','ArrowUp'].includes(event.key)){
      event.preventDefault();openFileActions();menuButtons[event.key==='ArrowDown'?0:menuButtons.length-1].focus();return;
    }
    const index=menuButtons.indexOf(event.target);
    if(index<0||!['ArrowDown','ArrowUp','Home','End'].includes(event.key))return;
    event.preventDefault();
    const next=event.key==='Home'?0:event.key==='End'?menuButtons.length-1:
      (index+(event.key==='ArrowDown'?1:-1)+menuButtons.length)%menuButtons.length;
    menuButtons[next].focus();
  }
  copySplit.addEventListener('keydown',fileMenuKeydown);fileActions.addEventListener('keydown',fileMenuKeydown);
  let copyFeedbackTimer=null;
  function resetCopyFeedback(){root.clearTimeout(copyFeedbackTimer);$('copyPath').classList.remove('copied');$('copyLabel').textContent='复制资料库路径';}
  function showCopyFeedback(){resetCopyFeedback();$('copyPath').classList.add('copied');$('copyLabel').textContent='copied!';copyFeedbackTimer=root.setTimeout(resetCopyFeedback,2000);}
  let current=-1,follow=true,ready=false,mediaError=null,pendingSeek=null;
  let initialPositionUsed=false,initialPositionTouched=false;
  const keepInitialPosition=()=>{initialPositionTouched=true;};
  document.addEventListener('pointerdown',keepInitialPosition,{capture:true,once:true});
  document.addEventListener('keydown',keepInitialPosition,{capture:true,once:true});
  video.addEventListener('play',keepInitialPosition,{once:true});
  video.addEventListener('seeking',keepInitialPosition,{once:true});
  const status=(message,error=false)=>{$('status').textContent=message;$('status').classList.toggle('error',error);};
  const escape=value=>String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  function updateTitle(){const title=data.session_name||data.title||data.game||'体验片段';$('title').textContent=title;$('title').title=title;document.title=title+' · 回看';const date=new Date(data.created);const created=Number.isNaN(date.getTime())?'':date.toLocaleString('zh-CN',{year:'numeric',month:'long',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});$('sessionInfo').innerHTML=escape(data.game||'')+(created?`<span class="session-created"> · ${escape(created)}</span>`:'');}
  updateTitle();
  $('testLabel').hidden=!data.test;
  const layout=document.querySelector('.review-layout'),splitter=$('reviewSplitter');
  const videoPane=$('videoPane'),textPane=$('transcriptPane'),videoSlot=videoPane.querySelector('.video-slot');
  let showOriginalFrame=false;
  const currentVideoFrame=()=>videoFrame(data.video_display,video.videoWidth,video.videoHeight,showOriginalFrame);
  const playbackBarHeight=()=>videoSlot.querySelector('.plyr__controls')?.getBoundingClientRect().height||80;
  function positionVideo(){
    const wrapper=video.closest('.plyr__video-wrapper');
    if(!wrapper)return;
    const rect=wrapper.getBoundingClientRect(),placement=videoPlacement(currentVideoFrame(),rect.width,rect.height);
    if(!placement)return;
    for(const key of ['width','height','left','top'])video.style[key]=placement[key]+'px';
    video.style.clipPath=`inset(${placement.clip.map(value=>value+'px').join(' ')})`;
  }
  const stacked=root.matchMedia('(max-width:760px)'),defaults={columns:1.45/2.45,rows:0.54};
  const shares={...defaults},storageKey='experience-review-layout-v1';
  const touched=new Set();
  let dragging=null,frame=null,metrics=null,columnWidth=null;
  const axis=()=>stacked.matches?'rows':'columns';
  const validShare=value=>typeof value==='number'&&Number.isFinite(value)&&value>=0.05&&value<=0.95;
  const number=value=>parseFloat(value)||0;
  function fixedHeight(pane,flexible){
    const style=getComputedStyle(pane);
    const children=[...pane.children].filter(child=>getComputedStyle(child).display!=='none');
    return number(style.paddingTop)+number(style.paddingBottom)+number(style.borderTopWidth)+number(style.borderBottomWidth)
      +Math.max(0,children.length-1)*number(style.rowGap)
      +children.filter(child=>child!==flexible).reduce((sum,child)=>{
        const css=getComputedStyle(child);
        return sum+child.getBoundingClientRect().height+number(css.marginTop)+number(css.marginBottom);
      },0);
  }
  function horizontalInsets(element){
    const style=getComputedStyle(element);
    return number(style.paddingLeft)+number(style.paddingRight)+number(style.borderLeftWidth)+number(style.borderRightWidth);
  }
  function applySplit(value){
    layout.style.setProperty('--video-share',value+'fr');
    layout.style.setProperty('--text-share',(1-value)+'fr');
  }
  function sizeVideoSlot(){
    const frame=currentVideoFrame(),aspect=frame.width/frame.height;
    const hasSource=Number.isFinite(aspect)&&aspect>0;
    videoSlot.classList.toggle('source-aspect',hasSource);
    if(!hasSource){videoSlot.style.removeProperty('width');videoSlot.style.removeProperty('height');return;}
    const rect=videoPane.getBoundingClientRect();
    const height=Math.max(0,rect.height-fixedHeight(videoPane,videoSlot)-playbackBarHeight());
    const width=Math.max(0,rect.width-horizontalInsets(videoPane));
    const fittedWidth=Math.min(width,height*aspect);
    videoSlot.style.width=width+'px';videoSlot.style.height=(fittedWidth/aspect+playbackBarHeight())+'px';
    const wrapper=video.closest('.plyr__video-wrapper');if(wrapper)wrapper.style.width=fittedWidth+'px';
    positionVideo();
  }
  function renderSplit(){
    const mode=axis(),vertical=mode==='rows',rect=layout.getBoundingClientRect(),style=getComputedStyle(layout);
    const before=number(vertical?style.paddingTop:style.paddingLeft),after=number(vertical?style.paddingBottom:style.paddingRight);
    const divider=number(style.getPropertyValue('--splitter-size'));
    const available=Math.max(0,(vertical?rect.height:rect.width)-before-after-divider);
    const textMin=Math.max(280,textPane.querySelector('.review-tabs').scrollWidth+$('follow').offsetWidth+horizontalInsets(textPane)+8);
    if(!vertical){
      if(columnWidth===null)columnWidth=available*.74;
      if(!touched.has(mode)){
        const source=currentVideoFrame();
        const fit=sourceFit({available,height:videoPane.clientHeight,videoWidth:source.width,videoHeight:source.height,
          chromeHeight:fixedHeight(videoPane,videoSlot)+playbackBarHeight(),chromeWidth:horizontalInsets(videoPane),videoMin:320,textMin});
        // An untouched layout can recover its target size when the window
        // grows. A manual divider adjustment keeps the user's chosen width.
        if(fit)columnWidth=fit.width;
      }
    }
    if(vertical&&!touched.has(mode)){
      const source=currentVideoFrame(),aspect=source.width/source.height;
      if(Number.isFinite(aspect)&&aspect>0)shares.rows=(videoPane.clientWidth/aspect+fixedHeight(videoPane,videoSlot)+playbackBarHeight())/available;
    }
    const flexibleText=!$('inputTimelinePanel').hidden?$('inputTimelinePanel'):!$('experienceEvents').hidden?$('experienceEvents'):lines;
    let bounds=splitBounds(available,vertical?fixedHeight(videoPane,videoSlot)+playbackBarHeight()+96:320,
      vertical?fixedHeight(textPane,flexibleText)+80:textMin,vertical?shares[mode]:columnWidth/available);
    if(!vertical){columnWidth=available*bounds.value;shares[mode]=bounds.value;}
    applySplit(bounds.value);sizeVideoSlot();
    splitter.setAttribute('aria-orientation',vertical?'horizontal':'vertical');
    splitter.setAttribute('aria-valuemin',Math.round(bounds.min*100));
    splitter.setAttribute('aria-valuemax',Math.round(bounds.max*100));
    splitter.setAttribute('aria-valuenow',Math.round(bounds.value*100));
    splitter.setAttribute('aria-valuetext',`视频 ${Math.round(bounds.value*100)}%，文本 ${Math.round((1-bounds.value)*100)}%`);
    metrics={mode,vertical,available,start:(vertical?rect.top:rect.left)+before,...bounds};
    positionFileActions();
    return metrics;
  }
  function scheduleSplit(){if(frame===null)frame=root.requestAnimationFrame(()=>{frame=null;renderSplit();});}
  async function saveShare(mode){
    try{
      if(data.desktop){await root.pywebview?.api?.save_layout(mode,shares[mode]);}
      else localStorage.setItem(storageKey,JSON.stringify(shares));
    }catch(_){/* A blocked preference store must not interrupt playback. */}
  }
  async function loadShares(){
    try{
      const response=data.desktop?await root.pywebview?.api?.get_layout():null;
      const saved=data.desktop?(response?.ok?response.data:null):JSON.parse(localStorage.getItem(storageKey)||'null');
      for(const mode of Object.keys(defaults))if(!touched.has(mode)&&validShare(saved?.[mode]))shares[mode]=saved[mode];
      renderSplit();
    }catch(_){renderSplit();}
  }
  function finishDrag(event){
    if(!dragging||(event&&event.pointerId!==dragging.id))return;
    const drag=dragging;dragging=null;
    document.body.classList.remove('resizing-columns','resizing-rows');
    if(splitter.hasPointerCapture(drag.id))splitter.releasePointerCapture(drag.id);
    saveShare(drag.mode);
  }
  splitter.addEventListener('pointerdown',event=>{
    if(event.button!==0||dragging)return;
    const m=renderSplit();
    if(!m.available)return;
    event.preventDefault();splitter.focus({preventScroll:true});
    dragging={id:event.pointerId,mode:m.mode,offset:(m.vertical?event.clientY:event.clientX)-m.start-m.available*m.value};
    touched.add(m.mode);splitter.setPointerCapture(event.pointerId);
    document.body.classList.add('resizing-'+m.mode);
  });
  splitter.addEventListener('pointermove',event=>{
    if(!dragging||event.pointerId!==dragging.id)return;
    const m=renderSplit();
    if(m.mode!==dragging.mode||!m.available){finishDrag();return;}
    const requested=((m.vertical?event.clientY:event.clientX)-m.start-dragging.offset)/m.available;
    shares[m.mode]=Math.max(m.min,Math.min(m.max,requested));if(!m.vertical)columnWidth=shares[m.mode]*m.available;renderSplit();
  });
  for(const name of ['pointerup','pointercancel','lostpointercapture'])splitter.addEventListener(name,finishDrag);
  root.addEventListener('blur',()=>finishDrag());
  function resetSplit(){const mode=axis();touched.delete(mode);shares[mode]=defaults[mode];if(mode==='columns')columnWidth=null;renderSplit();saveShare(mode);}
  splitter.addEventListener('dblclick',resetSplit);
  splitter.addEventListener('keydown',event=>{
    if(event.altKey||event.ctrlKey||event.metaKey||event.isComposing)return;
    const m=renderSplit(),back=m.vertical?'ArrowUp':'ArrowLeft',forward=m.vertical?'ArrowDown':'ArrowRight';
    if(![back,forward,'Home','End','Enter'].includes(event.key))return;
    event.preventDefault();event.stopPropagation();
    if(event.key==='Enter'){resetSplit();return;}
    touched.add(m.mode);
    const step=event.shiftKey?0.1:0.02;
    shares[m.mode]=event.key==='Home'?m.min:event.key==='End'?m.max:
      Math.max(m.min,Math.min(m.max,m.value+(event.key===back?-step:step)));
    if(!m.vertical)columnWidth=shares[m.mode]*m.available;renderSplit();saveShare(m.mode);
  });
  const layoutObserver=new ResizeObserver(scheduleSplit);
  for(const element of [layout,$('reviewCompanion'),videoPane.querySelector('.file-card'),textPane.querySelector('.transcript-heading')])layoutObserver.observe(element);
  stacked.addEventListener('change',()=>{finishDrag();scheduleSplit();});
  renderSplit();
  if(!data.desktop||root.pywebview?.api)loadShares();
  root.addEventListener('pywebviewready',loadShares);
  const player=new Plyr(video,{
    controls:['play','progress','current-time','duration','mute','volume','fullscreen'],
    seekTime:15,keyboard:{focused:false,global:false},autopause:false,hideControls:false,clickToPlay:false,
    listeners:{fullscreen:event=>event.type!=='dblclick'},
    loadSprite:false,iconUrl:'',blankVideo:'',settings:[],
    speed:{selected:1,options:[0.5,0.75,0.9,1,1.25,1.5,2,2.5,3]},
    i18n:{play:'播放',pause:'暂停',rewind:'后退 {seektime} 秒',fastForward:'前进 {seektime} 秒',seek:'定位',
      currentTime:'当前时间',duration:'总时长',volume:'音量',mute:'静音',unmute:'取消静音',settings:'设置',
      speed:'播放速度',normal:'正常',enterFullscreen:'全屏',exitFullscreen:'退出全屏'}
  });
  // Expose only the player for desktop smoke diagnostics, never native service state.
  root.reviewPlayer=player;
  installPlaybackControls();
  function installPlaybackControls(){
    const controls=videoSlot.querySelector('.plyr__controls'),wrapper=videoSlot.querySelector('.plyr__video-wrapper');
    let doubleClickFullscreen=true,preferenceTouched=false,clickTimer=null,clickStartPaused=null;
    const preferenceKey='think-aloud-playback-v1';
    try{const saved=JSON.parse(localStorage.getItem(preferenceKey));if(typeof saved?.double_click_fullscreen==='boolean')doubleClickFullscreen=saved.double_click_fullscreen;}catch(_){}
    const speed=document.createElement('div');speed.className='playback-menu';
    speed.innerHTML='<button id="playbackSpeed" class="plyr__control playback-speed" type="button" aria-haspopup="menu" aria-expanded="false" aria-controls="playbackSpeedMenu">倍速</button><div id="playbackSpeedMenu" class="playback-popup" role="menu" aria-label="播放速度" hidden></div>';
    const settings=document.createElement('div');settings.className='playback-menu';
    settings.innerHTML='<button id="playbackSettings" class="plyr__control" type="button" aria-label="播放设置" aria-haspopup="menu" aria-expanded="false" aria-controls="playbackSettingsMenu"><svg aria-hidden="true"><use href="#plyr-settings"></use></svg></button><div id="playbackSettingsMenu" class="playback-popup" role="menu" aria-label="播放设置" hidden><button id="doubleClickFullscreen" type="button" role="menuitemcheckbox" aria-checked="true"><span>双击全屏</span><span class="setting-check" aria-hidden="true">✓</span></button></div>';
    controls.insertBefore(speed,controls.querySelector('[data-plyr=fullscreen]'));
    controls.insertBefore(settings,controls.querySelector('[data-plyr=fullscreen]'));
    function closeMenus(){for(const holder of [speed,settings]){holder.querySelector('[role=menu]').hidden=true;holder.firstElementChild.setAttribute('aria-expanded','false');}}
    function openMenu(holder){const menu=holder.querySelector('[role=menu]'),open=menu.hidden;closeMenus();if(open){const anchor=holder.getBoundingClientRect(),above=anchor.top-16,below=root.innerHeight-anchor.bottom-16,up=above>=below;menu.style.maxHeight=Math.max(40,Math.min(360,up?above:below))+'px';menu.style.top=up?'auto':'calc(100% + 8px)';menu.style.bottom=up?'calc(100% + 8px)':'auto';menu.hidden=false;holder.firstElementChild.setAttribute('aria-expanded','true');}}
    for(const holder of [speed,settings]){
      holder.firstElementChild.onclick=()=>openMenu(holder);
      holder.addEventListener('keydown',event=>{
        const menu=holder.querySelector('[role=menu]'),items=[...menu.querySelectorAll('button')];
        if(event.key==='Escape'){event.preventDefault();event.stopPropagation();closeMenus();holder.firstElementChild.focus();}
        else if(['ArrowDown','ArrowUp','Home','End'].includes(event.key)){
          event.preventDefault();event.stopPropagation();if(menu.hidden)openMenu(holder);
          const i=items.indexOf(document.activeElement),next=event.key==='Home'?0:event.key==='End'?items.length-1:i<0?(event.key==='ArrowDown'?0:items.length-1):(i+(event.key==='ArrowDown'?1:-1)+items.length)%items.length;
          items[next]?.focus();
        }
      });
      holder.addEventListener('focusout',event=>{if(!holder.contains(event.relatedTarget))closeMenus();});
    }
    for(const rate of [3,2.5,2,1.5,1.25,1,.9,.75,.5]){
      const button=document.createElement('button');button.type='button';button.role='menuitemradio';button.dataset.rate=String(rate);button.textContent=rate.toFixed(rate===.75||rate===1.25?2:1)+'×';
      button.onclick=()=>{player.speed=rate;closeMenus();$('playbackSpeed').focus();};$('playbackSpeedMenu').append(button);
    }
    function updateSpeed(){const rate=player.speed;$('playbackSpeed').textContent=rate===1?'倍速':rate+'×';$('playbackSpeed').setAttribute('aria-label','播放速度 '+rate+' 倍');for(const button of speed.querySelectorAll('[data-rate]'))button.setAttribute('aria-checked',String(Number(button.dataset.rate)===rate));}
    function updatePreference(){$('doubleClickFullscreen').setAttribute('aria-checked',String(doubleClickFullscreen));}
    $('doubleClickFullscreen').onclick=async()=>{
      preferenceTouched=true;doubleClickFullscreen=!doubleClickFullscreen;updatePreference();
      try{localStorage.setItem(preferenceKey,JSON.stringify({double_click_fullscreen:doubleClickFullscreen}));}catch(_){}
      if(data.desktop&&root.pywebview?.api?.save_playback_preferences){try{await native('save_playback_preferences',doubleClickFullscreen);}catch(error){status(error.message,true);}}
    };
    async function loadPreference(){if(!data.desktop||!root.pywebview?.api?.get_playback_preferences)return;try{const saved=await native('get_playback_preferences');if(!preferenceTouched&&typeof saved.double_click_fullscreen==='boolean'){doubleClickFullscreen=saved.double_click_fullscreen;updatePreference();}}catch(_){} }
    root.addEventListener('pywebviewready',loadPreference);loadPreference();updatePreference();updateSpeed();video.addEventListener('ratechange',updateSpeed);
    // One double-click is one action. Defer the single click so it cannot
    // play then pause (or alter playback while entering fullscreen).
    wrapper.addEventListener('click',event=>{if(event.button!==0)return;root.clearTimeout(clickTimer);if(event.detail>1)return;clickStartPaused=video.paused;clickTimer=root.setTimeout(()=>{clickTimer=null;player.togglePlay(clickStartPaused)?.catch(()=>{});},280);});
    wrapper.addEventListener('dblclick',event=>{event.preventDefault();event.stopPropagation();root.clearTimeout(clickTimer);clickTimer=null;const wasPaused=clickStartPaused??video.paused;if(doubleClickFullscreen){player.togglePlay(!wasPaused)?.catch(()=>{});player.fullscreen.toggle();}else player.togglePlay(wasPaused)?.catch(()=>{});clickStartPaused=null;});
    document.addEventListener('pointerdown',event=>{if(!speed.contains(event.target)&&!settings.contains(event.target))closeMenus();});
    root.addEventListener('pagehide',()=>root.clearTimeout(clickTimer));
    layoutObserver.observe(controls);scheduleSplit();
  }
  const videoObserver=new ResizeObserver(positionVideo);
  videoObserver.observe(video.closest('.plyr__video-wrapper'));
  video.addEventListener('loadedmetadata',()=>{
    const frame=videoFrame(data.video_display,video.videoWidth,video.videoHeight);
    $('originalFrame').hidden=frame.width===video.videoWidth&&frame.height===video.videoHeight;
    positionVideo();
  });
  $('originalFrame').onclick=()=>{
    showOriginalFrame=!showOriginalFrame;
    $('originalFrame').setAttribute('aria-pressed',String(showOriginalFrame));
    $('originalFrame').textContent=showOriginalFrame?'隐藏已确认的黑边':'显示原始画幅（含黑边）';
    closeFileActions();scheduleSplit();
  };
  // Handle shortcuts before a focused transcript button can turn Space into
  // another seek. Playback and seeking still use Plyr's supported controls.
  document.addEventListener('keydown',event=>{
    if(event.altKey||event.ctrlKey||event.metaKey||event.isComposing)return;
    if(event.target.classList?.contains('timeline-horizontal-scroll'))return;
    if(event.target.closest('input:not([type="range"]),textarea,select,[contenteditable="true"],[role="separator"],.file-card,.review-header,.copy-split,.file-actions,.input-heading,.review-tabs,.quote-popover,.alignment-panel,.speaker-dialog,.speaker-summary,.playback-menu,.current-quote-heading button,.experience-events button,.experience-events summary'))return;
    if(![' ','ArrowLeft','ArrowRight'].includes(event.key))return;
    event.preventDefault();event.stopImmediatePropagation();
    if(event.key===' '){if(!event.repeat)player.togglePlay();}
    else if(event.key==='ArrowLeft')player.rewind(15);
    else player.forward(15);
  },true);
  function reportReady(){if(data.desktop&&ready&&root.pywebview?.api)root.pywebview.api.ready(mediaError).catch(()=>{});}
  function seek(time){const bounded=Math.max(0,Math.min(time,Number.isFinite(video.duration)?video.duration:time));player.currentTime=bounded;player.play().catch(()=>{});}
  function speakerLabel(id){
    if(!Number.isInteger(id))return data.speakers?.available?'说话人未区分':'';
    if(data.speakers?.selected_id===id)return '记录者 · '+(data.speakers.source==='manual'?'已确认':data.speakers.confidence==='recommended'?'自动':'自动，待核对');
    return '说话人 '+id;
  }
  function speakerTag(id){const tag=document.createElement('span');tag.className='speaker-tag';tag.dataset.speakerId=Number.isInteger(id)?String(id):'';tag.textContent=speakerLabel(id);tag.hidden=!tag.textContent;tag.classList.toggle('is-recorder',Number.isInteger(id)&&data.speakers?.selected_id===id);return tag;}
  function renderSpeakerSummary(){
    const info=data.speakers;$('speakerSummary').hidden=!info?.available;
    if(info?.available){$('recorderLabel').textContent='记录者：'+(info.selected_id===null?'未指定':info.source==='auto'?'默认':`说话人 ${info.selected_id}`);$('speakerSummary').title=info.selected_id===null?'尚未指定记录者，点击查看说明并选择。':`${info.source==='auto'?'默认推荐':'手动选择'}说话人 ${info.selected_id}，点击查看说明或修改。`;}
    document.querySelectorAll('.speaker-tag[data-speaker-id]').forEach(tag=>{const id=tag.dataset.speakerId===''?null:Number(tag.dataset.speakerId);tag.textContent=speakerLabel(id);tag.hidden=!tag.textContent;tag.classList.toggle('is-recorder',id!==null&&data.speakers?.selected_id===id);});
  }
  function buildTranscript(){lines.replaceChildren();nodes=segments.map((segment,index)=>{
    const button=document.createElement('button');button.className='line';button.type='button';
    const time=document.createElement('time');time.textContent=formatTime(segment.start);
    const text=document.createElement('span');text.className='segment-text';const words=document.createElement('span');words.textContent=segment.text;text.append(speakerTag(segment.speaker_id),words);button.append(time,text);
    button.addEventListener('click',()=>{if(root.getSelection()?.toString())return;setFollow(true);if(video.readyState)seek(segment.start);else pendingSeek=segment.start;});
    lines.append(button);return button;
  });current=-1;filter();sync();renderSpeakerSummary();}
  function setFollow(value){follow=value;$('follow').textContent=value?'跟随播放：开':'恢复跟随';$('follow').setAttribute('aria-pressed',String(value));inputUI?.setFollow(value);if(value)scrollCurrent();}
  function scrollCurrent(){const node=nodes[current];if(!follow||lines.hidden||!node||node.hidden)return;const top=node.offsetTop-lines.offsetTop-(lines.clientHeight-node.clientHeight)/2;lines.scrollTo({top:Math.max(0,top),behavior:'smooth'});}
  let quoteSignature='';
  function syncCurrentQuote(){
    const at=video.currentTime,active=activeSegment(segments,at);let index=active;
    if(index<0){let lo=0,hi=segments.length;while(lo<hi){const mid=(lo+hi)>>>1;if(segments[mid].end<=at)lo=mid+1;else hi=mid;}index=lo-1;}
    const segment=segments[index],transcription=data.transcription?.state||'ready';
    const signature=JSON.stringify([index,active,segment,data.speakers?.selected_id,data.speakers?.source,transcription]);if(signature===quoteSignature)return;quoteSignature=signature;
    $('currentQuoteLabel').textContent=segment&&active<0?'上一句':'原话';$('currentQuotePanel').classList.toggle('is-previous',active<0);
    $('currentQuoteText').textContent=segment?.text||(transcription==='pending'?'转写完成后，原话会显示在这里。':transcription==='not_started'?'这一场还没有转写。在主窗口或资料台开始转写后，原话会显示在这里。':transcription==='no_narration'?'这一场录制时没有麦克风，只有画面和操作记录。':transcription==='failed'?'转写未完成，可继续回看录像。':'当前没有原话。');
    $('currentQuoteTime').hidden=!segment;
    if(segment){$('currentQuoteTime').textContent=formatTime(segment.start);$('currentQuoteTime').onclick=()=>seek(segment.start);}
    const tag=$('currentQuoteSpeaker');tag.textContent=segment?speakerLabel(segment.speaker_id):'';$('currentQuoteSpeakerControl').hidden=!tag.textContent;tag.classList.toggle('is-recorder',!!segment&&Number.isInteger(segment.speaker_id)&&data.speakers?.selected_id===segment.speaker_id);
    $('currentQuoteText').parentElement.scrollTop=0;
  }
  function sync(){syncCurrentQuote();const index=activeSegment(segments,video.currentTime);if(index===current)return;nodes[current]?.classList.remove('active');nodes[current]?.removeAttribute('aria-current');current=index;nodes[current]?.classList.add('active');nodes[current]?.setAttribute('aria-current','true');scrollCurrent();}
  $('follow').onclick=()=>setFollow(!follow);
  lines.addEventListener('wheel',()=>setFollow(false),{passive:true});
  lines.addEventListener('touchstart',()=>setFollow(false),{passive:true});
  lines.addEventListener('pointerdown',event=>{if(event.target===lines)setFollow(false);});
  lines.addEventListener('keydown',event=>{if(['PageDown','PageUp','Home','End','ArrowDown','ArrowUp'].includes(event.key))setFollow(false);});
  function filter(){const query=$('search').value.trim().toLocaleLowerCase();let count=0;nodes.forEach((node,i)=>{node.hidden=!segments[i].text.toLocaleLowerCase().includes(query);if(!node.hidden)count++;});$('lineCount').textContent=count+' 条';$('empty').hidden=count>0;$('empty').textContent=segments.length?'没有匹配的原话。':'没有识别出语音，可以继续查看录像。';}
  $('search').oninput=filter;buildTranscript();video.addEventListener('timeupdate',sync);
  // 定位 reuses this window for the next row of the sheet: the app calls this instead of opening another review.
  let voiceSignature;
  function updateVoiceNotice(){
    const compact=stacked.matches,notice=data.voice_notice,signature=JSON.stringify([compact,notice]);
    if(signature===voiceSignature)return;
    voiceSignature=signature;
    const box=$('voiceNotice'),ranges=notice?.ranges||[];
    box.hidden=!ranges.length;
    if(!ranges.length)return;
    const approximate=notice.source==='meter',multiple=ranges.length>1;
    // The stacked player can have less than 100px for the entire transcript.
    const anchor=compact?$('follow'):$('preprocessingNotice');
    if(box.nextElementSibling!==anchor)anchor.before(box);
    const select=$('voiceTimes'),jump=$('voiceSeek');
    const previous=select.selectedIndex;
    const clock=t=>formatTime(t).replace(/^00:/,'');
    const label=(approximate?'麦克风':'口述轨')+'几乎无声';
    const period=span=>(approximate?'约 ':'')+clock(span.start)+' – '+clock(span.end);
    select.replaceChildren();select.hidden=!multiple;
    if(multiple)ranges.forEach((span,i)=>{
      const option=document.createElement('option');
      option.textContent=(compact?'无声':label)+' '+(i+1)+'/'+ranges.length+' · '+period(span);
      select.append(option);
    });
    if(multiple&&previous>=0&&previous<ranges.length)select.selectedIndex=previous;
    jump.textContent=multiple?'回看':compact?'无声 · '+period(ranges[0]):label+' · '+period(ranges[0])+'　回看';
    jump.title=label+(multiple?'':' · '+period(ranges[0]))+'，从这段之前 1 秒开始回看';
    jump.onclick=select.onchange=()=>root.reviewSeek(Math.max(0,ranges[multiple?select.selectedIndex:0].start-1));
  }
  stacked.addEventListener('change',updateVoiceNotice);
  updateVoiceNotice();
  root.reviewSeek=time=>{initialPositionUsed=true;setFollow(true);if(video.readyState)seek(time);else pendingSeek=time;};
  video.addEventListener('loadedmetadata',()=>{
    ready=true;mediaError=null;status('');scheduleSplit();
    if(pendingSeek!==null){initialPositionUsed=true;seek(pendingSeek);pendingSeek=null;}
    else if(!initialPositionUsed){
      initialPositionUsed=true;
      // An insight evidence card opens the review at its moment; otherwise
      // the calibrated end of recording preparation is the starting point.
      const requested=Number.isFinite(data.initial_time)&&data.initial_time>=0?Math.min(data.initial_time,Math.max(0,video.duration-.05)):null;
      const start=requested??initialReviewTime(data.inputs,video.duration);
      if(!initialPositionTouched&&video.paused&&video.currentTime===0&&start!==null){
        // Seek once in the existing calibrated video clock, without trimming
        // media, shifting events again or starting playback.
        video.currentTime=start;
        status('');
      }
    }
    reportReady();
  });
  video.addEventListener('resize',scheduleSplit);
  video.addEventListener('error',()=>{ready=true;mediaError='录像无法加载，请检查录像.mp4 是否存在，并将资料包完整解压后打开。';status(mediaError,true);reportReady();});
  root.addEventListener('pywebviewready',reportReady);
  video.src=data.video;
  async function native(method,...args){const api=root.pywebview?.api;if(!api||typeof api[method]!=='function')throw new Error('回看窗口尚未连接，请稍后重试。');const result=await api[method](...args);if(!result?.ok)throw new Error(result?.error||'操作未完成。');return result.data;}
  function portablePath(kind){if(kind==='vault'&&!data.vault_path)throw new Error('此离线资料包没有保存原资料库路径。');if(kind==='vault'&&/^(?:[A-Za-z]:[\\/]|\\\\)/.test(data.vault_path))return data.vault_path;const file=kind==='vault'?data.vault_path:kind==='video'?'录像.mp4':kind==='transcript'?'录像.whisper.json':'.';const url=new URL(file,location.href);if(url.protocol!=='file:')return url.href;let path=decodeURIComponent(url.pathname);if(/^\/[A-Za-z]:\//.test(path))path=path.slice(1);return url.hostname?'\\\\'+url.hostname+path.replace(/\//g,'\\'):path.replace(/\//g,'\\');}
  async function copy(kind){resetCopyFeedback();if(data.desktop)await native('copy_path',kind);else{const text=portablePath(kind);try{await navigator.clipboard.writeText(text);}catch(_){const field=document.createElement('textarea');field.value=text;document.body.append(field);field.select();const copied=document.execCommand('copy');field.remove();if(!copied)throw new Error('无法自动复制，路径：'+text);}}status(mediaError||'',!!mediaError);showCopyFeedback();}
  function handle(fn){return async()=>{try{await fn();}catch(error){status(error.message,true);}};}
  const speakerDialog=$('speakerDialog'),speakerAudio=$('speakerAudio');let speakerIdentity=null,speakerSampleEnd=0,speakerBusy=false;
  function stopSpeakerSample(){speakerAudio.pause();speakerAudio.removeAttribute('src');speakerAudio.load();speakerSampleEnd=0;}
  speakerAudio.addEventListener('timeupdate',()=>{if(speakerSampleEnd&&speakerAudio.currentTime>=speakerSampleEnd)speakerAudio.pause();});
  speakerDialog.addEventListener('close',stopSpeakerSample);
  $('closeSpeakers').onclick=()=>speakerDialog.close();
  function openSpeakerDialog(){
    const info=data.speakers;if(!info?.available)return;speakerIdentity=info.transcript_id;
    $('speakerError').hidden=true;$('speakerChoices').replaceChildren();
    const selected=info.speakers.find(s=>s.speaker_id===info.selected_id);
    const share=Number.isFinite(selected?.speech_share)?`${Math.round(selected.speech_share*100)}%`:'尚未统计';
    $('speakerCurrent').textContent=info.selected_id===null?'当前未指定记录者。':`当前记录者：说话人 ${info.selected_id} · 讲述占比 ${share}${Number.isFinite(selected?.speech_seconds)?`（${formatTime(selected.speech_seconds)}）`:''}。占比基于已区分说话人的讲述时长。`;
    $('speakerReason').textContent=({duration_and_level:'已结合讲述时长和典型音量推荐。',ambiguous_speakers:'候选人的表现接近，请试听核对。',insufficient_audio:'音量依据不足，请试听并指定记录者。',too_little_speech:'可比较的讲述太少，请手动选择。',unmeasured:'这份转写保留了编号，但没有音量统计，可手动指定。'})[info.reason]||'请试听后核对记录者。';
    $('speakerSaveScope').textContent=data.desktop?'选择会保存在本场次；重新转写后，编号会重新核对。':'离线页面的修改仅用于本次回看；请在记录器中打开以保存。';
    $('speakerPreprocessHint').hidden=!data.desktop;
    const levels=info.speakers.map(s=>s.median_dbfs).filter(Number.isFinite),loudest=levels.length?Math.max(...levels):null;
    for(const speaker of [...info.speakers,{speaker_id:null}]){
      const row=document.createElement('div');row.className='speaker-choice';const label=document.createElement('label'),radio=document.createElement('input'),copy=document.createElement('span'),name=document.createElement('strong');
      radio.type='radio';radio.name='recorderSpeaker';radio.value=speaker.speaker_id===null?'none':String(speaker.speaker_id);radio.checked=speaker.speaker_id===info.selected_id;
      name.textContent=speaker.speaker_id===null?'暂不指定记录者':`说话人 ${speaker.speaker_id}${speaker.speaker_id===info.suggested_id?'（自动推荐）':''}`;copy.append(name);label.append(radio,copy);row.append(label);
      if(speaker.speaker_id!==null){
        const detail=document.createElement('small'),level=Number.isFinite(speaker.median_dbfs)?(speaker.median_dbfs===loudest?'典型音量最高':`典型音量比最高低 ${Math.round(loudest-speaker.median_dbfs)} dB`):'音量未测得';
        detail.textContent=(Number.isFinite(speaker.speech_seconds)?`讲述 ${formatTime(speaker.speech_seconds)} · ${Math.round(speaker.speech_share*100)}%`:'讲述时长未统计')+'；'+level;copy.append(detail);
        const listen=document.createElement('button');listen.type='button';listen.textContent='试听';listen.setAttribute('aria-label',`试听说话人 ${speaker.speaker_id}`);listen.onclick=async()=>{
          try{video.pause();stopSpeakerSample();if(!data.narration)throw new Error('独立口述音轨不可用，请关闭此面板，在原话列表中播放核对。');speakerAudio.src=data.narration;speakerSampleEnd=speaker.sample_end;speakerAudio.currentTime=speaker.sample_start;await speakerAudio.play();$('speakerError').hidden=true;}
          catch(error){$('speakerError').textContent=error.message;$('speakerError').hidden=false;}
        };row.append(listen);
      }
      $('speakerChoices').append(row);
    }
    speakerDialog.showModal();
  }
  $('speakerSummary').onclick=openSpeakerDialog;$('currentQuoteSpeakerControl').onclick=openSpeakerDialog;
  async function saveSpeaker(automatic){
    if(speakerBusy)return;const chosen=$('speakerChoices').querySelector('input:checked');if(!automatic&&!chosen)return;
    speakerBusy=true;$('saveSpeaker').disabled=true;$('autoSpeaker').disabled=true;
    try{
      const id=automatic||chosen.value==='none'?null:Number(chosen.value);
      if(data.desktop)data.speakers=await native('set_recorder_speaker',id,speakerIdentity,automatic);
      else{if(data.speakers.transcript_id!==speakerIdentity)throw new Error('逐字稿已更新，请重新选择。');if(automatic||id!==data.speakers.selected_id)data.speakers={...data.speakers,selected_id:automatic?data.speakers.suggested_id:id,source:automatic?'auto':'manual'};}
      renderSpeakerSummary();syncCurrentQuote();speakerDialog.close();status(data.desktop?'':'已应用到本次回看；离线页面不保存设置。');
    }catch(error){$('speakerError').textContent=error.message;$('speakerError').hidden=false;}
    finally{speakerBusy=false;$('saveSpeaker').disabled=false;$('autoSpeaker').disabled=false;}
  }
  $('speakerForm').onsubmit=event=>{event.preventDefault();saveSpeaker(false);};$('autoSpeaker').onclick=()=>saveSpeaker(true);
  document.querySelectorAll('[data-copy]').forEach(button=>button.onclick=handle(async()=>{closeFileActions(button!==$('copyPath'));await copy(button.dataset.copy);}));
  $('folder').onclick=handle(async()=>{if(data.desktop){await native('open_folder');}else{await copy('folder');status('资料路径已复制，可粘贴到文件资源管理器中打开。');}});
  document.querySelectorAll('[data-document]').forEach(button=>button.onclick=handle(async()=>{closeFileActions(true);const kind=button.dataset.document;if(data.desktop)await native('open_document',kind);else root.open(kind==='notes'?'复盘.md':'逐字稿.md','_blank');}));
  $('renameSession').hidden=!data.desktop;
  function cancelRename(){$('renameForm').hidden=true;document.querySelector('.session-title-row').hidden=false;}
  $('renameSession').onclick=()=>{$('sessionName').value=data.session_name||'';$('sessionName').placeholder='留空使用游戏／项目名';$('renameForm').hidden=false;document.querySelector('.session-title-row').hidden=true;$('sessionName').focus();$('sessionName').select();};
  $('cancelRename').onclick=cancelRename;
  $('sessionName').addEventListener('keydown',event=>{if(event.key==='Escape'){event.preventDefault();cancelRename();}});
  $('renameForm').addEventListener('submit',async event=>{event.preventDefault();const name=$('sessionName').value.trim();const button=$('renameForm').querySelector('[type=submit]');button.disabled=true;try{const response=await native('rename_session',name);data.session_name=typeof response?.session_name==='string'?response.session_name:name;data.title=typeof response?.title==='string'?response.title:data.session_name||data.game||'体验回看';updateTitle();cancelRename();status('');}catch(error){status(error.message,true);}finally{button.disabled=false;}});

  const alignmentPanel=$('alignmentPanel'),offsetField=$('inputOffset');let restoreMeasured=false;
  function closeAlignment(){previewInputOffset=null;alignmentPanel.hidden=true;inputUI?.update();}
  function previewAlignment(){
    if(!offsetField.checkValidity()||!offsetField.value)return;
    restoreMeasured=false;previewInputOffset=Number(offsetField.value);inputUI?.update();
  }
  $('alignInputs').onclick=()=>{
    closeFileActions();restoreMeasured=false;const alignment=data.inputs?.alignment;
    offsetField.value=String(alignment?.offset_seconds||0);
    $('alignmentHint').textContent=(alignment?.source==='measured'?'已按本片段视频时间自动校准。':alignment?.source==='manual'?'此片段使用手动校准。':'此片段尚无自动校准数据。')+' 仅调整操作显示。';
    $('alignmentError').hidden=true;alignmentPanel.hidden=false;offsetField.focus();offsetField.select();
  };
  $('cancelAlignment').onclick=closeAlignment;
  alignmentPanel.addEventListener('keydown',event=>{if(event.key==='Escape'){event.preventDefault();closeAlignment();$('alignInputs').focus();}});
  offsetField.addEventListener('input',previewAlignment);
  alignmentPanel.querySelectorAll('[data-offset-step]').forEach(button=>button.onclick=()=>{offsetField.value=String(Math.max(-30,Math.min(30,Math.round((Number(offsetField.value)+Number(button.dataset.offsetStep))*1000)/1000)));previewAlignment();});
  $('resetAlignment').onclick=()=>{restoreMeasured=true;previewInputOffset=data.inputs?.alignment?.measured_offset_seconds||0;offsetField.value=String(previewInputOffset);inputUI.update();};
  $('alignmentForm').addEventListener('submit',async event=>{
    event.preventDefault();const submit=event.submitter||alignmentPanel.querySelector('[type=submit]');submit.disabled=true;
    try{
      const value=restoreMeasured?null:Number(offsetField.value);
      const alignment=data.desktop?await native('set_input_offset',value):{...data.inputs?.alignment,offset_seconds:value??data.inputs?.alignment?.measured_offset_seconds??0,source:value===null?'measured':'manual'};
      data.inputs={...data.inputs,alignment};closeAlignment();status(data.desktop?'':'已应用到本次回看；离线页面不保存设置。');
    }catch(error){$('alignmentError').textContent=error.message;$('alignmentError').hidden=false;}
    finally{submit.disabled=false;}
  });

  inputUI=installInputReview();
  // Snapshot refresh never replaces the media source or player. A completed
  // transcript can arrive while the video is playing, seeking or paused.
  let snapshotBusy=false,closed=false,snapshotTimer=null,segmentSignature=JSON.stringify(segments),snapshotRevision=data.revision??null;
  async function refreshSnapshot(){
    if(closed||snapshotBusy||document.hidden||!data.desktop||!root.pywebview?.api?.get_snapshot)return;
    snapshotBusy=true;
    try{const next=await native('get_snapshot',snapshotRevision);if(!next)return;
      snapshotRevision=typeof next.revision==='string'?next.revision:null;
      if(next.unchanged===true)return;
      for(const key of ['session_name','game','title','activity_details','transcription','inputs','vault_path','speakers','narration','preprocessing','voice_notice'])if(Object.hasOwn(next,key))data[key]=next[key];
      updateTitle();updateVoiceNotice();const signature=JSON.stringify(next.segments);
      if(Array.isArray(next.segments)&&signature!==segmentSignature){segments=next.segments;data.segments=segments;segmentSignature=signature;buildTranscript();}
      renderSpeakerSummary();syncCurrentQuote();inputUI.update();
    }catch(error){$('timelineState').title='暂时无法更新回看状态：'+error.message;}
    finally{snapshotBusy=false;}
  }
  snapshotTimer=root.setInterval(refreshSnapshot,2000);root.addEventListener('pywebviewready',refreshSnapshot);document.addEventListener('visibilitychange',()=>{if(!document.hidden)refreshSnapshot();});
  root.addEventListener('pagehide',()=>{closed=true;root.clearInterval(snapshotTimer);inputUI.destroy();});
  refreshSnapshot();

  function installInputReview(){
    const escape=value=>String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
    const deviceName=device=>({keyboard:'键盘 + 鼠标',xbox:'Xbox',dualsense:'DualSense'}[device]||'输入设备');
    const group=inputGroup;
    const mouseIcon='<svg viewBox="0 0 22 28" aria-hidden="true"><path d="M3 10a8 8 0 0 1 16 0v8a8 8 0 0 1-16 0Z"/><path d="M11 2v9M3 11h16"/></svg>';
    const quoteIcon='<svg viewBox="0 0 18 18" aria-hidden="true"><path d="M3 4h12v8H9l-4 3v-3H3Z"/><path d="M6 7h6M6 9h4"/></svg>';
    const clock=t=>{const safe=Math.max(0,t);return `${formatTime(safe)}.${Math.floor(safe%1*10)}`;};
    const preciseClock=t=>{const milliseconds=Math.max(0,Math.round(t*1000));return `${formatTime(Math.floor(milliseconds/1000))}.${String(milliseconds%1000).padStart(3,'0')}`;};
    const timeline=$('inputTimeline'),ruler=document.createElement('div');ruler.className='timeline-ruler';timeline.append(ruler);
    const windowBands=document.createElement('div'),windowLabels=document.createElement('div');
    windowBands.id='timelineWindowStates';windowBands.className='timeline-window-states';windowLabels.className='timeline-window-labels';timeline.append(windowBands,windowLabels);
    const layers=[$('timelineTicks'),ruler,$('timelineSpeech'),$('timelineInputs'),$('timelineGaps'),windowBands,windowLabels];
    const headings=document.querySelector('.timeline-column-headings'),horizontal=document.createElement('div'),grid=document.createElement('div');
    const dpadHeading=document.createElement('span');dpadHeading.textContent='十字键';headings.lastElementChild.before(dpadHeading);
    horizontal.className='timeline-horizontal-scroll';horizontal.setAttribute('aria-label','横向浏览操作轨道');grid.className='timeline-grid';
    const navigation=document.createElement('div'),vertical=document.createElement('div'),scrollSpace=document.createElement('div');
    navigation.className='timeline-navigation';vertical.className='timeline-vertical-scroll';vertical.id='timelineVerticalScroll';vertical.tabIndex=0;
    vertical.setAttribute('aria-label','纵向浏览时间轴，不改变缩放或播放进度');scrollSpace.setAttribute('aria-hidden','true');vertical.append(scrollSpace);
    headings.before(navigation);navigation.append(horizontal,vertical);horizontal.append(grid);grid.append(headings,timeline);
    let projectedScrollTop=0;
    const returnToPlayhead=document.createElement('button');returnToPlayhead.type='button';returnToPlayhead.id='returnToPlayhead';returnToPlayhead.className='timeline-return';returnToPlayhead.hidden=true;
    returnToPlayhead.innerHTML='<svg viewBox="0 0 20 20" aria-hidden="true"><path d="m5 12 5-5 5 5"/></svg><span>播放位置</span>';
    returnToPlayhead.title='回到当前播放位置并恢复跟随';$('inputTimelinePanel').append(returnToPlayhead);
    returnToPlayhead.onclick=()=>{hideInputDetail();setFollow(true);};
    const inputDetail=document.createElement('div');inputDetail.id='inputDetail';inputDetail.className='input-detail';inputDetail.setAttribute('role','tooltip');inputDetail.hidden=true;document.body.append(inputDetail);
    const preprocessed=data.preprocessing?.state==='complete'?data.preprocessing.result:null,focusTab=data.initial_focus?.tab;
    // Q6: a session with judgment instances opens on 问题; a desk click can ask for 体验事件 instead.
    const initialTab=preprocessed&&Findings.isVersion2(preprocessed)?(['problems','events'].includes(focusTab)?focusTab:'problems'):
      (!data.inputs||['disabled','missing','unavailable'].includes(data.inputs.state))&&(data.transcription?.state||'ready')==='ready'?'transcript':'inputs';
    let findings=null,focusApplied=false;
    // Start at 32 px/second: the ruler shows a 2-second interval per grid cell.
    const state={mode:'keys',device:'auto',scope:'all',tab:initialTab,scale:32,viewStart:0,follow:true,signature:'',revision:0,needsRender:false,quote:null,pinned:false,lastInput:'',renderKey:'',lastClock:-1,stopped:false};
    // update() builds these once before any tab can render.
    let source,bands,packed,index,displayIndex,gapIndex,quoteIndex,windowIndex,displayed,packedScale,renderStart=0,raf=0;
    const packedById=()=>new Map(packed.items.map(item=>[item.id,item]));
    $('inputScope').onchange=()=>{state.scope=$('inputScope').value;update();};
    function duration(){return Math.max(Number.isFinite(video.duration)?video.duration:0,source.duration,segments.at(-1)?.end||0,1);}
    function syncVerticalScroll(){
      vertical.style.marginTop=headings.offsetHeight+'px';vertical.style.marginBottom=(horizontal.offsetHeight-horizontal.clientHeight)+'px';
      const height=vertical.clientHeight;if(!height)return;
      // A single native scroll surface controls the virtual timeline; its
      // height is bounded even for extremely long recordings and high zoom.
      scrollSpace.style.height=Math.max(height,Math.min(1000000,duration()*state.scale))+'px';
      const maxStart=Math.max(0,duration()-timeline.clientHeight/state.scale),range=vertical.scrollHeight-height;
      const top=maxStart?state.viewStart/maxStart*range:0;
      if(Math.abs(vertical.scrollTop-top)>.5)vertical.scrollTop=top;
      projectedScrollTop=vertical.scrollTop;
    }
    function glyph(item){if(item.movement)return `<span class="movement-glyph">${escape(item.direction||'•')}</span>`;if(item.device==='mouse'){const fill=item.code==='MouseLeft'?'<path fill="currentColor" stroke="none" d="M4 10a7 7 0 0 1 6-7v7Z"/>':item.code==='MouseRight'?'<path fill="currentColor" stroke="none" d="M12 3a7 7 0 0 1 6 7h-6Z"/>':item.code==='MouseMiddle'?'<rect fill="currentColor" x="9" y="4" width="4" height="7" rx="2"/>':'';const direction=item.direction||({WheelUp:'↑',WheelDown:'↓',WheelLeft:'←',WheelRight:'→',MouseX1:'4',MouseX2:'5'}[item.code])||'';return mouseIcon.replace('</svg>',fill+'</svg>')+(direction?`<span class="mouse-arrow">${escape(direction)}</span>`:'');}if(item.kind==='axis')return `<span class="axis-glyph">${item.code==='LeftStick'?'L':'R'}<span>${escape(item.direction||'•')}</span></span>`;if(/^D[Pp]ad/.test(item.code))return `<span class="dpad-glyph"><svg viewBox="0 0 18 18" aria-hidden="true"><path d="M6 1h6v5h5v6h-5v5H6v-5H1V6h5Z"/></svg><span>${escape(inputLabel(item))}</span></span>`;return escape(inputLabel(item));}
    function inputMessage(){if(source.state==='disabled'&&source.error?.includes('旧场次'))return '旧场次没有操作记录';if(source.state==='complete'&&!source.intervals.length&&source.gaps.some(gap=>gap.discarded_events))return '本片段未保存有效操作记录';return ({missing:'此场次没有操作记录',disabled:'此场次未启用操作记录',failed:'操作记录采集失败',unavailable:'操作记录文件不可用',invalid:'操作记录文件不可用',interrupted:'操作记录未完整保存',pending:'操作记录正在保存',recording:'操作记录正在保存'}[source.state]||'');}
    function gapName(gap){return gap.preparation?'录制准备':({focus:'已切出目标程序',focus_lost:'已切出目标程序',disconnect:'设备连接中断',device_disconnected:'设备连接中断',error:'采集异常'}[gap.type]||'采集缺口');}
    function seekKeep(time,followPlayback=true){if(!video.readyState)return;const limit=Number.isFinite(video.duration)?video.duration:duration();video.currentTime=Math.max(0,Math.min(limit,time));setFollow(followPlayback);render(followPlayback);}
    // 「问题」「体验事件」是同一份整理结果的两个视图，共用一个面板和一组筛选（ui/findings.js）。
    function setTab(tab){if(tab==='transcript'&&$('transcriptTab').disabled)return;if(tab==='events'&&$('eventsTab').hidden)return;if(tab==='problems'&&$('problemsTab').hidden)return;state.tab=tab;const findingsTab=tab==='problems'||tab==='events';$('inputTab').setAttribute('aria-selected',String(tab==='inputs'));$('transcriptTab').setAttribute('aria-selected',String(tab==='transcript'));$('problemsTab').setAttribute('aria-selected',String(tab==='problems'));$('eventsTab').setAttribute('aria-selected',String(tab==='events'));$('inputTimelinePanel').hidden=tab!=='inputs';lines.hidden=tab!=='transcript';$('transcriptTools').hidden=tab!=='transcript';$('transcriptSearch').hidden=tab!=='transcript';$('experienceEvents').hidden=!findingsTab;$('experienceEvents').setAttribute('aria-labelledby',tab==='problems'?'problemsTab':'eventsTab');if(findings&&findingsTab&&findings.state.view!==tab)findings.setView(tab);$('follow').hidden=findingsTab;$('empty').hidden=tab!=='transcript'||nodes.some(node=>!node.hidden);closeQuote();if(tab==='transcript')scrollCurrent();else if(tab==='inputs')render(true);}
    $('inputTab').onclick=()=>setTab('inputs');$('transcriptTab').onclick=()=>setTab('transcript');$('problemsTab').onclick=()=>setTab('problems');$('eventsTab').onclick=()=>setTab('events');
    for(const button of [$('inputTab'),$('transcriptTab'),$('problemsTab'),$('eventsTab')])button.addEventListener('keydown',event=>{if(['ArrowLeft','ArrowRight','Home','End'].includes(event.key)){event.preventDefault();const tabs=[$('inputTab'),$('transcriptTab'),$('problemsTab'),$('eventsTab')].filter(tab=>!tab.hidden&&!tab.disabled),i=tabs.indexOf(button);const next=event.key==='Home'?tabs[0]:event.key==='End'?tabs.at(-1):tabs[(i+(event.key==='ArrowLeft'?-1:1)+tabs.length)%tabs.length];if(next){next.click();next.focus();}}});
    const eventDialog=$('eventDialog'),eventForm=$('eventForm');let editingEvent=null,eventSaving=false;
    const eventFields=['title','summary','issue','notes'];
    const editClock=seconds=>{const n=Math.round(seconds*1000);return `${formatTime(n/1000)}.${String(n%1000).padStart(3,'0')}`;};
    function parseEventClock(text){const s=text.trim();if(/^\d+(?:\.\d{1,3})?$/.test(s))return Number(s);const m=/^(?:(\d+):)?([0-5]?\d):([0-5]\d)(?:\.(\d{1,3}))?$/.exec(s);if(!m)throw new Error('时间请填写 时:分:秒 或秒数，可精确到毫秒。');return Number(m[1]||0)*3600+Number(m[2])*60+Number(m[3])+Number('0.'+(m[4]||'0'));}
    function editEvent(event,editing){
      editingEvent={...editing,event_id:event.id};eventForm.reset();$('eventEditError').hidden=true;
      for(const field of ['start','end'])$('eventEdit'+field).value=editClock(event[field]);
      const pieces=String(event.summary||'').split(/(?:^|\n)\s*备注[：:]\s*/);
      for(const field of eventFields)$('eventEdit'+field).value=field==='summary'?pieces[0]:field==='notes'?[...pieces.slice(1),event.notes].filter(Boolean).join('\n'):event[field]||'';
      eventDialog.showModal();$('eventEdittitle').focus();
    }
    const closeEditor=()=>{if(!eventSaving)eventDialog.close();};
    $('cancelEventEdit').onclick=closeEditor;$('closeEventEdit').onclick=closeEditor;
    eventDialog.addEventListener('cancel',event=>{if(eventSaving)event.preventDefault();});
    eventForm.onsubmit=async event=>{
      event.preventDefault();if(eventSaving||!editingEvent)return;
      const error=$('eventEditError');error.hidden=true;
      try{
        const fields=Object.fromEntries(eventFields.map(field=>[field,$('eventEdit'+field).value]));
        fields.start=parseEventClock($('eventEditstart').value);fields.end=parseEventClock($('eventEditend').value);
        if(fields.end<fields.start)throw new Error('结束时间不能早于开始时间。');
        eventSaving=true;$('saveEventEdit').disabled=true;
        data.preprocessing=await native('edit_event',{...editingEvent,fields});updateEvents();eventDialog.close();status('');
      }catch(problem){error.textContent=problem.message;error.hidden=false;}
      finally{eventSaving=false;$('saveEventEdit').disabled=false;}
    };
    let eventSignature='';
    function updateEvents(){
      const info=data.preprocessing||{state:'none'},signature=JSON.stringify(info);if(signature===eventSignature)return;eventSignature=signature;
      const result=info.state==='complete'?info.result:null,notice=$('preprocessingNotice'),panel=$('experienceEvents'),version2=!!result&&Findings.isVersion2(result);
      const problems=version2?result.instances.filter(item=>Findings.groupOf(Findings.typeOf(item)) in Findings.PROBLEM).length:0;
      $('problemsTab').hidden=!version2;$('problemsTab').textContent=`问题 ${problems}`;
      $('eventsTab').hidden=!result;$('eventsTab').textContent=result?`体验事件 ${result.events.length}`:'体验事件';
      const messages=version2?[info.notice,info.editing?.error].filter(Boolean):[];
      notice.hidden=info.state==='none'||(!!result&&!messages.length);notice.textContent=result?messages.join('。'):[info.label,info.reason].filter(Boolean).join('。');
      if(!result){findings?.update(null);panel.replaceChildren();if(state.tab==='events'||state.tab==='problems')setTab((data.transcription?.state||'ready')==='ready'?'transcript':'inputs');return;}
      if(version2){
        if(!findings)findings=Findings.create(panel,{state:{view:state.tab==='events'?'events':'problems'},clock:formatTime,
          editable:()=>!!(data.desktop&&data.preprocessing?.editing?.result_sha256),
          onSeek:time=>seekKeep(time,false),
          onPlay:seek,
          onEdit:id=>{const current=data.preprocessing;editEvent(current.result.events.find(event=>event.id===id),current.editing);},
          onView:view=>{if(state.tab!==view)setTab(view);}});
        panel.classList.add('findings');findings.update({result,activities:info.activities||[],bugs:info.bugs||{}});findings.setTime(video.currentTime||0);
        if(!focusApplied&&data.initial_focus?.event){focusApplied=true;const id=data.initial_focus.event;root.requestAnimationFrame(()=>findings.openEvent(id,{playhead:true}));}
        return;
      }
      // Version 1 results have no judgment instances: the events keep their original layout.
      findings?.update(null);panel.classList.remove('findings');if(state.tab==='problems')setTab('events');
      panel.replaceChildren();
      const jump=(time,label,cls='event-jump')=>`<button class="${cls}" data-event-time="${time}" title="定位原始录像">${escape(label)}</button>`;
      const basis={explicit:'你明确说出的体验',observed:'从画面与操作整理',inferred:'待核实的推测'},kind={friction:'遇到阻碍',positive:'顺畅体验',routine:'正常过程',question:'疑问'};
      const content=event=>{const parts=String(event.summary||'').split(/(?:^|\n)\s*备注[：:]\s*/),notes=[...parts.slice(1),event.notes].filter(Boolean).join('\n');return `<p class="event-description">${escape(parts[0])}</p>${event.context?`<p class="event-context">上下文：${escape(event.context)}</p>`:''}${event.issue?`<div class="event-issue"><strong>问题与感受</strong><p>${escape(event.issue)}</p></div>`:''}${notes?`<p class="event-notes">备注：${escape(notes)}</p>`:''}`;};
      const judgmentKind={confusion:'困惑',obstacle:'阻碍',cost:'操作成本',positive:'正向体验',negative:'负面评价',expectation:'预期',suggestion:'建议',self_correction:'自我修正',observation:'观察'};
      const judgments=event=>(result.instances||[]).filter(item=>item.event_id===event.id).map(item=>{
        const said=Math.min(...item.said.map(ref=>ref.start)),refers=item.refers_to;
        const referred=refers.basis==='earlier_session'?`<span title="${escape(refers.note||'')}">指 本场之前</span>`:jump(refers.start,`指 ${formatTime(refers.start)}–${formatTime(refers.end)}`),compared=item.compare_to?jump(item.compare_to.start,`对照 ${formatTime(item.compare_to.start)}`):'';
        return `<div class="event-question" data-instance-id="${escape(item.id)}"><div class="event-meta">${jump(said,`说 ${formatTime(said)}`)}${referred}${compared}<span>${escape(judgmentKind[item.kind]||item.kind)}</span></div><p>${escape(item.statement)}</p>${item.issue_tags.length?`<small>议题：${item.issue_tags.map(escape).join('、')}</small>`:''}</div>`;
      }).join('');
      const related=(field,key,heading)=>result[field]?.length?`<section class="event-related"><h3>${heading}</h3>${result[field].map(item=>{const event=result.events.find(e=>e.id===item.event_id);return `<div class="event-question">${event?jump(event.start,event.title,'event-reference'):''}<p>${escape(item[key])}</p><small>${escape(item.reason)}</small></div>`;}).join('')}</section>`:'';
      panel.innerHTML=`<div class="event-intro"><p>${escape(result.summary)}</p><details class="event-coverage"><summary>查看整理范围与资料限制</summary><p>画面检查：${result.coverage.video_ranges.length?result.coverage.video_ranges.map(r=>`${formatTime(r.start)}–${formatTime(r.end)}`).join('、'):'未检查'}</p><p>原话：${({full:'全部',partial:'部分',none:'未检查'})[result.coverage.transcript]}；操作：${({full:'全部',partial:'部分',none:'未检查'})[result.coverage.inputs]}</p>${result.coverage.limitations.map(s=>`<p>${escape(s)}</p>`).join('')}</details></div>`+
        result.events.map(event=>`<article class="experience-event"><div class="event-meta">${jump(event.start,`${formatTime(event.start)}–${formatTime(event.end)}`)}<span>${escape(kind[event.kind]||'体验')}${event.manually_edited?' · 已校准':''}</span>${data.desktop&&info.editing?.result_sha256?`<button class="event-edit" data-edit-event="${escape(event.id)}" aria-label="编辑体验事件">编辑</button>`:''}</div><h3>${jump(event.start,event.title,'event-title')}</h3><p class="event-basis">${escape(basis[event.basis])}</p>${content(event)}${judgments(event)}<details class="event-evidence"><summary><span class="evidence-expand">展开证据</span><span class="evidence-collapse">收起证据</span> · ${event.evidence.length} 条</summary>${event.evidence.map(ref=>`<div class="event-evidence-row">${jump(ref.start,`${formatTime(ref.start)} · ${{quote:'原话',quote_words:'原话节选',video:'画面',input:'操作'}[ref.kind]}`)}<p${['quote','quote_words'].includes(ref.kind)?' class="event-quote"':''}>${escape(ref.text)}</p></div>`).join('')}</details></article>`).join('')+
        (!result.events.length?'<p class="event-empty">本轮没有提取出有充分依据的体验事件。</p>':'')+related('ideas','idea','值得展开的想法')+related('questions','question','可选补充')+
        (result.questions?.length?'<p class="event-footnote">这些问题可以之后补充，不影响本轮整理完成。</p>':'');
      if(info.editing?.error){const error=document.createElement('p');error.className='event-notes';error.textContent=info.editing.error;panel.prepend(error);}
      if(info.notice){const message=document.createElement('p');message.className='preprocessing-notice';message.setAttribute('role','status');message.textContent=info.notice;panel.prepend(message);}
      panel.querySelectorAll('[data-edit-event]').forEach(button=>button.onclick=()=>editEvent(result.events.find(event=>event.id===button.dataset.editEvent),info.editing));
      panel.querySelectorAll('[data-event-time]').forEach(button=>button.onclick=()=>seekKeep(Number(button.dataset.eventTime),false));
      panel.querySelectorAll('.event-evidence').forEach(details=>details.addEventListener('toggle',()=>{
        if(!details.open&&details.dataset.wasOpen==='true'){
          const article=details.closest('.experience-event');panel.scrollTop+=article.getBoundingClientRect().top-panel.getBoundingClientRect().top;
        }
        details.dataset.wasOpen=String(details.open);
      }));
    }
    // Device diagrams are static geometry; activity only changes fills and axes.
  const keyboardRows = [
    [['Esc','Escape'],['1'],['2'],['3'],['4'],['5'],['6'],['7'],['8'],['9'],['0'],['−','Minus'],['⌫','Backspace','wide']],
    [['Tab','Tab','wide'],['Q'],['W'],['E'],['R'],['T'],['Y'],['U'],['I'],['O'],['P'],['['],[']']],
    [['Caps','CapsLock','wide'],['A'],['S'],['D'],['F'],['G'],['H'],['J'],['K'],['L'],[';'],['↵','Enter','wide']],
    [['Shift','Shift','wider'],['Z'],['X'],['C'],['V'],['B'],['N'],['M'],[','],['.'],['↑','ArrowUp'],['Shift','ShiftRight','wide']],
    [['Ctrl','Control','wide'],['Win','Meta'],['Alt'],['Space','Space','space'],['Alt','AltRight'],['←','ArrowLeft'],['↓','ArrowDown'],['→','ArrowRight']]
  ];
  function keyboardMarkup() {
    return `<div class="keyboard-mouse"><div class="keyboard" aria-label="键盘">${keyboardRows.map(row => `<div class="key-row">${row.map(([label,code,wide]) => `<span class="device-key ${wide||''}" data-control="${escape(code||label)}">${escape(label)}</span>`).join('')}</div>`).join('')}</div><div class="mouse-device"><svg viewBox="0 0 62 124" aria-label="鼠标"><path class="mouse-shell" d="M5 33a26 26 0 0 1 52 0v43a26 26 0 0 1-52 0Z"/><path class="mouse-control" data-control="MouseLeft" d="M8 33A23 23 0 0 1 29 10v35H8Z"/><path class="mouse-control" data-control="MouseRight" d="M33 10a23 23 0 0 1 21 23v12H33Z"/><rect class="mouse-wheel" x="28" y="24" width="6" height="14" rx="3"/><text class="mouse-motion" data-control="MouseMove" x="31" y="76">↗</text><text x="31" y="121" text-anchor="middle" fill="var(--muted)" font-size="9">鼠标</text></svg></div></div>`;
  }
  function controllerMarkup(device) {
    const ps = device === 'dualsense';
    const control = (code,shape,label,x,y) => `<g><${shape} class="control" data-control="${code}" ${shape==='circle' ? `cx="${x}" cy="${y}" r="13"` : `x="${x-24}" y="${y-10}" width="48" height="20" rx="7"`}/>${label ? `<text x="${x}" y="${y}">${label}</text>` : ''}</g>`;
    const stick = (code,x,y) => `<g><circle class="control" data-control="${code}" cx="${x}" cy="${y}" r="24"/><circle class="stick-nub" data-nub="${code}" cx="${x}" cy="${y}" r="9"/><path class="axis-arrow" data-arrow="${code}" d="M${x} ${y+9}v-18m-5 5 5-5 5 5"/><text class="minor-label" x="${x}" y="${y+35}">${code==='LeftStick'?'L':'R'}</text></g>`;
    const dpad = (x,y) => `<g>${[['DpadUp',x,y-13,'↑'],['DpadDown',x,y+13,'↓'],['DpadLeft',x-13,y,'←'],['DpadRight',x+13,y,'→']].map(([code,cx,cy,label])=>`<rect class="control" data-control="${code}" x="${cx-7}" y="${cy-7}" width="14" height="14" rx="3"/><text x="${cx}" y="${cy}" style="font-size:10px">${label}</text>`).join('')}</g>`;
    const symbols = ps ? [['Triangle','△',334,69],['Circle','○',356,91],['Cross','×',334,113],['Square','□',312,91]] : [['Y','Y',334,69],['B','B',356,91],['A','A',334,113],['X','X',312,91]];
    return `<svg class="controller ${ps?'dualsense':'xbox'}" viewBox="0 0 460 211" role="img" aria-label="${deviceName(device)} 设备图"><path class="controller-shell" d="M120 44C101 44 84 53 79 76L60 163c-5 24 14 36 30 23l44-41h192l44 41c16 13 35 1 30-23l-19-87c-5-23-22-32-41-32Z"/>${control(ps?'L2':'LT','rect',ps?'L2':'LT',137,13)}${control(ps?'R2':'RT','rect',ps?'R2':'RT',323,13)}<rect class="trigger-meter" data-meter="${ps?'L2':'LT'}" x="113" y="20" width="0" height="3" rx="1"/><rect class="trigger-meter" data-meter="${ps?'R2':'RT'}" x="299" y="20" width="0" height="3" rx="1"/>${control(ps?'L1':'LB','rect',ps?'L1':'LB',137,39)}${control(ps?'R1':'RB','rect',ps?'R1':'RB',323,39)}${ps?'<rect class="controller-detail" x="178" y="59" width="104" height="41" rx="7"/>':'<circle class="controller-detail" cx="230" cy="73" r="12"/><text class="minor-label" x="230" y="73">X</text>'}${stick('LeftStick',ps?181:128,ps?130:88)}${stick('RightStick',279,130)}${dpad(ps?126:183,ps?94:132)}${symbols.map(([code,label,x,y])=>control(code,'circle',label,x,y)).join('')}<text class="controller-name" x="230" y="192">${ps?'DualSense':'Xbox'}</text></svg>`;
  }
  let renderedDevice = '';
  // The companion is shorter than any diagram at its drawn size: shrink the whole diagram (keys, sticks, extra row) to the
  // room the panel leaves, keeping its proportions. Runs on panel resize and when the shown keys change, not every frame.
  function fitDevice(){const view=$('deviceView'),body=$('inputBody');if(view.hidden||body.hidden)return;view.style.zoom='';
    const overflow=body.scrollHeight-body.clientHeight;if(overflow>0)view.style.zoom=String(Math.max(.4,Math.floor((1-(overflow+1)/view.offsetHeight)*1000)/1000));}
  new ResizeObserver(fitDevice).observe($('inputBody'));
  function renderDevice(device,active,time) {
    if (renderedDevice !== device) { $('deviceView').innerHTML = device === 'keyboard' ? keyboardMarkup() : controllerMarkup(device); renderedDevice = device; }
    const visible = active.filter(item => group(item.device) === device);
    const aliases={ShiftLeft:'Shift',ControlLeft:'Control',AltLeft:'Alt',WinLeft:'Meta',BracketLeft:'[',BracketRight:']',Semicolon:';',Comma:',',Period:'.',DPadUp:'DpadUp',DPadDown:'DpadDown',DPadLeft:'DpadLeft',DPadRight:'DpadRight',LS:'LeftStick',L3:'LeftStick',RS:'RightStick',R3:'RightStick'};
    const diagramCode=item=>aliases[item.code]||(item.device==='keyboard'?item.code.replace(/^Key/, ''):item.code);
    const byCode = new Map(visible.map(item => [diagramCode(item),item]));
    const highlight=(el,item)=>{
      const strength=inputHighlight(item,time);el.classList.toggle('active',!!item?.active);el.classList.toggle('recent',!!item&&!item.active);
      el.style.setProperty('--input-strength',strength.toFixed(3));el.style.setProperty('--input-intensity',(strength*100).toFixed(1)+'%');
    };
    $('deviceView').querySelectorAll('[data-control]').forEach(el => { const item=byCode.get(el.dataset.control);highlight(el,item);if(item?.kind==='motion')el.textContent=item.direction||'↗'; });
    $('deviceView').querySelectorAll('[data-meter]').forEach(el => {const item=byCode.get(el.dataset.meter);highlight(el,item);el.setAttribute('width',String(48*(item?.value||0)));});
    $('deviceView').querySelectorAll('[data-arrow]').forEach(el => { const item=byCode.get(el.dataset.arrow);highlight(el,item?.kind==='axis'?item:null);const angle = {'↑':0,'↗':45,'→':90,'↘':135,'↓':180,'↙':225,'←':270,'↖':315}[item?.direction]||0; const circle=$('deviceView').querySelector(`[data-control="${el.dataset.arrow}"]`); el.setAttribute('transform',`rotate(${angle} ${circle.getAttribute('cx')} ${circle.getAttribute('cy')})`); });
    const controls=new Set([...$('deviceView').querySelectorAll('[data-control]')].map(el=>el.dataset.control));let extras=$('deviceView').querySelector('.device-extra');if(!extras){extras=document.createElement('div');extras.className='device-extra';$('deviceView').append(extras);}
    const extraKeys=[...byCode].filter(([code])=>!controls.has(code)),signature=extraKeys.map(([code,item])=>code+'/'+item.id).join('|');
    if(extras.dataset.signature!==signature){extras.dataset.signature=signature;extras.innerHTML=extraKeys.map(([code,item])=>`<span class="keycap" data-extra-code="${escape(code)}" title="${escape(item.label||item.code)}">${glyph(item)}</span>`).join('');}
    extras.querySelectorAll('[data-extra-code]').forEach(el=>highlight(el,byCode.get(el.dataset.extraCode)));extras.hidden=!extras.childElementCount;
  }

    function renderInput(time){
      const gaps=intervalsInRange(gapIndex,time,time+.000001),gap=gaps[0];
      // A disconnected controller can coexist with valid keyboard input. The
      // capture layer filters missing spans; never erase another device here.
      const active=recentInputs(index,time);
      const device=state.device==='auto'?meaningfulDevice(source.intervals,time):state.device;
      const message=active.length?'':gap?gapName(gap):inputMessage();
      // Diagram color is media-time evidence, not a wall-clock CSS animation.
      // Refresh it even when the set of recent keys has not changed.
      const key=[state.mode,device,message,...active.map(item=>item.id+':'+item.active)].join('|');
      if(state.mode==='device'&&(key!==state.lastInput||active.some(item=>!item.active)))renderDevice(device,active,time);
      if(key===state.lastInput)return;state.lastInput=key;
            $('inputState').textContent=gap?(gap.reason||gapName(gap)):message?(source.error||message):active.length?'':source.capture_notice||'';
      $('inputState').classList.toggle('is-gap',!!gap);$('inputState').title=message;
      $('currentKeys').hidden=state.mode!=='keys'||!!message;$('deviceView').hidden=state.mode!=='device'||!!message;
      if(state.mode==='device')fitDevice();
      $('currentKeys').innerHTML=active.map(item=>`<div class="current-item" data-recent-id="${escape(item.id)}"><span class="keycap ${item.active?'active':'recent'}">${glyph(item)}</span><span>${escape(/^D[Pp]ad/.test(item.code)?'十字键':item.label||item.code)}${item.value!=null&&item.kind!=='button'?` · ${Math.round(item.value*100)}%`:''}</span></div>`).join('');
    }
    document.querySelectorAll('[data-input-mode]').forEach(button=>button.onclick=()=>{state.mode=button.dataset.inputMode;document.querySelectorAll('[data-input-mode]').forEach(node=>node.setAttribute('aria-pressed',String(node===button)));$('inputBody').hidden=state.mode==='collapsed';$('deviceSelectLabel').hidden=state.mode!=='device';$('inputPanel').classList.toggle('is-collapsed',state.mode==='collapsed');state.lastInput='';renderInput(video.currentTime);});
    $('deviceSelect').onchange=event=>{state.device=event.target.value;state.lastInput='';renderInput(video.currentTime);};
    function geometry(){
      const styles=getComputedStyle(textPane),n=name=>parseFloat(styles.getPropertyValue(name));
      const g={time:n('--time-width'),speech:n('--speech-width'),direction:n('--direction-width'),pointing:n('--pointing-width'),dpad:packed.counts.dpad?48:0};
      dpadHeading.style.visibility=g.dpad?'visible':'hidden';
      g.other=Math.max(44,packed.widths.other.reduce((sum,width)=>sum+width+4,4),horizontal.clientWidth-g.time-g.speech-g.direction-g.pointing-g.dpad);
      for(const channel of ['time','speech','direction','pointing','dpad','other'])grid.style.setProperty('--'+channel+'-width',g[channel]+'px');
      grid.style.width=(g.time+g.speech+g.direction+g.pointing+g.dpad+g.other)+'px';
      return g;
    }
    function column(item,g){const channel=item.channel,left=g.time+g.speech+(channel==='direction'?0:channel==='pointing'?g.direction:channel==='dpad'?g.direction+g.pointing:g.direction+g.pointing+g.dpad);return item.fixed?{left:left+5,width:g[channel]-10}:{left:left+4+packed.widths[channel].slice(0,item.lane).reduce((sum,width)=>sum+width+4,0),width:packed.widths[channel][item.lane]};}
    function repack(){packed=packInputIntervals(bands,{scale:state.scale});displayIndex=intervalIndex(packed.items,'displayEnd');displayed=packedById();packedScale=state.scale;}
    function pointerTime(event,item){return event?.clientY!=null?state.viewStart+(event.clientY-timeline.getBoundingClientRect().top)/state.scale:item.start;}
    function hideInputDetail(){inputDetail.hidden=true;}
    function showInputDetail(item,event){
      const time=pointerTime(event,item),sample=inputSampleAt(item,time),label=sample?.label||item.label||item.code;
      const value=sample?.value!=null?` · ${Math.round(sample.value*100)}%`:'';
      const detail=sample?`${sample.direction||inputLabel(sample)}${item.activity&&time>=sample.end?' · 上次输入（已松开）':''}${value}${sample.x!=null?` · X ${sample.x} / Y ${sample.y}`:''}`:item.end===item.start?'瞬时操作':'此刻已松开';
      const press=sample||item,hold=isLongPress(press)?` · 长按${press.end_reason?'至少':''} ${(press.end-press.start).toFixed(2)} 秒`:'';
      const windowState=source.recording_scope==='all'?windowStateAt(windowIndex,Math.max(item.start,Math.min(time,Math.max(item.start,item.end-1e-9)))):null;
      const windowNote=windowState==='background'?'游戏在后台 · 此操作不代表游戏已接收':windowState==='unknown'?'窗口状态未知':'';
      const endNote=({release_unobserved:'未收到松开消息，仅保留到最后确认按下；实际松开时刻未知。',state_unavailable:'按键状态无法继续核对，仅保留到最后确认按下。',recording_end:'录制结束时仍未收到松开消息，仅保留到最后确认按下。'})[press.end_reason]||'';
      inputDetail.innerHTML=`<time>${preciseClock(item.start)} — ${preciseClock(item.end)}</time><strong>${escape(deviceName(group(sample?.device||item.device))+' · '+label+hold)}</strong><span>${preciseClock(Math.max(item.start,time))} · ${escape(detail.trim()||'持续中')}</span>${endNote?`<span class="input-window-note">${escape(endNote)}</span>`:''}${windowNote?`<span class="input-window-note">${windowNote}</span>`:''}`;
      inputDetail.hidden=false;const rect=event?.currentTarget?.getBoundingClientRect()||timeline.getBoundingClientRect();
      inputDetail.style.left=Math.max(12,Math.min(root.innerWidth-inputDetail.offsetWidth-12,(event?.clientX??rect.right)+14))+'px';
      inputDetail.style.top=Math.max(12,Math.min(root.innerHeight-inputDetail.offsetHeight-12,(event?.clientY??rect.top)+14))+'px';
    }
    function inputMarks(item){
      if(!item.fixed||!item.samples)return '';
      const start=Math.max(item.start,state.viewStart-1),end=state.viewStart+timeline.clientHeight/state.scale+1;
      let lastPixel=-Infinity;
      return intervalsInRange(item.markIndex,start,end).map(sample=>{
        const top=(sample.start-item.start)*state.scale;
        if(top-lastPixel<2)return ''; // Coincident samples share one timing mark.
        lastPixel=top;
        return `<span class="input-mark" style="top:${top}px" aria-hidden="true"></span>`;
      }).join('');
    }
    function heldSections(item){
      if(!item.activity||!item.samples)return '';
      return intervalsInRange(item.sampleIndex,renderStart,state.viewStart+timeline.clientHeight/state.scale*1.5)
        .filter(isLongPress).map(sample=>`<span class="held-section" data-held-id="${escape(sample.id)}" style="top:${(sample.start-item.start)*state.scale}px;height:${(sample.end-sample.start)*state.scale}px" aria-hidden="true"></span>`).join('');
    }
    function holdLabels(item){
      // Non-fixed single holds already use the bar's ordinary sticky key label.
      const holds=item.activity?intervalsInRange(item.sampleIndex,renderStart,state.viewStart+timeline.clientHeight/state.scale*1.5).filter(isLongPress):item.fixed&&isLongPress(item)?[item]:[];
      return holds.map(sample=>`<span class="hold-label" data-held-start="${sample.start}" data-held-end="${sample.end}" data-held-code="${escape(inputLabel(sample))}" style="top:${(sample.start-item.start)*state.scale}px" aria-hidden="true">${glyph(sample)}</span>`).join('');
    }
    function rebuild(){
      if(packedScale!==state.scale)repack();
      const g=geometry(),height=timeline.clientHeight,span=height/state.scale;hideInputDetail();
      renderStart=Math.max(0,state.viewStart-span*.5);const end=Math.min(duration(),state.viewStart+span*1.5);
      const visible=intervalsInRange(displayIndex,renderStart,end),quotes=intervalsInRange(quoteIndex,renderStart,end),gaps=gapVisualBands(intervalsInRange(gapIndex,renderStart,end),renderStart,end,state.scale);
      const tickStep=state.scale<24?5:state.scale<46?2:1,ticks=[];
      for(let t=Math.ceil(renderStart/tickStep)*tickStep;t<=end;t+=tickStep)ticks.push(`<div class="time-tick" style="top:${(t-renderStart)*state.scale}px"><time>${formatTime(t)}</time></div>`);
      $('timelineTicks').innerHTML=ticks.join('').replace(/<time>.*?<\/time>/g,'');ruler.innerHTML=ticks.join('');
      $('timelineInputs').innerHTML=visible.map(item=>{const c=column(item,g);return `<button class="key-bar${isLongPress(item)?' long-press':''}${item.activity?' activity-band':''}${item.fixed?' fixed-band':''}${item.end===item.start?' instant':''}" data-input-id="${escape(item.id)}" data-start="${item.start}" data-end="${item.end}" data-lane="${item.lane}" data-channel="${item.channel}" style="top:${(item.start-renderStart)*state.scale}px;height:${(item.displayEnd-item.start)*state.scale}px;left:${c.left}px;width:${c.width}px" aria-label="${escape(`${deviceName(group(item.device))} ${item.label||item.code}，${isLongPress(item)?'长按，':''}${clock(item.start)} 至 ${clock(item.end)}，点击定位`)}" aria-describedby="inputDetail"><span class="bar-glyph">${glyph(item)}</span><span class="bar-duration" style="height:${Math.max(1,(item.end-item.start)*state.scale)}px" aria-hidden="true"></span>${heldSections(item)}${inputMarks(item)}${holdLabels(item)}</button>`;}).join('');
      $('timelineSpeech').innerHTML=quotes.map(item=>`<button class="quote-bar${state.pinned&&state.quote===item.index?' pinned':''}" data-quote="${item.index}" style="top:${(item.start-renderStart)*state.scale}px;height:${(item.end-item.start)*state.scale}px;left:${g.time+7}px;width:${g.speech-14}px" aria-label="原话 ${item.index+1}，${clock(item.start)}，点击固定全文">${quoteIcon}<span>${String(item.index+1).padStart(2,'0')}</span></button>`).join('');
      $('timelineGaps').innerHTML=gaps.map(gap=>`<div class="timeline-gap${gap.preparation?' preparation':''}" style="top:${(gap.start-renderStart)*state.scale}px;height:${(gap.end-gap.start)*state.scale}px;left:${g.time+g.speech}px" title="${escape(gap.reason||gapName(gap))}"><span>${escape(gapName(gap))}</span></div>`).join('');
      const windowRanges=source.recording_scope==='all'?windowStateBands(windowIndex,renderStart,end).filter(row=>row.state!=='foreground'):[];
      windowBands.innerHTML=windowRanges.map(row=>`<div class="timeline-window-band ${row.state}" data-window-state="${row.state}" data-start="${row.start}" data-end="${row.end}" style="top:${(row.start-renderStart)*state.scale}px;height:${(row.end-row.start)*state.scale}px;left:${g.time+g.speech}px" aria-label="${row.state==='background'?'游戏在后台':'窗口状态未知'}，${clock(row.start)} 至 ${clock(row.end)}"></div>`).join('');
      windowLabels.innerHTML=windowRanges.map(row=>`<div class="timeline-window-label ${row.state}" data-start="${row.start}" data-end="${row.end}" style="top:${(row.start-renderStart)*state.scale}px;height:${(row.end-row.start)*state.scale}px" aria-hidden="true"><span>${row.state==='background'?'游戏在后台':'窗口状态未知'}</span></div>`).join('');
      $('timelineInputs').querySelectorAll('button').forEach(button=>{const item=displayed.get(button.dataset.inputId);
        const mask=source.recording_scope==='all'&&state.scope==='all'?inputBackgroundMask(item,windowIndex):'';button.style.maskImage=mask;
        button.onclick=event=>{if(event.detail&&event.clientX<horizontal.getBoundingClientRect().left+g.time)return;hideInputDetail();seekKeep(item.samples&&event.detail?Math.max(item.start,Math.min(item.end,pointerTime(event,item))):item.start);};
        button.onpointermove=event=>{if(!gesture||gesture.kind==='pending')showInputDetail(item,event);};button.onfocus=()=>showInputDetail(item,{currentTarget:button});button.onmouseleave=hideInputDetail;button.onblur=hideInputDetail;
      });
      $('timelineSpeech').querySelectorAll('button').forEach(button=>{
        button.onmouseenter=()=>{if(!state.pinned&&!gesture&&!hoverSuppressed)showQuote(Number(button.dataset.quote),button,false);};
        button.onfocus=()=>{if(!state.pinned)showQuote(Number(button.dataset.quote),button,false);};
        button.onmouseleave=event=>{if(!state.pinned&&!$('quotePopover').contains(event.relatedTarget))closeQuote();};
        button.onblur=event=>{if(!state.pinned&&!$('quotePopover').contains(event.relatedTarget))closeQuote();};
        button.onclick=event=>{event.stopPropagation();showQuote(Number(button.dataset.quote),button,true);};
      });
    }
    const popover=$('quotePopover'),quoteHeading=popover.querySelector('.quote-popover-heading');
    let quoteDrag=null,quoteMoved=false,pinnedQuote=null;
    function placeQuote(left,top){
      popover.style.left=Math.max(12,Math.min(root.innerWidth-popover.offsetWidth-12,left))+'px';
      popover.style.top=Math.max(12,Math.min(root.innerHeight-popover.offsetHeight-12,top))+'px';
    }
    function clampQuote(){if(!popover.hidden){const rect=popover.getBoundingClientRect();placeQuote(rect.left,rect.top);}}
    function showQuote(i,anchor,pinned){
      const segment=segments[i];if(!segment)return;
      const keepPosition=state.pinned&&quoteMoved;
      state.quote=i;state.pinned=pinned;pinnedQuote=pinned?{...segment}:null;
      $('quoteTime').textContent=clock(segment.start)+' — '+clock(segment.end);$('quoteText').textContent=segment.text;
      $('quoteSpeaker').dataset.speakerId=Number.isInteger(segment.speaker_id)?String(segment.speaker_id):'';renderSpeakerSummary();
      popover.hidden=false;popover.classList.toggle('is-pinned',pinned);
      quoteHeading.title=pinned?'拖动移动原话；方向键微调位置':'';
      $('quoteTime').tabIndex=pinned?0:-1;
      if(keepPosition)clampQuote();else{const rect=anchor.getBoundingClientRect();placeQuote(rect.left-popover.offsetWidth-12,rect.top);}
      $('timelineSpeech').querySelectorAll('button').forEach(button=>button.classList.toggle('pinned',pinned&&Number(button.dataset.quote)===i));
    }
    function endQuoteDrag(event){
      if(!quoteDrag||(event?.pointerId!=null&&event.pointerId!==quoteDrag.id))return;
      const id=quoteDrag.id;quoteDrag=null;popover.classList.remove('is-dragging');
      if(quoteHeading.hasPointerCapture(id))quoteHeading.releasePointerCapture(id);
    }
    function closeQuote(force=false){
      if(state.pinned&&force!==true)return;
      endQuoteDrag();state.quote=null;state.pinned=false;pinnedQuote=null;quoteMoved=false;popover.hidden=true;
      $('timelineSpeech').querySelectorAll('.pinned').forEach(button=>button.classList.remove('pinned'));
    }
    quoteHeading.addEventListener('pointerdown',event=>{
      if(!state.pinned||event.button!==0||event.isPrimary===false||event.target.closest('button'))return;
      const rect=popover.getBoundingClientRect();quoteDrag={id:event.pointerId,x:event.clientX,y:event.clientY,left:rect.left,top:rect.top};
      quoteHeading.setPointerCapture(event.pointerId);popover.classList.add('is-dragging');event.preventDefault();
    });
    quoteHeading.addEventListener('pointermove',event=>{
      if(!quoteDrag||event.pointerId!==quoteDrag.id)return;
      if(!(event.buttons&1)){endQuoteDrag(event);return;}
      quoteMoved=true;placeQuote(quoteDrag.left+event.clientX-quoteDrag.x,quoteDrag.top+event.clientY-quoteDrag.y);event.preventDefault();
    });
    quoteHeading.addEventListener('pointerup',endQuoteDrag);quoteHeading.addEventListener('pointercancel',endQuoteDrag);quoteHeading.addEventListener('lostpointercapture',endQuoteDrag);
    $('quoteTime').addEventListener('keydown',event=>{
      if(!state.pinned||!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(event.key))return;
      const rect=popover.getBoundingClientRect(),step=event.shiftKey?20:4;quoteMoved=true;
      placeQuote(rect.left+(event.key==='ArrowLeft'?-step:event.key==='ArrowRight'?step:0),rect.top+(event.key==='ArrowUp'?-step:event.key==='ArrowDown'?step:0));event.preventDefault();event.stopPropagation();
    });
    const outsideQuote=event=>{if(!popover.contains(event.target)&&!event.target.closest('.quote-bar'))closeQuote();};
    const escapeQuote=event=>{if(event.key==='Escape')closeQuote();};
    $('quoteClose').onclick=()=>closeQuote(true);popover.onmouseleave=event=>{if(!state.pinned&&!event.relatedTarget?.closest?.('.quote-bar'))closeQuote();};
    document.addEventListener('click',outsideQuote);document.addEventListener('keydown',escapeQuote);root.addEventListener('resize',clampQuote);root.addEventListener('blur',endQuoteDrag);
    function render(force=false){
      const time=video.currentTime||0;if(!force&&time===state.lastClock)return;state.lastClock=time;renderInput(time);sync();findings?.setTime(time);if(state.tab!=='inputs'||timeline.clientHeight<=0)return;
      const height=timeline.clientHeight,span=height/state.scale;
      if(state.follow)state.viewStart=Math.max(0,Math.min(Math.max(0,duration()-span),time-span*.38));
      else state.viewStart=Math.max(0,Math.min(Math.max(0,duration()-span),state.viewStart));
      syncVerticalScroll();
      const key=[Math.floor(state.viewStart/(Math.max(span*.45,.1))),state.scale,timeline.clientWidth,height,state.revision].join('/');
      if(force||key!==state.renderKey){state.renderKey=key;rebuild();}
      const offset=(renderStart-state.viewStart)*state.scale;layers.forEach(layer=>layer.style.transform=`translateY(${offset}px)`);
      windowLabels.querySelectorAll('.timeline-window-label').forEach(label=>{const start=Number(label.dataset.start),end=Number(label.dataset.end);label.firstElementChild.style.transform=`translateY(${Math.max(0,Math.min((end-start)*state.scale-16,(state.viewStart-start)*state.scale+10))}px)`;});
      const direction=playheadDirection(time,state.viewStart,span);
      returnToPlayhead.hidden=direction===0;returnToPlayhead.dataset.direction=direction<0?'above':'below';returnToPlayhead.setAttribute('aria-label',`返回当前播放位置（${direction<0?'上方':'下方'}），恢复跟随`);
      // A thin line on fractional device pixels can shimmer at slow zoom.
      // Keep it on its own layer and snap the viewport coordinate, including
      // fractional pane offsets introduced by Windows display scaling.
      const head=$('timelinePlayhead'),dpr=root.devicePixelRatio||1,origin=timeline.getBoundingClientRect().top;
      const localY=Math.max(0,Math.min(height-2,(time-state.viewStart)*state.scale));
      const headY=Math.round((origin+localY)*dpr)/dpr-origin;
      head.hidden=direction!==0;head.style.transform=`translate3d(0,${headY}px,0)`;head.querySelector('time').textContent=clock(time);
      $('timelineInputs').querySelectorAll('button').forEach(button=>{
        const item=displayed.get(button.dataset.inputId),start=item.start,end=item.end;
        const sample=inputSampleAt(item,time),inBand=start<=time&&time<end;
        button.classList.toggle('active',inBand&&!!sample);
        button.classList.toggle('active-hold',inBand&&!!sample&&time<sample.end&&isLongPress(sample));
        const label=button.firstElementChild;
        if(item.fixed){
          label.hidden=!sample;
          label.style.transform=`translateY(${Math.max(0,(time-start)*state.scale-14)}px)`;
          if(sample){const signature=sample.code+'/'+sample.direction;if(label.dataset.direction!==signature){label.innerHTML=glyph(sample);label.dataset.direction=signature;}}
        }else{
          const labelTop=visibleLabelTop(start,item.displayEnd,state.viewStart,state.scale);label.style.transform=`translateY(${labelTop}px)`;
        }
        // Labels stay above fills and within their own physical hold. At a
        // clipped tail they slide out with the bar instead of floating in space.
        let previous=null;const labels=[];
        button.querySelectorAll('.hold-label').forEach(header=>{
          const heldStart=Number(header.dataset.heldStart),heldEnd=Number(header.dataset.heldEnd);
          const top=(heldStart-start)*state.scale+visibleLabelTop(heldStart,heldEnd,state.viewStart,state.scale);
          header.style.top=top+'px';header.style.height=Math.min(28,(heldEnd-heldStart)*state.scale)+'px';header.hidden=heldEnd<=state.viewStart||heldStart>=state.viewStart+span;
          if(header.hidden)return;
          // Overlapping WASD holds share a header rather than drawing letters
          // on top of each other. Current direction remains at the playhead.
          if(item.fixed&&item.device==='keyboard'){
            if(previous&&Math.abs(top-previous.top)<28){previous.codes.add(header.dataset.heldCode);previous.header.textContent=[...previous.codes].join('');header.hidden=true;return;}
            previous={top,header,codes:new Set([header.dataset.heldCode])};header.textContent=header.dataset.heldCode;
          }
          labels.push(top);
        });
        if(!item.fixed){const top=visibleLabelTop(start,item.displayEnd,state.viewStart,state.scale);label.hidden=labels.some(heldTop=>Math.abs(heldTop-top)<28);}
      });
      $('timelineSpeech').querySelectorAll('button').forEach(button=>{const s=segments[Number(button.dataset.quote)];button.classList.toggle('active',s.start<=time&&time<s.end);});
      $('timelineScale').textContent=(state.scale/64).toFixed(1)+'×';
    }
    timeline.addEventListener('wheel',event=>{event.preventDefault();if(gesture)return;const rect=timeline.getBoundingClientRect(),unit=event.deltaMode===1?16:event.deltaMode===2?rect.height:1,delta=event.deltaY*unit;hideInputDetail();if(Math.abs(event.deltaX)>Math.abs(event.deltaY)){horizontal.scrollLeft+=event.deltaX*unit;return;}if(event.clientX-horizontal.getBoundingClientRect().left<geometry().time){const z=anchoredZoom({scale:state.scale,delta,viewStart:state.viewStart,pointerY:event.clientY-rect.top,duration:duration(),height:rect.height});state.scale=z.scale;state.viewStart=z.viewStart;}else{state.viewStart=Math.max(0,Math.min(Math.max(0,duration()-rect.height/state.scale),state.viewStart+delta/state.scale));}setFollow(false);state.needsRender=true;if(!state.pinned)closeQuote();},{passive:false});
    timeline.addEventListener('keydown',event=>{if(['PageDown','PageUp','ArrowDown','ArrowUp','Home','End'].includes(event.key)){event.preventDefault();const sign=['PageUp','ArrowUp'].includes(event.key)?-1:1;seekKeep(event.key==='Home'?0:event.key==='End'?duration():video.currentTime+sign*(event.key.startsWith('Page')?timeline.clientHeight/state.scale*.8:1));}});
    horizontal.addEventListener('scroll',()=>{grid.style.setProperty('--timeline-scroll-x',horizontal.scrollLeft+'px');hideInputDetail();if(!state.pinned)closeQuote();});
    vertical.addEventListener('scroll',()=>{
      if(Math.abs(vertical.scrollTop-projectedScrollTop)<.5)return;
      const range=vertical.scrollHeight-vertical.clientHeight;if(range<=0)return;
      state.viewStart=vertical.scrollTop/range*Math.max(0,duration()-timeline.clientHeight/state.scale);
      projectedScrollTop=vertical.scrollTop;setFollow(false);hideInputDetail();if(!state.pinned)closeQuote();state.needsRender=true;
    });
    vertical.addEventListener('pointerdown',()=>setFollow(false));
    vertical.addEventListener('keydown',event=>{
      if(!['ArrowUp','ArrowDown','PageUp','PageDown','Home','End',' '].includes(event.key))return;
      event.preventDefault();event.stopPropagation();setFollow(false);
      const range=Math.max(0,vertical.scrollHeight-vertical.clientHeight),step=event.key.startsWith('Arrow')?40:vertical.clientHeight*.8;
      const sign=['ArrowUp','PageUp'].includes(event.key)||(event.key===' '&&event.shiftKey)?-1:1;
      vertical.scrollTop=event.key==='Home'?0:event.key==='End'?range:vertical.scrollTop+sign*step;
    });
    horizontal.addEventListener('keydown',event=>{if(event.target===horizontal&&['ArrowLeft','ArrowRight'].includes(event.key)){event.preventDefault();event.stopPropagation();horizontal.scrollLeft+=event.key==='ArrowLeft'?-80:80;}});horizontal.tabIndex=0;
    document.addEventListener('keydown',event=>{if(event.key==='Escape')hideInputDetail();});
    const observer=new ResizeObserver(()=>{state.renderKey='';render(true);});observer.observe(horizontal);
    // Capture only an established vertical drag, on the stable viewport rather
    // than a bar that may be rebuilt by a snapshot or scrolling animation.
    let gesture=null,suppressedClick=null,hoverSuppressed=false;
    const clearClickSuppression=()=>{suppressedClick=null;};
    const blockTailClick=event=>{if(event.detail>0&&suppressedClick&&performance.now()<suppressedClick.until&&(event.pointerId==null||event.pointerId===suppressedClick.id)){event.preventDefault();event.stopImmediatePropagation();suppressedClick=null;}};
    function finishGesture(event,complete=false){
      if(!gesture||(event?.pointerId!=null&&event.pointerId!==gesture.id))return;
      const previous=gesture;gesture=null;timeline.classList.remove('is-scrubbing');
      if(timeline.hasPointerCapture(previous.id))timeline.releasePointerCapture(previous.id);
      if(previous.kind==='vertical'){
        if(complete)seekKeep(timelinePointerTime(previous,event.clientY),false);
        state.viewStart=previous.viewStart;state.scale=previous.scale;setFollow(false);render();
      }else{
        state.follow=previous.follow;
        const bounds=horizontal.getBoundingClientRect(),inside=complete&&event.clientX>=bounds.left&&event.clientX<=bounds.right&&event.clientY>=previous.top&&event.clientY<=previous.bottom;
        if(inside&&previous.kind==='pending'){
          const time=timelinePointerTime(previous,event.clientY);
          if(previous.quote){const i=segments.findIndex(segment=>segment.start===previous.quote.start&&segment.end===previous.quote.end&&segment.text===previous.quote.text);const button=i<0?null:$('timelineSpeech').querySelector(`[data-quote="${i}"]`);if(button)showQuote(i,button,true);else closeQuote();}
          else if(previous.item){const item=previous.item;closeQuote();hideInputDetail();seekKeep(item.samples?Math.max(item.start,Math.min(item.end,time)):item.start);}
          else{closeQuote();seekKeep(time,false);}
        }
      }
      if(complete||previous.kind!=='pending')suppressedClick={id:previous.id,until:performance.now()+500};
    }
    timeline.addEventListener('pointerdown',event=>{
      if(event.button!==0||event.isPrimary===false||gesture||!video.readyState)return;
      if(event.target.closest('button,input,a,select')&&!event.target.closest('.key-bar,.quote-bar'))return;
      const rect=timeline.getBoundingClientRect(),ruler=event.clientX-horizontal.getBoundingClientRect().left<geometry().time;
      const button=ruler?null:event.target.closest('.key-bar,.quote-bar');
      const quote=button?.dataset.quote!=null?segments[Number(button.dataset.quote)]:null;
      gesture={id:event.pointerId,x:event.clientX,y:event.clientY,viewStart:state.viewStart,scale:state.scale,top:rect.top,bottom:rect.bottom,duration:Number.isFinite(video.duration)?video.duration:duration(),follow:state.follow,kind:'pending',item:button?.dataset.inputId?displayed.get(button.dataset.inputId):null,quote:quote?{start:quote.start,end:quote.end,text:quote.text}:null};hoverSuppressed=false;
      state.follow=false;hideInputDetail();event.preventDefault();
    });
    function moveGesture(event){
      if(!gesture){hoverSuppressed=false;return;}if(event.pointerId!==gesture.id)return;
      if(!(event.buttons&1)){finishGesture(event);return;}
      if(gesture.kind==='pending'){
        gesture.kind=timelineGesture(event.clientX-gesture.x,event.clientY-gesture.y);
        if(gesture.kind==='vertical'){timeline.setPointerCapture(event.pointerId);timeline.classList.add('is-scrubbing');hoverSuppressed=true;closeQuote();setFollow(false);}
      }
      if(gesture.kind==='vertical'){event.preventDefault();state.viewStart=gesture.viewStart;state.scale=gesture.scale;seekKeep(timelinePointerTime(gesture,event.clientY),false);}
    }
    const endGesture=event=>finishGesture(event,true),cancelGesture=event=>finishGesture(event),blurGesture=()=>finishGesture();
    root.addEventListener('pointermove',moveGesture,{passive:false});root.addEventListener('pointerup',endGesture);root.addEventListener('pointercancel',cancelGesture);root.addEventListener('blur',blurGesture);
    timeline.addEventListener('lostpointercapture',cancelGesture);document.addEventListener('pointerdown',clearClickSuppression,true);document.addEventListener('click',blockTailClick,true);
    function update(){
      // Snapshots replace the input object. Compare references instead of
      // serializing several hundred thousand samples on every alignment edit.
      const next=[data.inputs,segments,data.transcription,previewInputOffset,state.scope];
      if(state.signature&&next.every((value,i)=>value===state.signature[i])){updateEvents();return;}
      state.signature=next;state.revision++;source=normalizeInputs(data.inputs,previewInputOffset);windowIndex=intervalIndex(source.window_states||[]);
      $('inputPanel').classList.toggle('is-empty',source.intervals.length===0);
      source=filterInputScope(source,state.scope);bands=inputVisualBands(source.intervals,source.gaps);repack();index=intervalIndex(source.intervals);gapIndex=intervalIndex(source.gaps);
      $('inputScopeLabel').hidden=source.recording_scope!=='all';
      $('inputCaptureNotice').textContent=source.capture_notice||'';$('inputCaptureNotice').hidden=!source.capture_notice;
      const transcript=data.transcription?.state||'ready',isReady=transcript==='ready';quoteIndex=intervalIndex(isReady?segments.map((item,i)=>({...item,index:i})):[]);$('transcriptTab').disabled=!isReady;$('transcriptTab').textContent=isReady?'原话':transcript==='failed'?'转写失败':transcript==='not_started'?'尚未转写':transcript==='no_narration'?'没有口述':'转写中';$('transcriptTab').title=data.transcription?.error||'';
      updateEvents();
      if(!isReady&&state.tab==='transcript')setTab('inputs');
      const message=inputMessage(),gapCount=source.gaps.filter(gap=>!gap.preparation).length;$('timelineState').textContent=message||`${bands.length} 段记录${gapCount?' · '+gapCount+' 处缺口':''}`;$('timelineState').title=source.error||message||`${source.intervals.length} 个原始采样区间；暖色实线为超过 0.5 秒的长按，深色为短按；虚线浅色为合并活动，短横线为实际输入。内容区滚轮浏览，时间刻度区滚轮缩放。`;
      if(source.input_corrections?.excluded_count){$('timelineState').textContent+=` · 已排除 ${source.input_corrections.excluded_count} 段不可信操作`;$('timelineState').title=source.input_corrections.note;}
      if(state.pinned&&pinnedQuote)state.quote=segments.findIndex(s=>s.start===pinnedQuote.start&&s.end===pinnedQuote.end&&s.text===pinnedQuote.text);
      state.lastInput='';closeQuote();setTab(state.tab);render(true);
    }
    function frame(){if(state.stopped)return;const force=state.needsRender;state.needsRender=false;render(force);raf=root.requestAnimationFrame(frame);}
    update();frame();return {update,setFollow(value){state.follow=value;if(value)render(true);},destroy(){finishGesture();endQuoteDrag();state.stopped=true;root.cancelAnimationFrame(raf);observer.disconnect();inputDetail.remove();root.removeEventListener('pointermove',moveGesture);root.removeEventListener('pointerup',endGesture);root.removeEventListener('pointercancel',cancelGesture);root.removeEventListener('blur',blurGesture);document.removeEventListener('pointerdown',clearClickSuppression,true);document.removeEventListener('click',blockTailClick,true);document.removeEventListener('click',outsideQuote);document.removeEventListener('keydown',escapeQuote);root.removeEventListener('resize',clampQuote);root.removeEventListener('blur',endQuoteDrag);}};
  }
})(globalThis);
