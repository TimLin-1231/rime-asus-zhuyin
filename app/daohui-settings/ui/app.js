'use strict';
// 島輝 設定 — plain JS frontend. Talks to the Rust side through
// window.__TAURI__ (withGlobalTauri). Opened in a normal browser it uses a
// small built-in mock so the layout can be previewed.

const TAURI = window.__TAURI__;
const invoke = TAURI ? TAURI.core.invoke : (cmd, args) => mockInvoke(cmd, args);
const listen = TAURI ? TAURI.event.listen : (name, fn) => mockListen(name, fn);

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === 'class') e.className = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    e.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return e;
}

function fmtBytes(n) {
  if (n === null || n === undefined) return '—';
  if (n < 1024) return `${n} B`;
  const units = ['KB', 'MB', 'GB'];
  let v = n / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v >= 100 ? v.toFixed(0) : v.toFixed(1)} ${units[i]}`;
}

let toastTimer = null;
function toast(msg, kind = 'info') {
  const t = $('#toast');
  t.textContent = msg;
  t.className = `toast ${kind}`;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, kind === 'error' ? 7000 : 3500);
}

/** invoke() that reports errors as a toast and rethrows. */
async function call(cmd, args) {
  try {
    return await invoke(cmd, args);
  } catch (e) {
    toast(String(e), 'error');
    throw e;
  }
}

function busy(btn, on) {
  btn.disabled = on;
  btn.classList.toggle('busy', on);
}

function confirmDialog(title, body, okLabel = '確定', danger = false) {
  return new Promise((resolve) => {
    const m = $('#modal');
    $('#modal-title').textContent = title;
    $('#modal-body').textContent = body;
    const ok = $('#modal-ok');
    const cancel = $('#modal-cancel');
    ok.textContent = okLabel;
    ok.classList.toggle('danger', danger);
    m.hidden = false;
    ok.focus();
    const done = (v) => {
      m.hidden = true;
      ok.removeEventListener('click', onOk);
      cancel.removeEventListener('click', onCancel);
      document.removeEventListener('keydown', onKey);
      resolve(v);
    };
    const onOk = () => done(true);
    const onCancel = () => done(false);
    const onKey = (e) => { if (e.key === 'Escape') done(false); };
    ok.addEventListener('click', onOk);
    cancel.addEventListener('click', onCancel);
    document.addEventListener('keydown', onKey);
  });
}

// ------------------------------------------------------------ navigation

const loaders = {};
const loaded = new Set();

function show(page) {
  if (!loaders[page]) page = 'about';
  for (const b of $$('.nav-item')) b.classList.toggle('active', b.dataset.page === page);
  for (const s of $$('.page')) s.hidden = s.id !== `page-${page}`;
  try { localStorage.setItem('daohui.page', page); } catch (_) { /* ignore */ }
  const first = !loaded.has(page);
  loaded.add(page);
  loaders[page](first);
}

for (const b of $$('.nav-item')) b.addEventListener('click', () => show(b.dataset.page));

// Links and folders (fixed targets only).
let about = null;
const LINKS = {
  repo: () => about && about.repoUrl,
  license: () => about && about.licenseUrl,
  model: () => modelState && modelState.sourceUrl,
};
document.addEventListener('click', (e) => {
  const link = e.target.closest('[data-link]');
  if (link) {
    const url = LINKS[link.dataset.link] && LINKS[link.dataset.link]();
    if (url) call('open_link', { url }).catch(() => {});
  }
  const open = e.target.closest('[data-open]');
  if (open) call('open_folder', { target: open.dataset.open }).catch(() => {});
});

async function redeploy(btn) {
  busy(btn, true);
  try {
    const msg = await call('redeploy');
    toast(msg, 'info');
  } catch (_) { /* toast shown */ } finally {
    busy(btn, false);
  }
}

// ------------------------------------------------------------ 關於

loaders.about = async () => {
  if (!about) about = await call('about_info');
  $('#about-version').textContent = about.version;
  $('#about-userdir').textContent = about.userDir;
  $('#about-sys').textContent = `${about.os} · ${about.arch} · Tauri ${about.tauriVersion}`;
  const list = $('#credits');
  list.replaceChildren(...about.credits.map((c) => el('div', { class: 'credit' },
    el('div', { class: 'credit-main' },
      el('div', { class: 'credit-name' }, c.name),
      el('div', { class: 'credit-role' }, c.role)),
    el('span', { class: 'badge' }, c.license),
    el('button', { class: 'link-btn', onclick: () => call('open_link', { url: c.url }).catch(() => {}) }, '網站 ↗'))));
};

// ------------------------------------------------------------ 檢查更新

let updateBusy = false;

function setUpdateStatus(state, title, desc) {
  $('#upd-icon').dataset.state = state;
  $('#upd-status-title').textContent = title;
  $('#upd-status-desc').textContent = desc;
}

async function checkUpdate() {
  const btn = $('#upd-check');
  busy(btn, true);
  setUpdateStatus('busy', '正在檢查…', '連線到更新伺服器。');
  $('#upd-release').hidden = true;
  try {
    const r = await invoke('check_update');
    $('#upd-current').textContent = r.current;
    const when = `檢查時間 ${r.checkedAt}`;
    $('#nav-update-dot').hidden = r.status !== 'available';
    switch (r.status) {
      case 'available': {
        const rel = r.release;
        setUpdateStatus('accent', `有新版本 ${rel.displayVersion}`, when);
        $('#upd-title').textContent = rel.title;
        const meta = [rel.pubDate, rel.length ? fmtBytes(rel.length) : null,
          rel.sha256 ? 'SHA-256 已提供' : '沒有 SHA-256，無法安裝'].filter(Boolean);
        $('#upd-meta').textContent = meta.join(' · ');
        $('#upd-notes').textContent = rel.notes || '';
        const link = $('#upd-notes-link');
        link.hidden = !rel.notesLink;
        link.onclick = () => call('open_link', { url: rel.notesLink }).catch(() => {});
        $('#upd-install').disabled = !rel.sha256;
        $('#upd-release').hidden = false;
        break;
      }
      case 'up_to_date':
        setUpdateStatus('ok', '已是最新版本', `最新版本 ${r.latest}。${when}`);
        break;
      case 'no_feed':
        setUpdateStatus('idle', '目前沒有可用的更新資訊', `更新資訊尚未發布。${when}`);
        break;
      case 'empty':
        setUpdateStatus('idle', '目前沒有可用的更新', `更新資訊中還沒有任何版本。${when}`);
        break;
      default:
        setUpdateStatus('warn', '沒有適用於這台電腦的版本', when);
    }
  } catch (e) {
    setUpdateStatus('warn', '檢查失敗', String(e));
  } finally {
    busy(btn, false);
  }
}

function showProgress(barId, textId, p, label) {
  const bar = $(barId);
  bar.hidden = false;
  const pct = p.total ? Math.min(100, (p.downloaded / p.total) * 100) : null;
  bar.classList.toggle('indeterminate', pct === null);
  $('.bar', bar).style.width = pct === null ? '' : `${pct.toFixed(1)}%`;
  $(textId).textContent = label;
}

function speedTracker() {
  let last = null;
  let speed = 0;
  return (downloaded) => {
    const now = performance.now();
    if (last && now - last.t > 400) {
      const s = ((downloaded - last.d) * 1000) / (now - last.t);
      speed = speed ? speed * 0.7 + s * 0.3 : s;
      last = { t: now, d: downloaded };
    } else if (!last) {
      last = { t: now, d: downloaded };
    }
    return speed;
  };
}

const updateSpeed = speedTracker();
listen('update-progress', (ev) => {
  const p = ev.payload;
  if (p.phase === 'download') {
    const sp = updateSpeed(p.downloaded);
    const total = p.total ? ` / ${fmtBytes(p.total)}` : '';
    showProgress('#upd-progress', '#upd-progress-text', p,
      `下載中 ${fmtBytes(p.downloaded)}${total}${sp ? ` · ${fmtBytes(sp)}/s` : ''}`);
  } else if (p.phase === 'launch') {
    $('#upd-progress-text').textContent = 'SHA-256 驗證通過，正在啟動安裝程式…';
  }
});

async function installUpdate() {
  const ok = await confirmDialog('下載並安裝更新',
    '會下載安裝程式並驗證 SHA-256，通過後啟動安裝。安裝開始後設定程式會關閉。', '下載並安裝');
  if (!ok) return;
  updateBusy = true;
  const btn = $('#upd-install');
  busy(btn, true);
  $('#upd-cancel').hidden = false;
  $('#upd-check').disabled = true;
  try {
    const msg = await invoke('install_update');
    $('#upd-progress-text').textContent = msg;
    toast(msg);
  } catch (e) {
    $('#upd-progress').hidden = true;
    $('#upd-progress-text').textContent = String(e);
    if (!String(e).startsWith('已取消')) toast(String(e), 'error');
  } finally {
    updateBusy = false;
    busy(btn, false);
    $('#upd-cancel').hidden = true;
    $('#upd-check').disabled = false;
  }
}

$('#upd-check').addEventListener('click', checkUpdate);
$('#upd-install').addEventListener('click', installUpdate);
$('#upd-cancel').addEventListener('click', () => invoke('cancel_update_download'));

loaders.updates = (first) => {
  if (about) $('#upd-current').textContent = about.version;
  if (first && !updateBusy) checkUpdate();
};

// ------------------------------------------------------------ 功能開關

let feat = null;

function readForm() {
  return {
    rawKeys: $('#f-raw').checked,
    prediction: $('#f-pred').checked,
    tabDoubleMs: Number($('#f-tab').value),
    learnEnabled: $('#f-learn').checked,
    englishCompose: $('#f-encompose').checked,
  };
}

function fillForm(s) {
  $('#f-raw').checked = s.rawKeys;
  $('#f-pred').checked = s.prediction;
  $('#f-learn').checked = s.learnEnabled;
  $('#f-encompose').checked = s.englishCompose;
  $('#f-tab').value = s.tabDoubleMs;
  $('#f-tab-out').textContent = `${s.tabDoubleMs} 毫秒`;
}

function same(a, b) {
  return a.rawKeys === b.rawKeys && a.prediction === b.prediction
    && a.tabDoubleMs === b.tabDoubleMs && a.learnEnabled === b.learnEnabled
    && a.englishCompose === b.englishCompose;
}

function updateDirty() {
  const cur = readForm();
  $('#f-tab-out').textContent = `${cur.tabDoubleMs} 毫秒`;
  $('#feat-save').disabled = !feat || same(cur, feat.settings) || !!feat.warning;
}

function renderFeatures(state) {
  feat = state;
  $('#f-tab').min = state.tabMin;
  $('#f-tab').max = state.tabMax;
  fillForm(state.settings);
  $('#feat-path').textContent = state.path;
  $('#feat-exists').textContent = state.exists ? '' : '（尚未建立，目前使用預設值）';
  $('#feat-deployer').textContent = state.deployer || '找不到（輸入法可能尚未安裝）';
  $('#feat-deploy').disabled = !state.deployer;
  $('#feat-saved-deploy').disabled = !state.deployer;
  const w = $('#feat-warning');
  w.hidden = !state.warning && state.userDirExists;
  w.textContent = state.warning
    || `找不到使用者資料夾 ${state.userDir}。輸入法可能尚未安裝或尚未執行過；儲存時會建立這個資料夾。`;
  updateDirty();
}

loaders.features = async () => {
  renderFeatures(await call('get_features'));
};

for (const id of ['#f-raw', '#f-pred', '#f-learn', '#f-encompose', '#f-tab']) {
  $(id).addEventListener('input', () => { $('#feat-saved').hidden = true; updateDirty(); });
}

$('#feat-save').addEventListener('click', async () => {
  const btn = $('#feat-save');
  busy(btn, true);
  try {
    renderFeatures(await call('save_features', { settings: readForm() }));
    $('#feat-saved').hidden = false;
  } catch (_) {
    btn.disabled = false;
  } finally {
    btn.classList.remove('busy');
    updateDirty();
  }
});

$('#feat-defaults').addEventListener('click', () => {
  if (!feat) return;
  fillForm(feat.defaults);
  $('#feat-saved').hidden = true;
  updateDirty();
});

$('#feat-deploy').addEventListener('click', (e) => redeploy(e.currentTarget));
$('#feat-saved-deploy').addEventListener('click', (e) => redeploy(e.currentTarget));

// ------------------------------------------------------------ 學習資料

function renderUserdata(info) {
  // null: no scheduled backup failed; an empty text is still a failure.
  $('#ud-warning').hidden = info.backupFailure == null;
  $('#ud-warning').textContent = info.backupFailure || '自動備份失敗。';
  $('#ud-total').textContent = fmtBytes(info.totalBytes);
  $('#ud-count').textContent = info.userdbs.length;
  $('#ud-backups').textContent = info.backups.length;
  $('#ud-dir').textContent = info.userDirExists ? info.userDir : `${info.userDir}（不存在）`;
  const tbody = $('#ud-table tbody');
  if (!info.userdbs.length) {
    tbody.replaceChildren(el('tr', {}, el('td', { class: 'empty', colspan: 3 }, '還沒有學習資料。')));
  } else {
    tbody.replaceChildren(...info.userdbs.map((d) => el('tr', {},
      el('td', { class: 'mono' }, d.name),
      el('td', { class: 'num' }, fmtBytes(d.bytes)),
      el('td', { class: 'state' }, el('span', { class: `badge ${d.inUse ? 'warn' : 'ok'}` }, d.inUse ? '使用中' : '未使用')))));
  }
  const list = $('#ud-backup-list');
  if (!info.backups.length) {
    list.replaceChildren(el('div', { class: 'empty' }, '還沒有備份。'));
    return;
  }
  list.replaceChildren(...info.backups.map((b) => {
    const tags = [];
    if (b.automatic) tags.push(el('span', { class: 'badge' }, '還原前自動備份'));
    if (b.skipped.length) tags.push(el('span', { class: 'badge warn' }, `略過 ${b.skipped.length} 個檔案`));
    const desc = `${fmtBytes(b.bytes)} · ${b.files} 個檔案 · ${b.userdbs.length ? b.userdbs.join('、') : '沒有學習資料'}`;
    return el('div', { class: 'backup' },
      el('div', { class: 'backup-main' },
        el('div', { class: 'backup-title' }, b.label, tags),
        el('div', { class: 'backup-desc' }, desc)),
      el('button', { class: 'btn small', onclick: () => call('open_folder', { target: `backup:${b.name}` }).catch(() => {}) }, '開啟'),
      el('button', { class: 'btn small', onclick: (e) => restore(b, e.currentTarget) }, '還原'));
  }));
}

async function loadUserdata() {
  renderUserdata(await call('userdata_info'));
}

async function restore(b, btn) {
  const ok = await confirmDialog(`還原 ${b.label} 的備份？`,
    '目前的學習資料和設定檔會被這份備份取代（還原前會自動再備份一次）。\n輸入法正在使用學習資料時無法還原，需要先結束輸入法。',
    '還原', true);
  if (!ok) return;
  busy(btn, true);
  try {
    const r = await call('restore_backup', { name: b.name });
    let msg = `已還原：${r.restored.join('、') || '（沒有檔案）'}。`;
    if (r.notRestored.length) msg += `\n這份備份不完整，沒有還原：${r.notRestored.join('、')}。`;
    msg += '\n請重新部署或重新啟動輸入法。';
    const box = $('#ud-result');
    box.textContent = msg;
    box.className = `notice pre ${r.notRestored.length ? 'warn' : 'ok'}`;
    box.hidden = false;
  } catch (_) { /* toast shown */ } finally {
    busy(btn, false);
    loadUserdata().catch(() => {});
  }
}

$('#ud-backup').addEventListener('click', async () => {
  const btn = $('#ud-backup');
  busy(btn, true);
  try {
    const b = await call('backup_now');
    const box = $('#ud-result');
    let msg = `已備份到 ${b.path}（${b.files} 個檔案，${fmtBytes(b.bytes)}）。`;
    if (b.skipped.length) {
      msg += `\n有 ${b.skipped.length} 個檔案正被輸入法使用，沒有複製：${b.skipped.slice(0, 6).join('、')}${b.skipped.length > 6 ? '…' : ''}`;
    }
    box.textContent = msg;
    box.className = `notice pre ${b.skipped.length ? 'warn' : 'ok'}`;
    box.hidden = false;
  } catch (_) { /* toast shown */ } finally {
    busy(btn, false);
    loadUserdata().catch(() => {});
  }
});
$('#ud-refresh').addEventListener('click', () => loadUserdata().catch(() => {}));

loaders.userdata = () => loadUserdata().catch(() => {});

// ------------------------------------------------------------ 同步

let syncState = null;
let syncRunning = false;
const OS_NAMES = { windows: 'Windows', macos: 'macOS', linux: 'Linux' };

function fmtTime(t) {
  if (!t) return '—';
  const d = new Date(t * 1000);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}/${p(d.getMonth() + 1)}/${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function fmtAgo(t) {
  if (!t) return '從未同步';
  const s = Math.max(0, Date.now() / 1000 - t);
  if (s < 90) return '剛剛';
  if (s < 3600) return `${Math.round(s / 60)} 分鐘前`;
  if (s < 86400 * 2) return `${Math.round(s / 3600)} 小時前`;
  return `${Math.round(s / 86400)} 天前`;
}

function syncDirty() {
  const v = $('#sync-dir').value.trim();
  return !!syncState && v !== (syncState.syncDir || '');
}

function updateSyncButtons() {
  const s = syncState;
  $('#sync-save').disabled = !s || !syncDirty() || !$('#sync-dir').value.trim() || syncRunning;
  $('#sync-now').disabled = !s || !s.syncDir || syncRunning;
}

function renderSync(s) {
  syncState = s;
  const input = $('#sync-dir');
  if (!input.dataset.edited) input.value = s.syncDir || '';

  const icon = $('#sync-icon');
  let title;
  let desc;
  if (!s.syncDir) {
    icon.dataset.state = 'idle';
    title = '尚未設定同步';
    desc = '在下面選一個 Google 雲端硬碟裡的資料夾，每台電腦都選同一個，再按「立即同步」。';
  } else if (!s.syncDirExists) {
    icon.dataset.state = 'warn';
    title = '找不到同步資料夾';
    desc = `${s.syncDir} 不存在。Google 雲端硬碟是否已啟動並登入？`;
  } else {
    icon.dataset.state = 'ok';
    title = '已開啟同步';
    desc = s.lastSync ? `上次設定與詞庫同步 ${fmtTime(s.lastSync)}（${fmtAgo(s.lastSync)}）。` : '這台電腦還沒有同步過，按「立即同步」開始。';
    if (s.learning) desc += s.learning;
    if (s.devices.length && s.devices.every((d) => d.isSelf)) desc += ' 目前只有這台電腦。請在另一台電腦選同一個資料夾並按「立即同步」。';
  }
  $('#sync-status-title').textContent = title;
  $('#sync-status-desc').textContent = desc;

  const det = $('#sync-detected');
  det.hidden = !s.suggestedDir || s.suggestedDir === s.syncDir;
  $('#sync-drive').textContent = s.detectedDrive || '';
  $('#sync-suggested').textContent = s.suggestedDir || '';

  const auto = $('#sync-auto');
  auto.checked = s.autoSync.enabled;
  auto.disabled = !s.autoSync.available || (!s.syncDir && !s.autoSync.enabled);
  $('#sync-auto-desc').textContent = s.autoSync.available
    ? `${s.autoSync.detail}。${s.autoSync.dryRun ? '（測試模式：只寫出設定檔，不會真的建立）' : ''}`
    : s.autoSync.detail;

  const tbody = $('#sync-devices tbody');
  if (!s.devices.length) {
    tbody.replaceChildren(el('tr', {}, el('td', { class: 'empty', colspan: 4 },
      s.syncDir ? '同步資料夾裡還沒有裝置。按「立即同步」後，這台電腦會出現在這裡。' : '設定同步資料夾後，同步過的電腦會列在這裡。')));
  } else {
    tbody.replaceChildren(...s.devices.map((d) => el('tr', {},
      el('td', {},
        el('div', { class: 'device-name' }, d.host || d.id, d.isSelf ? el('span', { class: 'badge accent' }, '這台') : null),
        el('div', { class: 'device-id mono' }, d.id)),
      el('td', {}, OS_NAMES[d.os] || d.os || '—'),
      el('td', {}, d.version || '—'),
      el('td', { class: 'when', title: fmtTime(d.time) }, d.time ? fmtAgo(d.time) : '從未同步'))));
  }

  $('#sync-stop').hidden = !s.syncDir;
  $('#sync-open').disabled = !s.syncDirExists;
  $('#sync-id').textContent = s.installationId || '（第一次同步時建立）';
  $('#sync-inst').textContent = s.installationFile;
  $('#sync-log').textContent = s.logPath;

  const warn = [];
  if (!s.userDirExists) warn.push(`找不到使用者資料夾 ${s.userDir}。請先安裝並啟用一次島輝輸入法。`);
  if (s.warning) warn.push(s.warning);
  if (s.skipDeployer) warn.push('測試模式（DAOHUI_SKIP_DEPLOYER）：同步時不執行 Rime 同步，也不重新部署。');
  const w = $('#sync-warning');
  w.hidden = !warn.length;
  w.textContent = warn.join('\n');
  updateSyncButtons();
}

async function loadSync() {
  renderSync(await call('sync_info'));
}

$('#sync-dir').addEventListener('input', () => {
  $('#sync-dir').dataset.edited = syncDirty() ? '1' : '';
  updateSyncButtons();
});

function setSyncInput(path) {
  $('#sync-dir').value = path;
  $('#sync-dir').dataset.edited = syncDirty() ? '1' : '';
  updateSyncButtons();
}

$('#sync-pick').addEventListener('click', async () => {
  const btn = $('#sync-pick');
  busy(btn, true);
  try {
    const start = $('#sync-dir').value.trim() || (syncState && syncState.detectedDrive) || null;
    const p = await call('pick_sync_dir', { start });
    if (p) setSyncInput(p);
  } catch (_) { /* toast shown */ } finally {
    busy(btn, false);
  }
});

$('#sync-use-detected').addEventListener('click', () => {
  if (syncState && syncState.suggestedDir) setSyncInput(syncState.suggestedDir);
});

$('#sync-save').addEventListener('click', async () => {
  const path = $('#sync-dir').value.trim();
  if (!path) return;
  const first = !syncState.syncDir;
  const ok = await confirmDialog(first ? '開啟同步？' : '更換同步資料夾？',
    `同步資料夾：${path}\n\n你打過的字詞與選字、個人詞、電子郵件地址和快捷文字會以純文字存進這個資料夾（你的 Google 雲端硬碟）。每台電腦都要選同一個資料夾。`,
    first ? '開啟同步' : '更換');
  if (!ok) return;
  const btn = $('#sync-save');
  busy(btn, true);
  try {
    const s = await call('set_sync_dir', { path });
    $('#sync-dir').dataset.edited = '';
    renderSync(s);
    toast('已設定同步資料夾。按「立即同步」開始同步。');
  } catch (_) { /* toast shown */ } finally {
    btn.classList.remove('busy');
    updateSyncButtons();
  }
});

$('#sync-stop').addEventListener('click', async () => {
  const ok = await confirmDialog('停止同步？',
    '這台電腦不再同步，自動同步也會關閉。已經同步到這台的內容會留著，同步資料夾裡的檔案也不會刪除。', '停止同步', true);
  if (!ok) return;
  try {
    $('#sync-dir').dataset.edited = '';
    renderSync(await call('set_sync_dir', { path: null }));
    $('#sync-result').hidden = true;
  } catch (_) { /* toast shown */ }
});

$('#sync-auto').addEventListener('change', async (e) => {
  const box = e.currentTarget;
  const enabled = box.checked;
  box.disabled = true;
  try {
    renderSync(await call('set_auto_sync', { enabled }));
    toast(enabled ? '已開啟自動同步。' : '已關閉自動同步。');
  } catch (_) {
    box.checked = !enabled;
    box.disabled = false;
  }
});

$('#sync-now').addEventListener('click', async () => {
  const btn = $('#sync-now');
  syncRunning = true;
  busy(btn, true);
  updateSyncButtons();
  const box = $('#sync-result');
  try {
    const r = await invoke('sync_now');
    const lines = [`設定與詞庫同步完成（${fmtTime(r.time)}）。`];
    if (r.learning) lines.push(r.learning);
    lines.push(r.devices.length
      ? `其他裝置：${r.devices.join('、')}。`
      : '還沒有其他裝置：在另一台電腦設定同一個資料夾，再同步一次。');
    lines.push(r.changed.length ? `這台電腦已更新：${r.changed.join('、')}。` : '這台電腦沒有需要更新的內容。');
    if (r.redeployed) lines.push('已重新部署，輸入法會套用新的內容。');
    if (r.warnings.length) lines.push('', ...r.warnings.map((w) => `⚠ ${w}`));
    box.textContent = lines.join('\n');
    box.className = `notice pre ${r.warnings.length ? 'warn' : 'ok'}`;
    box.hidden = false;
  } catch (e) {
    box.textContent = `同步失敗：${e}`;
    box.className = 'notice pre error';
    box.hidden = false;
  } finally {
    syncRunning = false;
    btn.classList.remove('busy');
    updateSyncButtons();
    loadSync().catch(() => {});
  }
});

loaders.sync = () => loadSync().catch(() => {});

// ------------------------------------------------------------ 模型

let modelState = null;
const modelSpeed = speedTracker();

function renderModel(s) {
  modelState = s;
  $('#m-size').textContent = `（約 ${fmtBytes(s.sizeHint)}）`;
  $('#m-name').textContent = s.fileName;
  $('#m-path').textContent = s.path;
  const badge = $('#m-badge');
  const icon = $('#m-icon');
  const dl = $('#m-download');
  if (s.exists) {
    badge.className = 'badge ok';
    badge.textContent = '已安裝';
    icon.dataset.state = 'ok';
    $('#m-desc').textContent = `${fmtBytes(s.bytes)} · 授權 ${s.license}`;
    dl.textContent = '重新下載';
  } else {
    badge.className = 'badge warn';
    badge.textContent = '未安裝';
    icon.dataset.state = 'warn';
    $('#m-desc').textContent = s.partialBytes
      ? `已下載 ${fmtBytes(s.partialBytes)}，可以繼續。`
      : '尚未下載。沒有模型時仍可打字，但整句選字較不準。';
    dl.textContent = s.partialBytes ? '繼續下載' : '下載';
  }
  dl.disabled = !s.configured || s.downloading;
  $('#m-verify').disabled = !s.exists;
  $('#m-hint').textContent = s.configured
    ? '下載可以暫停，之後從中斷處繼續；完成後會驗證 SHA-256，並自動重新部署讓輸入法載入。'
    : '模型的下載網址尚未設定（開發中版本）。';
}

listen('model-progress', (ev) => {
  const p = ev.payload;
  if (p.phase === 'download') {
    const sp = modelSpeed(p.downloaded);
    const total = p.total ? ` / ${fmtBytes(p.total)}` : '';
    let eta = '';
    if (sp > 0 && p.total) {
      const sec = Math.round((p.total - p.downloaded) / sp);
      eta = sec > 90 ? ` · 約 ${Math.round(sec / 60)} 分鐘` : ` · 約 ${sec} 秒`;
    }
    showProgress('#m-progress', '#m-progress-text', p,
      `${fmtBytes(p.downloaded)}${total}${sp ? ` · ${fmtBytes(sp)}/s` : ''}${eta}`);
  } else if (p.phase === 'verify') {
    showProgress('#m-progress', '#m-progress-text', { downloaded: 0, total: null }, '正在計算 SHA-256…');
  } else if (p.phase === 'done') {
    $('#m-progress').hidden = true;
  }
});

/** Downloads the model, then redeploys so the input method loads it.
 *  True when the model is in place. */
async function downloadModel() {
  const btn = $('#m-download');
  busy(btn, true);
  $('#m-cancel').hidden = false;
  $('#m-verify').disabled = true;
  let ok = false;
  try {
    renderModel(await invoke('download_model'));
    ok = true;
  } catch (e) {
    $('#m-progress-text').textContent = String(e);
    if (!String(e).startsWith('已取消')) toast(String(e), 'error');
    renderModel(await invoke('model_status'));
  } finally {
    btn.classList.remove('busy');
    $('#m-cancel').hidden = true;
    $('#m-progress').hidden = true;
  }
  if (ok) {
    $('#m-progress-text').textContent = '下載完成，SHA-256 驗證通過。正在重新部署…';
    try {
      await invoke('redeploy');
      $('#m-progress-text').textContent = '下載完成，輸入法已經載入語言模型。';
    } catch (e) {
      $('#m-progress-text').textContent = `下載完成，但重新部署沒有成功：${e}\n請按「重新部署」再試一次。`;
    }
  }
  return ok;
}

$('#m-download').addEventListener('click', () => downloadModel());

/** After a first install (the installer starts the app with --first-run):
 *  say that DaoHui is ready and fetch the model without a click. */
async function firstRun() {
  const welcome = $('#m-welcome');
  welcome.textContent = '島輝已經裝好了，現在就可以打字。';
  welcome.hidden = false;
  const s = await call('model_status');
  renderModel(s);
  if (s.exists) {
    welcome.textContent = '島輝已經裝好了，可以開始打字。語言模型也已經在了，可以關掉這個視窗。';
    return;
  }
  if (!s.configured || s.downloading) return;
  welcome.textContent = '島輝已經裝好了，現在就可以打字。\n'
    + `正在下載語言模型${$('#m-size').textContent}，完成後整句選字會更準確。下載時可以照常打字；`
    + '關掉這個視窗會暫停下載，之後從開始選單打開「島輝設定」，在這一頁按「繼續下載」。';
  if (await downloadModel()) {
    welcome.textContent = '全部完成：島輝已經用上語言模型了，可以關掉這個視窗。';
  } else {
    welcome.className = 'notice warn pre';
    welcome.textContent = '島輝已經可以打字，但語言模型這次沒有下載完（原因在下面）。\n'
      + '網路順的時候按「繼續下載」，會從中斷的地方接著下載。';
  }
}

$('#m-cancel').addEventListener('click', () => invoke('cancel_model_download'));

$('#m-verify').addEventListener('click', async () => {
  const btn = $('#m-verify');
  busy(btn, true);
  try {
    const r = await call('verify_model');
    if (r.matches === true) toast('模型檔案完整（SHA-256 相符）。');
    else if (r.matches === false) toast(`SHA-256 不符，建議重新下載。\n${r.sha256}`, 'error');
    else toast(`SHA-256：${r.sha256}\n（沒有可比對的雜湊值）`);
  } catch (_) { /* toast shown */ } finally {
    busy(btn, false);
    $('#m-progress').hidden = true;
  }
});

$('#m-deploy').addEventListener('click', (e) => redeploy(e.currentTarget));

// ------------------------------------------------------------ AI 修正 (Ctrl+R)

const aiSpeed = speedTracker();

function renderAi(s) {
  $('#ai-path').textContent = s.dir || '—';
  const badge = $('#ai-badge');
  const icon = $('#ai-icon');
  const dl = $('#ai-download');
  if (s.serverReady && s.modelReady) {
    badge.className = 'badge ok';
    badge.textContent = '已安裝';
    icon.dataset.state = 'ok';
    $('#ai-desc').textContent = '已就緒：打字時按 Ctrl+R。';
    dl.hidden = true;
  } else {
    badge.className = 'badge warn';
    badge.textContent = '未安裝';
    icon.dataset.state = 'warn';
    $('#ai-desc').textContent = s.partialBytes
      ? `已下載一部分，還要約 ${fmtBytes(s.sizeHint)}，可以繼續。`
      : `需要下載 llama.cpp 與 Qwen3.5-4B 模型（約 ${fmtBytes(s.sizeHint)}）。`;
    dl.hidden = false;
    dl.textContent = s.partialBytes ? '繼續下載' : '下載';
  }
  dl.disabled = !s.configured || s.downloading;
}

listen('ai-progress', (ev) => {
  const p = ev.payload;
  if (p.phase === 'download') {
    const sp = aiSpeed(p.downloaded);
    const total = p.total ? ` / ${fmtBytes(p.total)}` : '';
    let eta = '';
    if (sp > 0 && p.total) {
      const sec = Math.round((p.total - p.downloaded) / sp);
      eta = sec > 90 ? ` · 約 ${Math.round(sec / 60)} 分鐘` : ` · 約 ${sec} 秒`;
    }
    showProgress('#ai-progress', '#ai-progress-text', p,
      `${fmtBytes(p.downloaded)}${total}${sp ? ` · ${fmtBytes(sp)}/s` : ''}${eta}`);
  } else if (p.phase === 'unpack') {
    showProgress('#ai-progress', '#ai-progress-text', { downloaded: 0, total: null }, '正在解壓縮 llama.cpp…');
  } else if (p.phase === 'done') {
    $('#ai-progress').hidden = true;
  }
});

$('#ai-download').addEventListener('click', async () => {
  const btn = $('#ai-download');
  busy(btn, true);
  $('#ai-cancel').hidden = false;
  try {
    renderAi(await invoke('download_ai'));
    $('#ai-progress-text').textContent = '下載完成，SHA-256 驗證通過。打字時按 Ctrl+R 就能用。';
  } catch (e) {
    $('#ai-progress-text').textContent = String(e);
    if (!String(e).startsWith('已取消')) toast(String(e), 'error');
    renderAi(await invoke('ai_status'));
  } finally {
    btn.classList.remove('busy');
    $('#ai-cancel').hidden = true;
    $('#ai-progress').hidden = true;
  }
});

$('#ai-cancel').addEventListener('click', () => invoke('cancel_ai_download'));

loaders.model = async () => {
  renderModel(await call('model_status'));
  renderAi(await call('ai_status'));
};

// ------------------------------------------------------------ start

(async () => {
  try {
    about = await invoke('about_info');
    $('#foot-version').textContent = `版本 ${about.version}`;
  } catch (_) { /* shown on the about page */ }
  let launch = { firstRun: false };
  try { launch = await invoke('launch_options'); } catch (_) { /* keep the default */ }
  if (launch && launch.firstRun) {
    show('model');
    firstRun().catch(() => {});
    return;
  }
  let start = location.hash.slice(1);
  if (!start) {
    try { start = localStorage.getItem('daohui.page') || 'about'; } catch (_) { start = 'about'; }
  }
  show(start);
})();

// ------------------------------------------------------------ browser preview mock

function mockListen() { return Promise.resolve(() => {}); }

function mockInvoke(cmd, args) {
  const settings = { rawKeys: true, prediction: true, tabDoubleMs: 400, learnEnabled: true, englishCompose: false };
  const data = {
    // index.html#first-run previews what the installer opens
    launch_options: { firstRun: location.hash === '#first-run' },
    about_info: {
      name: '島輝', nameEn: 'DaoHui', version: '0.1.0', license: 'GPL-3.0-or-later',
      licenseUrl: 'https://www.gnu.org/licenses/gpl-3.0.html',
      repoUrl: 'https://github.com/TimLin-1231/rime-asus-zhuyin',
      credits: [
        { name: 'RIME 中州韻輸入法引擎（librime）', role: '輸入法引擎', license: 'BSD-3-Clause', url: 'https://github.com/rime/librime' },
        { name: '小狼毫 Weasel', role: 'Windows 版的基礎', license: 'GPL-3.0', url: 'https://github.com/rime/weasel' },
        { name: '萬象語言模型 wanxiang（RIME-LMDG，amzxyz）', role: '整句選字的語言模型', license: 'CC-BY-4.0', url: 'https://github.com/amzxyz/RIME-LMDG' },
      ],
      os: 'windows', arch: 'x86_64', tauriVersion: '2.x', userDir: 'C:\\Users\\you\\AppData\\Roaming\\DaoHui',
    },
    check_update: {
      current: '0.1.0', status: 'available', latest: '0.2.0', feedUrl: '', checkedAt: '2026/10/25 16:30',
      release: {
        version: '0.2.0', displayVersion: '0.2.0', title: '島輝 0.2.0', pubDate: 'Sat, 31 Oct 2026',
        notes: '新功能\n\n• 模型下載與續傳\n• 更快的部署', notesLink: 'https://example.com', url: '', length: 9876543,
        sha256: 'a'.repeat(64), installerArgs: null, fileName: 'DaoHui-0.2.0-setup.exe',
      },
    },
    get_features: {
      settings, defaults: { rawKeys: true, prediction: true, tabDoubleMs: 400, learnEnabled: true, englishCompose: false },
      path: 'C:\\Users\\you\\AppData\\Roaming\\DaoHui\\asus_zhuyin.custom.yaml', exists: true,
      userDir: 'C:\\Users\\you\\AppData\\Roaming\\DaoHui', userDirExists: true, tabMin: 150, tabMax: 1500,
      warning: null, deployer: 'C:\\Program Files\\DaoHui\\DaoHuiDeployer.exe',
    },
    userdata_info: {
      userDir: 'C:\\Users\\you\\AppData\\Roaming\\DaoHui', userDirExists: true, totalBytes: 3456789,
      userdbs: [
        { name: 'asus_learn.userdb', bytes: 456789, inUse: true },
        { name: 'terra_pinyin.userdb', bytes: 3000000, inUse: true },
      ],
      backupFailure: location.search.includes('backup-failed')
        ? '島輝學習資料備份失敗\n\n時間：2026-12-23 00:30:05\n原因：\n  - terra_pinyin.userdb: held open by WeaselServer.exe' : null,
      backupRoot: '', backups: [
        { name: '20261025-163000', label: '2026/10/25 16:30:00', path: '', bytes: 3456000, files: 14, userdbs: ['asus_learn.userdb', 'terra_pinyin.userdb'], skipped: ['terra_pinyin.userdb/000012.log'], automatic: false },
        { name: '20261020-090000-before-restore', label: '2026/10/20 09:00:00', path: '', bytes: 3100000, files: 12, userdbs: ['terra_pinyin.userdb'], skipped: [], automatic: true },
      ],
    },
    model_status: {
      fileName: 'wanxiang-lts-zh-hant.gram', path: 'C:\\Users\\you\\AppData\\Roaming\\DaoHui\\wanxiang-lts-zh-hant.gram',
      exists: false, bytes: 0, partialBytes: 0, sizeHint: 410679340, configured: false, url: null, sha256: null,
      downloading: false, license: 'CC-BY-4.0', sourceUrl: 'https://github.com/amzxyz/RIME-LMDG',
    },
    ai_status: {
      configured: true, dir: 'C:\\Users\\you\\AppData\\Local\\DaoHui\\ai', serverReady: false, modelReady: false,
      partialBytes: 0, sizeHint: 2773022007, downloading: false,
    },
  };
  const now = Math.floor(Date.now() / 1000);
  const syncInfo = {
    userDir: 'C:\\Users\\you\\AppData\\Roaming\\DaoHui', userDirExists: true,
    installationFile: 'C:\\Users\\you\\AppData\\Roaming\\DaoHui\\installation.yaml',
    syncDir: 'D:\\GoogleDrive\\DaoHui-sync', syncDirExists: true,
    installationId: '2489a486-0e52-406d-93e2-548612575a43',
    detectedDrive: 'D:\\GoogleDrive', suggestedDir: 'D:\\GoogleDrive\\DaoHui-sync',
    devices: [
      { id: '2489a486-0e52-406d-93e2-548612575a43', os: 'windows', host: 'LAPTOP-PC', time: now - 3600, version: '0.17.4.7', isSelf: true },
      { id: 'mac-macbook-air', os: 'macos', host: 'MacBook-Air', time: now - 86400 * 2, version: '1.1.2.14', isSelf: false },
    ],
    autoSync: { enabled: true, available: true, detail: '工作排程器「DaoHuiSync」：登入時與每天一次，電腦閒置時執行', dryRun: false },
    lastSync: now - 3600, logPath: 'C:\\Users\\you\\AppData\\Roaming\\DaoHui\\log\\sync.log', skipDeployer: false, warning: null,
  };
  if (cmd === 'sync_info') return Promise.resolve(syncInfo);
  if (cmd === 'set_sync_dir') return Promise.resolve({ ...syncInfo, syncDir: args.path, devices: args.path ? syncInfo.devices : [] });
  if (cmd === 'set_auto_sync') return Promise.resolve({ ...syncInfo, autoSync: { ...syncInfo.autoSync, enabled: args.enabled } });
  if (cmd === 'pick_sync_dir') return Promise.resolve('D:\\GoogleDrive\\DaoHui-sync');
  if (cmd === 'sync_now') {
    return Promise.resolve({
      time: now, syncDir: syncInfo.syncDir, installationId: syncInfo.installationId, devices: ['mac-macbook-air'],
      changed: ['terra_pinyin.synced.dict.yaml（新增 12 個詞）', 'shortcuts.txt（合併後 4 個縮寫）'],
      exported: ['personal.txt', 'device.txt'], redeployed: true, warnings: [], log: [],
    });
  }
  if (cmd === 'save_features') return Promise.resolve({ ...data.get_features, settings: args.settings });
  if (cmd in data) return Promise.resolve(data[cmd]);
  return Promise.reject(new Error(`預覽模式不支援 ${cmd}`));
}
