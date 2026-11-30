const $ = id => document.getElementById(id);
const fragment = new URLSearchParams(location.hash.slice(1));
const token = fragment.get('token') || sessionStorage.getItem('connection-token') || '';
if (token) sessionStorage.setItem('connection-token', token);
const requested=fragment.get('profile');
let closed=false;
let config={}, busy=false, current='', state={};
let sources=[], sourceId='', replacing='', cloudId='', listKey='';
let nodeProbes;
try {
  nodeProbes=new Map(JSON.parse(sessionStorage.getItem('single-node-probes')||'[]'));
}catch{ nodeProbes=new Map(); }
function saveNodeProbes(){
  sessionStorage.setItem('single-node-probes',JSON.stringify([...nodeProbes]));
}
function forgetSourceProbes(id){
  for(const key of nodeProbes.keys())if(key.startsWith(id+'/'))nodeProbes.delete(key);
  saveNodeProbes();
}
let recentForm='';
history.replaceState(null, '', location.pathname);
function notice(message, error=false) { $('notice').textContent=message; $('notice').className=error?'error':''; }
async function api(path, body) {
  const response = await fetch('/api/'+path, {method:body===undefined?'GET':'POST',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body),cache:'no-store'});
  const data=await response.json(); if(!response.ok) throw new Error(data.error||'操作未完成'); return data;
}
function fill(view) { config=view.config||{}; }
async function load(id) { fill(await api('profile?id='+encodeURIComponent(id))); }
function bytes(n) { return n<1024?n+' B':n<1048576?(n/1024).toFixed(1)+' KB':(n/1048576).toFixed(1)+' MB'; }
async function refresh() {
  const data=await api('state');
  state=data;
  const shellKey=data.windows?'win':'mac';
  if($('cmd_shell').dataset.platform!==shellKey){
    const options=data.windows?[new Option('PowerShell','powershell'),new Option('CMD','cmd')]:[new Option('macOS 终端','shell')];
    $('cmd_shell').replaceChildren(...options);$('cmd_shell').dataset.platform=shellKey;
  }
  $('copy_cmd').disabled=!data.current||busy;
  $('launcher_registration').hidden=!data.windows;
  $('register_preset').disabled=busy||!data.current;
  if(current!==data.current||!$('launcher_feedback').textContent){
    $('launcher_feedback').textContent=data.current?'将当前节点保存为项目可选的代理。':'先在配置页选择一个连接。';
  }
  current=data.current||'';
  const global=data.global_proxy||{}, enabled=!!global.on, recover=!!global.recover;
  const globalName=data.profiles.find(p=>p.id===global.profile)?.name||global.profile;
  $('global_toggle').setAttribute('aria-checked',String(enabled));
  $('global_toggle').textContent=recover?'恢复系统设置':enabled?'已开启':'已关闭';
  $('global_toggle').disabled=busy||(!current&&!enabled&&!recover)||!data.global_proxy;
  $('global_hint').textContent=recover?'上次系统代理尚待恢复，点击右侧重试。':enabled?
    '正在使用「'+globalName+'」。可以关闭网页，请保留管理终端窗口。关闭全局开关即可恢复系统设置。'+(global.profile!==current?'要切换全局节点，请关闭后重新开启。':''):
    current?'只想在一个终端里使用时，保持关闭，复制下方启动命令即可。':'先点上方「去配置」添加并选用一个连接。';
  const clouds=data.profiles.filter(p=>p.type!=='node');
  if(!clouds.some(p=>p.id===cloudId))cloudId=clouds.find(p=>p.id===current)?.id||clouds[0]?.id||'';
  const key=JSON.stringify(clouds);
  if($('profiles').dataset.key!==key){$('profiles').replaceChildren(...clouds.map(p=>new Option(p.name,p.id)));$('profiles').dataset.key=key;}
  $('profiles').value=cloudId;
  $('profiles').disabled=!cloudId;
  $('empty_cloud').hidden=!!cloudId;
  $('edit').disabled=!cloudId||busy;
  $('use_cloud').textContent=cloudId&&cloudId===current?'当前使用':'设为当前连接';
  const cloudName=clouds.find(p=>p.id===cloudId)?.name;
  $('edit').textContent=cloudName?'编辑「'+cloudName+'」':'编辑云节点';
  $('use_cloud').disabled=!cloudId||cloudId===current||busy;
  const active=data.active, running=active.state!=='stopped';
  $('resident_panel').hidden=!running;
  const labels={stopped:'已停止',waiting:'本地待命',connected:'上游已连接',transferring:'正在传输'};
  $('state').textContent=labels[active.state]||'未知';
  $('active_count').textContent=active.active_connections||0;
  $('upload').textContent=bytes(active.upload_bytes||0);$('download').textContent=bytes(active.download_bytes||0);
  $('last').textContent=active.last_activity?new Date(active.last_activity*1000).toLocaleTimeString():'—';
  const name=data.profiles.find(p=>p.id===active.profile)?.name||active.profile;
  $('resident_details').textContent=running?`${name} · 127.0.0.1:${active.port} · 等待连接 ${active.pending_connections} · 使用启动时的配置`:'没有常驻代理。';
  $('last_error').textContent=active.last_error?'最近连接错误：'+active.last_error:'';
  const desktop=data.desktop||{}, desktopRunning=desktop.state==='running';
  $('desktop_state').textContent=desktopRunning?(desktop.mode==='isolated'?'独立测试窗口运行中':'Codex 运行中'):'未打开';
  $('desktop_info').textContent=desktop.available?'Mac 客户端 · 代理链路仍需在应用内验收。':(desktop.message||'客户端入口不可用。');
  const dc=desktop.connection||{};
  $('desktop_metrics').textContent=desktopRunning?`${data.profiles.find(p=>p.id===desktop.profile)?.name||desktop.profile} · 本地代理 127.0.0.1:${dc.port} · 活动连接 ${dc.active_connections||0}`:'';
  $('desktop_panel').hidden=!desktopRunning;
  $('desktop_open').hidden=true;
  $('desktop_open').disabled=!desktop.available||desktopRunning||!current||busy;
  $('desktop_close').disabled=!desktopRunning||busy;
  $('desktop_mode').disabled=desktopRunning||busy;
  $('start').disabled=running||!current||busy;$('stop').disabled=!running||busy;
  $('legacy_sessions').hidden=(!running&&!desktopRunning)||$('connections').hidden||closed;
  const activeProfile=data.profiles.find(p=>p.id===current);
  const activeSource=sources.find(s=>s.id===data.source);
  const sourceName=activeSource?.name;
  $('current_name').textContent=activeProfile?(sourceName&&!activeProfile.name.startsWith(sourceName+' · ')?sourceName+' · ':'')+activeProfile.name:'尚未选择';
  const orphan=activeProfile?.type==='node'&&!activeSource;
  $('saved_snapshot').hidden=!orphan;
  if(orphan){
    $('snapshot_title').textContent='已保存节点 · '+activeProfile.name;
    $('snapshot_result').textContent=describeProbe(probeResult(current));
    $('snapshot_test').disabled=busy||batchRunning()||data.diagnostic.state==='running';
    $('snapshot_cancel').hidden=data.diagnostic.state!=='running'||data.diagnostic.profile!==current;
  }
  updateConfigButton();
  const showingCurrent=activeSource?(!$('subscription_panel').hidden&&sourceId===activeSource.id):(!$('cloud_flow').hidden&&cloudId===current);
  $('locate_current').hidden=$('connections').hidden||!current||showingCurrent||!!cloudDraft||!$('subscription_import').hidden||(!activeSource&&activeProfile?.type==='node');

  $('test').disabled=!cloudId||batchRunning()||data.diagnostic.state==='running'||busy;
  $('cancel_test').hidden=data.diagnostic.state!=='running'||data.diagnostic.profile!==cloudId;
  $('diagnostic').textContent=cloudId?describeProbe(probeResult(cloudId)):'';
  renderNodes();
  $('install_components').disabled=data.components==='installing'||busy;
  renderCatalog();
  $('update_subscription').disabled=busy||!sources.find(s=>s.id===sourceId)?.can_update;
  $('components_panel').hidden=data.components==='ready';
  $('components_hint').textContent=data.components==='installing'?'正在安装本目录的 Python 库，请稍候…':data.components==='failed'?'组件安装失败，请检查网络和 pip 后重试。':'第一次导入 YAML / 使用 SS 需要安装两个 Python 库。仅写入工具目录，不安装代理 EXE。';
  return data;
}
async function action(fn) { if(busy||closed)return;notice('');busy=true;const controls=[...document.querySelectorAll('button,input,select,textarea')].map(el=>[el,el.disabled]);controls.forEach(([el])=>el.disabled=true);try{await fn();}catch(e){
  const local=!$('connections').hidden&&(!$('cloud_flow').hidden&&!$('cloud_form').hidden?'cloud_error':
    !$('subscription_panel').hidden&&!$('subscription_import').hidden?'import_error':'');
  if(local)$(local).textContent=e.message;
  else if(!$('rules').hidden&&!$('rule_form').hidden)$('rule_feedback').textContent=e.message;
  else notice(e.message,true);
}finally{controls.forEach(([el,was])=>el.disabled=closed||was);busy=false;if(!closed)await refresh().catch(()=>{});} }
$('desktop_mode').onchange=()=>{const isolated=$('desktop_mode').value==='isolated';$('history_hint').textContent=isolated?'独立排错窗口，不显示原来的聊天记录；原账号与记录不变。':'沿用原来的账号、项目和聊天记录。若 Codex 正在运行，请先从菜单退出，再从这里重新打开。';$('desktop_open').textContent=isolated?'打开独立测试窗口':'打开 Codex · 保留记录';};
$('start').onclick=()=>action(async()=>{await api('start',{id:current});notice('常驻代理已在本地待命；应用接入尚未配置，不代表客户端已经在使用。');});
$('stop').onclick=()=>action(async()=>{if(!confirm('停止会断开使用此常驻代理的请求。继续？'))return;await api('stop',{});notice('常驻代理已停止。独立 CLI 会话不受影响。');});
$('test').onclick=()=>action(async()=>{await api('diagnose',{id:cloudId});});
$('snapshot_test').onclick=()=>action(async()=>{await api('diagnose',{id:current});});
$('snapshot_cancel').onclick=()=>action(()=>api('cancel-diagnostic',{}));
$('cancel_test').onclick=()=>action(async()=>{await api('cancel-diagnostic',{});});
$('desktop_open').onclick=()=>action(async()=>{const mode=$('desktop_mode').value;await api('desktop/start',{id:current,mode});notice(mode==='existing'?'已按原数据目录打开 Codex，请检查原记录并发送一条消息验收。':'已打开独立测试窗口，不显示原记录。');});
$('desktop_close').onclick=()=>action(async()=>{if(!confirm('退出本次由这里打开的 Codex，会中断其中的请求。已保存的记录保留。继续？'))return;await api('desktop/stop',{});notice('本次客户端与对应代理已退出，已保存的记录保留。');});
function hasUnsavedEdits(){
  const cloudEdited=cloudDraft&&(endpointFields.some(key=>$(key).value!==String(cloudDraft.config[key]??''))||credentialsChanged());
  return !!(cloudEdited||subscriptionDirty()||$('rule_value').value.trim());
}
window.addEventListener('beforeunload',event=>{
  if(!closed&&hasUnsavedEdits()){event.preventDefault();event.returnValue='';}
});
$('quit').onclick=()=>action(async()=>{
  const consequences=[];
  if(hasUnsavedEdits())consequences.push('未保存的修改会丢失。');
  const confirmed=[];
  if(state.global_proxy?.on)confirmed.push('global');
  if(state.active?.state&&state.active.state!=='stopped'){confirmed.push('shared');consequences.push('使用共享端口的连接将断开。');}
  if(state.desktop?.state==='running'){confirmed.push('desktop');consequences.push('从这里打开的专用 Codex 客户端将退出。');}
  if(state.global_proxy?.on)consequences.push('全局代理将关闭，并恢复系统代理设置。');
  if(batchRunning()||state.diagnostic?.state==='running')consequences.push('正在进行的节点检测会停止。');
  if(consequences.length&&!confirm(consequences.join('')+'确定退出连接助手？'))return;
  await api('quit',{confirmed});
  closeCloud();
  clearSavedDetails();closed=true;clearInterval(poll);
  for(const el of document.querySelectorAll('main > section, main > nav, #quit'))el.hidden=true;
  notice('连接助手已退出，可以关闭网页。独立启动的 CLI 终端可继续使用。');
});
let poll;
function describeProbe(d) {
  if (!d) return '尚未检测。';
  if (d.state==='running') return '正在检测节点和目标响应…';
  if (d.state==='response') return '可达 · '+d.elapsed_ms+' ms';
  if (d.state==='cancelled') return '检测已取消。';
  if (d.error==='UPSTREAM')return '节点未能完成检测站请求，可重试。';
  if (d.error==='PROXY_ROUTE')return '此次请求未确认经节点转发，请重试。';
  if (d.error==='UPSTREAM_AUTH')return '云入口拒绝认证，请在编辑中核对用户名和密码。';
  if (d.error==='TLS_CERTIFICATE')return '证书校验失败。请核对证书域名；留空时，受信证书须包含服务器 IP。自签证书可填写已核实的指纹。';
  if (d.error==='TLS_FINGERPRINT')return '证书指纹不一致。请从服务端确认当前证书后再修改。';
  if (d.error==='TIMEOUT')return '超时，可重试或换节点。';
  if (d.error==='CURL_MISSING')return '未找到 curl，请安装后重试。';
  if (d.state==='failed') return (d.error==='NODE_CONNECT'?'节点连接失败。可重试、换节点或更新订阅。':'连接失败。请检查入口地址和认证后重试。')+(d.error?'（'+d.error+'）':'');
  return '尚未检测。';
}
function showPassword(visible) {
  const button=$('toggle_password');
  $('password').type=visible?'text':'password';
  button.title=visible?'隐藏密码':'显示密码';
  button.setAttribute('aria-label',button.title);
  button.setAttribute('aria-pressed',String(visible));
}
$('toggle_password').onclick=()=>showPassword($('password').type==='password');
function clearSavedDetails(){
  showPassword(false);
  $('saved_url').textContent='';$('saved_url').hidden=true;
  $('reveal_url').textContent='查看已存网址';$('reveal_url').setAttribute('aria-expanded','false');
}
window.addEventListener('pagehide',clearSavedDetails);
document.addEventListener('visibilitychange',()=>{if(document.hidden)clearSavedDetails();});
$('reveal_url').onclick=()=>action(async()=>{
  if(!$('saved_url').hidden){clearSavedDetails();return;}
  const id=replacing;
  if(!id)return;
  const data=await api('subscriptions/saved-url',{id});
  if(document.hidden||$('connections').hidden||$('subscription_panel').hidden||replacing!==id)return;
  $('saved_url').textContent=data.url;$('saved_url').hidden=false;
  $('reveal_url').textContent='隐藏网址';$('reveal_url').setAttribute('aria-expanded','true');
});
function showPage(name) {
  clearSavedDetails();
  notice('');
  updateConfigButton();
  $('current_banner').hidden=name==='rules';
  $('go_config').hidden=name!=='apps';
  $('to_use').hidden=name!=='connections';
  if(name!=='connections')$('locate_current').hidden=true;
  $('legacy_sessions').hidden=name!=='connections'||($('desktop_panel').hidden&&$('resident_panel').hidden);
  for(const btn of document.querySelectorAll('[data-page]')) {
    const active=btn.dataset.page===name;
    btn.setAttribute('aria-pressed',String(active));
    $(btn.dataset.page).hidden=!active;
  }
}
for(const btn of document.querySelectorAll('[data-page]'))btn.onclick=()=>action(async()=>{
  if(btn.dataset.page==='rules')await loadDirect();
  showPage(btn.dataset.page);
});
$('to_use').onclick=()=>showPage('apps');
function updateConfigButton(){
  $('go_config').textContent=draftToResume()?'继续正在编辑的配置':current?'管理当前连接':'去配置';
}
function subscriptionDirty(){
  const original=replacing?sources.find(s=>s.id===replacing)?.name||'':'';
  return !$('subscription_import').hidden&&($('subscription_input').value.trim()||$('subscription_name').value.trim()!==original);
}
function draftToResume(){
  const editingSubscription=!$('subscription_import').hidden&&(replacing||subscriptionDirty());
  if(editingSubscription&&(!cloudDraft||recentForm==='subscription'))return 'subscription';
  return cloudDraft?'cloud':'';
}
function sourceModeView(mode) {
  recentForm=mode;
  clearSavedDetails();
  notice('');
  for(const kind of ['cloud','subscription'])$('source_'+kind).setAttribute('aria-pressed',String(mode===kind));
  $('cloud_flow').hidden=mode!=='cloud';
  $('subscription_panel').hidden=mode!=='subscription';
}
$('source_cloud').onclick=()=>sourceModeView('cloud');
$('source_subscription').onclick=()=>action(async()=>{sourceModeView('subscription');await loadSubscriptions();});
function normalize(value) {
  return value.toLowerCase().replaceAll('香港','hong kong').replaceAll('日本','japan').replaceAll('新加坡','singapore').replaceAll('美国','usa').replace(/[-_ ]+/g,'');
}
function probeResult(id) {
  if(!id)return undefined;
  return state.diagnostic?.profile===id?state.diagnostic:state.diagnostics?.[id];
}
function batchRunning(){return Object.values(state.batches||{}).some(batch=>batch.state==='running');}
function renderNodes() {
  const source=sources.find(s=>s.id===sourceId), rows=source?.nodes||[];
  const chosen=state.profiles?.find(p=>p.id===current)?.subscription_ref;
  const query=normalize($('node_filter').value.trim());
  const batch=state.batches?.[sourceId];
  const filter=$('reachable_only');
  const canFilter=!!batch?.passed;
  if(!canFilter)filter.checked=false;
  $('reachable_option').hidden=!canFilter;
  const reachable=filter.checked;
  const key=JSON.stringify([source?.id,listVersion,query,current,reachable,reachable&&batch?.passed]);
  if(key!==listKey){
    listKey=key;
    const supported=rows.filter(n=>n.supported);
    const visible=supported.filter(n=>normalize(n.name+' '+n.type).includes(query)&&(!reachable||batch.nodes[n.id]?.state==='response'));
    if(reachable)visible.sort((a,b)=>batch.nodes[a.id].elapsed_ms-batch.nodes[b.id].elapsed_ms);
    const groups=new Map();
    for(const n of rows.filter(n=>!n.supported)){
      if(!groups.has(n.reason))groups.set(n.reason,[]);
      groups.get(n.reason).push(n.name);
    }
    $('unsupported').hidden=!groups.size;
    $('unsupported_title').textContent='查看不兼容原因（'+(rows.length-supported.length)+'）';
    $('reasons').replaceChildren(...Array.from(groups,([reason,names])=>{
      const detail=document.createElement('details'),title=document.createElement('summary'),list=document.createElement('p');
      title.textContent=names.length+' 个 · '+reason;list.textContent=names.join('、');
      detail.append(title,list);return detail;
    }));
    $('nodes').replaceChildren(...visible.map(n=>{
      const row=document.createElement('div');row.className='node-row';row.dataset.node=n.id;
      const description=document.createElement('div'),name=document.createElement('strong'),kind=document.createElement('small');
      name.textContent=n.name;kind.textContent=n.type.toUpperCase();description.append(name,kind);
      const test=document.createElement('button');test.className='check-node';test.setAttribute('aria-label','检测 '+n.name);
      test.onclick=()=>action(async()=>{
        if(probeResult(nodeProbes.get(source.id+'/'+n.id))?.state==='running'){await api('cancel-diagnostic',{});return;}
        const d=await api('subscriptions/test',{source:source.id,node:n.id});nodeProbes.set(source.id+'/'+n.id,d.profile);saveNodeProbes();
      });
      const use=document.createElement('button');const active=chosen?.source===source.id&&chosen.node===n.id;
      use.textContent=active?(n.needs_apply?'应用更新':'当前使用'):'设为当前';
      use.disabled=active&&!n.needs_apply;use.setAttribute('aria-label',use.textContent+' '+n.name);
      use.onclick=()=>action(async()=>{const p=await api('subscriptions/select',{source:source.id,node:n.id});await used(p.id);await loadSubscriptions();});
      const result=document.createElement('span');result.className='node-status';result.setAttribute('role','status');
      row.append(description,test,use,result);return row;
    }));
    $('node_hint').textContent=!supported.length?'可在上方编辑订阅，更换为兼容的 SS 来源。':!visible.length?'没有匹配的节点，请调整搜索。':visible.length+' 个可选节点';
  }
  for(const row of $('nodes').children){
    const d=probeResult(nodeProbes.get(source.id+'/'+row.dataset.node));
    const test=row.querySelector('.check-node'), result=row.querySelector('.node-status');
    test.textContent=d?.state==='running'?'取消检测':'检测';
    test.setAttribute('aria-label',test.textContent+' '+row.querySelector('strong').textContent);
    test.disabled=busy||batchRunning()||(state.diagnostic?.state==='running'&&d?.state!=='running');
    const sampled=batch?.nodes[row.dataset.node];
    const newerSingle=d&&(d.state==='running'||!batch||d.time>=(sampled?.time||batch.started));
    const message=newerSingle?describeProbe(d):sampled?describeProbe(sampled):batch?.state==='running'?'等待检测':batch?'未检测':'';

    if(result.textContent!==message)result.textContent=message;
  }
}
let listVersion=0;
function launcherNameNotice(result) {
  if(result.launcher_warning)return result.launcher_warning;
  if(!result.launcher_names?.length)return '';
  $('launcher_feedback').textContent='';
  return '已同步到 CC 启动器。已打开的启动器重新打开后可见新名称。';
}
$('register_preset').onclick=()=>action(async()=>{
  try{
    const result=await api('launcher/preset',{id:current});
    const prefix={existing:'已在启动器中',updated:'已更新启动器名称',created:'已添加到启动器'}[result.status];
    $('launcher_feedback').textContent=prefix+'。在项目的「代理」里选择「'+result.name+'」并保存。如已打开项目编辑页，重新进入即可。';
  }catch(error){$('launcher_feedback').textContent=error.message;}
});
function commandHint(){
  $('cmd_permissions').textContent=!$('cmd_bypass').checked?'使用 CLI 原有的权限确认设置。':$('cmd_cli').value==='codex'?'Codex 会关闭沙箱和权限确认。':'Claude Code 会跳过权限确认。';
}
for(const id of ['cmd_cli','cmd_shell','cmd_dir','cmd_bypass'])$(id).oninput=()=>{
  commandHint();$('cmd_preview').hidden=true;$('cmd_preview').value='';$('copy_status').textContent='';
};
$('copy_cmd').onclick=()=>action(async()=>{
  const {command}=await api('command',{shell:$('cmd_shell').value,cli:$('cmd_cli').value,directory:$('cmd_dir').value,bypass:$('cmd_bypass').checked});
  $('cmd_preview').value=command;$('cmd_preview').hidden=false;
  try{
    await navigator.clipboard.writeText(command);
    $('copy_status').textContent='已复制，粘贴到所选终端运行。';
  }catch{
    $('copy_status').textContent='请手动复制下面的命令。';
    $('cmd_preview').focus();$('cmd_preview').select();
  }
});
function renderCatalog(){
  const source=sources.find(s=>s.id===sourceId), rows=source?.nodes||[];
  const importing=!$('subscription_import').hidden;
  $('catalog').hidden=!source||importing;
  $('add_subscription').hidden=importing;
  $('update_subscription').hidden=!source?.can_update;
  $('replace_subscription').textContent=source?'编辑「'+source.name+'」':'编辑订阅';

  const ok=rows.filter(n=>n.supported).length;
  const batch=state.batches?.[sourceId], running=batch?.state==='running';
  $('batch_test').textContent=running?'取消全部检测':'检测全部节点';
  $('batch_test').disabled=busy||!ok||(!running&&(batchRunning()||state.diagnostic?.state==='running'));
  const status=$('batch_status');
  const prefix={done:'检测完成',running:'检测中',cancelled:'已取消'};
  const msg=batch?prefix[batch.state]+' · '+(batch.passed+batch.failed)+' / '+batch.total+' · 可达 '+batch.passed+' · 失败 '+batch.failed+(batch.skipped?' · 跳过 '+batch.skipped+' 个不兼容节点':''):batchRunning()?'其他订阅正在检测':ok?'测量整份订阅的连通性和延迟，保留当前节点。':'';
  if(status.textContent!==msg)status.textContent=msg;
  const reasons=[...new Set(rows.filter(n=>!n.supported).map(n=>n.reason))];
  $('catalog_info').textContent=ok?rows.length+' 个节点 · '+ok+' 个兼容':rows.length+' 个节点均不兼容。'+reasons.join('。')+'。可以更换 SS 订阅地址。';
  $('region_nodes').hidden=!source;
}
async function loadSubscriptions() {
  sources=(await api('subscriptions')).sources;
  if(!sources.some(s=>s.id===sourceId))sourceId=sources[0]?.id||'';
  $('subscriptions').replaceChildren(...sources.map(s=>new Option(s.name,s.id)));
  $('subscriptions').value=sourceId;
  if(!sources.length&&$('subscription_import').hidden&&!$('subscription_panel').hidden)openImport(false);
  listVersion++;renderCatalog();renderNodes();
}
$('batch_test').onclick=()=>action(async()=>{
  const running=state.batches?.[sourceId]?.state==='running';
  await api(running?'subscriptions/cancel-all':'subscriptions/test-all',{id:sourceId});
});
function openImport(replace) {
  recentForm='subscription';
  clearSavedDetails();
  const hasUrl=sources.find(s=>s.id===sourceId)?.can_update;
  $('sub_saved').hidden=!replace;$('reveal_url').hidden=!hasUrl;
  $('sub_source_hint').textContent=hasUrl?'已保存订阅网址，可用于更新节点。':'已保存节点，未保存原始订阅网址。要在线更新，请在下方填入服务商的 HTTPS 订阅地址并保存。';
  $('source_input_label').textContent=replace?'替换订阅地址或配置（选填）':'订阅地址、SS 链接或配置内容';
  notice('');
  replacing=replace?sourceId:'';
  $('import_error').textContent='';
  $('import_heading').textContent=replace?'编辑订阅「'+sources.find(s=>s.id===sourceId).name+'」':'添加新订阅';
  $('subscription_import').hidden=false;
  $('subscription_input').placeholder=replace?'只改名称可留空；更换来源请粘贴新链接或配置':'粘贴 HTTPS 订阅、ss:// 节点或配置';
  $('import_subscription').textContent=replace?'保存订阅':'导入';
  $('subscription_name').value=replace?sources.find(s=>s.id===sourceId).name:'';
  $('subscription_input').value='';
  renderCatalog();
  if(!$('connections').hidden&&!$('subscription_panel').hidden)$('subscription_input').focus();
}
$('add_subscription').onclick=()=>openImport(false);
$('replace_subscription').onclick=()=>openImport(true);
$('cancel_import').onclick=()=>{clearSavedDetails();$('subscription_import').hidden=true;$('subscription_input').value='';replacing='';renderCatalog();};
$('remove_subscription').onclick=()=>action(async()=>{
  const source=sources.find(s=>s.id===sourceId);
  if(!source||!confirm('从列表移除「'+source.name+'」？已保存的节点方案仍可启动，再次更新需要重新导入。'))return;
  await api('subscriptions/remove',{id:sourceId});forgetSourceProbes(sourceId);
  sourceId='';replacing='';$('subscription_input').value='';$('node_filter').value='';
  await loadSubscriptions();notice('已移除订阅。已保存的节点方案仍然可用。');
});
$('node_filter').oninput=renderNodes;
$('reachable_only').onchange=renderNodes;
$('subscriptions').onchange=()=>{
  sourceId=$('subscriptions').value;$('node_filter').value='';$('reachable_only').checked=false;renderNodes();
  $('cancel_import').click();renderCatalog();
};
$('install_components').onclick=()=>action(async()=>{await api('components/install',{});notice('正在安装节点支持组件。');});
$('import_subscription').onclick=()=>action(async()=>{
  $('import_error').textContent='';
  const input=$('subscription_input').value.trim();
  if(!input&&replacing){
    const result=await api('subscriptions/rename',{id:replacing,name:$('subscription_name').value.trim()});
    clearSavedDetails();$('subscription_import').hidden=true;replacing='';await loadSubscriptions();notice('已保存订阅名称。'+launcherNameNotice(result));return;
  }
  if(!input)throw new Error('请粘贴订阅地址、SS 链接或配置内容。');
  if(/^http:\/\//i.test(input))throw new Error('远程订阅需要 HTTPS 地址。');
  const payload={name:$('subscription_name').value.trim()||(replacing?'':'我的订阅'),id:replacing||null};
  if(/^https:\/\/\S+$/i.test(input))payload.url=input;else payload.text=input;
  const result=await api('subscriptions/import',payload);
  clearSavedDetails();sourceId=result.id;replacing='';forgetSourceProbes(sourceId);$('subscription_input').value='';
  $('subscription_import').hidden=true;$('node_filter').value='';
  await loadSubscriptions();notice('已保存订阅。'+(result.supported?'在节点旁点「设为当前」即可使用。':'请更换兼容的订阅来源。')+launcherNameNotice(result));
});
$('update_subscription').onclick=()=>action(async()=>{
  const result=await api('subscriptions/import',{id:sourceId});forgetSourceProbes(sourceId);await loadSubscriptions();
  notice('已更新节点列表。如当前节点有变更，可在节点旁点「应用更新」。'+launcherNameNotice(result));
});
async function locateCurrent(){
  showPage('connections');
  if(state.source&&sources.some(s=>s.id===state.source)){
    sourceId=state.source;$('node_filter').value='';sourceModeView('subscription');await loadSubscriptions();
    const chosen=$('nodes').querySelector('button[disabled]:not(.check-node)');
    if(chosen)chosen.scrollIntoView({block:'nearest'});
  }else if(state.profiles.some(p=>p.id===current&&p.type!=='node')){
    cloudId=current;sourceModeView('cloud');
  }
}
$('locate_current').onclick=()=>action(locateCurrent);
$('go_config').onclick=()=>action(async()=>{
  showPage('connections');
  const form=draftToResume();
  if(form){sourceModeView(form);return;}
  await locateCurrent();
});
async function used(id) {
  $('copy_status').textContent='';$('cmd_preview').hidden=true;
  const firstConnection=!current;
  await load(id);await refresh();if(firstConnection&&state.windows)showPage('apps');notice('已选用「'+config.name+'」。');
}
$('use_cloud').onclick=()=>action(async()=>{await api('use',{id:cloudId});await used(cloudId);});
$('profiles').onchange=()=>action(async()=>{cloudId=$('profiles').value;notice('');});
let cloudDraft=null;
const endpointFields=['name','server_ip','server_port','server_name','interface','tls_fingerprint'];
async function openCloud(id){
  recentForm='cloud';
  clearSavedDetails();
  notice('');
  cloudDraft=id?await api('cloud/edit',{id}):{id:'',revision:null,config:{...defaults,server_port:443},credentials:{username:'',password:''}};
  for(const key of endpointFields)$(key).value=cloudDraft.config[key]??'';
  $('cloud_cert').open=!!cloudDraft.config.tls_fingerprint;
  for(const key of ['username','password'])$(key).value=cloudDraft.credentials[key];
  $('cloud_error').textContent='';
  $('cloud_heading').textContent=id?'编辑云节点「'+cloudDraft.config.name+'」':'添加新云节点';
  $('cloud_list').hidden=true;$('cloud_form').hidden=false;
}
function credentialsChanged(){
  return ['username','password'].some(key=>$(key).value!==cloudDraft.credentials[key]);
}
function closeCloud(){
  clearSavedDetails();cloudDraft=null;$('cloud_form').reset();$('cloud_form').hidden=true;$('cloud_list').hidden=false;
}
$('edit').onclick=()=>action(()=>openCloud(cloudId));
$('new').onclick=()=>action(()=>openCloud(''));
$('cloud_cancel').onclick=()=>{closeCloud();notice('');};
$('cloud_form').onsubmit=event=>{
  event.preventDefault();
  action(async()=>{
    if(!cloudDraft)return;
    $('cloud_error').textContent='';
    const next={...cloudDraft.config};
    for(const key of endpointFields)next[key]=$(key).value.trim();
    next.server_port=Number(next.server_port);
    if(!next.name||!next.server_ip)throw new Error('请填写名称和服务器 IP。');
    if(next.tls_fingerprint&&!/^(?:[a-f0-9]{64}|(?:[a-f0-9]{2}:){31}[a-f0-9]{2})$/i.test(next.tls_fingerprint))throw new Error('请填写 64 位十六进制 SHA-256 指纹，可用冒号分隔。');
    const data={id:cloudDraft.id,revision:cloudDraft.revision,config:next};
    if(!data.id||credentialsChanged()){
      if(!$('username').value||!$('password').value)throw new Error('请填写用户名和密码。');
      data.credentials={username:$('username').value,password:$('password').value};
    }
    const result=await api('save',data);
    cloudId=result.id;
    if(current===result.id)fill(result);
    closeCloud();await refresh();$('profiles').focus();
    notice('云节点「'+next.name+'」已保存。'+(cloudId===current?'新启动的连接使用更新后的配置。':'点「设为当前连接」即可切换。')+launcherNameNotice(result));
  });
};
let defaults=null;
$('global_toggle').onclick=()=>action(async()=>{
  const system=state.global_proxy||{};
  await api(system.on||system.recover?'global/off':'global/on',{});
  notice(system.on||system.recover?'已关闭全局使用。':'已开启全局使用。');
});
let directPolicy;
function renderDirect(policy) {
  directPolicy=policy;
  $('china_enabled').checked=policy.china;
  const list=$('rule_list');
  const locals=['localhost','*.localhost','*.local','127.0.0.0/8','::1/128'];
  const isLocal=address=>locals.includes(address);
  const group=document.createElement('details'),summary=document.createElement('summary');
  group.open=!!list.querySelector('details[open]');
  const localCount=policy.entries.filter(isLocal).length;
  summary.textContent='本机和局域网名称（'+localCount+'）';group.append(summary);
  list.replaceChildren();
  for(const address of policy.entries){
    const row=document.createElement('div'),name=document.createElement('span'),del=document.createElement('button');
    row.className='policy-line';name.textContent=address;
    if(isLocal(address)||defaults.direct.includes(address)||defaults.company_dns.domains.includes(address)){
      const preset=document.createElement('small');preset.textContent='预置';name.append(preset);
    }
    del.textContent='删除';del.setAttribute('aria-label','删除 '+address);
    del.onclick=()=>action(()=>changeDirect({op:'remove',value:address},'已删除 '+address));
    row.append(name,del);(isLocal(address)?group:list).append(row);
  }
  if(localCount)list.append(group);
  const dns=Object.entries(policy.dns).filter(([address])=>policy.entries.includes(address));
  $('company_info').hidden=!dns.length;
  const byServers=new Map();
  for(const [domain,servers] of dns){
    const key=servers.join('、');byServers.set(key,[...(byServers.get(key)||[]),domain]);
  }
  $('company_info_rows').replaceChildren(...[...byServers].map(([servers,names])=>{
    const line=document.createElement('p');line.textContent=names.join('、')+' → '+servers;return line;
  }));
}
async function loadDirect(){renderDirect(await api('direct-list'));}
async function changeDirect(change,message){
  try{
    renderDirect(await api('direct-list',{...change,revision:directPolicy.revision}));
    $('rule_feedback').textContent=message;
  }catch(error){
    await loadDirect();throw error;
  }
}
$('rule_form').onsubmit=event=>{
  event.preventDefault();action(async()=>{
    const value=$('rule_value').value.trim();
    await changeDirect({op:'add',value},'已添加 '+value);
    $('rule_value').value='';
  });
};
$('china_enabled').onchange=()=>action(()=>changeDirect({op:'china',enabled:$('china_enabled').checked},'已保存国内直连设置'));
(async()=>{
  try{
    defaults=await api('default-rules');await refresh();await loadDirect();sourceId=state.source||'';await loadSubscriptions();
    const initial=state.profiles.find(p=>p.id===current)||state.profiles.find(p=>p.id===requested);
    if(initial){
      await load(initial.id);
      if(initial.type==='node'){
        sourceId=state.source||config.subscription_ref?.source;
        sourceModeView('subscription');await loadSubscriptions();
      }else{cloudId=initial.id;}
    }else if(!state.profiles.some(p=>p.type!=='node')){
      sourceModeView('subscription');await loadSubscriptions();
    }
    await refresh();
    if(fragment.get('page')==='rules')showPage('rules');
    if(fragment.get('page')==='connections'||(!current&&state.windows&&!fragment.get('page')?.match(/^(connections|rules)$/))){
      showPage('connections');
      if(fragment.get('source')==='cloud')sourceModeView('cloud');
    }
    poll=setInterval(()=>{if(!busy)refresh().catch(()=>notice('管理连接已关闭，请从启动器重新打开。',true));},2000);
  }catch(e){notice(e.message,true);}
})();
