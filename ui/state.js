/* Configuration drafts never mutate the persisted preset snapshot. */
(function (root, factory) {
  const exported = factory();
  if (typeof module === 'object' && module.exports) module.exports = exported;
  else root.RecorderState = exported;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';
  const FIELDS = ['game','vault','preset','encoder','source','window','monitor','mic','language','hotwords','hotword_files','hotword_manual','transcription_provider','record_inputs','mic_alert','video_insertion','playtest_of','playtest_target'];
  const GENERAL_KEYS = ['source','monitor','mic','preset','encoder','language','transcription_provider','record_inputs','mic_alert','video_insertion'];
  const clone = value => JSON.parse(JSON.stringify(value));
  const splitWords = text => String(text||'').replace(/^\uFEFF/,'').split(/[,，;；、\r\n]+/).map(word=>word.normalize('NFC').trim()).filter(Boolean);
  const vocabularyWords = draft => [...new Set([...(draft?.hotword_files||[]).flatMap(file=>file.words||[]),...splitWords(draft?.hotword_manual)].map(word=>word.normalize('NFC').trim()).filter(Boolean))];
  // Update availability is independent of recording presets and readiness.
  function updateView(raw,connected=true,includePrerelease=false) {
    const present=!!raw&&typeof raw==='object'&&!Array.isArray(raw),u=present?raw:{};
    const states=['idle','checking','available','current','no_release','downloading','verifying','ready','installing','error'];
    const state=states.includes(u.state)?u.state:'idle';
    const blockers=Array.isArray(u.install_blockers)?u.install_blockers.filter(x=>typeof x==='string'&&x.trim()):[];
    const count=value=>Number.isFinite(Number(value))?Math.max(0,Number(value)):0;
    const channelChanged=includePrerelease!==(u.include_prerelease===true);
    const cancelPending=u.cancel_pending===true;
    const busy=cancelPending||['checking','downloading','verifying','installing'].includes(state);
    return {...u,present,state,blockers,channelChanged,busy,cancelPending,review_count:Math.floor(count(u.review_count)),
      downloaded_bytes:count(u.downloaded_bytes),total_bytes:count(u.total_bytes),
      canCheck:present&&connected&&!busy,
      canDownload:present&&connected&&!busy&&!channelChanged&&!!u.latest_version&&['available','error'].includes(state),
      canInstall:present&&connected&&!cancelPending&&!channelChanged&&state==='ready'&&u.can_install===true&&!blockers.length};
  }
  function lastInstallView(raw) {
    if(!raw||typeof raw!=='object'||Array.isArray(raw)||typeof raw.state!=='string')return null;
    const titles={complete:'上次更新已完成',installed:'上次更新已安装',rolled_back:'上次更新已回滚',failed:'上次更新未完成',startup_unconfirmed:'上次更新尚未确认启动',awaiting_start:'上次更新等待启动确认',applying:'上次更新需要恢复',files_installed:'上次更新需要恢复',rolling_back:'上次更新需要恢复',recovery_required:'上次更新需要恢复'};
    const recovery=['applying','files_installed','rolling_back','recovery_required','startup_unconfirmed','awaiting_start'].includes(raw.state);
    const text=value=>typeof value==='string'?value:'';
    return {title:titles[raw.state]||'上次更新结果',warning:!['complete','installed'].includes(raw.state),recovery,
      message:text(raw.message),version:text(raw.version),time:Number.isFinite(raw.time)&&raw.time>0&&raw.time<=8640000000000?raw.time:0,
      backupPath:text(raw.backup_path),recoveryPath:text(raw.recovery_path)};
  }
  function defaults(vault='') {
    return {game:'',vault,preset:'均衡 1080p30',encoder:'nvenc',source:'游戏窗口',window:'',monitor:'',mic:'',language:'zh',hotwords:'',hotword_files:[],hotword_manual:'',transcription_provider:'local',record_inputs:false,mic_alert:'sound',video_insertion:'auto',playtest_of:'',playtest_target:''};
  }
  class State {
    constructor() { this.snapshot=null;this.connected=false;this.draft=null;this.editingId=null;this.step=1;this.requestPending=false;this.confirmedVault=''; }
    accept(snapshot) { this.snapshot=clone(snapshot);this.connected=true; }
    disconnect() { this.connected=false; }
    get saved() { return this.snapshot?.config||{}; }
    get activity() { return this.snapshot?.activity||{}; }
    get readiness() { return this.snapshot?.readiness||{ready:false,checking:true,errors:[]}; }
    get presets() { return this.snapshot?.presets||[]; }
    get activeId() { return this.snapshot?.active_preset_id||null; }
    get backgroundJobs() { return this.snapshot?.background_jobs||[]; }
    sessionJob(id) { return this.backgroundJobs.find(job=>String(job.session_id)===String(id)); }
    get recording() { return this.activity.kind==='recording'; }
    get busy() { return !!this.snapshot?.closing||!!this.activity.busy||this.recording; }
    get canStart() { return this.connected&&!this.requestPending&&!this.busy&&this.readiness.ready===true&&this.readiness.checking!==true; }
    get canConfigure() { return this.connected&&!this.requestPending&&!this.busy; }
    sameVault(a,b) { return !!a&&!!b&&String(a).replace(/\\/g,'/').replace(/\/$/,'').toLowerCase()===String(b).replace(/\\/g,'/').replace(/\/$/,'').toLowerCase(); }
    get defaultVaultSelected() { return !!this.draft&&this.sameVault(this.draft.vault,this.snapshot?.default_vault?.path); }
    get needsVaultConfirmation() { return this.defaultVaultSelected&&this.snapshot?.default_vault?.requires_confirmation===true&&!this.sameVault(this.confirmedVault,this.draft.vault); }
    confirmVault() { if(this.draft)this.confirmedVault=this.draft.vault; }
    openDraft(mode='edit') {
      this.deviceChoiceRevision=0;
      this.confirmedVault='';
      this.editingId=mode==='edit'?this.activeId:null;
      this.draftVocabularyRevision=this.editingId?this.saved.vocabulary_revision:null;
      this.draft=defaults(this.snapshot?.suggested_vault||this.saved.vault||this.snapshot?.default_vault?.path||'');
      if(!this.editingId)this.draft.hotword_files=clone(this.snapshot?.default_hotword_files||[]);
      if(this.editingId) for(const key of FIELDS) if(this.saved[key]!==undefined)this.draft[key]=clone(this.saved[key]);
      this.draft.record_inputs=this.draft.record_inputs===true;
      // Legacy record-only presets remain intact until the user saves an explicit
      // transcription choice. Never silently turn an old preset into cloud use.
      if(!['local','qwen'].includes(this.draft.transcription_provider))this.draft.transcription_provider='';
      if(!Array.isArray(this.draft.hotword_files))this.draft.hotword_files=[];
      if(this.editingId&&!Array.isArray(this.saved.hotword_files))this.draft.hotword_manual=this.saved.hotwords||'';
      this.syncVocabulary();
      this.step=1;
      return this.draft;
    }
    cancelDraft() { this.draft=null;this.editingId=null;this.step=1;this.confirmedVault='';this.addedGeneralIds=[];this.baseline=null; }
    // Dirty tracking for the settings page: compared against the draft as it was opened.
    snapshotBaseline() { this.baseline=this.draft?JSON.stringify(this.draft):null; }
    get dirty() { return !!this.draft&&this.baseline!==null&&JSON.stringify(this.draft)!==this.baseline; }
    updateDraft(key,value) { if(this.draft&&FIELDS.includes(key)){if(['source','window','monitor','mic'].includes(key))this.deviceChoiceRevision++;this.draft[key]=key==='record_inputs'?value===true:value;if(key==='hotwords')this.draft.hotword_manual=value;if(['hotwords','hotword_files','hotword_manual'].includes(key))this.syncVocabulary();} }
    syncVocabulary() { if(this.draft)this.draft.hotwords=vocabularyWords(this.draft).join('\n'); }
    addVocabularyFiles(files) { if(!this.draft)return 0;const ids=new Set(this.draft.hotword_files.map(file=>file.id));let count=0;for(const file of files||[]){if(!ids.has(file.id)){this.draft.hotword_files.push(clone(file));ids.add(file.id);count++;}}this.syncVocabulary();return count; }
    removeVocabularyFile(id) { if(this.draft){this.draft.hotword_files=this.draft.hotword_files.filter(file=>file.id!==id);this.syncVocabulary();} }
    // The full payload is only saved by the first-use setup, so it also carries the shared vocabulary.
    presetPayload() { if(!this.draft)throw new Error('没有正在编辑的预设。');return {...clone(this.draft),name:this.draft.game.trim(),game:this.draft.game.trim(),general_hotword_files:clone(this.generalFiles()),...(this.draftVocabularyRevision?{expected_vocabulary_revision:this.draftVocabularyRevision}:{}),...(this.sameVault(this.confirmedVault,this.draft.vault)?{confirmed_vault:this.confirmedVault}:{})}; }
    // Settings are split: general keys are shared by every game, a game keeps its name, window, folder and vocabulary.
    get generalIds() { return new Set((this.saved.general_hotword_files||[]).map(file=>file.id).concat(this.addedGeneralIds||[])); }
    markGeneral(files) { this.addedGeneralIds=[...(this.addedGeneralIds||[]),...(files||[]).map(file=>file.id)]; }
    generalFiles() { const ids=this.generalIds;return (this.draft?.hotword_files||[]).filter(file=>ids.has(file.id)); }
    gameFiles() { const ids=this.generalIds;return (this.draft?.hotword_files||[]).filter(file=>!ids.has(file.id)); }
    generalPayload() { if(!this.draft)throw new Error('没有正在编辑的设置。');const d=clone(this.draft);return {...Object.fromEntries(GENERAL_KEYS.map(key=>[key,d[key]])),general_hotword_files:clone(this.generalFiles()),...(this.draftVocabularyRevision?{expected_vocabulary_revision:this.draftVocabularyRevision}:{})}; }
    gamePayload() { if(!this.draft)throw new Error('没有正在编辑的游戏。');const d=this.draft;return {name:d.game.trim(),game:d.game.trim(),window:d.window,vault:d.vault,playtest_of:d.playtest_of,playtest_target:d.playtest_target,hotword_manual:d.hotword_manual,game_hotword_files:clone(this.gameFiles()),...(this.draftVocabularyRevision?{expected_vocabulary_revision:this.draftVocabularyRevision}:{}),...(this.sameVault(this.confirmedVault,d.vault)?{confirmed_vault:this.confirmedVault}:{})}; }
    validateGame() { const d=this.draft;if(!d)return '请先打开设置。';if(!d.game.trim())return '请填写游戏名称。';if(d.source!=='整个显示器'&&!d.window)return '请选择游戏窗口。';if(!d.vault)return '请选择保存位置。';if(this.needsVaultConfirmation)return '发现已有资料库。请先选择“使用已有资料库”，或选择其他位置。';return ''; }
    validateGeneral() { const d=this.draft;if(!d)return '请先打开设置。';if(!d.mic)return '请选择麦克风。';if(d.source==='整个显示器'&&!d.monitor)return '请选择要录制的显示器。';if(!['local','qwen'].includes(d.transcription_provider))return '请选择本地转写或 Qwen 转写。';return ''; }
    startPayload() { return {}; }
    validateStep(step=this.step) {
      const d=this.draft;if(!d)return '请先打开录制设置。';
      if(step===1){if(!d.game.trim())return '请填写游戏或项目名称。';if(!d[d.source==='整个显示器'?'monitor':'window'])return '请选择要录制的窗口或显示器。';if(!d.mic)return '请选择麦克风。';}
      if(step===2&&!['local','qwen'].includes(d.transcription_provider))return '请选择本地转写或 Qwen 转写。';
      if(step===3&&!d.vault)return '请选择保存文件夹。';
      if(step===3&&this.needsVaultConfirmation)return '发现已有资料库。请先选择“使用已有资料库”，或选择其他位置。';
      return '';
    }
  }
  function matchedWindowValue(requested,items,selection) {
    if(selection?.status!=='matched'||selection.requested!==requested||!selection.resolved)return requested;
    const matches=(items||[]).filter(item=>item.itemEnabled===true&&String(item.itemValue)===selection.resolved);
    return matches.length===1?selection.resolved:requested;
  }
  function inventoryView(snapshot) {
    const inventory=snapshot?.device_inventory;
    if(inventory&&['idle','running','succeeded','failed'].includes(inventory.state))return inventory;
    // Older bridges may expose a cached list, but absence of inventory metadata
    // cannot establish that a missing device was checked in this session.
    const cached=['window','monitor','mic'].some(kind=>snapshot?.devices?.[kind]?.length);
    return {state:cached?'cached':'idle',window_selection:snapshot?.readiness?.window_selection};
  }
  function savedDeviceLabel(kind,value) {
    if(!value)return '尚未选择';
    if(kind==='mic'&&value==='default')return '默认麦克风';
    if(kind==='window') {
      const parts=String(value).split(':');
      if(parts.length===3&&parts.every(Boolean))return parts[0].replace(/#3A/g,':').replace(/#22/g,'#')+'（'+parts[2]+'）';
    }
    return '已保存的'+({mic:'麦克风',monitor:'显示器',window:'游戏窗口'}[kind]||'选择');
  }
  return {State,FIELDS,GENERAL_KEYS,defaults,splitWords,vocabularyWords,updateView,lastInstallView,matchedWindowValue,inventoryView,savedDeviceLabel};
});
