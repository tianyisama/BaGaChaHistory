const token = document.querySelector('meta[name="api-token"]').content;
const $ = id => document.getElementById(id);
const client = crypto.randomUUID();
let state = null;
let chart = null;
let busy = false;
let settings = null;
let software = null;
let softwareTimer = null;
let preferenceQueue = Promise.resolve();
let pendingDelete = null;

async function api(path, options = {}) {
  const response = await fetch(path, {...options, headers: {'X-Gacha-Token': token, 'Content-Type': 'application/json', ...options.headers}});
  if (!response.ok) {
    const data = await response.json();
    throw new Error(data.error || '操作未完成，请重试。');
  }
  return response;
}

function message(text, error = false) {
  $('updated').textContent = text;
  $('updated').classList.toggle('error', error);
}

function setBusy(value) {
  busy = value;
  $('update').disabled = value;
  $('files').disabled = value;
  $('account').disabled = value || !state?.accounts?.length;
  $('login').disabled = value || !$('login-account').value;
  $('read-login-accounts').disabled = value;
  $('initialize-session').disabled = value;
  $('update').classList.toggle('loading', value);
  $('update').querySelector('span').textContent = value ? '更新中' : '更新数据';
}

function closeMenu() {
  $('file-menu').hidden = true;
  $('files').setAttribute('aria-expanded', 'false');
}

function render(data) {
  state = data;
  if ($('settings').hidden) syncSettings(data);
  $('account').replaceChildren();
  for (const id of data.accounts) $('account').add(new Option(id, id, false, id === data.account_id));
  if (!data.accounts.length) $('account').add(new Option('暂无账号', ''));
  $('account').disabled = busy || !data.accounts.length;
  $('report').hidden = !data.total;
  $('empty').hidden = !!data.total;
  message(data.updated_at ? `上次数据更新时间为：${new Date(data.updated_at).toLocaleString('zh-CN')}` : '');
  if (!data.total) return;
  if (!chart) chart = echarts.init($('chart'), null, {renderer: 'canvas'});
  const slices = [3, 2, 1].map(star => ({name: `${star}星`, value: data.rarities[String(star)] || 0}));
  chart.setOption({
    animationDuration: 180,
    color: ['#fac858', '#91cc75', '#5470c6'],
    tooltip: {trigger: 'item', formatter: value => `${value.marker}${value.name}：${(value.value / data.total * 100).toFixed(2)}%`, padding: 7, textStyle: {fontSize: 13}},
    legend: {top: '2%', left: 'center', selectedMode: false, itemWidth: 25, itemHeight: 14, itemGap: 18, textStyle: {fontSize: 13, color: '#4b5563'}},
    series: [{name: '限定募集', type: 'pie', top: 35, startAngle: 70, radius: ['0%', '90%'],
      labelLine: {length: 0, length2: 10},
      label: {overflow: 'break', fontSize: 13, color: '#4b5563', formatter: value => value.name},
      emphasis: {scaleSize: 5}, data: slices}]
  }, true);
  $('chart').setAttribute('aria-label', slices.map(value => `${value.name} ${(value.value / data.total * 100).toFixed(2)}%`).join('，'));
  $('dates').textContent = `${data.start_date}　-　${data.end_date}`;
  $('total').replaceChildren('一共 ');
  const total = document.createElement('span'); total.className = 'number'; total.textContent = data.total;
  const remaining = document.createElement('span'); remaining.className = 'remaining'; remaining.textContent = data.since_last_three;
  $('total').append(total, ' 抽 已累计 ', remaining, ' 抽未出三星');
  $('three').textContent = `三星：${data.rarities['3']}　[${(data.rates['3'] * 100).toFixed(2)}%]`;
  $('two').textContent = `二星：[${(data.rates['2'] * 100).toFixed(2)}%]`;
  $('one').textContent = `一星：[${(data.rates['1'] * 100).toFixed(2)}%]`;
  $('history').replaceChildren('三星历史记录：');
  for (const row of data.history) {
    const item = document.createElement('span'); item.className = 'student'; item.style.color = row.color;
    item.textContent = `${row.name}${row.pickup ? '★' : ''}[${row.pulls}]`; item.title = row.time;
    $('history').append(item);
  }
  $('average').textContent = data.average_three == null ? '' : `三星平均出货次数为：${data.average_three.toFixed(2)}`;
  resizeChart();
}

function resizeChart() {
  if (!chart || !$('chart').clientWidth) return;
  chart.setOption({series: [{radius: ['0%', $('chart').clientWidth < 480 ? '78%' : '90%']}]});
  chart.resize();
}

async function load(account) {
  const response = await api('/api/state' + (account ? '?account=' + encodeURIComponent(account) : ''));
  render(await response.json());
}

async function update() {
  if (busy) return;
  await preferenceQueue;
  setBusy(true); closeMenu(); message('正在读取募集记录…');
  try {
    await api('/api/update', {method: 'POST', body: JSON.stringify({account_id:state?.account_id})});
    for (;;) {
      await new Promise(resolve => setTimeout(resolve, 750));
      const response = await api('/api/job'); const job = await response.json();
      if (job.state === 'complete') {await load(job.account_id); break;}
      if (job.state === 'error') throw new Error(job.message);
      if (job.message) message(job.message);
    }
  } catch (error) {message(error.message, true);} finally {setBusy(false);}
}

function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob); const link = document.createElement('a');
  link.href = url; link.download = filename; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function exportFile(kind) {
  if (!state?.account_id) throw new Error('暂无可导出的账号。');
  if (kind === 'image') {
    const encoded = chart.getDataURL({pixelRatio: 3, backgroundColor: '#fff'}).split(',')[1];
    const bytes = Uint8Array.from(atob(encoded), value => value.charCodeAt(0));
    saveBlob(new Blob([bytes], {type: 'image/png'}), `BlueArchive-${state.account_id}.png`);
  } else {
    const response = await api(`/api/export?account=${encodeURIComponent(state.account_id)}&format=${kind}`);
    saveBlob(await response.blob(), `BlueArchive-${state.account_id}.${kind}`);
  }
}

async function importFile(file, uid) {
  const response = await api('/api/import', {method: 'POST', body: JSON.stringify({text: await file.text(), account_id: uid})});
  const result = await response.json(); await load(result.account_id);
}

$('update').addEventListener('click', update);
$('help').addEventListener('click', () => {
  const expanded = $('help').getAttribute('aria-expanded') !== 'true';
  $('help').setAttribute('aria-expanded', String(expanded));
  $('usage-hint').hidden = !expanded;
});
function settingsMessage(text = '', error = false) {
  $('settings-message').textContent = text;
  $('settings-message').classList.toggle('error', error);
}

function syncSettings(value) {
  settings = value;
  $('name-source').value = value.name_source || 'schale';
  const processMode = value.extraction_method === 'process';
  $('extraction-method').value = processMode ? 'process' : 'credentials';
  $('credential-options').hidden = processMode;
  $('login-options').hidden = processMode;
  $('game-directory-options').hidden = processMode;
  $('game-directory').value = value.game_directory || '';
  $('source-label').textContent = processMode ? '数据来源' : '初始化来源';
  $('input-source').value = value.input_source || 'auto';
  $('adb-options').hidden = value.input_source !== 'adb';
  $('usage-hint').textContent = processMode
    ? '进入游戏后点开募集记录，然后回到本工具更新数据。'
    : '首次在设置中读取本机账号并登录，之后选择账号更新数据。登录态失效时手动重新登录。';
  $('empty').textContent = processMode
    ? '打开游戏「募集記録」后，点击更新数据。'
    : '在设置中登录账号后，点击更新数据。';
  $('auto-update').checked = value.auto_update !== false;
  $('proxy-mode').value = value.proxy_mode || 'system';
  $('proxy-url').value = value.proxy_url || '';
  $('custom-proxy').hidden = value.proxy_mode !== 'custom';
}

function saveSettings(changes) {
  const operation = preferenceQueue.then(async () => {
    const response = await api('/api/preferences', {method:'POST', body:JSON.stringify(changes)});
    const result = await response.json();
    syncSettings(result); settingsMessage();
    return result;
  });
  preferenceQueue = operation.catch(() => {});
  return operation.catch(error => {
    if (settings) syncSettings(settings);
    settingsMessage(error.message, true);
    return null;
  });
}

async function openSettings() {
  closeMenu(); $('dashboard').hidden = true; $('settings').hidden = false;
  $('options').setAttribute('aria-expanded', 'true'); $('settings').focus();
  document.title = '设置 · 蔚蓝档案募集记录';
  try {
    const response = await api('/api/preferences'); syncSettings(await response.json());
    await Promise.all([loadSoftware(), loadSession(), loadAbout(), settings.input_source === 'adb' ? loadAdbTargets() : Promise.resolve()]);
  } catch (error) {settingsMessage(error.message, true);}
}

function closeSettings() {
  $('settings').hidden = true; $('dashboard').hidden = false;
  $('options').setAttribute('aria-expanded', 'false'); $('options').focus();
  document.title = 'Blue Archive 募集记录';
  clearTimeout(softwareTimer); resizeChart();
}
$('options').addEventListener('click', openSettings);
$('close-settings').addEventListener('click', closeSettings);

async function loadSession() {
  const response = await api('/api/session' + (state?.account_id ? '?account='+encodeURIComponent(state.account_id) : '')); const value = await response.json();
  $('session-account').textContent = value.ready ? `${value.account_id} · 已保存` : '所选账号尚未登录';
}
async function readLoginAccounts() {
  if (busy) return;
  $('read-login-accounts').disabled = true;
  settingsMessage('正在读取本机账号…');
  try {
    const response = await api('/api/login/accounts'); const {accounts} = await response.json();
    const previous = $('login-account').value;
    $('login-account').replaceChildren();
    for (const item of accounts) $('login-account').add(new Option(`${item.account_id} · ${item.source}`,item.id));
    if (!accounts.length) $('login-account').add(new Option('未找到登录缓存',''));
    const selected = accounts.find(item => item.id===previous) || accounts.find(item => item.account_id===state?.account_id);
    if (selected) $('login-account').value = selected.id;
    $('login').disabled = !accounts.length;
    settingsMessage(accounts.length ? '' : '请先在 PC 或模拟器的日服游戏中登录一次，再读取本机账号。',!accounts.length);
  } catch (error) {settingsMessage(error.message,true);}
  finally {$('read-login-accounts').disabled = busy;}
}
$('read-login-accounts').addEventListener('click',readLoginAccounts);
$('login-account').addEventListener('change',() => {$('login').disabled=busy || !$('login-account').value;});
$('save-game-directory').addEventListener('click',async () => {
  const result = await saveSettings({game_directory:$('game-directory').value});
  if (result) settingsMessage('客户端目录已保存。');
});
$('login').addEventListener('click',async () => {
  if (busy || !$('login-account').value) return;
  await preferenceQueue;
  const credential = $('login-account').value;
  setBusy(true);
  try {
    await api('/api/login',{method:'POST',body:JSON.stringify({credential_id:credential})});
    for (;;) {
      await new Promise(resolve => setTimeout(resolve,750));
      const response = await api('/api/job'); const job = await response.json();
      if (job.state==='error') throw new Error(job.message);
      if (job.state==='complete') {
        await load(job.account_id); await loadSession();
        settingsMessage(`账号 ${job.account_id} 已登录。`); break;
      }
      settingsMessage(job.message || '正在登录…');
    }
  } catch (error) {settingsMessage(error.message,true);}
  finally {setBusy(false);}
});
async function loadAbout() {
  const response = await api('/api/about'); const value = await response.json();
  $('game-data-version').textContent = `角色数据版本：${value.game_data_revision?.slice(0,12) || '内置'}`;
  $('mapping-data-version').textContent = `译名数据版本：${value.mapping_revision?.slice(0,12) || '内置'}`;
  $('community-source').hidden = value.name_source !== 'community';
}
$('initialize-session').addEventListener('click', async () => {
  if (busy) return;
  await preferenceQueue; setBusy(true); $('initialize-session').disabled = true;
  try {
    await api('/api/session/initialize', {method:'POST',body:'{}'});
    for (;;) {
      await new Promise(resolve => setTimeout(resolve,750));
      const response = await api('/api/job'); const job = await response.json();
      if (job.state === 'error') throw new Error(job.message);
      if (job.state === 'complete') {
        await Promise.all([load(job.account_id), loadSession()]);
        settingsMessage('登录态已初始化。'); break;
      }
      settingsMessage(job.message || '正在初始化登录态…');
    }
  } catch (error) {settingsMessage(error.message,true);}
  finally {setBusy(false); $('initialize-session').disabled=false;}
});

async function loadAdbTargets() {
  $('refresh-adb').disabled = true;
  try {
    const response = await api('/api/adb-targets'); const {targets} = await response.json();
    $('adb-target').replaceChildren(new Option(targets.length ? '自动选择已运行的游戏' : '未发现已运行的日服游戏', ''));
    for (const target of targets) $('adb-target').add(new Option(target.label, target.id));
    $('adb-target').value = settings?.adb_target || '';
    if (!$('adb-target').value) $('adb-target').value = '';
  } catch (error) {settingsMessage(error.message, true);} finally {$('refresh-adb').disabled = false;}
}
$('input-source').addEventListener('change', async () => {
  const source = $('input-source').value;
  $('adb-options').hidden = source !== 'adb';
  await saveSettings({input_source:source});
  if (source === 'adb') await loadAdbTargets();
});
$('extraction-method').addEventListener('change', async () => {
  const result = await saveSettings({extraction_method:$('extraction-method').value});
  if (result?.extraction_method === 'process' && result.input_source === 'adb') await loadAdbTargets();
});
$('adb-target').addEventListener('change', () => saveSettings({adb_target:$('adb-target').value || ''}));
$('refresh-adb').addEventListener('click', loadAdbTargets);
$('name-source').addEventListener('change', async () => {
  const result = await saveSettings({name_source:$('name-source').value});
  if (!result) return;
  try {
    await load(state?.account_id);
    await loadAbout();
    refreshNames();
  } catch (error) {settingsMessage(error.message, true);}
});
$('auto-update').addEventListener('change', async () => {
  await saveSettings({auto_update:$('auto-update').checked}); await loadSoftware();
});
$('proxy-mode').addEventListener('change', async () => {
  const mode = $('proxy-mode').value;
  $('custom-proxy').hidden = mode !== 'custom';
  if (mode !== 'custom') await saveSettings({proxy_mode:mode});
  else $('proxy-url').focus();
});
$('save-proxy').addEventListener('click', async () => {
  const url = $('proxy-url').value.trim();
  const result = await saveSettings({proxy_mode:'custom', proxy_url:url});
  if (result) settingsMessage('代理已保存。');
  else {$('proxy-mode').value = 'custom'; $('custom-proxy').hidden = false; $('proxy-url').value = url;}
});
$('proxy-url').addEventListener('keydown', event => {
  if (event.key === 'Enter') {event.preventDefault(); $('save-proxy').click();}
});

function showSoftware(value) {
  software = value;
  const working = ['checking', 'downloading', 'applying'].includes(value.state);
  $('check-software').disabled = working;
  $('software-status').textContent = `当前版本 ${value.current}${value.message ? '　' + value.message : ''}${value.state === 'downloading' ? ' ' + (value.percent || 0) + '%' : ''}`;
  $('software-status').classList.toggle('error', value.state === 'error');
  const downloadable = ['available', 'ready'].includes(value.state) || (value.state === 'error' && value.latest && value.latest !== value.current);
  $('install-software').hidden = !value.can_install || !downloadable;
  $('install-software').textContent = value.state === 'ready' ? '重启并更新' : '下载更新';
  $('software-release').hidden = value.can_install || !downloadable;
  $('software-release').href = value.release_url;
  clearTimeout(softwareTimer);
  if (working && !$('settings').hidden) softwareTimer = setTimeout(loadSoftware, 1000);
}

async function loadSoftware() {
  try {const response = await api('/api/software'); showSoftware(await response.json());}
  catch (error) {settingsMessage(error.message, true);}
}

async function softwareAction(action) {
  try {
    await preferenceQueue;
    const response = await api('/api/software', {method:'POST', body:JSON.stringify({action})});
    showSoftware(await response.json());
  } catch (error) {settingsMessage(error.message, true);}
}
$('check-software').addEventListener('click', () => softwareAction('check'));
$('install-software').addEventListener('click', () => softwareAction(software?.state === 'ready' ? 'apply' : 'download'));

async function loadAccounts() {
  const response = await api('/api/accounts'); const {accounts} = await response.json();
  $('account-list').replaceChildren();
  if (!accounts.length) {$('account-list').textContent = '暂无已保存账号。'; return;}
  const table = document.createElement('table'); table.className = 'account-table';
  const head = table.createTHead().insertRow();
  for (const label of ['账号 ID', '抽数', '操作']) {const cell = document.createElement('th'); cell.scope = 'col'; cell.textContent = label; head.append(cell);}
  const body = table.createTBody();
  for (const account of accounts) {
    const row = body.insertRow(); row.insertCell().textContent = account.id; row.insertCell().textContent = account.count;
    const remove = document.createElement('button'); remove.className = 'button danger'; remove.type = 'button'; remove.textContent = '删除';
    remove.setAttribute('aria-label', `删除账号 ${account.id} 的数据`);
    remove.addEventListener('click', () => {
      pendingDelete = account.id;
      $('delete-question').textContent = `删除账号 ${account.id} 的全部 ${account.count} 条本地记录？`;
      $('delete-confirmation').hidden = false; $('cancel-delete').focus();
    });
    row.insertCell().append(remove);
  }
  $('account-list').append(table);
}
$('manage-data').addEventListener('click', async () => {
  const expanded = $('manage-data').getAttribute('aria-expanded') !== 'true';
  $('manage-data').setAttribute('aria-expanded', String(expanded)); $('account-management').hidden = !expanded;
  if (expanded) {try {await loadAccounts();} catch (error) {settingsMessage(error.message, true);}}
});
$('cancel-delete').addEventListener('click', () => {pendingDelete = null; $('delete-confirmation').hidden = true; $('manage-data').focus();});
$('confirm-delete').addEventListener('click', async () => {
  if (!pendingDelete) return;
  $('confirm-delete').disabled = true;
  try {
    const response = await api('/api/accounts/delete', {method:'POST', body:JSON.stringify({account_id:pendingDelete})});
    const result = await response.json(); pendingDelete = null; $('delete-confirmation').hidden = true;
    await Promise.all([loadAccounts(), load(result.account_id)]); settingsMessage('账号数据已删除。');
  } catch (error) {settingsMessage(error.message, true);} finally {$('confirm-delete').disabled = false;}
});
$('account').addEventListener('change', () => load($('account').value).catch(error => message(error.message, true)));
$('files').addEventListener('click', () => {$('file-menu').hidden = !$('file-menu').hidden; $('files').setAttribute('aria-expanded', String(!$('file-menu').hidden)); if (!$('file-menu').hidden) $('file-menu').querySelector('button').focus();});
document.addEventListener('click', event => {if (!event.target.closest('.menu-anchor')) closeMenu();});
document.addEventListener('keydown', event => {
  if (event.key !== 'Escape') return;
  if (!$('account-dialog').open && !$('settings').hidden) {closeSettings(); return;}
  if (!$('file-menu').hidden) {closeMenu(); $('files').focus();}
});
$('file-menu').addEventListener('click', async event => {
  const kind = event.target.dataset.action; if (!kind) return; closeMenu();
  if (kind === 'import') {$('import-file').click(); return;}
  try {await exportFile(kind);} catch (error) {message(error.message, true);}
});
$('import-file').addEventListener('change', async () => {
  const file = $('import-file').files[0]; if (!file) return;
  try {
    const text = await file.text(); const metadata = JSON.parse(text);
    if (!metadata.account?.id) {
      $('account-dialog').returnValue = ''; $('account-dialog').showModal(); $('import-account').focus();
      const uid = await new Promise(resolve => $('account-dialog').addEventListener('close', () => resolve($('account-dialog').returnValue === 'confirm' ? $('import-account').value : null), {once: true}));
      if (uid) await importFile(file, uid);
    } else {await importFile(file);}
  } catch (error) {message(error.message, true);} finally {$('import-file').value = '';}
});
$('cancel-account').addEventListener('click', () => $('account-dialog').close('cancel'));
$('file-menu').addEventListener('keydown', event => {
  if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
  event.preventDefault(); const items = [...$('file-menu').querySelectorAll('button')];
  let index = items.indexOf(document.activeElement);
  if (event.key === 'Home') index = 0;
  else if (event.key === 'End') index = items.length - 1;
  else index = (index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
  items[index].focus();
});
new ResizeObserver(resizeChart).observe($('chart'));
function heartbeat() {api('/api/client', {method:'POST', body:JSON.stringify({client})}).catch(() => {});}
heartbeat();
setInterval(heartbeat, 30000);
window.addEventListener('pagehide', () => {
  fetch('/api/close', {method:'POST', keepalive:true, headers:{'X-Gacha-Token':token, 'Content-Type':'application/json'}, body:JSON.stringify({client})}).catch(() => {});
});
load().catch(error => message(error.message, true));
api('/api/preferences').then(response => response.json()).then(syncSettings).catch(error => message(error.message, true));
async function refreshNames() {
  try {
    for (let i = 0; i < 45; i++) {
      await new Promise(resolve => setTimeout(resolve, 1000));
      const response = await api('/api/mapping'); const mapping = await response.json();
      if (mapping.state !== 'updating') {
        if (mapping.revision && mapping.revision !== state?.mapping_revision) await load(state?.account_id);
        if (!$('settings').hidden) await loadAbout();
        return;
      }
    }
  } catch (_) {}
}
refreshNames();
