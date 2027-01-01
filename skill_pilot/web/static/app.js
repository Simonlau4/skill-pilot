/* Skill Pilot 看板。
   分段：通用工具 → 页头与导航 → 技能页 → 技能详情 → 安装技能 → 接入新 agent →
        检查更新（结果显示在技能页和详情里） → 清理页 → 操作记录页 → 诊断与备份页 → 设置页 → 团队分享 → 启动。
   页面不写死任何具体 agent：名字、顺序、生效方式都来自接口。 */

/* ==================== 通用工具：请求、转义、提示、确认框、按钮忙碌态 ==================== */

const token = new URLSearchParams(location.search).get('token');
const headers = {'X-Skill-Pilot-Token': token};

const $ = id => document.getElementById(id);
const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const clone = value => JSON.parse(JSON.stringify(value));
const zhCollator = new Intl.Collator('zh-CN');
const compareZh = (a, b) => zhCollator.compare(a, b);

function debounceInput(input, fn, ms = 100) {
  let timer = null;
  const run = () => { clearTimeout(timer); timer = null; fn(); };
  input.addEventListener('input', () => {
    clearTimeout(timer);
    if (!input.value) { timer = null; fn(); return; }
    timer = setTimeout(run, ms);
  });
  input.addEventListener('keydown', event => {
    if (event.key === 'Escape' && timer) run();
  });
}

function downloadTextFile(filename, content, type = 'application/json') {
  const url = URL.createObjectURL(new Blob([content], {type}));
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/* ---------- 动效 ----------
   动效只用来说明发生了什么：出现、离开、换内容、移动、变大小、数字变了，各用一种节奏。
   时长和曲线只在 app.css 的 :root 里定（--motion-*、--ease*），这里按名字取。
   能用样式做的都在 app.css 的「动效」一节；这里只管样式做不到的：移动、变大小和换数字。
   都从屏幕上此刻的样子接着走，随时可以打断；系统要求减少动态效果时直接到位。 */
const motionTokens = new Map();
function motionToken(name) {
  if (!motionTokens.has(name)) motionTokens.set(name, getComputedStyle(document.documentElement).getPropertyValue(name).trim());
  return motionTokens.get(name);
}
const motionMs = name => parseFloat(motionToken(`--motion-${name}`)) || 0;

function play(element, frames, {time = 'base', ease = '--ease', ...options} = {}) {
  if (!element?.animate || prefersReducedMotion()) return null;
  return element.animate(frames, {duration: motionMs(time), easing: motionToken(ease), ...options});
}

const itemMoves = new WeakMap();
const MOVE_MARGIN = 200;   // 眼前上下各多算一点，滚动时不会看到半截动作

/* 一组东西有增有减：留下的从原来的位置滑到新位置，新来的淡入。
   只管眼前看得见的，几百行的列表也不多花时间；离得太远的不飞过来，直接淡入。 */
function rearrange(container, keyOf, change) {
  if (prefersReducedMotion() || !container.offsetHeight) return change();
  const limit = innerHeight + MOVE_MARGIN;
  const before = new Map();
  // 从上往下排的，过了窗口底边就不用再量；从下往上排的（底部提示）得逐个看。
  const [first, last] = [container.firstElementChild, container.lastElementChild];
  const upward = first !== last && first.getBoundingClientRect().top > last.getBoundingClientRect().top;
  for (const item of container.children) {
    const top = item.getBoundingClientRect().top;
    if (top > limit) { if (upward) continue; break; }
    before.set(keyOf(item), top);
  }
  const result = change();
  if (!before.size) return result;
  for (const item of container.children) itemMoves.get(item)?.cancel();
  const moves = [];
  for (const item of container.children) {
    const box = item.getBoundingClientRect();
    if (box.top > limit) { if (upward) continue; break; }
    if (box.bottom < -MOVE_MARGIN) continue;
    const from = before.get(keyOf(item));
    const distance = from === undefined ? 0 : from - box.top;
    if (from !== undefined && Math.abs(distance) < 1) continue;
    moves.push([item, distance && Math.abs(distance) < innerHeight ? distance : 0]);
  }
  // 位置全部量完再开始动，免得一边量一边重排。
  for (const [item, distance] of moves) {
    itemMoves.set(item, distance
      ? play(item, [{transform: `translateY(${distance / (container.currentCSSZoom || 1)}px)`}, {transform: 'none'}], {time: 'move'})
      : play(item, [{opacity: 0}, {opacity: 1}]));
  }
  return result;
}

/* 拿走一样东西：它在原地淡出，旁边的同时补上来。 */
function takeAway(item) {
  const box = item.parentElement;
  if (!box?.getBoundingClientRect || !item.isConnected || prefersReducedMotion()) { item.remove(); return; }
  const bounds = box.getBoundingClientRect();
  const rect = item.getBoundingClientRect();
  const zoom = item.currentCSSZoom || 1;
  item.inert = true;
  rearrange(box, node => node, () => {
    Object.assign(item.style, {position: 'absolute', margin: 0, width: `${rect.width / zoom}px`, height: `${rect.height / zoom}px`,
      left: `${(rect.left - bounds.left) / zoom}px`, top: `${(rect.top - bounds.top) / zoom}px`});
  });
  itemMoves.get(item)?.cancel();
  // 贴着窗口底边的一组，少了一条整组会往下缩：按眼前的位置校回来，它才是在原地淡出。
  const now = item.getBoundingClientRect();
  item.style.left = `${parseFloat(item.style.left) + (rect.left - now.left) / zoom}px`;
  item.style.top = `${parseFloat(item.style.top) + (rect.top - now.top) / zoom}px`;
  const leaving = play(item, [{opacity: 1, transform: 'none'}, {opacity: 0, transform: 'scale(0.97)'}],
    {time: 'quick', ease: '--ease-exit', fill: 'forwards'});
  if (!leaving) { item.remove(); return; }
  leaving.onfinish = leaving.oncancel = () => item.remove();
}

/* 里面的内容变多变少、按钮换了字：外框从原来的大小过渡过去，旁边的东西跟着挪，不会跳一下。 */
const sizeMoves = new WeakMap();
function resize(element, side, change) {
  const measure = side === 'width' ? 'offsetWidth' : 'offsetHeight';
  const from = element?.[measure];
  const result = change();
  if (!from) return result;
  sizeMoves.get(element)?.cancel();
  const to = element[measure];
  if (to && Math.abs(from - to) > 1) {
    sizeMoves.set(element, play(element, [{[side]: `${from}px`, overflow: 'clip'}, {[side]: `${to}px`, overflow: 'clip'}],
      {time: side === 'width' ? 'quick' : 'base'}));
  }
  return result;
}

/* 换了一批内容（换页签、换筛选、换对象）：新的一批轻轻浮上来。同一批内容重画时不动。 */
const shownContent = new WeakMap();
const contentMoves = new WeakMap();
function swapContent(container, scope) {
  const last = shownContent.get(container);
  if (last === scope) return;
  shownContent.set(container, scope);
  if (last === undefined) return;
  container.closest?.('.skills-results, .table-wrap, .tools-list')?.scrollTo?.(0, 0);   // 列表在自己的框里滚，换了一批就从头看
  // 上一次还没播完就又换：从眼前的深浅和位置接着走，不退回去重来。没在播就不用量，量一次整页要重算样式。
  const moving = contentMoves.get(container);
  let from = {opacity: 0.4, transform: 'translateY(6px)'};
  if (moving?.playState === 'running') {
    const {opacity, transform} = getComputedStyle(container);
    from = {opacity, transform};
  }
  moving?.cancel();
  contentMoves.set(container, play(container, [from, {opacity: 1, transform: 'none'}]));
}

/* 数字变了：变大从下面顶上来，变小从上面落下来。 */
function rollNumber(element, before) {
  const read = text => Number(String(text).replace(/[^\d.-]/g, ''));
  const [from, to] = [read(before), read(element.textContent)];
  if (from === to || Number.isNaN(from + to)) return;
  play(element, [{opacity: 0.2, transform: `translateY(${to > from ? 45 : -45}%)`}, {opacity: 1, transform: 'none'}], {time: 'quick'});
}

/* 用新内容更新原来的节点：样子没变的不碰，条的长短、数字和颜色才能从原来的值过渡过去。 */
function updateNode(node, next) {
  if (node.nodeType !== next.nodeType || node.nodeName !== next.nodeName) { node.replaceWith(next); return; }
  if (node.nodeType !== 1) { if (node.nodeValue !== next.nodeValue) node.nodeValue = next.nodeValue; return; }
  if (node.isEqualNode(next)) return;
  for (const {name} of [...node.attributes]) if (!next.hasAttribute(name)) node.removeAttribute(name);
  for (const {name, value} of next.attributes) if (node.getAttribute(name) !== value) node.setAttribute(name, value);
  const rolls = node.classList.contains('n') && !node.children.length ? node.textContent : null;
  const wanted = [...next.childNodes];
  const current = [...node.childNodes];
  wanted.forEach((child, index) => { if (current[index]) updateNode(current[index], child); else node.append(child); });
  for (const extra of current.slice(wanted.length)) extra.remove();
  if (rolls !== null) rollNumber(node, rolls);
}

/* 更新同一组按钮时保留节点，让按压、选中底色和焦点连续过渡。 */
function renderButtons(container, markup, key) {
  const template = document.createElement('template');
  template.innerHTML = markup;
  const existing = new Map([...container.children].filter(button => !button.classList.contains('selection-plate')).map(button => [button.getAttribute(key), button]));
  for (const [index, next] of [...template.content.children].entries()) {
    const value = next.getAttribute(key);
    const button = existing.get(value) || next;
    if (button !== next) updateNode(button, next);
    existing.delete(value);
    if (container.children[index] !== button) container.insertBefore(button, container.children[index] || null);
  }
  for (const button of existing.values()) button.remove();
  if (container.matches('.segmented, #agent-rail, #project-rail, #plugin-agents, .filter-group-list, .filter-tag-list')) glideSoon(container);
}

/* 一次重画里常有几组按钮一起变：全部画完再量位置，整页只排一次版。 */
const glidesWaiting = new Set();
function glideSoon(container) {
  if (!glidesWaiting.size) queueMicrotask(() => {
    const ready = [...glidesWaiting];
    glidesWaiting.clear();
    for (const item of ready) if (item.isConnected) glideSelection(item);
  });
  glidesWaiting.add(container);
}

const selectionMotions = new WeakMap();

/* 同一块选中底色在按钮之间移动。连点时从屏幕上正在经过的位置接着走。 */
function glideSelection(container, from = null) {
  let motion = selectionMotions.get(container);
  if (!motion) {
    const plate = document.createElement('span');
    plate.className = 'selection-plate';
    plate.setAttribute('aria-hidden', 'true');
    container.append(plate);
    container.classList.add('selection-track');
    motion = {plate, animation: null, target: from};
    if (from) Object.assign(plate.style, {width: `${from.w}px`, height: `${from.h}px`, transform: `translate(${from.x}px, ${from.y}px)`});
    selectionMotions.set(container, motion);
    const observer = new ResizeObserver(() => {
      if (!container.isConnected) { observer.disconnect(); return; }
      glideSelection(container);
    });
    observer.observe(container);
  }
  const selected = container.querySelector('button[aria-current="page"], button[aria-current="true"], button[aria-pressed="true"], button[aria-selected="true"]');
  const {plate} = motion;
  if (!selected || !selected.offsetWidth || !container.offsetWidth) {
    motion.animation?.cancel();
    motion.target = null;
    plate.hidden = true;
    return;
  }
  const target = {x: selected.offsetLeft, y: selected.offsetTop, w: selected.offsetWidth, h: selected.offsetHeight};
  if (motion.target && Object.keys(target).every(key => target[key] === motion.target[key])) return;
  const before = motion.target && !plate.hidden ? plate.getBoundingClientRect() : null;
  const bounds = container.getBoundingClientRect();
  motion.animation?.cancel();
  plate.hidden = false;
  plate.style.width = `${target.w}px`;
  plate.style.height = `${target.h}px`;
  const finish = `translate(${target.x}px, ${target.y}px)`;
  plate.style.transform = finish;
  motion.target = target;
  if (before) {
    const zoom = plate.currentCSSZoom || 1;   // 大屏整体放大时，量出来的是放大后的尺寸
    const x = (before.left - bounds.left) / zoom - container.clientLeft + container.scrollLeft;
    const y = (before.top - bounds.top) / zoom - container.clientTop + container.scrollTop;
    motion.animation = play(plate, [
      {transform: `translate(${x}px, ${y}px) scale(${before.width / zoom / target.w}, ${before.height / zoom / target.h})`},
      {transform: finish},
    ], {time: 'move', ease: '--ease-spring'});
  }
}

/* 整块重画的地方，按钮和底板都是新的：记住同一组上次停在哪，从那里接着滑。 */
const segmentPlaces = new Map();
function glideSegments(root) {
  for (const box of root.querySelectorAll('.segmented')) {
    const label = box.getAttribute('aria-label');
    glideSelection(box, segmentPlaces.get(label));
    const {target} = selectionMotions.get(box);
    if (target) segmentPlaces.set(label, target);
  }
}

/* 图标加几个字：图标来自 index.html 顶部的 <symbol>，只用来配文字，读屏不读。 */
const icon = (name, extra = '') => `<svg class="ico${extra ? ' ' + extra : ''}" aria-hidden="true" focusable="false"><use href="#sp-${name}"/></svg>`;

/* 说明图标：长一点的解释放在这里，鼠标移上去或键盘 Tab 到它才显示；名字里带上全文，读屏也能读到。 */
const hint = text => `<button type="button" class="hint" data-hint="${escape(text)}" aria-label="${escape('说明：' + text)}">${icon('info')}</button>`;

/* 空状态：一个大图标加一句话，后面可以跟一个说明图标或一个按钮。 */
const emptyInner = (name, text, extra = '') => `${icon(name, 'ico-lg')}<span>${escape(text)}</span>${extra}`;

async function api(path, body, extra) {
  const options = body === undefined
    ? {headers}
    : {method: 'POST', headers: {...headers, 'Content-Type': 'application/json'}, body: JSON.stringify(body)};
  if (extra?.file) {
    options.headers['Content-Type'] = 'application/octet-stream';
    options.body = extra.file;
  }
  if (extra?.signal) options.signal = extra.signal;
  const response = await fetch(path, options);
  let result = null;
  try { result = await response.json(); } catch { /* 没有内容时按下面的默认文案处理 */ }
  if (!response.ok) {
    const error = new Error((result && result.error) || '操作没有完成，请稍后重试。');
    error.error_id = result?.error_id || '';
    error.retry = Boolean(result && result.retry);
    error.recheck = Boolean(result && result.recheck);
    error.blocked = Boolean(result && result.blocked);
    error.stale = Boolean(result && result.stale);
    if (result && result.program) error.program = result.program;
    throw error;
  }
  return result;
}

/* 按钮忙碌态：按下后先禁用并换文案，做完再恢复。
   按钮里可能带图标，所以保存和恢复的是整段内容；只有图标的按钮不传 label，忙碌时图标自己转。 */
async function withBusy(button, label, work) {
  if (!button) return work();
  const original = button.innerHTML;
  button.disabled = true;
  button.setAttribute('aria-busy', 'true');
  if (label) resize(button, 'width', () => { button.textContent = label; });
  try {
    return await work();
  } finally {
    button.removeAttribute('aria-busy');
    button.disabled = false;
    resize(button, 'width', () => { button.innerHTML = original; });
  }
}

/* 复制好了就在按钮上说一声，1.6 秒后换回原来的字；眼睛不用离开刚点的地方。 */
const COPY_FAILED = '没能自动复制，请手动选中后复制。';
const copiedTimers = new WeakMap();
function showCopied(button, text = '已复制') {
  if (!button) return;
  const last = copiedTimers.get(button);
  if (last) clearTimeout(last.timer);
  const original = last ? last.original : button.innerHTML;
  resize(button, 'width', () => { button.innerHTML = `${icon('check-circle')}<span role="status">${escape(text)}</span>`; });
  const timer = setTimeout(() => {
    copiedTimers.delete(button);
    if (button.isConnected) resize(button, 'width', () => { button.innerHTML = original; });
  }, 1600);
  copiedTimers.set(button, {timer, original});
}

/* 确认框：全站唯一的确认方式，不用浏览器自带的弹窗。
   groups 是 [{label, items:[{name, note}]}]，按组列出这次会动到哪些技能。 */
const CONFIRM_FOLD = 8;

function confirmItems(items) {
  return items.map(item => `<li>${item.html || nameHtml(item.name)}${item.note ? `<span class="confirm-note-inline">（${escape(item.note)}）</span>` : ''}</li>`).join('');
}

function confirmGroupsHtml(groups) {
  return (groups || []).filter(group => group.items.length).map(group => {
    const shown = group.items.slice(0, CONFIRM_FOLD);
    const rest = group.items.slice(CONFIRM_FOLD);
    return `<div class="confirm-group">
      <p class="confirm-group-title">${escape(group.label)}</p>
      <ul class="confirm-items">${confirmItems(shown)}</ul>
      ${rest.length ? `<div hidden><ul class="confirm-items">${confirmItems(rest)}</ul></div>
        <button type="button" class="link-btn" data-confirm-more>展开其余 ${rest.length} 个</button>` : ''}
    </div>`;
  }).join('');
}

let confirmQueue = Promise.resolve();

/* 一次只问一件事：前一个还没回答时，后来的排着，不会一次点击回答两个问题。 */
function confirmDialog(options) {
  const answer = confirmQueue.then(() => askConfirm(options));
  confirmQueue = answer.catch(() => {});
  return answer;
}

function askConfirm({title = '确认这次操作', lines = [], groups = [], note = '', okText = '确认', danger = false}) {
  const dialog = $('confirm-dialog');
  const ok = $('confirm-ok');
  $('confirm-title').textContent = title;
  $('confirm-body').innerHTML = lines.filter(Boolean).map(line => `<p class="confirm-line">${escape(line)}</p>`).join('')
    + confirmGroupsHtml(groups)
    + (note ? `<p class="confirm-note">${escape(note)}</p>` : '');
  ok.textContent = okText;
  ok.classList.toggle('btn-danger-solid', danger);
  dialog.returnValue = '';
  return new Promise(resolve => {
    const onCancel = () => { dialog.returnValue = 'cancel'; };
    dialog.addEventListener('cancel', onCancel, {once: true});
    dialog.addEventListener('close', () => {
      dialog.removeEventListener('cancel', onCancel);
      ok.classList.remove('btn-danger-solid');
      resolve(dialog.returnValue === 'ok');
    }, {once: true});
    dialog.showModal();
  });
}

$('confirm-body').addEventListener('click', event => {
  const button = event.target.closest('[data-confirm-more]');
  if (!button) return;
  button.previousElementSibling.hidden = false;
  button.remove();
});

/* 提示条：成功会自己消失，出错留着让用户看清。
   带撤销或新开对话提醒的提示至少停 20 秒；撤销没做成时提示条留着，可以再点。 */
function setToastReminder(item, reminder) {
  const text = String(reminder || '').trim();
  const body = item.querySelector('.toast-body');
  const note = item.querySelector('.toast-reminder');
  if (!text) {
    item.classList.remove('toast-remind');
    note?.remove();
    return;
  }
  item.classList.add('toast-remind');
  if (note) {
    note.innerHTML = `${icon('info')}<span>${escape(text)}</span>`;
    return;
  }
  const next = document.createElement('p');
  next.className = 'toast-reminder';
  next.innerHTML = `${icon('info')}<span>${escape(text)}</span>`;
  if (body) {
    const actions = body.querySelector('.toast-actions');
    if (actions && typeof body.insertBefore === 'function') body.insertBefore(next, actions);
    else body.append(next);
    return;
  }
  const message = item.querySelector('p');
  if (!message) return;
  const wrap = document.createElement('div');
  wrap.className = 'toast-body';
  message.className = 'toast-text';
  message.replaceWith(wrap);
  wrap.append(message, next);
}

function syncToastReminders() {
  const container = $('toasts');
  if (!container) return;
  const knownUndone = rememberUndoneOps();
  const logsById = new Map((state.logs || []).map(record => [record.id, record]));
  for (const item of [...container.children]) {
    const source = item._reminderSource;
    if (!source) continue;
    let nextReminder = '';
    let allUndone = false;
    if (source.jobId) {
      const liveJob = (state.jobs || []).find(entry => entry.id === source.jobId);
      const prevUndone = source.undoneOps || (source.undoneOps = new Set(source.job?.undone_operations || []));
      if (liveJob) {
        for (const id of liveJob.undone_operations || []) prevUndone.add(id);
        source.job = liveJob;
      }
      if (source.job) {
        for (const id of source.job.operations || []) {
          if (knownUndone.has(id) || logsById.get(id)?.undone) prevUndone.add(id);
        }
        if (prevUndone.size) {
          rememberUndoneOps(prevUndone);
          source.job = {...source.job, undone_operations: [...prevUndone]};
        }
      }
      const job = source.job;
      nextReminder = job ? jobReminderText(job) : '';
      allUndone = Boolean(job?.operations?.length) && !jobUndoAvailable(job);
    } else if (source.operationIds?.length) {
      const prevUndone = source.undoneOps || (source.undoneOps = new Set());
      for (const id of source.operationIds) {
        if (knownUndone.has(id) || logsById.get(id)?.undone) prevUndone.add(id);
      }
      if (prevUndone.size) rememberUndoneOps(prevUndone);
      const active = source.operationIds.filter(id => !prevUndone.has(id));
      allUndone = active.length === 0;
      if (!allUndone) {
        nextReminder = newSessionReminderText(source.agents || [], source.kind || 'enable');
      }
    }
    setToastReminder(item, nextReminder);
    if (allUndone && item._undoButton) {
      item._undoButton.remove();
      item._undoButton = null;
    }
  }
}

const TOAST_SKILL_PREVIEW = 8;
const FAILURE_STAGE_LABELS = {download: '下载失败', install: '安装失败', review: '等你核对'};

function toastSkillName(name) {
  if (!name) return '';
  return typeof titleOf === 'function' ? titleOf(name) : String(name);
}

/* 去掉后端或单条报错里重复带上的技能名前缀，再收尾标点，方便按原因归类。 */
function normalizeFailureReason(entry, displayName) {
  let reason = String(entry?.error || '').trim();
  const prefixes = [displayName, entry?.name].filter(Boolean);
  for (const prefix of prefixes) {
    if (reason.startsWith(`${prefix}：`) || reason.startsWith(`${prefix}:`)) {
      reason = reason.slice(prefix.length + 1).trim();
      break;
    }
  }
  reason = reason.replace(/[；;]+$/g, '').replace(/。{2,}/g, '。').trim();
  return reason || '原因未知';
}

/* 把同阶段、同原因的失败技能合到一组，避免同一句报错重复刷屏。 */
function groupJobFailures(failed) {
  const groups = new Map();
  for (const entry of failed || []) {
    if (!entry) continue;
    const displayName = toastSkillName(entry.name) || '未知技能';
    const stage = typeof entry.stage === 'string' ? entry.stage : '';
    const stageLabel = FAILURE_STAGE_LABELS[stage] || '';
    const reason = normalizeFailureReason(entry, displayName);
    const key = `${stageLabel}\0${reason}`;
    if (!groups.has(key)) groups.set(key, {stage, stageLabel, reason, names: [], seen: new Set(), errorIds: []});
    const group = groups.get(key);
    if (!group.seen.has(displayName)) {
      group.seen.add(displayName);
      group.names.push(displayName);
    }
    if (entry.error_id && !group.errorIds.includes(entry.error_id)) group.errorIds.push(entry.error_id);
  }
  return [...groups.values()].map(({stage, stageLabel, reason, names, errorIds}) => ({
    stage, stageLabel, reason, names, errorIds,
  }));
}

function buildJobToastReport(job) {
  if (!job || !['failed', 'attention'].includes(job.status)) return null;
  const rawSucceeded = job.kind === 'update' ? (job.updated || []) : (job.completed || []);
  const succeeded = [];
  const seenSucceeded = new Set();
  for (const name of rawSucceeded) {
    const label = toastSkillName(name);
    if (label && !seenSucceeded.has(label)) {
      seenSucceeded.add(label);
      succeeded.push(label);
    }
  }
  let failureGroups = [];
  if (Array.isArray(job.failed) && job.failed.length) {
    failureGroups = groupJobFailures(job.failed);
  } else if (Array.isArray(job.conflicts) && job.conflicts.length) {
    const map = new Map();
    for (const conflict of job.conflicts) {
      const reason = String(conflict?.message || '与当前状态冲突').replace(/[；;]+$/g, '').trim() || '与当前状态冲突';
      const skill = toastSkillName(conflict?.skill || conflict?.name || '');
      const who = conflict?.agent ? (typeof nameOf === 'function' ? nameOf(conflict.agent) : conflict.agent) : '';
      const label = who && skill ? `${who} · ${skill}` : (skill || who || '冲突项');
      if (!map.has(reason)) map.set(reason, {stage: '', stageLabel: '', reason, names: [], errorIds: []});
      const group = map.get(reason);
      if (!group.names.includes(label)) group.names.push(label);
    }
    failureGroups = [...map.values()];
  } else if (job.status === 'attention' && job.attention === 'confirmation' && Array.isArray(job.new_impacts) && job.new_impacts.length) {
    const map = new Map();
    for (const impact of job.new_impacts) {
      const reason = String(impact?.reason || '影响有变化。').replace(/[。.]$/, '') + '。';
      const detail = typeof jobImpactText === 'function' ? jobImpactText(impact) : '';
      if (!map.has(reason)) map.set(reason, {stage: '', stageLabel: '', reason, names: [], errorIds: []});
      const group = map.get(reason);
      if (detail && !group.names.includes(detail)) group.names.push(detail);
    }
    failureGroups = [...map.values()];
  }
  if (!failureGroups.length) return null;
  const failedCount = failureGroups.reduce((sum, group) => sum + Math.max(group.names.length, 1), 0);
  const partial = succeeded.length > 0;
  const titles = {
    update: partial ? '更新部分完成' : '更新未完成',
    team_publish: partial ? '上架更新部分完成' : '上架更新未完成',
    install: partial ? '安装部分完成' : (job.status === 'attention' ? '安装需要处理' : '安装未完成'),
    github_install: partial ? '安装部分完成' : (job.status === 'attention' ? '安装需要处理' : '安装未完成'),
    assignment: partial ? '分配部分完成' : (job.status === 'attention' ? '分配需要处理' : '分配未完成'),
    cleanup_withdraw: partial ? '清理部分完成' : (job.status === 'attention' ? '清理需要处理' : '清理未完成'),
    cleanup_delete: partial ? '清理部分完成' : (job.status === 'attention' ? '清理需要处理' : '清理未完成'),
    restore: partial ? '恢复部分完成' : '恢复未完成',
  };
  const succeededLabel = job.kind === 'update' ? '已更新'
    : (['install', 'github_install'].includes(job.kind) ? '已安装' : '已完成');
  const failedLabel = job.kind === 'update' ? '未更新'
    : (job.status === 'attention' ? '待处理' : '未完成');
  const errorId = job.error_id || (job.failed || []).find(entry => entry?.error_id)?.error_id || '';
  return {
    title: titles[job.kind] || (partial ? '部分完成' : (job.status === 'attention' ? '需要处理' : '操作未完成')),
    partial,
    succeededLabel,
    failedLabel,
    succeeded,
    failedCount,
    failureGroups,
    errorId,
  };
}

function buildToastSkillChips(names) {
  const wrap = document.createElement('div');
  wrap.className = 'toast-skills';
  const hiddenChips = [];
  names.forEach((name, index) => {
    const chip = document.createElement('span');
    chip.className = 'toast-skill';
    chip.textContent = name;
    if (index >= TOAST_SKILL_PREVIEW) {
      chip.hidden = true;
      hiddenChips.push(chip);
    }
    wrap.append(chip);
  });
  if (hiddenChips.length) {
    const more = document.createElement('button');
    more.type = 'button';
    more.className = 'toast-more';
    more.setAttribute('aria-expanded', 'false');
    more.textContent = `展开其余 ${hiddenChips.length} 个`;
    more.addEventListener('click', () => {
      const expanded = more.getAttribute('aria-expanded') === 'true';
      for (const chip of hiddenChips) chip.hidden = expanded;
      more.setAttribute('aria-expanded', expanded ? 'false' : 'true');
      more.textContent = expanded ? `展开其余 ${hiddenChips.length} 个` : '收起';
    });
    wrap.append(more);
  }
  return wrap;
}

function renderToastReport(item, report, {reminder, tone, undo, error_id, close}) {
  const svgIcon = name => typeof icon === 'function' ? icon(name) : '';
  item.className = 'toast toast-report'
    + ({error: ' toast-error', warn: ' toast-warn'}[tone] || '')
    + (report.partial ? ' toast-partial' : '');

  const body = document.createElement('div');
  body.className = 'toast-body';

  const head = document.createElement('div');
  head.className = 'toast-head';
  const titleWrap = document.createElement('div');
  titleWrap.className = 'toast-title-wrap';
  titleWrap.innerHTML = `${svgIcon('warning')}<p class="toast-title">${escape(report.title)}</p>`;
  const counts = document.createElement('div');
  counts.className = 'toast-counts';
  if (report.succeeded.length) {
    const okCount = document.createElement('span');
    okCount.className = 'toast-count toast-count-ok';
    okCount.textContent = `${report.succeededLabel} ${report.succeeded.length}`;
    counts.append(okCount);
  }
  const failCount = document.createElement('span');
  failCount.className = 'toast-count toast-count-fail';
  failCount.textContent = `${report.failedLabel} ${report.failedCount}`;
  counts.append(failCount);
  titleWrap.append(counts);
  head.append(titleWrap, close);
  body.append(head);

  const sections = document.createElement('div');
  sections.className = 'toast-sections';

  if (report.succeeded.length) {
    const okSection = document.createElement('section');
    okSection.className = 'toast-section toast-section-ok';
    const okLabel = document.createElement('p');
    okLabel.className = 'toast-section-title';
    okLabel.innerHTML = `${svgIcon('check-circle')}<span>${escape(report.succeededLabel)}（${report.succeeded.length}）</span>`;
    okSection.append(okLabel, buildToastSkillChips(report.succeeded));
    sections.append(okSection);
  }

  const failSection = document.createElement('section');
  failSection.className = 'toast-section toast-section-fail';
  if (report.succeeded.length) {
    const failLabel = document.createElement('p');
    failLabel.className = 'toast-section-title';
    failLabel.innerHTML = `${svgIcon('warning')}<span>${escape(report.failedLabel)}（${report.failedCount}）</span>`;
    failSection.append(failLabel);
  }
  const reasonList = document.createElement('ul');
  reasonList.className = 'toast-reason-list';
  for (const group of report.failureGroups) {
    const row = document.createElement('li');
    row.className = 'toast-reason-item';
    const reason = document.createElement('p');
    reason.className = 'toast-reason-text';
    reason.innerHTML = `${group.stageLabel ? `<span class="toast-stage">${escape(group.stageLabel)}</span>` : ''}${escape(group.reason)}`;
    row.append(reason);
    if (group.names.length) row.append(buildToastSkillChips(group.names));
    reasonList.append(row);
  }
  failSection.append(reasonList);
  sections.append(failSection);

  body.append(sections);
  item.append(body);

  if (reminder) setToastReminder(item, reminder);

  const actions = document.createElement('div');
  actions.className = 'toast-actions';
  if (tone === 'error' && error_id) appendFeedback(actions, error_id);
  if (undo) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn btn-small';
    button.textContent = '撤销';
    button.addEventListener('click', async () => {
      button.disabled = true;
      try {
        const done = await undo(button);
        if (done === false) { button.disabled = false; return; }
        item.remove();
      } catch (error) {
        button.disabled = false;
        toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
      }
    });
    item._undoButton = button;
    actions.append(button);
  }
  if (actions.children.length || actions.innerHTML) body.append(actions);
}

function toast({text, reminder = '', tone = 'ok', undo = null, sticky = false, error_id = '', reminderSource = null, report = null, slot = ''}) {
  const item = document.createElement('div');
  item._slot = slot;
  const close = document.createElement('button');
  close.type = 'button';
  close.className = 'toast-close';
  close.textContent = '关闭';
  close.setAttribute('aria-label', '关闭这条提示');
  close.addEventListener('click', () => takeAway(item));
  if (report && typeof renderToastReport === 'function') {
    renderToastReport(item, report, {reminder, tone, undo, error_id, close});
    if (reminderSource) item._reminderSource = reminderSource;
    showToast(item);
    if (!sticky && tone !== 'error') autoDismiss(item, undo || reminder ? 20000 : 6000);
    return;
  }
  item.className = 'toast' + ({error: ' toast-error', warn: ' toast-warn'}[tone] || '');
  const message = document.createElement('p');
  message.textContent = text;
  item.append(message);
  if (reminder) setToastReminder(item, reminder);
  if (reminderSource) item._reminderSource = reminderSource;
  if (tone === 'error') appendFeedback(item, error_id);
  if (undo) {
    const button = document.createElement('button');
    button.className = 'btn btn-small';
    button.textContent = '撤销';
    button.addEventListener('click', async () => {
      button.disabled = true;
      try {
        const done = await undo(button);
        if (done === false) { button.disabled = false; return; }
        takeAway(item);
      } catch (error) {
        button.disabled = false;
        toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
      }
    });
    item._undoButton = button;
    item.append(button);
  }
  item.append(close);
  showToast(item);
  if (!sticky && tone !== 'error') autoDismiss(item, undo || reminder ? 20000 : 6000);
}

/* 新提示出现在最下面，旧的往上让；同时最多留三条，再多就收起最早那条已经做完的。 */
const TOAST_MAX = 3;
function showToast(item) {
  const box = $('toasts');
  // 连着拨几个开关：新的一条顶替上一条，不一条条往上摞着挡住名单。
  const last = item._slot && [...box.children].find(node => node._slot === item._slot && !node.inert);
  if (last) {
    last.replaceWith(item);
    play(item, [{opacity: 0.4}, {opacity: 1}], {time: 'quick'});
    return;
  }
  rearrange(box, node => node, () => box.prepend(item));
  const done = [...box.children].filter(node => !node.inert && !node.classList.contains('toast-error'));
  for (const old of done.slice(TOAST_MAX)) takeAway(old);
}

/* 自动消失：带撤销的提示至少留 20 秒，鼠标移上去或键盘聚焦时暂停。 */
function autoDismiss(item, delay) {
  let timer = setTimeout(() => takeAway(item), delay);
  const pause = () => { clearTimeout(timer); timer = null; };
  const resume = () => { if (!timer && item.isConnected) timer = setTimeout(() => takeAway(item), delay); };
  item.addEventListener('mouseenter', pause);
  item.addEventListener('mouseleave', resume);
  item.addEventListener('focusin', pause);
  item.addEventListener('focusout', resume);
}

/* 提示：带 data-hint 的元素（说明图标、几个小标记）共用 #tip 这一个浮层。
   鼠标停一下，或用键盘 Tab 到它，就在旁边浮出完整说明；移开、失去焦点、按 Esc、滚动都会收起。
   浮层是 popover，会顶到最上层，所以列表、侧面板、对话框里都不会被切掉。 */
const tip = $('tip');
let tipOwner = null;
let tipTimer = null;
let tipPinned = false;
const TIP_HOVER_MS = 250;
const TIP_WARM_MS = 400;
let tipClosedAt = -Infinity;
if (!tip.showPopover) tip.hidden = true;   // 太老的浏览器没有 popover，就用 hidden 开关

function placeTip(owner) {
  const rect = owner.getBoundingClientRect();
  const box = tip.getBoundingClientRect();
  const gap = 8;
  // 默认放在下面；下面放不下就放上面，左右都留 8px 边距。
  const top = rect.bottom + gap + box.height > innerHeight - 8 ? Math.max(8, rect.top - gap - box.height) : rect.bottom + gap;
  const left = Math.min(Math.max(8, rect.left + rect.width / 2 - box.width / 2), innerWidth - box.width - 8);
  tip.style.top = `${top}px`;
  tip.style.left = `${left}px`;
}

function showTip(owner) {
  if (!owner.isConnected || !owner.dataset.hint || tipOwner === owner) return;
  hideTip();
  tipOwner = owner;
  tip.textContent = owner.dataset.hint;
  owner.setAttribute('aria-describedby', 'tip');
  if (tip.showPopover) tip.showPopover(); else tip.hidden = false;
  placeTip(owner);
  tipWatch.observe(document.body, {childList: true, subtree: true});
}

// 列表重画后，原来那个图标已经不在页面上了，别让浮层留在原地。
const tipWatch = new MutationObserver(() => { if (tipOwner && !tipOwner.isConnected) hideTip(); });

function hideTip() {
  clearTimeout(tipTimer);
  tipPinned = false;
  if (!tipOwner) return;
  tipOwner.removeAttribute('aria-describedby');
  tipOwner = null;
  tipClosedAt = performance.now();
  tipWatch.disconnect();
  if (tip.hidePopover) {
    try { tip.hidePopover(); } catch { /* 本来就没显示 */ }
  } else {
    tip.hidden = true;
  }
}

const hintOwner = event => event.target.closest?.('[data-hint]') || null;

document.addEventListener('mouseover', event => {
  const owner = hintOwner(event);
  if (!owner || owner === tipOwner) return;
  clearTimeout(tipTimer);
  tipTimer = setTimeout(() => showTip(owner), tipOwner || performance.now() - tipClosedAt < TIP_WARM_MS ? 0 : TIP_HOVER_MS);
});
document.addEventListener('mouseout', event => {
  const owner = hintOwner(event);
  if (!owner || owner.contains(event.relatedTarget)) return;
  clearTimeout(tipTimer);
  if (owner === tipOwner && !tipPinned && !owner.matches(':focus-visible')) hideTip();
});
document.addEventListener('click', event => {
  const button = event.target.closest?.('button.hint[data-hint]') || null;
  if (!button) {
    if (tipPinned) hideTip();
    return;
  }
  clearTimeout(tipTimer);
  if (tipOwner === button && tipPinned) {
    hideTip();
    return;
  }
  showTip(button);
  tipPinned = true;
});
// 键盘 Tab 到的立刻显示；鼠标点击由上面的 click 监听负责开关。
document.addEventListener('focusin', event => {
  const owner = hintOwner(event);
  if (owner?.matches(':focus-visible')) showTip(owner);
});
document.addEventListener('focusout', event => { if (event.target === tipOwner && !tipPinned) hideTip(); });
document.addEventListener('keydown', event => { if (event.key === 'Escape') hideTip(); });
document.addEventListener('scroll', hideTip, true);

/* index.html 里写死的说明图标只有 data-hint，这里补上图标和读屏用的名字。 */
for (const button of document.querySelectorAll('button.hint:empty')) {
  button.innerHTML = icon('info');
  button.setAttribute('aria-label', '说明：' + button.dataset.hint);
}

/* 进度条：正在做什么都显示在窗口下方，和做完后的提示同一个位置，翻到哪里都看得见，也不推动页面。 */
const tasks = new Map();

function setTask(id, task) {
  tasks.set(id, {...task});
  renderTasks();
}

function clearTask(id) {
  tasks.delete(id);
  renderTasks();
}

function renderTasks() {
  const bar = $('task-bar');
  const entries = [...tasks.entries()];
  bar.hidden = !entries.length;
  if (!entries.length) return;   // 内容留到淡出以后，下次有任务时再换
  renderButtons(bar, entries.map(([id, task]) => {
    const ratio = typeof task.ratio === 'number' ? task.ratio : null;
    const action = task.retry
      ? `<button class="btn btn-small" data-task-retry="${escape(id)}">重试</button>`
      : task.tone === 'error' ? `<button class="btn btn-small" data-task-dismiss="${escape(id)}">关闭</button>` : '';
    // 有具体进度就画进度条，没有就画一条来回走的细条，表示还在做。
    const track = ratio !== null
      ? `<span class="task-track"><span class="task-fill" data-ratio="${Math.max(0, Math.min(1, ratio))}"></span></span>`
      : task.tone === 'error' ? '' : '<span class="task-track task-track-busy"><span class="task-fill"></span></span>';
    return `<div class="task task-${escape(task.tone || 'busy')}" data-task="${escape(id)}">
      <span class="task-text">${escape(task.text)}</span>
      ${track}
      ${action}
      ${task.tone === 'error' ? feedbackButton(task.error_id) : ''}
    </div>`;
  }).join(''), 'data-task');
  for (const fill of bar.querySelectorAll('[data-ratio]')) {
    fill.style.setProperty('--ratio', fill.dataset.ratio);
  }
}

$('task-bar').addEventListener('click', event => {
  const retryId = event.target.dataset.taskRetry;
  const dismissId = event.target.dataset.taskDismiss;
  if (retryId) {
    const task = tasks.get(retryId);
    clearTask(retryId);
    task?.retry?.();
  } else if (dismissId) {
    clearTask(dismissId);
  }
});

/* 写入过程的统一反馈。确认框点过之后调用：
   - 触发这次写入的按钮（底部操作栏或列表里的那个，不是确认框里的）换文案并禁用；
   - 全站会改动这次写入内容的控件一并禁用，中途重新渲染也保持禁用；
   - 页头任务条显示同一句话；
   - 做完先收起进度、恢复控件，再在同一个位置说结果；出错的提示留着，让用户看清原因自己决定。
   返回 work() 的结果；失败返回 null，不往外抛。 */
const WRITE_LOCK_SELECTORS = [
  '#team-form input', '#team-save', '#store-publish', '#store-update-all', '#store-list [data-store-republish]', '#store-list [data-store-unlist]',
  '#store-shelves [data-store-publish]', '#store-publish-dialog input', '#store-publish-dialog button:not(.hint)',
  '#skills-list button[data-skill]', '#skills-list button[data-update-up]', '#action-bar button', '#skills-refresh',
  '#skills-assign-to', '#skills-stage-selected', '#skills-select-all', '#skills-select-like', '#skills-selection-clear',
  '#assign-to-ok',
  '#install-url', '#install-rail button:not(.hint)',
  '#cleanup-rows input[data-cleanup]', '#cleanup-select-all', '#cleanup-filters select', '#cleanup-clear-filters', '#cleanup-tabs button',
  '#updates-check', '#updates-all',
  '#program-check', '#program-download', '#program-apply', '#program-import', '#program-refresh', '#program-popup-action', '#program-popup-import', '#rail-notes button',
  '#config-export', '#config-agent', '#config-import', '#config-import-dialog input', '#config-import-dialog select', '#config-import-dialog button',
  '#log-list button', '#log-export', '#detail-body button:not(.hint)', '#detail-body select',
  '#new-absorb', '#new-toggle', '#install-dialog button:not(.hint)',
  '#absorb-dialog select', '#absorb-dialog button',
  '#agents-scan', '#agent-add-submit', '#agents-managed button:not(.hint)', '#agents-suggested button:not(.hint)', '#agents-ignored button:not(.hint)', '#agents-join-dialog input', '#agents-join-dialog button:not(.hint)',
  '#migration-preview', '#migration-apply', '#migration-back', '#migration-agents input',
  '#migration-versions input', '#migration-restore', '#migration-backup-list button',
  '#jobs-list button:not([data-job-action="compare"])', '#jobs-clear',
];

let writeBusy = null;

function lockControls(selectors) {
  const changed = [];
  for (const element of document.querySelectorAll(selectors.join(','))) {
    if (element.disabled) continue;
    element.disabled = true;
    changed.push(element);
  }
  return () => { for (const element of changed) element.disabled = false; };
}

/* 正在写入时把各区重画一遍，让新画出来的控件也是禁用的。 */
function renderBusyAreas() {
  renderNewSkills();
  renderProgram();
  renderJobs();
  renderConfigExport();
  renderSkillTable();
  renderSkillsActionBar();
  renderCleanup();
  renderCleanupActionBar();
  renderUpdateBar();
  renderLog();
  renderInstallRail();
  if (state.detail) renderDetail();
  renderRailNotes();
  renderAgents();
  renderTeamSettings();
  renderTeam();
}

async function runWrite({button = null, busyText, taskText = busyText, success = null, onError = null, work}) {
  const original = button?.innerHTML ?? null;
  writeBusy = busyText;
  if (button) {
    button.disabled = true;
    button.setAttribute('aria-busy', 'true');
    resize(button, 'width', () => { button.textContent = busyText; });
  }
  // 写入是用户按下的，任务条立刻出现；防闪烁只用在后台任务上。
  setTask('write', {text: taskText});
  // 这里不重画各区：重画会把刚换成「正在…」的按钮换掉。
  // 禁用交给 lockControls；万一中途有重画，各区自己会看 writeBusy 保持禁用。
  const unlock = lockControls(WRITE_LOCK_SELECTORS);

  let result = null;
  let failure = null;
  try {
    result = await work();
  } catch (error) {
    failure = error;
  }

  writeBusy = null;
  unlock();
  if (button) {
    button.removeAttribute('aria-busy');
    resize(button, 'width', () => { button.innerHTML = original; });
  }
  renderBusyAreas();

  clearTask('write');
  if (failure) {
    onError?.(failure);
    toast({error_id: failure.error_id, text: failure.message, tone: 'error', sticky: true});
    return null;
  }
  const notice = success?.(result);
  if (notice) toast(notice);
  return result;
}

/* ==================== 后台任务：提交、轮询和任务列表 ==================== */

/* 技能、清理和团队安装共用一个后台队列。页面只负责提交和读取状态，
   写入过程由后台按提交顺序完成，页面在任务执行期间照常搜索、筛选和继续提交。 */
const JOB_ACTIVE = new Set(['waiting', 'running']);
const CLEANUP_JOB_KINDS = new Set(['cleanup_withdraw', 'cleanup_delete', 'restore']);
let jobsReadSequence = 0;   // 作废还在路上的旧读取，免得刚提交的任务被旧列表盖掉
let jobsPollTimer = null;
let jobsPanelOpen = false;
let jobsPanelReturnFocus = null;
let jobsRenderSignature = '';
let detailJobsSignature = '';

const jobsBlocked = () => Boolean(state.jobsBlocked);
const jobsWritable = () => state.table ? Boolean(state.table.write_allowed) : Boolean(state.writeAllowed);
const jobActive = job => JOB_ACTIVE.has(job.status);
const jobsHasActive = (items = state.jobs || []) => items.some(jobActive);

function latestActiveJob(predicate) {
  const jobs = (state.jobs || []).filter(job => jobActive(job) && predicate(job));
  return jobs.length ? jobs[jobs.length - 1] : null;
}

const activeJobsCache = new WeakMap();

const intentKey = change => change.project ? `${change.skill}|project:${change.project}` : `${change.skill}|${change.agent}`;

function activeJobsIndex(items) {
  if (!Array.isArray(items) || !items.length) return null;
  let index = activeJobsCache.get(items);
  if (index) return index;
  index = {assignment: new Map(), cleanup: new Map(), update: new Map()};
  for (const job of items) {
    if (!jobActive(job)) continue;
    if (job.kind === 'assignment') {
      for (const change of job.changes || []) index.assignment.set(intentKey(change), job);
    } else if (CLEANUP_JOB_KINDS.has(job.kind)) {
      for (const name of job.skills || []) index.cleanup.set(name, job);
    } else if (job.kind === 'update') {
      for (const name of job.skills || []) index.update.set(name, job);
    }
  }
  activeJobsCache.set(items, index);
  return index;
}

/* 分配用 changes 精确到技能和 Agent（或项目）；清理和更新用 skills。 */
function assignmentJobAt(skill, agent) {
  if (typeof activeJobsIndex === 'function') {
    return activeJobsIndex(state.jobs)?.assignment.get(skill + '|' + agent) || null;
  }
  return latestActiveJob(job => job.kind === 'assignment'
    && (job.changes || []).some(change => change.skill === skill && change.agent === agent));
}

function assignmentJobChange(job, skill, agent) {
  return (job?.changes || []).find(change => change.skill === skill && change.agent === agent) || null;
}

function projectJobAt(skill, projectId) {
  if (typeof activeJobsIndex === 'function') {
    return activeJobsIndex(state.jobs)?.assignment.get(`${skill}|project:${projectId}`) || null;
  }
  return latestActiveJob(job => job.kind === 'assignment'
    && (job.changes || []).some(change => change.skill === skill && change.project === projectId));
}

function projectJobChange(job, skill, projectId) {
  return (job?.changes || []).find(change => change.skill === skill && change.project === projectId) || null;
}

const cleanupJobFor = name => typeof activeJobsIndex === 'function' ? activeJobsIndex(state.jobs)?.cleanup.get(name) || null : latestActiveJob(job => CLEANUP_JOB_KINDS.has(job.kind) && (job.skills || []).includes(name));
const updateJobFor = name => typeof activeJobsIndex === 'function' ? activeJobsIndex(state.jobs)?.update.get(name) || null : latestActiveJob(job => job.kind === 'update' && (job.skills || []).includes(name));

const jobStatusInfo = job => (job.completed?.length || job.updated?.length) && ['failed', 'attention'].includes(job.status)
  ? {tone: 'tag-warn', label: '部分完成'} : ({
  waiting: {tone: 'tag-quiet', label: '排队中'},
  running: {tone: 'tag', label: '处理中'},
  done: {tone: 'tag-ok', label: '已完成'},
  failed: {tone: 'tag-danger', label: '没完成'},
  attention: {tone: 'tag-warn', label: '需要处理'},
}[job.status] || {tone: 'tag-quiet', label: '未知状态'});

function agentProfileOf(id) {
  return (state.agents || []).find(agent => agent.id === id)
    || state.catalog?.get(id)
    || null;
}

/* 按 Agent 档案的 activation_mode 筛选需要新开对话才生效的名称，不硬编码工具名。 */
function newSessionAgentsFrom(list) {
  if (!Array.isArray(list)) return [];
  const names = [];
  const seen = new Set();
  for (const item of list) {
    if (!item) continue;
    if (typeof item === 'string') {
      const agent = agentProfileOf(item);
      if (agent?.activation_mode === 'new_session' && !seen.has(agent.id)) {
        seen.add(agent.id);
        names.push(agent.name || agent.id);
      }
      continue;
    }
    if (typeof item !== 'object') continue;
    if (item.activation_mode && item.activation_mode !== 'new_session') continue;
    const rawId = typeof item.id === 'string' ? item.id.trim() : '';
    const rawName = typeof item.name === 'string' ? item.name.trim() : '';
    const id = rawId || rawName;
    const name = rawName || (rawId ? nameOf(rawId) : '');
    if (id && name && !seen.has(id)) {
      seen.add(id);
      names.push(name);
    }
  }
  return names;
}

function newSessionReminderText(agents, kind = 'enable') {
  const names = newSessionAgentsFrom(agents);
  if (!names.length) return '';
  const suffix = kind === 'update' ? '需新开对话才会加载新版技能' : '需新开对话才会加载新技能';
  return `${names.join('、')} ${suffix}`;
}

/* 本页会话单调累积已确认撤销的操作编号，供任务卡片、提示条和撤销动作共用。 */
function undoneOpSet() {
  return state.undoneOps instanceof Set ? state.undoneOps : (state.undoneOps = new Set());
}

function rememberUndoneOps(ids = []) {
  const set = undoneOpSet();
  for (const id of ids || []) {
    if (typeof id === 'string' && id) set.add(id);
  }
  for (const record of state.logs || []) {
    if (record?.undone && typeof record.id === 'string' && record.id) set.add(record.id);
  }
  for (const job of state.jobs || []) {
    for (const id of job?.undone_operations || []) {
      if (typeof id === 'string' && id) set.add(id);
    }
  }
  return set;
}

/* 跳过服务端已确认撤销或操作记录里已撤销的编号，供任务卡片、提示条和撤销动作共用。 */
function jobActiveOperations(job) {
  const ops = job?.operations || [];
  if (!ops.length) return [];
  const knownUndone = state.undoneOps instanceof Set ? state.undoneOps : null;
  const serverUndone = new Set(job.undone_operations || []);
  const logsById = new Map((state.logs || []).map(record => [record.id, record]));
  return ops.filter(id => !knownUndone?.has(id) && !serverUndone.has(id) && !logsById.get(id)?.undone);
}

function jobNewSessionAgents(job) {
  if (!job || jobActive(job)) return [];
  if (job.status !== 'done' && !(job.completed?.length || job.updated?.length)) return [];
  const ops = job.operations || [];
  if (!ops.length) return job.new_session_agents || [];
  const logsById = new Map((state.logs || []).map(record => [record.id, record]));
  const activeOps = jobActiveOperations(job);
  if (!activeOps.length) return [];
  const opMap = job.operation_new_session_agents || null;
  const hasPerOp = activeOps.every(id => (opMap && Object.prototype.hasOwnProperty.call(opMap, id))
    || Array.isArray(logsById.get(id)?.new_session_agents));
  if (!hasPerOp) return job.new_session_agents || [];
  const seen = new Set();
  const active = [];
  for (const id of activeOps) {
    const list = (opMap && Object.prototype.hasOwnProperty.call(opMap, id) ? opMap[id] : null)
      || logsById.get(id)?.new_session_agents || [];
    for (const agent of list) {
      if (typeof agent?.id === 'string' && agent.id.trim() && !seen.has(agent.id)) {
        seen.add(agent.id);
        active.push(agent);
      }
    }
  }
  const order = new Map((state.agents || []).map((agent, index) => [agent.id, index]));
  active.sort((a, b) => (order.get(a.id) ?? 999) - (order.get(b.id) ?? 999));
  return active;
}

function jobReminderText(job) {
  return newSessionReminderText(jobNewSessionAgents(job), job?.kind === 'update' ? 'update' : 'enable');
}

function jobReminderHtml(job) {
  const text = jobReminderText(job);
  if (!text) return '';
  return `<p class="job-reminder" role="note">${icon('info')}<span>${escape(text)}</span></p>`;
}

function jobStatusLine(job) {
  const message = job.message || '';
  if ((job.completed?.length || job.updated?.length) && ['failed', 'attention'].includes(job.status)) return `部分完成：${message}`;
  if (job.status === 'failed') return `没完成：${message || '原因未知'}`;
  if (job.status === 'attention') return `需要处理：${message || '请查看下面的原因。'}`;
  if (job.status === 'done') return pastTense(message || '任务已完成');
  return message || (job.status === 'running' ? '正在处理…' : '等待处理。');
}

/* 操作记录里已经撤销过的条目不再给「撤销」，免得重复点。 */
function jobUndoAvailable(job) {
  return jobActiveOperations(job).length > 0;
}

function jobActions(job) {
  const undo = jobUndoAvailable(job) ? ['undo'] : [];
  if (job.status === 'done') return job.operations?.length && jobUndoAvailable(job) ? ['undo'] : [];
  if (job.status === 'failed') return ['retry', ...undo];
  if (job.status === 'attention' && job.attention === 'confirmation') return ['confirm', ...undo];
  if (job.status === 'attention' && job.attention === 'conflict') {
    if (job.kind === 'assignment') return ['retry', ...undo];
    if (job.kind === 'install') return ['compare', ...undo];
  }
  return [];
}

/* 需要重新确认时，把新增影响的说明和具体内容按类别列出来。 */
function jobImpactGroups(impacts) {
  const groups = new Map();
  const add = (label, item) => {
    if (!groups.has(label)) groups.set(label, []);
    groups.get(label).push(item);
  };
  for (const impact of impacts || []) {
    const value = impact.value;
    if (impact.field === 'changes' && value && typeof value === 'object') {
      add('新的分配改动', {name: value.skill, note: `${nameOf(value.agent)}：${value.enabled ? '启用' : '撤下'}`});
    } else if (impact.field === 'release_warnings') {
      add('需要解除停用', {name: value.message});
    } else if (impact.field === 'dependency_warnings') {
      add('新的依赖提醒', {name: String(value || '')});
    } else if (impact.field === 'path_warnings') {
      add('新的文件引用提醒', {name: value?.file || '文件引用', note: (value?.entries || []).join('、')});
    } else if (impact.field === 'irreplaceable') {
      add('删除后无法重新获取', {name: String(value || '')});
    }
  }
  return [...groups].map(([label, items]) => ({label, items}));
}

function jobImpactText(impact) {
  const value = impact.value;
  if (impact.field === 'changes' && value && typeof value === 'object') {
    return `给 ${nameOf(value.agent)} ${value.enabled ? '启用' : '撤下'}「${titleOf(value.skill)}」`;
  }
  if (impact.field === 'release_warnings') return value.message;
  if (impact.field === 'dependency_warnings') return String(value || '');
  if (impact.field === 'path_warnings') {
    const entries = (value?.entries || []).join('、');
    return `${value?.file || '文件引用'}${entries ? `（${entries}）` : ''}`;
  }
  if (impact.field === 'irreplaceable') return `「${titleOf(value)}」`;
  return '';
}

function jobConflictHtml(job) {
  const conflicts = job.conflicts || [];
  if (!conflicts.length || job.failed?.length) return '';
  return `<ul class="job-details">${conflicts.map(conflict => {
    const who = conflict.agent ? `${nameOf(conflict.agent)}：` : '';
    const name = conflict.skill || conflict.name || '';
    return `<li>${who}${escape(titleOf(name))}：${escape(conflict.message || '原因未知')}</li>`;
  }).join('')}</ul>`;
}

function jobFailedHtml(job) {
  if (!['failed', 'attention'].includes(job.status) || !(job.failed || []).length) return '';
  const labels = {download: '下载失败', install: '安装失败', review: '等你核对'};
  return `<ul class="job-details">${job.failed.map(item => `<li>${escape(titleOf(item.name))}${labels[item.stage] ? ' · ' + labels[item.stage] : ''}：${escape(item.error || '原因未知')}${feedbackButton(item.error_id)}
    ${job.kind === 'update' && ['download', 'review'].includes(item.stage) ? `<button type="button" class="link-btn" data-job-update-detail="${escape(item.name)}" data-job-review="${escape(job.review_id)}">查看技能</button>` : ''}</li>`).join('')}</ul>`;
}

function jobImpactHtml(job) {
  if (job.status !== 'attention' || job.attention !== 'confirmation' || !(job.new_impacts || []).length) return '';
  return `<ul class="job-details">${job.new_impacts.map(impact => {
    const reason = String(impact.reason || '影响有变化。').replace(/[。.]$/, '');
    const detail = jobImpactText(impact);
    return `<li>${escape(detail ? `${reason}：${detail}` : reason)}</li>`;
  }).join('')}</ul>`;
}

function jobActionButton(job, action) {
  const labels = {undo: '撤销', retry: '重试', confirm: '重新确认', compare: '对比同名技能'};
  if ((job.completed?.length || job.updated?.length) && job.status !== 'done') {
    labels.retry = '重试未完成项';
    labels.undo = '撤销已完成项';
  }
  const label = labels[action];
  if (!label) return '';
  const tone = action === 'undo' ? ' btn-quiet' : action === 'confirm' ? ' btn-primary' : '';
  const locked = action !== 'compare' && (!jobsWritable() || jobsBlocked() || Boolean(writeBusy));
  return `<button class="btn btn-small${tone}" type="button" data-job-action="${action}" data-job-id="${escape(job.id)}"
    aria-label="${escape(label + '：' + (job.summary || '后台任务'))}" ${locked ? 'disabled' : ''}>${label}</button>`;
}

function jobCardStatusLine(job) {
  if (['failed', 'attention'].includes(job?.status) && Array.isArray(job.failed) && job.failed.length) {
    const doneList = job.kind === 'update' ? (job.updated || []) : (job.completed || []);
    const doneVerb = job.kind === 'update' ? '已更新' : '已完成';
    const failVerb = job.kind === 'update' ? '未更新' : '未完成';
    if (doneList.length) {
      const shown = doneList.slice(0, 4).map(toastSkillName).join('、');
      const namesText = doneList.length <= 4 ? `（${shown}）` : `（${shown} 等）`;
      return `${doneVerb} ${doneList.length} 个${namesText}，${failVerb} ${job.failed.length} 个：`;
    }
    return `${job.failed.length} 个技能${failVerb}：`;
  }
  return jobStatusLine(job);
}

function jobItemHtml(job) {
  const status = jobStatusInfo(job);
  const actions = jobActions(job);
  const statusLine = typeof jobCardStatusLine === 'function' ? jobCardStatusLine(job) : jobStatusLine(job);
  return `<li class="job-item job-${escape(job.status)}" data-job-id="${escape(job.id)}">
    <div class="job-head">
      <p class="job-summary">${escape(job.summary || '后台任务')}</p>
      <span class="tag ${status.tone}">${escape(status.label)}</span>
    </div>
    <p class="job-status">${escape(statusLine)}</p>
    ${jobReminderHtml(job)}
    ${['failed', 'attention'].includes(job.status) ? feedbackButton(job.error_id) : ''}
    ${jobConflictHtml(job)}${jobFailedHtml(job)}${jobImpactHtml(job)}
    ${actions.length ? `<div class="job-actions">${actions.map(action => jobActionButton(job, action)).join('')}</div>` : ''}
  </li>`;
}

/* 拨一下开关这种一眨眼就做完的事，开关本身已经是回应：头 1 秒页头不跟着闪「进行中」，超过了才说。 */
const QUIET_MS = 1000;
const quietJobs = new Map();
const jobQuiet = job => jobActive(job) && quietJobs.get(job.id) > Date.now();
function keepJobQuiet(id) {
  quietJobs.set(id, Date.now() + QUIET_MS);
  setTimeout(() => {
    quietJobs.delete(id);
    // 到点还没做完：任务本身没有变化，轮询不会重画，得自己把进度说出来。
    if ((state.jobs || []).some(job => job.id === id && jobActive(job))) { renderJobs(); renderJobState(); }
  }, QUIET_MS);
}

/* 任务列表重画时保留滚动、焦点和正在操作的那个按钮。 */
function renderJobs({force = false} = {}) {
  const items = state.jobs || [];
  if (!items.length && jobsPanelOpen) {
    const hadFocus = $('jobs-panel').contains(document.activeElement);
    closeJobsPanel({focus: false});
    if (hadFocus) $('brand-home').focus();
  }
  const shown = items.filter(job => !jobQuiet(job));
  const signature = JSON.stringify({
    items,
    shown: shown.length,
    blocked: state.jobsBlocked,
    write: Boolean(state.table?.write_allowed),
    allowed: Boolean(state.writeAllowed),
    busy: Boolean(writeBusy),
    logs: (state.logs || []).map(record => [record.id, Boolean(record.undone)]),
  });
  if (!force && signature === jobsRenderSignature) return;
  jobsRenderSignature = signature;

  const active = shown.filter(jobActive).length;
  const toggle = $('jobs-toggle');
  toggle.hidden = !shown.length;
  $('jobs-toggle-text').textContent = active
    ? `后台任务：${active} 项进行中`
    : `后台任务：${shown.length} 项已结束`;
  toggle.setAttribute('aria-label', active
    ? `后台任务：${active} 项进行中，打开任务列表`
    : `后台任务：${shown.length} 项已结束，打开任务列表`);

  const list = $('jobs-list');
  const focusInList = list.contains(document.activeElement);
  const focusWasClear = document.activeElement === $('jobs-clear');
  const focusButton = focusInList && document.activeElement?.dataset?.jobAction
    ? {action: document.activeElement.dataset.jobAction, id: document.activeElement.dataset.jobId}
    : null;
  const scrollTop = list.scrollTop;
  list.innerHTML = items.map(jobItemHtml).join('');
  list.scrollTop = scrollTop;
  $('jobs-empty').hidden = Boolean(items.length);
  const ended = items.filter(job => !jobActive(job)).length;
  $('jobs-clear').hidden = !ended;
  $('jobs-clear').disabled = !jobsWritable();
  // 状态变化用读屏读出来；数量、状态和需新开对话提醒都写在同一处。
  $('jobs-live').textContent = items.length
    ? items.map(job => {
      const reminder = jobReminderText(job);
      return `${job.summary || '后台任务'}：${jobStatusInfo(job).label}${reminder ? `，${reminder}` : ''}`;
    }).join('；')
    : '后台任务列表为空。';

  if (jobsPanelOpen && focusInList) {
    const target = focusButton
      ? list.querySelector(`[data-job-action="${CSS.escape(focusButton.action)}"][data-job-id="${CSS.escape(focusButton.id)}"]`)
      : null;
    (target && !target.disabled ? target : $('jobs-panel-title')).focus({preventScroll: true});
  } else if (jobsPanelOpen && focusWasClear && $('jobs-clear').hidden) {
    $('jobs-panel-title').focus({preventScroll: true});
  }
}

function renderJobBlocked() {
  $('jobs-blocked').hidden = !state.jobsBlocked;
  $('jobs-blocked-text').textContent = state.jobsBlocked || '';
}

/* 停止队列时，本次范围内的提交按钮一起不可用；范围外的写入照旧走 runWrite。 */
function renderJobAvailability() {
  if (state.table) {
    renderSkillTable();
    renderSkillsActionBar();
    if (state.detail) renderDetail();
    renderInstallRail();
  }
  if (state.page === 'cleanup') { renderCleanup(); renderCleanupActionBar(); }
  if (state.page === 'team') renderTeam();
  renderUpdateBar();
  if ($('install-dialog').open) renderInstallApply();
}

/* 任务状态变化时只更新受影响的地方，不整页重画成初始状态。 */
function renderJobState() {
  if (state.table) {
    renderSkillTable();
    renderDetailJobState();
  }
  if (state.page === 'cleanup') { renderCleanup(); renderCleanupActionBar(); }
  if (state.page === 'plugins') renderActionBar();
  if (state.page === 'team') renderStoreUpdateButton();
  renderUpdateBar();
  if ($('install-dialog').open) renderInstallApply();
}

function renderDetailJobState() {
  if (!state.detail) return;
  const jobs = (state.jobs || []).filter(job => jobActive(job) && (
    (job.kind === 'assignment' && (job.changes || []).some(change => change.skill === state.detail))
    || (job.kind === 'update' && (job.skills || []).includes(state.detail))));
  const signature = JSON.stringify([state.detail, jobs.map(job => [job.id, job.status, job.changes || null])]);
  if (signature === detailJobsSignature) return;
  detailJobsSignature = signature;
  renderDetail();
}

function openJobsPanel() {
  if (!(state.jobs || []).length) return;
  jobsPanelReturnFocus = document.activeElement;
  jobsPanelOpen = true;
  document.body.classList.add('jobs-open');
  $('jobs-panel').hidden = false;
  $('jobs-toggle').setAttribute('aria-expanded', 'true');
  renderJobs({force: true});
  $('jobs-close').focus();
}

function closeJobsPanel({focus = true} = {}) {
  if (!jobsPanelOpen) return;
  jobsPanelOpen = false;
  document.body.classList.remove('jobs-open');
  $('jobs-panel').hidden = true;
  $('jobs-toggle').setAttribute('aria-expanded', 'false');
  if (focus) {
    const target = jobsPanelReturnFocus?.isConnected && !jobsPanelReturnFocus.hidden
      ? jobsPanelReturnFocus : $('jobs-toggle');
    target?.focus();
  }
  jobsPanelReturnFocus = null;
}

$('jobs-toggle').addEventListener('click', () => {
  if (jobsPanelOpen) closeJobsPanel(); else openJobsPanel();
});
$('jobs-close').addEventListener('click', () => closeJobsPanel());
document.addEventListener('pointerdown', event => {
  if (!jobsPanelOpen || event.target.closest('#jobs-panel, #jobs-toggle')) return;
  closeJobsPanel({focus: false});
});
document.addEventListener('keydown', event => {
  if (event.key !== 'Escape' || !jobsPanelOpen) return;
  // 确认框和技能详情盖在任务列表上面时，Esc 先处理更上层的它们。
  if (document.querySelector('dialog[open]') || !$('detail-panel').hidden) return;
  event.preventDefault();
  closeJobsPanel();
});
$('jobs-blocked-go').addEventListener('click', () => {
  showPage('settings');
  showSettingsBlock('diagnostics');
  const box = $('diag-migration-box');
  if (!box) return;
  box.open = true;
  box.scrollIntoView({behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'start'});
  box.querySelector('summary')?.focus({preventScroll: true});
});

function adoptJob(job, {replaces = null, duplicate = false} = {}) {
  if (!job) return;
  jobsReadSequence += 1;   // 还在路上的旧读取作废
  let items = (state.jobs || []).filter(item => item.id !== replaces);
  if (duplicate && items.some(item => item.id === job.id)) {
    items = items.map(item => item.id === job.id ? job : item);
  } else {
    items = items.filter(item => item.id !== job.id);
    items.push(job);
  }
  state.jobs = items;
  state.jobsVersion = -1;   // 以这次返回的条目为准，下一次读取再校正
  renderJobs();
  renderJobState();
  scheduleJobsPoll({fresh: true});
}

/* 马上就能做的，页头已经在显示进度，做完再说结果；要等前面的做完，才说一声还有几项。 */
function announceQueued(result) {
  const ahead = (state.jobs || []).filter(item => jobActive(item) && item.id !== result.job.id).length;
  if (result.duplicate) toast({text: '这项已在队列中'});
  else if (ahead) toast({text: `已加入队列，前面还有 ${number(ahead)} 项`});
}

/* 提交任务：只把被点的按钮置忙，页面其他控件照常可用。 */
async function submitJob(parameters, {button = null, busyText = '正在提交…', replaces = null, onError = null, quiet = false} = {}) {
  return withBusy(button, busyText, async () => {
    try {
      const result = await api('/api/jobs', {kind: parameters.kind, confirmed: true, ...parameters});
      if (!result?.job) throw new Error('任务没有加入队列，请稍后再试。');
      if (quiet) keepJobQuiet(result.job.id);
      adoptJob(result.job, {replaces, duplicate: result.duplicate});
      if (!quiet) announceQueued(result);
      readJobs();
      return result;
    } catch (error) {
      if (error.blocked) {
        state.jobsBlocked = error.message;
        renderJobBlocked();
        renderJobAvailability();
        readJobs();
      }
      onError?.(error);
      toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
      return null;
    }
  });
}

/* 刚提交的多半马上就做完：先勤问几次，还没好再每秒问一次。 */
let jobsPollSoon = 0;
function scheduleJobsPoll({fresh = false} = {}) {
  if (fresh) {
    jobsPollSoon = 8;
    clearTimeout(jobsPollTimer);
    jobsPollTimer = null;
  }
  if (jobsPollTimer) return;
  const soon = jobsPollSoon > 0;
  if (soon) jobsPollSoon -= 1;
  jobsPollTimer = setTimeout(() => {
    jobsPollTimer = null;
    readJobs();
  }, soon ? 150 : 1000);
}

function stopJobsPolling() {
  clearTimeout(jobsPollTimer);
  jobsPollTimer = null;
}

function readJobs({force = false} = {}) {
  const sequence = ++jobsReadSequence;
  return api('/api/jobs').then(result => {
    if (sequence !== jobsReadSequence) return null;
    applyJobs(result, {force});
    return result;
  }).catch(() => {
    if (sequence !== jobsReadSequence) return null;
    // 队列读不到不弹错，打断正在做的事；还有没结束的任务就过一秒再读。
    if (jobsHasActive()) scheduleJobsPoll(); else stopJobsPolling();
    return null;
  });
}

function applyJobs(result, {force = false} = {}) {
  const items = Array.isArray(result?.items) ? result.items : [];
  const version = Number(result?.version);
  const blocked = typeof result?.blocked === 'string' ? result.blocked : '';
  const before = state.jobs || [];
  const beforeStatus = new Map(before.map(job => [job.id, job.status]));
  const blockedChanged = blocked !== state.jobsBlocked;
  const changed = force || version !== state.jobsVersion || blockedChanged || JSON.stringify(items) !== JSON.stringify(before);
  if (!changed) {
    if (jobsHasActive(items)) scheduleJobsPoll(); else stopJobsPolling();
    return;
  }
  const finished = items.filter(job => !jobActive(job)
    && beforeStatus.has(job.id) && JOB_ACTIVE.has(beforeStatus.get(job.id)));
  if (typeof settleAssignments === 'function') settleAssignments(finished);
  state.jobs = items;
  state.jobsVersion = version;
  state.jobsBlocked = blocked;
  rememberUndoneOps();
  renderJobs();
  syncToastReminders();
  renderJobBlocked();
  renderJobState();
  if (blockedChanged) renderJobAvailability();
  if (finished.length) finishJobs(finished);
  if (typeof checkReplacedJobs === 'function') checkReplacedJobs(items);
  if (jobsHasActive(items)) scheduleJobsPoll(); else stopJobsPolling();
}

async function undoJob(job, button = null, reminderSource = null) {
  const resolveCurrent = () => {
    const knownUndone = rememberUndoneOps();
    const base = reminderSource?.job || job;
    const live = (state.jobs || []).find(entry => entry.id === base?.id);
    const target = live || base;
    if (!target) return target;
    const mergedUndone = [...new Set([
      ...(job?.undone_operations || []),
      ...(reminderSource?.job?.undone_operations || []),
      ...(reminderSource?.undoneOps || []),
      ...(live?.undone_operations || []),
      ...(target.operations || []).filter(id => knownUndone.has(id)),
    ])];
    return mergedUndone.length ? {...target, undone_operations: mergedUndone} : target;
  };
  const current = resolveCurrent();
  const ids = jobActiveOperations(current).reverse();
  if (!ids.length) return false;
  const done = await undoOperation(ids, {
    skills: current.skills || [],
    message: current.summary || pastTense(current.message || ''),
    button,
    resolveIds: () => jobActiveOperations(resolveCurrent()).reverse(),
  });
  if (done) renderJobs();
  return done;
}

async function retryJob(job, button = null) {
  await withBusy(button, '正在重试…', async () => {
    try {
      const body = {id: job.id};
      if (job.kind === 'update') {
        const saved = await api('/api/updates/progress?review_id=' + encodeURIComponent(job.review_id));
        if (saved) {
          body.review_id = saved.id;
        } else {
          if (button) button.textContent = '正在重新检查更新…';
          await checkUpdatesForRetry();
          if (!updateState.review) throw new Error('更新检查没有完成，请稍后再试。');
          body.review_id = updateState.review.id;
        }
        if (button) button.textContent = '正在重试…';
      }
      const result = await api('/api/jobs/retry', body);
      if (!result?.job) throw new Error('任务没有重新加入队列，请稍后再试。');
      adoptJob(result.job, {replaces: job.id, duplicate: result.duplicate});
      announceQueued(result);
      readJobs();
    } catch (error) {
      if (error.blocked) {
        state.jobsBlocked = error.message;
        renderJobBlocked();
        renderJobAvailability();
        readJobs();
      }
      toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
    }
  });
}

async function checkUpdatesForRetry() {
  updateState.starting = true;
  renderUpdateBar();
  setTask('updates', {text: '正在准备检查名单…'});
  try {
    showReview(await api('/api/updates/check', {}));
    while (updateState.review?.running) {
      await new Promise(resolve => setTimeout(resolve, 600));
      const progress = await api('/api/updates/progress');
      if (progress) showReview(progress);
    }
  } catch (error) {
    setTask('updates', {error_id: error.error_id, text: error.message, tone: 'error', retry: () => refreshUpdates()});
    throw error;
  } finally {
    updateState.starting = false;
    renderUpdateBar();
  }
}

async function confirmRetryJob(job, button = null) {
  if (!job.preview) {
    toast({text: '这项任务的确认信息已经失效，请重新提交。', tone: 'error', sticky: true});
    return;
  }
  const reasons = [...new Set((job.new_impacts || []).map(impact => impact.reason).filter(Boolean))];
  const ok = await confirmDialog({
    title: '影响有变化，重新确认',
    lines: [job.message || '文件没有改动，请重新核对并确认。', ...reasons],
    groups: jobImpactGroups(job.new_impacts),
    note: '确认后会继续处理这项任务；取消时这项任务保持原样。',
    okText: '确认并继续',
  });
  if (!ok) return;
  await withBusy(button, '正在提交…', async () => {
    try {
      const result = await api('/api/jobs/retry', {id: job.id, seen: job.preview});
      if (!result?.job) throw new Error('任务没有重新加入队列，请稍后再试。');
      adoptJob(result.job, {replaces: job.id, duplicate: result.duplicate});
      announceQueued(result);
      readJobs();
    } catch (error) {
      if (error.blocked) {
        state.jobsBlocked = error.message;
        renderJobBlocked();
        renderJobAvailability();
        readJobs();
      }
      toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
    }
  });
}

async function compareJobConflict(job, button = null) {
  if (!job.review_id) {
    toast({text: '这份安装预览已经失效，请重新读取安装链接。', tone: 'error', sticky: true});
    return;
  }
  await withBusy(button, '正在对比…', async () => {
    openInstall(null);
    $('install-message').textContent = '有同名技能需要先对比，请看下面的差别。';
    const shown = await showIncomingConflicts({conflicts: job.conflicts || []}, job.review_id);
    if (!shown) $('install-message').textContent = '这份安装预览已经失效，请关闭后重新读取安装链接。';
  });
}

async function clearEndedJobs(button) {
  await withBusy(button, '正在清除…', async () => {
    try {
      const result = await api('/api/jobs/clear', {});
      jobsReadSequence += 1;
      applyJobs(result, {force: true});
      readQueue();   // 团队页的安装队列和这里是同一份记录，清理完一起刷新
      toast({text: '已清除结束的任务'});
    } catch (error) {
      toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
    }
  });
}

$('jobs-list').addEventListener('click', event => {
  const detail = event.target.closest('[data-job-update-detail]');
  if (detail) {
    withBusy(detail, '正在打开…', async () => {
      try {
        const review = await api('/api/updates/progress?review_id=' + encodeURIComponent(detail.dataset.jobReview));
        if (review) showReview(review);
        openDetail(detail.dataset.jobUpdateDetail);
      } catch (error) {
        toast({text: error.message, error_id: error.error_id, tone: 'error', sticky: true});
      }
    });
    return;
  }
  const button = event.target.closest('[data-job-action]');
  if (!button) return;
  const job = (state.jobs || []).find(item => item.id === button.dataset.jobId);
  if (!job) return;
  if (button.dataset.jobAction === 'undo') undoJob(job, button);
  else if (button.dataset.jobAction === 'retry') retryJob(job, button);
  else if (button.dataset.jobAction === 'confirm') confirmRetryJob(job, button);
  else if (button.dataset.jobAction === 'compare') compareJobConflict(job, button);
});
$('jobs-clear').addEventListener('click', event => clearEndedJobs(event.currentTarget));

/* 一个包刚加入队列时，记下这一批的条目；等整批结束只提示一次。 */
const packBatches = new Map();

const packBatchToast = (title, count) => `已从团队商店安装「${title}」里的 ${count} 个技能`;

function packBatchReady(batch, jobs) {
  return Boolean(batch) && !(jobs || []).some(job => batch.ids.has(job.id) && jobActive(job));
}

function announcePackBatch(key, jobs) {
  const batch = packBatches.get(key);
  if (!batch || batch.announced || !packBatchReady(batch, jobs)) return '';
  // 全部失败时先不标记，等重试成功后再补一条整包提示。
  if (!batch.installed.size) return '';
  batch.announced = true;
  const text = packBatchToast(batch.title, batch.installed.size);
  toast({text});
  return text;
}

/* 任务从等待或处理中变成结束时，在后台刷新受影响的数据，并提示结果。
   不重画整页，用户正在搜索、筛选、输入的内容都不动。 */
/* 分配做完到重新读完表之间有一秒左右：先按做完的结果更新本地这份，开关不会弹回去又拨过来。 */
function settleAssignments(finished) {
  for (const job of finished) {
    if (job.kind !== 'assignment' || job.status !== 'done') continue;
    for (const {skill, agent, enabled} of job.changes || []) {
      if (!state.saved?.[skill] || state.assignmentIntents.has(skill + '|' + agent)) continue;
      const others = state.saved[skill].filter(id => id !== agent);
      state.saved[skill] = enabled ? [...others, agent].sort() : others;
      setDraft(skill, agent, enabled);
    }
  }
}

function finishJobs(finished) {
  const packKeys = new Set();
  for (const job of finished) {
    const isPack = job.kind === 'team_install' && Boolean(job.pack);
    let batch = isPack ? packBatches.get(job.pack) : null;
    if (isPack && !batch) {
      // 刷新页面后没有记下这一批：用当前还在队列里的同包条目补一份，至少不拆成多条提示。
      batch = {
        ids: new Set((state.jobs || []).filter(item => item.pack === job.pack && (jobActive(item) || item.id === job.id))
          .map(item => item.id)),
        title: job.pack_title || '',
        installed: new Set(),
        announced: false,
      };
      packBatches.set(job.pack, batch);
    }
    if (isPack) {
      batch.ids.add(job.id);
      packKeys.add(job.pack);
      if (job.status === 'done') {
        const names = job.installed?.length ? job.installed : [job.name].filter(Boolean);
        for (const name of names) batch.installed.add(name);
        continue;
      }
    }
    const initialUndone = new Set(job.undone_operations || []);
    const knownUndone = state.undoneOps instanceof Set ? state.undoneOps : null;
    for (const id of job.operations || []) {
      if (knownUndone?.has(id) || (state.logs || []).some(record => record.id === id && record.undone)) {
        initialUndone.add(id);
      }
    }
    if (initialUndone.size && typeof rememberUndoneOps === 'function') rememberUndoneOps(initialUndone);
    const initialJob = initialUndone.size ? {...job, undone_operations: [...initialUndone]} : job;
    const reminderSource = {jobId: job.id, job: initialJob, undoneOps: initialUndone};
    if (job.status === 'done') {
      toast({
        text: job.kind === 'assignment' && typeof namedMessage === 'function'
          ? namedMessage(job.message || '任务已完成', [...new Set((job.changes || []).map(change => change.skill))])
          : pastTense(job.message || '任务已完成'),
        reminder: jobReminderText(initialJob),
        reminderSource,
        slot: job.kind === 'assignment' && job.changes?.length === 1 ? 'switch' : '',
        undo: initialJob.operations?.length && jobUndoAvailable(initialJob)
          ? button => undoJob(reminderSource.job || initialJob, button, reminderSource)
          : null,
      });
    } else if (job.status === 'failed' || job.status === 'attention') {
      const report = typeof buildJobToastReport === 'function' ? buildJobToastReport(job) : null;
      toast({
        text: jobStatusLine(job),
        report,
        reminder: jobReminderText(initialJob),
        reminderSource,
        error_id: job.error_id || report?.errorId || '',
        tone: 'error',
        sticky: true,
      });
    }
  }
  for (const key of packKeys) announcePackBatch(key, state.jobs);
  const updatesFinished = finished.some(job => job.kind === 'update');
  const installed = finished.some(job => ['install', 'github_install'].includes(job.kind) && job.status === 'done');
  (async () => {
    const results = await Promise.allSettled([refreshTable(), refreshLog(), loadCleanup()]);
    if (updatesFinished) await refreshUpdates();
    if (finished.some(job => job.kind === 'team_publish')) {
      forgetCandidates();
      await loadCandidates().catch(() => { forgetCandidates(); });
      await loadStore();
    }
    if (installed && state.table?.llm_configured) startLabels('missing');
    const failed = results.find(result => result.status === 'rejected');
    if (failed) toast({text: '任务结果刷新失败：' + (failed.reason?.message || '请刷新页面后再看。'), error_id: failed.reason?.error_id, tone: 'error', sticky: true});
    // 任务写入期间失败的预览，现在再读一次。
    if (!jobsHasActive() && !assignmentSubmitting && state.assignmentIntents.size) {
      invalidatePreview();
      schedulePreview();
    }
    renderJobs();
  })();
}

/* 底部固定操作栏：只在有事情可做时出现。 */
let actionBarHideTimer = null;

function showActionBar({text, note = '', buttons = [], items = '', extra = ''}) {
  // 收起是延后 200ms 做的；这期间又出现新内容时，取消那次隐藏，别把刚打开的托盘藏掉。
  clearTimeout(actionBarHideTimer);
  actionBarHideTimer = null;
  const bar = $('action-bar');
  const height = bar.classList.contains('is-open') ? bar.offsetHeight : 0;
  $('action-summary').textContent = text;
  $('action-note').textContent = note;
  $('action-note').hidden = !note;
  const box = $('action-buttons');
  const focused = [...box.children].indexOf(document.activeElement);
  const scrolled = $('action-list').scrollTop;
  box.innerHTML = '';
  for (const item of buttons) {
    const button = document.createElement('button');
    button.className = item.kind || 'btn';
    button.textContent = item.label;
    button.disabled = Boolean(item.disabled);
    button.addEventListener('click', () => item.action(button));
    box.append(button);
  }
  $('action-list').innerHTML = items;
  $('action-list').hidden = !items;
  const wasOpen = $('action-extra').querySelector('details')?.open;
  $('action-extra').innerHTML = extra;
  $('action-extra').hidden = !extra;
  if (wasOpen && $('action-extra').querySelector('details')) $('action-extra').querySelector('details').open = true;
  bar.hidden = false;
  bar.inert = false;
  // 内容换了，看到哪儿、焦点在哪个按钮上都不变。
  if (scrolled) $('action-list').scrollTop = scrolled;
  if (focused >= 0) (box.children[focused] || box.lastElementChild)?.focus({preventScroll: true});
  if (height && Math.abs(bar.offsetHeight - height) > 1) {
    play(bar, [{height: `${height}px`, overflow: 'clip'}, {height: `${bar.offsetHeight}px`, overflow: 'clip'}]);
  }
  document.body.classList.add('has-action-bar');
  requestAnimationFrame(() => bar.classList.add('is-open'));
}

function hideActionBar() {
  const bar = $('action-bar');
  bar.classList.remove('is-open');
  document.body.classList.remove('has-action-bar');
  bar.inert = true;   // 收起的路上不能再点到里面的按钮
  clearTimeout(actionBarHideTimer);
  actionBarHideTimer = setTimeout(() => {
    actionBarHideTimer = null;
    if (bar.classList.contains('is-open')) return;
    bar.hidden = true;
    for (const id of ['action-buttons', 'action-list', 'action-extra']) $(id).innerHTML = '';
  }, 200);
}

/* 心跳：看板关掉后立刻告诉用户。
   浏览器会放慢甚至暂停后台标签页的计时，所以每个页面带上自己的编号，关闭时再说一声，
   后台据此判断还有没有页面开着，而不是只看心跳间隔。 */
const pageId = Math.random().toString(36).slice(2);
async function heartbeat() {
  try {
    const response = await fetch('/api/heartbeat?page=' + pageId, {method: 'POST', headers});
    if (!response.ok) throw new Error();
    $('connection').hidden = true;
  } catch {
    $('connection').hidden = false;
  }
}

/* 撤销：刚做完就点的直接撤销；从操作记录里撤销较早的一次（ask）先说清会动到哪些技能，因为撤销本身不能再撤销。
   提交前总是先取最新状态，避免用过期版本号。
   button 是触发这次撤销的那个按钮（提示条上的或操作记录里的），由 runWrite 负责忙碌态。
   返回 false 表示没有撤销。 */
async function undoOperation(id, {skills = [], message = '', button = null, resolveIds = null, ask = false} = {}) {
  const ids = Array.isArray(id) ? id : [id];
  const resolveLatestIds = () => {
    const knownUndone = rememberUndoneOps();
    const raw = typeof resolveIds === 'function' ? resolveIds() : ids;
    const logsById = new Map((state.logs || []).map(record => [record.id, record]));
    return (Array.isArray(raw) ? raw : [raw]).filter(
      opId => opId && !knownUndone.has(opId) && !logsById.get(opId)?.undone
    );
  };
  const ok = !ask || await confirmDialog({
    title: '撤销这次操作',
    lines: [message ? `要撤销的是：${message}` : '会恢复相应的技能内容、分配入口和工具添加的停用设置。'],
    groups: skills.length ? [{label: `这次操作动过 ${skills.length} 个技能`, items: skills.map(name => ({name}))}] : [],
    note: '后来的操作和这次有重叠时，会提示先撤销后来的操作。撤销本身也会记在操作记录里。',
    okText: '撤销',
  });
  if (!ok) return false;
  if (!resolveLatestIds().length) {
    renderJobs();
    syncToastReminders();
    return false;
  }
  const result = await runWrite({
    button,
    busyText: '正在撤销…',
    work: async () => {
      const targetIds = resolveLatestIds();
      if (!targetIds.length) return false;
      const history = targetIds.length > 1 ? await api('/api/log') : [];
      rememberUndoneOps(history.filter(record => record?.undone).map(record => record.id));
      let done = 0;
      try {
        for (const operationId of targetIds) {
          if (!resolveLatestIds().includes(operationId)) continue;
          const table = await api('/api/table');
          // 等待版本号返回期间可能刚收到新的撤销状态，真正提交前再按最新状态过滤一次。
          if (!resolveLatestIds().includes(operationId)) continue;
          await api('/api/undo', {id: operationId, revision: table.revision, confirmed: true});
          rememberUndoneOps([operationId]);
          done++;
        }
      } catch (error) {
        if (done) error.message = `已撤销 ${done} 项，其余尚未撤销：${error.message}`;
        throw error;
      } finally {
        await refreshEverything();
        await refreshUpdates();
      }
      return done > 0;
    },
    success: done => (done ? {text: '已经撤销这次操作'} : null),
  });
  return result === true;
}

/* ==================== 页头与导航：摘要条、页面切换、模式徽标 ==================== */

/* agent 的一切都来自接口：/api/table 给当前表里的 agent（顺序就是显示顺序），
   /api/agents 补齐名字、目录、生效方式、用量和接入建议。页面不认识任何具体 agent。 */
const state = {
  page: 'home',
  writeAllowed: false,
  inventory: null,
  table: null,
  agents: [],
  projects: [],
  projectIndex: new Map(),
  agentsView: null,
  catalog: new Map(),
  skillIndex: new Map(),
  groupIndex: new Map(),
  saved: {},
  draft: {},
  projectSaved: {},
  projectDraft: {},
  pending: null,
  jobs: [],          // 后台任务：技能、清理、更新和团队安装共用一份队列
  jobsVersion: -1,
  jobsBlocked: '',
  undoneOps: new Set(), // 本页会话已确认撤销的操作编号，单调累积
  skillSelected: new Set(),
  assignmentIntents: new Map(), // 只记用户亲手选的改动，依赖始终根据最新状态重算。
  autoAdded: new Map(),   // 「技能|agent」→ 需要它的那个技能（预览的 auto_added）
  detail: null,
  agent: null,
  project: null,
  tab: 'on',
  settingsBlock: 'ai',   // 设置页当前看到的块；地址里记成 settings/<块名>
  chip: '',   // 分组筛选：'' 是全部，UPDATES_CHIP 是“有新版”，其余是分组名
  tag: '',    // 标签筛选，'' 是不筛
  filtersCollapsed: false,
  cleanup: null,
  cleanupTab: 'on',        // 清理页的分段：on 是用在栏，off 是未启用栏
  cleanupSelected: new Set(),
  idleSelected: new Set(),
  cleanupFilters: {agent: '', group: '', tag: '', source: ''},
  logs: [],
  team: null,          // /api/team：有没有连上分享站、我是谁
  store: null,         // /api/team/catalog：团队技能商店的全部卡片；null 是还没读
  storeError: '',
  storeSort: 'latest', // 全部技能的排序：latest / rating / installs
  storeGroup: '',      // 选中的分组；'-' 是没分组
  storeMine: false,    // 只看我上架的
  storeView: 'overview',        // 左侧目录分区：overview / deliverables / docs / packs / skills / github / health
  storeHealthDays: 7,           // 健康排行请求周期：7 / 30
  storeHealthSort: 'attention', // 健康排行请求排序：attention / rework / errors / drift / usage
  storeHealthLoadedDays: null,  // 当前已显示排行数据对应的周期
  storeHealthLoadedSort: null,  // 当前已显示排行数据对应的排序
  storeHealth: null,            // /api/team/health 返回的团队健康排行
  storeHealthLoading: false,    // 是否正在读取健康排行
  storeHealthError: '',         // 健康排行读取失败原因
  storeHealthErrorId: '',       // 健康排行读取失败诊断编号
  storeSpotDeliverable: '',     // 精选总览中当前展示的成品 key
  storeDocCategory: '',         // 分享文档分类筛选：'' 全部 / 分类名 / '-' 未分类
  storeBoardTab: '',            // 双列精选榜右列切换：'' 自动 / rating / latest
  storeGithubFilter: 'all',     // GitHub 热门独立视图筛选：all / installable / installed
  storeGithubCategory: '',      // GitHub 热门用途分类筛选：'' 全部 / 分类名 / '-' 未分类
  storeDetail: null,   // 详情面板里正在看的卡片编号或技能包编号（pack: 开头）
  storeGithubExpanded: false,   // 「GitHub 最近热门」是否展开全部
  queue: null,         // /api/team/queue：安装队列；null 是还没读
};

/* 首页是否正显示着。数据刷新只在首页可见时重画，避免在别的页面做无用功。 */
let homeVisible = false;

/* 编号翻名字：先看接口给的目录（操作记录、已撤下的技能不在当前表里，也从这里兜底），
   再退回表里的名字，都查不到就直接显示编号。 */
function nameOf(id) {
  const key = String(id ?? '');
  return state.catalog.get(key)?.name || state.agents.find(agent => agent.id === key)?.name || key;
}

function indexCatalog(view) {
  state.agentsView = view;
  const catalog = new Map();
  for (const item of [...(view?.managed || []), ...(view?.suggested || []), ...(view?.ignored || [])]) {
    if (item?.id) catalog.set(item.id, item);
  }
  state.catalog = catalog;
}

function homePath() {
  return state.table?.home || state.inventory?.home || '';
}

let homeVariantsCache = {table: undefined, inventory: undefined, list: []};

/* 同一个位置在 macOS 上可能写成 /var/… 也可能写成 /private/var/…，
   两个接口给的 home 写法不一定一样，所以两种都匹配。 */
function homeVariants() {
  const tableHome = state.table?.home;
  const inventoryHome = state.inventory?.home;
  if (homeVariantsCache.table === tableHome && homeVariantsCache.inventory === inventoryHome) {
    return homeVariantsCache.list;
  }
  const variants = new Set();
  for (const home of [tableHome, inventoryHome]) {
    if (!home) continue;
    variants.add(home);
    if (home.startsWith('/private/')) variants.add(home.slice('/private'.length));
    else if (home.startsWith('/var/') || home.startsWith('/tmp/')) variants.add('/private' + home);
  }
  const list = [...variants].sort((a, b) => b.length - a.length);
  homeVariantsCache = {table: tableHome, inventory: inventoryHome, list};
  return list;
}

/* 技能目录在接口里是相对 home 的，先拼上 home 再缩写成 ~/…。
   Text 结尾的是没转义的纯文字（放进 data-hint 这类属性里用），Label 结尾的可以直接放进 HTML。 */
const rootsText = roots => (roots || []).map(root => pathText(homePath() + '/' + root)).join('、');
const rootsLabel = roots => escape(rootsText(roots));

function pathText(path) {
  const text = String(path ?? '');
  for (const home of homeVariants()) {
    if (text === home) return '~';
    if (text.startsWith(home + '/')) return '~' + text.slice(home.length);
  }
  return text;
}
const pathLabel = path => escape(pathText(path));

const number = value => Number(value || 0).toLocaleString('zh-CN');

/* Token 数：不到 1000 写原数，之后写成 7.2k、12k。 */
const tokenText = value => {
  const n = Math.round(Number(value || 0));
  return n < 1000 ? String(n) : `${(n / 1000).toFixed(1).replace(/\.0$/, '')}k`;
};

/* 技能的中文名来自本机整理结果（labels.json），没写的就用原名。
   nameHtml 把原名用小号灰字跟在中文名后面，方便和 agent 里看到的名字对上。 */
const titleOf = name => state.skillIndex.get(name)?.title || name;

function nameHtml(name) {
  const title = state.skillIndex.get(name)?.title;
  return title ? `${escape(title)} <span class="skill-id">${escape(name)}</span>` : escape(name);
}

/* 原始时间格式换成大白话日期；跨年才写年份。 */
function friendlyDate(value) {
  if (!value) return '';
  const time = Date.parse(value);
  if (Number.isNaN(time)) return String(value);
  const date = new Date(time);
  const text = `${date.getMonth() + 1} 月 ${date.getDate()} 日`;
  return date.getFullYear() === new Date().getFullYear() ? text : `${date.getFullYear()} 年 ${text}`;
}

/* 地址里记着当前页和分区，刷新时仍从首页开始。 */
function rememberPlace() {
  const place = state.page === 'skills' && state.project ? `skills/project/${state.project}`
    : state.page === 'skills' && state.agent ? `skills/${state.agent}`
    : state.page === 'settings' ? `settings/${state.settingsBlock}`
    : state.page;
  history.replaceState(null, '', location.pathname + location.search + '#' + place);
}

function showPage(page, teamReady) {
  if (page !== state.page && typeof justToggled === 'object') justToggled.names.clear();
  // 导航先动、先量：这时整页还没换，只需要重排导航这一小块。
  for (const button of document.querySelectorAll('.nav-item')) {
    if (button.dataset.page === page) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  }
  glideSelection(document.querySelector('.nav'));
  enterPage(state.page, page);
  state.page = page;
  if (page !== 'team') stopGithubDigestPolling();
  homeVisible = page === 'home';
  globalThis.SPPixel?.page(page);
  rememberPlace();
  for (const section of document.querySelectorAll('.page-section')) {
    section.hidden = section.id !== 'page-' + page;
  }
  if (page === 'cleanup') { renderCleanup(); loadCleanup(); }
  if (page === 'plugins') refreshPlugins();
  if (page === 'settings') renderSettings();
  if (page === 'tools') enterTools();
  if (page === 'home') {
    renderHome({animate: homeIntroPlayed ? 'none' : 'intro'});
    // 打开、刷新或回到首页都顺便问一次新版，后台会按时间间隔去重。
    autoCheckProgram();
  } else {
    homeHideTip();
  }
  renderActionBar();
  window.scrollTo({top: 0, behavior: 'auto'});
  if (page === 'skills') {
    if (typeof skillsDirty !== 'undefined' && skillsDirty && typeof renderSkillTable === 'function') renderSkillTable();
    scheduleFilterRailFit();
  }
  if (page === 'team') return enterTeam(teamReady);
}

/* 翻页：导航里往右的页面从右边进来，往左的从左边进来。
   新页面里本来就有的横幅、名单跟着整页一起出现，不各自再动一次。 */
function enterPage(from, to) {
  const order = [...document.querySelectorAll('.nav-item')].map(button => button.dataset.page);
  const main = document.querySelector('main');
  $('page-' + to).style.setProperty('--enter-from', `${Math.sign(order.indexOf(to) - order.indexOf(from)) * 14}px`);
  if (from === to) return;
  main.classList.add('is-entering');
  requestAnimationFrame(() => requestAnimationFrame(() => main.classList.remove('is-entering')));
}

/* 跳到某一页；设置页还可以点名去哪一块（data-goto="settings/agents"）。 */
function gotoPlace(place) {
  const [page, block] = String(place).split('/');
  if (page === 'settings') {
    showPage('settings');
    showSettingsBlock(SETTINGS_BLOCKS.includes(block) ? block : state.settingsBlock);
    return;
  }
  showPage(page);
}

/* ==================== 设置页：左边一列目录，右边六块连在一起（用户选的 B 版） ==================== */

const SETTINGS_BLOCKS = ['ai', 'agents', 'share', 'team', 'look', 'log', 'diagnostics', 'version'];
const prefersReducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
matchMedia('(prefers-reduced-motion: reduce)').addEventListener('change', event => {
  if (event.matches) {
    for (const animation of document.getAnimations()) if (!(animation instanceof CSSAnimation || animation instanceof CSSTransition)) animation.finish();
  }
});

function highlightSettingsBlock(name) {
  for (const button of document.querySelectorAll('#settings-nav [data-block]')) {
    if (button.dataset.block === name) button.setAttribute('aria-current', 'true');
    else button.removeAttribute('aria-current');
  }
  glideSelection($('settings-nav'));
}

/* 当前看到的块：标题线（约 140px）以上、离它最近的那一块。
   滚到页面底部时，最后一块还没到标题线，但已经全在眼前了，所以直接算最后一块。 */
function currentSettingsBlock() {
  const blocks = [...document.querySelectorAll('.settings-main > .set-block')];
  const doc = document.documentElement;
  const main = document.querySelector('.settings-main');
  const framed = main.scrollHeight > main.clientHeight + 4;   // 大窗口里右边自己滚，小窗口里整页滚
  const atEnd = framed ? main.scrollTop + main.clientHeight >= main.scrollHeight - 4
    : innerHeight + scrollY >= Math.max(doc.scrollHeight, document.body.scrollHeight) - 4;
  if (atEnd) return blocks[blocks.length - 1].dataset.block;
  const line = framed ? main.getBoundingClientRect().top + 100 : 140;
  let found = blocks[0].dataset.block;
  for (const block of blocks) if (block.getBoundingClientRect().top <= line) found = block.dataset.block;
  return found;
}

let settingsScrollTarget = null;
let settingsSettleTimer = null;
let settingsSpyQueued = false;

/* 点目录滚过去以后，等滚动完全停下来再按真实位置定一次高亮；
   这一段路途中先不跟，免得高亮在中间那几块之间闪来闪去。 */
function armSettingsSettle() {
  clearTimeout(settingsSettleTimer);
  settingsSettleTimer = setTimeout(() => {
    settingsScrollTarget = null;
    trackSettingsBlock();
  }, 200);
}

function trackSettingsBlock() {
  if (state.page !== 'settings') return;
  if (settingsScrollTarget) { armSettingsSettle(); return; }
  const name = currentSettingsBlock();
  if (name === state.settingsBlock) return;
  state.settingsBlock = name;
  highlightSettingsBlock(name);
  rememberPlace();
  if (name === 'diagnostics' && !state.inventory) refreshInventory();
}

function showSettingsBlock(name, {scroll = true} = {}) {
  if (!SETTINGS_BLOCKS.includes(name)) return;
  state.settingsBlock = name;
  highlightSettingsBlock(name);
  if (name === 'diagnostics' && !state.inventory) refreshInventory();
  if (state.page === 'settings') rememberPlace();
  if (!scroll) return;
  const block = document.querySelector(`.settings-main > .set-block[data-block="${name}"]`);
  if (!block) return;
  settingsScrollTarget = name;
  block.scrollIntoView({behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'start'});
  armSettingsSettle();
}

/* 进设置页先刷新常用内容，详细诊断在实际进入时读取。 */
function renderSettings() {
  renderConfigExport();
  renderAgents();
  refreshSettings();
  refreshTeam();
  renderLook();
  refreshProgramUpdate();
  refreshLog();
  renderDiagnostics();
  if (state.settingsBlock === 'diagnostics' && !state.inventory) refreshInventory();
  renderMigrationStatus();
  highlightSettingsBlock(state.settingsBlock);
}

/* 节日装扮（设置页）和小宠物开关（团队页）：选项随页面一起送来；点一下立刻生效，再存到本机。 */
const look = {festival: document.documentElement.dataset.festivalChoice, pets: document.documentElement.dataset.pets};
const FESTIVAL_NOTES = {
  auto: '圣诞装扮每年 12 月 18 日到 26 日自动换上，过后自动换回。',
  christmas: '一直保持圣诞装扮，直到改回「自动」或「关闭」。',
  off: '过节时也保持平常的样子。',
};

function renderLook() {
  for (const button of $('festival-tabs').querySelectorAll('.seg')) {
    button.setAttribute('aria-pressed', String(button.dataset.festivalChoice === look.festival));
  }
  $('festival-note').textContent = FESTIVAL_NOTES[look.festival];
  $('look-readonly').hidden = state.table?.write_allowed !== false;
  glideSelection($('festival-tabs'));
}

function renderPets() {
  $('pets-switch').setAttribute('aria-checked', String(look.pets === 'on'));
}

async function pickLook(name, value) {
  const before = look[name];
  if (value === before) return;
  const show = choice => { look[name] = choice; globalThis.SPPixel?.[name](choice); (name === 'pets' ? renderPets : renderLook)(); };
  show(value);
  if (state.table?.write_allowed === false) return;
  try {
    await api('/api/settings/look', {[name]: value});
  } catch (error) {
    if (look[name] === value) show(before);
    toast({error_id: error.error_id, text: `这项设置没有保存：${error.message}`, tone: 'error'});
  }
}

$('festival-tabs').addEventListener('click', event => {
  const button = event.target.closest('.seg');
  if (button) pickLook('festival', button.dataset.festivalChoice);
});
$('pets-switch').addEventListener('click', () => pickLook('pets', look.pets === 'on' ? 'off' : 'on'));
renderPets();

$('settings-nav').addEventListener('click', event => {
  const button = event.target.closest('[data-block]');
  if (button) showSettingsBlock(button.dataset.block);
});

addEventListener('scroll', () => {
  if (settingsSpyQueued) return;
  settingsSpyQueued = true;
  requestAnimationFrame(() => { settingsSpyQueued = false; trackSettingsBlock(); });
}, {passive: true, capture: true});
addEventListener('resize', trackSettingsBlock);

document.querySelector('.nav').addEventListener('click', event => {
  const button = event.target.closest('.nav-item');
  if (button) showPage(button.dataset.page);
});

const pluginView = {agent: null, data: null, request: 0, picked: new Map(), openSkills: new Set(), shown: '', tab: 'all'};
const PLUGIN_SCOPE_HINT = '插件由原 Agent 管理，Skill Pilot 仅做只读盘点，不会修改插件目录或原 Agent 配置；如果插件技能与 Skill Pilot 管理的本地技能重名，可在此一键撤下本地版。';
const PLUGIN_TOKEN_HINT = 'Token 按插件技能的名称和说明估算，合计只计入单次对话可自动调用的技能。';

function pluginAgentColor(id, index = 0) {
  if (state.agents.some(agent => agent.id === id)) return agentColor(id);
  return AGENT_COLORS[index % AGENT_COLORS.length];
}

const pluginSwatch = (id, index = 0) => `<span class="swatch" data-agent="${escape(id)}" style="--c:${pluginAgentColor(id, index)}" aria-hidden="true"></span>`;

function pluginAgentTokens(agent) {
  return (agent?.plugins || []).reduce((sum, plugin) => sum + (plugin.description_tokens || 0), 0);
}

function pluginLoadMax(agents) {
  const top = Math.max(2000, ...(agents || []).map(pluginAgentTokens));
  return Math.ceil(top / 2000) * 2000;
}

function pluginLoadHtml(agent, index, max, big = false) {
  const total = pluginAgentTokens(agent);
  if (!total) return '';
  const pct = value => `${(value / max * 100).toFixed(2)}%`;
  const segs = (agent.plugins || [])
    .filter(plugin => (plugin.description_tokens || 0) > 0)
    .sort((a, b) => b.description_tokens - a.description_tokens)
    .map(plugin => `<span class="load-seg" style="width:${pct(plugin.description_tokens)}" title="${escape(plugin.name)}：${tokenText(plugin.description_tokens)} Token"></span>`)
    .join('');
  const ticks = [];
  for (let at = 5000; at < max; at += 5000) ticks.push(`<i style="left:${pct(at)}"></i>`);
  return `<div class="load${big ? ' load-big' : ''}" style="--c:${pluginAgentColor(agent.id, index)}">
    <div class="load-track" role="img" aria-label="插件占用约 ${tokenText(total)} Token">${segs}<span class="load-ticks">${ticks.join('')}</span></div>
    <span class="load-text"${big ? '' : ` title="${escape(PLUGIN_TOKEN_HINT)}"`}>${big ? '单次对话插件占用约' : '占用约'} <b>${tokenText(total)} Token</b>${big ? hint(PLUGIN_TOKEN_HINT) : ''}</span>
  </div>`;
}

function filterPlugins(agent, tab, query) {
  const plugins = agent?.plugins || [];
  const inTab = plugins.filter(plugin => {
    if (tab === 'with-skills') return plugin.skill_count > 0;
    if (tab === 'duplicates') return plugin.duplicate_count > 0;
    return true;
  });
  if (!query) return inTab.map(plugin => ({plugin, skills: plugin.skills}));
  const entries = [];
  for (const plugin of inTab) {
    if ([plugin.name, plugin.title, plugin.summary].some(text => (text || '').toLowerCase().includes(query))) {
      entries.push({plugin, skills: plugin.skills});
      continue;
    }
    const matched = (plugin.skills || []).filter(skill =>
      (skill.name || '').toLowerCase().includes(query) || (skill.description || '').toLowerCase().includes(query));
    if (matched.length) entries.push({plugin, skills: matched});
  }
  return entries;
}

/* 带技能的在前，占用多的更靠前；不带技能的按用途收在下面。 */
function pluginGroups(entries) {
  const title = entry => entry.plugin.title || entry.plugin.name;
  const sorted = [...entries].sort((a, b) => (b.plugin.description_tokens || 0) - (a.plugin.description_tokens || 0)
    || b.plugin.skill_count - a.plugin.skill_count || title(a).localeCompare(title(b), 'zh'));
  const bare = sorted.filter(entry => !entry.plugin.skill_count);
  return [
    ['带技能', sorted.filter(entry => entry.plugin.skill_count)],
    ['连接服务', bare.filter(entry => entry.plugin.service)],
    ['其他工具', bare.filter(entry => !entry.plugin.service)],
  ].filter(([, items]) => items.length);
}

function pluginItemHtml(entry, picked) {
  const {plugin} = entry;
  const tokens = plugin.description_tokens ? `约 ${tokenText(plugin.description_tokens)} Token` : '仅手动调用';
  return `<button type="button" class="plugin-item${plugin.skill_count ? '' : ' is-empty'}${plugin.duplicate_count ? ' has-dup' : ''}"
    data-plugin="${escape(plugin.name)}" aria-current="${plugin === picked}">
    <span class="plugin-name">${escape(plugin.title || plugin.name)}</span>
    ${plugin.skill_count ? `<span class="plugin-item-meta"><span>${number(plugin.skill_count)} 个技能</span><span>${tokens}</span></span>` : ''}
    ${plugin.duplicate_count ? `<span class="tag tag-warn">${number(plugin.duplicate_count)} 个与本地重名</span>` : ''}
  </button>`;
}

function pluginDetailHtml(entry, agent, agents, locked) {
  const {plugin, skills} = entry;
  const title = plugin.title || plugin.name;
  const others = agents.filter(item => item !== agent && item.plugins.some(other => other.name === plugin.name));
  const count = skills.length === plugin.skill_count ? `${number(plugin.skill_count)} 个技能` : `${number(plugin.skill_count)} 个技能中找到 ${number(skills.length)} 个`;
  const facts = plugin.skill_count
    ? `${count} · ${plugin.description_tokens ? `单次对话约 ${tokenText(plugin.description_tokens)} Token` : '仅手动调用，平时不占 Token'}`
    : plugin.service ? '用来连接账号或服务，不带技能' : '给 Agent 提供工具，不带技能';
  return `<header class="plugin-detail-head">
      <h3 id="plugin-detail-title">${escape(title)}${title.toLowerCase().replace(/[\s_]+/g, '-') === plugin.name.toLowerCase() ? '' : `<small>${escape(plugin.name)}</small>`}</h3>
      ${plugin.summary ? `<p class="plugin-summary">${escape(plugin.summary)}</p>` : ''}
      <p class="plugin-facts">${facts}</p>
      ${others.length ? `<p class="plugin-also"><span>也装在</span>${others.map(item => `<button type="button" class="btn btn-small" data-plugin-jump="${escape(item.id)}"
        title="查看 ${escape(item.name)} 里的这个插件">${pluginSwatch(item.id, agents.indexOf(item))}${escape(item.name)}</button>`).join('')}</p>` : ''}
    </header>
    ${skills.length ? `<div class="plugin-skills">${skills.map(skill => {
      const pending = skill.local_duplicate && !assignedAfter(skill.name, agent.id);
      const busy = skill.local_duplicate && assignmentJobAt(skill.name, agent.id);
      const key = `${agent.id}|${plugin.name}|${skill.name}`;
      const open = pluginView.openSkills.has(key);
      return `<div class="plugin-skill-row${pending ? ' is-pending' : ''}${busy ? ' is-job' : ''}">
        <div class="skill-cell">
          <div class="plugin-skill-head">
            <strong class="plugin-skill-name">${escape(skill.name)}</strong>
            ${skill.manual_only ? '<span class="flag">仅手动调用</span>' : ''}
            ${skill.local_duplicate ? '<span class="tag tag-warn">与本地技能重名</span>' : ''}
          </div>
          <span class="plugin-skill-desc">${escape(skill.description || '暂无说明')}</span>
          <button type="button" class="link-btn plugin-skill-more" data-plugin-skill="${escape(key)}" aria-expanded="${open}" aria-label="${escape(skill.name)} 的完整说明">${open ? '收起' : '看全文'}</button>
          ${busy ? '<span class="row-note is-job">处理中：正在撤下本地版</span>' : pending && pluginView.data.write_allowed && state.table ? '<span class="row-note is-pending">待应用：即将撤下本地版（保留本地文件）</span>' : ''}
        </div>
        <div class="plugin-skill-end">
          ${skill.manual_only ? '' : `<span class="meta num">约 ${tokenText(skill.description_tokens)} Token</span>`}
          ${skill.local_duplicate ? `<button class="btn btn-small" type="button" data-plugin-remove="${escape(skill.name)}"
            ${locked || pending || busy ? 'disabled' : ''}>${busy ? '处理中' : pending && pluginView.data.write_allowed && state.table ? '待应用' : '撤下本地版'}</button>` : ''}
        </div>
      </div>`;
    }).join('')}</div>` : ''}`;
}

/* 说明本来就不到两行的，不用给「看全文」。 */
function fitPluginSkills() {
  const measured = [...$('plugin-detail').querySelectorAll('.plugin-skill-more')].map(button => {
    const text = button.previousElementSibling;
    return [button, button.getAttribute('aria-expanded') !== 'true' && text.scrollHeight <= text.clientHeight + 1];
  });
  for (const [button, fits] of measured) button.hidden = fits;
}
addEventListener('resize', () => { if (state.page === 'plugins') fitPluginSkills(); });

function renderPlugins() {
  if (!pluginView.data) return;
  const agents = pluginView.data.agents || [];
  let agentIndex = agents.findIndex(item => item.id === pluginView.agent);
  // 没挑过时，先看有重名要处理的，再看装了插件的，别一进来就是空的。
  if (agentIndex < 0) agentIndex = agents.findIndex(item => item.duplicate_count);
  if (agentIndex < 0) agentIndex = agents.findIndex(item => item.plugins.length);
  if (agentIndex < 0) agentIndex = 0;
  const agent = agents[agentIndex] || null;
  pluginView.agent = agent?.id || null;
  // 一个插件都没有时，搜索、页签和计数都用不上。
  const bare = !agent?.plugins.length;
  document.querySelector('#page-plugins .toolbar').classList.toggle('is-bare', bare);
  document.querySelector('.plugin-results .skills-results-head').hidden = bare;
  const focused = ['plugin', 'pluginSkill', 'pluginRemove'].map(key => [key, document.activeElement?.closest?.('.plugin-split') && document.activeElement.dataset[key]]).find(([, value]) => value);
  const max = pluginLoadMax(agents);
  const rail = $('plugin-agents');
  if (agents.length) {
    renderButtons(rail, agents.map((item, idx) => `<button type="button" class="rail-item"
      data-plugin-agent="${escape(item.id)}" aria-current="${item === agent}">
      <span class="rail-name"><span>${pluginSwatch(item.id, idx)}${escape(item.name)}</span><small>${number(item.plugin_count)} 个</small></span>
      ${pluginLoadHtml(item, idx, max, false)}
      ${item.duplicate_count ? `<span class="plugin-rail-dup">${number(item.duplicate_count)} 个重名</span>` : ''}
    </button>`).join(''), 'data-plugin-agent');
  } else {
    rail.innerHTML = '<p class="item-note">暂无可查看的 Agent</p>';
  }
  if (!agent) {
    $('plugin-head').innerHTML = '';
    $('plugin-tabs').innerHTML = '';
    $('plugin-clear-filters').hidden = true;
    $('plugin-detail').hidden = true;
    $('plugin-result-title').textContent = '全部插件';
    $('plugin-result-count').textContent = '0 个插件';
    $('plugin-list').innerHTML = `<div class="empty">${emptyInner('plugins', '接入 Agent 后，即可在这里查看它的插件。')}</div>`;
    return;
  }
  const facts = [
    `${number(agent.plugin_count)} 个插件`,
    `${number(agent.skill_count)} 个技能`,
    agent.duplicate_count ? `${number(agent.duplicate_count)} 个重名` : '',
  ].filter(Boolean).join(' · ');
  globalThis.SPPixel?.terrain('plugins', agent.id);
  $('plugin-head').innerHTML = `<h2>${pluginSwatch(agent.id, agentIndex)}${escape(agent.name)}</h2>
    <p><span>${escape(facts)}</span><span class="agent-share">在原 Agent 里安装或开关插件${hint(PLUGIN_SCOPE_HINT)}</span></p>
    ${pluginLoadHtml(agent, agentIndex, max, true)}`;

  const nAll = agent.plugins.length;
  const nWithSkills = agent.plugins.filter(plugin => plugin.skill_count > 0).length;
  const nDuplicates = agent.plugins.filter(plugin => plugin.duplicate_count > 0).length;
  if (!nDuplicates && pluginView.tab === 'duplicates') pluginView.tab = 'all';
  renderButtons($('plugin-tabs'), `<button type="button" class="seg" data-plugin-tab="all" aria-pressed="${pluginView.tab === 'all'}">全部<span class="n">${number(nAll)}</span></button>
    <button type="button" class="seg" data-plugin-tab="with-skills" aria-pressed="${pluginView.tab === 'with-skills'}">含技能<span class="n">${number(nWithSkills)}</span></button>
    ${nDuplicates ? `<button type="button" class="seg" data-plugin-tab="duplicates" aria-pressed="${pluginView.tab === 'duplicates'}">有重名<span class="n">${number(nDuplicates)}</span></button>` : ''}`, 'data-plugin-tab');
  $('plugin-search').placeholder = `搜索 ${agent.name} 的插件或技能`;

  swapContent($('plugin-list'), `${agent.id}|${pluginView.tab}`);
  const query = $('plugin-search').value.trim().toLowerCase();
  const entries = filterPlugins(agent, pluginView.tab, query);
  const tabTitle = pluginView.tab === 'with-skills' ? '含技能插件' : pluginView.tab === 'duplicates' ? '有重名插件' : '全部插件';
  $('plugin-result-title').textContent = query ? `${tabTitle} · 搜索结果` : tabTitle;
  $('plugin-clear-filters').hidden = pluginView.tab === 'all' && !query;
  const shownSkills = entries.reduce((sum, entry) => sum + entry.skills.length, 0);
  $('plugin-result-count').textContent = `${number(entries.length)} 个插件 · ${number(shownSkills)} 个技能`;

  if (!agent.plugins.length) {
    $('plugin-detail').hidden = true;
    $('plugin-list').innerHTML = `<div class="empty">${emptyInner('plugins', `${agent.name} 暂无可查看的插件`)}</div>`;
    return;
  }
  if (!entries.length) {
    $('plugin-detail').hidden = true;
    $('plugin-list').innerHTML = `<div class="empty">${emptyInner(query ? 'search' : 'plugins',
      query ? '未找到匹配的插件或技能' : '当前筛选下暂无插件',
      '<button class="link-btn" type="button" data-plugin-reset="1">查看全部插件</button>')}</div>`;
    return;
  }
  const locked = !pluginView.data.write_allowed || !state.table?.write_allowed || writeBusy || jobsBlocked();
  const groups = pluginGroups(entries);
  // 上次看的还在名单里就接着看，否则看排在最前的；有重名时先看有重名的。
  const ordered = groups.flatMap(([, items]) => items);
  const picked = ordered.find(entry => entry.plugin.name === pluginView.picked.get(agent.id))
    || ordered.find(entry => entry.plugin.duplicate_count) || ordered[0];
  $('plugin-list').innerHTML = groups.map(([name, items]) => `<h4 class="plugin-group">${name}<span>${number(items.length)}</span></h4>
    ${items.map(entry => pluginItemHtml(entry, picked.plugin)).join('')}`).join('');
  const detail = $('plugin-detail');
  detail.hidden = false;
  detail.innerHTML = pluginDetailHtml(picked, agent, agents, locked);
  const shown = `${agent.id}|${picked.plugin.name}`;
  if (pluginView.shown !== shown) detail.scrollTop = 0;
  pluginView.shown = shown;
  fitPluginSkills();
  if (focused) {
    const [key, value] = focused;
    const again = [...document.querySelectorAll('.plugin-split button')].find(button => button.dataset[key] === value);
    again?.focus({preventScroll: true});
  }
}

async function refreshPlugins() {
  const request = ++pluginView.request;
  if (pluginView.data) renderPlugins();
  else $('plugin-list').innerHTML = '<div class="empty">正在读取插件…</div>';
  try {
    const data = await api('/api/plugins');
    if (request !== pluginView.request) return;
    pluginView.data = data;
    renderPlugins();
  } catch (error) {
    if (request !== pluginView.request) return;
    pluginView.data = null;
    $('plugin-agents').replaceChildren();
    $('plugin-head').replaceChildren();
    $('plugin-tabs').replaceChildren();
    $('plugin-detail').hidden = true;
    $('plugin-clear-filters').hidden = true;
    $('plugin-list').innerHTML = '<div class="empty">没能读取插件。</div>';
    toast({error_id: error.error_id, text: error.message, tone: 'error'});
  }
}

$('plugin-agents').addEventListener('click', event => {
  const button = event.target.closest('[data-plugin-agent]');
  if (!button) return;
  pluginView.agent = button.dataset.pluginAgent;
  renderPlugins();
});

$('plugin-tabs').addEventListener('click', event => {
  const button = event.target.closest('[data-plugin-tab]');
  if (!button) return;
  pluginView.tab = button.dataset.pluginTab;
  renderPlugins();
});

debounceInput($('plugin-search'), renderPlugins);

$('plugin-clear-filters').addEventListener('click', () => {
  pluginView.tab = 'all';
  $('plugin-search').value = '';
  renderPlugins();
  $('plugin-search').focus({preventScroll: true});
});

$('plugin-refresh').addEventListener('click', event => withBusy(event.currentTarget, '', () => refreshPlugins()));

$('plugin-list').addEventListener('click', event => {
  if (event.target.closest('[data-plugin-reset]')) {
    pluginView.tab = 'all';
    $('plugin-search').value = '';
    renderPlugins();
    $('plugin-search').focus({preventScroll: true});
    return;
  }
  const item = event.target.closest('[data-plugin]');
  if (!item) return;
  pluginView.picked.set(pluginView.agent, item.dataset.plugin);
  renderPlugins();
  // 窄窗口里详情排在名单下面，点了就带过去。
  if ($('plugin-detail').offsetTop > $('plugin-list').offsetTop + 40) $('plugin-detail').scrollIntoView({behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'start'});
});

$('plugin-detail').addEventListener('click', event => {
  const jump = event.target.closest('[data-plugin-jump]');
  if (jump) {
    const name = pluginView.shown.slice(pluginView.agent.length + 1);
    pluginView.agent = jump.dataset.pluginJump;
    pluginView.picked.set(pluginView.agent, name);
    pluginView.tab = 'all';
    $('plugin-search').value = '';
    renderPlugins();
    const item = $('plugin-list').querySelector('[aria-current="true"]');
    item?.focus({preventScroll: true});
    item?.scrollIntoView({block: 'nearest'});
    return;
  }
  const more = event.target.closest('[data-plugin-skill]');
  if (more) {
    const key = more.dataset.pluginSkill;
    if (!pluginView.openSkills.delete(key)) pluginView.openSkills.add(key);
    const open = pluginView.openSkills.has(key);
    more.setAttribute('aria-expanded', open);
    more.textContent = open ? '收起' : '看全文';
    return;
  }
  const button = event.target.closest('[data-plugin-remove]');
  if (!button || button.disabled || !pluginView.data?.write_allowed || jobsBlocked()) return;
  if (changeAssignments([button.dataset.pluginRemove], pluginView.agent, false, {localDuplicate: true})) {
    $('action-summary').tabIndex = -1;
    $('action-summary').focus();
  }
});

function renderActionBar() {
  if (state.page === 'skills' || state.page === 'plugins') return renderSkillsActionBar();
  if (state.page === 'cleanup') return renderCleanupActionBar();
  return hideActionBar();
}

/* ==================== 技能页：左边选 agent，右边是它的技能，改动先进底部托盘 ==================== */

const PREVIEW_DEBOUNCE_MS = 100;
// 核对正常很快结束。到点仍没有结果就停下来，避免「应用更改」一直灰着。
const PREVIEW_TIMEOUT_MS = 30000;
let previewBusy = false;
let previewSequence = 0;
let previewProblem = null;
let previewController = null;
let assignmentSubmitting = false;   // 提交分配任务期间不让托盘再改，避免提交的不是眼前这份
let submittingAssignmentKeys = new Set();   // 只锁这次正在提交的那几处开关
let previewTimer = null;

/* agent 的颜色：认得的用它自己的颜色，其他的按表里的顺序从一组颜色里取；全页同一个 agent 用同一种颜色。 */
const AGENT_COLORS = ['#7A59D6', '#0F7C6E', '#B0346B', '#93650A', '#3D7A1F', '#C04040', '#5B6B85', '#2F5BD3'];
const agentColorCache = new WeakMap();
function agentColor(id) {
  let map = agentColorCache.get(state.agents);
  if (!map) {
    map = new Map();
    for (let i = 0; i < state.agents.length; i++) {
      map.set(state.agents[i].id, globalThis.SPPixel?.brand(state.agents[i]) || AGENT_COLORS[i % AGENT_COLORS.length]);
    }
    agentColorCache.set(state.agents, map);
    globalThis.SPPixel?.agents(state.agents.map(agent => ({id: agent.id, name: agent.name, color: map.get(agent.id)})));
  }
  return map.get(id) || AGENT_COLORS[state.agents.length % AGENT_COLORS.length];
}
const swatch = id => `<span class="swatch" data-agent="${escape(id)}" style="--c:${agentColor(id)}" aria-hidden="true"></span>`;

function currentAgent() {
  return state.agents.find(agent => agent.id === state.agent) || state.agents[0] || null;
}

function currentProject() {
  return state.project ? (state.projectIndex.get(state.project) || null) : null;
}

function projectNameOf(id) {
  const key = String(id ?? '');
  return state.projectIndex.get(key)?.name || key;
}

const projectAssignedNow = (name, projectId) => (state.projectSaved[name] || []).includes(projectId);
const projectAssignedAfter = (name, projectId) => (state.projectDraft[name] || []).includes(projectId);

function projectLoad(projectId) {
  let countNow = 0, countAfter = 0, tokensNow = 0, tokensAfter = 0;
  for (const skill of state.table?.skills || []) {
    const cost = skill.description_tokens || 0;
    if (projectAssignedNow(skill.name, projectId)) { countNow++; tokensNow += cost; }
    if (projectAssignedAfter(skill.name, projectId)) { countAfter++; tokensAfter += cost; }
  }
  return {countNow, countAfter, tokensNow, tokensAfter};
}

function projectDifferentCopies(project) {
  return (project?.copies || []).filter(c => c.state === 'different');
}

function projectManageableCopies(project) {
  return (project?.copies || []).filter(c => c.state === 'different' || c.state === 'identical' || c.state === 'project_only');
}

/* 在当前这一栏里刚拨过开关的技能。 */
const justToggled = {view: '', names: new Set()};

const groupOf = name => state.groupIndex.get(name) || '未分组';

/* 搜索：名字、中文名、一句话、说明（含中文翻译）、标签里有就算。query 已转小写。 */
const matchesQuery = (skill, query) => !query || [skill.name, skill.title, skill.summary, skill.description, skill.description_zh, ...(skill.tags || [])]
  .some(text => (text || '').toLowerCase().includes(query)) || matchesLoosely(skill, query);

/* 连着写的词没有原样出现时，再拆开找：「拆视频」能找到「爆款视频拆解」，「做图」能找到「做图与品牌」这一组。
   只看名字、一句话、标签和分组，不看长说明，免得什么都能搜到。 */
function matchesLoosely(skill, query) {
  const parts = query.match(/[\u4e00-\u9fff]|[^\s\u4e00-\u9fff]+/g) || [];
  if (parts.length < 2) return false;
  const text = [skill.name, skill.title, skill.summary, ...(skill.tags || []), state.groupIndex?.get(skill.name)]
    .filter(Boolean).join(' ').toLowerCase();
  return parts.every(part => text.includes(part));
}
const assignedNow = (name, agentId) => (state.saved[name] || []).includes(agentId);
const assignedAfter = (name, agentId) => (state.draft[name] || []).includes(agentId);

let draftVersion = 0;
let agentLoadsCache = {table: null, agents: null, saved: null, draft: null, version: -1, loads: null, max: 2000};

/* 一次遍历算出全部 agent 的 Token 占用，供左栏、标题区和首页共用。 */
function allAgentLoads() {
  if (agentLoadsCache.table === state.table && agentLoadsCache.agents === state.agents
      && agentLoadsCache.saved === state.saved && agentLoadsCache.draft === state.draft
      && agentLoadsCache.version === draftVersion && agentLoadsCache.loads) {
    return agentLoadsCache;
  }
  const loads = {};
  for (const agent of state.agents) {
    loads[agent.id] = {groups: new Map(), now: 0, after: 0, plus: 0, minus: 0, countNow: 0, countAfter: 0};
  }
  for (const skill of state.table?.skills || []) {
    const cost = skill.description_tokens || 0;
    const saved = state.saved[skill.name] || [];
    const draft = state.draft[skill.name] || [];
    if (!saved.length && !draft.length) continue;
    const group = groupOf(skill.name);
    for (const id of saved) {
      const load = loads[id];
      if (!load) continue;
      load.now += cost;
      load.countNow++;
      if (draft.includes(id)) load.groups.set(group, (load.groups.get(group) || 0) + cost);
      else load.minus += cost;
    }
    for (const id of draft) {
      const load = loads[id];
      if (!load) continue;
      load.after += cost;
      load.countAfter++;
      if (!saved.includes(id)) load.plus += cost;
    }
  }
  const max = loadMax(loads);
  agentLoadsCache = {table: state.table, agents: state.agents, saved: state.saved, draft: state.draft, version: draftVersion, loads, max};
  return agentLoadsCache;
}

/* 每个 agent 每次新对话占用的 Token：现在的（已应用）和应用后的（草稿），已应用部分按分组分段。 */
function agentLoad(agentId) {
  return allAgentLoads().loads[agentId] || {groups: new Map(), now: 0, after: 0, plus: 0, minus: 0, countNow: 0, countAfter: 0};
}

const TOKEN_HINT = 'Agent 启动新对话时会加载已分配技能的说明。Token 按说明长度估算，用于比较上下文占用。';

/* 条的长度取各 agent 里最长的，向上取到 2k 的整数倍；每 5k 一条刻度。 */
function loadMax(loads) {
  const top = Math.max(2000, ...Object.values(loads).flatMap(load => [load.now, load.after]));
  return Math.ceil(top / 2000) * 2000;
}

/* 占用条：已应用的按分组分段；没应用的改动里，加上的部分是黄色斜纹，撤下的部分是空心斜纹。 */
function loadHtml(agentId, load, max, big = false) {
  const pct = value => `${(value / max * 100).toFixed(2)}%`;
  const segs = [...load.groups].sort((a, b) => b[1] - a[1]).map(([group, cost]) =>
    `<span class="load-seg" style="width:${pct(cost)}" title="${escape(group)}：${tokenText(cost)} Token"></span>`).join('');
  const minus = load.minus ? `<span class="load-minus" style="width:${pct(load.minus)}" title="撤下后释放约 ${tokenText(load.minus)} Token"></span>` : '';
  const plus = load.plus ? `<span class="load-plus" style="width:${pct(load.plus)}" title="启用后增加约 ${tokenText(load.plus)} Token"></span>` : '';
  const ticks = [];
  for (let at = 5000; at < max; at += 5000) ticks.push(`<i style="left:${pct(at)}"></i>`);
  const delta = load.after - load.now;
  const deltaText = delta ? ` → <span class="delta">${tokenText(load.after)}（${delta > 0 ? '+' : '−'}${tokenText(Math.abs(delta))}）</span>` : '';
  return `<div class="load${big ? ' load-big' : ''}" style="--c:${agentColor(agentId)}">
    <div class="load-track" role="img" aria-label="当前占用约 ${tokenText(load.now)} Token${delta ? `，应用后 ${tokenText(load.after)} Token` : ''}">${segs}${minus}${plus}<span class="load-ticks">${ticks.join('')}</span></div>
    <span class="load-text"${big ? '' : ` title="${escape(TOKEN_HINT)}"`}>${big ? '单次对话占用约' : '占用约'} <b>${tokenText(load.now)} Token</b>${deltaText}${big ? hint(TOKEN_HINT) : ''}</span>
  </div>`;
}

/* 左栏：每个 agent 一行，带 Token 占用条。选中的那个决定右边显示谁的技能。 */
function renderAgentSummary() {
  const rail = $('agent-rail');
  if (!state.table || !state.agents.length) {
    rail.innerHTML = '<p class="item-note">正在读取 Agent…</p>';
    renderProjectRail();
    return;
  }
  const {loads, max} = allAgentLoads();
  const current = state.project ? null : currentAgent()?.id;
  renderButtons(rail, state.agents.map(agent => {
    const load = loads[agent.id];
    const count = load.countAfter !== load.countNow ? `${load.countNow} → ${load.countAfter} 个` : `${load.countNow} 个`;
    return `<button class="rail-item" data-pick-agent="${escape(agent.id)}" aria-current="${agent.id === current}">
      <span class="rail-name"><span>${swatch(agent.id)}${escape(agent.name)}</span><small>${count}</small></span>
      ${loadHtml(agent.id, load, max)}
    </button>`;
  }).join(''), 'data-pick-agent');
  renderProjectRail();
}

function renderProjectRail() {
  const rail = $('project-rail');
  const empty = $('project-rail-empty');
  const addBtn = $('project-add-btn');
  const emptyAdd = $('project-empty-add');
  if (!rail || !empty) return;
  const locked = Boolean(writeBusy) || !state.table?.write_allowed;
  if (addBtn) addBtn.disabled = locked;
  if (emptyAdd) emptyAdd.disabled = locked;
  if (!state.table) {
    rail.hidden = true;
    empty.hidden = true;
    return;
  }
  const list = state.projects || [];
  if (!list.length) {
    rail.hidden = true;
    rail.innerHTML = '';
    empty.hidden = false;
    return;
  }
  empty.hidden = true;
  rail.hidden = false;
  renderButtons(rail, list.map(project => {
    const load = projectLoad(project.id);
    const diffCount = projectDifferentCopies(project).length;
    const countText = load.countAfter !== load.countNow ? `${load.countNow} → ${load.countAfter}` : `${load.countNow}`;
    const meta = project.missing
      ? '<span class="rail-project-status is-warn">未找到文件夹</span>'
      : project.blocked
        ? '<span class="rail-project-status is-warn">位置需核对</span>'
        : `<span>${countText} 个专属 · 约 ${tokenText(load.tokensAfter)} Token</span>`;
    return `<button class="rail-item" data-pick-project="${escape(project.id)}" aria-current="${project.id === state.project}">
      <span class="rail-name"><span>${icon('folder')}${escape(project.name)}</span>${diffCount ? `<span class="rail-project-flag" title="发现 ${diffCount} 个内容不同的项目副本">${diffCount} 副本</span>` : ''}</span>
      <span class="rail-project-meta">${meta}</span>
    </button>`;
  }).join(''), 'data-pick-project');
}

function pickAgent(id) {
  state.project = null;
  state.agent = id;
  rememberPlace();
  renderAgentSummary();
  renderSkillTable();
}

function pickProject(id) {
  state.project = id;
  if (state.tab === 'external') state.tab = 'on';
  rememberPlace();
  renderAgentSummary();
  renderSkillTable();
}

/* 左栏下面只提醒可以接入的新 Agent。 */
let railNotesHtml = null;

function agentJoinButton(agent) {
  const busy = Boolean(writeBusy) && joiningAgent?.id === agent.id;
  const label = busy ? joiningAgent.text : '接入';
  return `<button class="btn btn-small btn-primary" data-agent-join="${escape(agent.id)}"
    aria-label="${escape(label + ' ' + agent.name)}" aria-busy="${busy}"${writeBusy || !state.table?.write_allowed ? ' disabled' : ''}>${label}</button>`;
}

function renderRailNotes() {
  const ignored = new Set((state.agentsView?.ignored || []).map(item => (item && typeof item === 'object') ? item.id : item));
  const suggested = (state.agentsView?.suggested || []).filter(item => !ignored.has(item.id));
  const notes = suggested.map(item => `<div class="rail-note">
      <p class="rail-note-title">${icon('plus')}<strong>发现新 Agent：${escape(item.name)}</strong></p>
      <div class="rail-note-row">
        ${item.skill_count ? `<small>${number(item.skill_count)} 个技能</small>` : ''}${hint('接入后统一管理技能；同名技能沿用当前技能库的内容，支持撤销。')}
        ${agentJoinButton(item)}
      </div>
    </div>`);
  const html = notes.filter(Boolean).join('');
  // 内容没变就不重画：自动检查在跑时每 1.5 秒读一次，别把正在点的按钮换掉。
  if (html === railNotesHtml) return;
  railNotesHtml = html;
  $('rail-notes').innerHTML = html;
}

/* 这个格子的说明：有草稿看预览给的 cell_notes，没草稿看表里带的。 */
function cellNote(skill, agent) {
  const notes = state.pending ? state.pending.cell_notes?.[skill.name] : skill.cell_notes;
  return notes?.[agent.id] || '';
}

/* 依赖自动带上的：后台给的 auto_added 直接说清是哪个技能需要它。 */
function autoAddedBy(skillName, agentId) {
  return state.autoAdded.get(skillName + '|' + agentId) || '';
}

function pendingNote(name, agentId) {
  const because = autoAddedBy(name, agentId);
  if (typeof quickApplying === 'function' && quickApplying()) return assignedAfter(name, agentId) ? '正在启用…' : '正在撤下…';
  if (!assignedAfter(name, agentId)) return '待应用：即将撤下（保留本地文件）';
  return because ? `待应用：关联依赖，因「${titleOf(because)}」需要已自动勾选` : '待应用：即将启用';
}

function switchHtml(skill, agent, on, pending, locked, job = null) {
  if (skill.read_only) return '<span class="row-note">外部维护</span>';
  const queued = job ? (job.status === 'running' ? '处理中' : '排队中') : '';
  return `<button class="switch${pending ? ' is-pending' : ''}${job ? ' is-job' : ''}" role="switch" aria-checked="${on}" style="--c:${agentColor(agent.id)}"
        data-skill="${escape(skill.name)}" data-agent="${escape(agent.id)}"
        aria-label="${escape(agent.name + ' 使用 ' + titleOf(skill.name) + (queued ? '，' + queued : ''))}" ${locked ? 'disabled' : ''}></button>`;
}

function skillProjectsNote(skill) {
  const ids = state.projectSaved[skill.name] || [];
  if (!ids.length) return '';
  const first = projectNameOf(ids[0]);
  const text = ids.length === 1 ? `已在 ${first} 项目启用` : `已在 ${first} 等 ${ids.length} 个项目启用`;
  return `<span class="project-row-hint">${escape(text)}</span>`;
}

function projectSwitchHtml(skill, project, on, pending, locked, job = null) {
  const queued = job ? (job.status === 'running' ? '处理中' : '排队中') : '';
  return `<button class="switch${pending ? ' is-pending' : ''}${job ? ' is-job' : ''}" role="switch" aria-checked="${on}"
        data-skill="${escape(skill.name)}" data-project="${escape(project.id)}"
        aria-label="${escape(project.name + ' 使用 ' + titleOf(skill.name) + (queued ? '，' + queued : ''))}" ${locked ? 'disabled' : ''}></button>`;
}

function withdrawGlobalControlHtml(skill, projectId, checked, disabled = false) {
  const globalAgents = state.saved[skill.name] || [];
  if (!globalAgents.length) return '';
  const names = globalAgents.slice(0, 2).map(nameOf).join('、') + (globalAgents.length > 2 ? ` 等 ${globalAgents.length} 个` : '');
  const savedTok = tokenText(skill.description_tokens);
  return `<label class="project-withdraw-opt"><input type="checkbox" data-withdraw-global="${escape(skill.name)}" data-withdraw-project="${escape(projectId)}"${checked ? ' checked' : ''}${disabled ? ' disabled' : ''}><span>同时从全局（${escape(names)}）撤下，为其他对话省下约 ${savedTok} Token</span></label>`;
}

/* 单独拨一下开关，马上就会自己写进去：开关变了就是回应，整行不再闪一下「待应用」。
   要等人按「应用」的改动才标出来。 */
const jobCalm = job => Boolean(job) && jobQuiet(job);
const rowWaits = pending => pending && !quickApplying();

function projectSkillRowHtml(skill, project) {
  const job = projectJobAt(skill.name, project.id);
  const jobChange = job ? projectJobChange(job, skill.name, project.id) : null;
  const on = jobChange ? jobChange.enabled : projectAssignedAfter(skill.name, project.id);
  const pending = !job && on !== projectAssignedNow(skill.name, project.id);
  const key = `${skill.name}|project:${project.id}`;
  const intent = state.assignmentIntents.get(key);
  const unavailable = Boolean(project.missing || project.blocked);
  const selectable = !unavailable && !skill.read_only && state.table.write_allowed && !job && !pending && on === (state.tab === 'on')
    && !submittingAssignmentKeys.has(key);
  const error = state.pending?.conflicts?.find(c => c.skill === skill.name && c.project === project.id)?.message;
  const locked = Boolean(writeBusy) || !state.table.write_allowed || unavailable;
  const jobNote = job ? (job.status === 'running' ? '处理中：正在写入' : '排队中：已提交，等待处理') : '';
  const pendingText = !on ? '待应用：即将从此项目撤下（保留本地文件）' : '待应用：即将启用到此项目';
  const progress = job ? `<span class="row-note is-job">${escape(jobNote)}</span>`
    : rowWaits(pending) && !error ? `<span class="row-note is-pending">${escape(pendingText)}</span>` : '';
  const status = progress ? ''
    : error ? `<span class="row-note is-error">${escape(error)}</span>` : '';
  const withdrawOpt = pending && on && !error && !job
    ? withdrawGlobalControlHtml(skill, project.id, Boolean(intent?.withdraw_global), Boolean(assignmentSubmitting || writeBusy))
    : '';
  const needs = skill.requires.length;
  const flags = [
    skill.local_modified ? `<span class="flag" data-hint="此技能已有本地修改，更新前需选择保留的内容。">${icon('edit')}已本地修改</span>` : '',
    needs ? `<span class="flag" role="img" aria-label="${escape(`包含 ${needs} 个依赖项`)}" data-hint="${escape(`启用此技能时，将一并启用 ${needs} 个前置依赖。`)}">${icon('link')}${needs}</span>` : '',
  ].join('');
  const tags = (skill.tags || []).map(tag => tagPickHtml(tag)).join('');
  const sum = skill.summary || skill.description;
  return `<div class="skill-row${rowWaits(pending) ? ' is-pending' : ''}${job ? ' is-job' : ''}" data-row="${escape(skill.name)}">
    <span class="skill-select">${selectable ? `<label class="check-hit"><input type="checkbox" data-skill-select="${escape(skill.name)}"
      aria-label="${escape('选择「' + titleOf(skill.name) + '」')}"></label>` : ''}</span>
    <div class="skill-cell">
      <button class="skill-name" data-open="${escape(skill.name)}"><span class="t">${escape(skill.title || skill.name)}</span>${skill.title ? `<span class="skill-id">${escape(skill.name)}</span>` : ''}${flags}</button>
      <span class="skill-sub${job ? ' is-job' : ''}">${job || !progress ? `<span class="skill-sum" title="${escape(sum)}">${escape(sum)}</span>` : ''}${progress}${tags ? `<span class="row-tags">${tags}</span>` : ''}</span>
      ${status}
      ${withdrawOpt}
    </div>
    <span class="meta num" data-hint="${escape(TOKEN_HINT)}">约 ${tokenText(skill.description_tokens)} Token</span>
    <span class="row-end">
      ${projectSwitchHtml(skill, project, on, rowWaits(pending), locked || Boolean(job), job)}
    </span>
  </div>`;
}

function skillRowHtml(skill, agent) {
  const job = assignmentJobAt(skill.name, agent.id);
  const jobChange = job ? assignmentJobChange(job, skill.name, agent.id) : null;
  const on = jobChange ? jobChange.enabled : assignedAfter(skill.name, agent.id);
  const pending = !job && on !== assignedNow(skill.name, agent.id);
  // 「有新版」可能同时显示两个状态。批量动作仍只处理当前栏里尚未加入草稿的技能。
  const selectable = !skill.read_only && state.table.write_allowed && !job && !pending && on === (state.tab === 'on')
    && !submittingAssignmentKeys.has(skill.name + '|' + agent.id);
  const error = state.pending?.conflicts?.find(c => c.skill === skill.name && c.agent === agent.id)?.message;
  const note = cellNote(skill, agent);
  const locked = Boolean(writeBusy) || !state.table.write_allowed;
  const jobNote = job ? (job.status === 'running' ? '处理中：正在写入' : '排队中：已提交，等待处理') : '';
  // 处理进度占用一句话的位置，行高不变，接着点下一个开关不会点空。
  const progress = job ? `<span class="row-note is-job">${escape(jobNote)}</span>`
    : rowWaits(pending) && !error ? `<span class="row-note is-pending">${escape(pendingNote(skill.name, agent.id))}</span>` : '';
  const status = progress ? ''
    : error ? `<span class="row-note is-error">${escape(error)}</span>`
    : note ? `<span class="row-note">${escape(note)}</span>` : '';
  // 小标记：图标加两三个字，完整的意思在鼠标移上去的提示里；详情里也有同样的信息。
  const needs = skill.requires.length;
  const flags = [
    skill.local_modified ? `<span class="flag" data-hint="此技能已有本地修改，更新前需选择保留的内容。">${icon('edit')}已本地修改</span>` : '',
    needs ? `<span class="flag" role="img" aria-label="${escape(`包含 ${needs} 个依赖项`)}" data-hint="${escape(`启用此技能时，将一并启用 ${needs} 个前置依赖。`)}">${icon('link')}${needs}</span>` : '',
  ].join('');
  const tags = (skill.tags || []).map(tag => tagPickHtml(tag)).join('');
  const sum = skill.summary || skill.description;
  const updateJob = updateJobFor(skill.name);
  const updateEnd = skill.read_only ? '' : updateJob
    ? `<span class="update-job-note">${updateJob.status === 'running' ? '处理中' : '排队中'}</span>`
    : updateRow(skill.name) ? `<button class="update-up" data-update-up="${escape(skill.name)}" title="有可用更新"
        aria-label="${escape('更新「' + titleOf(skill.name) + '」')}" ${writeBusy || jobsBlocked() ? 'disabled' : ''}><svg class="btn-icon" aria-hidden="true" focusable="false"><use href="#sp-update-up"/></svg></button>` : '';
  return `<div class="skill-row${rowWaits(pending) ? ' is-pending' : ''}${job ? ' is-job' : ''}" data-row="${escape(skill.name)}">
    <span class="skill-select">${selectable ? `<label class="check-hit"><input type="checkbox" data-skill-select="${escape(skill.name)}"
      aria-label="${escape('选择「' + titleOf(skill.name) + '」')}"></label>` : ''}</span>
    <div class="skill-cell">
      <button class="skill-name" data-open="${escape(skill.name)}"><span class="t">${escape(skill.title || skill.name)}</span>${skill.title ? `<span class="skill-id">${escape(skill.name)}</span>` : ''}${flags}</button>
      <span class="skill-sub${job ? ' is-job' : ''}">${job || !progress ? `<span class="skill-sum" title="${escape(sum)}">${escape(sum)}</span>` : ''}${progress}${tags ? `<span class="row-tags">${tags}</span>` : ''}</span>
      ${status}
      ${skill.plugin_notes?.[agent.id] ? `<span class="row-note">${escape(skill.plugin_notes[agent.id])}</span>` : ''}
      ${skillProjectsNote(skill)}
    </div>
    <span class="meta num" data-hint="${escape(TOKEN_HINT)}">约 ${tokenText(skill.description_tokens)} Token</span>
    <span class="row-end">
      ${updateEnd}
      ${switchHtml(skill, agent, on, rowWaits(pending), locked || Boolean(job), job)}
    </span>
  </div>`;
}

/* 小标签：点一下按它筛，再点取消。行里、详情里、筛选条里都是同一个意思。 */
const tagPickHtml = tag => `<button class="tag-pick" data-tag-pick="${escape(tag)}" aria-pressed="${state.tag === tag}">${escape(tag)}</button>`;

/* 用户标签：标签由用户自己加，详情里改一个技能，结果标题那一行批量改。
   接口只返回这次动过的技能；拿到后只更新本地这一份数据，不重新读整张表。 */
let detailTagBusy = false;
let tagDialogNames = [];
let tagDialogBusy = false;
let listedSkillNames = [];

function skillByName(name) {
  return (state.table?.skills || []).find(skill => skill.name === name) || state.skillIndex.get(name) || null;
}

/* 和后台一致：去掉首尾空白及开头的半角或全角井号，其余交给后台校验。 */
function cleanTagInput(value) {
  return String(value ?? '').trim().replace(/^[#＃\s]+/, '').trim();
}

const tagKey = value => String(value ?? '').toLocaleLowerCase();

/* 所有技能里已经用过的标签，给输入框的候选提示；英文大小写只留第一次出现的写法。 */
function usedTags() {
  const seen = new Set();
  const list = [];
  for (const skill of state.table?.skills || []) {
    for (const tag of skill.tags || []) {
      const key = tagKey(tag);
      if (seen.has(key)) continue;
      seen.add(key);
      list.push(tag);
    }
  }
  return list.sort(compareZh);
}

function renderUsedTags() {
  const list = $('used-tags');
  if (!list) return;
  list.innerHTML = usedTags().map(tag => `<option value="${escape(tag)}"></option>`).join('');
  const picks = $('tag-dialog-used');
  if (picks) picks.innerHTML = usedTags().slice(0, 12).map(tag => `<button type="button" class="tag-pick" data-tag-fill="${escape(tag)}">${escape(tag)}</button>`).join('');
}

/* 后台保存时会沿用已有标签的写法，提示里的标签名也跟着它走。 */
function canonicalTag(value) {
  const key = tagKey(cleanTagInput(value));
  for (const skill of state.table?.skills || []) {
    const existing = (skill.tags || []).find(tag => tagKey(tag) === key);
    if (existing) return existing;
  }
  return cleanTagInput(value);
}

function canonicalTagFromResult(result, value) {
  const key = tagKey(cleanTagInput(value));
  for (const list of Object.values(result?.tags || {})) {
    const found = list.find(tag => tagKey(tag) === key);
    if (found) return found;
  }
  return canonicalTag(value);
}

/* 只改本地这份列表；选中的标签已经没人用了，就回到“不限标签”，不留 0 个结果。 */
function applyTagResult(result) {
  for (const [name, tags] of Object.entries(result?.tags || {})) {
    const skill = skillByName(name);
    if (skill) skill.tags = Array.isArray(tags) ? [...tags] : [];
  }
  if (state.tag && !(state.table?.skills || []).some(skill => (skill.tags || []).includes(state.tag))) state.tag = '';
  renderUsedTags();
  renderSkillTable();
  if (state.detail) renderDetail();
}

/* 详情里的一句话下面：标签本身照常能点了筛选，右边多一个小的去掉按钮。
   只读时不出现输入框和去掉按钮，标签照常显示。 */
function detailTagsHtml(skill, locked) {
  const canWrite = Boolean(state.table?.write_allowed);
  const tags = (skill.tags || []).map(tag => `<span class="detail-tag">
      ${tagPickHtml(tag)}
      ${canWrite ? `<button type="button" class="tag-remove" data-tag-remove="${escape(tag)}"
        aria-label="${escape(`去掉标签「${tag}」`)}" title="${escape(`去掉标签「${tag}」`)}"${locked ? ' disabled' : ''}>${icon('close')}</button>` : ''}
    </span>`).join('');
  const tagList = tags ? `<div class="detail-tags">${tags}</div>` : '';
  if (!canWrite) return tagList;
  return `${tagList}
    <form id="detail-tag-form" class="tag-editor" novalidate>
      <div class="tag-editor-row">
        <input id="detail-tag-input" class="input" list="used-tags" autocomplete="off" placeholder="添加自定义标签（如项目、领域）" aria-label="新标签"${locked ? ' disabled' : ''}>
        <button id="detail-tag-add" class="btn btn-small" type="submit" disabled>添加</button>
        ${hint('添加标签后可快速筛选技能，留空则不设标签。')}
      </div>
      <p id="detail-tag-error" class="row-note is-error" role="alert" hidden></p>
    </form>`;
}

function detailTagLocked() {
  return detailTagBusy || Boolean(writeBusy) || !state.table?.write_allowed;
}

function updateDetailTagAdd() {
  const input = $('detail-tag-input');
  const button = $('detail-tag-add');
  if (!input || !button) return;
  button.disabled = detailTagLocked() || !cleanTagInput(input.value);
}

function setDetailTagBusy(busy) {
  detailTagBusy = busy;
  const body = $('detail-body');
  if (!body) return;
  const locked = detailTagLocked();
  const input = $('detail-tag-input');
  if (input) input.disabled = locked;
  for (const button of body.querySelectorAll('[data-tag-remove]')) button.disabled = locked;
  updateDetailTagAdd();
}

function showDetailTagError(message, errorId = '') {
  const error = $('detail-tag-error');
  if (!error) return;
  error.innerHTML = escape(message) + feedbackButton(errorId);
  error.hidden = false;
}

async function writeDetailTag(action, value) {
  if (detailTagBusy || writeBusy || !state.detail || !state.table?.write_allowed) return;
  const name = state.detail;
  if (!cleanTagInput(value)) {
    showDetailTagError('请先写一个标签。');
    $('detail-tag-input')?.focus();
    return;
  }
  $('detail-tag-error').hidden = true;
  setDetailTagBusy(true);
  try {
    const result = await api('/api/tags', action === 'add' ? {skills: [name], add: value} : {skills: [name], remove: value});
    detailTagBusy = false;
    applyTagResult(result);
    if (state.detail === name) $('detail-tag-input')?.focus();
  } catch (error) {
    setDetailTagBusy(false);
    if (state.detail === name) {
      showDetailTagError(error.message, error.error_id);
      $('detail-tag-input')?.focus();
    } else {
      toast({error_id: error.error_id, text: error.message, tone: 'error'});
    }
  }
}

/* 批量打标签的对象：有勾选就用勾选的（跨搜索、跨 Agent 都算），没有才用当前列表。 */
const tagBatchNames = () => state.skillSelected.size
  ? [...state.skillSelected].filter(name => skillByName(name) && !skillByName(name).read_only)
  : listedSkillNames.filter(name => skillByName(name));

function renderTagsBatchButton() {
  const button = $('tags-batch');
  const picked = state.skillSelected.size;
  const names = tagBatchNames();
  button.hidden = !state.table?.write_allowed || (picked ? !names.length : names.length < 2);
  button.disabled = Boolean(writeBusy);
  button.textContent = picked ? `给已选的 ${names.length} 个打标签` : '批量打标签';
}

/* 批量窗口：对象默认全勾，可以逐个取消；没填标签或没勾选都不能提交。 */
function tagDialogChecked() {
  return [...$('tag-dialog-skills').querySelectorAll('input[data-tag-skill]:checked')].map(input => input.dataset.tagSkill);
}

function renderTagDialogControls() {
  const checked = tagDialogChecked();
  const tag = cleanTagInput($('tag-dialog-input').value);
  const key = tagKey(tag);
  for (const pick of $('tag-dialog-used')?.children || []) pick.setAttribute('aria-pressed', String(tagKey(pick.dataset.tagFill) === key));
  const hasTag = Boolean(tag) && checked.some(name => (skillByName(name)?.tags || []).some(item => tagKey(item) === key));
  $('tag-dialog-count').textContent = `已选 ${checked.length} 个`;
  $('tag-dialog-add').disabled = tagDialogBusy || !tag || !checked.length;
  $('tag-dialog-remove').disabled = tagDialogBusy || !tag || !checked.length || !hasTag;
  $('tag-dialog-close').disabled = tagDialogBusy;
  $('tag-dialog-input').disabled = tagDialogBusy;
  for (const input of $('tag-dialog-skills').querySelectorAll('input[data-tag-skill]')) input.disabled = tagDialogBusy;
}

function openTagDialog() {
  if (writeBusy || !state.table?.write_allowed) return;
  const fromSelection = state.skillSelected.size > 0;
  tagDialogNames = tagBatchNames();
  if (!tagDialogNames.length || (!fromSelection && tagDialogNames.length < 2)) return;
  renderUsedTags();
  $('tag-dialog-title').textContent = fromSelection
    ? `给已选的 ${tagDialogNames.length} 个技能打标签` : `给当前列表的 ${tagDialogNames.length} 个技能打标签`;
  $('tag-dialog-input').value = '';
  $('tag-dialog-error').hidden = true;
  $('tag-dialog-skills').innerHTML = tagDialogNames.map(name => `<label class="check tag-skill-row">
      <input type="checkbox" data-tag-skill="${escape(name)}" checked>
      <span class="tag-skill-name">${nameHtml(name)}</span>
    </label>`).join('');
  tagDialogBusy = false;
  renderTagDialogControls();
  $('tag-dialog').showModal();
  $('tag-dialog-input').focus();
}

async function applyBatchTag(action) {
  if (tagDialogBusy) return;
  const names = tagDialogChecked();
  const value = $('tag-dialog-input').value;
  const tag = cleanTagInput(value);
  if (!tag || !names.length) return;
  const button = action === 'add' ? $('tag-dialog-add') : $('tag-dialog-remove');
  tagDialogBusy = true;
  $('tag-dialog-error').hidden = true;
  renderTagDialogControls();
  try {
    const result = await withBusy(button, '正在保存…', () => api('/api/tags',
      action === 'add' ? {skills: names, add: value} : {skills: names, remove: value}));
    const canonical = canonicalTagFromResult(result, value);
    tagDialogBusy = false;
    $('tag-dialog').close();
    applyTagResult(result);
    toast({text: action === 'add'
      ? `已给 ${names.length} 个技能添加标签「${canonical}」`
      : `已从 ${names.length} 个技能去掉「${canonical}」`});
  } catch (error) {
    tagDialogBusy = false;
    $('tag-dialog-error').innerHTML = escape(error.message) + feedbackButton(error.error_id);
    $('tag-dialog-error').hidden = false;
    renderTagDialogControls();
    $('tag-dialog-input').focus();
  } finally {
    tagDialogBusy = false;
    renderTagDialogControls();
  }
}

$('tags-batch').addEventListener('click', openTagDialog);
$('tag-dialog-add').addEventListener('click', () => applyBatchTag('add'));
$('tag-dialog-remove').addEventListener('click', () => applyBatchTag('remove'));
$('tag-dialog-close').addEventListener('click', () => { if (!tagDialogBusy) $('tag-dialog').close(); });
$('tag-dialog-used').addEventListener('click', event => {
  const pick = event.target.closest('[data-tag-fill]');
  if (!pick || tagDialogBusy) return;
  $('tag-dialog-input').value = pick.getAttribute('aria-pressed') === 'true' ? '' : pick.dataset.tagFill;
  $('tag-dialog-input').dispatchEvent(new Event('input'));
});

$('tag-dialog-input').addEventListener('input', () => {
  $('tag-dialog-error').hidden = true;
  renderTagDialogControls();
});
$('tag-dialog-skills').addEventListener('change', renderTagDialogControls);
$('tag-dialog').addEventListener('cancel', event => { if (tagDialogBusy) event.preventDefault(); });
$('tag-dialog').querySelector('form').addEventListener('submit', event => {
  event.preventDefault();
  if (!$('tag-dialog-add').disabled) applyBatchTag('add');
});

/* 分组：组按这次列出的技能数排，「未分组」放最后；组内按中文名排。
   列表按已应用的分配分“在用 / 可以加的”，开关拨了也不会跳到另一边。 */
function groupedRows(rows) {
  const groups = new Map();
  for (const skill of rows) {
    const name = groupOf(skill.name);
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(skill);
  }
  return [...groups].map(([name, skills]) => ({name, skills: skills.sort((a, b) => compareZh(titleOf(a.name), titleOf(b.name)))}))
    .sort((a, b) => (a.name === '未分组') - (b.name === '未分组') || b.skills.length - a.skills.length);
}

/* 左侧目录：分组纵向排列，标签直接浏览。
   每个分组的数字是点了它会看到几个：按当前的“在用 / 可以加的”和搜索算，再叠上已选的标签；
   标签的数字则叠上已选的分组。已选中的就算数字是 0 也留着，免得点完不知道怎么退。 */
function filtersHtml({skills, inTab, withUpdate, scope, hasTag, inChip}) {
  const count = (rows, keysOf) => {
    const counts = new Map();
    for (const row of rows) for (const key of keysOf(row)) counts.set(key, (counts.get(key) || 0) + 1);
    return counts;
  };
  const option = (attr, value, label, n, pressed, extra = '') =>
    `<button type="button" class="filter-option${extra}" ${attr}="${escape(value)}" aria-pressed="${pressed}" title="${escape(label)}${pressed && value ? '；再点一下取消' : ''}"><span class="filter-name">${escape(label)}</span><span class="n">${n}</span></button>`;

  const groups = count(inTab.filter(hasTag), skill => [groupOf(skill.name)]);
  if (state.chip && state.chip !== UPDATES_CHIP && !groups.has(state.chip)) groups.set(state.chip, 0);
  const several = new Set(skills.map(skill => groupOf(skill.name))).size > 1;
  const groupRow = `<div class="filter-group-list" data-filter-list="groups" role="group" aria-label="按分组筛选">
      ${option('data-chip', '', '全部技能', inTab.filter(hasTag).length, !state.chip)}
      ${withUpdate.length || state.chip === UPDATES_CHIP ? option('data-chip', UPDATES_CHIP, '有新版', withUpdate.filter(hasTag).length, state.chip === UPDATES_CHIP, ' filter-update') : ''}
      ${several ? [...groups].sort(([a, x], [b, y]) => (a === '未分组') - (b === '未分组') || y - x)
        .map(([name, n]) => option('data-chip', name, name, n, state.chip === name)).join('') : ''}
    </div>`;

  const tags = count(scope.filter(inChip), skill => skill.tags || []);
  if (state.tag && !tags.has(state.tag)) tags.set(state.tag, 0);
  const tagRow = skills.some(skill => skill.tags?.length) || state.tag ? `<section class="filter-tags" aria-labelledby="filter-tags-title">
    <h3 id="filter-tags-title">标签</h3>
    <div class="filter-tag-list" data-filter-list="tags" role="group" aria-label="按标签看">
      ${option('data-tag-chip', '', '不限标签', scope.filter(inChip).length, !state.tag, ' filter-tag-option')}
      ${[...tags].sort(([a, x], [b, y]) => y - x || compareZh(a, b)).map(([name, n]) => option('data-tag-chip', name, name, n, state.tag === name, ' filter-tag-option')).join('')}
    </div>
    <p id="filter-tags-empty" class="filter-empty" role="status" hidden>没有可选标签</p>
  </section>` : '';
  return several || withUpdate.length || state.chip || tagRow ? groupRow + tagRow : '';
}

let filterLayoutMotion = null;

function renderFilterLayout() {
  const available = Boolean($('skills-filters').innerHTML);
  const collapsed = !available || state.filtersCollapsed;
  const browser = $('skills-browser');
  const results = browser.querySelector('.skills-results');
  const changing = browser.classList.contains('without-filters') !== collapsed;
  const before = changing ? results.getBoundingClientRect() : null;
  if (changing) filterLayoutMotion?.cancel();
  $('skills-filter-slot').hidden = !available;
  $('skills-filter-rail').hidden = !available;
  $('skills-filter-rail').inert = collapsed;
  $('skills-filter-rail').setAttribute('aria-hidden', String(collapsed));
  $('filters-show').hidden = !available || !state.filtersCollapsed;
  browser.classList.toggle('without-filters', collapsed);
  if (before) {
    const distance = before.left - results.getBoundingClientRect().left;
    filterLayoutMotion = play(results, [{transform: `translateX(${distance}px)`}, {transform: 'none'}], {time: 'move'});
  }
}

let lastFilterSpace = '';
let filterRailFitQueued = false;

function fitFilterRail() {
  const slot = $('skills-filter-slot');
  if (slot.hidden || state.page !== 'skills') return;
  const top = Math.max(16, slot.getBoundingClientRect().top);
  const next = `${Math.max(0, (innerHeight - top - 16) / (slot.currentCSSZoom || 1))}px`;
  if (next === lastFilterSpace) return;
  lastFilterSpace = next;
  slot.style.setProperty('--filter-space', next);
}

function scheduleFilterRailFit() {
  if (filterRailFitQueued || state.page !== 'skills') return;
  filterRailFitQueued = true;
  requestAnimationFrame(() => { filterRailFitQueued = false; fitFilterRail(); });
}

addEventListener('scroll', scheduleFilterRailFit, {passive: true});
addEventListener('resize', scheduleFilterRailFit);

/* 重画筛选时保留焦点和目录滚动位置。 */
function renderSkillFilters(options) {
  const filters = $('skills-filters');
  const active = document.activeElement;
  const selector = filters.contains(active) && active.hasAttribute('data-chip') ? `[data-chip="${CSS.escape(active.dataset.chip)}"]`
    : filters.contains(active) && active.hasAttribute('data-tag-chip') ? `[data-tag-chip="${CSS.escape(active.dataset.tagChip)}"]` : null;
  const scrolls = [...filters.querySelectorAll('[data-filter-list]')].map(list => [list.dataset.filterList, list.scrollTop]);
  const template = document.createElement('template');
  template.innerHTML = filtersHtml(options);
  const lists = [...template.content.querySelectorAll('[data-filter-list]')];
  if (lists.length && lists.length === filters.querySelectorAll('[data-filter-list]').length) {
    for (const next of lists) {
      const list = filters.querySelector(`[data-filter-list="${next.dataset.filterList}"]`);
      renderButtons(list, next.innerHTML, next.dataset.filterList === 'groups' ? 'data-chip' : 'data-tag-chip');
    }
  } else {
    filters.replaceChildren(template.content);
    for (const list of filters.querySelectorAll('[data-filter-list]')) glideSelection(list);
  }
  const empty = $('filter-tags-empty');
  if (empty) empty.hidden = Boolean(filters.querySelector('[data-tag-chip]:not([data-tag-chip=""])'));
  renderFilterLayout();
  for (const [name, top] of scrolls) filters.querySelector(`[data-filter-list="${name}"]`)?.scrollTo(0, top);
  if (selector) {
    const target = filters.querySelector(selector);
    target?.focus({preventScroll: true});
  }
}

const skillListScope = owner => JSON.stringify([owner.id, state.tab, state.chip, state.tag]);
let skillScope = '';

/* 换 Agent、页签或筛选时整批换；边打字边搜的结果直接出来，不跟着每个字动。 */
function animateSkillResults(owner) {
  skillScope = skillListScope(owner) + $('skills-search').value;
  swapContent($('skills-list'), skillListScope(owner));
}

/* 同一批技能只更新变动的格子，保留开关节点，滑块才能走完过渡。 */
function renderSkillList(markup, rowEntries = null, sameScope = false) {
  const list = $('skills-list');
  const current = [...list.children];
  if (rowEntries && rowEntries.length === current.length
      && current.every((node, index) => node._rowKey === rowEntries[index].key)) {
    for (let index = 0; index < current.length; index++) {
      const row = current[index];
      const entry = rowEntries[index];
      if (row._rowMarkup === entry.html) continue;
      const template = document.createElement('template');
      template.innerHTML = entry.html;
      const updated = template.content.firstElementChild;
      row.className = updated.className;
      if (!row.dataset.row) {
        if (row.innerHTML !== updated.innerHTML) row.innerHTML = updated.innerHTML;
      } else {
        for (let cell = 0; cell < 3; cell++) {
          if (row.children[cell].innerHTML !== updated.children[cell].innerHTML) row.children[cell].innerHTML = updated.children[cell].innerHTML;
        }
        renderButtons(row.querySelector('.row-end'), updated.querySelector('.row-end').innerHTML, 'data-skill');
      }
      row._rowMarkup = entry.html;
    }
    return;
  }
  const template = document.createElement('template');
  template.innerHTML = markup;
  const next = [...template.content.children];
  const key = node => node.dataset.row ? `skill:${node.dataset.row}` : `group:${node.querySelector('strong')?.textContent}`;
  if (current.length !== next.length || current.some((node, index) => key(node) !== key(next[index]))) {
    if (rowEntries && rowEntries.length === next.length) {
      for (let index = 0; index < next.length; index++) {
        next[index]._rowKey = rowEntries[index].key;
        next[index]._rowMarkup = rowEntries[index].html;
      }
    }
    // 还是同一批技能时，留下来的行用原来的节点补位；换了一批就整块换，由 animateSkillResults 过渡。
    const kept = new Map(current.map(node => [key(node), node]));
    const content = next.map(node => {
      const row = kept.get(key(node));
      if (!row || row.className !== node.className) return node;
      if (row.innerHTML !== node.innerHTML) row.replaceChildren(...node.childNodes);
      row._rowKey = node._rowKey;
      row._rowMarkup = node._rowMarkup;
      return row;
    });
    const change = () => list.replaceChildren(...content);
    if (sameScope) rearrange(list, key, change); else change();
    return;
  }
  current.forEach((row, index) => {
    const updated = next[index];
    row.className = updated.className;
    if (!row.dataset.row) { if (row.innerHTML !== updated.innerHTML) row.innerHTML = updated.innerHTML; }
    else {
      for (let cell = 0; cell < 3; cell++) {
        if (row.children[cell].innerHTML !== updated.children[cell].innerHTML) row.children[cell].innerHTML = updated.children[cell].innerHTML;
      }
      renderButtons(row.querySelector('.row-end'), updated.querySelector('.row-end').innerHTML, 'data-skill');
    }
    if (rowEntries && rowEntries[index]) {
      row._rowKey = rowEntries[index].key;
      row._rowMarkup = rowEntries[index].html;
    }
  });
}

/* 勾选的技能跨搜索、分类、标签、页签和 Agent 都保留；只有用户清空、技能已不在或只读、
   或交给待应用栏之后才移出。「全选当前列表」只增减眼前这几项，不动看不见的已选。 */
const skillSelectionBoxes = () => [...$('skills-list').querySelectorAll('[data-skill-select]')];
const skillSelectionLocked = () => Boolean(writeBusy) || jobsBlocked() || !state.table?.write_allowed;
const batchSelectable = name => {
  const skill = state.skillIndex.get(name);
  return Boolean(skill) && !skill.read_only;
};
const userDisabledAt = (name, agentId) => (state.skillIndex.get(name)?.user_disabled || []).includes(agentId);

/* 给某个 Agent 启用这些技能时逐项归类：正在处理、已启用、已由你停用（不替你解除）的跳过，其余新增。 */
function batchSplit(names, agentId) {
  const split = {adds: [], on: 0, busy: 0, off: 0};
  for (const name of names) {
    if (!batchSelectable(name)) continue;
    if (assignmentJobAt(name, agentId)) split.busy++;
    else if (assignedAfter(name, agentId)) split.on++;
    else if (userDisabledAt(name, agentId)) split.off++;
    else split.adds.push(name);
  }
  return split;
}
const batchAdds = (names, agentId) => batchSplit(names, agentId).adds;

function batchProjectSplit(names, projectId) {
  const split = {adds: [], on: 0, busy: 0, off: 0};
  const project = state.projectIndex?.get(projectId);
  if (!project || project.missing || project.blocked) return split;
  for (const name of names) {
    if (!batchSelectable(name)) continue;
    if (projectJobAt(name, projectId)) split.busy++;
    else if (projectAssignedAfter(name, projectId)) split.on++;
    else split.adds.push(name);
  }
  return split;
}
const batchProjectAdds = (names, projectId) => batchProjectSplit(names, projectId).adds;

/* 撤下只算当前 Agent 或项目在用、且没在处理中的；按钮上的数和真正处理的是同一批。 */
// 只算已经启用的：只在草稿里待启用的不算，否则「撤下 N 个」其实是在取消看不到的草稿。
const batchRemovals = agentId => [...state.skillSelected].filter(name => batchSelectable(name)
  && assignedNow(name, agentId) && assignedAfter(name, agentId) && !assignmentJobAt(name, agentId));
const batchProjectRemovals = projectId => [...state.skillSelected].filter(name => batchSelectable(name)
  && projectAssignedNow(name, projectId) && projectAssignedAfter(name, projectId) && !projectJobAt(name, projectId));

/* 「参照其他 Agent 选」：那个 Agent 有、当前 Agent 还没有且能加的。 */
function likeCandidates(fromId, toId) {
  return (state.table?.skills || []).filter(skill => !skill.read_only && assignedAfter(skill.name, fromId)
    && !assignedAfter(skill.name, toId) && !assignmentJobAt(skill.name, toId) && !userDisabledAt(skill.name, toId))
    .map(skill => skill.name);
}

function renderSkillSelection(agent, project = null) {
  // 列表还在读取时不清理，免得刷新一下就把选择丢掉。
  if (state.table) {
    for (const name of [...state.skillSelected]) {
      if (!batchSelectable(name)) state.skillSelected.delete(name);
    }
  }
  const boxes = skillSelectionBoxes();
  const boxNames = new Set(boxes.map(box => box.dataset.skillSelect));
  const shownRows = new Set([...$('skills-list').querySelectorAll('[data-row]')].map(row => row.dataset.row));
  const picked = [...state.skillSelected];
  const count = picked.length;
  const hidden = picked.filter(name => !shownRows.has(name)).length;
  const waiting = picked.filter(name => shownRows.has(name) && !boxNames.has(name)).length;
  const shownPicked = boxes.filter(box => state.skillSelected.has(box.dataset.skillSelect)).length;
  const locked = skillSelectionLocked();
  for (const box of boxes) {
    box.checked = state.skillSelected.has(box.dataset.skillSelect);
    box.disabled = locked;
  }
  const target = project || agent;
  $('skills-selection').hidden = !state.table?.write_allowed || !target || (!boxes.length && !count);
  const all = $('skills-select-all');
  all.checked = boxes.length > 0 && shownPicked === boxes.length;
  all.indeterminate = shownPicked > 0 && shownPicked < boxes.length;
  all.disabled = locked || !boxes.length;
  const parts = [hidden ? `${hidden} 个不在当前列表` : '', waiting ? `${waiting} 个待应用或处理中` : ''].filter(Boolean);
  $('skills-selected-count').textContent = (!count ? ''
    : `已选 ${count} 个${parts.length ? `，其中 ${parts.join('、')}` : ''}`)
    + (locked && count ? '；正在处理其他改动，完成后可继续' : '');
  $('skills-selection-clear').hidden = !count;
  $('skills-selection-clear').disabled = locked;
  if (state.table) renderTagsBatchButton();
  // 没选技能时还用不上批量按钮，选了再出现。
  $('skills-assign-to').hidden = !count;
  $('skills-assign-to').disabled = locked || !count;
  // 撤下只作用于当前 Agent 或当前项目，按钮写清改谁、改几个。
  const stage = $('skills-stage-selected');
  const removable = project
    ? (state.tab === 'on' && !project.missing && !project.blocked ? batchProjectRemovals(project.id).length : 0)
    : (agent && state.tab === 'on' ? batchRemovals(agent.id).length : 0);
  stage.hidden = !target || state.tab !== 'on' || !count;
  stage.textContent = target ? `从 ${target.name} 撤下${removable ? ` ${removable} 个` : ''}` : '';
  stage.disabled = locked || !removable;
  const like = $('skills-select-like');
  const others = !project && agent && state.tab === 'off' ? state.agents.filter(item => item.id !== agent.id) : [];
  like.hidden = !others.length;
  like.disabled = locked;
  if (others.length) {
    const options = [`<option value="">参照其他 Agent 选…</option>`, ...others.map(item => {
      const n = likeCandidates(item.id, agent.id).length;
      return `<option value="${escape(item.id)}"${n ? '' : ' disabled'}>${escape(n ? `选中 ${item.name} 有、这里还没有的 ${n} 个` : `${item.name} 有的这里都有`)}</option>`;
    })].join('');
    // 和上次拼的比，不和读回来的 innerHTML 比；内容没变就不重写，免得展开中的下拉被收起。
    if (like.dataset.options !== options) {
      like.innerHTML = options;
      like.dataset.options = options;
      like.value = '';
    }
  }
}

/* 启用到…：技能只选一次、目标只选一次，确认后统一放进待应用栏，一次应用、整批撤销。 */
function assignToNote(split) {
  return [split.adds.length ? `新增 ${split.adds.length} 个` : '没有要新增的',
    split.on ? `${split.on} 个已启用` : '', split.busy ? `${split.busy} 个正在处理` : '',
    split.off ? `${split.off} 个已由你停用，跳过` : ''].filter(Boolean).join('，');
}

function renderAssignTo(names) {
  const current = state.project ? null : currentAgent();
  const activeProject = typeof currentProject === 'function' ? currentProject() : null;
  const hasProjects = (state.projects || []).length > 0;
  const agentHtml = (hasProjects ? '<p class="assign-to-group-title">全局 Agent</p>' : '') + state.agents.map(agent => {
    const split = batchSplit(names, agent.id);
    const adds = split.adds.length;
    const on = adds && state.tab === 'off' && agent.id === current?.id;
    return `<label class="check-hit">${swatch(agent.id)}<input type="checkbox" data-assign-to="${escape(agent.id)}"${on ? ' checked' : ''}${adds ? '' : ' disabled'}>
      <span>${escape(agent.name)}</span><span class="assign-to-note">${escape(assignToNote(split))}</span></label>`;
  }).join('');
  const projectHtml = hasProjects
    ? '<p class="assign-to-group-title">项目</p>' + state.projects.map(project => {
      const unavailable = Boolean(project.missing || project.blocked);
      const split = batchProjectSplit(names, project.id);
      const adds = split.adds.length;
      const on = adds && state.tab === 'off' && project.id === activeProject?.id;
      const note = project.missing ? '未找到文件夹' : project.blocked ? '位置需核对' : assignToNote(split);
      return `<label class="check-hit">${icon('folder')}<input type="checkbox" data-assign-to-project="${escape(project.id)}"${on ? ' checked' : ''}${unavailable || !adds ? ' disabled' : ''}>
        <span>${escape(project.name)}</span><span class="assign-to-note">${escape(note)}</span></label>`;
    }).join('')
    : '';
  $('assign-to-agents').innerHTML = agentHtml + projectHtml;
  $('assign-to-skills').innerHTML = `<summary>查看已选的 ${names.length} 个技能</summary>
    <ul class="confirm-items">${confirmItems(names.map(name => ({name})))}</ul>`;
  $('assign-to-skills').open = false;
  updateAssignToOk(names);
}

const assignToPicked = () => ({
  agents: [...$('assign-to-agents').querySelectorAll('[data-assign-to]:checked')].map(input => input.dataset.assignTo).filter(Boolean),
  projects: [...$('assign-to-agents').querySelectorAll('[data-assign-to-project]:checked')].map(input => input.dataset.assignToProject).filter(Boolean),
});

function updateAssignToOk(names) {
  const picked = assignToPicked();
  const agentTotal = picked.agents.reduce((sum, id) => sum + batchAdds(names, id).length, 0);
  const projectTotal = picked.projects.reduce((sum, id) => sum + batchProjectAdds(names, id).length, 0);
  const total = agentTotal + projectTotal;
  const count = picked.agents.length + picked.projects.length;
  const ok = $('assign-to-ok');
  ok.disabled = !count || Boolean(writeBusy);
  const targetLabel = picked.agents.length && picked.projects.length ? `${count} 个目标`
    : picked.projects.length ? `${picked.projects.length} 个项目`
    : `${picked.agents.length} 个 Agent`;
  ok.textContent = count ? `给 ${targetLabel} 启用（共 ${total} 处）` : ((state.projects || []).length ? '请选择启用目标' : '请选择 Agent');
  $('assign-to-summary').textContent = (state.projects || []).length
    ? `已选 ${names.length} 个技能，选择要启用到哪些全局 Agent 或项目。`
    : `已选 ${names.length} 个技能，选择要启用到哪些 Agent。`;
}

/* 默认针对已选的技能；装好后跳过来时直接传入刚装的这几个，不动用户原有的勾选。 */
function openAssignTo(given = null) {
  if (skillSelectionLocked()) return;
  // 只有传进来的确实是名单才用它（按钮点击会传入事件对象），否则按已选的技能。
  const names = (Array.isArray(given) ? given : [...state.skillSelected]).filter(batchSelectable);
  if (!names.length) return;
  const dialog = $('assign-to-dialog');
  renderAssignTo(names);
  dialog.returnValue = '';
  dialog._names = names;
  dialog.showModal();
}

/* 关窗后的处理：取消不动；确认时被锁住就说一声，选择保留。 */
function finishAssignTo(result, names, picked) {
  const agentIds = Array.isArray(picked) ? picked : (picked?.agents || []);
  const projectIds = Array.isArray(picked) ? [] : (picked?.projects || []);
  if (result !== 'ok' || !names.length || (!agentIds.length && !projectIds.length)) return 0;
  if (skillSelectionLocked()) {
    toast({text: '正在处理其他改动，选择已保留，稍后再试。'});
    return 0;
  }
  return stageBatchAssignments(names, agentIds, projectIds);
}

/* 一次放进待应用栏：已启用、处理中、已由你停用的跳过，没有新增的目标不动。返回放进去的处数。 */
function stageBatchAssignments(names, agentIds, projectIds = []) {
  let staged = 0;
  for (const agentId of agentIds) {
    const adds = batchAdds(names, agentId);
    if (adds.length && changeAssignments(adds, agentId, true)) staged += adds.length;
  }
  for (const projectId of projectIds) {
    const adds = batchProjectAdds(names, projectId);
    if (adds.length && changeProjectAssignments(adds, projectId, true)) staged += adds.length;
  }
  if (staged) {
    // 只去掉这一批，用户另外勾着的保留。
    for (const name of names) state.skillSelected.delete(name);
    renderSkillSelection(currentAgent(), typeof currentProject === 'function' ? currentProject() : null);
  }
  return staged;
}

$('assign-to-agents').addEventListener('change', () => updateAssignToOk($('assign-to-dialog')._names || []));

// 「取消」不是提交按钮，在勾选框上按回车会落到「启用」（没选 Agent 时它是禁用的）。
$('assign-to-cancel').addEventListener('click', () => $('assign-to-dialog').close('cancel'));

$('assign-to-dialog').addEventListener('close', () => {
  const dialog = $('assign-to-dialog');
  const names = dialog._names || [];
  dialog._names = null;
  if (finishAssignTo(dialog.returnValue, names, assignToPicked())) {
    $('action-summary').tabIndex = -1;
    $('action-summary').focus({preventScroll: true});
  }
});

/* 右边顶部：agent 名字、技能数和生效方式、占用条。
   “和谁共用一个技能文件夹”要等 /api/agents 回来才知道，所以单独成一个函数，回来后再画一次。 */
function shareHtml(names, note) {
  if (!names.length) return '';
  return `<span class="agent-share">${icon('link')}和 ${escape(names.join('、'))} 共用${hint(note)}</span>`;
}

function renderProjectNotices(project) {
  const box = $('project-notices');
  if (!box) return;
  if (!project) {
    box.hidden = true;
    box.innerHTML = '';
    return;
  }
  const locked = Boolean(writeBusy) || !state.table?.write_allowed;
  const banners = [];
  if (project.missing) {
    banners.push(`<div class="banner banner-warn"><div class="banner-row">
      ${icon('warning')}<span class="note-line">未找到项目文件夹，可能已被移动或外置磁盘未连接。</span>
      <span class="banner-actions">
        <button class="btn btn-small" type="button" data-project-move="${escape(project.id)}"${locked ? ' disabled' : ''}>更改位置</button>
        <button class="btn btn-small btn-quiet" type="button" data-project-remove="${escape(project.id)}"${locked ? ' disabled' : ''}>不再管理此项目</button>
      </span>
    </div></div>`);
  } else if (project.blocked) {
    banners.push(`<div class="banner banner-warn"><div class="banner-row">
      ${icon('warning')}<span class="note-line">此项目文件夹的位置需要核对，暂无法调整技能。</span>
      <span class="banner-actions">
        <button class="btn btn-small" type="button" data-project-move="${escape(project.id)}"${locked ? ' disabled' : ''}>更改位置</button>
        <button class="btn btn-small btn-quiet" type="button" data-project-remove="${escape(project.id)}"${locked ? ' disabled' : ''}>不再管理此项目</button>
      </span>
    </div></div>`);
  } else {
    const diffs = projectDifferentCopies(project);
    const manageable = projectManageableCopies(project);
    if (diffs.length) {
      banners.push(`<div class="banner banner-warn"><div class="banner-row">
        ${icon('warning')}<span class="note-line">发现 ${diffs.length} 个与技能库内容不同的项目副本，可核对后决定保留原文件或切换。</span>
        <span class="banner-actions">
          <button class="btn btn-small" type="button" data-project-copies="${escape(project.id)}"${locked ? ' disabled' : ''}>核对副本</button>
        </span>
      </div></div>`);
    } else if (manageable.length) {
      banners.push(`<div class="banner"><div class="banner-row">
        ${icon('inbox')}<span class="note-line">项目内有 ${manageable.length} 个独立技能副本（未改动原文件），可按需核对或收进技能库。</span>
        <span class="banner-actions">
          <button class="btn btn-small" type="button" data-project-copies="${escape(project.id)}"${locked ? ' disabled' : ''}>查看副本</button>
        </span>
      </div></div>`);
    }
    for (const warning of project.warnings || []) {
      banners.push(`<div class="banner"><div class="banner-row">${icon('info')}<span class="note-line">${escape(warning)}</span></div></div>`);
    }
  }
  box.innerHTML = banners.join('');
  box.hidden = !banners.length;
}

function renderAgentHead() {
  const head = $('agent-head');
  const project = currentProject();
  if (state.table && project) {
    const load = projectLoad(project.id);
    const locked = Boolean(writeBusy) || !state.table.write_allowed;
    const delta = load.tokensAfter - load.tokensNow;
    const deltaText = delta ? ` → ${tokenText(load.tokensAfter)}（${delta > 0 ? '+' : '−'}${tokenText(Math.abs(delta))}）` : '';
    head.classList.add('is-project');
    globalThis.SPPixel?.terrain('skills', null);
    head.innerHTML = `<div class="project-head-main">
        <h2>${icon('folder')}${escape(project.name)}</h2>
        <span class="project-head-path" title="${escape(project.path)}">${escape(project.path)}</span>
        <p class="project-head-meta"><span>${load.countNow} 个专属技能 · 进入此项目时单次对话额外占用约 <b>${tokenText(load.tokensNow)} Token</b>${escape(deltaText)}</span>${hint('专属技能只在这个项目文件夹内加载，不占其他项目的对话空间；适用于本机常规 Agent。')}</p>
      </div>
      <div class="project-head-actions">
        <button class="btn btn-small" type="button" data-project-move="${escape(project.id)}"${locked ? ' disabled' : ''}>更改位置</button>
        <button class="btn btn-small btn-quiet" type="button" data-project-remove="${escape(project.id)}"${locked ? ' disabled' : ''}>不再管理此项目</button>
      </div>`;
    renderProjectNotices(project);
    return;
  }
  head.classList.remove('is-project');
  renderProjectNotices(null);
  const agent = currentAgent();
  if (!state.table || !agent) { head.innerHTML = ''; return; }
  globalThis.SPPixel?.terrain('skills', agent.id);
  const {loads, max} = allAgentLoads();
  const load = loads[agent.id];
  const facts = [`${load.countNow} 个技能`, agent.activation_text || ''].filter(Boolean).join(' · ');
  const shared = (state.catalog.get(agent.id)?.shared_with || []).map(nameOf);
  // 后台写好的说明（共用时哪些技能会自动停用）挑出提到这个 agent 的几句
  const notes = (state.table.notes || []).filter(note => note.includes(agent.name)).join('');
  const sharing = shareHtml(shared, notes || `${agent.name} 和 ${shared.join('、')} 读的是同一个技能文件夹。`);
  head.innerHTML = `<h2>${swatch(agent.id)}${escape(agent.name)}</h2>
    <p><span>${escape(facts)}</span>${sharing}</p>
    ${loadHtml(agent.id, load, max, true)}`;
}

let skillsDirty = false;

function renderSkillTable() {
  if (state.page !== 'skills') {
    skillsDirty = true;
    return;
  }
  skillsDirty = false;
  const project = currentProject();
  const agent = project ? null : currentAgent();
  if (!state.table || (!agent && !project)) {
    $('agent-head').innerHTML = '';
    renderProjectNotices(null);
    $('skills-tabs').innerHTML = '';
    $('skills-filters').innerHTML = '';
    $('skills-list').innerHTML = '<p class="empty">正在读取技能列表…</p>';
    renderSkillSelection(null, null);
    listedSkillNames = [];
    $('tags-batch').hidden = true;
    return;
  }
  renderAgentHead();

  const skills = state.table.skills;
  if (project) {
    const manageable = skills.filter(skill => !skill.read_only);
    const nOn = manageable.filter(skill => projectAssignedNow(skill.name, project.id)).length;
    const nOff = manageable.length - nOn;
    if (state.tab === 'external') state.tab = 'on';
    renderButtons($('skills-tabs'), `<button class="seg" data-tab="on" aria-pressed="${state.tab === 'on'}">已启用<span class="n">${nOn}</span></button>
      <button class="seg" data-tab="off" aria-pressed="${state.tab === 'off'}">未启用<span class="n">${nOff}</span></button>`, 'data-tab');
    $('skills-search').placeholder = `搜索 ${project.name} 的技能`;

    const query = $('skills-search').value.trim().toLowerCase();
    const matches = skill => matchesQuery(skill, query);
    const pending = manageable.filter(skill => updateRow(skill.name));
    if (state.chip === UPDATES_CHIP && !pending.length) state.chip = '';
    const view = `project:${project.id}|${state.tab}`;
    if (justToggled.view !== view) { justToggled.view = view; justToggled.names.clear(); }
    const inTab = manageable.filter(skill => justToggled.names.has(skill.name)
      || (state.tab === 'on' ? projectAssignedNow(skill.name, project.id) : !projectAssignedNow(skill.name, project.id))).filter(matches);
    const withUpdate = pending.filter(matches);
    const scope = state.chip === UPDATES_CHIP ? withUpdate : inTab;
    const hasTag = skill => !state.tag || (skill.tags || []).includes(state.tag);
    const inChip = skill => !state.chip || state.chip === UPDATES_CHIP || groupOf(skill.name) === state.chip;
    const rows = scope.filter(inChip).filter(hasTag);
    $('skills-browser').style.removeProperty('--c');
    renderSkillFilters({skills: manageable, inTab, withUpdate, scope, hasTag, inChip});
    $('skills-result-title').textContent = [state.chip === UPDATES_CHIP ? '有新版' : state.chip || '全部技能', state.tag].filter(Boolean).join(' · ');
    $('skills-result-count').textContent = `${rows.length} 个技能`;
    $('skills-clear-filters').hidden = !state.chip && !state.tag;

    const empty = query ? emptyInner('search', '未找到匹配技能')
      : state.chip || state.tag ? emptyInner('skills', '该分类下暂无技能', '<button class="link-btn" data-empty="all">查看全部</button>')
      : state.tab === 'on' ? emptyInner('skills', `${project.name} 暂未启用专属技能`, '<button class="link-btn" data-empty="off">前往「未启用」</button>')
      : emptyInner('check-circle', '全部技能已在此项目启用');
    $('skills-list').classList.toggle('is-readonly', !state.table.write_allowed || Boolean(project.missing || project.blocked));
    const rowEntries = [];
    for (const group of groupedRows(rows)) {
      rowEntries.push({
        key: `group:${group.name}`,
        html: `<div class="list-group-head"><strong>${escape(group.name)}</strong><span>${group.skills.length} 个</span></div>`,
      });
      for (const skill of group.skills) {
        rowEntries.push({key: `skill:${skill.name}`, html: projectSkillRowHtml(skill, project)});
      }
    }
    renderSkillList(
      rowEntries.length ? rowEntries.map(entry => entry.html).join('') : `<div class="empty">${empty}</div>`,
      rowEntries.length ? rowEntries : null,
      skillScope === skillListScope(project) + $('skills-search').value,
    );
    renderSkillSelection(null, project);
    listedSkillNames = rows.map(skill => skill.name);
    renderTagsBatchButton();
    animateSkillResults(project);
    $('labels-hint').hidden = Boolean(state.table.groups?.length) || state.table.llm_configured;
    scheduleFilterRailFit();
    return;
  }
  const nOn = skills.filter(skill => assignedNow(skill.name, agent.id)).length;
  const nOff = skills.filter(skill => !skill.read_only && !assignedNow(skill.name, agent.id)).length;
  const nExternal = skills.filter(skill => skill.read_only).length;
  if (!nExternal && state.tab === 'external') state.tab = 'on';
  renderButtons($('skills-tabs'), `<button class="seg" data-tab="on" aria-pressed="${state.tab === 'on'}">已启用<span class="n">${nOn}</span></button>
    <button class="seg" data-tab="off" aria-pressed="${state.tab === 'off'}">未启用<span class="n">${nOff}</span></button>
    ${nExternal ? `<button class="seg" data-tab="external" aria-pressed="${state.tab === 'external'}">外部维护<span class="n">${nExternal}</span></button>` : ''}`, 'data-tab');
  $('skills-search').placeholder = `搜索 ${agent.name} 的技能`;

  const query = $('skills-search').value.trim().toLowerCase();
  const matches = skill => matchesQuery(skill, query);
  const pending = skills.filter(skill => !skill.read_only && updateRow(skill.name));
  if (state.chip === UPDATES_CHIP && !pending.length) state.chip = '';   // 都更新完了，回到全部
  // 刚拨过的技能先留在原处，换栏、换 Agent 或离开这一页后再归位，免得下面的行突然上移。
  const view = agent.id + '|' + state.tab;
  if (justToggled.view !== view) { justToggled.view = view; justToggled.names.clear(); }
  const inTab = skills.filter(skill => state.tab === 'external' ? skill.read_only
    : (!skill.read_only && justToggled.names.has(skill.name))
      || (state.tab === 'on' ? assignedNow(skill.name, agent.id) : !skill.read_only && !assignedNow(skill.name, agent.id))).filter(matches);
  const withUpdate = pending.filter(matches);   // 有新版的不分“在用 / 可以加的”
  const scope = state.chip === UPDATES_CHIP ? withUpdate : inTab;
  const hasTag = skill => !state.tag || (skill.tags || []).includes(state.tag);
  const inChip = skill => !state.chip || state.chip === UPDATES_CHIP || groupOf(skill.name) === state.chip;
  const rows = scope.filter(inChip).filter(hasTag);
  $('skills-browser').style.setProperty('--c', agentColor(agent.id));
  renderSkillFilters({skills, inTab, withUpdate, scope, hasTag, inChip});
  $('skills-result-title').textContent = [state.chip === UPDATES_CHIP ? '有新版' : state.chip || '全部技能', state.tag].filter(Boolean).join(' · ');
  $('skills-result-count').textContent = `${rows.length} 个技能`;
  $('skills-clear-filters').hidden = !state.chip && !state.tag;

  // 空的时候只说一句话，需要下一步的给一个按钮，不写操作说明
  const empty = query ? emptyInner('search', '未找到匹配技能')
    : state.chip || state.tag ? emptyInner('skills', '该分类下暂无技能', '<button class="link-btn" data-empty="all">查看全部</button>')
    : state.tab === 'on' ? emptyInner('skills', `${agent.name} 暂未启用技能`, '<button class="link-btn" data-empty="off">前往「未启用」</button>')
    : emptyInner('check-circle', '全部技能已在此启用');
  $('skills-list').classList.toggle('is-readonly', !state.table.write_allowed);
  const rowEntries = [];
  for (const group of groupedRows(rows)) {
    rowEntries.push({
      key: `group:${group.name}`,
      html: `<div class="list-group-head"><strong>${escape(group.name)}</strong><span>${group.skills.length} 个</span></div>`,
    });
    for (const skill of group.skills) {
      rowEntries.push({key: `skill:${skill.name}`, html: skillRowHtml(skill, agent)});
    }
  }
  renderSkillList(
    rowEntries.length ? rowEntries.map(entry => entry.html).join('') : `<div class="empty">${empty}</div>`,
    rowEntries.length ? rowEntries : null,
    skillScope === skillListScope(agent) + $('skills-search').value,
  );
  renderSkillSelection(agent);
  listedSkillNames = rows.filter(skill => !skill.read_only).map(skill => skill.name);
  renderTagsBatchButton();
  animateSkillResults(agent);
  $('labels-hint').hidden = Boolean(state.table.groups?.length) || state.table.llm_configured;
  scheduleFilterRailFit();
}

function pendingChanges() {
  if (!state.table) return [];
  const keyOf = change => change.project ? `${change.skill}|project:${change.project}` : `${change.skill}|${change.agent}`;
  const changes = state.table.skills.filter(skill => !skill.read_only).flatMap(skill => state.agents
    .filter(agent => assignedAfter(skill.name, agent.id) !== assignedNow(skill.name, agent.id))
    .map(agent => ({skill: skill.name, agent: agent.id, enabled: assignedAfter(skill.name, agent.id)})));
  for (const skill of state.table.skills.filter(s => !s.read_only)) {
    for (const project of state.projects || []) {
      const after = projectAssignedAfter(skill.name, project.id);
      if (after !== projectAssignedNow(skill.name, project.id)) {
        const intent = state.assignmentIntents.get(`${skill.name}|project:${project.id}`);
        changes.push({
          skill: skill.name,
          project: project.id,
          enabled: after,
          ...(intent?.withdraw_global ? {withdraw_global: true} : {}),
        });
      }
    }
  }
  for (const change of state.pending?.changes || []) {
    if (!state.skillIndex.has(change.skill) && !change.project && assignedAfter(change.skill, change.agent) !== assignedNow(change.skill, change.agent)) changes.push(change);
  }
  for (const intent of state.assignmentIntents.values()) {
    const key = keyOf(intent);
    if (!changes.some(c => keyOf(c) === key) &&
        (state.pending?.conflicts || []).some(c => keyOf(c) === key)) changes.push(intent);
  }
  return changes;
}

/* “将为 Claude 启用 2 个、将为项目「NST」启用 1 个”。 */
function changeSummary(changes) {
  const parts = [];
  for (const agent of state.agents) {
    const added = changes.filter(c => c.agent === agent.id && c.enabled).length;
    const removed = changes.filter(c => c.agent === agent.id && !c.enabled).length;
    if (added) parts.push(`将为 ${agent.name} 启用 ${added} 个`);
    if (removed) parts.push(`从 ${agent.name} 撤下 ${removed} 个`);
  }
  for (const project of state.projects || []) {
    const added = changes.filter(c => c.project === project.id && c.enabled).length;
    const removed = changes.filter(c => c.project === project.id && !c.enabled).length;
    if (added) parts.push(`将为项目「${project.name}」启用 ${added} 个`);
    if (removed) parts.push(`从项目「${project.name}」撤下 ${removed} 个`);
  }
  return parts.join('、');
}

/* 后台的说法是“将给 Claude 加 2 个”；做完以后改成过去时。 */
function pastTense(message) {
  return String(message || '').replace(/将给/g, '给').replace(/将解除/g, '已解除').replace(/将更新/g, '已更新').replace(/加 (\d+) 个/g, '加了 $1 个').replace(/撤下 (\d+) 个/g, '撤下了 $1 个');
}

/* 操作记录和完成提示直接写出是哪个技能，不用展开才知道。 */
function namedMessage(message, skills = []) {
  const text = pastTense(message);
  const names = (skills || []).map(name => `「${titleOf(name)}」`);
  if (!names.length || !/加了 \d+ 个|撤下了 \d+ 个/.test(text)) return text;
  if (names.length === 1) return text.replace(/加了 1 个/g, `启用了${names[0]}`).replace(/撤下了 1 个/g, `撤下了${names[0]}`);
  return `${text}：${names.slice(0, 3).join('')}${names.length > 3 ? '等' : ''}`;
}

/* 底部托盘：每一处改动一行，自动带上的写明原因；手动改的每处都能单独“不改这处”。 */
function renderSkillsActionBar() {
  if (typeof quickApplying === 'function' && quickApplying() && state.page !== 'cleanup') {
    if (state.page === 'plugins') renderPlugins();
    return hideActionBar();
  }
  if (state.page === 'plugins') renderPlugins();
  // 清理页有勾选时，底部只归清理页：后台任务结束后的分配预览不能把它换成技能页托盘。
  if (state.page === 'cleanup' && cleanupSelection().size) return renderCleanupActionBar();
  const changes = pendingChanges();
  if (!changes.length || !state.table) return hideActionBar();
  const items = changes.map(change => {
    if (change.project) {
      const project = state.projectIndex.get(change.project);
      const skill = state.skillIndex.get(change.skill);
      const users = change.enabled ? [] : state.table.skills
        .filter(item => item.requires.includes(change.skill) && projectAssignedAfter(item.name, change.project))
        .map(item => `「${titleOf(item.name)}」`);
      const conflict = state.pending?.conflicts?.find(c => c.skill === change.skill && c.project === change.project);
      const why = conflict ? `<small class="warn">${escape(conflict.message)}</small>`
        : users.length ? `<small class="warn">注意：此项目的 ${escape(users.join(''))}仍依赖此技能</small>` : '';
      const withdrawOpt = change.enabled && skill && !conflict
        ? withdrawGlobalControlHtml(skill, change.project, Boolean(change.withdraw_global), Boolean(assignmentSubmitting || writeBusy))
        : '';
      return `<li><span class="action-agent">${icon('folder')}${escape(project?.name || change.project)}</span>
        <p>${change.enabled ? '启用' : '<span class="verb-off">撤下</span>'}「${escape(titleOf(change.skill))}」${why}${withdrawOpt}</p>
        <button class="btn btn-quiet btn-small" data-revert-skill="${escape(change.skill)}" data-revert-project="${escape(change.project)}" ${assignmentSubmitting ? 'disabled' : ''}>放弃此项</button></li>`;
    }
    const agent = state.agents.find(item => item.id === change.agent);
    const because = autoAddedBy(change.skill, change.agent);
    const users = change.enabled ? [] : state.table.skills
      .filter(skill => skill.requires.includes(change.skill) && assignedAfter(skill.name, change.agent))
      .map(skill => `「${titleOf(skill.name)}」`);
    const conflict = state.pending?.conflicts?.find(c => c.skill === change.skill && c.agent === change.agent);
    const why = conflict ? `<small class="warn">${escape(conflict.message)}</small>`
      : because ? `<small>依赖关联：「${escape(titleOf(because))}」需要此技能，已自动勾选</small>`
      : users.length ? `<small class="warn">注意：${escape(users.join(''))}仍依赖此技能</small>` : '';
    const release = state.pending?.release_warnings?.find(w => w.skill === change.skill && w.agent === change.agent);
    const plugin = state.table.skills.find(skill => skill.name === change.skill)?.plugin_notes?.[change.agent];
    const pluginNote = release?.message || plugin;
    return `<li><span class="action-agent">${swatch(change.agent)}${escape(agent?.name || change.agent)}</span>
      <p>${change.enabled ? '启用' : '<span class="verb-off">撤下</span>'}「${escape(titleOf(change.skill))}」${why}${pluginNote ? `<small class="warn">${escape(pluginNote)}</small>` : ''}</p>
      ${because && !conflict ? '' : `<button class="btn btn-quiet btn-small" data-revert-skill="${escape(change.skill)}" data-revert-agent="${escape(change.agent)}" ${assignmentSubmitting ? 'disabled' : ''}>放弃此项</button>`}</li>`;
  }).join('');
  const paths = state.pending?.path_warnings || [];
  const extra = paths.length ? `<details><summary>有 ${paths.length} 份文件引用了当前技能位置，应用后可能需要调整引用</summary>
      <ul>${paths.map(warning => `<li class="mono">${pathLabel(warning.file)}</li>`).join('')}</ul></details>` : '';
  const removing = changes.some(change => !change.enabled);
  const blocked = conflictKeys();
  const rest = changes.filter(change => !blocked.has(change.project ? `${change.skill}|project:${change.project}` : `${change.skill}|${change.agent}`)).length;
  const checking = previewBusy;
  const problem = previewProblem?.message || '';
  const note = problem ? problem
    : checking ? '正在核对…'
    : blocked.size ? (rest
      ? `有 ${blocked.size} 处无法应用，原因已在下方标出；去掉这几处后会重新核对其余 ${rest} 处。`
      : `有 ${blocked.size} 处无法应用，原因已在下方标出；去掉这几处即可。`)
    : changeSummary(changes) + (removing ? '（撤下的技能保留在本地，随时可恢复）' : '');
  showActionBar({
    text: `有 ${changes.length} 处待应用的改动`,
    note,
    items,
    extra: extra + (problem ? feedbackButton(previewProblem?.error_id) : ''),
    buttons: [
      {label: '全部放弃', kind: 'btn btn-quiet', disabled: assignmentSubmitting, action: () => discardPending()},
      ...(problem && !checking ? [{label: '重新核对', kind: 'btn', disabled: assignmentSubmitting, action: () => retryAssignmentPreview()}] : []),
      ...(blocked.size && !checking ? [{label: `去掉这 ${blocked.size} 处`, kind: 'btn',
        disabled: assignmentSubmitting || Boolean(writeBusy), action: () => discardConflicts()}] : []),
      {label: checking ? '正在核对…' : `应用更改 (${changes.length})`, kind: 'btn btn-primary',
        disabled: checking || Boolean(problem) || blocked.size > 0 || assignmentSubmitting || Boolean(writeBusy) || jobsBlocked() || !state.table.write_allowed,
        action: button => applyAssignment(button)},
    ],
  });
}

/* 拨开关：先改草稿并立刻重画（不等网络），再合并着发预览请求。
   每次拨动都会让在途的预览结果作废，所以旧结果永远不会盖掉新的改动；
   100 毫秒内的连续拨动还会合并成一次请求。 */
function invalidatePreview() {
  const next = ++previewSequence;
  // 停掉已经发出的核对。序号先变，这次的返回和报错都不能再改页面。
  previewController?.abort();
  previewController = null;
  return next;
}

function schedulePreview({renderBar = true} = {}) {
  clearTimeout(previewTimer);
  previewProblem = null;
  previewBusy = true;
  state.pending = null;
  previewTimer = setTimeout(runPreview, PREVIEW_DEBOUNCE_MS);
  if (renderBar && state.table && (state.page === 'skills' || state.page === 'plugins')) renderSkillsActionBar();
}

function previewFailure(message) {
  const text = String(message || '没核对上').replace(/[。．.]+$/u, '');
  return `${text}。你的选择还在。`;
}

function rememberPreviewFailure(error) {
  // 任务还在写文件时，这次核对失败先不打扰；任务结束后会再核对一次。
  if (jobsHasActive()) return;
  previewProblem = {error_id: error?.error_id, message: error?.name === 'AbortError'
    ? '核对时间太长，已停下来。你的选择还在。'
    : previewFailure(error?.message)};
  toast({error_id: previewProblem.error_id, text: previewProblem.message, tone: 'error', sticky: true});
}

function retryAssignmentPreview() {
  if (assignmentSubmitting || !state.assignmentIntents.size) return;
  invalidatePreview();
  schedulePreview();
}

function renderAssignmentViews() {
  renderSkillTable();
  renderAgentSummary();
  renderSkillsActionBar();
  if (state.detail) renderDetail(true);
}

async function runPreview() {
  // 这次请求认领当前的序号；期间只要有人再拨，序号就会变，结果直接作废。
  const sequence = previewSequence;
  if (!state.assignmentIntents.size) return;
  previewBusy = true;
  previewProblem = null;
  const controller = new AbortController();
  previewController = controller;
  const timer = setTimeout(() => controller.abort(), PREVIEW_TIMEOUT_MS);
  if (state.page === 'skills' || state.page === 'plugins') renderSkillsActionBar();
  try {
    const result = await api('/api/assignment/preview', {
      changes: [...state.assignmentIntents.values()], recheck: true, review_external: true,
    }, {signal: controller.signal});
    if (sequence !== previewSequence) return;
    if (result?.superseded) {
      rememberPreviewFailure({message: '核对被打断了，请重新核对'});
      return;
    }
    previewProblem = null;
    acceptAssignmentPlan(result);
    scheduleQuickApply(sequence);
  } catch (error) {
    if (sequence !== previewSequence) return;
    // 失败、超时都不撤销用户的选择。
    rememberPreviewFailure(error);
  } finally {
    clearTimeout(timer);
    if (previewController === controller) previewController = null;
    // 只有最新那次请求负责收起忙碌态；被作废的旧请求不改页面。
    if (sequence === previewSequence) {
      previewBusy = false;
      renderAssignmentViews();
    }
  }
}

function acceptAssignmentPlan(plan) {
  state.pending = plan;
  state.saved = plan.base_assignments || state.saved;
  state.draft = plan.assignments;
  if (plan.project_assignments) {
    state.projectDraft = clone(plan.project_assignments);
  }
  state.autoAdded = new Map((plan.auto_added || []).map(item => [item.skill + '|' + item.agent, item.because]));
  const hasProjectIntents = [...state.assignmentIntents.values()].some(intent => intent.project);
  if (!hasProjectIntents && plan.changes?.length === 0 && !plan.conflicts?.length) state.assignmentIntents.clear();
}

function discardPending() {
  clearTimeout(previewTimer);
  invalidatePreview();
  previewBusy = false;
  previewProblem = null;
  state.draft = clone(state.saved);
  if (state.projectSaved) state.projectDraft = clone(state.projectSaved);
  state.pending = null;
  state.assignmentIntents.clear();
  state.autoAdded = new Map();
  renderAssignmentViews();
}

function setDraft(name, agentId, enabled) {
  const selected = new Set(state.draft[name] || []);
  if (enabled) selected.add(agentId); else selected.delete(agentId);
  state.draft[name] = [...selected];
  if (typeof draftVersion === 'number') draftVersion++;
}

function setProjectDraft(name, projectId, enabled) {
  const selected = new Set(state.projectDraft[name] || []);
  if (enabled) selected.add(projectId); else selected.delete(projectId);
  state.projectDraft[name] = [...selected];
}

function syncGlobalWithdrawDraft(name) {
  const withdraw = [...state.assignmentIntents.values()].some(intent => intent.project && intent.skill === name && intent.enabled && intent.withdraw_global);
  const explicitGlobal = state.agents.some(agent => state.assignmentIntents.has(name + '|' + agent.id));
  if (explicitGlobal) return;
  if (withdraw) {
    state.draft[name] = [];
  } else {
    state.draft[name] = [...(state.saved[name] || [])];
  }
  if (typeof draftVersion === 'number') draftVersion++;
}

/* 关掉一个技能时，它自动带上的技能也一起退回原样，不留孤零零的依赖。 */
function revertAutos(name, agentId) {
  for (const [key, because] of [...state.autoAdded]) {
    const [skill, owner] = key.split('|');
    if (because !== name || owner !== agentId) continue;
    state.autoAdded.delete(key);
    setDraft(skill, owner, assignedNow(skill, owner));
    revertAutos(skill, owner);
  }
}

function changeAssignment(name, agentId, enabled) {
  const active = document.activeElement;
  const refocus = active?.dataset?.skill === name && active?.dataset?.agent === agentId
    ? (active.closest('#detail-body') ? '#detail-body' : '#skills-list') : null;
  if (changeAssignments([name], agentId, enabled) && refocus) {
    document.querySelector(`${refocus} [data-skill="${CSS.escape(name)}"][data-agent="${CSS.escape(agentId)}"]`)?.focus();
  }
}

function changeAssignments(names, agentId, enabled, {localDuplicate = false} = {}) {
  if (writeBusy || !state.table?.write_allowed) return false;
  let changed = false;
  for (const name of names) {
    const key = name + '|' + agentId;
    if (state.skillIndex.get(name)?.read_only || submittingAssignmentKeys.has(key) || assignmentJobAt(name, agentId)) continue;
    setDraft(name, agentId, enabled);
    if (enabled === assignedNow(name, agentId)) state.assignmentIntents.delete(key);
    else state.assignmentIntents.set(key, {skill: name, agent: agentId, enabled,
      ...(localDuplicate ? {local_duplicate: true} : {})});
    if (!enabled) revertAutos(name, agentId);
    changed = true;
  }
  if (!changed) return false;
  if (!pendingChanges().length) {
    discardPending();
  } else {
    // 先作废在途的预览结果，再记下这一次；这样第二次拨动不会被第一个请求的返回盖掉。
    invalidatePreview();
    previewProblem = null;
    previewBusy = true;
    state.pending = null;
    renderAssignmentViews();
    schedulePreview({renderBar: false});
  }
  return true;
}

function changeProjectAssignment(name, projectId, enabled) {
  const active = document.activeElement;
  const refocus = active?.dataset?.skill === name && active?.dataset?.project === projectId
    ? (active.closest('#detail-body') ? '#detail-body' : '#skills-list') : null;
  if (changeProjectAssignments([name], projectId, enabled) && refocus) {
    document.querySelector(`${refocus} [data-skill="${CSS.escape(name)}"][data-project="${CSS.escape(projectId)}"]`)?.focus();
  }
}

function changeProjectAssignments(names, projectId, enabled, {withdrawGlobal = false} = {}) {
  const project = state.projectIndex.get(projectId);
  if (writeBusy || !state.table?.write_allowed || !project || project.missing || project.blocked) return false;
  let changed = false;
  for (const name of names) {
    const key = `${name}|project:${projectId}`;
    if (state.skillIndex.get(name)?.read_only || submittingAssignmentKeys.has(key) || projectJobAt(name, projectId)) continue;
    setProjectDraft(name, projectId, enabled);
    if (enabled === projectAssignedNow(name, projectId)) {
      state.assignmentIntents.delete(key);
    } else {
      state.assignmentIntents.set(key, {
        skill: name,
        project: projectId,
        enabled,
        ...(enabled && withdrawGlobal ? {withdraw_global: true} : {}),
      });
    }
    syncGlobalWithdrawDraft(name);
    changed = true;
  }
  if (!changed) return false;
  if (!pendingChanges().length) {
    discardPending();
  } else {
    invalidatePreview();
    previewProblem = null;
    previewBusy = true;
    state.pending = null;
    renderAssignmentViews();
    schedulePreview({renderBar: false});
  }
  return true;
}

function setWithdrawGlobal(name, projectId, checked) {
  if (assignmentSubmitting || writeBusy) return;
  const key = `${name}|project:${projectId}`;
  const intent = state.assignmentIntents.get(key);
  if (!intent || !intent.enabled) return;
  if (checked) intent.withdraw_global = true;
  else delete intent.withdraw_global;
  quickKeys.delete(key);
  syncGlobalWithdrawDraft(name);
  invalidatePreview();
  previewProblem = null;
  previewBusy = true;
  state.pending = null;
  renderAssignmentViews();
  schedulePreview({renderBar: false});
}

/* 走不通的改动按「技能|目标」去重：后端可能给同一处挂好几条原因。 */
const conflictKeys = () => new Set((state.pending?.conflicts || []).map(conflict => conflict.project ? `${conflict.skill}|project:${conflict.project}` : `${conflict.skill}|${conflict.agent}`));

/* 只放弃标出冲突的那几处，其余选择留着；按目标和方向分组，一组只重画、核对一次。 */
function discardConflicts() {
  const keys = conflictKeys();
  if (!keys.size || assignmentSubmitting || writeBusy) return;
  const agentGroups = new Map();
  const projectGroups = new Map();
  for (const key of keys) {
    const intent = state.assignmentIntents.get(key);
    if (!intent) continue;
    if (intent.project) {
      const back = projectAssignedNow(intent.skill, intent.project);
      const group = intent.project + '|' + back;
      if (!projectGroups.has(group)) projectGroups.set(group, {project: intent.project, enabled: back, names: []});
      projectGroups.get(group).names.push(intent.skill);
    } else {
      const back = assignedNow(intent.skill, intent.agent);
      const group = intent.agent + '|' + back;
      if (!agentGroups.has(group)) agentGroups.set(group, {agent: intent.agent, enabled: back, names: []});
      agentGroups.get(group).names.push(intent.skill);
    }
  }
  for (const {agent, enabled, names} of agentGroups.values()) changeAssignments(names, agent, enabled);
  for (const {project, enabled, names} of projectGroups.values()) changeProjectAssignments(names, project, enabled);
}

/* 单独拨开关：核对没有别的影响就直接生效，做完可以从提示条撤销。
   会牵连依赖、有冲突、要解除停用或有文件引用的，仍留在底部托盘里等用户确认；批量改动也走托盘。 */
const QUICK_APPLY_MS = 400;
const quickKeys = new Set();
let quickTimer = null;

function quickPlanClean(plan) {
  return Boolean(plan) && !plan.conflicts?.length && !plan.dependency_warnings?.length && !plan.release_warnings?.length
    && !plan.path_warnings?.length && !plan.auto_added?.length
    && ![...state.assignmentIntents.values()].some(intent => intent.withdraw_global)
    && (plan.changes || []).every(change => state.assignmentIntents.has(change.project ? `${change.skill}|project:${change.project}` : `${change.skill}|${change.agent}`));
}

function quickApplying() {
  return quickKeys.size > 0 && state.assignmentIntents.size > 0 && !previewProblem && !jobsBlocked()
    && [...state.assignmentIntents.keys()].every(key => quickKeys.has(key))
    && (!state.pending || quickPlanClean(state.pending));
}

function scheduleQuickApply(sequence) {
  clearTimeout(quickTimer);
  if (!quickApplying()) return;
  quickTimer = setTimeout(() => {
    if (sequence === previewSequence && !assignmentSubmitting && !writeBusy && quickApplying()) quickApply();
  }, QUICK_APPLY_MS);
}

async function quickApply() {
  const plan = state.pending;
  const submitted = [...state.assignmentIntents.values()];
  if (!plan || !submitted.length) return;
  assignmentSubmitting = true;
  submittingAssignmentKeys = new Set(submitted.map(change => change.project ? `${change.skill}|project:${change.project}` : `${change.skill}|${change.agent}`));
  try {
    const result = await submitJob({
      kind: 'assignment',
      changes: submitted,
      seen: {changes: plan.changes || [], release_warnings: [], dependency_warnings: [], path_warnings: []},
    }, {quiet: true});
    quickKeys.clear();
    if (result && state.page === 'skills') {
      for (const change of submitted) {
        const prefix = change.project ? `project:${change.project}|` : `${change.agent}|`;
        if (justToggled.view.startsWith(prefix)) justToggled.names.add(change.skill);
      }
    }
    if (result) dropSubmittedAssignment(submitted);
  } finally {
    assignmentSubmitting = false;
    submittingAssignmentKeys = new Set();
    // 没提交成功时选择还在，改由底部托盘接手。
    renderAssignmentViews();
  }
}

const toggleAssignment = (name, agentId) => {
  const key = name + '|' + agentId;
  // 托盘里已经有别的改动时，这一处也放进去，一起应用。
  const alone = [...state.assignmentIntents.keys()].every(item => quickKeys.has(item));
  if (!state.assignmentIntents.size) quickKeys.clear();
  if (alone) quickKeys.add(key);
  changeAssignment(name, agentId, !assignedAfter(name, agentId));
};

const toggleProjectAssignment = (name, projectId) => {
  const key = `${name}|project:${projectId}`;
  const nextEnabled = !projectAssignedAfter(name, projectId);
  const alsoGlobal = (state.saved[name] || []).length > 0;
  // 在项目里开启当前也在全局启用的技能时，留在底部托盘并展示「同时从全局撤下」一键选项，不自动偷撤也不抢先静默提交。
  const alone = [...state.assignmentIntents.keys()].every(item => quickKeys.has(item));
  if (!state.assignmentIntents.size) quickKeys.clear();
  if (alone && !(nextEnabled && alsoGlobal)) quickKeys.add(key);
  else quickKeys.delete(key);
  changeProjectAssignment(name, projectId, nextEnabled);
};

const revertChange = (name, agentId) => changeAssignment(name, agentId, assignedNow(name, agentId));
const revertProjectChange = (name, projectId) => changeProjectAssignment(name, projectId, projectAssignedNow(name, projectId));

/* 分配确认：按 Agent 和项目列出具体技能名。只有撤下才多问一句，加技能直接应用、事后可撤销。 */
function assignmentGroups(changes) {
  const groups = [];
  for (const agent of state.agents) {
    const removed = changes.filter(c => c.agent === agent.id && !c.enabled).map(c => ({name: c.skill}));
    if (removed.length) groups.push({label: `从 ${agent.name} 撤下 ${removed.length} 个`, items: removed});
  }
  for (const project of state.projects || []) {
    const removed = changes.filter(c => c.project === project.id && !c.enabled).map(c => ({name: c.skill}));
    if (removed.length) groups.push({label: `从项目「${project.name}」撤下 ${removed.length} 个`, items: removed});
  }
  return groups;
}

/* 提交成功后只移除这次提交的分配选择，其他没提交的改动仍留在托盘里。 */
function dropSubmittedAssignment(changes) {
  for (const change of changes) {
    const key = change.project ? `${change.skill}|project:${change.project}` : `${change.skill}|${change.agent}`;
    const current = state.assignmentIntents.get(key);
    if (current && current.enabled === change.enabled) state.assignmentIntents.delete(key);
  }
  state.pending = null;
  state.autoAdded = new Map();
  state.draft = clone(state.saved);
  if (state.projectSaved) state.projectDraft = clone(state.projectSaved);
  for (const intent of state.assignmentIntents.values()) {
    if (intent.project) {
      setProjectDraft(intent.skill, intent.project, intent.enabled);
      syncGlobalWithdrawDraft(intent.skill);
    } else {
      setDraft(intent.skill, intent.agent, intent.enabled);
    }
  }
  if (state.assignmentIntents.size) {
    invalidatePreview();
    renderAssignmentViews();
    schedulePreview({renderBar: false});
  } else {
    discardPending();
  }
}

async function applyAssignment(button) {
  if (!state.assignmentIntents.size || jobsBlocked() || assignmentSubmitting) return;
  assignmentSubmitting = true;
  try {
    const previous = state.pending || {};
    const effectKey = c => (c.project ? `${c.skill}|project:${c.project}` : `${c.skill}|${c.agent}`) + '|' + c.enabled;
    const seenEffects = new Set((previous.changes || pendingChanges()).map(effectKey));
    const seenWarnings = new Set(previous.dependency_warnings || []);
    const seenPaths = new Set((previous.path_warnings || []).map(w => JSON.stringify(w)));
    clearTimeout(previewTimer);
    // 这次应用只认领自己的序号。核对返回前如果又改了选择，序号会变，这次的成功、失败和取消都作废。
    const sequence = invalidatePreview();
    const stillCurrent = () => sequence === previewSequence;
    // 核对期间和提交前都保持忙碌，重画后新画出来的「应用更改」也不会被连点。
    previewBusy = true;

    let plan;
    try {
      plan = await withBusy(button, '正在核对…', () => {
        const controller = new AbortController();
        previewController = controller;
        const timer = setTimeout(() => controller.abort(), PREVIEW_TIMEOUT_MS);
        return api('/api/assignment/preview', {
          changes: [...state.assignmentIntents.values()], recheck: true, review_external: true,
        }, {signal: controller.signal}).finally(() => {
          clearTimeout(timer);
          if (previewController === controller) previewController = null;
        });
      });
    } catch (error) {
      if (!stillCurrent()) return;
      previewBusy = false;
      rememberPreviewFailure(error);
      renderAssignmentViews();
      return;
    }
    if (!stillCurrent()) return;
    if (plan?.superseded) {
      previewBusy = false;
      rememberPreviewFailure({message: '核对被打断了，请重新核对'});
      renderAssignmentViews();
      return;
    }
    acceptAssignmentPlan(plan);
    renderAssignmentViews();
    if (plan.conflicts?.length) {
      previewBusy = false;
      renderAssignmentViews();
      toast({text: '有几处无法直接应用，原因已列在对应改动下；其他选择已保留。', tone: 'error', sticky: true});
      $('action-summary').tabIndex = -1;
      $('action-summary').focus();
      return;
    }

    const allChanges = pendingChanges();
    const serverChanges = plan.changes || [];
    const extra = serverChanges.filter(c => !seenEffects.has(effectKey(c)));
    const newWarnings = (plan.dependency_warnings || []).filter(w => !seenWarnings.has(w));
    const newPaths = (plan.path_warnings || []).filter(w => !seenPaths.has(JSON.stringify(w)));
    const newImpact = extra.length || newWarnings.length || newPaths.length;
    const releases = plan.release_warnings || [];
    // 要启用和撤下的，待应用栏里已经逐项列过，应用后也能撤销；只有栏里没说过的影响才停下来问。
    if (allChanges.length && (newImpact || releases.length)) {
      const ok = await confirmDialog({
        title: releases.length ? '解除停用并启用' : '最新状态里有新的影响',
        lines: [changeSummary(allChanges), ...(plan.dependency_warnings || []), ...releases.map(w => w.message), ...(newPaths.length ? ['新发现有文件引用会受影响，位置提示已保留在改动托盘里。'] : [])],
        groups: extra.length ? [
          ...assignmentGroups(extra.filter(c => !c.enabled)),
          ...(extra.some(c => c.enabled) ? [{label: '需要一并启用的依赖', items: extra.filter(c => c.enabled).map(c => ({name: c.skill, note: nameOf(c.agent)}))}] : []),
        ] : [],
        note: '你的选择已保留；取消也不用重选。处理完成后仍可撤销。',
        okText: releases.length ? '确认解除并启用' : '继续应用',
      });
      if (!stillCurrent()) return;
      if (!ok) {
        previewBusy = false;
        renderAssignmentViews();
        return;
      }
    }

    if (!stillCurrent()) return;
    const submitted = [...state.assignmentIntents.values()];
    if (!submitted.length) {
      previewBusy = false;
      renderAssignmentViews();
      return;
    }
    submittingAssignmentKeys = new Set(submitted.map(c => c.project ? `${c.skill}|project:${c.project}` : `${c.skill}|${c.agent}`));
    const result = await submitJob({
      kind: 'assignment',
      changes: submitted,
      seen: {
        changes: serverChanges,
        release_warnings: releases,
        dependency_warnings: plan.dependency_warnings || [],
        path_warnings: plan.path_warnings || [],
      },
    }, {button, busyText: '正在提交…'});
    if (!result) {
      previewBusy = false;
      renderAssignmentViews();
      return;
    }
    dropSubmittedAssignment(submitted);
  } finally {
    assignmentSubmitting = false;
    submittingAssignmentKeys = new Set();
    renderSkillsActionBar();
  }
}

$('skills-list').addEventListener('click', event => {
  const toggle = event.target.closest('button[data-skill][data-agent]');
  if (toggle) { toggleAssignment(toggle.dataset.skill, toggle.dataset.agent); return; }
  const projectToggle = event.target.closest('button[data-skill][data-project]');
  if (projectToggle) { toggleProjectAssignment(projectToggle.dataset.skill, projectToggle.dataset.project); return; }
  const up = event.target.closest('[data-update-up]');
  if (up) { clickUpdateUp(up.dataset.updateUp, up); return; }
  const tag = event.target.closest('[data-tag-pick]');
  if (tag) { toggleTag(tag.dataset.tagPick); return; }
  const empty = event.target.closest('[data-empty]');
  if (empty) {   // 空状态里的出路：看全部，或者去“可以加的”
    if (empty.dataset.empty === 'off') state.tab = 'off'; else { state.chip = ''; state.tag = ''; }
    renderSkillTable();
    return;
  }
  // 名字和下面的说明都能点开详情；正在选文字时不打断。
  const open = event.target.closest('[data-open]')
    || (event.target.closest('.skill-cell') && !String(getSelection()) ? event.target.closest('.skill-row')?.querySelector('[data-open]') : null);
  if (open) openDetail(open.dataset.open);
});

$('skills-list').addEventListener('change', event => {
  if (event.target.dataset.withdrawGlobal) {
    setWithdrawGlobal(event.target.dataset.withdrawGlobal, event.target.dataset.withdrawProject, event.target.checked);
    return;
  }
  const name = event.target.dataset.skillSelect;
  if (!name || skillSelectionLocked()) return;
  if (event.target.checked) state.skillSelected.add(name);
  else state.skillSelected.delete(name);
  renderSkillSelection(currentAgent(), typeof currentProject === 'function' ? currentProject() : null);
});

$('skills-select-all').addEventListener('change', event => {
  if (skillSelectionLocked()) return;
  for (const box of skillSelectionBoxes()) {
    if (event.target.checked) state.skillSelected.add(box.dataset.skillSelect);
    else state.skillSelected.delete(box.dataset.skillSelect);
  }
  renderSkillSelection(currentAgent(), typeof currentProject === 'function' ? currentProject() : null);
});

$('skills-selection-clear').addEventListener('click', () => {
  state.skillSelected.clear();
  renderSkillSelection(currentAgent(), typeof currentProject === 'function' ? currentProject() : null);
});

$('skills-select-like').addEventListener('change', event => {
  const agent = currentAgent();
  const from = event.target.value;
  event.target.value = '';
  if (!agent || !from || skillSelectionLocked()) return;
  for (const name of likeCandidates(from, agent.id)) state.skillSelected.add(name);
  renderSkillSelection(agent);
});

$('skills-assign-to').addEventListener('click', () => openAssignTo());

$('skills-stage-selected').addEventListener('click', () => {
  const project = typeof currentProject === 'function' ? currentProject() : null;
  if (project) {
    if (skillSelectionLocked() || state.tab !== 'on' || project.missing || project.blocked) return;
    const names = batchProjectRemovals(project.id);
    if (changeProjectAssignments(names, project.id, false)) {
      for (const name of names) state.skillSelected.delete(name);
      renderSkillSelection(null, project);
      $('action-summary').tabIndex = -1;
      $('action-summary').focus({preventScroll: true});
    }
    return;
  }
  const agent = currentAgent();
  if (!agent || skillSelectionLocked() || state.tab !== 'on') return;
  const names = batchRemovals(agent.id);
  if (changeAssignments(names, agent.id, false)) {
    for (const name of names) state.skillSelected.delete(name);
    renderSkillSelection(agent, null);
    $('action-summary').tabIndex = -1;
    $('action-summary').focus({preventScroll: true});
  }
});

/* 筛选：点已选中的就取消。 */
function toggleTag(tag) {
  state.tag = state.tag === tag ? '' : tag;
  renderSkillTable();
}

/* 点完列表重画，把焦点还给同一颗，键盘用户不会丢位置。 */
$('skills-filters').addEventListener('click', event => {
  const group = event.target.closest('[data-chip]');
  const tag = event.target.closest('[data-tag-chip]');
  if (group) { state.chip = state.chip === group.dataset.chip ? '' : group.dataset.chip; renderSkillTable(); }
  else if (tag) toggleTag(tag.dataset.tagChip);
  else return;
  const selector = group ? `[data-chip="${CSS.escape(group.dataset.chip)}"]` : `[data-tag-chip="${CSS.escape(tag.dataset.tagChip)}"]`;
  $('skills-filters').querySelector(selector)?.focus({preventScroll: true});
});

for (const id of ['filters-hide', 'filters-show']) $(id).addEventListener('click', () => {
  state.filtersCollapsed = !state.filtersCollapsed;
  renderFilterLayout();
  $(state.filtersCollapsed ? 'filters-show' : 'filters-hide').focus({preventScroll: true});
});

$('skills-clear-filters').addEventListener('click', () => {
  state.chip = '';
  state.tag = '';
  renderSkillTable();
  ($('filters-show').hidden ? $('skills-filters').querySelector('[data-chip=""]') : $('filters-show'))?.focus({preventScroll: true});
});

$('agent-rail').addEventListener('click', event => {
  const button = event.target.closest('[data-pick-agent]');
  if (button) pickAgent(button.dataset.pickAgent);
});

$('project-rail').addEventListener('click', event => {
  const button = event.target.closest('[data-pick-project]');
  if (button) pickProject(button.dataset.pickProject);
});

$('skills-tabs').addEventListener('click', event => {
  const button = event.target.closest('[data-tab]');
  if (!button) return;
  state.tab = button.dataset.tab;
  renderSkillTable();
});

$('page-skills').addEventListener('click', event => {
  const target = event.target.closest('[data-goto]');
  if (target) { gotoPlace(target.dataset.goto); return; }
  const move = event.target.closest('[data-project-move]');
  if (move) { openProjectDialog('move', move.dataset.projectMove); return; }
  const remove = event.target.closest('[data-project-remove]');
  if (remove) { removeProject(remove.dataset.projectRemove, remove); return; }
  const copies = event.target.closest('[data-project-copies]');
  if (copies) { openProjectCopyDialog(copies.dataset.projectCopies); return; }
});

$('action-bar').addEventListener('click', event => {
  const revert = event.target.closest('[data-revert-skill]');
  if (revert) {
    if (revert.dataset.revertProject) revertProjectChange(revert.dataset.revertSkill, revert.dataset.revertProject);
    else revertChange(revert.dataset.revertSkill, revert.dataset.revertAgent);
    return;
  }
  const unpick = event.target.closest('[data-cleanup-unpick]');
  if (unpick) { cleanupSelection().delete(unpick.dataset.cleanupUnpick); renderCleanup(); }
});

$('action-bar').addEventListener('change', event => {
  if (event.target.dataset.withdrawGlobal) {
    setWithdrawGlobal(event.target.dataset.withdrawGlobal, event.target.dataset.withdrawProject, event.target.checked);
  }
});

debounceInput($('skills-search'), renderSkillTable);

// 重新盘点是只有图标的按钮，所以不换文案，忙碌时图标自己转
$('skills-refresh').addEventListener('click', event => withBusy(event.currentTarget, '', async () => {
  await refreshInventory();
  await refreshTable(true);
}));

/* 独立副本提醒：按技能计数，区分新技能和已有技能的变化。 */
function renderNewSkills() {
  const added = state.table?.new_skills || [];
  const changed = state.table?.changed_skills || [];
  const list = [...added, ...changed];
  $('new-banner').hidden = !list.length;
  if (!list.length) return;
  const summary = [];
  if (added.length) summary.push(`发现 ${new Set(added.map(s => s.name)).size} 个还没统一管理的新技能`);
  if (changed.length) summary.push(`${new Set(changed.map(s => s.name)).size} 个已有技能出现外部副本`);
  $('new-text').innerHTML = absorbing ? '正在查这些技能的来源，查完就统一管理。可以先忙别的。' : summary.join('；') + hint('统一管理后，这些技能也能分配给其他 Agent、检查更新，各 Agent 现在能用的不变。同一技能有几份不同内容时，会先让你选保留哪份。');
  $('new-absorb').disabled = absorbing || Boolean(writeBusy) || !state.table?.write_allowed;
  if (absorbing) $('new-absorb').setAttribute('aria-busy', 'true');
  else if (!writeBusy) $('new-absorb').removeAttribute('aria-busy');
  if (!writeBusy) $('new-absorb').textContent = absorbing ? '正在查来源…' : '统一管理';
  $('new-list').innerHTML = list.map(s => `<p>${escape(s.name)} <span class="muted">${s.registered ? (s.same_content ? '已有技能 · 内容相同' : '已有技能 · 内容有变化') : '新技能'}</span> <span class="mono muted">${pathLabel(s.relative)}</span></p>`).join('');
}


$('new-toggle').addEventListener('click', event => {
  const list = $('new-list');
  list.hidden = !list.hidden;
  event.currentTarget.setAttribute('aria-expanded', String(!list.hidden));
  event.currentTarget.textContent = list.hidden ? '查看明细' : '收起明细';
});

let absorbReview = null;
let absorbing = false;          // 正在查来源：只上网、不改文件，其他操作照常
let absorbSources = null;

/* 查来源要上网，可能几十秒：单独先做，不锁页面。查不到也不拦着，统一管理时会照样处理。 */
function findAbsorbSources(selected) {
  const looking = api('/api/absorb/sources', {selected}).catch(() => null).then(() => {
    if (absorbSources === looking) absorbSources = null;
  });
  absorbSources = looking;
  return looking;
}

function renderAbsorbApply() {
  const complete = absorbReview && [...document.querySelectorAll('[data-absorb-choice]')].every(input => input.value);
  $('absorb-apply').disabled = !complete || Boolean(writeBusy) || !state.table?.write_allowed;
}

async function applyAbsorb(review, choices, button) {
  const result = await runWrite({
    button,
    busyText: '正在统一管理…',
    work: async () => {
      const written = await api('/api/absorb', {selected: review.selected, revision: review.revision, choices, confirmed: true});
      if (written.conflicts?.length) throw new Error('副本需要重新核对，请关闭后重新打开。');
      $('absorb-dialog').close();
      absorbReview = null;
      await refreshEverything();
      return written;
    },
    onError: error => { $('absorb-message').innerHTML = escape(error.message) + feedbackButton(error.error_id); },
    success: written => ({
      text: `已统一管理 ${review.skills.length} 个技能，各 Agent 能用的技能不变。`
        + (written.unknown_sources?.length ? `其中 ${written.unknown_sources.length} 个暂时没查到来源，不影响使用。` : ''),
      reminder: newSessionReminderText(written.new_session_agents || [], 'update'),
      reminderSource: written.id ? {operationIds: [written.id], agents: written.new_session_agents || [], kind: 'update'} : null,
      undo: undoButton => undoOperation(written.id, {skills: review.skills, message: written.message, button: undoButton}),
    }),
  });
  renderAbsorbApply();
  return result;
}

function chooseAbsorb(review) {
  absorbReview = review;
  $('absorb-message').textContent = `本次统一管理 ${review.skills.length} 个技能，其中 ${review.conflicts.length} 个需要选择版本。`;
  $('absorb-choices').innerHTML = review.conflicts.map(conflict => `
    <section class="fold fold-inner">
      <h3 class="sub-title">${escape(conflict.name)}</h3>
      <label>统一使用
        <select class="input" data-absorb-choice="${escape(conflict.name)}" aria-label="${escape(conflict.name)} 保留版本">
          <option value="">请选择核对过的版本</option>
          ${conflict.options.map(option => `<option value="${escape(option.value)}"${option.unsafe ? ' disabled' : ''}>${escape(option.label)}${option.unsafe ? '（含外部链接，不可采用）' : ''}</option>`).join('')}
        </select>
      </label>
      ${conflict.options.filter(option => option.comparison).map(option => `<details class="fold fold-inner">
        <summary>${escape(option.label)} 与第一份的差异</summary><pre>${escape(option.comparison)}</pre>
      </details>`).join('')}
    </section>`).join('');
  renderAbsorbApply();
  if (!$('absorb-dialog').open) $('absorb-dialog').showModal();
}

/* 选好版本时来源可能还没查完：只让这个按钮等着，不锁页面；关掉窗口就是不继续了。
   等的时候别处可能又改过，按最新的状态核对一次；副本变了就请人重新选。 */
async function settleAbsorbReview(review, button) {
  if (!absorbSources) return review;
  $('absorb-message').textContent = '正在查这些技能的来源，查完就统一管理。关掉这个窗口就不继续了。';
  try {
    const latest = await withBusy(button, '正在查来源…', async () => {
      await absorbSources;
      return $('absorb-dialog').open && absorbReview === review ? api('/api/absorb/preview', {selected: review.selected}) : null;
    });
    if (!latest || !$('absorb-dialog').open || absorbReview !== review) return null;
    if (JSON.stringify(latest.conflicts) === JSON.stringify(review.conflicts)) return latest;
    chooseAbsorb(latest);
    $('absorb-message').textContent = '副本刚刚变过，请重新选择要用的版本。';
  } catch (error) {
    $('absorb-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
  }
  return null;
}

$('new-absorb').addEventListener('click', async event => {
  const button = event.currentTarget;
  if (absorbing) return;
  absorbing = true;
  renderNewSkills();
  try {
    let review = await api('/api/absorb/preview', {});
    if (!review.skills?.length) { await refreshEverything(); return; }
    const sources = findAbsorbSources(review.selected);
    if (!review.conflicts.length) {
      await sources;
      // 等的时候可能又改过别的，按最新的状态再核对一次；新冒出来的不算在内，留在列表里等下次。
      review = await api('/api/absorb/preview', {selected: review.selected});
    }
    absorbing = false;
    renderNewSkills();
    if (review.conflicts.length) chooseAbsorb(review);
    else await applyAbsorb(review, {}, button);
  } catch (error) {
    toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
  } finally {
    absorbing = false;
    renderNewSkills();
  }
});

$('absorb-choices').addEventListener('change', renderAbsorbApply);
$('absorb-close').addEventListener('click', () => $('absorb-dialog').close());
$('absorb-apply').addEventListener('click', async event => {
  const button = event.currentTarget;
  if (!absorbReview || button.disabled) return;
  const review = await settleAbsorbReview(absorbReview, button);
  renderAbsorbApply();
  if (!review || button.disabled) return;
  const choices = Object.fromEntries([...document.querySelectorAll('[data-absorb-choice]')]
    .map(input => [input.dataset.absorbChoice, input.value]));
  await applyAbsorb(review, choices, button);
});

/* 重新加载数据。 */
let inventoryRequest = null;
let inventoryOutdated = false;

/* changed：刚写入过。正在读的那次可能是写入前的样子，读完再补读一次。 */
async function refreshInventory({changed = false} = {}) {
  if (inventoryRequest) {
    if (changed) inventoryOutdated = true;
    return inventoryRequest;
  }
  inventoryRequest = (async () => {
    try {
      if (!state.inventory) setTask('inventory', {text: '正在读取技能盘点…'});
      do {
        inventoryOutdated = false;
        state.inventory = await api('/api/scan');
      } while (inventoryOutdated);
      renderDiagnostics();
      if (state.detail) renderDetail();
      renderFooter();
    } catch (error) {
      toast({error_id: error.error_id, text: '技能清单读取失败：' + error.message, tone: 'error', sticky: true});
    } finally {
      clearTask('inventory');
      inventoryRequest = null;
    }
  })();
  return inventoryRequest;
}

async function refreshTable(preserveDraft = true) {
  const table = await api('/api/table');
  if (!preserveDraft) state.assignmentIntents.clear();
  clearTimeout(previewTimer);
  invalidatePreview();
  previewBusy = false;
  previewProblem = null;
  const pending = state.pending;
  state.table = table;
  state.tableReadAt = new Date().toISOString();
  state.skillIndex = new Map(table.skills.map(s => [s.name, s]));
  state.groupIndex = new Map((table.groups || []).flatMap(group => group.skills.map(name => [name, group.name])));
  state.projects = table.projects || [];
  state.projectIndex = new Map(state.projects.map(p => [p.id, p]));
  if (state.project && !state.projectIndex.has(state.project)) state.project = null;
  state.saved = table.actual_assignments || Object.fromEntries(table.skills.map(s => [s.name, [...s.assigned_agents]]));
  state.draft = clone(state.saved);
  state.projectSaved = Object.fromEntries(table.skills.map(s => [s.name, [...(s.assigned_projects || [])]]));
  state.projectDraft = clone(state.projectSaved);
  state.pending = null;
  state.autoAdded = new Map();
  if (state.assignmentIntents.size) {
    for (const change of state.assignmentIntents.values()) {
      if (change.project) {
        setProjectDraft(change.skill, change.project, change.enabled);
        syncGlobalWithdrawDraft(change.skill);
      } else {
        setDraft(change.skill, change.agent, change.enabled);
      }
    }
    state.pending = pending;
    schedulePreview();
  }
  state.agents = table.agents || [];
  renderConfigExport();
  // 只有只读预览才显示标记；能改的时候右边什么都不放，导航仍是居中的。
  $('mode-badge').hidden = table.write_allowed;
  renderInstallRail();
  renderNewSkills();
  renderRailNotes();
  renderAgentSummary();
  renderUsedTags();
  renderSkillTable();
  if (typeof renderUpdateBar === 'function' && typeof updateState !== 'undefined' && updateState?.review) renderUpdateBar();
  if (state.detail) renderDetail();
  renderCleanup();
  renderActionBar();
  renderLabelCounts();
  if (table.write_allowed && table.llm_configured && table.labels_pending > 0 && !labelsAutoAttempted && !labelsRunning) {
    labelsAutoAttempted = true;
    startLabels('missing');
  }
  renderJobs();
  renderFooter();
  if (homeVisible) renderHome();
  if (state.page === 'plugins') await refreshPlugins();
}

/* agent 目录与接入建议。页面里翻名字、设置页那一栏、新 agent 横幅都看它。 */
let agentsPollTimer = null;

async function refreshAgents() {
  indexCatalog(await api('/api/agents'));
  renderRailNotes();
  renderAgentHead();
  renderAgents();
  if (!state.table) renderMigrationStatus();
  if (homeVisible) renderHome();
  clearTimeout(agentsPollTimer);
  if (state.agentsView?.discovery?.running) {
    agentsPollTimer = setTimeout(() => refreshAgents().catch(error => {
      state.agentsView.discovery = {...state.agentsView.discovery, running: false, error_id: error.error_id, error: error.message + '，请重新扫描。'};
      renderAgents();
      if (homeVisible) renderHome();
    }), 500);
  }
}

/* ==================== 设置与中文名：只改变显示，不锁技能操作 ==================== */

let programUpdate = {running: false, phase: 'idle', available: false, write_allowed: false};
let programActionRunning = false;
let programFailedAction = '';   // 本次页面会话中失败的步骤，用于显示升级重试入口
const programPopupDismissed = new Set();
let programPopupHideTimer = null;

function programText(value) {
  const terms = {sp: 'Skill Pilot', git: '版本管理', commit: '版本记录', sha: '版本标识',
    hash: '校验值', diff: '内容对比', symlink: '文件关联', toml: '配置文件'};
  return String(value || '').replace(/\b(SP|git|commit|SHA|hash|diff|symlink|TOML)\b/gi,
    term => terms[term.toLowerCase()]);
}

function programVersionLabel(version, timestamp) {
  const text = String(version || '').trim();
  if (text) return text;
  if (!timestamp) return '';
  const parsed = new Date(timestamp);
  if (Number.isNaN(parsed.getTime())) return '';
  const year = parsed.getUTCFullYear();
  const month = String(parsed.getUTCMonth() + 1).padStart(2, '0');
  const day = String(parsed.getUTCDate()).padStart(2, '0');
  return `v${year}.${month}.${day}`;
}

function programChangesHtml(progress) {
  const changes = (progress.changes || []).map(title => {
    const text = programText(title).replace(/^(?:fix|feat|chore|docs|refactor|test|build|ci|perf)(?:\([^)]*\))?:\s*/i, '').trim();
    return /[\u4e00-\u9fff]/.test(text) ? text : '功能改进与问题修复';
  });
  if (!changes.length) return '<p>包含功能改进与问题修复，升级会保留你的技能、分配和个人设置。</p>';
  const earlier = Math.max(0, (progress.changes_total || 0) - changes.length);
  return `<div class="program-changes"><p>这次更新包含</p><ul>${changes.map(title => `<li>${escape(title)}</li>`).join('')}</ul>
    ${earlier ? `<p class="muted">另有更早的 ${earlier} 项改进</p>` : ''}
    ${progress.changes_partial ? '<p class="muted">（显示最新一项改动）</p>' : ''}</div>`;
}

function programPopupPhase() {
  if (!programUpdate.write_allowed) return '';
  if (programUpdate.phase === 'ready') return 'ready';
  if (programUpdate.running && ['download', 'import', 'apply'].includes(programUpdate.phase)) return programUpdate.phase;
  if (programUpdate.phase === 'error' && (programUpdate.available || ['download', 'import', 'apply'].includes(programUpdate.failed_action))) return 'error';
  if (programUpdate.downloaded) return 'downloaded';
  return programUpdate.available && !programUpdate.running ? 'available' : '';
}

function positionProgramPopup() {
  const bar = $('action-bar');
  const bottom = bar.classList.contains('is-open') ? bar.offsetHeight + 28 : 24;
  for (const item of [$('program-update-popup'), document.querySelector('.notices')]) item.style.setProperty('--above-action-bar', `${bottom}px`);
}

function renderProgramPopup() {
  const popup = $('program-update-popup');
  const progress = programUpdate;
  const phase = programPopupPhase();
  const key = phase === 'error' ? `${phase}:${progress.failed_action}` : phase;
  const show = phase && !programPopupDismissed.has(`${key}:${progress.target || ''}`);
  clearTimeout(programPopupHideTimer);
  if (!show) {
    popup.classList.remove('is-open');
    popup.inert = true;
    if (prefersReducedMotion()) popup.hidden = true;
    else programPopupHideTimer = setTimeout(() => { popup.hidden = true; }, 220);
    return;
  }
  const ready = phase === 'ready', failed = phase === 'error', preparing = ['download', 'import', 'apply'].includes(phase);
  $('program-popup-title').textContent = ready ? 'Skill Pilot 升级完成' : preparing || failed
    ? programText(progress.message) : phase === 'downloaded' ? '更新包已下载' : 'Skill Pilot 发现新版本';
  const current = String(progress.current_version || '').trim();
  const currentText = current || '暂未读到版本';
  const latest = programVersionLabel(progress.latest_version, progress.latest);
  const pending = programVersionLabel(progress.pending_version || progress.latest_version, progress.latest);
  const versionLine = ready
    ? (pending ? `当前运行 ${currentText} → 待刷新生效 ${pending}` : `当前运行 ${currentText}`)
    : failed
      ? (latest ? `当前 ${currentText} · 本次尝试升级至 ${latest}` : `当前 ${currentText}`)
    : (latest ? `当前 ${currentText} → 新版 ${latest}` : `当前 ${currentText}`);
  const versionHtml = versionLine ? `<p class="muted program-popup-version">${escape(versionLine)}</p>` : '';
  const body = ready ? `${versionHtml}<p>刷新页面即可启用新版，技能、分配和个人设置都会保留。</p>`
    : preparing ? versionHtml
    : failed ? `${versionHtml}<p class="program-error">${escape(programText(progress.error || '请稍后重试'))}</p>${feedbackButton(progress.error_id)}`
    : `${versionHtml}${progress.downloaded ? programChangesHtml(progress) : '<p>下载并校验更新包后即可安装。</p>'}`;
  // 轮询时保留相同内容的节点，避免打断阅读、滚动或键盘焦点。
  if ($('program-popup-body').innerHTML !== body) $('program-popup-body').innerHTML = body;
  $('program-popup-later').textContent = ready ? '稍后刷新' : failed || preparing ? '关闭' : '稍后再说';
  const button = $('program-popup-action');
  const next = programNextAction(progress);
  button.textContent = ready ? '刷新生效' : preparing ? '请稍候…' : next === 'apply'
    ? (failed && progress.can_retry_apply ? '重试安装' : '安装新版')
    : next === 'download' ? (failed ? '重试下载' : '下载更新包') : '重新检查';
  button.disabled = preparing || Boolean(writeBusy) || progress.running;
  button.setAttribute('aria-busy', String(preparing));
  $('program-popup-import').hidden = !failed;
  $('program-popup-import').disabled = button.disabled;
  popup.inert = false;
  if (popup.hidden) {
    popup.hidden = false;
    requestAnimationFrame(() => { if (!popup.inert) popup.classList.add('is-open'); });
  } else popup.classList.add('is-open');
  positionProgramPopup();
}

function programNextAction(progress) {
  if (progress.downloaded && (progress.failed_action !== 'apply' || progress.can_retry_apply)) return 'apply';
  return progress.available ? 'download' : 'check';
}

function dismissProgramPopup() {
  programPopupDismissed.add(`available:${programUpdate.target || ''}`);
  const phase = programPopupPhase();
  const key = phase === 'error' ? `${phase}:${programUpdate.failed_action}` : phase;
  programPopupDismissed.add(`${key}:${programUpdate.target || ''}`);
  if ($('program-update-popup').contains(document.activeElement)) {
    document.querySelector('.nav-item[aria-current="page"]')?.focus();
  }
  renderProgramPopup();
}

function renderProgram() {
  const progress = programUpdate;
  const readOnly = progress.write_allowed === false;
  const applyFailed = progress.phase === 'error' && (programFailedAction === 'apply' || progress.failed_action === 'apply');
  const current = String(progress.current_version || '').trim();
  const currentText = current || (progress.write_allowed !== undefined ? '暂未读到版本' : '');
  const latest = programVersionLabel(progress.latest_version, progress.latest);
  const pending = programVersionLabel(progress.pending_version || progress.latest_version, progress.latest);
  const message = (readOnly && !progress.error
    ? '当前处于只读预览模式，可查看当前版本，暂不能检查或升级程序。'
    : (progress.message || '从 Skill Pilot 官方项目获取新版')).replace(/\bSP\b/g, 'Skill Pilot');
  const parts = [];
  if (progress.phase === 'ready') {
    if (currentText) parts.push(`当前运行：${currentText}`);
    if (pending) parts.push(`待刷新生效：${pending}`);
  } else if (progress.phase === 'apply' && progress.running) {
    if (currentText) parts.push(`当前运行：${currentText}`);
    if (latest) parts.push(`正在升级至：${latest}`);
  } else if (applyFailed) {
    if (currentText) parts.push(`当前版本：${currentText}`);
    if (latest) parts.push(`本次尝试升级至：${latest}`);
  } else if (progress.available && !readOnly) {
    if (currentText) parts.push(`当前版本：${currentText}`);
    if (latest) parts.push(`${progress.downloaded ? '最新版本' : '目标版本'}：${latest}`);
  } else {
    if (currentText) parts.push(`当前版本：${currentText}`);
    if (!readOnly && progress.phase === 'latest' && latest && latest !== current) parts.push(`最新版本：${latest}`);
  }
  $('program-version').hidden = !parts.length;
  $('program-version').textContent = parts.join(' · ');
  $('program-message').textContent = message;
  $('program-error').textContent = programText(progress.error || '');
  const showChanges = progress.downloaded && progress.phase !== 'error' && !readOnly;
  $('program-changes').hidden = !showChanges;
  $('program-changes').innerHTML = showChanges ? programChangesHtml(progress) : '';
  $('program-error').hidden = !progress.error;
  if (progress.error) appendFeedback($('program-error'), progress.error_id);
  $('program-check').disabled = progress.running || Boolean(writeBusy) || progress.phase === 'ready' || readOnly;
  $('program-check').setAttribute('aria-busy', String(progress.running && progress.phase === 'check'));
  $('program-check').querySelector('span').textContent = progress.running && progress.phase === 'check'
    ? '正在检查…' : progress.phase === 'error' ? '重新检查' : '检查更新';
  $('program-download').hidden = readOnly || (!progress.available && progress.phase !== 'download') || Boolean(progress.downloaded);
  $('program-download').disabled = progress.running || Boolean(writeBusy) || !progress.write_allowed;
  $('program-download').textContent = progress.phase === 'download' ? '正在下载…' :
    progress.failed_action === 'download' ? '重试下载' : '下载更新包';
  $('program-apply').hidden = readOnly || (!progress.downloaded && progress.phase !== 'apply');
  $('program-apply').disabled = progress.running || Boolean(writeBusy) || !progress.write_allowed;
  $('program-apply').setAttribute('aria-busy', String(progress.running && progress.phase === 'apply'));
  $('program-apply').textContent = progress.phase === 'apply' ? '正在安装…' :
    progress.can_retry_apply ? '重试安装' : '安装新版';
  $('program-import').hidden = readOnly || progress.phase === 'ready';
  $('program-import').disabled = progress.running || Boolean(writeBusy);
  $('program-refresh').hidden = progress.phase !== 'ready';
  $('program-refresh').disabled = Boolean(writeBusy);
  // 自动检查不占页头任务条；查到新版后由小弹窗提醒。
  const quiet = progress.phase === 'check' && progress.automatic && !programActionRunning;
  if (progress.running && !quiet && !(progress.phase === 'apply' && programActionRunning)) setTask('self-update', {text: message});
  else clearTask('self-update');
  renderProgramPopup();
  if (homeVisible) renderHomeTodos();
}

async function refreshProgramUpdate() {
  try {
    programUpdate = await api('/api/program/progress');
    renderProgram();
  } catch (error) {
    $('program-error').innerHTML = escape(error.message) + feedbackButton(error.error_id);
    $('program-error').hidden = false;
  }
}

/* 回首页时请后台看看有没有新版；查不查、多久查一次由后台决定。
   查不到也不打扰用户，只把现在的进度读出来照常显示。 */
async function autoCheckProgram() {
  try {
    const result = await api('/api/program/auto-check', {});
    programUpdate = {...programUpdate, ...result};
    renderProgram();
  } catch {
    await refreshProgramUpdate();
  }
}

async function programAction(action, button = $('program-apply'), file = null) {
  if (programUpdate.running || writeBusy || programUpdate.write_allowed === false
      || programUpdate.phase === 'ready') return;
  programFailedAction = '';
  const previous = programUpdate;
  programUpdate = {...programUpdate, running: true, phase: action, error: '', failed_action: '',
    message: {check: '正在检查新版…', download: '正在下载并校验更新包…', import: '正在校验本地更新包…', apply: '正在升级，等待当前操作完成…'}[action]};
  programActionRunning = true;
  renderProgram();
  const fail = error => {
    programFailedAction = action;
    if (programUpdate.phase === 'error' && programUpdate.failed_action === action) return;
    programUpdate = {...previous, running: false, phase: 'error', failed_action: action,
      message: {check: '检查新版未完成', download: '下载更新包未完成', import: '导入更新包未完成', apply: '安装新版未完成'}[action],
      error: programText(error.message), error_id: error.error_id,
      can_retry_apply: action === 'apply' && previous.downloaded};
  };
  const work = async () => {
    try {
      const result = await api('/api/program/' + action,
        action === 'apply' ? {target: programUpdate.target, confirmed: true}
          : action === 'download' ? {target: programUpdate.target} : {}, file ? {file} : undefined);
      programUpdate = {...programUpdate, ...result};
    } catch (error) {
      if (error.program && error.program.phase === 'ready') {
        programUpdate = {...programUpdate, ...error.program};
        return programUpdate;
      }
      if (action === 'check') {
        const latest = await api('/api/program/progress').catch(() => null);
        if (latest && latest.phase === 'ready') {
          programUpdate = latest;
          return programUpdate;
        }
        if (previous.phase === 'ready') {
          programUpdate = previous;
          return programUpdate;
        }
      }
      throw error;
    }
    while (programUpdate.running) {
      await new Promise(resolve => setTimeout(resolve, 800));
      programUpdate = await api('/api/program/progress');
      renderProgram();
    }
    if (programUpdate.error) throw Object.assign(new Error(programText(programUpdate.error)), {error_id: programUpdate.error_id});
    return programUpdate;
  };
  try {
    if (action === 'apply') {
      await runWrite({button, busyText: '正在升级…', taskText: '正在升级 Skill Pilot…', onError: fail, work: async () => {
        try { return await work(); }
        catch (error) { error.message = programText(error.message); throw error; }
      }});
    } else await work();
  } catch (error) {
    fail(error);
  } finally {
    programActionRunning = false;
    renderProgram();
  }
}

$('program-check').addEventListener('click', () => programAction('check'));
$('program-download').addEventListener('click', event => programAction('download', event.currentTarget));
$('program-apply').addEventListener('click', () => programAction('apply'));
for (const id of ['program-import', 'program-popup-import']) {
  $(id).addEventListener('click', () => $('program-package').click());
}
$('program-package').addEventListener('change', event => {
  const file = event.target.files[0];
  event.target.value = '';
  if (file) programAction('import', $('program-import'), file);
});
$('program-refresh').addEventListener('click', () => location.reload());
$('program-popup-close').addEventListener('click', dismissProgramPopup);
$('program-popup-later').addEventListener('click', dismissProgramPopup);
$('program-popup-action').addEventListener('click', event => {
  if (event.currentTarget.disabled) return;
  if (programUpdate.phase === 'ready') location.reload();
  else programAction(programNextAction(programUpdate), event.currentTarget);
});
$('program-update-popup').addEventListener('keydown', event => {
  if (event.key !== 'Escape') return;
  event.preventDefault();
  event.stopPropagation();
  dismissProgramPopup();
});
new ResizeObserver(positionProgramPopup).observe($('action-bar'));
new MutationObserver(positionProgramPopup).observe($('action-bar'), {attributes: true, attributeFilter: ['class', 'hidden']});
setInterval(() => { if (programUpdate.running && !programActionRunning) refreshProgramUpdate(); }, 1500);

const LLM_DEFAULTS = {
  deepseek: ['https://api.deepseek.com', 'deepseek-flash'],
  qwen: ['https://dashscope.aliyuncs.com/compatible-mode/v1', 'qwen-plus'],
  kimi: ['https://api.moonshot.cn/v1', 'moonshot-v1-32k'],
  glm: ['https://open.bigmodel.cn/api/paas/v4', 'glm-4-flash'],
  openai: ['https://api.openai.com/v1', 'gpt-4o-mini'],
  other: ['', ''],
};

let llmSettings = {};
let extraSourcePaths = [];
let labelsAutoAttempted = false;
let labelsRunning = false;
/* 用 Codex、Antigravity、豆包等其他 AI 时，让它借 Skill Pilot 自带的技能来整理。 */
const LABELS_ASK = '用 Skill Pilot 帮我整理待处理的技能';
let llmFoldTouched = false;   // 用户自己开合过就不再替他开合
let labelsDone = 0;   // 上一次轮询看到的整理进度

function renderLabelCounts() {
  const table = state.table;
  if (!table) return;
  const remaining = table.labels_pending;
  const done = table.skills.length - remaining;
  $('labels-count').innerHTML = remaining
    ? `${icon('warning')}<span>已整理 ${done} 个，${remaining} 个待处理</span>${hint('待处理技能尚缺少中文名称或中文说明。')}`
    : `${icon('check-circle')}<span>全部 ${done} 个技能已整理完成</span>`;
  $('labels-missing').hidden = !remaining;
  $('labels-missing').querySelector('span').textContent = `整理待处理技能 (${remaining})`;
  for (const id of ['labels-missing', 'labels-all']) {
    $(id).disabled = !table.write_allowed || !table.llm_configured || labelsRunning;
  }
}

function renderExtraSources() {
  const writable = Boolean(state.table?.write_allowed);
  $('extra-sources').innerHTML = extraSourcePaths.map((path, index) =>
    `<div class="item-row"><span>${escape(path)}</span><span class="item-end"><button type="button" class="link-btn" data-extra-index="${index}">去掉</button></span></div>`).join('');
  $('extra-source-path').disabled = !writable;
  $('extra-source-add').disabled = !writable;
  for (const button of $('extra-sources').querySelectorAll('button')) button.disabled = !writable;
}

async function saveExtraSource(path, remove) {
  const result = await api('/api/settings/extra-sources', remove ? {path, remove: true} : {path});
  $('extra-source-message').textContent = result.message;
  extraSourcePaths = result.extra_sources || [];
  renderExtraSources();
  refreshInventory({changed: true});
}

function llmOrigin(raw) {
  try {
    const url = new URL(String(raw || '').trim());
    const scheme = url.protocol.toLowerCase();
    if ((scheme !== 'http:' && scheme !== 'https:') || !url.hostname) return '';
    const port = url.port || (scheme === 'https:' ? '443' : '80');
    return `${scheme}//${url.hostname.toLowerCase()}:${port}`;
  } catch {
    return '';
  }
}

function updateLlmKeyPlaceholder() {
  if (!llmSettings.has_key) {
    $('llm-key').placeholder = '粘贴服务商提供的 API 密钥';
    return;
  }
  const sameTarget = $('llm-provider').value === (llmSettings.provider || '')
    && llmOrigin($('llm-base-url').value) === llmOrigin(llmSettings.base_url);
  $('llm-key').placeholder = sameTarget
    ? `已保存，末尾 ${llmSettings.key_tail}；不改就留空`
    : '已更换服务商或地址，请粘贴新服务的密钥';
}

async function refreshSettings() {
  try {
    const settings = await api('/api/settings');
    llmSettings = settings.llm;
    extraSourcePaths = settings.extra_sources || [];
    renderExtraSources();
    const provider = llmSettings.provider || 'deepseek';
    $('llm-provider').value = provider in LLM_DEFAULTS ? provider : 'other';
    const defaults = LLM_DEFAULTS[$('llm-provider').value];
    $('llm-base-url').value = llmSettings.base_url || defaults[0];
    $('llm-model').value = llmSettings.model || defaults[1];
    updateLlmKeyPlaceholder();
    $('llm-clear').hidden = !llmSettings.has_key;
    // 本机有 Claude Code / Codex 时直接用它，填 key 的表单收起来，只给想换服务的人用。
    const agent = settings.local_agent || '';
    $('llm-engine').innerHTML = llmSettings.has_key
      ? `${icon('check-circle')}<span>正在用所填的 AI 服务整理${agent ? `；删除密钥后改用本机的 ${escape(agent)}` : ''}</span>`
      : agent ? `${icon('check-circle')}<span>正在用本机的 ${escape(agent)} 整理，不用填密钥</span>`
      : `${icon('warning')}<span>没找到 Claude Code 或 Codex。装好并登录其中一个后刷新页面，或在下面填 AI 服务的密钥</span>`;
    $('llm-ask-text').textContent = `用其他 AI（Codex、Antigravity、豆包等）装技能时，它会顺手整理好；已经装好的，可以对它说「${LABELS_ASK}」。那个 AI 要先启用 Skill Pilot 这个技能。`;
    if (!llmFoldTouched) $('llm-fold').open = !agent || llmSettings.has_key;
    for (const input of $('llm-form').querySelectorAll('input, select, button')) input.disabled = !state.table?.write_allowed;
    renderLabelCounts();
  } catch (error) {
    toast({error_id: error.error_id, text: error.message, tone: 'error'});
  }
}

function renderConfigExport() {
  const selected = $('config-agent').value;
  $('config-agent').innerHTML = '<option value="">全部已启用技能</option>' + state.agents.map(agent =>
    `<option value="${escape(agent.id)}">${escape(agent.name)} 已启用的技能</option>`).join('');
  $('config-agent').value = state.agents.some(agent => agent.id === selected) ? selected : '';
  $('config-export').disabled = !state.table || Boolean(writeBusy);
  $('config-agent').disabled = !state.table || Boolean(writeBusy);
  $('config-import').disabled = !state.table || Boolean(writeBusy);
  renderConfigImportControls();
}

$('config-export').addEventListener('click', async () => {
  try {
    await withBusy($('config-export'), '正在导出…', async () => {
      const agent = $('config-agent').value;
      const config = await api('/api/config/export' + (agent ? '?agent=' + encodeURIComponent(agent) : ''));
      downloadTextFile('skill-pilot-config.json', JSON.stringify(config, null, 2) + '\n');
      const manual = config.skills.filter(skill => skill.local_modified || skill.source.kind === 'manual').length;
      toast({text: `已导出 ${config.skills.length} 个技能的配置。${manual ? `其中 ${manual} 个需要对方另行补齐，文件里已标明。` : '可将文件交给对方的 Agent 导入。'}`});
    });
  } catch (error) {
    toast({error_id: error.error_id, text: error.message, tone: 'error'});
  }
});

let configImportData = null;
let configImportPlan = null;
let configImportResult = null;
let configImportSequence = 0;
let configImportReading = false;

function configImportAgents() {
  const agent = $('config-import-agent').value;
  return agent ? [agent] : null;
}

function renderConfigImportControls() {
  const busy = Boolean(writeBusy);
  for (const id of ['config-import-file', 'config-import-agent']) {
    $(id).disabled = busy || configImportReading || Boolean(configImportResult);
  }
  const count = (configImportPlan?.install.length || 0) + (configImportPlan?.reuse.length || 0);
  $('config-import-apply').disabled = busy || !state.table?.write_allowed || !configImportPlan || !count;
  $('config-import-apply').hidden = Boolean(configImportResult);
  if (!busy) $('config-import-apply').textContent = count ? `导入 ${count} 个` : '导入';
  $('config-import-close').disabled = busy;
  $('config-import-retry').disabled = busy || configImportReading;
  $('config-import-undo').disabled = busy || !state.table?.write_allowed;
  $('config-import-undo').hidden = !configImportResult?.id;
}

function importReviewHtml(plan, done, unmappedTip, html = () => '') {
  const items = names => names.map(name => ({name, html: html(name), note: [
    (plan.assignments[name] || []).map(nameOf).join('、'),
    plan.dependencies[name]?.length ? `补上所需技能：${plan.dependencies[name].join('、')}` : '',
  ].filter(Boolean).join('；')}));
  return [
    [done ? '安装完成' : '将安装', items(plan.install)],
    ['沿用本机', items(plan.reuse)],
    ['待补齐，本次跳过', plan.skipped.map(row => ({name: row.name, html: html(row.name), note: row.reason}))],
  ].filter(([, rows]) => rows.length).map(([label, rows]) =>
    `<details class="fold fold-inner" ${rows.length <= CONFIRM_FOLD ? 'open' : ''}>
      <summary>${escape(label)} ${rows.length} 个</summary><ul class="confirm-items">${confirmItems(rows)}</ul>
    </details>`).join('') + (plan.unmapped_agents.length
      ? `<p class="muted">以下 Agent 尚未接入，${done ? '相应分配未导入' : unmappedTip}：${escape(plan.unmapped_agents.map(nameOf).join('、'))}。</p>` : '');
}

function renderConfigImportReview(plan, done = false) {
  $('config-import-review').innerHTML = importReviewHtml(plan, done, '可在上方指定接收方');
}

async function previewConfigImport() {
  if (!configImportData) return;
  const sequence = ++configImportSequence;
  configImportPlan = null;
  configImportReading = true;
  $('config-import-review').replaceChildren();
  $('config-import-retry').hidden = true;
  $('config-import-message').textContent = '正在核对配置…';
  renderConfigImportControls();
  try {
    const plan = await api('/api/config/preview', {config: configImportData, agents: configImportAgents()});
    if (sequence !== configImportSequence) return;
    configImportPlan = plan;
    $('config-import-message').textContent = plan.message + (state.table?.write_allowed ? '。' : '。当前为只读模式，只能预览。');
    renderConfigImportReview(plan);
  } catch (error) {
    if (sequence !== configImportSequence) return;
    $('config-import-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
    $('config-import-retry').hidden = false;
  } finally {
    if (sequence === configImportSequence) {
      configImportReading = false;
      renderConfigImportControls();
    }
  }
}

$('config-import').addEventListener('click', () => {
  configImportSequence++;
  configImportData = configImportPlan = configImportResult = null;
  configImportReading = false;
  $('config-import-title').textContent = '导入技能配置';
  $('config-import-file').value = '';
  $('config-import-agent').innerHTML = '<option value="">按配置中的分配</option>' + state.agents.map(agent =>
    `<option value="${escape(agent.id)}">全部给 ${escape(agent.name)}</option>`).join('');
  $('config-import-message').textContent = '选择配置文件后，即可核对可导入和待补齐的技能。';
  $('config-import-review').replaceChildren();
  $('config-import-retry').hidden = true;
  renderConfigImportControls();
  $('config-import-dialog').showModal();
});

$('config-import-file').addEventListener('change', async event => {
  const sequence = ++configImportSequence;
  const file = event.target.files[0];
  configImportData = configImportPlan = null;
  configImportReading = true;
  $('config-import-review').replaceChildren();
  $('config-import-retry').hidden = true;
  $('config-import-message').textContent = file ? '正在读取文件…' : '请先选择配置文件。';
  renderConfigImportControls();
  try {
    if (!file) return;
    if (file.size > 1024 * 1024) throw new Error('配置文件太大，请使用 Skill Pilot 导出的技能清单。');
    const text = await file.text();
    if (sequence !== configImportSequence) return;
    try { configImportData = JSON.parse(text); }
    catch { throw new Error('配置文件没能读懂，请选择 Skill Pilot 导出的文件。'); }
    if (!configImportData || typeof configImportData !== 'object' || Array.isArray(configImportData)) {
      configImportData = null;
      throw new Error('这不是 Skill Pilot 配置文件，请重新导出。');
    }
  } catch (error) {
    if (sequence === configImportSequence) $('config-import-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
  } finally {
    if (sequence === configImportSequence) {
      configImportReading = false;
      renderConfigImportControls();
      if (configImportData !== null) await previewConfigImport();
    }
  }
});

$('config-import-agent').addEventListener('change', previewConfigImport);
$('config-import-retry').addEventListener('click', previewConfigImport);
$('config-import-close').addEventListener('click', () => $('config-import-dialog').close());
$('config-import-dialog').addEventListener('cancel', event => { if (writeBusy) event.preventDefault(); });
$('config-import-dialog').addEventListener('close', () => { configImportSequence++; });
$('config-import-dialog').querySelector('form').addEventListener('submit', event => event.preventDefault());

async function undoConfigImport(result, button) {
  if (await undoOperation(result.id, {skills: [...result.install, ...result.reuse], message: result.message, button})) {
    if (result === configImportResult) $('config-import-dialog').close();
  }
}

$('config-import-undo').addEventListener('click', event => undoConfigImport(configImportResult, event.currentTarget));
$('config-import-apply').addEventListener('click', async event => {
  if (!configImportPlan || writeBusy) return;
  const plan = configImportPlan;
  await runWrite({
    button: event.currentTarget, busyText: '正在下载并导入…',
    onError: error => {
      configImportPlan = null;
      $('config-import-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
      $('config-import-retry').hidden = false;
      renderConfigImportControls();
    },
    work: async () => {
      const result = await api('/api/config/apply', {config: configImportData, agents: configImportAgents(), revision: plan.revision, confirmed: true});
      configImportResult = result;
      const reminder = newSessionReminderText(result.new_session_agents || []);
      $('config-import-title').textContent = '导入结果';
      $('config-import-message').textContent = result.message
        + (result.complete ? '。' : '。未完成项见下方明细。')
        + (reminder ? ` ${reminder}。` : '');
      renderConfigImportReview({...plan, ...result}, true);
      await refreshEverything();
      return result;
    },
    success: result => ({
      text: result.complete ? result.message : '可用部分已处理，未完成项见导入结果。',
      reminder: newSessionReminderText(result.new_session_agents || []),
      reminderSource: result.id ? {operationIds: [result.id], agents: result.new_session_agents || [], kind: 'enable'} : null,
      undo: result.id ? button => undoConfigImport(result, button) : null,
    }),
  });
});

/* ==================== 团队技能商店：设置里连上分享站；「团队」页浏览、装上、评价、上架 ==================== */

/* 商店里的名字、说明、推荐语和评价都是同事写的：一律当纯文字转义。
   技能可能本机还没有，所以名字用上架者给的中文名，不查本机的整理结果。 */
const STORE_STATUS = {
  installed: ['tag-ok', '已安装'], update: ['tag', '有新版'], installable: ['tag-quiet', '可安装'],
  lark: ['tag-quiet', '飞书官方'], conflict: ['tag-warn', '本机有同名技能'], blocked: ['tag-warn', '暂不可装'],
  mine: ['tag-quiet', '我的上架'],
};
const storeTitle = card => card.title || card.name;
const teamReadOnly = () => state.table ? !state.table.write_allowed : !state.writeAllowed;
const teamCanWrite = () => Boolean(state.table?.write_allowed) && !writeBusy;
// 还没整理过时没有技能表，就看 /api/status 给的只读状态。
const teamSettingsWritable = () => state.table ? Boolean(state.table.write_allowed) : state.writeAllowed;
let teamUrlEdited = false;

async function refreshTeam() {
  const prevTeam = state.team;
  const prevKey = prevTeam ? `${prevTeam.configured ? 1 : 0}|${prevTeam.url || ''}|${prevTeam.member?.id || ''}` : '';
  try {
    state.team = await api('/api/team');
  } catch (error) {
    state.team = {configured: false, url: '', has_key: false, member: null, error: error.message, error_id: error.error_id};
  }
  const nextKey = `${state.team.configured ? 1 : 0}|${state.team.url || ''}|${state.team.member?.id || ''}`;
  if (!state.team.configured || (prevTeam && prevKey !== nextKey)) {
    resetStoreHealth();
  }
  document.querySelector('.nav-item[data-page="team"]').hidden = !state.team.configured;
  document.querySelector('.nav-item[data-page="tools"]').hidden = !state.team.configured;
  renderTeamSettings();
  renderTeam();
  if (homeVisible) renderHomeTodos();
}

function renderTeamSettings() {
  const team = state.team;
  if (!team) return;
  if (!teamUrlEdited) $('team-url').value = team.url || '';
  const connected = Boolean(team.member);
  $('team-name-label').hidden = connected;
  $('team-name').hidden = connected;
  $('team-key').placeholder = team.has_key ? '已保存；不改就留空' : '粘贴管理员给你的口令';
  $('team-message').textContent = [team.error || (team.member ? `已连接，你是 ${team.member.name}。` : ''),
    teamSettingsWritable() ? '' : '只读模式下不能修改。'].filter(Boolean).join(' ');
  if (team.error) appendFeedback($('team-message'), team.error_id);
  $('team-goto').hidden = !team.configured;
  const locked = !teamSettingsWritable() || Boolean(writeBusy);
  for (const element of $('team-form').querySelectorAll('input, #team-save, #team-key-toggle')) element.disabled = locked;
}

function setTeamKeyOpen(open) {
  $('team-key-box').hidden = !open;
  $('team-key-toggle').setAttribute('aria-expanded', String(open));
}

$('team-url').addEventListener('input', () => { teamUrlEdited = true; });
$('team-key-toggle').addEventListener('click', () => setTeamKeyOpen($('team-key-box').hidden));
$('team-goto').addEventListener('click', () => showPage('team'));
$('team-setup').addEventListener('click', () => gotoPlace('settings/team'));

$('team-form').addEventListener('submit', event => {
  event.preventDefault();
  let failed = false;
  withBusy($('team-save'), '正在连接…', async () => {
    try {
      const result = await api('/api/team/settings', {
        url: $('team-url').value.trim(),
        name: $('team-name').value.trim(),
        key: $('team-key').value.trim(),
      });
      teamUrlEdited = false;
      $('team-name').value = '';
      $('team-key').value = '';
      setTeamKeyOpen(false);
      state.team = result;
      state.store = null;
      resetStoreHealth();
      forgetCandidates();
      document.querySelector('.nav-item[data-page="team"]').hidden = false;
      document.querySelector('.nav-item[data-page="tools"]').hidden = false;
      toolsView.rows = null;
      toast({text: `已连上分享站，你是 ${result.member.name}。`});
    } catch (error) {
      failed = true;
      $('team-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
      toast({error_id: error.error_id, text: error.message, tone: 'error'});
    }
  }).finally(() => {
    // withBusy 会放开按钮，这里按最新状态重画（只读、写入中会重新禁用），并保留刚才的报错。
    const message = $('team-message').textContent;
    renderTeamSettings();
    if (failed) $('team-message').textContent = message;
  });
});

/* 轻量活跃上报：只通知本机后台按会话节流上报，不阻塞页面、静默忽略失败。 */
function pingTeamActivity() {
  if (!state.team?.configured || teamReadOnly()) return;
  api('/api/team/activity', {}).catch(() => {});
}

/* 进团队页：先画已知的，再读最新状态和商店目录。 */
async function enterTeam(teamReady) {
  renderTeam();
  await (teamReady || refreshTeam());
  if (state.team?.configured && !state.team.error) {
    pingTeamActivity();
    await loadStore();
  }
}

let storeSequence = 0;

/* 安装队列：点一次「装上」就加入，后台一个接一个装；页面不锁，可以继续逛、继续加。 */
const queueActive = item => item.status === 'waiting' || item.status === 'running';
const storeQueueItem = key => (state.queue?.items || []).find(item => item.key === key) || null;
const queueHasActive = (items = state.queue?.items || []) => items.some(queueActive);
let queueTimer = null;
let queueVersion = 0;   // 写队列或重新读时作废还在路上的旧结果，免得刚加入的又被旧数据盖掉

function scheduleQueuePoll() {
  if (queueTimer) return;
  queueTimer = setTimeout(() => {
    queueTimer = null;
    readQueue();
  }, 1000);
}

function stopQueuePolling() {
  clearTimeout(queueTimer);
  queueTimer = null;
}

function readQueue() {
  const version = ++queueVersion;
  api('/api/team/queue').then(result => {
    if (version !== queueVersion) return;
    applyQueue(result);
  }).catch(() => {
    if (version !== queueVersion) return;
    // 队列读不到不耽误逛商店；还有没装完的，过一秒再试。
    if (queueHasActive()) scheduleQueuePoll();
    else stopQueuePolling();
  });
}

function applyQueue(result, {force = false} = {}) {
  const before = state.queue?.items || [];
  const beforeStatus = new Map(before.map(item => [item.key, item.status]));
  const beforeActive = before.some(queueActive);
  const items = Array.isArray(result?.items) ? result.items : [];
  const afterActive = items.some(queueActive);
  const finished = items.some(item => (item.status === 'done' || item.status === 'failed')
    && beforeStatus.has(item.key) && beforeStatus.get(item.key) !== item.status);
  const changed = force || JSON.stringify(items) !== JSON.stringify(before);
  state.queue = {items};
  // 有技能装好了或没装上：重读目录，卡片和详情跟着变。
  if (finished) loadStore({syncQueue: false}).catch(() => {});
  // 整个队列都结束后，在后台刷新一次技能页数据，不锁页面、不挡操作。
  if (beforeActive && !afterActive) {
    refreshEverything().catch(error => toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true}));
  }
  if (changed) {
    if (state.page === 'team') renderTeam();
    else renderStoreQueue();
    if (linkBatch?.queued) renderInstallRail();
    if (state.storeDetail) renderStoreDetail();
    // 团队安装也是后台任务之一，页头任务列表要跟着出现和结束。
    readJobs();
  }
  if (afterActive) scheduleQueuePoll();
  else stopQueuePolling();
}

async function addToStoreQueue(item) {
  queueVersion += 1;   // 还在路上的队列读取作废，别把刚加入的盖掉
  const body = item.links ? {links: item.links} : item.github ? {github: item.github} : item.pack ? {pack: item.pack, keys: item.keys} : {key: item.key};
  const result = await api('/api/team/queue', body);
  queueVersion += 1;   // 写入期间发出的读取也作废，以这次返回的队列为准
  return result;
}

function trackPackBatch(pack, result, beforeIds) {
  const items = (result?.items || []).filter(item => item.pack === pack.key && (!beforeIds.has(item.id) || queueActive(item)));
  if (!items.length) return;
  const batch = {ids: new Set(items.map(item => item.id)), title: pack.title, installed: new Set(), announced: false};
  for (const item of items) {
    if (item.status !== 'done') continue;
    const names = item.installed?.length ? item.installed : [item.name].filter(Boolean);
    for (const name of names) batch.installed.add(name);
  }
  packBatches.set(pack.key, batch);
}

async function clearStoreQueue(button) {
  await withBusy(button, '正在清除…', async () => {
    try {
      queueVersion += 1;
      const result = await api('/api/team/queue/clear', {});
      queueVersion += 1;
      applyQueue(result, {force: true});
    } catch (error) {
      toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
    }
  });
}

async function retryStoreQueue(key, button) {
  const item = storeQueueItem(key);
  await withBusy(button, '正在重试…', async () => {
    try {
      const body = item?.kind !== 'github_install' ? {key} : item.link ? {links: [`https://github.com/${item.repository}`]} : {github: item.repository};
      applyQueue(await addToStoreQueue(body), {force: true});
    } catch (error) {
      toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
    }
  });
}

async function loadStore({syncQueue = true} = {}) {
  if (syncQueue) readQueue();
  const sequence = ++storeSequence;
  try {
    const result = await api('/api/team/catalog');
    if (sequence !== storeSequence) return;
    state.store = result;
    state.storeError = '';
    state.storeErrorId = '';
    if (result?.skill_health_supported !== true) {
      resetStoreHealth();
    }
  } catch (error) {
    if (sequence !== storeSequence) return;
    state.storeError = error.message;
    state.storeErrorId = error.error_id;
  }
  renderTeam();
  if (state.store?.skill_health_supported === true && (state.storeView === 'health' || !state.storeHealth)) {
    loadStoreHealth({silent: state.storeView !== 'health'});
  }
  if (state.storeDetail) renderStoreDetail();
  if (githubHasPending()) scheduleGithubDigestPoll();
  else stopGithubDigestPolling();
}

/* 自己能上架的技能（含已上架的是否改过）：打开上架窗口或看“我上架的”时才读。 */
let storeCandidates = null;
let storeCandidateData = null;   // 上架候选、现有技能包和整理建议
async function loadCandidates() {
  storeCandidateData = await api('/api/team/listings/candidates');
  storeCandidates = storeCandidateData.skills;
  return storeCandidates;
}

function forgetCandidates() {
  storeCandidates = null;
  storeCandidateData = null;
}

/* ---------- 排序与筛选：只看数据，不碰页面，方便单独测试 ---------- */

const storeTime = card => Date.parse(card.updated_at) || 0;
const storeScore = card => card.rating?.count ? card.rating.average : -1;
const storeInstalls = card => Number.isInteger(card.installs) ? card.installs : 0;
const STORE_SORTS = {
  latest: (a, b) => storeTime(b) - storeTime(a),
  rating: (a, b) => storeScore(b) - storeScore(a) || (b.rating?.count || 0) - (a.rating?.count || 0) || storeTime(b) - storeTime(a),
  installs: (a, b) => storeInstalls(b) - storeInstalls(a) || b.listings.length - a.listings.length || storeScore(b) - storeScore(a) || storeTime(b) - storeTime(a),
};

function storeFilter(cards, {query = '', group = '', mine = false} = {}) {
  const words = query.trim().toLowerCase();
  return cards.filter(card =>
    (!mine || card.local?.status === 'mine') &&
    (!group || (group === '-' ? !card.group : card.group === group)) &&
    (!words || [card.name, card.title, card.summary, card.description, card.group,
      ...card.listings.flatMap(item => [item.note, item.member?.name])]
      .some(value => String(value || '').toLowerCase().includes(words))));
}

function storeGroups(cards) {
  const counts = new Map();
  for (const card of cards) counts.set(card.group || '-', (counts.get(card.group || '-') || 0) + 1);
  const cmp = typeof compareZh === 'function' ? compareZh : (a, b) => a.localeCompare(b, 'zh-CN');
  return [...counts].sort((a, b) => (a[0] === '-') - (b[0] === '-') || b[1] - a[1] || cmp(a[0], b[0]));
}

/* 一句话：没整理过中文名的技能没有，就用技能自带说明的第一句。 */
function storeSummary(card) {
  if (card.summary) return card.summary;
  const first = String(card.description || '').split(/[\n。！？!?]/).map(part => part.trim()).find(Boolean) || '';
  return first.length > 60 ? first.slice(0, 60) + '…' : first;
}

/* 谁推荐的：两个人以内写全名，多了写“某某等 N 人”。 */
function storeRecommenders(card) {
  const names = card.listings.map(item => item.member.name);
  return names.length > 2 ? `${names[0]} 等 ${names.length} 人推荐` : `${names.join('、')} 推荐`;
}

/* ---------- 小部件：星级、状态标签、卡片、列表行 ---------- */

const starIcon = on => `<svg class="star${on ? ' is-on' : ''}" aria-hidden="true" focusable="false"><use href="#sp-star"/></svg>`;
const starsHtml = stars => `<span class="stars" role="img" aria-label="${stars} 星">${[1, 2, 3, 4, 5].map(n => starIcon(n <= stars)).join('')}</span>`;

function storeRatingHtml(rating) {
  if (!rating?.count) return '<span class="rating is-empty">暂无评价</span>';
  return `<span class="rating" aria-label="${rating.average.toFixed(1)} 分，${rating.count} 人评价">${starIcon(true)}<b>${rating.average.toFixed(1)}</b><span>${rating.count} 人评</span></span>`;
}

/* 安装人数：旧版分享站没有这个字段，0 也不显示，免得留下空位或分隔点。 */
function storeInstallsHtml(card) {
  return Number.isInteger(card.installs) && card.installs > 0
    ? `<span class="store-installs">${number(card.installs)} 人已安装</span>`
    : '';
}

function storeFactsHtml(card) {
  return `<p class="store-facts">${storeRatingHtml(card.rating)}${storeInstallsHtml(card)}<span>${escape(storeRecommenders(card))}</span>${card.group ? `<span>${escape(card.group)}</span>` : ''}</p>`;
}

function storeVersionText(card) {
  const date = friendlyDate(card.published_at);
  return `第 ${number(card.revision || 1)} 版${date ? ` · ${date}发布` : ''}`;
}

function storeReleasesHtml(card) {
  if (!card.team_made) return '';
  const contributors = [...new Set(card.contributors || [])].join('、') || card.listings?.[0]?.contributor_name;
  const releases = [...(card.releases || [])].sort((a, b) => b.revision - a.revision).slice(0, 10);
  return `<p class="row-note">${escape(storeVersionText(card))}</p>
    ${contributors ? `<p class="row-note">共创者：${escape(contributors)}</p>` : ''}
    ${releases.length ? `<details class="fold fold-inner"><summary>版本历史</summary>
      <ul class="store-releases">${releases.map(release => `<li>第 ${number(release.revision)} 版 · ${escape(friendlyDate(release.at))} · ${escape(release.summary)}${release.contributor ? ` · ${escape(release.contributor)}参与改进` : ''}</li>`).join('')}</ul>
    </details>` : '<p class="row-note">从下次发布开始记录</p>'}`;
}

function storeStatusTag(card) {
  const queued = storeQueueItem(card.key);
  if (queued?.status === 'waiting') return '<span class="tag tag-quiet">排队中</span>';
  if (queued?.status === 'running') return '<span class="tag">正在安装</span>';
  const [tone, label] = STORE_STATUS[card.local?.status] || ['tag-quiet', card.local?.label || ''];
  return label ? `<span class="tag ${tone}">${escape(label)}</span>` : '';
}

const sizeText = bytes => bytes < 1024 ? `${bytes} 字节` : bytes < 1024 * 1024 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;

const storeIndexCache = new WeakMap();
function storeIndex(store = state.store) {
  if (!store || typeof store !== 'object') return null;
  let idx = storeIndexCache.get(store);
  if (idx && idx.packs === store.packs && idx.cards === store.cards) return idx;
  const packMap = new Map();
  for (const pack of store.packs || []) packMap.set(pack.key, pack);
  const cardMap = new Map();
  for (const card of store.cards || []) cardMap.set(card.key, card);
  idx = {packs: store.packs, cards: store.cards, packMap, cardMap};
  storeIndexCache.set(store, idx);
  return idx;
}

const storePack = key => typeof storeIndex === 'function' ? storeIndex()?.packMap.get(key) || null : (state.store?.packs || []).find(pack => pack.key === key) || null;

/* 卡片属于哪个技能包：目录里通常只有一个。 */
function storePackOf(card) {
  return (card.packs || []).map(storePack).find(Boolean) || null;
}

const storePackTime = pack => Date.parse(pack.updated_at) || 0;

function storePackTitles(pack) {
  const cardMap = typeof storeIndex === 'function' ? storeIndex()?.cardMap : null;
  const cards = state.store?.cards || [];
  return (pack.cards || []).map(key => cardMap ? cardMap.get(key) : cards.find(card => card.key === key)).filter(Boolean).map(storeTitle);
}

/* 包里前三个技能的中文名，多的用省略号。 */
function storePackSummary(pack) {
  const titles = storePackTitles(pack);
  return titles.slice(0, 3).join(' · ') + (titles.length > 3 ? '…' : '');
}

/* 包的状态：全装了、装了一部分、还没装，自己上架的单独写。 */
function storePackStatus(pack) {
  if (pack.mine) return ['tag-quiet', '我的上架'];
  const total = pack.local?.total || (pack.cards || []).length;
  const installed = pack.local?.installed || 0;
  if (total && installed >= total) return ['tag-ok', '已安装'];
  if (installed) return ['tag', `已装 ${installed}/${total}`];
  return ['tag-quiet', `${total} 个技能`];
}

function storePackTag(pack) {
  const [tone, label] = storePackStatus(pack);
  return `<span class="tag ${tone}">${escape(label)}</span>`;
}

/* 安装时要一起带上的前置依赖：只数本机还没有的。 */
function storeNeedsHtml(card) {
  const needs = (card.needs || []).filter(item => item.status !== 'have');
  if (!needs.length) return '';
  const text = `安装时一起安装：${needs.map(item => item.title || item.name).join('、')}`;
  return `<span class="flag store-needs" role="img" aria-label="${escape(text)}" data-hint="${escape(text)}">${icon('link')}需要 ${needs.length} 个</span>`;
}

function storeReplacesFlagHtml(card) {
  const replaces = card.replaces || [];
  if (!replaces.length) return '';
  const local = card.replaces_local || [];
  const text = local.length
    ? `替代本机已有旧版：${local.map(item => item.title || item.name).join('、')}`
    : `替代旧技能：${replaces.join('、')}`;
  const label = local.length ? `可替代本机 ${local.length} 个旧版` : '替代旧版';
  return `<span class="flag store-replaces-flag${local.length ? ' is-local' : ''}" role="img" aria-label="${escape(text)}" data-hint="${escape(text)}">${icon('update-up')}${label}</span>`;
}

function storeCardHtml(card) {
  const quote = card.listings.find(item => item.note);
  const people = card.listings.length > 1 ? `<span>${card.listings.length} 人推荐</span>` : '';
  return `<button class="store-card" type="button" data-store-open="${escape(card.key)}">
    <span class="store-card-top"><span class="store-card-title">${escape(storeTitle(card))}</span>${storeStatusTag(card)}</span>
    <span class="store-card-sum">${escape(storeSummary(card))}</span>
    <span class="store-card-quote">${quote
      ? `“${escape(quote.note)}”<span class="by"> — ${escape(quote.member.name)}</span>`
      : `<span class="by">${escape(storeRecommenders(card))}</span>`}</span>
    <span class="store-card-foot">${storeRatingHtml(card.rating)}${storeInstallsHtml(card)}${people}${card.group ? `<span>${escape(card.group)}</span>` : ''}${storeNeedsHtml(card)}${storeReplacesFlagHtml(card)}${card.team_made ? `<span>${escape(storeVersionText(card))}</span>` : ''}</span>
  </button>`;
}

/* 包卡片：和普通卡片同尺寸，后面露出两层边，看起来是叠起来的一摞。 */
function storePackCardHtml(pack) {
  const quote = pack.note
    ? `“${escape(pack.note)}”<span class="by"> — ${escape(pack.member.name)}</span>`
    : `<span class="by">${escape(pack.member.name)}</span>`;
  const tokens = !pack.mine && pack.tokens > 0 && (pack.local?.installable || 0) > 0
    ? `<span>每个 Agent 约 +${tokenText(pack.tokens)} Token</span>` : '';
  return `<div class="store-pack">
    <span class="store-pack-layer is-far" aria-hidden="true"></span>
    <span class="store-pack-layer" aria-hidden="true"></span>
    <button class="store-card store-pack-card" type="button" data-store-open="${escape(pack.key)}">
      <span class="store-card-top"><span class="store-card-title">${icon('stack', 'store-pack-icon')}${escape(pack.title)}</span>${storePackTag(pack)}</span>
      <span class="store-card-sum">${escape(storePackSummary(pack))}</span>
      <span class="store-card-quote">${quote}</span>
      ${tokens ? `<span class="store-card-foot">${tokens}</span>` : ''}
    </button>
  </div>`;
}

function storeRowHtml(card, options) {
  const child = Boolean(options && options.child);
  const hidePack = Boolean(options && options.hidePack);
  const mine = state.storeMine;
  const candidate = mine ? storeCandidates?.find(item => item.name === card.name) : null;
  const pack = hidePack ? null : storePackOf(card);
  const locked = teamCanWrite() ? '' : ' disabled';
  const end = mine
    ? `${card.pending_suggestions_count ? `<button class="btn btn-small btn-update" type="button" data-store-suggestions-open="${escape(card.name)}">待审核 ${number(card.pending_suggestions_count)}</button>` : ''}
       ${candidate?.changed ? `<button class="btn btn-small btn-update" type="button" data-store-republish="${escape(card.name)}"${locked}>上架新版</button>`
         : candidate && !candidate.unavailable ? `<button class="btn btn-small btn-quiet" type="button" data-store-republish="${escape(card.name)}"${locked}>编辑信息</button>` : ''}
       ${pack && state.store?.packs_supported !== false ? `<button class="btn btn-small btn-quiet" type="button" data-store-pack-edit="${escape(pack.id)}"${locked}>改技能包</button>` : ''}
       <button class="btn btn-small btn-quiet" type="button" data-store-unlist="${escape(card.name)}"${locked}>下架…</button>`
    : storeStatusTag(card);
  const sub = escape(storeSummary(card) || card.listings.find(item => item.note)?.note || '');
  return `<div class="store-row${child ? ' is-pack-child' : ''}">
    <button class="store-row-main" type="button" data-store-open="${escape(card.key)}">
      <span class="store-row-name"><span class="t">${escape(storeTitle(card))}</span>${card.title ? `<span class="skill-id">${escape(card.name)}</span>` : ''}${storeNeedsHtml(card)}${storeReplacesFlagHtml(card)}</span>
      <span class="store-row-sub">${card.team_made ? `${escape(storeVersionText(card))}${sub ? ' · ' : ''}` : ''}${sub}${pack ? `<span class="store-row-pack">属于「${escape(pack.title)}」</span>` : ''}</span>
    </button>
    <span class="store-row-rating">${storeRatingHtml(card.rating)}${storeInstallsHtml(card)}</span>
    <span class="store-row-by">${escape(mine ? `${friendlyDate(storeMyListing(card)?.created_at || storeMyListing(card)?.updated_at)}上架` : storeRecommenders(card))}</span>
    <span class="store-row-end">${end}</span>
  </div>`;
}

/* ---------- 安装队列：排队中、正在装、装好了、没装上 ---------- */

/* GitHub 仓库装完：写装上、本机已有、同名没装各几个；完整说明放在悬停提示里。 */
function githubQueueNote(item) {
  const parts = [
    item.installed?.length ? `安装了 ${item.installed.length} 个` : '',
    item.reuse?.length ? `${item.reuse.length} 个本机已有` : '',
    item.skipped?.length ? `${item.skipped.length} 个同名没装` : '',
  ].filter(Boolean);
  return parts.length ? `<small class="item-note" title="${escape(item.message || '')}">${parts.join('，')}</small>` : '';
}

/* 「去启用」按钮带上刚装好的技能名：到技能页后直接放进「启用到…」窗口，不动原有勾选。 */
const gotoNamesAttr = names => names?.length ? ` data-store-goto-names="${escape(JSON.stringify([...new Set(names)]))}"` : '';
const gotoNames = button => {
  try {
    const names = JSON.parse(button.dataset.storeGotoNames || '[]');
    return Array.isArray(names) ? names.filter(name => typeof name === 'string') : [];
  } catch {
    return [];
  }
};

/* 装上一个就打开它；装上多个时按这批的标签到技能页去启用。 */
function githubQueueAction(item) {
  const names = item.installed?.length ? item.installed : item.reuse || [];
  if (names.length === 1) return `<button class="link-btn" type="button" data-store-goto="${escape(names[0])}">前往分配</button>`;
  if (item.tag && item.installed?.length > 1) {
    return `<button class="link-btn" type="button" data-store-goto-tag="${escape(item.tag)}"${gotoNamesAttr(item.installed)}>去启用这 ${item.installed.length} 个</button>`;
  }
  return '';
}

function storeQueueRowHtml(item, locked = false) {
  const github = item.kind === 'github_install';
  const extra = item.status === 'done' && !github
    ? (item.installed || []).filter(name => name !== item.name).length
    : 0;
  const status = item.status === 'done'
    ? `<span class="tag tag-ok">安装完成</span>${github ? githubQueueNote(item) : extra ? `<small class="item-note">含 ${extra} 个前置依赖</small>` : ''}${!github && item.replaced_local?.length ? `<small class="item-note">本机含 ${item.replaced_local.length} 个旧版</small>` : ''}`
    : item.status === 'failed'
      ? `<span class="tag ${item.installed?.length ? 'tag-warn' : 'tag-danger'}">${item.installed?.length ? '部分安装完成' : '安装失败'}：${escape(item.message || '原因未知')}</span>`
      : item.status === 'running'
        ? '<span class="tag">正在安装</span>'
        : '<span class="tag tag-quiet">排队中</span>';
  const action = item.status === 'done'
    ? github ? githubQueueAction(item) : `<button class="link-btn" type="button" data-store-goto="${escape(item.name)}">前往分配</button>`
    : item.status === 'failed'
      ? `${github && item.installed?.length ? githubQueueAction(item) : ''}<button class="btn btn-small btn-quiet" type="button" data-store-queue-retry="${escape(item.key)}"${locked ? ' disabled' : ''}>${item.installed?.length ? '重试未完成项' : '重试'}</button>`
      : '';
  return `<div class="item-row">
    <div>
      <div class="item-title">${escape(item.title || item.name || '')}</div>
      <div class="store-queue-state">${status}</div>
    </div>
    ${action ? `<span class="item-end">${action}</span>` : ''}
  </div>`;
}

let queueExpanded = new Set();

/* 带包的条目合成一组，没包的照旧一行；组按第一次出现的顺序排。 */
function storeQueueGroups(items) {
  const groups = [], index = new Map();
  for (const item of items) {
    if (!item.pack) {
      groups.push({pack: '', pack_title: '', items: [item]});
      continue;
    }
    let group = index.get(item.pack);
    if (!group) {
      group = {pack: item.pack, pack_title: item.pack_title || '', items: []};
      index.set(item.pack, group);
      groups.push(group);
    }
    group.items.push(item);
  }
  return groups;
}

function storeQueuePackStatus(group) {
  const total = group.items.length;
  const done = group.items.filter(item => item.status === 'done').length;
  const failed = group.items.filter(item => item.status === 'failed').length;
  if (done === total) return ['tag-ok', `安装完成 ${total}/${total}`];
  if (failed && !group.items.some(queueActive)) return ['tag-danger', `${failed} 个没装成`];
  if (group.items.every(item => item.status === 'waiting')) return ['tag-quiet', '排队中'];
  return ['tag', `正在安装 ${done}/${total}`];
}

function storeQueuePackHtml(group, locked = false) {
  const open = queueExpanded.has(group.pack);
  const [tone, label] = storeQueuePackStatus(group);
  const done = group.items.filter(item => item.status === 'done').length;
  const action = done === group.items.length
    ? `<button class="link-btn" type="button" data-store-goto-tag="${escape(group.pack_title)}"${gotoNamesAttr(group.items.map(item => item.name).filter(Boolean))}>去启用这 ${group.items.length} 个</button>`
    : '';
  return `<div class="store-pack-queue" data-store-pack-queue="${escape(group.pack)}">
    <div class="store-pack-queue-head">
      <button class="store-pack-toggle${open ? ' is-open' : ''}" type="button" data-store-queue-pack="${escape(group.pack)}"
        aria-expanded="${open}" aria-label="${open ? '收起' : '展开'}「${escape(group.pack_title)}」">${icon('chevron-left')}</button>
      <span class="store-pack-queue-name">${icon('stack')}<span>${escape(group.pack_title)}</span></span>
      <span class="store-pack-queue-state"><span class="tag ${tone}">${escape(label)}</span></span>
      ${action ? `<span class="store-pack-queue-action">${action}</span>` : ''}
    </div>
    ${open ? `<div class="store-pack-queue-items">${group.items.map(item => storeQueueRowHtml(item, locked)).join('')}</div>` : ''}
  </div>`;
}

function renderStoreQueue() {
  const box = $('store-queue');
  const list = $('store-queue-items');
  const items = state.queue?.items || [];
  const hadFocus = box.contains(document.activeElement);
  const activeElement = document.activeElement;
  const focusKey = activeElement?.dataset.storeGotoTag || activeElement?.dataset.storeGoto
    || activeElement?.dataset.storeQueueRetry || activeElement?.dataset.storeQueuePack || '';
  const wasHidden = box.hidden;
  box.hidden = !items.length;
  const active = items.filter(queueActive).length;
  $('store-queue-left').textContent = active ? `待安装 ${active} 个` : '';
  $('store-queue-clear').hidden = !items.some(item => item.status === 'done' || item.status === 'failed');
  $('store-queue-clear').disabled = teamReadOnly();
  const html = storeQueueGroups(items).map(group => group.pack
    ? storeQueuePackHtml(group, teamReadOnly() || jobsBlocked())
    : storeQueueRowHtml(group.items[0], teamReadOnly() || jobsBlocked())).join('');
  const changed = list.innerHTML !== html;
  if (changed) list.innerHTML = html;
  // 队列每秒重画一次：刚按过的按钮可能没了，焦点放回同一处或队列标题。
  if ((changed || wasHidden !== box.hidden) && hadFocus) {
    const next = focusKey && [...box.querySelectorAll('[data-store-goto-tag], [data-store-goto], [data-store-queue-retry], [data-store-queue-pack]')]
      .find(button => (button.dataset.storeGotoTag || button.dataset.storeGoto
        || button.dataset.storeQueueRetry || button.dataset.storeQueuePack) === focusKey);
    const fallback = box.hidden
      ? (!($('store-all').hidden) ? $('store-all-title') : ($('store-views').querySelector('[aria-selected="true"]:not([hidden])') || $('store-search')))
      : $('store-queue-title');
    (next || fallback).focus();
  }
}

/* ---------- 商店首页：几排推荐 + 全部技能 ---------- */

/* 几排推荐按这个顺序挑卡片；同一张卡片只出现在第一排挑中它的地方，免得几排看起来一样。 */
const STORE_SHELVES = [
  {sort: 'installs', title: '安装最多', pick: cards => cards.filter(card => storeInstalls(card) > 1)},
  {sort: 'rating', title: '最受好评', pick: cards => cards.filter(card => card.rating?.count)},
  {sort: 'latest', title: '最新上架', pick: cards => cards},
];
const SHELF_SIZE = 4;
const SHELF_MIN = 8;   // 技能少于这个数时不分几排，直接看全部

const storeQuery = () => $('store-search').value.trim();
const storeBrowsing = () => !storeQuery() && !state.storeGroup && !state.storeMine;

/* ---------- GitHub 最近热门：后台按星数排好，最多 20 个 ---------- */

/* 后台给的是 UTC 时间：只写差几天；读不出的时间不写。 */
function githubCreatedText(value) {
  const time = Date.parse(value);
  if (Number.isNaN(time)) return '';
  const days = Math.max(0, Math.floor((Date.now() - time) / 86400000));
  return days ? `${number(days)} 天前新建` : '今天新建';
}

const githubQueueKey = repository => `github:${repository}`;

/* 状态沿用团队卡片那套标签：在安装队列里写「排队中」「正在安装」，其余按本机写「已安装」「可安装」。 */
function githubStatusTag(repo) {
  const queued = storeQueueItem(githubQueueKey(repo.repository));
  if (queued?.status === 'waiting') return '<span class="tag tag-quiet">排队中</span>';
  if (queued?.status === 'running') return '<span class="tag">正在安装</span>';
  const [tone, label] = STORE_STATUS[repo.local?.status] || [];
  return label ? `<span class="tag ${tone}">${escape(label)}</span>` : '';
}

const GITHUB_CATEGORIES = ['开发编程', '文档写作', '数据检索', '设计视觉', '效率工具', '其他'];
const GITHUB_CURATED_SIZE = 6;
const githubRepos = () => state.store?.github?.repos || [];
const githubRepo = repository => githubRepos().find(repo => repo.repository === repository) || null;
function githubRepoCategory(repo) {
  const value = repo?.digest_status === 'ready' ? String(repo?.digest?.category || '').trim() : '';
  return GITHUB_CATEGORIES.includes(value) ? value : '';
}
const githubDetailKey = repository => `github-repo:${repository}`;
const githubErrorText = error => error instanceof TypeError
  ? '没能连接到 Skill Pilot，请稍后重试。'
  : String(error?.message || '操作没有完成，请稍后重试。');

/* 安装入口：卡片和详情底部共用，点一下加入安装队列；排队中、正在安装时由状态标签说明，不再显示按钮。
   只读预览时禁用并写原因。 */
function githubInstallHtml(repo) {
  const queued = storeQueueItem(githubQueueKey(repo.repository));
  if (repo.local?.status !== 'installable' || (queued && queueActive(queued))) return '';
  const readOnly = teamReadOnly();
  return `<button class="btn btn-small btn-primary" type="button" data-github-install="${escape(repo.repository)}"
    aria-label="${escape(`安装 ${repo.repository}`)}"${readOnly ? ' disabled title="只读预览，无法安装技能。"' : ''}>安装</button>`;
}

/* 点一下就加入安装队列：后台下载、装进技能库，不跳页、不锁页面。按钮随后消失，焦点留在这张卡片或详情里。 */
async function queueGithubInstall(repository, button) {
  if (jobsBlocked()) return;
  const inDetail = $('detail-body').contains(button);
  await withBusy(button, '正在加入…', async () => {
    try {
      applyQueue(await addToStoreQueue({github: repository}), {force: true});
    } catch (error) {
      toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
    }
  });
  if (button.isConnected) return;
  if (inDetail) focusStorePanel('.github-detail-actions button, .github-detail-actions a');
  else $('store-shelves').querySelector(`[data-github-card="${CSS.escape(repository)}"] [data-github-open]`)?.focus({preventScroll: true});
}

/* 热门仓库卡片不是详情入口，外层用 div；标题是打开详情的按钮，安装和打开 GitHub 也放在卡片里面。 */
function githubCardHtml(repo) {
  const repository = String(repo.repository || '');
  const [owner, ...rest] = repository.split('/');
  const name = rest.join('/');
  const digest = repo.digest_status === 'ready' && repo.digest && String(repo.digest.title || '').trim()
    ? repo.digest : null;
  const summary = String((digest ? digest.summary : repo.description) || '').trim();
  const category = githubRepoCategory(repo);
  const created = githubCreatedText(repo.created_at);
  const skillCount = Number.isInteger(repo.skill_count) ? `<span>含 ${number(repo.skill_count)} 个技能</span>` : '';
  const title = digest ? String(digest.title).trim() : repository;
  const heading = digest
    ? `<button class="store-card-title github-card-title" type="button" data-github-open="${escape(repository)}"
        title="${escape(title)}" aria-label="${escape(`查看「${title}」的详情`)}">${escape(title)}</button>
      <span class="github-card-repo" title="${escape(repository)}">${escape(repository)}</span>`
    : `<button class="store-card-title github-card-title" type="button" data-github-open="${escape(repository)}"
        title="${escape(repository)}" aria-label="${escape(`查看 ${repository} 的详情`)}"><span class="github-owner">${escape(owner)}/</span>${escape(name)}</button>`;
  return `<div class="store-card github-card" data-github-card="${escape(repository)}">
    <div class="store-card-top">
      <div class="github-card-heading">${heading}</div>
      ${githubStatusTag(repo)}
    </div>
    <span class="store-card-sum github-card-sum${summary ? '' : ' is-empty'}">${escape(summary || '仓库没有写说明')}</span>
    <span class="store-card-foot">
      ${category ? `<span class="github-card-cat">${escape(category)}</span>` : ''}
      <span>${number(repo.stars)} 星</span>
      ${created ? `<span>${created}</span>` : ''}
      ${skillCount}
    </span>
    <div class="github-card-actions">
      ${githubInstallHtml(repo)}
      <a class="link-btn" href="${escape(repo.url)}" target="_blank" rel="noopener noreferrer"
        aria-label="${escape(`在新窗口打开 ${repo.repository} 的 GitHub 页面`)}">打开 GitHub</a>
    </div>
  </div>`;
}

/* 默认和别的排一样显示四张；展开后全部铺开，最多 20 张。没有这一排数据时返回空字符串。 */
function storeGithubShelfHtml() {
  const repos = githubRepos();
  if (!repos.length) return '';
  const expanded = state.storeGithubExpanded;
  const shown = repos.slice(0, expanded ? 20 : SHELF_SIZE);
  const more = repos.length > SHELF_SIZE
    ? `<button class="link-btn" type="button" data-github-more aria-expanded="${expanded}" aria-controls="shelf-github-cards">${
      expanded ? '收起' : `展开全部 ${number(repos.length)} 个`}</button>`
    : '';
  return `<section class="shelf shelf-github" aria-labelledby="shelf-github">
    <div class="shelf-head">
      <h2 id="shelf-github">GitHub 最近热门</h2>
      ${more}
    </div>
    <p class="shelf-note">最近 30 天新建、星数最多的 GitHub 技能仓库，团队里还没人上架。</p>
    <div id="shelf-github-cards" class="shelf-cards github-cards${expanded ? ' is-expanded' : ''}">${shown.map(githubCardHtml).join('')}</div>
  </section>`;
}

/* ---------- 中文介绍：轮询只读轻量状态，不重读目录 ---------- */

const GITHUB_DIGEST_POLL_MS = 3000;
let githubDigestTimer = null;
let githubDigestSequence = 0;
let githubDetail = null;        // 详情面板正在看的仓库：{repository, data, error, loading}
let githubDetailSequence = 0;

const githubHasPending = () => Boolean(state.store?.github?.digest_running) || githubRepos().some(repo => repo.digest_status === 'pending');

/* 只把轻量状态合并进目录里的对应条目；返回这一项是否真的变了。 */
function githubApplyEntry(repository, entry) {
  const repo = githubRepo(repository);
  if (!repo || !entry || typeof entry !== 'object') return false;
  const before = JSON.stringify([repo.digest_status, repo.digest, repo.digest_error]);
  repo.error_id = entry.error_id || '';
  if (entry.digest_status) repo.digest_status = entry.digest_status;
  if (entry.digest) repo.digest = entry.digest;
  else delete repo.digest;
  if (entry.digest_error) repo.digest_error = entry.digest_error;
  else delete repo.digest_error;
  return before !== JSON.stringify([repo.digest_status, repo.digest, repo.digest_error]);
}

/* 精选总览里的 GitHub 热门紧凑行：点击整行或标题看详情，安装直接排队。 */
function githubCompactRowHtml(repo) {
  const repository = String(repo.repository || '');
  const digest = repo.digest_status === 'ready' && repo.digest && String(repo.digest.title || '').trim()
    ? repo.digest : null;
  const title = digest ? String(digest.title).trim() : repository;
  const category = githubRepoCategory(repo);
  const created = githubCreatedText(repo.created_at);
  const skillCount = Number.isInteger(repo.skill_count) ? `<span>含 ${number(repo.skill_count)} 个技能</span>` : '';
  return `<div class="store-gh-row" data-github-card="${escape(repository)}">
    <div class="store-gh-main">
      <button class="github-card-title" type="button" data-github-open="${escape(repository)}" title="${escape(title)}" aria-label="${escape(`查看「${title}」的详情`)}">${escape(title)}</button>
      <span class="github-card-repo" title="${escape(repository)}">${escape(repository)}</span>
    </div>
    <div class="store-gh-meta">
      ${category ? `<span class="github-card-cat">${escape(category)}</span>` : ''}
      <span>${number(repo.stars)} 星</span>
      ${created ? `<span>${created}</span>` : ''}
      ${skillCount}
    </div>
    <div class="store-gh-actions">
      ${githubStatusTag(repo)}
      ${githubInstallHtml(repo)}
      <a class="link-btn" href="${escape(repo.url)}" target="_blank" rel="noopener noreferrer" aria-label="${escape(`在新窗口打开 ${repo.repository} 的 GitHub 页面`)}">打开 GitHub</a>
    </div>
  </div>`;
}

/* 轮询结果只换变了的卡片或紧凑行；内部按钮正在被键盘操作时，焦点留在原来的位置。 */
function updateGithubCard(repository) {
  if (state.page !== 'team' || state.storeMine || storeQuery()) return;
  const card = $('store-shelves').querySelector(`[data-github-card="${CSS.escape(repository)}"]`);
  const repo = githubRepo(repository);
  if (!card || !repo) return;
  const active = document.activeElement;
  const focusKey = card.contains(active)
    ? active.dataset.githubOpen ? 'open' : active.dataset.githubInstall ? 'install' : active.closest('a[href]') ? 'link' : ''
    : '';
  const compact = card.classList.contains('store-gh-row');
  const template = document.createElement('template');
  template.innerHTML = compact ? githubCompactRowHtml(repo) : githubCardHtml(repo);
  const next = template.content.firstElementChild;
  card.replaceWith(next);
  if (focusKey === 'open') next.querySelector('[data-github-open]')?.focus({preventScroll: true});
  else if (focusKey === 'install') next.querySelector('[data-github-install]')?.focus({preventScroll: true});
  else if (focusKey === 'link') next.querySelector('a[href]')?.focus({preventScroll: true});
}

function rerenderGithubView() {
  if (state.page !== 'team' || state.storeMine || state.storeView !== 'github' || storeQuery()) return;
  const box = $('store-shelves');
  const active = document.activeElement;
  const hadFocus = box.contains(active);
  let focusTarget = '';
  if (hadFocus) {
    if (active.dataset?.githubCategory !== undefined) {
      focusTarget = `[data-github-category="${CSS.escape(active.dataset.githubCategory)}"]`;
    } else if (active.dataset?.githubFilter) {
      focusTarget = `[data-github-filter="${CSS.escape(active.dataset.githubFilter)}"]`;
    } else if (active.hasAttribute?.('data-github-more')) {
      focusTarget = '[data-github-more]';
    } else if (active.hasAttribute?.('data-github-reset-filters')) {
      focusTarget = '[data-github-reset-filters]';
    } else {
      const card = active.closest?.('[data-github-card]');
      if (card) {
        const repoSel = `[data-github-card="${CSS.escape(card.dataset.githubCard)}"]`;
        const part = active.dataset?.githubOpen ? '[data-github-open]'
          : active.dataset?.githubInstall ? '[data-github-install]'
          : active.closest?.('a[href]') ? 'a[href]' : '';
        if (part) focusTarget = `${repoSel} ${part}`;
      }
    }
  }
  box.innerHTML = storeGithubViewHtml();
  if (hadFocus) {
    const target = (focusTarget && box.querySelector(focusTarget))
      || (state.storeGithubCategory && box.querySelector(`[data-github-category="${CSS.escape(state.storeGithubCategory)}"]`))
      || box.querySelector('[data-github-category=""]')
      || box.querySelector('#shelf-github');
    target?.focus({preventScroll: true});
  }
}

function applyGithubDigests(result) {
  if (state.store?.github && typeof result?.running === 'boolean') {
    state.store.github.digest_running = result.running;
  }
  const entries = result?.repos && typeof result.repos === 'object' ? result.repos : {};
  const changed = [];
  let categoryChanged = false;
  for (const [repository, entry] of Object.entries(entries)) {
    const prev = githubRepo(repository);
    const prevCategory = prev?.digest_status === 'ready' ? String(prev?.digest?.category || '') : '';
    if (githubApplyEntry(repository, entry)) {
      changed.push(repository);
      const next = githubRepo(repository);
      const nextCategory = next?.digest_status === 'ready' ? String(next?.digest?.category || '') : '';
      if (prevCategory !== nextCategory) categoryChanged = true;
    }
  }
  if (categoryChanged && state.page === 'team' && !state.storeMine && state.storeView === 'github' && !storeQuery()) {
    rerenderGithubView();
  } else {
    for (const repository of changed) updateGithubCard(repository);
  }
  if (githubDetail && changed.includes(githubDetail.repository)) loadGithubDetail(githubDetail.repository);
}

function scheduleGithubDigestPoll() {
  if (githubDigestTimer || state.page !== 'team' || !githubHasPending()) return;
  githubDigestTimer = setTimeout(readGithubDigests, GITHUB_DIGEST_POLL_MS);
}

function stopGithubDigestPolling() {
  clearTimeout(githubDigestTimer);
  githubDigestTimer = null;
  githubDigestSequence += 1;   // 已经在路上的轮询结果也作废
}

async function readGithubDigests() {
  githubDigestTimer = null;
  if (state.page !== 'team' || !githubHasPending()) return;
  const sequence = ++githubDigestSequence;
  try {
    const result = await api('/api/team/github/digests');
    if (sequence !== githubDigestSequence || state.page !== 'team') return;
    applyGithubDigests(result);
  } catch {
    // 读不到轻量状态不打断页面；还有等待中的卡片就过 3 秒再试。
  }
  if (state.page === 'team' && githubHasPending()) scheduleGithubDigestPoll();
}

/* ---------- 详情：中文介绍、原文说明和失败重试 ---------- */

function githubListHtml(items) {
  const clean = (Array.isArray(items) ? items : []).map(item => String(item || '').trim()).filter(Boolean);
  return clean.length ? `<ul class="github-list">${clean.map(item => `<li>${escape(item)}</li>`).join('')}</ul>` : '';
}

/* 原文技能名单为准；有对应的中文整理就写中文名和用途，没有就写原名和原始说明。 */
function githubSkillsHtml(skills, digestSkills) {
  const translated = new Map((Array.isArray(digestSkills) ? digestSkills : [])
    .map(item => [String(item?.name || ''), item]));
  const rows = (Array.isArray(skills) ? skills : []).map(skill => {
    const name = String(skill?.name || '').trim();
    const match = translated.get(name);
    const title = String(match?.title || '').trim() || name;
    const purpose = String(match?.purpose || '').trim() || String(skill?.description || '').trim();
    if (!title && !purpose) return '';
    // 有中文名时带上原名：安装时列出的是原名，两边要对得上。
    const original = name && title !== name ? `<span class="github-skill-id">${escape(name)}</span>` : '';
    return `<li class="github-skill">
      <p class="github-skill-name">${escape(title || '未命名技能')}${original}</p>
      ${purpose ? `<p class="github-skill-purpose">${escape(purpose)}</p>` : ''}
    </li>`;
  }).filter(Boolean);
  return rows.length
    ? `<ul class="github-skill-list">${rows.join('')}</ul>`
    : '<p class="row-note">没有读到仓库里的技能。</p>';
}

function githubDigestStatusHtml(repo) {
  if (repo.digest_status === 'pending') {
    return '<p class="row-note github-digest-note" role="status">正在用 AI 整理中文介绍…</p>';
  }
  if (repo.digest_status === 'failed') {
    const retry = teamReadOnly() ? '' : `<button class="btn btn-small" type="button"
      data-github-digest-retry="${escape(repo.repository)}">重试</button>`;
    return `<div class="store-get store-get-warn github-digest-note" role="alert">
      ${icon('warning')}<span>${escape(repo.digest_error || '这次没能整理中文介绍，请稍后重试。')}</span>
      ${feedbackButton(repo.error_id)}
      ${retry ? `<span class="store-get-actions">${retry}</span>` : ''}
    </div>`;
  }
  // 只读预览和旧分享站没有文件位置的 off 都不提示，只有“没填 AI 服务”才给设置入口。
  if (repo.digest_status === 'off' && !teamReadOnly() && state.table && !(state.table.llm_key ?? state.table.llm_configured)) {
    return `<p class="row-note github-digest-note">在设置里填好 AI 服务，就能看到中文介绍。
      <button class="link-btn" type="button" data-goto="settings/ai">前往设置</button></p>`;
  }
  return '';
}

function githubDetailHtml(data) {
  const repo = data && typeof data === 'object' ? data : {};
  const digest = repo.digest && typeof repo.digest === 'object' ? repo.digest : null;
  const materials = repo.materials && typeof repo.materials === 'object' ? repo.materials : {};
  const facts = [];
  const category = digest && GITHUB_CATEGORIES.includes(String(digest.category || '').trim())
    ? String(digest.category).trim() : '';
  if (category) facts.push(category);
  if (repo.stars !== undefined && repo.stars !== null && Number.isFinite(Number(repo.stars))) {
    facts.push(`${number(repo.stars)} 星`);
  }
  const created = githubCreatedText(repo.created_at);
  if (created) facts.push(created);
  if (Number.isInteger(repo.skill_count)) facts.push(`含 ${number(repo.skill_count)} 个技能`);
  const status = githubStatusTag(repo);
  const readme = String(materials.readme || '').trim();
  const url = String(repo.url || '');
  const translatedSkills = digest?.skills;
  const uses = githubListHtml(digest?.uses);
  const notes = githubListHtml(digest?.notes);
  // 没有中文名时面板标题已经是仓库名，这里不再重复。
  return `
    ${digest?.title ? `<p class="detail-id">${escape(repo.repository)}</p>` : ''}
    ${status || facts.length ? `<div class="github-detail-meta">${status}${facts.map(text => `<span>${escape(text)}</span>`).join('')}</div>` : ''}
    ${digest ? `<p class="detail-summary">${escape(digest.summary || '')}</p>
      ${uses ? `<h3 class="sub-title">能做什么</h3>${uses}` : ''}
      <h3 class="sub-title">仓库里的技能</h3>
      ${githubSkillsHtml(materials.skills, translatedSkills)}
      ${notes ? `<h3 class="sub-title">用之前要知道</h3>${notes}` : ''}
      <p class="github-ai-note">AI 整理，仅供参考。</p>`
    : `${githubDigestStatusHtml(repo)}
      <h3 class="sub-title">仓库里的技能</h3>
      ${githubSkillsHtml(materials.skills, [])}`}
    ${readme ? `<details class="fold fold-inner github-readme"><summary>原文说明</summary><pre class="github-readme-text">${escape(readme)}</pre></details>` : ''}
    <div class="github-detail-actions">
      ${githubInstallHtml(repo)}
      ${url ? `<a class="link-btn" href="${escape(url)}" target="_blank" rel="noopener noreferrer"
        aria-label="${escape(`在新窗口打开 ${repo.repository} 的 GitHub 页面`)}">打开 GitHub</a>` : ''}
    </div>`;
}

function renderGithubDetail() {
  const detail = githubDetail;
  if (!detail) return;
  const repo = detail.data || githubRepo(detail.repository) || {repository: detail.repository};
  const title = detail.data?.digest?.title || repo.repository || detail.repository;
  $('detail-title').textContent = title;
  const body = $('detail-body');
  const scroll = body.scrollTop;
  if (detail.loading && !detail.data) {
    body.innerHTML = '<p class="github-detail-loading" role="status">正在读取仓库详情…</p>';
  } else if (detail.error && !detail.data) {
    body.innerHTML = `<div class="store-get store-get-warn">
      <p class="store-get-line">${icon('warning')}<span>${escape(detail.error)}</span>${feedbackButton(detail.error_id)}</p>
      <p class="row-note">没能读到这个仓库的详情，请重试。</p>
      <div class="store-get-actions"><button class="btn btn-small" type="button"
        data-github-detail-retry="${escape(detail.repository)}">重试</button></div>
    </div>`;
  } else {
    const notice = detail.error
      ? `<p class="row-note is-error">没读到最新内容：${escape(detail.error)}${feedbackButton(detail.error_id)}
        <button class="link-btn" type="button" data-github-detail-retry="${escape(detail.repository)}">重试</button></p>`
      : '';
    // 详情是打开时读的：本机状态以刚刷新的目录为准，装好后按钮和标签跟着变。
    body.innerHTML = notice + githubDetailHtml({...detail.data, local: githubRepo(detail.repository)?.local || detail.data.local});
  }
  body.scrollTop = scroll;
}

async function loadGithubDetail(repository) {
  if (!githubDetail || githubDetail.repository !== repository) {
    githubDetail = {repository, data: null, error: '', loading: true};
  }
  const sequence = ++githubDetailSequence;
  githubDetail.loading = true;
  githubDetail.error = '';
  renderGithubDetail();
  try {
    const data = await api(`/api/team/github/detail?repository=${encodeURIComponent(repository)}`);
    if (sequence !== githubDetailSequence || state.storeDetail !== githubDetailKey(repository)) return;
    githubDetail = {repository, data, error: '', loading: false};
  } catch (error) {
    if (sequence !== githubDetailSequence || state.storeDetail !== githubDetailKey(repository)) return;
    githubDetail = {repository, data: githubDetail?.data || null, error: githubErrorText(error), error_id: error.error_id, loading: false};
  }
  renderGithubDetail();
}

function openGithubDetail(repository, opener = null) {
  const key = githubDetailKey(repository);
  if (state.storeDetail !== key || !githubDetail || githubDetail.repository !== repository) {
    githubDetail = {repository, data: null, error: '', loading: true};
  }
  storeOpener = opener;
  storeOpenerArea = opener?.closest('#store-shelves, #store-list')?.id || null;
  state.storeDetail = key;
  renderGithubDetail();
  showDetailPanel(() => state.storeDetail === key);
  loadGithubDetail(repository);
}

async function retryGithubDigest(repository, button) {
  await withBusy(button, '正在重试…', async () => {
    try {
      const result = await api('/api/team/github/retry', {repository});
      if (githubRepo(repository)) {
        githubApplyEntry(repository, result);
        updateGithubCard(repository);
      }
      if (githubDetail?.repository === repository) await loadGithubDetail(repository);
      if (githubHasPending()) scheduleGithubDigestPoll();
    } catch (error) {
      toast({error_id: error.error_id, text: githubErrorText(error), tone: 'error', sticky: true});
    }
  });
}

/* ---------- 团队页分区视图：精选总览、成品、技能包、GitHub 热门 ---------- */

function storePackStripHtml(pack) {
  const titles = storePackTitles(pack);
  const shown = titles.slice(0, 4).map(title => `<span class="store-pack-strip-chip">${escape(title)}</span>`).join('');
  const more = titles.length > 4 ? `<span class="store-pack-strip-chip">+${number(titles.length - 4)} 个</span>` : '';
  const tokens = !pack.mine && pack.tokens > 0 && (pack.local?.installable || 0) > 0
    ? `<span>每个 Agent 约 +${tokenText(pack.tokens)} Token</span>` : '';
  return `<button class="store-pack-strip" type="button" data-store-open="${escape(pack.key)}">
    <span class="store-pack-strip-head">
      <span class="store-pack-strip-title">${icon('stack', 'store-pack-icon')}${escape(pack.title)}</span>
      ${storePackTag(pack)}
    </span>
    ${pack.note ? `<span class="store-pack-strip-sum">“${escape(pack.note)}”</span>` : ''}
    ${titles.length ? `<span class="store-pack-strip-chips">${shown}${more}</span>` : ''}
    <span class="store-pack-strip-foot">
      <span>${escape(pack.member.name)} 整理</span>
      <span>共 ${number((pack.cards || []).length)} 个技能</span>
      ${tokens}
    </span>
  </button>`;
}

function storeBoardRowHtml(card, rank, isLastRow = false) {
  return `<button class="store-board-row${isLastRow ? ' is-last-row' : ''}" type="button" data-store-open="${escape(card.key)}">
    <span class="store-board-num">${number(rank)}</span>
    <span class="store-board-main">
      <span class="store-board-name"><span class="t">${escape(storeTitle(card))}</span>${storeNeedsHtml(card)}</span>
      <span class="store-board-sub">${card.team_made ? `${escape(storeVersionText(card))} · ` : ''}${escape(storeSummary(card) || storeRecommenders(card))}</span>
    </span>
    <span class="store-board-end">
      ${storeStatusTag(card)}
      <span class="store-board-meta">${storeRatingHtml(card.rating)}${storeInstallsHtml(card)}</span>
    </span>
  </button>`;
}

function storeDeliverablesOverviewHtml() {
  const rows = state.store?.deliverables || [];
  if (!rows.length) return '';
  const quick = rows.slice(0, 4);
  const active = quick.find(row => row.key === state.storeSpotDeliverable) || quick[0];
  state.storeSpotDeliverable = active.key;
  const switcher = rows.length > 1 ? `<div class="shelf-head-end">
    <div class="segmented shelf-spot-tabs" role="group" aria-label="切换展示的成品">${quick.map(row => {
      const label = row.title.length > 14 ? row.title.slice(0, 14) + '…' : row.title;
      return `<button class="seg" type="button" data-deliverable-spot="${escape(row.key)}" aria-pressed="${row.key === active.key}" title="${escape(row.title)}">${escape(label)}</button>`;
    }).join('')}</div>
    <button class="link-btn" type="button" data-store-goto-view="deliverables">查看全部 ${number(rows.length)} 份</button>
  </div>` : '';
  return `<section class="shelf" aria-labelledby="shelf-deliverables">
    <div class="shelf-head">
      <div class="shelf-head-group">
        <h2 id="shelf-deliverables" tabindex="-1">成品</h2>
        <p class="shelf-note">先看同事做出来的东西，再看它用了哪些技能</p>
      </div>
      ${switcher}
    </div>
    ${deliverableCardHtml(active)}
  </section>`;
}

function storePacksOverviewHtml() {
  const packs = [...(state.store?.packs || [])].sort((a, b) => storePackTime(b) - storePackTime(a));
  if (!packs.length) return '';
  return `<section class="shelf" aria-labelledby="shelf-packs">
    <div class="shelf-head">
      <h2 id="shelf-packs" tabindex="-1">技能包</h2>
      <button class="link-btn" type="button" data-store-goto-view="packs">查看全部 ${number(packs.length)} 个</button>
    </div>
    <div class="store-pack-strips">${packs.slice(0, SHELF_SIZE).map(storePackStripHtml).join('')}</div>
  </section>`;
}

function storeDuoBoardHtml(cards) {
  const standalone = cards.filter(card => !card.packs?.length);
  const pool = standalone.length ? standalone : cards;
  const installs = pool.filter(card => storeInstalls(card) > 1).sort(STORE_SORTS.installs).slice(0, 5);
  const left = installs.length ? installs : pool.filter(card => storeInstalls(card) > 0).sort(STORE_SORTS.installs).slice(0, 5);
  const hasRated = pool.some(card => card.rating?.count);
  const tab = state.storeBoardTab || (hasRated ? 'rating' : 'latest');
  const right = (tab === 'rating'
    ? pool.filter(card => card.rating?.count).sort(STORE_SORTS.rating)
    : [...pool].sort(STORE_SORTS.latest)).slice(0, 5);
  const rowCount = Math.max(left.length, right.length, 1);
  return `<section class="shelf" aria-labelledby="shelf-featured">
    <div class="shelf-head">
      <h2 id="shelf-featured" tabindex="-1">精选技能</h2>
      <button class="link-btn" type="button" data-store-goto-view="skills">查看全部 ${number(cards.length)} 个技能</button>
    </div>
    <div class="store-duo-board">
      <div class="store-duo-col">
        <div class="store-duo-head"><span>安装最多</span></div>
        ${left.length ? left.map((card, index) => storeBoardRowHtml(card, index + 1, index + 1 === rowCount)).join('') : '<p class="store-board-empty">暂时还没有多人安装记录</p>'}
      </div>
      <div class="store-duo-col">
        <div class="store-duo-head">
          <span>${tab === 'rating' ? '最受好评' : '最新上架'}</span>
          <div class="segmented" role="group" aria-label="切换右侧榜单">
            <button class="seg" type="button" data-board-tab="rating" aria-pressed="${tab === 'rating'}">最受好评</button>
            <button class="seg" type="button" data-board-tab="latest" aria-pressed="${tab === 'latest'}">最新上架</button>
          </div>
        </div>
        ${right.length ? right.map((card, index) => storeBoardRowHtml(card, index + 1, index + 1 === rowCount)).join('') : '<p class="store-board-empty">暂时还没有同事评价</p>'}
      </div>
    </div>
  </section>`;
}

function storeGithubOverviewHtml() {
  const repos = githubRepos();
  if (!repos.length) return '';
  return `<section class="shelf shelf-github" aria-labelledby="shelf-github">
    <div class="shelf-head">
      <h2 id="shelf-github" tabindex="-1">GitHub 最近热门</h2>
      <button class="link-btn" type="button" data-store-goto-view="github" data-github-expand-all="1">展开全部 ${number(repos.length)} 个</button>
    </div>
    <p class="shelf-note">最近 30 天新建、星数最多的 GitHub 技能仓库，团队里还没人上架。</p>
    <div id="shelf-github-cards" class="store-gh-feed">${repos.slice(0, 3).map(githubCompactRowHtml).join('')}</div>
  </section>`;
}

function storePacksViewHtml() {
  const packs = [...(state.store?.packs || [])].sort((a, b) => storePackTime(b) - storePackTime(a));
  if (!packs.length) return '';
  return `<section class="shelf" aria-labelledby="shelf-packs">
    <div class="shelf-head">
      <h2 id="shelf-packs" tabindex="-1">技能包</h2>
      <span class="store-count">${number(packs.length)} 个</span>
    </div>
    <p class="shelf-note">按场景成套整理好的技能，点开可查看包含的技能并一键安装。</p>
    <div class="store-pack-strips">${packs.map(storePackStripHtml).join('')}</div>
  </section>`;
}

function storeGithubViewHtml() {
  const repos = githubRepos();
  if (!repos.length) return '';
  const hasCategories = repos.some(repo => Boolean(githubRepoCategory(repo)));
  const rawCategory = state.storeGithubCategory || '';
  const activeCategory = hasCategories && (GITHUB_CATEGORIES.includes(rawCategory) || rawCategory === '-')
    ? rawCategory : '';
  const matchesCategory = repo => !activeCategory
    || (activeCategory === '-' ? !githubRepoCategory(repo) : githubRepoCategory(repo) === activeCategory);
  const byCategory = activeCategory ? repos.filter(matchesCategory) : repos;
  const counts = {
    all: byCategory.length,
    installable: byCategory.filter(repo => repo.local?.status === 'installable').length,
    installed: byCategory.filter(repo => repo.local?.status === 'installed').length,
  };
  const filter = counts[state.storeGithubFilter] !== undefined ? state.storeGithubFilter : 'all';
  const byStatus = filter === 'all' ? repos : repos.filter(repo => repo.local?.status === filter);
  const shown = activeCategory ? byStatus.filter(matchesCategory) : byStatus;
  const filters = [['all', '全部'], ['installable', '可安装'], ['installed', '已安装']].map(([id, label]) =>
    `<button class="seg" type="button" data-github-filter="${id}" aria-pressed="${filter === id}">${label} ${number(counts[id])}</button>`).join('');
  let categoryBar = '';
  if (hasCategories) {
    const catCounts = new Map();
    let uncategorized = 0;
    for (const repo of byStatus) {
      const cat = githubRepoCategory(repo);
      if (cat) catCounts.set(cat, (catCounts.get(cat) || 0) + 1);
      else uncategorized += 1;
    }
    const pills = [['', byStatus.length]];
    for (const cat of GITHUB_CATEGORIES) {
      const count = catCounts.get(cat) || 0;
      if (count > 0 || activeCategory === cat) pills.push([cat, count]);
    }
    if (uncategorized > 0 || activeCategory === '-') pills.push(['-', uncategorized]);
    categoryBar = `<div class="store-groups github-categories" role="group" aria-label="按用途分类筛选">${pills.map(([cat, count]) =>
      `<button class="store-group" type="button" data-github-category="${escape(cat)}" aria-pressed="${activeCategory === cat}">${
        escape(cat === '' ? '全部' : cat === '-' ? '未分类' : cat)}<span class="n">${number(count)}</span></button>`).join('')}</div>`;
  }
  const canExpand = shown.length > GITHUB_CURATED_SIZE;
  const expanded = Boolean(state.storeGithubExpanded);
  const visible = canExpand && !expanded ? shown.slice(0, GITHUB_CURATED_SIZE) : shown;
  const curatedFoot = canExpand
    ? `<div class="github-curated-foot">
        <span class="muted">${expanded ? `已展开全部 ${number(shown.length)} 个` : `当前展示精选前 ${number(visible.length)} 个，共 ${number(shown.length)} 个`}</span>
        <button class="btn btn-small" type="button" data-github-more aria-expanded="${expanded}" aria-controls="shelf-github-cards">${
          expanded ? `收起至精选 ${number(GITHUB_CURATED_SIZE)} 个` : `展开全部 ${number(shown.length)} 个`}</button>
      </div>`
    : '';
  const emptyText = activeCategory
    ? `「${activeCategory === '-' ? '未分类' : activeCategory}」下暂无${filter === 'installed' ? '已安装的' : filter === 'installable' ? '可安装的' : ''} GitHub 仓库`
    : (filter === 'installed' ? '还没有已安装的 GitHub 仓库' : '没有可安装的 GitHub 仓库');
  const emptyAction = activeCategory
    ? '<button class="link-btn" type="button" data-github-reset-filters>查看全部</button>'
    : '';
  return `<section class="shelf shelf-github" aria-labelledby="shelf-github">
    <div class="shelf-head">
      <h2 id="shelf-github" tabindex="-1">GitHub 最近热门</h2>
      <div class="shelf-head-end">
        <div class="segmented" role="group" aria-label="按本机状态筛选">${filters}</div>
      </div>
    </div>
    <p class="shelf-note">最近 30 天新建、星数最多的 GitHub 技能仓库，团队里还没人上架。</p>
    ${categoryBar}
    <div id="shelf-github-cards" class="store-gh-grid">${visible.length
      ? visible.map(githubCardHtml).join('')
      : `<div class="empty">${emptyInner('search', emptyText, emptyAction)}</div>`}</div>
    ${curatedFoot}
  </section>`;
}

function storeDeliverableMatches(query) {
  const words = query.trim().toLowerCase();
  if (!words) return [];
  return (state.store?.deliverables || []).filter(row => [
    row.title, row.summary, row.member?.name, ...(row.skills || []).map(skill => skill.name),
  ].some(value => String(value || '').toLowerCase().includes(words)));
}

function storeDeliverablesSearchHtml(rows) {
  if (!rows.length) return '';
  return `<section class="shelf" aria-labelledby="shelf-deliverables-search">
    <div class="shelf-head">
      <h2 id="shelf-deliverables-search">匹配的成品</h2>
      <span class="store-count">${number(rows.length)} 份</span>
    </div>
    <div class="deliverable-list">${rows.map(deliverableCardHtml).join('')}</div>
  </section>`;
}

/* ---------- 分享文档：列表、分类筛选、安全阅读与上传 ---------- */
const storeDocs = () => state.store?.docs || [];
const storeDocByKey = key => storeDocs().find(row => row.key === key) || null;

const DOC_UNCATEGORIZED = '__doc_uncat__';

function storeDocMatchesCategory(row, selected) {
  if (!selected) return true;
  const cat = String(row.category || '').trim();
  return selected === DOC_UNCATEGORIZED ? !cat : cat === selected;
}

function storeDocMatches(query) {
  const words = query.trim().toLowerCase();
  if (!words) return [];
  const selected = state.storeView === 'docs' ? (state.storeDocCategory || '') : '';
  return storeDocs().filter(row => storeDocMatchesCategory(row, selected) && [
    row.title, row.category, row.summary, row.member?.name,
  ].some(value => String(value || '').toLowerCase().includes(words)));
}

function storeDocCardHtml(row) {
  const meta = [
    `${row.member?.name || '成员'} 发布`,
    friendlyDate(row.updated_at || row.created_at),
    row.file_count ? `含 ${number(row.file_count)} 个附件` : '',
  ].filter(Boolean);
  return `<button class="doc-card" type="button" data-doc-open="${escape(row.key)}">
    <div class="doc-card-top">
      <h3 class="doc-card-title">${escape(row.title)}</h3>
      ${row.category ? `<span class="tag tag-quiet">${escape(row.category)}</span>` : ''}
    </div>
    ${row.summary ? `<p class="doc-card-summary">${escape(row.summary)}</p>` : ''}
    <div class="doc-card-meta">${meta.map(part => `<span>${escape(part)}</span>`).join('<span class="doc-dot" aria-hidden="true">·</span>')}</div>
  </button>`;
}

function storeDocsOverviewHtml() {
  const rows = storeDocs();
  if (!rows.length) return '';
  return `<section class="shelf" aria-labelledby="shelf-docs">
    <div class="shelf-head">
      <div class="shelf-head-group">
        <h2 id="shelf-docs" tabindex="-1">分享文档</h2>
        <p class="shelf-note">历次分享纪要、工具指南与团队沉淀资料</p>
      </div>
      <button class="link-btn" type="button" data-store-goto-view="docs">查看全部 ${number(rows.length)} 篇</button>
    </div>
    <div class="doc-grid">${rows.slice(0, 4).map(storeDocCardHtml).join('')}</div>
  </section>`;
}

function storeDocsSearchHtml(rows) {
  const activeCat = state.storeView === 'docs' ? (state.storeDocCategory || '') : '';
  if (!rows.length && !activeCat) return '';
  const catLabel = activeCat === DOC_UNCATEGORIZED ? '未分类' : activeCat;
  const resetHint = activeCat
    ? `<button class="link-btn" type="button" data-doc-reset-category>清除「${escape(catLabel)}」筛选</button>` : '';
  return `<section class="shelf" aria-labelledby="shelf-docs-search">
    <div class="shelf-head">
      <h2 id="shelf-docs-search" tabindex="-1">${activeCat ? `匹配的分享文档（${escape(catLabel)}）` : '匹配的分享文档'}</h2>
      <div class="shelf-head-group">${resetHint}<span class="store-count">${number(rows.length)} 篇</span></div>
    </div>
    ${rows.length
      ? `<div class="doc-grid">${rows.map(storeDocCardHtml).join('')}</div>`
      : `<div class="empty">${emptyInner('search', `「${catLabel}」分类下没有匹配的分享文档`, resetHint)}</div>`}
  </section>`;
}

function storeDocsViewHtml() {
  const rows = storeDocs();
  if (!rows.length) return '';
  const counts = new Map();
  let uncategorized = 0;
  for (const row of rows) {
    const cat = String(row.category || '').trim();
    if (cat) counts.set(cat, (counts.get(cat) || 0) + 1);
    else uncategorized += 1;
  }
  const cmp = typeof compareZh === 'function' ? compareZh : (a, b) => a.localeCompare(b, 'zh-CN');
  const categories = [...counts.entries()].sort((a, b) => b[1] - a[1] || cmp(a[0], b[0]));
  const active = state.storeDocCategory || '';
  const hasActive = !active || (active === DOC_UNCATEGORIZED ? uncategorized > 0 : counts.has(active));
  const selected = hasActive ? active : '';
  if (selected !== state.storeDocCategory) state.storeDocCategory = selected;
  const pills = [['all', '', rows.length], ...categories.map(([cat, count]) => ['value', cat, count])];
  if (uncategorized > 0 && categories.length > 0) pills.push(['none', '', uncategorized]);
  const filterBar = pills.length > 2 ? `<div class="store-groups" role="group" aria-label="按文档分类筛选">${pills.map(([mode, cat, count]) => {
    const pressed = mode === 'all' ? !selected : mode === 'none' ? selected === DOC_UNCATEGORIZED : selected === cat;
    const label = mode === 'all' ? '全部' : mode === 'none' ? '未分类' : cat;
    return `<button class="store-group" type="button" data-doc-cat-mode="${mode}" data-doc-category="${escape(cat)}" aria-pressed="${pressed}">${
      escape(label)}<span class="n">${number(count)}</span></button>`;
  }).join('')}</div>` : '';
  const shown = rows.filter(row => storeDocMatchesCategory(row, selected));
  return `<section class="shelf" aria-labelledby="shelf-docs">
    <div class="shelf-head">
      <div class="shelf-head-group">
        <h2 id="shelf-docs" tabindex="-1">分享文档</h2>
        <p class="shelf-note">团队历次分享纪要与参考资料，点击即可在线阅读</p>
      </div>
      <span class="store-count">${number(shown.length)} 篇</span>
    </div>
    ${filterBar}
    <div class="doc-grid">${shown.length
      ? shown.map(storeDocCardHtml).join('')
      : `<div class="empty">${emptyInner('search', '该分类下暂无分享文档', '<button class="link-btn" type="button" data-doc-reset-category>查看全部</button>')}</div>`}</div>
  </section>`;
}

const STORE_HEALTH_DAYS = [
  [7, '近 7 天'],
  [30, '近 30 天'],
];
const STORE_HEALTH_SORTS = [
  ['attention', '需关注'],
  ['rework', '返工率'],
  ['errors', '报错率'],
  ['drift', '本地改过的人数'],
  ['usage', '调用量'],
];
const STORE_HEALTH_BREAKDOWN = [
  ['abort', '中断'],
  ['correction', '纠偏'],
  ['thrash', '报错拉锯'],
  ['patch', '当场修补'],
];
const STORE_HEALTH_PRIVACY = '仅汇总已上架团队技能的调用次数、返工与报错次数及本地改动规模，不上传任何对话内容、文件路径或个人未上架技能。';
let storeHealthSequence = 0;

function resetStoreHealth() {
  storeHealthSequence += 1;
  state.storeHealth = null;
  state.storeHealthLoadedDays = null;
  state.storeHealthLoadedSort = null;
  state.storeHealthLoading = false;
  state.storeHealthError = '';
  state.storeHealthErrorId = '';
}

function storeHealthAttentionCount(report = state.storeHealth) {
  if (!report) return 0;
  if (Array.isArray(report.items)) {
    return report.items.filter(item =>
      (item.rework_invocations || 0) > 0 || (item.error_invocations || 0) > 0 || (item.drifted_members || 0) > 0
    ).length;
  }
  return Math.max(report.summary?.rework_cards || 0, report.summary?.drifted_cards || 0);
}

function formatHealthRate(rate, invocations) {
  if (!invocations) return '—';
  const pct = (Number(rate) || 0) * 100;
  return `${pct >= 100 || pct === 0 ? Math.round(pct) : pct.toFixed(1)}%`;
}

function storeHealthDeltaHtml(item) {
  const delta = Number(item.invocation_delta) || 0;
  if (delta > 0) return `<span class="health-delta is-up">较上期 +${number(delta)}</span>`;
  if (delta < 0) return `<span class="health-delta is-down">较上期 -${number(Math.abs(delta))}</span>`;
  if ((item.invocations || 0) > 0 || (item.prev_invocations || 0) > 0) {
    return '<span class="health-delta">较上期持平</span>';
  }
  return '';
}

function storeHealthBreakdownText(breakdown) {
  if (!breakdown || typeof breakdown !== 'object') return '';
  return STORE_HEALTH_BREAKDOWN
    .filter(([key]) => (breakdown[key] || 0) > 0)
    .map(([key, label]) => `${label} ${number(breakdown[key])}`)
    .join(' · ');
}

function storeHealthDriftHtml(item) {
  const members = Number(item.drifted_members) || 0;
  if (!members) return '<span class="muted">0</span>';
  const summary = item.drift_summary || {};
  const parts = [];
  if (summary.skill_md_members > 0) parts.push('说明');
  if (summary.scripts_members > 0) parts.push('脚本');
  const scope = parts.length ? `改了${parts.join('与')}` : '本地已改版';
  const pending = Number(item.pending_suggestions_count) || 0;
  const suggestionTip = pending === 0
    ? '<span class="tag tag-warn health-suggest-tip">可邀请提交改进建议</span>'
    : `<span class="tag tag-quiet health-suggest-tip">已有 ${number(pending)} 条待审建议</span>`;
  return `<div class="health-metric">
    <span class="health-drift-main">${icon('edit')}<span>${number(members)} 人</span></span>
    <span class="health-metric-sub">${escape(scope)}</span>
    ${suggestionTip}
  </div>`;
}

function storeHealthRowHtml(item, days) {
  const title = item.title || item.name || '';
  const showRawName = item.name && item.title && item.title !== item.name;
  const invocations = Number(item.invocations) || 0;
  const rework = Number(item.rework_invocations) || 0;
  const errors = Number(item.error_invocations) || 0;
  const scriptErrors = Number(item.script_errors) || 0;
  const breakdown = rework > 0 ? storeHealthBreakdownText(item.rework_breakdown) : '';
  const reworkTone = rework > 0 ? ((item.rework_rate || 0) >= 0.3 ? ' is-danger' : ' is-warn') : '';
  const errorTone = errors > 0 ? ((item.error_rate || 0) >= 0.3 ? ' is-danger' : ' is-warn') : '';
  const errorSub = invocations
    ? `${number(errors)}/${number(invocations)}${scriptErrors > errors ? ` · 共 ${number(scriptErrors)} 次` : ''}`
    : '暂无调用';
  const reworkSub = invocations
    ? `${number(rework)}/${number(invocations)}${breakdown ? ` · ${breakdown}` : ''}`
    : '暂无调用';
  const meta = [
    item.author_name ? `作者 ${escape(item.author_name)}` : '',
    showRawName ? `<span class="mono">${escape(item.name)}</span>` : '',
    item.active_members > 0 ? `${number(item.active_members)} 人用过` : '',
    item.author_unpushed_draft ? '<span class="tag tag-quiet">作者本地有草稿</span>' : '',
  ].filter(Boolean).join('');
  return `<tr data-health-row="${escape(item.card_key)}">
    <td class="health-col-skill">
      <button type="button" class="health-skill-btn" data-health-open="${escape(item.card_key)}">${escape(title)}</button>
      ${meta ? `<div class="health-skill-meta">${meta}</div>` : ''}
    </td>
    <td class="col-num" data-label="近 ${days} 天调用">
      <div class="health-metric">
        <span class="health-metric-main">${number(invocations)}</span>
        ${storeHealthDeltaHtml(item)}
      </div>
    </td>
    <td class="col-num" data-label="返工率">
      <div class="health-metric">
        <span class="health-metric-main${reworkTone}">${formatHealthRate(item.rework_rate, invocations)}</span>
        <span class="health-metric-sub">${escape(reworkSub)}</span>
      </div>
    </td>
    <td class="col-num" data-label="报错率">
      <div class="health-metric">
        <span class="health-metric-main${errorTone}">${formatHealthRate(item.error_rate, invocations)}</span>
        <span class="health-metric-sub">${escape(errorSub)}</span>
      </div>
    </td>
    <td class="col-num" data-label="本地改过">
      ${storeHealthDriftHtml(item)}
    </td>
  </tr>`;
}

function storeHealthViewHtml() {
  const report = state.storeHealth;
  const reqDays = state.storeHealthDays === 30 ? 30 : 7;
  const reqSort = STORE_HEALTH_SORTS.some(([id]) => id === state.storeHealthSort) ? state.storeHealthSort : 'attention';
  const days = report
    ? (state.storeHealthLoadedDays === 30 || (!state.storeHealthLoadedDays && Number(report.window_days) === 30) ? 30 : 7)
    : reqDays;
  const sort = report
    ? (STORE_HEALTH_SORTS.some(([id]) => id === state.storeHealthLoadedSort) ? state.storeHealthLoadedSort : 'attention')
    : reqSort;
  const items = Array.isArray(report?.items) ? report.items : [];
  const summary = report?.summary;
  const attentionCount = storeHealthAttentionCount(report);
  const summaryText = summary
    ? `跟踪 ${number(summary.tracked_cards || items.length)} 个技能 · 近 ${days} 天共 ${number(summary.total_invocations || 0)} 次调用${
      attentionCount > 0 ? ` · ${number(attentionCount)} 个需关注` : ''}`
    : '';
  const readOnly = typeof teamReadOnly === 'function' ? teamReadOnly() : false;
  const syncLabel = readOnly ? '刷新汇总' : '同步并刷新';
  const syncTitle = readOnly ? '只读预览下仅重新读取团队汇总，不上报本机统计' : '同步本机最新统计并刷新排行';
  const daysButtons = STORE_HEALTH_DAYS.map(([value, label]) =>
    `<button class="seg" type="button" data-health-days="${value}" aria-pressed="${days === value}">${label}</button>`).join('');
  const sortButtons = STORE_HEALTH_SORTS.map(([value, label]) =>
    `<button class="seg" type="button" data-health-sort="${value}" aria-pressed="${sort === value}">${label}</button>`).join('');
  const warningHtml = report?.message
    ? `<div class="health-notice" role="status">${icon('warning')}<span>${escape(report.message)}</span></div>`
    : '';
  const errorBannerHtml = state.storeHealthError
    ? `<div class="banner banner-danger banner-row" role="alert">
      <span>${escape(state.storeHealthError)}</span>
      <span class="banner-actions"><button class="btn btn-small" type="button" data-health-retry>重试</button></span>
    </div>`
    : '';
  let body = '';
  if (state.storeHealthLoading && !report) {
    body = `<div class="empty"><span class="is-loading" role="status">正在读取团队技能健康排行…</span></div>`;
  } else if (state.storeHealthError && !report) {
    body = errorBannerHtml;
  } else if (!items.length) {
    body = `${errorBannerHtml}<div class="empty">${emptyInner('team', `近 ${days} 天还没有可统计的团队技能`)}</div>`;
  } else {
    body = `${errorBannerHtml}<div class="table-wrap health-table-wrap">
      <table class="grid health-table">
        <thead>
          <tr>
            <th>技能</th>
            <th class="col-num">近 ${days} 天调用</th>
            <th class="col-num">返工率</th>
            <th class="col-num">报错率</th>
            <th class="col-num">本地改过</th>
          </tr>
        </thead>
        <tbody>${items.map(item => storeHealthRowHtml(item, days)).join('')}</tbody>
      </table>
    </div>`;
  }
  return `<section class="shelf health-view" aria-labelledby="shelf-health">
    <div class="health-head">
      <div class="health-head-main">
        <h2 id="shelf-health" tabindex="-1">健康排行</h2>
        ${summaryText ? `<span class="health-summary">${summaryText}</span>` : ''}
      </div>
      <button class="btn btn-small" type="button" data-health-sync title="${escape(syncTitle)}"${state.storeHealthLoading ? ' disabled' : ''}>${icon('refresh', 'btn-icon')}<span>${syncLabel}</span></button>
    </div>
    <p class="note-line health-privacy">${icon('lock')}<span>${STORE_HEALTH_PRIVACY}</span></p>
    ${warningHtml}
    <div class="health-controls">
      <div class="segmented" role="group" aria-label="统计周期">${daysButtons}</div>
      <div class="segmented" role="group" aria-label="排序方式">${sortButtons}</div>
    </div>
    ${body}
  </section>`;
}

function healthFocusSelector(element) {
  if (!element?.dataset) return '';
  if (element.dataset.healthDays) return `[data-health-days="${CSS.escape(element.dataset.healthDays)}"]`;
  if (element.dataset.healthSort) return `[data-health-sort="${CSS.escape(element.dataset.healthSort)}"]`;
  if ('healthSync' in element.dataset) return '[data-health-sync]';
  if ('healthRetry' in element.dataset) return '[data-health-retry]';
  if (element.dataset.healthOpen) return `[data-health-open="${CSS.escape(element.dataset.healthOpen)}"]`;
  if (element.id === 'shelf-health') return '#shelf-health';
  return '';
}

function renderTeamKeepingHealthFocus(fallbackSelector) {
  const shelves = typeof $ === 'function' ? $('store-shelves') : null;
  const active = typeof document !== 'undefined' ? document.activeElement : null;
  const inShelves = Boolean(shelves && active && shelves.contains(active));
  const targetSelector = inShelves ? (healthFocusSelector(active) || fallbackSelector) : '';
  renderTeam();
  if (targetSelector) {
    const next = shelves.querySelector(targetSelector);
    if (next && !next.disabled) next.focus({preventScroll: true});
  }
}

async function loadStoreHealth({force = false, silent = false, focusSelector = ''} = {}) {
  if (state.store?.skill_health_supported !== true) return;
  const days = state.storeHealthDays === 30 ? 30 : 7;
  const sort = STORE_HEALTH_SORTS.some(([id]) => id === state.storeHealthSort) ? state.storeHealthSort : 'attention';
  const sequence = ++storeHealthSequence;
  if (!silent) {
    state.storeHealthLoading = true;
    state.storeHealthError = '';
    state.storeHealthErrorId = '';
    if (state.page === 'team' && state.storeView === 'health') renderTeamKeepingHealthFocus(focusSelector);
  }
  try {
    const result = force
      ? await api('/api/team/health/sync', {days, sort})
      : await api(`/api/team/health?days=${days}&sort=${sort}`);
    if (sequence !== storeHealthSequence) return;
    if (result?.skill_health_supported === false) {
      if (state.store) state.store.skill_health_supported = false;
      resetStoreHealth();
      if (!silent && result.message) toast({text: result.message});
      if (state.page === 'team') renderTeam();
    } else {
      state.storeHealth = result;
      state.storeHealthLoadedDays = Number(result?.window_days) === 30 ? 30 : days;
      state.storeHealthLoadedSort = sort;
      state.storeHealthError = '';
      state.storeHealthErrorId = '';
      if (force) {
        if (typeof teamReadOnly === 'function' && teamReadOnly()) {
          toast({text: '只读预览下已刷新团队汇总，未上报本机统计。'});
        } else if (!result?.message) {
          toast({text: '已同步并刷新健康排行。'});
        }
      }
    }
  } catch (error) {
    if (sequence !== storeHealthSequence) return;
    if (!silent) {
      state.storeHealthError = error.message || '暂时无法读取技能健康排行。';
      state.storeHealthErrorId = error.error_id || '';
      if (force && state.storeHealth) {
        toast({error_id: error.error_id, text: state.storeHealthError, tone: 'error'});
      }
    }
  } finally {
    if (sequence === storeHealthSequence) {
      state.storeHealthLoading = false;
      if (state.page === 'team') renderTeamKeepingHealthFocus(focusSelector);
    }
  }
}

function primeDeliverableCovers(rows) {
  for (const row of rows || []) {
    if (row?.has_teardown) loadDeliverableCover(row);
  }
}

const teamNarrowMedia = typeof window !== 'undefined' && typeof window.matchMedia === 'function'
  ? window.matchMedia('(max-width: 1023px)') : null;
function syncTeamRailOrientation() {
  const views = $('store-views');
  if (views && teamNarrowMedia) views.setAttribute('aria-orientation', teamNarrowMedia.matches ? 'horizontal' : 'vertical');
}
teamNarrowMedia?.addEventListener?.('change', syncTeamRailOrientation);

function renderTeamRail(cards) {
  syncTeamRailOrientation();
  const deliverables = state.store?.deliverables || [];
  const docs = typeof storeDocs === 'function' ? storeDocs() : (state.store?.docs || []);
  const packs = state.store?.packs || [];
  const repos = githubRepos();
  const visible = {
    overview: true,
    deliverables: deliverables.length > 0 || state.storeView === 'deliverables',
    docs: docs.length > 0,
    packs: packs.length > 0,
    skills: true,
    github: repos.length > 0,
    health: state.store?.skill_health_supported === true,
  };
  if (!visible[state.storeView]) state.storeView = 'overview';
  const counts = {
    deliverables: deliverables.length,
    docs: docs.length,
    packs: packs.length,
    skills: (cards || []).length,
    github: repos.length,
    health: visible.health ? storeHealthAttentionCount() : 0,
  };
  const activeView = !state.storeMine && !storeQuery() ? state.storeView : '';
  for (const button of $('store-views').querySelectorAll('[data-store-view]')) {
    const view = button.dataset.storeView;
    button.hidden = !visible[view];
    const selected = view === activeView;
    button.setAttribute('aria-selected', String(selected));
    button.tabIndex = (activeView ? selected : view === state.storeView) ? 0 : -1;
  }
  $('store-nav-deliverables-n').textContent = counts.deliverables ? number(counts.deliverables) : '';
  if ($('store-nav-docs-n')) $('store-nav-docs-n').textContent = counts.docs ? number(counts.docs) : '';
  $('store-nav-packs-n').textContent = counts.packs ? number(counts.packs) : '';
  $('store-nav-skills-n').textContent = counts.skills ? number(counts.skills) : '';
  $('store-nav-github-n').textContent = counts.github ? number(counts.github) : '';
  if ($('store-nav-health-n')) $('store-nav-health-n').textContent = counts.health ? number(counts.health) : '';
  glideSelection($('store-views'));
  const groups = cards?.length ? storeGroups(cards) : [];
  $('team-rail-groups-wrap').hidden = groups.length < 2;
  if (groups.length >= 2) {
    renderButtons($('team-rail-groups'), groups.map(([name, count]) =>
      `<button class="team-rail-group" type="button" data-rail-group="${escape(name)}" aria-pressed="${
        !state.storeMine && !storeQuery() && state.storeView === 'skills' && state.storeGroup === name}">
        <span class="team-rail-label">${escape(name === '-' ? '未分组' : name)}</span>
        <span class="team-rail-count">${number(count)}</span>
      </button>`).join(''), 'data-rail-group');
  }
}

function renderTeam() {
  if (state.page !== 'team') return;
  const team = state.team;
  $('team-unset').hidden = !team || team.configured;
  $('team-ready').hidden = Boolean(team) && !team.configured;
  if (team && !team.configured) return;
  const problem = (team && team.error) || state.storeError;
  $('store-error').hidden = !problem;
  $('store-error-text').textContent = problem || '';
  if (problem) appendFeedback($('store-error-text'), team?.error_id || state.storeErrorId);
  const cards = state.store?.cards || null;
  const ready = Boolean(team?.member) && !team?.error;
  const readOnly = state.table ? !state.table.write_allowed : !state.writeAllowed;
  $('store-publish').disabled = !ready || !teamCanWrite();
  $('store-publish').title = !state.table ? '整理过技能后才能上架' : readOnly ? '只读预览，不能上架' : '';
  const docPublish = $('store-doc-publish');
  if (docPublish) {
    docPublish.hidden = !state.store?.docs_supported;
    docPublish.disabled = !ready || readOnly;
    docPublish.title = readOnly ? '只读预览，不能上传文档' : '';
  }
  const mineCount = (cards || []).filter(card => card.local?.status === 'mine').length;
  $('store-mine').disabled = !cards;
  $('store-mine').setAttribute('aria-pressed', String(state.storeMine));
  $('store-mine-count').textContent = mineCount ? number(mineCount) : '';
  const incomingSuggestions = state.store?.suggestions_summary?.incoming_total || 0;
  const mineBadge = $('store-mine-suggest-badge');
  if (mineBadge) {
    mineBadge.hidden = incomingSuggestions <= 0;
    mineBadge.textContent = incomingSuggestions > 0 ? `建议 ${number(incomingSuggestions)}` : '';
  }
  renderTeamRail(cards);
  renderStoreUpdateButton();
  renderStoreShelves(cards);
  glideSegments($('store-shelves'));
  swapContent($('store-shelves'), state.storeView);
  renderStoreAll(cards);
  const panel = $('team-tabpanel');
  if (panel) {
    panel.setAttribute('aria-labelledby', state.storeMine
      ? 'store-mine'
      : storeQuery()
        ? (!$('store-all').hidden ? 'store-all-title' : ($('store-shelves').querySelector('h2[id]')?.id || 'store-all-title'))
        : `store-tab-${state.storeView}`);
  }
  renderStoreQueue();
}

function renderStoreShelves(cards) {
  const box = $('store-shelves');
  if (!cards) {
    box.innerHTML = state.storeError || state.team?.error ? '' : `<section class="shelf">
      <div class="shelf-head"><h2 class="is-loading" role="status">正在读取团队技能…</h2></div>
      <div class="shelf-cards" aria-hidden="true">${'<span class="store-card is-skeleton"></span>'.repeat(SHELF_SIZE)}</div>
    </section>`;
    return;
  }
  const query = storeQuery();
  if (query) {
    if (state.storeMine) { box.innerHTML = ''; return; }
    const matched = storeDeliverableMatches(query);
    const matchedDocs = typeof storeDocMatches === 'function' ? storeDocMatches(query) : [];
    const docsSearch = typeof storeDocsSearchHtml === 'function' ? storeDocsSearchHtml(matchedDocs) : '';
    box.innerHTML = storeDeliverablesSearchHtml(matched) + docsSearch;
    primeDeliverableCovers(matched);
    return;
  }
  if (state.storeMine) { box.innerHTML = ''; return; }
  const deliverables = state.store?.deliverables || [];
  if (state.storeView === 'deliverables') {
    box.innerHTML = storeDeliverablesShelfHtml() || `<div class="empty">${emptyInner('file-kept', '暂无成品')}</div>`;
    primeDeliverableCovers(deliverables);
    return;
  }
  if (state.storeView === 'docs') { box.innerHTML = typeof storeDocsViewHtml === 'function' ? storeDocsViewHtml() : ''; return; }
  if (state.storeView === 'packs') { box.innerHTML = storePacksViewHtml(); return; }
  if (state.storeView === 'github') { box.innerHTML = storeGithubViewHtml(); return; }
  if (state.storeView === 'health') { box.innerHTML = storeHealthViewHtml(); return; }
  const emptyTeam = `<div class="empty store-empty">${emptyInner('team', '暂无团队技能')}
    <button class="btn btn-primary" type="button" data-store-publish${teamCanWrite() ? '' : ' disabled'}>${icon('plus', 'btn-icon')}上架第一个技能</button></div>`;
  if (state.storeView === 'skills') { box.innerHTML = cards.length ? '' : emptyTeam; return; }
  const deliverableSection = storeDeliverablesOverviewHtml();
  const docsSection = typeof storeDocsOverviewHtml === 'function' ? storeDocsOverviewHtml() : '';
  const activeDeliverable = deliverables.filter(row => row.key === state.storeSpotDeliverable);
  if (!cards.length) {
    box.innerHTML = deliverableSection + docsSection + emptyTeam + storeGithubOverviewHtml();
    primeDeliverableCovers(activeDeliverable);
    return;
  }
  const packSection = storePacksOverviewHtml();
  const githubSection = storeGithubOverviewHtml();
  if (cards.length < SHELF_MIN) {
    box.innerHTML = deliverableSection + docsSection + packSection + githubSection;
    primeDeliverableCovers(activeDeliverable);
    return;
  }
  box.innerHTML = deliverableSection + docsSection + packSection + storeDuoBoardHtml(cards) + githubSection;
  primeDeliverableCovers(activeDeliverable);
}

/* 成品封面缓存：只读本机同源代理的拆解首屏截图，没有拆解或读不到时回退结构化预览面板。 */
const deliverableCovers = new Map();
const DELIVERABLE_COVER_RETRY_MS = 60000;
let deliverableCoverSequence = 0;
function deliverableBaseUrl(row) {
  return typeof row?.open_url === 'string'
    && /^\/d\/[0-9a-f]{32}\/[0-9a-f]{32}\/[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\/$/.test(row.open_url)
    && !/\/\.\.(?:\/|$)/.test(row.open_url) ? `${row.open_url}f/` : '';
}
const deliverableCoverKey = row => `${row?.key || ''}@${row?.updated_at || ''}`;

function deliverableFallbackHtml(row) {
  const skills = Array.isArray(row?.skills) ? row.skills : [];
  const tags = [
    skills.length ? `共 ${number(skills.length)} 个技能` : '',
    row?.has_teardown ? '含逐屏拆解' : '',
    row?.has_recipe ? '含复刻配方' : '',
  ].filter(Boolean).map(text => `<span class="tag tag-quiet">${escape(text)}</span>`).join('');
  return `<div class="deliverable-fallback">
    <div class="deliverable-fallback-top">
      <span class="tag tag-quiet">成品演示</span>
      ${row?.version ? `<span class="deliverable-count">${escape(row.version)}</span>` : ''}
    </div>
    <p class="deliverable-fallback-title">${escape(row?.title || '')}</p>
    ${tags ? `<div class="deliverable-fallback-meta">${tags}</div>` : ''}
  </div>`;
}

function deliverableCoverHtml(row) {
  const entry = deliverableCovers.get(deliverableCoverKey(row));
  if (entry?.status === 'ready' && entry.url) {
    return `<img class="deliverable-cover-img" src="${escape(entry.url)}" alt="${escape(entry.alt || row.title || '')}" loading="lazy">`;
  }
  return deliverableFallbackHtml(row);
}

async function loadDeliverableCover(row) {
  if (!row?.has_teardown) return;
  const base = deliverableBaseUrl(row);
  if (!base) return;
  const cacheKey = deliverableCoverKey(row);
  const cached = deliverableCovers.get(cacheKey);
  if (cached && (cached.status === 'loading' || cached.status === 'ready' || cached.status === 'empty'
    || (cached.status === 'failed' && Date.now() - (cached.at || 0) < DELIVERABLE_COVER_RETRY_MS))) return;
  const seq = ++deliverableCoverSequence;
  deliverableCovers.set(cacheKey, {status: 'loading', seq, url: '', alt: '', at: Date.now()});
  try {
    const response = await fetch(`${base}_teardown/teardown.json`, {cache: 'no-store'});
    if (deliverableCovers.get(cacheKey)?.seq !== seq) return;
    if (!response.ok) { deliverableCovers.set(cacheKey, {status: 'failed', seq, url: '', alt: '', at: Date.now()}); return; }
    const teardown = cleanTeardown(await response.json());
    if (deliverableCovers.get(cacheKey)?.seq !== seq) return;
    const first = teardown.screens.find(screen => screen.image);
    if (!first) { deliverableCovers.set(cacheKey, {status: 'empty', seq, url: '', alt: '', at: Date.now()}); return; }
    const entry = {status: 'ready', seq, url: base + first.image, alt: first.title || row.title || '', at: Date.now()};
    deliverableCovers.set(cacheKey, entry);
    if (state.page !== 'team') return;
    for (const box of $('store-shelves').querySelectorAll(`[data-deliverable-cover="${CSS.escape(row.key)}"]`)) {
      if (box.dataset.deliverableUpdated !== String(row.updated_at || '')) continue;
      box.innerHTML = `<img class="deliverable-cover-img" src="${escape(entry.url)}" alt="${escape(entry.alt)}" loading="lazy">`;
    }
  } catch {
    if (deliverableCovers.get(cacheKey)?.seq !== seq) return;
    deliverableCovers.set(cacheKey, {status: 'failed', seq, url: '', alt: '', at: Date.now()});
  }
}

/* 同名技能可能来自不同同事：仅在唯一命中，或唯一命中成品作者自己的上架时直接关联；
   有多个其他同事的同名候选时不猜测来源，让用户点击搜索自行挑选。 */
const deliverableSkillCandidates = name => (state.store?.cards || []).filter(card => card.name === name);
function deliverableStoreCard(row, name) {
  const candidates = deliverableSkillCandidates(name);
  if (candidates.length === 1) return candidates[0];
  if (candidates.length > 1 && row?.member?.id) {
    const byAuthor = candidates.filter(card => (card.listings || []).some(item => item.member?.id === row.member.id));
    if (byAuthor.length === 1) return byAuthor[0];
  }
  return null;
}

const deliverableQueueingKeys = new Set();

function deliverableInstallableMissing(row) {
  const seen = new Set();
  const out = [];
  for (const skill of row?.skills || []) {
    if (skill.installed || !skill.in_store) continue;
    const card = deliverableStoreCard(row, skill.name);
    if (!card || card.local?.status !== 'installable' || seen.has(card.key)) continue;
    if (deliverableQueueingKeys.has(card.key)) continue;
    const queued = storeQueueItem(card.key);
    if (queued && (queueActive(queued) || queued.status === 'done')) continue;
    seen.add(card.key);
    out.push(card);
  }
  return out;
}

function deliverableQueueingMissing(row) {
  return (row?.skills || []).some(skill => {
    if (skill.installed || !skill.in_store) return false;
    const card = deliverableStoreCard(row, skill.name);
    if (!card) return false;
    if (deliverableQueueingKeys.has(card.key)) return true;
    const queued = storeQueueItem(card.key);
    return Boolean(queued && queueActive(queued));
  });
}

async function queueDeliverableMissing(key, button) {
  const row = (state.store?.deliverables || []).find(item => item.key === key);
  if (!row || teamReadOnly() || jobsBlocked()) return;
  const targets = deliverableInstallableMissing(row);
  if (!targets.length) return;
  for (const card of targets) deliverableQueueingKeys.add(card.key);
  await withBusy(button, '正在加入…', async () => {
    let added = 0;
    const failures = [];
    for (const card of targets) {
      try {
        const latest = (state.store?.cards || []).find(item => item.key === card.key);
        const queued = storeQueueItem(card.key);
        if ((latest && latest.local?.status !== 'installable')
          || (queued && (queueActive(queued) || queued.status === 'done'))) continue;
        const result = await addToStoreQueue({key: card.key});
        added += 1;
        applyQueue(result, {force: true});
      } catch (error) {
        failures.push({title: storeTitle(card), message: error.message || '未能加入安装队列', error_id: error.error_id});
      } finally {
        deliverableQueueingKeys.delete(card.key);
      }
    }
    if (failures.length) {
      const detail = failures.length === 1
        ? failures[0].message
        : failures.map(item => `${item.title}（${item.message}）`).join('；');
      const prefix = added ? `已加入 ${number(added)} 个，另有 ${number(failures.length)} 个没能加入：` : '';
      toast({error_id: failures[0].error_id, text: `${prefix}${detail}`, tone: 'error', sticky: true});
    } else if (added) {
      toast({text: `已将 ${number(added)} 个缺失技能加入安装队列。`});
    }
  });
  renderTeam();
  if (!button.isConnected) {
    $('store-shelves').querySelector(`[data-deliverable-card="${CSS.escape(key)}"] .deliverable-actions a, [data-deliverable-card="${CSS.escape(key)}"] .deliverable-actions button`)?.focus({preventScroll: true});
  }
}

/* 成品：同事做出来的东西和它用了哪些技能。演示在新标签页的隔离环境里打开，碰不到看板。 */
function storeDeliverablesShelfHtml() {
  const rows = state.store?.deliverables || [];
  if (!rows.length) return '';
  return `<section class="shelf" aria-labelledby="shelf-deliverables">
    <div class="shelf-head">
      <h2 id="shelf-deliverables">成品</h2>
      <span class="shelf-note">先看同事做出来的东西，再看它用了哪些技能</span>
    </div>
    <div class="deliverable-list">${rows.map(deliverableCardHtml).join('')}</div>
  </section>`;
}

function deliverableCardHtml(row) {
  const skillRows = Array.isArray(row.skills) ? row.skills : [];
  const have = skillRows.filter(skill => skill.installed).length;
  const missing = skillRows.length - have;
  const meta = [`${row.member.name} 上架`, row.version, new Date(row.updated_at).toLocaleDateString('zh-CN'), sizeText(row.size)]
    .filter(Boolean).join(' · ');
  const installable = typeof deliverableInstallableMissing === 'function' ? deliverableInstallableMissing(row) : [];
  const queueing = typeof deliverableQueueingMissing === 'function' && deliverableQueueingMissing(row);
  const readOnly = typeof teamReadOnly === 'function' && teamReadOnly();
  const blocked = typeof jobsBlocked === 'function' && jobsBlocked();
  const cover = typeof deliverableCoverHtml === 'function'
    ? deliverableCoverHtml(row)
    : `<div class="deliverable-fallback"><div class="deliverable-fallback-top"><span class="tag tag-quiet">成品演示</span></div><p class="deliverable-fallback-title">${escape(row.title)}</p></div>`;
  const skills = skillRows.map(skill => {
    const card = typeof deliverableStoreCard === 'function' ? deliverableStoreCard(row, skill.name) : null;
    const candidates = !card && typeof deliverableSkillCandidates === 'function' ? deliverableSkillCandidates(skill.name) : [];
    const inner = `${skill.installed ? icon('check-circle') : '<span class="deliverable-dot" aria-hidden="true"></span>'}<span class="mono">${escape(skill.name)}</span><span class="sr-only">${skill.installed ? '已安装' : '未安装'}</span>`;
    if (card) {
      return `<li><button class="deliverable-skill deliverable-skill-btn${skill.installed ? ' is-installed' : ''}" type="button" data-store-open="${escape(card.key)}" title="${escape(`查看「${skill.name}」详情`)}">${inner}</button></li>`;
    }
    if (candidates.length > 1) {
      return `<li><button class="deliverable-skill deliverable-skill-btn${skill.installed ? ' is-installed' : ''}" type="button" data-deliverable-find="${escape(skill.name)}" title="${escape(`商店里有 ${candidates.length} 个同名技能，点此搜索选择来源`)}">${inner}</button></li>`;
    }
    return `<li class="deliverable-skill${skill.installed ? ' is-installed' : ''}">${inner}</li>`;
  }).join('');
  const quickInstall = installable.length
    ? `<button class="btn btn-small" type="button" data-deliverable-install-missing="${escape(row.key)}"${
      readOnly || blocked ? ` disabled title="${readOnly ? '只读预览，无法安装技能。' : '当前有后台任务正在运行，请稍候。'}"` : ''}>补齐缺的 ${number(installable.length)} 个</button>`
    : queueing ? '<span class="tag">正在补齐中</span>' : '';
  return `<article class="deliverable-card" data-deliverable-card="${escape(row.key)}">
    <div class="deliverable-cover" data-deliverable-cover="${escape(row.key)}" data-deliverable-updated="${escape(row.updated_at || '')}">${cover}</div>
    <div class="deliverable-body">
      <div class="deliverable-head"><h3>${escape(row.title)}</h3><span class="tag tag-quiet">只限团队内部</span></div>
      <p class="deliverable-meta">${escape(meta)}</p>
      ${row.summary ? `<p class="deliverable-sum">${escape(row.summary)}</p>` : ''}
      ${skillRows.length ? `<div class="deliverable-skills">
        <div class="deliverable-skills-head">
          <span>用了这些技能</span>
          <span class="deliverable-skills-head-end">
            <span class="deliverable-count">你的电脑：已安装 ${number(have)} 个${missing ? `，缺 ${number(missing)} 个` : ''}</span>
            ${quickInstall}
          </span>
        </div>
        <ul>${skills}</ul>
      </div>` : ''}
      <div class="deliverable-actions">
        <a class="btn btn-primary" href="${escape(row.open_url)}" target="_blank" rel="noopener noreferrer">打开演示</a>
        ${row.has_teardown ? `<button class="btn" type="button" data-deliverable-view="${escape(row.key)}" data-deliverable-tab="screens">看拆解</button>` : ''}
        ${row.has_recipe ? `<button class="btn" type="button" data-deliverable-view="${escape(row.key)}" data-deliverable-tab="recipe">照着做一份</button>` : ''}
        ${state.store?.discussions_supported ? (() => {
          const n = Number(state.store?.discussion_counts?.[row.key] || 0);
          return `<button class="btn btn-quiet" type="button" data-deliverable-view="${escape(row.key)}" data-deliverable-tab="discuss">讨论${n ? ` ${number(n)}` : ''}</button>`;
        })() : ''}
      </div>
    </div>
  </article>`;
}

/* ---------- 成品的拆解、配方和工具 ---------- */
const KIND_LABEL = {skill: '技能', tool: '工具', material: '原料'};
const KIND_TAG = {skill: 'tag-ok', tool: 'tag-warn', material: 'tag-quiet'};
const COMMAND_NAME = /^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$/;
const TOOL_CHECK_BATCH = 30;   // /api/tools/check 一次最多查这么多个名字
const clip = (value, max) => typeof value === 'string' ? value.slice(0, max) : '';

/* 拆解数据是同事上传的文件：只取认得的字段、限制长度，显示时一律转义。 */
function cleanTeardown(data) {
  const items = new Map();
  for (const raw of Array.isArray(data?.items) ? data.items.slice(0, 200) : []) {
    const id = typeof raw?.id === 'string' && COMMAND_NAME.test(raw.id) ? raw.id : '';
    if (!id || items.has(id) || typeof raw?.kind !== 'string' || !Object.hasOwn(KIND_LABEL, raw.kind)) continue;
    items.set(id, {id, kind: raw.kind, name: clip(raw.name, 80) || id, summary: clip(raw.summary, 400),
      process: clip(raw.process, 400), check: typeof raw.check === 'string' && COMMAND_NAME.test(raw.check) ? raw.check : '',
      mac: clip(raw.install?.mac, 300), win: clip(raw.install?.win, 300), without: clip(raw.without, 300)});
  }
  const screens = [];
  for (const raw of Array.isArray(data?.screens) ? data.screens.slice(0, 300) : []) {
    const image = typeof raw?.image === 'string' && /^_teardown\/[A-Za-z0-9._-]+\.(?:jpe?g|png|webp)$/.test(raw.image) ? raw.image : '';
    const marks = (Array.isArray(raw?.marks) ? raw.marks.slice(0, 30) : []).filter(mark => items.has(mark?.item)).map((mark, index) => ({
      n: index + 1, item: mark.item, name: clip(mark.name, 60), how: clip(mark.how, 400), evidence: mark.evidence === '记录' ? '记录' : '推断',
      x: Math.min(100, Math.max(0, Number(mark.x) || 0)), y: Math.min(100, Math.max(0, Number(mark.y) || 0))}));
    screens.push({id: clip(raw?.id, 20) || `s${screens.length + 1}`, chapter: clip(raw?.chapter, 10),
      chapterName: clip(raw?.chapter_name, 60), title: clip(raw?.title, 160), image, marks});
  }
  return {items, screens};
}

/* 配方只认标题、列表、表格、粗体和行内代码；先转义再加标记，不把配方当网页代码。 */
const mdInline = text => escape(text).replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
function mdHtml(source) {
  const out = [];
  let list = '', table = false, fence = false;
  const close = () => {
    if (list) out.push(`</${list}>`);
    if (table) out.push('</tbody></table></div>');
    list = ''; table = false;
  };
  for (const line of String(source || '').replace(/\r/g, '').split('\n')) {
    if (/^```/.test(line)) { close(); fence = !fence; out.push(fence ? '<pre class="md-pre">' : '</pre>'); continue; }
    if (fence) { out.push(escape(line) + '\n'); continue; }
    const cells = /^\s*\|(.+)\|\s*$/.exec(line);
    if (cells) {
      if (/^\s*\|[\s:|-]+\|\s*$/.test(line)) continue;
      const row = cells[1].split('|').map(cell => mdInline(cell.trim()));
      if (!table) { close(); table = true; out.push(`<div class="md-table"><table><thead><tr>${row.map(c => `<th>${c}</th>`).join('')}</tr></thead><tbody>`); }
      else out.push(`<tr>${row.map(c => `<td>${c}</td>`).join('')}</tr>`);
      continue;
    }
    const heading = /^(#{1,4})\s+(.*)$/.exec(line);
    const item = /^\s*(?:[-*]|\d+\.)\s+(?:\[[ xX]\]\s+)?(.*)$/.exec(line);
    if (heading) { close(); const level = heading[1].length + 2; out.push(`<h${level}>${mdInline(heading[2])}</h${level}>`); }
    else if (item) {
      const kind = /^\s*\d+\./.test(line) ? 'ol' : 'ul';
      if (list !== kind) { close(); list = kind; out.push(`<${kind}>`); }
      out.push(`<li>${mdInline(item[1])}</li>`);
    } else if (line.trim()) { close(); out.push(`<p>${mdInline(line)}</p>`); }
    else close();
  }
  if (fence) out.push('</pre>');
  close();
  return out.join('');
}

let dd = null;   // 正在看的成品：卡片、演示地址、配方、拆解、当前标签和位置、工具检查结果

function toolStatus(tool, checked) {
  if (!tool.check) return '需要账号或人工确认';
  if (checked?.[tool.check] === true) return '已检测到';
  if (checked?.[tool.check] === false) return '未检测到';
  return '尚未检查';
}

function ddItemStatus(item) {
  if (item.kind === 'skill') {
    const listed = dd?.row.skills.find(skill => skill.name === item.id);
    const installed = listed ? listed.installed : (state.table?.skills || []).some(skill => skill.name === item.id);
    return installed ? '你的电脑：已安装' : '你的电脑：未安装';
  }
  if (item.kind === 'tool') return toolStatus(item, dd?.tools);
  return '原料';
}

/* 检查常用命令入口；按接口上限分批，结果合在一起。 */
async function checkTools(names) {
  const found = {};
  for (let start = 0; start < names.length; start += TOOL_CHECK_BATCH)
    Object.assign(found, await api('/api/tools/check?names=' + encodeURIComponent(names.slice(start, start + TOOL_CHECK_BATCH).join(','))));
  return found;
}

async function openDeliverable(key, tab) {
  const row = (state.store?.deliverables || []).find(item => item.key === key);
  if (!row) return;
  dd = {row, tab, base: '', recipe: '', teardown: null, screen: 0, picked: 1, item: '', tools: {}, loading: true, error: ''};
  $('deliverable-dialog-title').textContent = row.title;
  $('deliverable-dialog-meta').textContent = [`${row.member.name} 上架`, row.version, sizeText(row.size)].filter(Boolean).join(' · ');
  $('deliverable-dialog-open').href = row.open_url;
  renderDeliverable();
  if (!$('deliverable-dialog').open) $('deliverable-dialog').showModal();
  const current = dd;
  try {
    const detail = await api('/api/team/deliverables/detail?key=' + encodeURIComponent(key));
    current.base = detail.base_url;
    current.recipe = detail.recipe;
    if (row.has_teardown) {
      const response = await fetch(detail.base_url + '_teardown/teardown.json', {cache: 'no-store'});
      if (!response.ok) throw new Error('拆解文件没能读取，请稍后重试。');
      current.teardown = cleanTeardown(await response.json());
    }
    const names = [...new Set([...(current.teardown?.items.values() || [])].map(item => item.check).filter(Boolean))];
    current.tools = await checkTools(names);
  } catch (error) {
    current.error = error.message || '没能读取成品，请稍后重试。';
  }
  current.loading = false;
  if (dd === current) renderDeliverable();
}

function renderDeliverable() {
  if (!dd) return;
  const tabs = [['screens', '按屏看', dd.row.has_teardown], ['items', '按技能和工具看', dd.row.has_teardown],
    ['recipe', '照着做一份', dd.row.has_recipe],
    ['discuss', '讨论区', Boolean(state.store?.discussions_supported)]].filter(tab => tab[2]);
  if (!tabs.some(tab => tab[0] === dd.tab)) dd.tab = tabs[0]?.[0] || 'recipe';
  renderButtons($('deliverable-tabs'), tabs.map(([id, label]) =>
    `<button class="seg" type="button" data-dd-tab="${id}" aria-pressed="${dd.tab === id}">${label}</button>`).join(''), 'data-dd-tab');
  const body = $('deliverable-dialog-body');
  const discHtml = typeof discussionMountHtml === 'function' ? discussionMountHtml('deliverable', dd.row.key) : '';
  if (dd.tab === 'discuss') {
    const summaryHtml = dd.row.summary ? `<p class="detail-summary">${escape(dd.row.summary)}</p>` : '';
    body.innerHTML = summaryHtml + discHtml;
    if (typeof ensureDiscussions === 'function') ensureDiscussions('deliverable', dd.row.key);
    return;
  }
  if (dd.loading) { body.innerHTML = '<p class="muted" role="status">正在读取…</p>'; return; }
  if (dd.error) { body.innerHTML = `<p class="row-note is-error" role="alert">${escape(dd.error)}</p>` + discHtml; if (typeof ensureDiscussions === 'function') ensureDiscussions('deliverable', dd.row.key); return; }
  body.innerHTML = (dd.tab === 'recipe' ? ddRecipeHtml() : dd.tab === 'items' ? ddItemsHtml() : ddScreensHtml()) + discHtml;
  if (typeof ensureDiscussions === 'function') ensureDiscussions('deliverable', dd.row.key);
}

function ddScreensHtml() {
  const screens = dd.teardown?.screens || [];
  if (!screens.length) return `<div class="empty">${emptyInner('file-kept', '这份成品的拆解还没有内容')}</div>`;
  dd.screen = Math.min(Math.max(dd.screen, 0), screens.length - 1);
  const screen = screens[dd.screen];
  const nav = screens.map((item, index) => `<button class="dd-nav-item" type="button" data-dd-screen="${index}" aria-current="${index === dd.screen}">
      <span class="mono">${escape(item.id)}</span><span class="t">${escape(item.title)}</span></button>`).join('');
  const spots = screen.marks.map(mark => `<button class="dd-spot ${mark.evidence === '记录' ? 'is-record' : 'is-guess'}${mark.n === dd.picked ? ' is-on' : ''}"
      type="button" data-dd-pick="${mark.n}" style="left:${mark.x}%;top:${mark.y}%" aria-label="${escape(`第 ${mark.n} 处：${mark.name}`)}">${mark.n}</button>`).join('');
  const cards = screen.marks.map(mark => {
    const item = dd.teardown.items.get(mark.item);
    return `<article class="dd-card${mark.n === dd.picked ? ' is-on' : ''}"><span class="dd-num" aria-hidden="true">${mark.n}</span><div>
      <div class="dd-card-head"><b>${escape(mark.name)}</b><span class="tag ${KIND_TAG[item.kind]}">${KIND_LABEL[item.kind]}</span><span class="dd-ev">${mark.evidence}</span></div>
      <span class="mono">${escape(item.name)}</span><p>${escape(mark.how)}</p><span class="muted">${escape(ddItemStatus(item))}</span></div></article>`;
  }).join('');
  return `<div class="dd-screens">
    <nav class="dd-nav" aria-label="逐屏目录">${nav}</nav>
    <figure class="dd-figure">${screen.image ? `<img src="${escape(dd.base + screen.image)}" alt="${escape(screen.title)}">` : ''}${spots}</figure>
    <section class="dd-side">
      <p class="muted">第 ${escape(screen.chapter)} 章 ${escape(screen.chapterName)} · ${number(dd.screen + 1)} / ${number(screens.length)}</p>
      <h3>${escape(screen.title)}</h3>
      <div class="dd-cards">${cards || '<p class="muted">这一屏没有标注。</p>'}</div>
      <div class="dd-pager">
        <button class="btn" type="button" data-dd-step="-1"${dd.screen ? '' : ' disabled'}>← 上一屏</button>
        <button class="btn" type="button" data-dd-step="1"${dd.screen < screens.length - 1 ? '' : ' disabled'}>下一屏 →</button>
      </div>
    </section>
  </div>`;
}

function ddItemsHtml() {
  const {items, screens} = dd.teardown || {items: new Map(), screens: []};
  const uses = new Map();
  screens.forEach((screen, index) => screen.marks.forEach(mark => {
    if (!uses.has(mark.item)) uses.set(mark.item, []);
    uses.get(mark.item).push({screen, index, mark});
  }));
  const list = [...items.values()];
  if (!items.has(dd.item)) dd.item = list[0]?.id || '';
  const current = items.get(dd.item);
  const group = kind => list.filter(item => item.kind === kind).map(item => {
    const count = (uses.get(item.id) || []).length;
    return `<button class="dd-item" type="button" data-dd-item="${escape(item.id)}" aria-pressed="${item.id === dd.item}">
      <span class="t">${escape(item.name)}</span><span class="n">${count ? `${number(count)} 处` : '不在页面上'}</span></button>`;
  }).join('');
  const rows = (uses.get(dd.item) || []).map(use => `<li><button class="dd-use" type="button" data-dd-goto="${use.index}">
      ${use.screen.image ? `<img src="${escape(dd.base + use.screen.image)}" alt="" loading="lazy">` : ''}
      <span><b>${escape(use.screen.id)} · ${escape(use.screen.title)}</b><span>${escape(use.mark.name)}：${escape(use.mark.how)}</span>
      <span class="dd-ev">${use.mark.evidence}</span></span></button></li>`).join('');
  return `<div class="dd-items">
    <nav class="dd-nav" aria-label="技能和工具">${['skill', 'tool', 'material'].map(kind => {
      const html = group(kind);
      return html ? `<p class="dd-group">${KIND_LABEL[kind]}</p>${html}` : '';
    }).join('')}</nav>
    <section class="dd-side dd-wide">${current ? `
      <h3>${escape(current.name)} <span class="tag ${KIND_TAG[current.kind]}">${KIND_LABEL[current.kind]}</span></h3>
      <p>${escape(current.summary)}</p><p class="muted">${escape(ddItemStatus(current))}</p>
      <h4>${rows ? '用在这些屏' : '页面上没有直接用到'}</h4>${rows ? `<ul class="dd-uses">${rows}</ul>` : ''}
      ${current.process ? `<p class="muted">不在页面上的用法：${escape(current.process)}</p>` : ''}` : '<p class="muted">拆解里还没有技能和工具。</p>'}</section>
  </div>`;
}

/* 交给 Agent 的开工指令自带配方、技能和工具：新的 Agent 不用另装什么技能，也不用回看板找。 */
function ddCommand() {
  const row = dd.row;
  const tools = [...(dd.teardown?.items.values() || [])].filter(item => item.kind === 'tool');
  const lines = [`照着团队成品「${row.title}」${row.version ? `（${row.version}）` : ''}，给 [品牌名] 做一份同样的东西。`,
    '开工前先逐项检查下面的技能和工具，缺哪个先告诉我，补齐了再开工。', ''];
  if (row.skills.length) {
    lines.push('需要的技能：', ...row.skills.map(skill => `- ${skill.name}：${skill.installed ? '已安装'
      : skill.in_store ? `还没装，先在 Skill Pilot 团队页安装，或运行 skill-pilot team install ${skill.name}`
      : '还没装，团队商店里也没有，按下面配方里写的方式安装'}`), '');
  }
  if (tools.length) {
    lines.push('需要的工具：', ...tools.map(tool => `- ${tool.name}（${ddItemStatus(tool)}）${tool.mac ? `；Mac 装法：${tool.mac}` : ''}${
      tool.win ? `；Windows 装法：${tool.win}` : ''}${tool.without ? `；没有的话：${tool.without}` : ''}`), '');
  }
  lines.push(...(dd.recipe ? ['配方：', dd.recipe.trim()] : ['上架人没有附配方，照成品本身的结构和内容来做。']));
  return lines.join('\n');
}

function ddRecipeHtml() {
  const row = dd.row;
  const have = row.skills.filter(skill => skill.installed).length;
  const tools = [...(dd.teardown?.items.values() || [])].filter(item => item.kind === 'tool');
  const command = ddCommand();
  return `<div class="dd-recipe">
    <article class="dd-md">${dd.recipe ? mdHtml(dd.recipe) : '<p class="muted">上架人没有附复刻配方。</p>'}</article>
    <aside class="dd-check">
      <h3>开工前检查</h3>
      <p>技能：已安装 ${number(have)} 个${row.skills.length > have ? `，缺 ${number(row.skills.length - have)} 个` : ''}</p>
      <ul class="dd-skill-list">${row.skills.map(skill => `<li>${skill.installed ? icon('check-circle') : '<span class="deliverable-dot" aria-hidden="true"></span>'}
        <span class="mono">${escape(skill.name)}</span><span class="muted">${skill.installed ? '已安装' : skill.in_store ? '未安装，可在团队页安装' : '未安装，团队商店里没有，见配方'}</span></li>`).join('')}</ul>
      ${tools.length ? `<p>工具</p><ul class="dd-tool-list">${tools.map(tool => `<li><b>${escape(tool.name)}</b>：${escape(ddItemStatus(tool))}${
        tool.without ? `；没有的话：${escape(tool.without)}` : ''}</li>`).join('')}</ul>
      <button class="link-btn" type="button" data-dd-tools>查看工具检测和安装说明</button>` : ''}
      <h3>交给 Agent 开工</h3>
      <p class="muted">复制下面这段（含完整配方、要装的技能和工具），发给 Agent；把方括号换成你的品牌。</p>
      <pre class="dd-command">${escape(command)}</pre>
      <button class="btn" type="button" data-dd-copy>复制开工指令</button>
    </aside>
  </div>`;
}

$('store-shelves').addEventListener('click', event => {
  const button = event.target.closest('[data-deliverable-view]');
  if (button) openDeliverable(button.dataset.deliverableView, button.dataset.deliverableTab);
});
$('deliverable-dialog-close').addEventListener('click', () => $('deliverable-dialog').close());
$('deliverable-dialog').addEventListener('close', () => {
  if (dd?.row?.key && typeof clearDiscussionCache === 'function') clearDiscussionCache('deliverable', dd.row.key);
  dd = null;
});
$('deliverable-tabs').addEventListener('click', event => {
  const button = event.target.closest('[data-dd-tab]');
  if (!button || !dd) return;
  dd.tab = button.dataset.ddTab;
  renderDeliverable();
});
$('deliverable-dialog-body').addEventListener('click', async event => {
  if (!dd) return;
  const target = event.target;
  const screen = target.closest('[data-dd-screen]'), pick = target.closest('[data-dd-pick]'), step = target.closest('[data-dd-step]');
  const item = target.closest('[data-dd-item]'), go = target.closest('[data-dd-goto]');
  if (target.closest('[data-dd-copy]')) {
    try {
      await navigator.clipboard.writeText($('deliverable-dialog-body').querySelector('.dd-command').textContent);
      showCopied(target.closest('[data-dd-copy]'));
    } catch {
      toast({text: COPY_FAILED, tone: 'warn'});
    }
    return;
  }
  if (target.closest('[data-dd-tools]')) { $('deliverable-dialog').close(); showPage('tools'); return; }
  if (screen) { dd.screen = Number(screen.dataset.ddScreen); dd.picked = 1; }
  else if (pick) dd.picked = Number(pick.dataset.ddPick);
  else if (step) { dd.screen += Number(step.dataset.ddStep); dd.picked = 1; }
  else if (item) dd.item = item.dataset.ddItem;
  else if (go) { dd.tab = 'screens'; dd.screen = Number(go.dataset.ddGoto); dd.picked = 1; }
  else return;
  renderDeliverable();
});

/* 工具页：汇总团队成品拆解里写到的工具；检查命令入口，不替用户安装。 */
const toolsView = {rows: null, checked: {}, checkedAt: null, missingOnly: false, loading: false, error: ''};
const toolPresent = tool => tool.check && typeof toolsView.checked[tool.check] === 'boolean' ? toolsView.checked[tool.check] : null;

async function enterTools() {
  renderTools();
  if (toolsView.loading) return;
  toolsView.loading = true;
  toolsView.error = '';
  toolsView.checked = {};
  toolsView.checkedAt = null;
  renderTools();
  try {
    if (!state.store) await loadStore({syncQueue: false});
    const merged = new Map();
    for (const row of (state.store?.deliverables || []).filter(item => item.has_teardown)) {
      const detail = await api('/api/team/deliverables/detail?key=' + encodeURIComponent(row.key));
      const response = await fetch(detail.base_url + '_teardown/teardown.json', {cache: 'no-store'});
      if (!response.ok) continue;
      for (const item of cleanTeardown(await response.json()).items.values()) {
        if (item.kind !== 'tool') continue;
        const known = merged.get(item.id) || {...item, users: []};
        if (!known.users.includes(row.title)) known.users.push(row.title);
        for (const field of ['summary', 'check', 'mac', 'win', 'without']) if (!known[field] && item[field]) known[field] = item[field];
        merged.set(item.id, known);
      }
    }
    toolsView.rows = [...merged.values()];
    const names = [...new Set(toolsView.rows.map(tool => tool.check).filter(Boolean))];
    toolsView.checked = await checkTools(names);
    toolsView.checkedAt = new Date();
  } catch (error) {
    toolsView.error = error.message || '没能读取工具，请稍后重试。';
  }
  toolsView.loading = false;
  renderTools();
}

function toolCommandHtml(label, command) {
  return command ? `<div class="tool-cmd"><span class="muted">${label}</span><code class="mono">${escape(command)}</code>
    <button class="btn btn-small" type="button" data-tools-copy="${escape(command)}">复制</button></div>` : '';
}

function renderTools() {
  if (state.page !== 'tools') return;
  const rows = toolsView.rows || [];
  const missing = rows.filter(tool => toolPresent(tool) === false);
  $('tools-filter').hidden = !rows.length;
  renderButtons($('tools-filter'), `<button class="seg" type="button" data-tools-filter="all" aria-pressed="${!toolsView.missingOnly}">全部<span class="n">${number(rows.length)}</span></button>
    <button class="seg" type="button" data-tools-filter="missing" aria-pressed="${toolsView.missingOnly}">未检测到<span class="n">${number(missing.length)}</span></button>`, 'data-tools-filter');
  $('tools-note').textContent = toolsView.checkedAt ? `上次检查：${toolsView.checkedAt.toLocaleTimeString('zh-CN')} · 来源：团队成品写明的工具` : '';
  $('tools-recheck').disabled = toolsView.loading;
  const list = $('tools-list');
  if (toolsView.loading && !toolsView.rows) { list.innerHTML = '<p class="muted" role="status">正在读取团队成品里的工具…</p>'; return; }
  if (toolsView.error) { list.innerHTML = `<p class="row-note is-error" role="alert">${escape(toolsView.error)}</p>`; return; }
  const shown = toolsView.missingOnly ? missing : rows;
  if (!shown.length) {
    list.innerHTML = `<div class="empty">${emptyInner('jobs', rows.length ? '没有未检测到的工具' : '团队成品里还没写明用到的工具')}</div>`;
    return;
  }
  list.innerHTML = shown.map(tool => {
    const have = toolPresent(tool);
    const install = toolCommandHtml('Mac', tool.mac) + toolCommandHtml('Windows', tool.win) +
      (tool.without ? `<p class="muted">没有的话：${escape(tool.without)}</p>` : '');
    return `<article class="tool-row">
      <div class="tool-main">
        <div class="tool-name"><h2>${escape(tool.name)}</h2><span class="tag ${have ? 'tag-ok' : have === false ? 'tag-warn' : 'tag-quiet'}">${toolStatus(tool, toolsView.checked)}</span></div>
        ${tool.summary ? `<p>${escape(tool.summary)}</p>` : ''}
        <div class="tool-users">${tool.users.map(user => `<span class="chip">${escape(user)}</span>`).join('')}</div>
      </div>
      <div class="tool-install">${install ? have === true ? `<details><summary>查看成品提供的安装说明</summary>${install}</details>` : install : ''}</div>
    </article>`;
  }).join('');
}

$('tools-filter').addEventListener('click', event => {
  const button = event.target.closest('[data-tools-filter]');
  if (!button) return;
  toolsView.missingOnly = button.dataset.toolsFilter === 'missing';
  renderTools();
});
$('tools-recheck').addEventListener('click', () => { toolsView.rows = null; enterTools(); });
$('tools-list').addEventListener('click', async event => {
  const button = event.target.closest('[data-tools-copy]');
  if (!button) return;
  try {
    await navigator.clipboard.writeText(button.dataset.toolsCopy);
    showCopied(button, '已复制，到「终端」粘贴运行');
  } catch {
    toast({text: COPY_FAILED, tone: 'warn'});
  }
});

let storePackOpen = new Set();

/* 全部技能里属于包的技能收成一组：组头一行，展开后是缩进一级的普通行。 */
function storePackRowHtml(pack) {
  const open = storePackOpen.has(pack.key);
  const cards = state.store?.cards || [];
  const members = (pack.cards || []).map(key => cards.find(card => card.key === key)).filter(Boolean);
  return `<div class="store-pack-group" data-store-pack-group="${escape(pack.key)}">
    <div class="store-pack-row">
      <button class="store-pack-toggle${open ? ' is-open' : ''}" type="button" data-store-pack-toggle="${escape(pack.key)}"
        aria-expanded="${open}" aria-label="${open ? '收起' : '展开'}「${escape(pack.title)}」">${icon('chevron-left')}</button>
      <button class="store-pack-main" type="button" data-store-open="${escape(pack.key)}">
        <span class="store-pack-name">${icon('stack')}<span class="t">${escape(pack.title)}</span></span>
        <span class="store-pack-count">${number(members.length)} 个技能</span>
      </button>
      <span class="store-pack-by">${escape(pack.member.name)}</span>
      <span class="store-pack-end">${storePackTag(pack)}</span>
    </div>
    ${open ? `<div class="store-pack-members">${members.map(card => storeRowHtml(card, {child: true, hidePack: true})).join('')}</div>` : ''}
  </div>`;
}

/* 「我的上架」顶部的两条提示：整理技能包、补上前置依赖。 */
function storeHintsHtml() {
  const summary = state.store?.suggestions_summary;
  const incoming = summary?.incoming_total || 0;
  const outgoing = summary?.outgoing_total || 0;
  const incomingBanner = state.store?.suggestions_supported && incoming > 0 ? `<div class="banner banner-info banner-row store-hint">
    <p>${icon('edit')} 收到 ${number(incoming)} 条改进建议，待你审核合并或退回</p>
    <span class="banner-actions"><button class="btn btn-small btn-primary" type="button" data-store-suggestions-open="" data-suggestions-role="incoming">查看改进建议</button></span>
  </div>` : '';
  const outgoingBanner = state.store?.suggestions_supported && outgoing > 0 ? `<div class="banner banner-info banner-row store-hint">
    <p>${icon('info')} 你提交了 ${number(outgoing)} 条改进建议，等待原作者审核</p>
    <span class="banner-actions"><button class="btn btn-small" type="button" data-store-suggestions-open="" data-suggestions-role="outgoing">查看我提交的</button></span>
  </div>` : '';
  const historyBanner = state.store?.suggestions_supported && incoming === 0 && outgoing === 0 ? `<div class="banner banner-info banner-row store-hint">
    <p>${icon('edit')} 改进建议记录</p>
    <span class="banner-actions"><button class="btn btn-small" type="button" data-store-suggestions-open="" data-suggestions-role="incoming">查看改进建议</button></span>
  </div>` : '';
  const data = storeCandidateData;
  if (!data) return incomingBanner + outgoingBanner + historyBanner;
  const suggestions = data.pack_suggestions || [];
  const missing = (data.skills || []).filter(item => item.listed && item.missing_requires?.length);
  const packs = suggestions.length && data.packs_supported !== false ? `<div class="banner banner-info banner-row store-hint">
    <p>${icon('stack')} 可以把 ${number(new Set(suggestions.flatMap(item => item.skills)).size)} 个已上架的技能整理成 ${number(suggestions.length)} 个技能包</p>
    <span class="banner-actions"><button class="btn btn-small" type="button" data-store-pack-dialog>整理成技能包</button></span>
  </div>` : '';
  const needs = missing.length ? `<div class="banner banner-info banner-row store-hint">
    <p>${icon('link')} 有 ${number(missing.length)} 个上架的技能缺前置依赖</p>
    <span class="banner-actions"><button class="btn btn-small" type="button" data-store-publish-missing>补上前置依赖</button></span>
  </div>` : '';
  return incomingBanner + outgoingBanner + historyBanner + packs + needs;
}

function renderStoreAll(cards) {
  if (!cards) {
    $('store-all').hidden = true;
    $('store-hints').innerHTML = '';
    return;
  }
  const query = storeQuery();
  const base = storeFilter(cards, {query, mine: state.storeMine});
  const rows = storeFilter(base, {group: state.storeGroup}).sort(STORE_SORTS[state.storeSort] || STORE_SORTS.latest);
  const deliverableHits = query && !state.storeMine
    ? storeDeliverableMatches(query).length + (typeof storeDocMatches === 'function' ? storeDocMatches(query).length : 0) : 0;
  const showAll = state.storeMine
    ? true
    : query
      ? (rows.length > 0 || !deliverableHits)
      : Boolean(cards.length) && (state.storeView === 'skills' || (state.storeView === 'overview' && cards.length < SHELF_MIN));
  $('store-all').hidden = !showAll;
  $('store-hints').innerHTML = showAll && state.storeMine ? storeHintsHtml() : '';
  if (!showAll) return;
  const groups = storeGroups(base);
  // 选中的分组搜不到时也留着，数量写 0，免得筛选条件悄悄消失。
  if (state.storeGroup && !groups.some(([name]) => name === state.storeGroup)) groups.push([state.storeGroup, 0]);
  renderButtons($('store-groups'), [['', base.length], ...groups].map(([name, count]) =>
    `<button class="store-group" type="button" data-store-group="${escape(name)}" aria-pressed="${name === state.storeGroup}">${
      escape(name === '' ? '全部' : name === '-' ? '未分组' : name)}<span class="n">${number(count)}</span></button>`).join(''), 'data-store-group');
  $('store-groups').hidden = groups.length < 2 && !state.storeGroup;
  $('store-all-title').textContent = state.storeMine ? '我的上架' : query ? '搜索结果' : '全部技能';
  $('store-count').textContent = `${number(rows.length)} 个`;
  for (const button of $('store-sort').querySelectorAll('[data-store-sort]')) {
    button.setAttribute('aria-pressed', String(button.dataset.storeSort === state.storeSort));
  }
  glideSelection($('store-sort'));
  const empty = state.storeMine && !base.length
    ? emptyInner('team', '暂无上架技能', `<button type="button" class="link-btn" data-store-publish${teamCanWrite() ? '' : ' disabled'}>上架技能</button>`)
    : emptyInner('search', '未找到匹配技能');
  let list = '';
  if (rows.length) {
    if (storeBrowsing()) {
      // 组的位置取组里排得最靠前的技能：按排好的行依次收组，没进包的照常一行。
      const seen = new Set();
      list = rows.map(card => {
        const pack = storePackOf(card);
        if (!pack || (pack.cards || []).length < 2) return storeRowHtml(card);
        if (seen.has(pack.key)) return '';
        seen.add(pack.key);
        return storePackRowHtml(pack);
      }).join('');
    } else {
      list = rows.map(card => storeRowHtml(card)).join('');
    }
  }
  $('store-list').innerHTML = list
    ? `<div class="store-list-inner${state.storeMine ? ' is-mine' : ''}">${list}</div>`
    : `<div class="empty">${empty}</div>`;
}

function setStoreView(view, {sort = '', group = '', clearSearch = true, scrollTop = false, focusTarget = false, expandGithub = null} = {}) {
  const wasGithubView = state.storeView === 'github' && !state.storeMine && !storeQuery();
  state.storeView = view || 'overview';
  state.storeMine = false;
  if (clearSearch) $('store-search').value = '';
  if (sort) state.storeSort = sort;
  if (group !== null) state.storeGroup = group;
  if (state.storeView === 'github') {
    if (expandGithub === true) {
      state.storeGithubFilter = 'all';
      state.storeGithubCategory = '';
      state.storeGithubExpanded = true;
    } else if (expandGithub === false && !wasGithubView) {
      state.storeGithubExpanded = false;
    }
  }
  if (state.storeView === 'health' && state.store?.skill_health_supported === true
      && (!state.storeHealth || state.storeHealthError)) {
    loadStoreHealth();
  }
  renderTeam();
  if (scrollTop) $('team-tabpanel')?.scrollTo?.(0, 0);
  if (scrollTop && window.scrollY > 96) {
    window.scrollTo({top: 0, behavior: prefersReducedMotion() ? 'auto' : 'smooth'});
  }
  if (focusTarget) {
    const heading = state.storeView === 'skills' && !$('store-all').hidden
      ? $('store-all-title')
      : $('store-shelves').querySelector('h2')
        || $('store-views').querySelector(`[data-store-view="${CSS.escape(state.storeView)}"]:not([hidden])`);
    if (heading) {
      if (!heading.hasAttribute('tabindex') && heading.tagName === 'H2') heading.setAttribute('tabindex', '-1');
      heading.focus({preventScroll: true});
    }
  }
}

$('store-views').addEventListener('click', event => {
  const button = event.target.closest('[data-store-view]');
  if (!button || button.hidden) return;
  setStoreView(button.dataset.storeView, {group: '', scrollTop: true, expandGithub: false});
  button.scrollIntoView({block: 'nearest', inline: 'nearest'});
});

$('store-views').addEventListener('keydown', event => {
  const keys = ['ArrowDown', 'ArrowUp', 'ArrowRight', 'ArrowLeft', 'Home', 'End'];
  if (!keys.includes(event.key)) return;
  const tabs = [...$('store-views').querySelectorAll('[role="tab"]:not([hidden])')];
  if (!tabs.length) return;
  const current = tabs.indexOf(event.target.closest('[role="tab"]'));
  if (current < 0) return;
  event.preventDefault();
  const nextIndex = event.key === 'Home' ? 0
    : event.key === 'End' ? tabs.length - 1
    : (current + (event.key === 'ArrowDown' || event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
  const next = tabs[nextIndex];
  setStoreView(next.dataset.storeView, {group: '', expandGithub: false});
  $('team-tabpanel')?.scrollTo?.(0, 0);
  next.focus({preventScroll: true});
  next.scrollIntoView({block: 'nearest', inline: 'nearest'});
});

$('team-rail-groups').addEventListener('click', event => {
  const button = event.target.closest('[data-rail-group]');
  if (!button) return;
  const group = button.dataset.railGroup;
  const same = !state.storeMine && !storeQuery() && state.storeView === 'skills' && state.storeGroup === group;
  setStoreView('skills', {group: same ? '' : group, scrollTop: true});
});

$('store-shelves').addEventListener('error', event => {
  const img = event.target;
  if (!(img instanceof HTMLImageElement) || !img.classList.contains('deliverable-cover-img')) return;
  const box = img.closest('[data-deliverable-cover]');
  if (!box) return;
  const row = (state.store?.deliverables || []).find(item => item.key === box.dataset.deliverableCover);
  if (row) deliverableCovers.set(deliverableCoverKey(row), {status: 'failed', url: '', alt: '', at: Date.now()});
  box.innerHTML = row ? deliverableFallbackHtml(row) : '';
}, true);

debounceInput($('store-search'), renderTeam);

$('store-sort').addEventListener('click', event => {
  const button = event.target.closest('[data-store-sort]');
  if (!button) return;
  state.storeSort = button.dataset.storeSort;
  renderTeam();
});

$('store-groups').addEventListener('click', event => {
  const button = event.target.closest('[data-store-group]');
  if (!button) return;
  // 再点一次当前分组就回到全部。
  state.storeGroup = button.dataset.storeGroup === state.storeGroup ? '' : button.dataset.storeGroup;
  renderTeam();
});

$('store-mine').addEventListener('click', async () => {
  state.storeMine = !state.storeMine;
  state.storeGroup = '';
  if (state.storeMine) $('store-search').value = '';
  renderTeam();
  if (!state.storeMine || storeCandidates) return;
  try {
    await loadCandidates();
  } catch (error) {
    toast({error_id: error.error_id, text: error.message, tone: 'error'});
  }
  renderTeam();
});

async function reloadStorePage(button) {
  await withBusy(button, '', async () => {
    deliverableCoverSequence += 1;
    deliverableCovers.clear();
    await enterTeam();
    if (state.storeMine || storeCandidates) await loadCandidates().catch(() => { forgetCandidates(); });
    renderTeam();
  });
}
$('store-refresh').addEventListener('click', event => reloadStorePage(event.currentTarget));
$('store-retry').addEventListener('click', event => reloadStorePage(event.currentTarget));
$('store-publish').addEventListener('click', () => openPublish());
$('store-doc-publish')?.addEventListener('click', () => openDocDialog());

let storeUpdateSubmitting = false;
function renderStoreUpdateButton() {
  const button = $('store-update-all');
  const active = latestActiveJob(job => job.kind === 'team_publish');
  const count = (storeCandidates || []).filter(row => row.listed && row.changed).length;
  button.hidden = !state.storeMine;
  button.disabled = storeUpdateSubmitting || Boolean(active) || !teamCanWrite() || jobsBlocked() || !state.team?.member || Boolean(state.team?.error);
  button.querySelector('span').textContent = storeUpdateSubmitting ? '正在加入队列…' : active ? '更新中…' : `一键更新${count ? ' ' + number(count) : ''}`;
  button.title = '把我的已上架技能更新为本地最新版；单个失败后继续处理其余技能';
}

async function updateStoreListings() {
  if (storeUpdateSubmitting || $('store-update-all').disabled) return;
  storeUpdateSubmitting = true;
  renderStoreUpdateButton();
  try {
    const result = await api('/api/team/listings/update', {});
    jobsReadSequence += 1;
    applyJobs(result);
    toast({text: result.message});
    if (result.queued || jobsHasActive()) openJobsPanel();
  } catch (error) {
    toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
  } finally {
    storeUpdateSubmitting = false;
    renderStoreUpdateButton();
  }
}
$('store-update-all').addEventListener('click', updateStoreListings);

/* 卡片、列表行、安装队列和空状态里的按钮都在团队页里，统一在这里分派。 */
$('page-team').addEventListener('click', event => {
  const githubInstall = event.target.closest('[data-github-install]');
  const githubOpen = event.target.closest('[data-github-open]');
  const githubCard = event.target.closest('[data-github-card]');
  const githubMore = event.target.closest('[data-github-more]');
  if (githubInstall) { queueGithubInstall(githubInstall.dataset.githubInstall, githubInstall); return; }
  else if (githubOpen) { openGithubDetail(githubOpen.dataset.githubOpen, githubOpen); return; }
  else if (githubCard && !event.target.closest('a, button')) {
    // 卡片空白处也能打开详情；安装和 GitHub 链接照旧单独响应。
    openGithubDetail(githubCard.dataset.githubCard, githubCard.querySelector('[data-github-open]'));
    return;
  } else if (githubMore) {
    state.storeGithubExpanded = !state.storeGithubExpanded;
    renderTeam();
    $('store-shelves').querySelector('[data-github-more]')?.focus({preventScroll: true});
    return;
  }
  const goto = event.target.closest('[data-store-goto]');
  const gotoTags = event.target.closest('[data-store-goto-tag]');
  const gotoView = event.target.closest('[data-store-goto-view]');
  const docOpen = event.target.closest('[data-doc-open]');
  const docCategory = event.target.closest('[data-doc-category]');
  const docResetCategory = event.target.closest('[data-doc-reset-category]');
  const spotDeliverable = event.target.closest('[data-deliverable-spot]');
  const installMissing = event.target.closest('[data-deliverable-install-missing]');
  const findSkill = event.target.closest('[data-deliverable-find]');
  const boardTab = event.target.closest('[data-board-tab]');
  const githubFilter = event.target.closest('[data-github-filter]');
  const githubCategory = event.target.closest('[data-github-category]');
  const githubReset = event.target.closest('[data-github-reset-filters]');
  const retry = event.target.closest('[data-store-queue-retry]');
  const clear = event.target.closest('[data-store-queue-clear]');
  const open = event.target.closest('[data-store-open]');
  const more = event.target.closest('[data-store-more]');
  const publish = event.target.closest('[data-store-publish]');
  const missing = event.target.closest('[data-store-publish-missing]');
  const republish = event.target.closest('[data-store-republish]');
  const unlist = event.target.closest('[data-store-unlist]');
  const packDialog = event.target.closest('[data-store-pack-dialog]');
  const packEdit = event.target.closest('[data-store-pack-edit]');
  const packToggle = event.target.closest('[data-store-pack-toggle]');
  const queuePack = event.target.closest('[data-store-queue-pack]');
  const suggestOpen = event.target.closest('[data-store-suggest]');
  const suggestionsOpen = event.target.closest('[data-store-suggestions-open]');
  if (suggestOpen) {
    openSuggestDialog(suggestOpen.dataset.storeSuggest);
    return;
  }
  if (suggestionsOpen) {
    openReviewDialog({
      skill: suggestionsOpen.dataset.storeSuggestionsOpen || '',
      role: suggestionsOpen.dataset.suggestionsRole || 'incoming',
      opener: suggestionsOpen,
    });
    return;
  }
  if (docOpen) {
    openDocDetail(docOpen.dataset.docOpen, docOpen);
    return;
  }
  if (docCategory) {
    const mode = docCategory.dataset.docCatMode || 'value';
    const next = mode === 'all' ? '' : mode === 'none' ? DOC_UNCATEGORIZED : docCategory.dataset.docCategory;
    state.storeDocCategory = next === state.storeDocCategory ? '' : next;
    renderTeam();
    const target = !state.storeDocCategory
      ? '[data-doc-cat-mode="all"]'
      : state.storeDocCategory === DOC_UNCATEGORIZED
        ? '[data-doc-cat-mode="none"]'
        : `[data-doc-cat-mode="value"][data-doc-category="${CSS.escape(state.storeDocCategory)}"]`;
    $('store-shelves').querySelector(target)?.focus({preventScroll: true});
    return;
  }
  if (docResetCategory) {
    state.storeDocCategory = '';
    renderTeam();
    $('store-shelves').querySelector('[data-doc-cat-mode="all"]')?.focus({preventScroll: true});
    return;
  }
  if (spotDeliverable) {
    const key = spotDeliverable.dataset.deliverableSpot;
    state.storeSpotDeliverable = key;
    renderTeam();
    $('store-shelves').querySelector(`[data-deliverable-spot="${CSS.escape(key)}"]`)?.focus({preventScroll: true});
  } else if (installMissing) {
    queueDeliverableMissing(installMissing.dataset.deliverableInstallMissing, installMissing);
  } else if (findSkill) {
    state.storeMine = false;
    state.storeGroup = '';
    $('store-search').value = findSkill.dataset.deliverableFind;
    renderTeam();
    $('store-search').focus({preventScroll: true});
  } else if (boardTab) {
    const tab = boardTab.dataset.boardTab;
    state.storeBoardTab = tab;
    renderTeam();
    $('store-shelves').querySelector(`[data-board-tab="${CSS.escape(tab)}"]`)?.focus({preventScroll: true});
  } else if (githubFilter) {
    const filter = githubFilter.dataset.githubFilter;
    state.storeGithubFilter = filter;
    renderTeam();
    $('store-shelves').querySelector(`[data-github-filter="${CSS.escape(filter)}"]`)?.focus({preventScroll: true});
  } else if (githubCategory) {
    const category = githubCategory.dataset.githubCategory;
    state.storeGithubCategory = category === state.storeGithubCategory ? '' : category;
    renderTeam();
    const target = state.storeGithubCategory
      ? `[data-github-category="${CSS.escape(state.storeGithubCategory)}"]`
      : '[data-github-category=""]';
    $('store-shelves').querySelector(target)?.focus({preventScroll: true});
  } else if (githubReset) {
    state.storeGithubCategory = '';
    state.storeGithubFilter = 'all';
    renderTeam();
    $('store-shelves').querySelector('[data-github-filter="all"]')?.focus({preventScroll: true});
  } else if (gotoView) {
    setStoreView(gotoView.dataset.storeGotoView, {
      group: '', scrollTop: true, focusTarget: true,
      expandGithub: gotoView.dataset.githubExpandAll === '1' ? true : null,
    });
  } else if (goto) gotoStoreSkill(goto);
  else if (gotoTags) gotoStoreTag(gotoTags.dataset.storeGotoTag, gotoNames(gotoTags));
  else if (retry) retryStoreQueue(retry.dataset.storeQueueRetry, retry);
  else if (clear) clearStoreQueue(clear);
  else if (open) openStoreDetail(open.dataset.storeOpen, open);
  else if (packToggle) {
    const key = packToggle.dataset.storePackToggle;
    if (storePackOpen.has(key)) storePackOpen.delete(key); else storePackOpen.add(key);
    renderTeam();
    $('store-list').querySelector(`[data-store-pack-toggle="${CSS.escape(key)}"]`)?.focus();
  } else if (queuePack) {
    const key = queuePack.dataset.storeQueuePack;
    if (queueExpanded.has(key)) queueExpanded.delete(key); else queueExpanded.add(key);
    renderStoreQueue();
    $('store-queue').querySelector(`[data-store-queue-pack="${CSS.escape(key)}"]`)?.focus();
  } else if (more?.dataset.storeMore === 'packs') {
    setStoreView('packs', {group: '', scrollTop: true, focusTarget: true});
  } else if (more) {
    setStoreView('skills', {sort: more.dataset.storeMore, group: '', scrollTop: true, focusTarget: true});
  } else if (publish) openPublish();
  else if (missing) openPublish((storeCandidateData?.skills || [])
    .filter(item => item.listed && item.missing_requires?.length).map(item => item.name));
  else if (republish) openPublish([republish.dataset.storeRepublish]);
  else if (unlist) unlistStore(unlist.dataset.storeUnlist, unlist);
  else if (packDialog) openPackDialog();
  else if (packEdit) openPackDialog(packEdit.dataset.storePackEdit);
  else {
    const healthDays = event.target.closest('[data-health-days]');
    const healthSort = event.target.closest('[data-health-sort]');
    const healthSync = event.target.closest('[data-health-sync]');
    const healthRetry = event.target.closest('[data-health-retry]');
    const healthOpen = event.target.closest('[data-health-open]');
    const healthRow = event.target.closest('[data-health-row]');
    if (healthDays) {
      const days = Number(healthDays.dataset.healthDays) === 30 ? 30 : 7;
      const selector = `[data-health-days="${days}"]`;
      if (state.storeHealthDays !== days || state.storeHealthLoadedDays !== days || state.storeHealthError) {
        state.storeHealthDays = days;
        loadStoreHealth({focusSelector: selector});
      } else {
        $('store-shelves').querySelector(selector)?.focus({preventScroll: true});
      }
    } else if (healthSort) {
      const sort = healthSort.dataset.healthSort;
      const selector = `[data-health-sort="${CSS.escape(sort)}"]`;
      if (STORE_HEALTH_SORTS.some(([id]) => id === sort)
          && (state.storeHealthSort !== sort || state.storeHealthLoadedSort !== sort || state.storeHealthError)) {
        state.storeHealthSort = sort;
        loadStoreHealth({focusSelector: selector});
      } else {
        $('store-shelves').querySelector(selector)?.focus({preventScroll: true});
      }
    } else if (healthSync) {
      withBusy(healthSync, teamReadOnly() ? '正在刷新…' : '正在同步…', () => loadStoreHealth({force: true}));
    } else if (healthRetry) {
      loadStoreHealth();
    } else if (healthOpen) {
      openStoreDetail(healthOpen.dataset.healthOpen, healthOpen);
    } else if (healthRow && !event.target.closest('button, a')) {
      openStoreDetail(healthRow.dataset.healthRow, healthRow.querySelector('[data-health-open]') || healthRow);
    }
  }
});

/* 「去启用这 N 个」：到技能页只看这个技能包的标签，清掉搜索和分组免得筛空；
   带了技能名时，直接把这几个放进「启用到…」窗口，不动原有勾选，不用重新找、重新勾。 */
async function gotoStoreTag(tag, names = []) {
  closeDetail();
  showPage('skills');
  $('skills-search').value = '';
  state.chip = '';
  let hasTag = state.table?.skills.some(skill => (skill.tags || []).includes(tag));
  // 刚装好的技能可能还没进当前技能表，缺哪个都先补读一次。
  if (!hasTag || names.some(name => !state.skillIndex.get(name))) {
    try {
      await refreshTable();
    } catch (error) {
      toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
      return;
    }
    if (state.page !== 'skills') return;   // 等的时候已经去了别的页面，不再改那边的筛选
  }
  state.tag = tag;
  hasTag = state.table?.skills.some(skill => (skill.tags || []).includes(tag));
  if (!hasTag) {
    toast({text: '技能清单尚未刷新，请稍后重试。', tone: 'error'});
    renderSkillTable();
    return;
  }
  const agent = currentAgent();
  // 新装的技能默认没启用：当前标签下「已启用」看不到任何一个时，换到「可添加」。
  if (agent && !state.table.skills.some(skill => assignedNow(skill.name, agent.id) && (skill.tags || []).includes(tag))) {
    state.tab = 'off';
  }
  renderSkillTable();
  pickInstalledForAssign(names);
}

/* 刚装好的几个直接进「启用到…」窗口；用户原来勾着的技能不动。
   读表期间用户可能已经离开技能页或打开了别的窗口，这时不再弹出。 */
function pickInstalledForAssign(names) {
  const ready = names.filter(name => state.skillIndex.get(name) && batchSelectable(name));
  if (!ready.length || state.page !== 'skills' || !currentAgent() || $('assign-to-dialog').open) return;
  if (skillSelectionLocked()) {
    toast({text: '正在处理其他改动，完成后可在技能页继续启用。'});
    return;
  }
  openAssignTo(ready);
}

/* 队列里刚装好的技能可能还没进当前技能表：先补读一次，再打开它的详情。 */
async function gotoStoreSkill(button) {
  const name = button.dataset.storeGoto;
  closeDetail();
  showPage('skills');
  if (!state.table?.skills.some(skill => skill.name === name)) {
    try {
      await refreshTable();
    } catch (error) {
      toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
      return;
    }
  }
  if (state.table?.skills.some(skill => skill.name === name)) openDetail(name);
  else toast({text: '技能清单尚未刷新，请稍后重试。', tone: 'error'});
  // 有新版时顺便检查更新，详情里随后出现“有新版”和更新按钮。
  if (button.hasAttribute('data-store-check') && !updateState.review?.running && !updateState.starting) checkUpdates();
}

const REPLACE_SEEN_KEY = 'sp-replace-seen-jobs';
const seenReplaceJobs = new Set((() => {
  try { return JSON.parse(sessionStorage.getItem(REPLACE_SEEN_KEY) || '[]'); } catch { return []; }
})());
const pendingReplacePrompts = [];
let replaceDialogState = null;

function markReplaceJobSeen(ids) {
  for (const id of ids) if (id) seenReplaceJobs.add(id);
  try { sessionStorage.setItem(REPLACE_SEEN_KEY, JSON.stringify([...seenReplaceJobs].slice(-100))); } catch {}
}

function checkReplacedJobs(items) {
  const replacedJobs = (items || []).filter(job => job.kind === 'team_install' && job.status === 'done'
    && job.replaced_local?.length && !seenReplaceJobs.has(job.id));
  if (!replacedJobs.length) return;
  markReplaceJobSeen(replacedJobs.map(job => job.id));
  for (const job of replacedJobs) {
    enqueueReplacePrompt({
      installedTitles: [job.title || job.name || '新技能'],
      items: job.replaced_local,
      note: job.replacement_note || '',
      revision: job.replace_revision || '',
      review: job.replace_review || '',
    });
  }
}

function parseReplacesInput(text) {
  return [...new Set(String(text || '').trim().split(/[,，、\s]+/).map(part => part.trim()).filter(Boolean))];
}

function replaceWhereText(item) {
  if (item.status === 'active') return item.agent_names?.length ? `已启用：${item.agent_names.join('、')}` : '已启用';
  if (item.status === 'withdrawn') return '已在技能库中（已撤下）';
  if (item.status === 'idle') return '已在技能库中，还没启用';
  if (item.status === 'external') return item.agent_names?.length ? `外部工具维护（${item.agent_names.join('、')}）` : '外部工具维护';
  return item.agent_names?.length ? `还没统一管理（${item.agent_names.join('、')}）` : '还没统一管理';
}

function renderReplaceDialogList(items, choices) {
  return items.map((item, index) => {
    const choice = choices.get(item.name) || 'keep';
    const opt = (value, label, enabled, reason, danger = false) => `<label class="store-replace-choice${danger ? ' is-danger' : ''}${enabled ? '' : ' is-disabled'}"${!enabled && reason ? ` data-hint="${escape(reason)}" title="${escape(reason)}"` : ''}>
      <input type="radio" name="replace-action-${index}" data-replace-skill="${escape(item.name)}" value="${value}"${choice === value ? ' checked' : ''}${enabled ? '' : ' disabled'}>
      <span>${label}</span>
    </label>`;
    return `<div class="store-replace-item">
      <div class="store-replace-head">
        <span class="store-replace-name"><span>${escape(item.title || item.name)}</span>${item.title && item.title !== item.name ? `<span class="skill-id">${escape(item.name)}</span>` : ''}</span>
        <span class="store-replace-where">${escape(replaceWhereText(item))}</span>
      </div>
      ${item.blocked_reason ? `<p class="row-note is-error">${escape(item.blocked_reason)}</p>` : ''}
      ${item.can_delete && item.irreplaceable ? '<p class="row-note">该技能为自制或已本地修改，删除后仍可在操作记录中撤销。</p>' : ''}
      <div class="store-replace-choices" role="radiogroup" aria-label="${escape(`处理旧版技能「${item.title || item.name}」`)}">
        ${opt('keep', '保留', true, '')}
        ${opt('withdraw', '撤下', Boolean(item.can_withdraw), item.withdraw_reason || '暂不能撤下')}
        ${opt('delete', '删除', Boolean(item.can_delete), item.delete_reason || '暂不能删除', true)}
      </div>
    </div>`;
  }).join('');
}

function updateReplaceDialogActions() {
  const apply = $('store-replace-apply');
  const keep = $('store-replace-keep');
  if (!replaceDialogState) return;
  const actionable = replaceDialogState.items.some(item => item.can_withdraw || item.can_delete);
  let withdrawCount = 0;
  let deleteCount = 0;
  for (const action of replaceDialogState.choices.values()) {
    if (action === 'withdraw') withdrawCount += 1;
    else if (action === 'delete') deleteCount += 1;
  }
  keep.textContent = actionable ? '全部保留' : '保留旧版';
  apply.hidden = !actionable;
  const parts = [];
  if (withdrawCount) parts.push(`撤下 ${withdrawCount} 个`);
  if (deleteCount) parts.push(`删除 ${deleteCount} 个`);
  apply.textContent = parts.length ? parts.join('、') : '请选择撤下或删除';
  apply.disabled = !parts.length || replaceDialogState.busy || !teamCanWrite();
  apply.classList.toggle('btn-danger-solid', deleteCount > 0);
}

function openReplaceDialog({installedTitles = [], items = [], note = '', revision = '', review = ''}) {
  if (!items.length) return;
  const choices = new Map();
  for (const item of items) {
    choices.set(item.name, item.can_withdraw ? 'withdraw' : 'keep');
  }
  replaceDialogState = {installedTitles, items, note, revision, review, choices, busy: false};
  const newNames = installedTitles.length ? `「${installedTitles.join('、')}」` : '新技能';
  const oldNames = items.map(item => `「${item.title || item.name}」`).join('、');
  $('store-replace-lead').textContent = `已安装${newNames}。本机已装有被它替代的旧版${oldNames}，是否同时撤下或删除？`;
  $('store-replace-note').textContent = note ? `作者说明：「${note}」` : '';
  $('store-replace-note').hidden = !note;
  $('store-replace-list').innerHTML = renderReplaceDialogList(items, choices);
  $('store-replace-message').textContent = '';
  $('store-replace-message').hidden = true;
  updateReplaceDialogActions();
  const dialog = $('store-replace-dialog');
  if (!dialog.open) dialog.showModal();
}

function enqueueReplacePrompt(payload) {
  if (!payload?.items?.length) return;
  const anyOpen = document.querySelector('dialog[open]');
  if (anyOpen && anyOpen.id !== 'store-replace-dialog') {
    pendingReplacePrompts.push(payload);
    anyOpen.addEventListener('close', () => {
      if (!document.querySelector('dialog[open]') && pendingReplacePrompts.length) {
        openReplaceDialog(pendingReplacePrompts.shift());
      }
    }, {once: true});
    return;
  }
  if ($('store-replace-dialog').open) {
    pendingReplacePrompts.push(payload);
    return;
  }
  openReplaceDialog(payload);
}

$('store-replace-list').addEventListener('change', event => {
  const input = event.target.closest('input[data-replace-skill]');
  if (!input || !replaceDialogState) return;
  replaceDialogState.choices.set(input.dataset.replaceSkill, input.value);
  updateReplaceDialogActions();
});

$('store-replace-keep').addEventListener('click', () => {
  if (replaceDialogState?.busy) return;
  $('store-replace-dialog').close();
});

$('store-replace-dialog').addEventListener('close', () => {
  replaceDialogState = null;
  if (pendingReplacePrompts.length && !document.querySelector('dialog[open]')) {
    openReplaceDialog(pendingReplacePrompts.shift());
  }
});

$('store-replace-dialog').addEventListener('cancel', event => {
  if (replaceDialogState?.busy) event.preventDefault();
});

$('store-replace-apply').addEventListener('click', async event => {
  if (!replaceDialogState || replaceDialogState.busy) return;
  const actions = Object.fromEntries(replaceDialogState.choices.entries());
  const revision = replaceDialogState.revision;
  const review = replaceDialogState.review;
  replaceDialogState.busy = true;
  $('store-replace-keep').disabled = true;
  $('store-replace-message').hidden = true;
  updateReplaceDialogActions();
  await withBusy(event.currentTarget, '正在处理…', async () => {
    try {
      const result = await api('/api/team/replace/cleanup', {actions, revision, review, confirmed: true});
      replaceDialogState.busy = false;
      $('store-replace-dialog').close();
      const affected = [...(result.withdrawn || []), ...(result.deleted || [])];
      const ops = result.operations || [];
      toast({
        text: result.message || '已处理本机旧版技能。',
        reminder: newSessionReminderText(result.new_session_agents || [], 'disable'),
        undo: ops.length ? button => undoOperation([...ops].reverse(), {
          skills: affected, message: result.message, button,
        }) : null,
      });
      await Promise.allSettled([refreshEverything(), loadStore()]);
    } catch (error) {
      if (replaceDialogState) replaceDialogState.busy = false;
      $('store-replace-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
      $('store-replace-message').hidden = false;
      updateReplaceDialogActions();
    }
  });
  $('store-replace-keep').disabled = false;
});

let unlistDialogState = null;

function syncUnlistDialogNote() {
  if (!unlistDialogState) return;
  const selected = $('store-unlist-replaced-by').value;
  const showNote = Boolean(selected || unlistDialogState.existingLinked.length);
  $('store-unlist-note-wrap').hidden = !showNote;
  if (!showNote) {
    $('store-unlist-note').value = '';
    unlistDialogState.noteDirty = false;
    return;
  }
  if (!unlistDialogState.noteDirty) {
    if (selected) {
      const target = unlistDialogState.others.find(item => item.name === selected);
      $('store-unlist-note').value = target?.replacement_note || '';
      $('store-unlist-note').placeholder = '例如：已合并到新版，建议切换';
    } else {
      const linked = unlistDialogState.existingLinked;
      $('store-unlist-note').value = linked.length === 1 ? (linked[0].replacement_note || '') : '';
      $('store-unlist-note').placeholder = linked.length > 1
        ? '留空则保持各关联技能原有说明；填写将统一更新'
        : '例如：已合并到新版，建议切换';
    }
  }
}

$('store-unlist-replaced-by').addEventListener('change', syncUnlistDialogNote);
$('store-unlist-note').addEventListener('input', () => {
  if (unlistDialogState) unlistDialogState.noteDirty = true;
});
$('store-unlist-close').addEventListener('click', () => {
  if (unlistDialogState?.busy) return;
  $('store-unlist-dialog').close();
});
$('store-unlist-dialog').addEventListener('cancel', event => {
  if (unlistDialogState?.busy) event.preventDefault();
});
$('store-unlist-dialog').querySelector('form').addEventListener('submit', event => event.preventDefault());

async function unlistStore(name, button) {
  const cards = (state.store?.cards || []).filter(item => item.local?.status === 'mine');
  const card = cards.find(item => item.name === name);
  // 自己上架的别的技能需要它时，一起下架，先在确认框里说清楚。
  const names = [name];
  for (let index = 0; index < names.length; index++) {
    for (const item of cards) if (item.requires?.includes(names[index]) && !names.includes(item.name)) names.push(item.name);
  }
  const extra = cards.filter(item => names.slice(1).includes(item.name)).map(storeTitle);
  const others = cards.filter(item => !names.includes(item.name));
  const existingLinked = others.filter(item => (item.replaces || []).some(old => names.includes(old)));
  const lines = [
    extra.length ? `${extra.join('、')} 需要它，会一起下架。` : '',
    '同事在商店里将看不到它。',
    '已安装的同事不受影响，之后仍可重新上架。',
    state.store?.discussions_supported ? '如果这是该技能在商店里的最后一份上架记录，对应讨论区的留言也会一并清除。' : '',
  ].filter(Boolean);
  $('store-unlist-title').textContent = `下架「${card ? storeTitle(card) : name}」`;
  $('store-unlist-body').innerHTML = lines.map(line => `<p class="confirm-line">${escape(line)}</p>`).join('');
  if (existingLinked.length) {
    $('store-unlist-existing').textContent = `已有关联的新技能：${existingLinked.map(storeTitle).join('、')}（下架后仍会保留替代提示）。`;
    $('store-unlist-existing').hidden = false;
  } else {
    $('store-unlist-existing').textContent = '';
    $('store-unlist-existing').hidden = true;
  }
  const canLink = state.store?.replaces_supported !== false && others.length > 0;
  $('store-unlist-replace-wrap').hidden = !canLink;
  if (canLink) {
    const firstLabel = existingLinked.length ? '保持现有替代关联' : '不关联新技能';
    $('store-unlist-replaced-by').innerHTML = `<option value="">${firstLabel}</option>`
      + others.map(item => `<option value="${escape(item.name)}">${escape(storeTitle(item))}${item.title ? ` (${escape(item.name)})` : ''}</option>`).join('');
    $('store-unlist-replaced-by').value = '';
    $('store-unlist-note').value = existingLinked.length === 1 ? (existingLinked[0].replacement_note || '') : '';
    $('store-unlist-note').placeholder = existingLinked.length > 1
      ? '留空则保持各关联技能原有说明；填写将统一更新'
      : '例如：已合并到新版，建议切换';
  } else {
    $('store-unlist-replaced-by').innerHTML = '';
    $('store-unlist-note').value = '';
  }
  $('store-unlist-message').textContent = '';
  $('store-unlist-message').hidden = true;
  $('store-unlist-apply').textContent = extra.length ? `下架 ${names.length} 个` : '下架';
  unlistDialogState = {name, card, names, extra, others, existingLinked, button, busy: false, noteDirty: false};
  syncUnlistDialogNote();
  const dialog = $('store-unlist-dialog');
  const confirmed = await new Promise(resolve => {
    const onApply = () => {
      dialog.returnValue = 'ok';
      dialog.close('ok');
    };
    $('store-unlist-apply').addEventListener('click', onApply, {once: true});
    dialog.addEventListener('close', () => {
      $('store-unlist-apply').removeEventListener('click', onApply);
      resolve(dialog.returnValue === 'ok');
    }, {once: true});
    dialog.returnValue = '';
    dialog.showModal();
  });
  const replacedBy = canLink ? $('store-unlist-replaced-by').value.trim() : '';
  const rawNote = canLink ? $('store-unlist-note').value.trim() : '';
  const sendNote = Boolean(rawNote && unlistDialogState?.noteDirty);
  unlistDialogState = null;
  if (!confirmed) return;
  const rows = [...$('store-list').querySelectorAll('.store-row-main')];
  const place = rows.findIndex(row => row.closest('.store-row')?.contains(button));
  await withBusy(button, '正在下架…', async () => {
    try {
      const payload = {names, ...(replacedBy ? {replaced_by: replacedBy} : {}), ...(sendNote ? {replacement_note: rawNote} : {})};
      await api('/api/team/listings/remove', payload);
      if (state.storeDetail === card?.key) closeDetail();
      forgetCandidates();
      await loadStore();
      if (state.storeMine) await loadCandidates().catch(() => {});
      renderTeam();
      toast({text: `已下架「${card ? storeTitle(card) : name}」${extra.length ? `等 ${names.length} 个技能` : ''}。`});
    } catch (error) {
      toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
    }
  });
  // 这一行没了：焦点交给顶上来的那一行，没有就交给列表标题。
  if (!button.isConnected) {
    const next = $('store-list').querySelectorAll('.store-row-main')[Math.max(0, place)];
    (next || $('store-all-title')).focus();
  }
}

/* ---------- 详情：沿用技能页右侧的详情面板 ---------- */

let storeOpener = null;
let storeOpenerArea = null;   // store-shelves 或 store-list：卡片重画后按编号在同一处找回
let storeGet = null;   // 详情里「装上」的状态：{key, error}

const storeCard = key => typeof storeIndex === 'function' ? storeIndex()?.cardMap.get(key) || null : state.store?.cards.find(card => card.key === key) || null;
const storeMyListing = card => card.listings.find(item => item.member.id === state.store?.member?.id) || card.listings[0];

function openStoreDetail(key, opener = null) {
  if (state.storeDetail !== key || !storeGet) {
    storeGet = {key, error: '', packSelected: new Set()};
    if (key.startsWith('pack:')) initPackSelection(storePack(key));
  }
  storeOpener = opener;
  storeOpenerArea = opener?.closest('#store-shelves, #store-list')?.id || null;
  state.storeDetail = key;
  renderStoreDetail(true);
  showDetailPanel(() => state.storeDetail === key);
  if ((storeCard(key)?.local?.status === 'mine' || storePack(key)?.mine) && !storeCandidates) {
    loadCandidates().then(() => { if (state.storeDetail === key) renderStoreDetail(); }).catch(() => {});
  }
}

function renderStoreDetail(fresh = false) {
  if (String(state.storeDetail || '').startsWith('github-repo:')) return renderGithubDetail();
  if (String(state.storeDetail || '').startsWith('doc:')) return renderDocDetail();
  const pack = storePack(state.storeDetail);
  if (pack) return renderStorePackDetail(pack, fresh);
  const card = storeCard(state.storeDetail);
  if (!card) {
    // 同事下架了，或者分享站换了人：详情跟着关掉。
    closeDetail();
    return;
  }
  const body = $('detail-body');
  const scroll = fresh ? 0 : body.scrollTop;
  $('detail-title').textContent = storeTitle(card);
  body.innerHTML = `
    ${card.title ? `<p class="detail-id">${escape(card.name)}</p>` : ''}
    ${storeSummary(card) ? `<p class="detail-summary">${escape(storeSummary(card))}</p>` : ''}
    ${storeFactsHtml(card)}
    ${storeReleasesHtml(card)}
    ${storeRequiredByHtml(card)}
    ${storeReplacesDetailHtml(card)}
    ${storeGetHtml(card)}
    ${storePackHintHtml(card)}
    <h3 class="sub-title">推荐人</h3>
    <ul class="store-recs">${card.listings.map(item => `<li>
      <p class="store-rec-head"><strong>${escape(item.member.name)}</strong><span>${escape(friendlyDate(item.created_at || item.updated_at))}上架</span></p>
      ${!card.team_made && item.revision ? `<p class="row-note">第 ${number(item.revision)} 版</p>` : ''}
      ${item.note ? `<p class="store-rec-note">“${escape(item.note)}”</p>` : ''}
    </li>`).join('')}</ul>
    ${storeReviewsHtml(card)}
    ${card.description ? `<h3 class="sub-title">说明</h3><p class="detail-desc">${escape(card.description)}</p>` : ''}
    <h3 class="sub-title">来源</h3>
    <p class="store-source">${escape(storeSourceText(card))}</p>
    ${typeof discussionMountHtml === 'function' ? discussionMountHtml('skill', card.key) : ''}`;
  body.scrollTop = scroll;
  if (typeof ensureDiscussions === 'function') ensureDiscussions('skill', card.key);
}

/* 被同一作者的哪些技能需要：最多列三个，多的写“等”。 */
function storeRequiredByHtml(card) {
  const names = card.required_by || [];
  if (!names.length) return '';
  const titles = names.map(name => storeRequireTitle(card, name));
  const shown = titles.slice(0, 3).join('、') + (titles.length > 3 ? ' 等' : '');
  return `<p class="store-required-by">被 ${number(names.length)} 个技能需要：${escape(shown)}</p>`;
}

function storeReplacesDetailHtml(card) {
  const replaces = card.replaces || [];
  if (!replaces.length) return '';
  const local = card.replaces_local || [];
  const localByName = new Map(local.map(item => [item.name, item]));
  const namesText = replaces.map(name => {
    const found = localByName.get(name);
    return found?.title && found.title !== name ? `${found.title}（${name}）` : name;
  }).join('、');
  const status = card.local?.status;
  const canOpenNow = local.length > 0 && ['installed', 'mine'].includes(status);
  const locked = teamCanWrite() && !jobsBlocked() ? '' : ' disabled';
  let localHtml = '';
  if (local.length) {
    const suffix = status === 'installable' ? '（安装完成后会提示保留、撤下或删除）'
      : status === 'update' ? '（请先更新到新版后再清理）' : '';
    const summary = `本机已装有旧版：${local.map(item => item.title || item.name).join('、')}${suffix}`;
    localHtml = `<div class="store-replaces-local">
      <span>${escape(summary)}</span>
      ${canOpenNow ? `<button class="btn btn-small" type="button" data-store-replace-open="${escape(card.key)}"${locked}>清理旧版…</button>` : ''}
    </div>`;
  }
  return `<section class="store-replaces-box">
    <p class="store-replaces-head">${icon('update-up')}<span>替代旧技能：${escape(namesText)}</span></p>
    ${card.replacement_note ? `<p class="store-replaces-note">“${escape(card.replacement_note)}”</p>` : ''}
    ${localHtml}
  </section>`;
}

/* 属于技能包时的浅色提示：包还没全装时给一个回到包详情的入口。 */
function storePackHintHtml(card) {
  const pack = storePackOf(card);
  if (!pack || (pack.local?.installed || 0) >= (pack.local?.total || 0)) return '';
  return `<p class="store-pack-hint">${icon('stack')}<span>属于「${escape(pack.title)}」（共 ${number(pack.local?.total || 0)} 个），一起装更好用</span>
    <button class="link-btn" type="button" data-store-open="${escape(pack.key)}">查看技能包</button></p>`;
}

/* ---------- 技能包详情：清单、锁定、按包安装 ---------- */

/* 所需技能优先用同一作者上架的那张卡片的中文名，没有就写原名。 */
function storeRequireTitle(card, name) {
  const authors = new Set(card.listings.map(item => item.member.id));
  const cards = state.store?.cards.filter(item => item.name === name) || [];
  const found = cards.find(item => item.listings.some(listing => authors.has(listing.member.id))) || cards[0];
  return found?.title || name;
}

function storeSourceText(card) {
  const latest = card.listings?.[0];
  if (card.kind === 'github') {
    return latest?.file_count
      ? '公开技能，文件已随上架保存至分享站，安装时从分享站下载。'
      : '公开技能，安装时从原作者的来源下载。';
  }
  if (card.kind === 'lark') return '飞书官方技能。';
  return `${latest.member.name} 上传的文件${latest.file_count ? `，共 ${number(latest.file_count)} 个、${sizeText(latest.size || 0)}` : ''}。`;
}

/* 详情里最重要的一块：能不能装、装好没有。 */
function storeGetHtml(card) {
  const local = card.local || {};
  const users = (local.agents || []).map(nameOf).join('、');
  const box = (tone, text, action = '') => `<section class="store-get store-get-${tone}">
    <p class="store-get-line">${text}</p>${action ? `<div class="store-get-actions">${action}</div>` : ''}</section>`;
  const locked = teamCanWrite() ? '' : ' disabled';
  const readOnly = state.table ? !state.table.write_allowed : !state.writeAllowed;
  const suggestBtn = card.can_suggest
    ? `<button class="btn btn-small" type="button" data-store-suggest="${escape(card.key)}"${readOnly ? ' disabled title="只读预览，不能提交改进建议"' : ''}>AI 帮我提改进</button>` : '';
  if (local.status === 'installed') {
    if (!local.agents?.length) {
      return box('ok', `${icon('check-circle')}<span><strong>已在技能库中，还没启用</strong></span>`,
        `<button class="btn btn-primary" type="button" data-store-goto="${escape(card.name)}">前往分配</button>${suggestBtn}`);
    }
    return box('ok', `${icon('check-circle')}<span><strong>已安装</strong>，使用中：${escape(users)}</span>`,
      `<button class="link-btn" type="button" data-store-goto="${escape(card.name)}">查看技能</button>${suggestBtn}`);
  }
  if (local.status === 'update') {
    return box('info', `${icon('update-up')}<span><strong>有新版</strong>${users ? `，使用中：${escape(users)}` : ''}</span>`,
      `<button class="btn btn-small btn-update" type="button" data-store-goto="${escape(card.name)}" data-store-check>前往更新</button>${suggestBtn}`);
  }
  if (local.status === 'mine') {
    const candidate = storeCandidates?.find(item => item.name === card.name);
    const pendingBadge = card.pending_suggestions_count > 0
      ? `<button class="btn btn-small btn-update" type="button" data-store-suggestions-open="${escape(card.name)}">待审核 ${number(card.pending_suggestions_count)}</button>` : '';
    return box('quiet', `${icon('team')}<span><strong>我的上架</strong>${candidate?.changed ? '，已有本地修改，可上架新版' : ''}</span>`,
      `${pendingBadge}${candidate?.changed ? `<button class="btn btn-small btn-update" type="button" data-store-republish="${escape(card.name)}"${locked}>上架新版</button>`
         : candidate && !candidate.unavailable ? `<button class="btn btn-small btn-quiet" type="button" data-store-republish="${escape(card.name)}"${locked}>编辑信息</button>` : ''}
       <button class="btn btn-small btn-quiet" type="button" data-store-unlist="${escape(card.name)}"${locked}>下架…</button>`);
  }
  if (local.status === 'lark') {
    return box('quiet', `${icon('info')}<span><strong>请通过飞书官方渠道安装</strong>${local.reason ? hint(local.reason) : ''}</span>`);
  }
  if (local.status !== 'installable') {
    return box('warn', `${icon('warning')}<span><strong>${escape(local.label || '暂不可装')}</strong>${local.reason ? `：${escape(local.reason)}` : ''}</span>`);
  }
  return storeInstallHtml(card);
}

/* 安装按钮正上方：安装时会一起装上的前置依赖。 */
function storeNeedsBlockHtml(card) {
  const needs = card.needs || [];
  if (!needs.length) return '';
  return `<div class="store-needs-box">
    <p class="store-needs-title">会一起安装</p>
    <ul>${needs.map(item => {
      const [tone, text] = item.status === 'have' ? ['tag-ok', '已有']
        : item.status === 'with' ? ['tag', '一起装']
          : ['tag-warn', `装不了：${item.reason || '原因未知'}`];
      return `<li>${icon('link')}<span>${escape(item.title || item.name)}</span><span class="tag ${tone}"${item.reason ? ` title="${escape(item.reason)}"` : ''}>${escape(text)}</span></li>`;
    }).join('')}</ul>
    <p class="row-note">安装这个技能时，前置依赖会自动一起安装；本机已有同名技能时沿用现有内容。</p>
  </div>`;
}

function storeInstallHtml(card) {
  const get = storeGet;
  const readOnly = teamReadOnly() || jobsBlocked();
  const queued = storeQueueItem(card.key);
  const withCount = (card.needs || []).filter(item => item.status === 'with').length;
  const label = withCount ? `安装（含 ${withCount} 个前置依赖）` : '安装技能';
  const cost = `启用后，每个 Agent 的单次对话占用增加约 <b>${tokenText(card.tokens)} Token</b>${hint(TOKEN_HINT)}`;
  let status = '';
  let action = `<button class="btn btn-primary" type="button" data-store-install${readOnly ? ' disabled' : ''}>${label}</button>`;
  if (queued?.status === 'waiting') {
    status = '<p class="store-queue-state" role="status">已加入安装队列</p>';
    action = '';
  } else if (queued?.status === 'running') {
    status = '<p class="store-queue-state" role="status">正在安装…</p>';
    action = '';
  } else if (queued?.status === 'failed') {
    status = `<p class="store-get-error" role="alert">安装失败：${escape(queued.message || '原因未知')}${feedbackButton(queued.error_id)}</p>`;
    action = `<button class="btn btn-primary" type="button" data-store-install${readOnly ? ' disabled' : ''}>重试</button>`;
  } else if (queued?.status === 'done') {
    status = '<p class="store-queue-state" role="status">安装完成</p>';
    action = `<button class="btn btn-primary" type="button" data-store-goto="${escape(card.name)}">前往分配</button>`;
  }
  return `<section class="store-get store-get-install">
    <p class="store-get-line">安装后保存至技能库，分配给 Agent 后生效。</p>
    <p class="store-cost">${cost}</p>
    ${status}
    ${!queued && get?.error ? `<p class="store-get-error" role="alert">${escape(get.error)}${feedbackButton(get.error_id)}</p>` : ''}
    ${!queued ? storeNeedsBlockHtml(card) : ''}
    ${action ? `<div class="store-get-actions">${action}</div>` : ''}
    ${readOnly && action ? '<p class="row-note">只读预览，无法安装技能。</p>' : ''}
  </section>`;
}

/* ---------- 技能包清单：默认全勾，被别的勾选技能需要时锁住 ---------- */

function storePackCards(pack) {
  return (pack?.cards || []).map(storeCard).filter(Boolean);
}

function initPackSelection(pack) {
  if (!storeGet) return;
  storeGet.packSelected = new Set(storePackCards(pack)
    .filter(card => card.local?.status === 'installable' && !storeQueueItem(card.key))
    .map(card => card.key));
}

/* 勾选的技能直接或间接需要哪些技能。 */
function storePackNeeds(cards, selected) {
  const byName = new Map(cards.map(card => [card.name, card]));
  const counts = new Map();
  for (const card of cards) {
    if (!selected.has(card.key)) continue;
    const seen = new Set(), stack = [...(card.requires || [])];
    while (stack.length) {
      const name = stack.pop();
      if (name === card.name || seen.has(name)) continue;
      seen.add(name);
      const dependency = byName.get(name);
      if (dependency) stack.push(...(dependency.requires || []));
    }
    for (const name of seen) counts.set(name, (counts.get(name) || 0) + 1);
  }
  return counts;
}

/* 当前勾选（锁住的会自动算进去），以及每个技能被几个勾选技能需要。 */
function storePackSelection(pack) {
  const cards = storePackCards(pack);
  const available = new Set(cards
    .filter(card => card.local?.status === 'installable' && !storeQueueItem(card.key))
    .map(card => card.key));
  const selected = new Set([...(storeGet?.packSelected || [])].filter(key => available.has(key)));
  const locked = storePackNeeds(cards, selected);
  for (const card of cards) {
    if (locked.get(card.name) && available.has(card.key)) {
      selected.add(card.key);
      storeGet?.packSelected.add(card.key);
    }
  }
  return {cards, selected, locked};
}

function packSkillStateHtml(card, item, lockedCount = 0) {
  const local = card.local || {};
  if (item?.status === 'waiting') return '<span class="tag tag-quiet">排队中</span>';
  if (item?.status === 'running') return '<span class="tag">正在安装</span>';
  if (item?.status === 'failed') {
    return `<span class="tag tag-danger">安装失败：${escape(item.message || '原因未知')}</span>
      <button class="link-btn" type="button" data-store-queue-retry="${escape(item.key)}">重试</button>`;
  }
  if (local.status === 'installed' || local.status === 'update') return '<span class="tag tag-ok">已有</span>';
  if (item?.status === 'done') return '<span class="tag tag-ok">安装完成</span>';
  if (local.status !== 'installable') {
    return `<span class="tag tag-warn"${local.reason ? ` data-hint="${escape(local.reason)}"` : ''}>${escape(local.label || '暂不可装')}</span>`;
  }
  if (lockedCount) {
    return `<span class="pack-lock" data-hint="还有 ${lockedCount} 个技能需要它，取消那些技能后才能取消。">${icon('lock')}${lockedCount} 个技能都要用它</span>`;
  }
  return '<span class="tag tag-quiet">可安装</span>';
}

function packSkillRowHtml(card, item, lockedCount, selected, options) {
  const {readOnly = false, packNames = null, hideState = false} = options || {};
  const status = card.local?.status;
  const selectable = !item && status === 'installable';
  const showCheck = selectable || (!item && ['lark', 'conflict', 'blocked'].includes(status));
  const names = packNames ? new Set(packNames) : null;
  // 只读清单里写清这个技能被包里几个同伴需要；不写锁图标，也不影响状态。
  const requiredInPack = readOnly
    ? (card.required_by || []).filter(name => name !== card.name && (!names || names.has(name))).length
    : 0;
  const summary = storeSummary(card);
  const check = readOnly ? '' : `<span class="pack-skill-check">${showCheck ? `<input type="checkbox" data-pack-check="${escape(card.key)}"
      aria-label="${escape(`选择「${storeTitle(card)}」`)}"${selected ? ' checked' : ''}${selectable && !lockedCount ? '' : ' disabled'}>` : ''}</span>`;
  const state = hideState ? '' : packSkillStateHtml(card, readOnly ? null : item, readOnly ? 0 : lockedCount);
  const uses = requiredInPack ? `<span class="pack-skill-uses">包里 ${number(requiredInPack)} 个技能要用它</span>` : '';
  const stateCell = state || uses ? `<span class="pack-skill-state" data-pack-state>${state}${uses}</span>` : '';
  return `<li class="pack-skill-row" data-pack-skill="${escape(card.name)}">
    ${check}
    <span class="pack-skill-main">
      <button class="link-btn pack-skill-name" type="button" data-store-open="${escape(card.key)}">${escape(storeTitle(card))}</button>
      ${summary ? `<span class="pack-skill-sum">${escape(summary)}</span>` : ''}
    </span>
    ${stateCell}
  </li>`;
}

/* 标题下的一句话：有推荐语照旧，没有就写固定说明；自己的包在状态块里提示补写。 */
function storePackIntroHtml(pack) {
  if (pack.note) return `<p class="store-rec-note store-pack-note">“${escape(pack.note)}”</p>`;
  if (pack.mine) return '';
  return `<p class="detail-summary store-pack-intro">这几个技能配合着用，建议一起装。${
    packCanSelect(pack) ? '不需要的可以取消勾选。' : ''}</p>`;
}

/* 现在能勾选：不是全装好、包里还有可装的、队列里这个包没有进行中的条目。 */
function packCanSelect(pack) {
  const cards = storePackCards(pack);
  const total = pack.local?.total || cards.length;
  const items = (state.queue?.items || []).filter(item => item.pack === pack.key);
  return (pack.local?.installed || 0) < total
    && cards.some(card => card.local?.status === 'installable')
    && !items.some(queueActive);
}

function renderStorePackDetail(pack, fresh = false) {
  const body = $('detail-body');
  const scroll = fresh ? 0 : body.scrollTop;
  const total = pack.local?.total || (pack.cards || []).length;
  $('detail-title').textContent = pack.title;
  body.innerHTML = `
    <p class="detail-id">${escape(pack.member.name)} · ${escape(friendlyDate(pack.updated_at))}上架 · ${number(total)} 个技能</p>
    ${storePackIntroHtml(pack)}
    ${storePackGetHtml(pack)}`;
  body.scrollTop = scroll;
}

const storePackInstalledNames = pack => storePackCards(pack)
  .filter(card => ['installed', 'update'].includes(card.local?.status)).map(card => card.name);

function storePackGoHtml(pack, count = (pack.local?.total || 0)) {
  return `<button class="btn btn-primary" type="button" data-store-goto-tag="${escape(pack.title)}"${gotoNamesAttr(storePackInstalledNames(pack))}>去启用这 ${number(count)} 个</button>`;
}

function storePackGetHtml(pack) {
  const cards = storePackCards(pack);
  const items = (state.queue?.items || []).filter(item => item.pack === pack.key);
  const readOnly = teamReadOnly() || jobsBlocked();
  const total = pack.local?.total || cards.length;
  // 这一包装完后，把还没装的技能重新默认勾上，主按钮仍是「安装 N 个技能」。
  if (storeGet?.packPending === pack.key && !items.some(queueActive)) {
    storeGet.packSelected = new Set(cards.filter(card => card.local?.status === 'installable').map(card => card.key));
    storeGet.packPending = '';
  }
  // 只看不装的状态（自己的包、已经全装好）也列出包里的技能和用途。
  const packNames = cards.map(card => card.name);
  const readonlyList = `<h3 class="sub-title">包里的 ${number(cards.length)} 个技能</h3>
    <ul class="pack-skill-list is-readonly">${cards.map(card =>
      packSkillRowHtml(card, null, 0, false, {readOnly: true, packNames, hideState: pack.mine})).join('')}</ul>`;
  if (pack.mine) {
    const mineLine = pack.note
      ? '<strong>我的技能包</strong>，包里是已上架的技能。'
      : '还没写推荐语。写一句这套技能能做什么，同事更容易看懂。';
    return `<section class="store-get store-get-quiet">
      <p class="store-get-line">${icon('stack')}<span>${mineLine}</span></p>
      <div class="store-get-actions">
        <button class="btn btn-small btn-quiet" type="button" data-store-pack-edit="${escape(pack.id)}"${teamCanWrite() && !jobsBlocked() ? '' : ' disabled'}>改技能包</button>
        <button class="btn btn-small btn-quiet" type="button" data-store-pack-unpack="${escape(pack.key)}"${teamCanWrite() && !jobsBlocked() ? '' : ' disabled'}>拆开</button>
      </div>
    </section>
    ${readonlyList}`;
  }
  const {selected, locked} = storePackSelection(pack);
  const done = items.filter(item => item.status === 'done').length;
  const failed = items.filter(item => item.status === 'failed');
  const active = items.some(queueActive);
  const allInstalled = (pack.local?.installed || 0) >= total;
  const installedCount = cards.filter(card => ['installed', 'update'].includes(card.local?.status)).length;
  const enableInstalled = installedCount
    ? `<button class="btn btn-quiet" type="button" data-store-goto-tag="${escape(pack.title)}"${gotoNamesAttr(storePackInstalledNames(pack))}>去启用已装的 ${number(installedCount)} 个</button>`
    : '';
  const rows = cards.map(card => packSkillRowHtml(card, storeQueueItem(card.key), locked.get(card.name) || 0, selected.has(card.key))).join('');
  if (active) {
    return `<section class="store-get store-get-install store-get-pack">
      <p class="store-get-line">选好要一起装的技能，安装后保存至技能库，分配给 Agent 后生效。</p>
      <ul class="pack-skill-list">${rows}</ul>
      <p class="store-queue-state" role="status">正在安装 ${done}/${items.length}</p>
      ${enableInstalled ? `<div class="store-get-actions">${enableInstalled}</div>` : ''}
    </section>`;
  }
  if (failed.length) {
    const rest = cards.filter(card => selected.has(card.key) && card.local?.status === 'installable');
    const cost = rest.reduce((sum, card) => sum + (card.tokens || 0), 0);
    const foot = rest.length ? `<div class="store-pack-foot">
        <p class="store-cost" data-pack-cost>每个 Agent 约 +${tokenText(cost)} Token</p>
        <div class="store-get-actions">${enableInstalled}<button class="btn btn-primary" type="button" data-pack-install${readOnly ? ' disabled' : ''}>安装 ${rest.length} 个技能</button></div>
      </div>` : enableInstalled ? `<div class="store-get-actions">${enableInstalled}</div>` : '';
    return `<section class="store-get store-get-install store-get-pack">
      <p class="store-get-line">选好要一起装的技能，安装后保存至技能库，分配给 Agent 后生效。</p>
      <ul class="pack-skill-list">${rows}</ul>
      <p class="store-get-error" role="alert">${failed.length} 个没装成</p>
      ${foot}
    </section>`;
  }
  if (allInstalled) {
    const whole = items.length === total && done === total;
    return `<section class="store-get store-get-ok">
      <p class="store-get-line">${icon('check-circle')}<span><strong>${whole ? `已安装 ${total}/${total}` : '已全部在技能库中'}</strong></span></p>
      <div class="store-get-actions">${storePackGoHtml(pack, total)}</div>
    </section>
    ${readonlyList}`;
  }
  // 队列里只剩已完成的历史条目时，照常显示还没装的技能，不挡住再次安装。
  const cost = cards.filter(card => selected.has(card.key) && card.local?.status === 'installable')
    .reduce((sum, card) => sum + (card.tokens || 0), 0);
  const count = cards.filter(card => selected.has(card.key) && card.local?.status === 'installable').length;
  const action = `<button class="btn btn-primary" type="button" data-pack-install${readOnly || !count ? ' disabled' : ''}>${
    count ? `安装 ${count} 个技能` : '请至少选一个'}</button>`;
  return `<section class="store-get store-get-install store-get-pack">
    <p class="store-get-line">选好要一起装的技能，安装后保存至技能库，分配给 Agent 后生效。</p>
    <ul class="pack-skill-list">${rows}</ul>
    <div class="store-pack-foot">
      <p class="store-cost" data-pack-cost>每个 Agent 约 +${tokenText(cost)} Token</p>
      <div class="store-get-actions">${enableInstalled}${action}</div>
    </div>
    ${readOnly && count ? '<p class="row-note">只读预览，无法安装技能。</p>' : ''}
  </section>`;
}

/* 勾选变化只更新这一块，不整块重画，键盘焦点留在原处。 */
function syncPackSelection(pack) {
  if (!storeGet || !state.storeDetail?.startsWith('pack:')) return;
  const {cards, selected, locked} = storePackSelection(pack);
  for (const card of cards) {
    const row = $('detail-body').querySelector(`[data-pack-skill="${CSS.escape(card.name)}"]`);
    if (!row) continue;
    const input = row.querySelector('[data-pack-check]');
    const lockedCount = locked.get(card.name) || 0;
    if (input) {
      input.checked = selected.has(card.key);
      input.disabled = card.local?.status === 'installable' ? Boolean(lockedCount) : true;
    }
    const stateBox = row.querySelector('[data-pack-state]');
    if (stateBox) stateBox.innerHTML = packSkillStateHtml(card, storeQueueItem(card.key), lockedCount);
  }
  const count = cards.filter(card => selected.has(card.key) && card.local?.status === 'installable').length;
  const cost = cards.filter(card => selected.has(card.key) && card.local?.status === 'installable')
    .reduce((sum, card) => sum + (card.tokens || 0), 0);
  const costNode = $('detail-body').querySelector('[data-pack-cost]');
  if (costNode) costNode.textContent = `每个 Agent 约 +${tokenText(cost)} Token`;
  const button = $('detail-body').querySelector('[data-pack-install]');
  if (button) {
    button.textContent = count ? `安装 ${count} 个技能` : '请至少选一个';
    button.disabled = teamReadOnly() || jobsBlocked() || !count;
  }
}

async function queueStorePack(pack) {
  if (!storeGet || jobsBlocked()) return;
  const {cards, selected} = storePackSelection(pack);
  const keys = cards.filter(card => selected.has(card.key) && card.local?.status === 'installable'
    && !storeQueueItem(card.key)).map(card => card.key);
  if (!keys.length) return;
  storeGet.error = '';
  const beforeIds = new Set((state.queue?.items || []).map(item => item.id));
  try {
    const result = await addToStoreQueue({pack: pack.key, keys});
    trackPackBatch(pack, result, beforeIds);
    storeGet.packPending = pack.key;
    applyQueue(result, {force: true});
    toast({text: '已加入安装队列。'});
    if (state.storeDetail === pack.key) focusStorePanel('.store-get button, .store-get a');
  } catch (error) {
    storeGet.error = error.message;
    storeGet.error_id = error.error_id;
    if (state.storeDetail !== pack.key) return;
    renderStoreDetail();
    focusStorePanel('.store-get button');
  }
}

async function unpackStorePack(pack, button) {
  const ok = await confirmDialog({
    title: `拆开「${pack.title}」`,
    lines: ['只是不再打包，包里的技能照常上架。'],
    okText: '拆开',
  });
  if (!ok) return;
  await withBusy(button, '正在拆开…', async () => {
    try {
      await loadCandidates();
      const packs = (storeCandidateData?.packs || []).filter(item => item.id !== pack.id)
        .map(item => ({id: item.id, title: item.title, ...(item.note ? {note: item.note} : {}), skills: item.skills}));
      await api('/api/team/packs', {packs});
      toast({text: `已拆开「${pack.title}」。`});
      forgetCandidates();
      if (state.storeDetail === pack.key) closeDetail();
      await loadStore();
      if (state.storeMine) await loadCandidates().catch(() => {});
      renderTeam();
    } catch (error) {
      toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
    }
  });
}

/* ---------- 打包对话框：整理我已上架的技能包 ---------- */

let packDraft = null;

const packFieldBad = value => /[\u0000-\u001f\u007f\u200b-\u200f\u202a-\u202e\u2060\ufeff]/.test(value);

function packFieldError(pack) {
  const title = String(pack.title || '').trim();
  if (!title) return '请填写包名。';
  if ([...title].length > 20) return '包名最多 20 个字。';
  if (packFieldBad(title)) return '包名不能有换行或看不见的字符。';
  const note = String(pack.note || '').trim();
  if ([...note].length > 200) return '推荐语最多 200 个字。';
  if (packFieldBad(note)) return '推荐语不能有换行或看不见的字符。';
  return '';
}

const packSkillTitle = name => (storeCandidates?.find(item => item.name === name)?.title || name);

function packDialogSkills() {
  return (storeCandidates || []).filter(item => item.listed && item.kind !== 'lark' && !item.unavailable);
}

function packEditHtml(pack, index) {
  const used = new Set((packDraft?.packs || []).filter(item => item.enabled && item !== pack).flatMap(item => item.skills));
  const options = packDialogSkills().filter(item => !pack.skills.includes(item.name) && !used.has(item.name));
  const existing = pack.existing ? '<span class="tag tag-quiet">现有技能包</span>' : '';
  return `<section class="pack-edit${pack.id === packDraft?.targetId ? ' is-target' : ''}" data-pack-edit-row="${index}">
    <div class="pack-edit-head">
      <label class="pack-edit-toggle"><input type="checkbox" data-pack-enabled="${index}"${pack.enabled ? ' checked' : ''}> 这次保存这个技能包</label>
      ${existing}
    </div>
    <div class="pack-edit-body"${pack.enabled ? '' : ' hidden'}>
      <div class="pack-edit-field">
        <label>包名<input class="input" type="text" maxlength="20" data-pack-title="${index}" value="${escape(pack.title)}" aria-label="技能包名字"></label>
        ${pack.why ? `<span class="row-note">${escape(pack.why)}</span>` : ''}
      </div>
      <div class="pack-edit-field">
        <label>推荐语（选填）<input class="input" type="text" maxlength="200" data-pack-note="${index}" value="${escape(pack.note || '')}" placeholder="写一句这套技能能做什么，同事更容易看懂" aria-label="技能包推荐语"></label>
      </div>
      <p class="pack-edit-error" data-pack-error="${index}" role="alert">${escape(pack.error || '')}</p>
      <div class="pack-edit-chips">
        ${pack.skills.map(name => `<span class="pack-chip">${escape(packSkillTitle(name))}<button type="button" class="tag-remove" data-pack-remove="${index}:${escape(name)}" aria-label="${escape(`把「${packSkillTitle(name)}」移出这个技能包`)}">${icon('close')}</button></span>`).join('')}
      </div>
      ${pack.skills.length < 2 ? '<p class="row-note">少于 2 个技能，这个包保存时会自动拆开。</p>' : ''}
      <div class="pack-edit-add">
        <select class="input" data-pack-add-select="${index}" aria-label="选择要加入的技能">
          <option value="">选择要加入的技能</option>
          ${options.map(item => `<option value="${escape(item.name)}">${escape(item.title || item.name)}${item.title ? `（${escape(item.name)}）` : ''}</option>`).join('')}
        </select>
        <button class="btn btn-small" type="button" data-pack-add="${index}"${options.length ? '' : ' disabled'}>添加</button>
      </div>
    </div>
  </section>`;
}

function renderPackDialog() {
  if (!packDraft) return;
  const list = $('store-pack-list');
  list.innerHTML = packDraft.packs.map((pack, index) => packEditHtml(pack, index)).join('')
    || `<div class="empty">${emptyInner('stack', '还没有可以整理的技能包')}<p class="row-note">上架两个技能后，名字开头相同或互相链接的技能会出现在建议里。</p></div>`;
  $('store-pack-save').disabled = !packDraft.packs.length || !teamCanWrite() || jobsBlocked();
  const target = packDraft.targetId && packDraft.packs.findIndex(pack => pack.id === packDraft.targetId);
  const section = target !== false && target >= 0 ? list.querySelector(`[data-pack-edit-row="${target}"]`) : null;
  section?.scrollIntoView({block: 'nearest'});
  packDraft.targetId = '';
  (section?.querySelector('[data-pack-title]') || list.querySelector('[data-pack-title]') || $('store-pack-close')).focus();
}

async function openPackDialog(targetId = '') {
  const dialog = $('store-pack-dialog');
  packDraft = null;
  $('store-pack-message').textContent = '正在读取已上架的技能…';
  $('store-pack-list').innerHTML = '<p class="muted">正在读取已上架的技能…</p>';
  $('store-pack-save').disabled = true;
  if (!dialog.open) dialog.showModal();
  try {
    await loadCandidates();
  } catch (error) {
    $('store-pack-list').replaceChildren();
    $('store-pack-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
    return;
  }
  const data = storeCandidateData || {};
  packDraft = {
    targetId,
    packs: [
      ...(data.packs || []).map(item => ({id: item.id, title: item.title, note: item.note || '',
        skills: [...item.skills], existing: true, enabled: true})),
      ...(data.pack_suggestions || []).map(item => ({id: item.id, title: item.title, note: '', skills: [...item.skills],
        why: item.why, existing: false, enabled: true})),
    ],
  };
  renderPackDialog();
  $('store-pack-message').textContent = data.packs_supported === false
    ? '分享站版本较旧，暂不能整理技能包，请联系管理员更新分享站。'
    : packDraft.packs.length ? '技能包里的技能会自动做成同名标签，装好后在技能页按这个标签就能找到。' : '还没有可以整理的技能包。';
}

function packEditRow(index) {
  return $('store-pack-list').querySelector(`[data-pack-edit-row="${index}"]`);
}

$('store-pack-list').addEventListener('change', event => {
  if (!packDraft) return;
  const enabled = event.target.closest('[data-pack-enabled]');
  if (enabled) {
    const index = Number(enabled.dataset.packEnabled);
    packDraft.packs[index].enabled = enabled.checked;
    packDraft.packs[index].error = '';
    renderPackDialog();
    packEditRow(index)?.querySelector('[data-pack-enabled]')?.focus();
    return;
  }
  const add = event.target.closest('[data-pack-add-select]');
  if (!add) return;
});

$('store-pack-list').addEventListener('input', event => {
  if (!packDraft) return;
  const title = event.target.closest('[data-pack-title]');
  if (title) {
    packDraft.packs[Number(title.dataset.packTitle)].title = title.value;
    const error = packEditRow(Number(title.dataset.packTitle))?.querySelector('[data-pack-error]');
    if (error) error.textContent = '';
    return;
  }
  const note = event.target.closest('[data-pack-note]');
  if (note) packDraft.packs[Number(note.dataset.packNote)].note = note.value;
});

$('store-pack-list').addEventListener('click', event => {
  if (!packDraft) return;
  const remove = event.target.closest('[data-pack-remove]');
  if (remove) {
    const [index, name] = remove.dataset.packRemove.split(':');
    packDraft.packs[Number(index)].skills = packDraft.packs[Number(index)].skills.filter(item => item !== name);
    packDraft.packs[Number(index)].error = '';
    renderPackDialog();
    return;
  }
  const add = event.target.closest('[data-pack-add]');
  if (!add) return;
  const index = Number(add.dataset.packAdd);
  const select = packEditRow(index)?.querySelector('[data-pack-add-select]');
  const name = select?.value;
  if (!name) return;
  const pack = packDraft.packs[index];
  if (!pack.skills.includes(name)) pack.skills.push(name);
  renderPackDialog();
  packEditRow(index)?.querySelector('[data-pack-add-select]')?.focus();
});

async function savePackDialog() {
  if (!packDraft) return;
  const payload = [];
  const used = new Set();
  let bad = null;
  for (const pack of packDraft.packs) {
    if (!pack.enabled || pack.skills.length < 2) continue;
    const error = packFieldError(pack);
    pack.error = error;
    for (const name of pack.skills) {
      if (used.has(name)) pack.error = '同一个技能最多放进一个技能包。';
      used.add(name);
    }
    if (pack.error) {
      if (!bad) bad = pack;
      continue;
    }
    payload.push({id: pack.id, title: pack.title.trim(), ...(pack.note.trim() ? {note: pack.note.trim()} : {}), skills: pack.skills});
  }
  renderPackDialog();
  if (bad) {
    $('store-pack-message').textContent = '有技能包还没填好，请按提示修改。';
    const index = packDraft.packs.indexOf(bad);
    (packEditRow(index)?.querySelector('[data-pack-title]') || $('store-pack-close')).focus();
    return;
  }
  await withBusy($('store-pack-save'), '正在保存…', async () => {
    try {
      await api('/api/team/packs', {packs: payload});
      $('store-pack-dialog').close();
      toast({text: '已更新技能包。'});
      forgetCandidates();
      await loadStore();
      if (state.storeMine) await loadCandidates().catch(() => {});
      renderTeam();
    } catch (error) {
      $('store-pack-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
      toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
    }
  });
}

$('store-pack-save').addEventListener('click', savePackDialog);
$('store-pack-close').addEventListener('click', () => $('store-pack-dialog').close());
$('store-pack-dialog').addEventListener('cancel', event => {
  if ($('store-pack-save').getAttribute('aria-busy') === 'true') event.preventDefault();
});
$('store-pack-dialog').querySelector('form').addEventListener('submit', event => event.preventDefault());

function storeReviewsHtml(card) {
  const me = state.store?.member?.id;
  const reviews = card.reviews || [];
  const others = card.can_rate && !(state.table ? !state.table.write_allowed : !state.writeAllowed) ? reviews.filter(review => review.member.id !== me) : reviews;
  const readOnly = state.table ? !state.table.write_allowed : !state.writeAllowed;
  const editor = card.can_rate && !readOnly ? storeRateHtml(card)
    : `<p class="store-rate-note">${icon('info')}${card.local?.status === 'mine' ? '无法评价自己上架的技能'
      : readOnly ? '只读预览，无法发表评价' : '安装后即可发表评价'}</p>`;
  const summary = card.rating?.count ? `<span class="sub-note">· ${card.rating.average.toFixed(1)} 分，${card.rating.count} 人</span>` : '';
  return `<h3 class="sub-title">评价 ${summary}</h3>
    ${editor}
    ${others.length ? `<ul class="store-reviews">${others.map(review => `<li>
      <p class="store-review-head"><strong>${escape(review.member.name)}</strong>${starsHtml(review.stars)}<span>${escape(friendlyDate(review.updated_at))}</span></p>
      ${review.text ? `<p class="store-review-text">${escape(review.text)}</p>` : ''}
    </li>`).join('')}</ul>` : card.can_rate ? '' : '<p class="muted store-rate-empty">暂无评价。</p>'}`;
}

/* 打分：五颗星是一组单选，倒着排再用 CSS 反过来，鼠标移到哪颗，它和左边的都亮。 */
function storeRateHtml(card) {
  const mine = card.my_rating;
  const stars = [5, 4, 3, 2, 1].map(n => `<input class="sr-only" type="radio" name="store-stars" id="store-star-${n}" value="${n}"${mine?.stars === n ? ' checked' : ''}>
    <label for="store-star-${n}" title="${n} 星">${starIcon(false)}<span class="sr-only">${n} 星</span></label>`).join('');
  return `<form class="store-rate" data-store-rate>
    <fieldset class="star-input"><legend>${mine ? '我的评价' : '评价技能'}</legend><span class="star-input-row">${stars}</span></fieldset>
    <input class="input store-rate-text" name="text" maxlength="200" placeholder="分享使用心得（选填）" aria-label="使用评价" value="${escape(mine?.text || '')}">
    <span class="store-rate-actions">
      <button class="btn btn-small btn-primary" type="submit">${mine ? '保存' : '提交评价'}</button>
      ${mine ? '<button class="btn btn-small btn-quiet" type="button" data-store-rate-remove>删除</button>' : ''}
    </span>
    <p class="row-note" data-store-rate-message role="status"></p>
  </form>`;
}

$('detail-body').addEventListener('click', event => {
  const target = event.target;
  const suggestOpen = target.closest('[data-store-suggest]');
  const suggestionsOpen = target.closest('[data-store-suggestions-open]');
  if (suggestOpen) {
    openSuggestDialog(suggestOpen.dataset.storeSuggest);
    return;
  }
  if (suggestionsOpen) {
    openReviewDialog({
      skill: suggestionsOpen.dataset.storeSuggestionsOpen || '',
      role: suggestionsOpen.dataset.suggestionsRole || 'incoming',
      opener: suggestionsOpen,
    });
    return;
  }
  if (!state.storeDetail) return;
  if (target.closest('[data-pack-install]')) {
    const pack = storePack(state.storeDetail);
    if (pack) queueStorePack(pack);
  } else if (target.closest('[data-store-install]')) {
    const card = storeCard(state.storeDetail);
    if (card) queueStoreInstall(card);
  } else if (target.closest('[data-store-open]')) {
    const button = target.closest('[data-store-open]');
    const key = button.dataset.storeOpen;
    if (key !== state.storeDetail) openStoreDetail(key);
  } else if (target.closest('[data-store-goto-tag]')) {
    const button = target.closest('[data-store-goto-tag]');
    gotoStoreTag(button.dataset.storeGotoTag, gotoNames(button));
  } else if (target.closest('[data-doc-edit]')) {
    if (docDetail?.data) openDocDialog(docDetail.data);
  } else if (target.closest('[data-doc-delete]')) {
    const btn = target.closest('[data-doc-delete]');
    const id = btn.dataset.docDelete;
    const title = docDetail?.data?.title || storeDocByKey(state.storeDetail)?.title || id;
    deleteStoreDoc(id, title, btn);
  } else if (target.closest('[data-store-goto]')) {
    gotoStoreSkill(target.closest('[data-store-goto]'));
  } else if (target.closest('[data-store-queue-retry]')) {
    retryStoreQueue(target.closest('[data-store-queue-retry]').dataset.storeQueueRetry, target.closest('[data-store-queue-retry]'));
  } else if (target.closest('[data-store-republish]')) {
    const name = target.closest('[data-store-republish]').dataset.storeRepublish;
    closeDetail();
    openPublish([name]);
  } else if (target.closest('[data-store-replace-open]')) {
    const button = target.closest('[data-store-replace-open]');
    const card = storeCard(button.dataset.storeReplaceOpen);
    if (card?.replaces?.length) {
      withBusy(button, '正在检查…', async () => {
        try {
          const preview = await api('/api/team/replace/preview', {card_key: card.key});
          if (!preview.items?.length) {
            toast({text: '本机已经没有需要清理的旧版技能了。'});
            await loadStore();
            return;
          }
          openReplaceDialog({
            installedTitles: [storeTitle(card)],
            items: preview.items,
            note: preview.replacement_note || card.replacement_note || '',
            revision: preview.revision || '',
            review: preview.review || '',
          });
        } catch (error) {
          toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
        }
      });
    }
  } else if (target.closest('[data-store-unlist]')) {
    const button = target.closest('[data-store-unlist]');
    unlistStore(button.dataset.storeUnlist, button);
  } else if (target.closest('[data-store-pack-edit]')) {
    openPackDialog(target.closest('[data-store-pack-edit]').dataset.storePackEdit);
  } else if (target.closest('[data-store-pack-unpack]')) {
    const pack = storePack(target.closest('[data-store-pack-unpack]').dataset.storePackUnpack);
    if (pack) unpackStorePack(pack, target.closest('[data-store-pack-unpack]'));
  } else if (target.closest('[data-store-rate-remove]')) rateStore(target.closest('form'), true);
});

$('detail-body').addEventListener('change', event => {
  const box = event.target.closest('[data-pack-check]');
  if (!box || !state.storeDetail?.startsWith('pack:') || !storeGet) return;
  const pack = storePack(state.storeDetail);
  if (!pack) return;
  if (box.checked) storeGet.packSelected.add(box.dataset.packCheck);
  else storeGet.packSelected.delete(box.dataset.packCheck);
  syncPackSelection(pack);
});

$('detail-body').addEventListener('submit', event => {
  const form = event.target.closest('[data-store-rate]');
  if (!form) return;
  event.preventDefault();
  rateStore(form, false);
});

/* 点一次就加入队列：不用 runWrite，也不锁页面；别的写操作进行中照样可以排队。
   加入失败时把原因留在这块里，按钮还能再按。 */
async function queueStoreInstall(card) {
  const get = storeGet;
  if (!get || get.key !== card.key || jobsBlocked()) return;
  get.error = '';
  try {
    applyQueue(await addToStoreQueue(card), {force: true});
    if (storeGet === get) focusStorePanel('.store-get button, .store-get a');
  } catch (error) {
    get.error = error.message;
    get.error_id = error.error_id;
    if (storeGet !== get) return;
    renderStoreDetail();
    focusStorePanel('.store-get button');
  }
}

/* 详情重画会换掉刚按过的按钮：焦点放到面板里的下一个合适位置，找不到就放在「关闭」上。 */
function focusStorePanel(selector) {
  if (!state.storeDetail || $('detail-body').contains(document.activeElement)) return;
  ($('detail-body').querySelector(selector) || $('detail-close')).focus();
}

async function rateStore(form, remove) {
  const card = storeCard(state.storeDetail);
  if (!card || !form) return;
  const message = form.querySelector('[data-store-rate-message]');
  const stars = Number(form.querySelector('input[name="store-stars"]:checked')?.value || 0);
  if (!remove && !stars) {
    message.textContent = '先点星星打分。';
    form.querySelector('input[name="store-stars"]').focus();
    return;
  }
  const button = remove ? form.querySelector('[data-store-rate-remove]') : form.querySelector('[type="submit"]');
  await withBusy(button, remove ? '正在删除…' : '正在保存…', async () => {
    try {
      const text = form.elements.text.value.trim();
      await api(remove ? '/api/team/ratings/remove' : '/api/team/ratings',
        remove ? {key: card.key} : {key: card.key, stars, ...(text ? {text} : {})});
      toast({text: remove ? '已删除你的评价。' : '已保存你的评价，同事都能看到。'});
      await loadStore();
      focusStorePanel('[data-store-rate] [type="submit"]');
    } catch (error) {
      if (form.isConnected) message.innerHTML = escape(error.message) + feedbackButton(error.error_id);
      else toast({error_id: error.error_id, text: error.message, tone: 'error'});
    }
  });
}

/* ---------- 上架：先挑技能、写推荐语，再核对要传的文件 ---------- */

let storePick = null;   // {selected: Map(技能名 → 推荐语), replaces: Map, replacementNotes: Map, plan}
let storePublishing = false;

async function openPublish(preselect = []) {
  storePick = {
    selected: new Map(), replaces: new Map(), replacementNotes: new Map(), teamMade: new Map(),
    plan: null, rejected: new Set(), packs: null, timer: null, previewing: false, pendingPreview: false,
  };
  $('store-pick-search').value = '';
  showPublishStep('pick');
  $('store-pick-list').innerHTML = '<p class="muted store-pick-loading">正在读取已启用技能…</p>';
  $('store-publish-message').textContent = '';
  $('store-publish-dialog').showModal();
  try {
    await loadCandidates();
  } catch (error) {
    $('store-pick-list').replaceChildren();
    $('store-publish-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
    return;
  }
  for (const name of preselect) {
    const candidate = storeCandidates.find(item => item.name === name);
    if (candidate && !candidate.unavailable) {
      storePick.selected.set(name, candidate.note || '');
      storePick.replaces.set(name, (candidate.replaces || []).join(', '));
      storePick.replacementNotes.set(name, candidate.replacement_note || '');
    }
  }
  renderPick();
  if (preselect.length) $('store-pick-list').querySelector('input:checked')?.scrollIntoView({block: 'nearest'});
  $('store-pick-search').focus();
}

function showPublishStep(step) {
  $('store-pick').hidden = step !== 'pick';
  $('store-review').hidden = step !== 'review';
  $('store-publish-back').hidden = step !== 'review';
  $('store-publish-next').hidden = step !== 'pick';
  $('store-publish-apply').hidden = step !== 'review';
  $('store-publish-title').textContent = step === 'pick' ? '上架技能' : '核对要上架的技能';
}

function storePickRowHtml(candidate) {
  const checked = storePick.selected.has(candidate.name);
  const name = candidate.title || candidate.name;
  const state = candidate.listed ? candidate.changed ? '<span class="tag">已修改，可上架新版</span>' : '<span class="tag tag-ok">已上架</span>' : '';
  const kind = candidate.unavailable ? '' : candidate.kind === 'files' ? `<span class="flag">${icon('file-kept')}包含技能文件</span>`
    : candidate.kind === 'lark' ? '<span class="flag">飞书官方</span>' : '';
  const replacesValue = storePick.replaces?.get(candidate.name) || '';
  const replacesNote = storePick.replacementNotes?.get(candidate.name) || '';
  const hasReplaces = parseReplacesInput(replacesValue).length > 0;
  const showReplaces = checked && storeCandidateData?.replaces_supported !== false;
  return `<div class="store-pick-row${checked ? ' is-checked' : ''}">
    <label class="store-pick-main">
      <input type="checkbox" data-store-pick="${escape(candidate.name)}"${checked ? ' checked' : ''}${candidate.unavailable ? ' disabled' : ''}>
      <span class="store-pick-name"><span class="t">${escape(name)}</span>${candidate.title ? `<span class="skill-id">${escape(candidate.name)}</span>` : ''}</span>
      <span class="store-pick-tags">${kind}${state}</span>
    </label>
    ${candidate.unavailable ? `<p class="row-note">${escape(candidate.unavailable)}</p>` : ''}
    ${checked ? `<input class="input store-pick-note" data-store-note="${escape(candidate.name)}" maxlength="200"
      placeholder="${escape(candidate.summary ? `推荐语（留空将使用：${candidate.summary}）` : '推荐语：简述适用场景（选填）')}"
      aria-label="${escape(`给「${name}」写推荐语`)}" value="${escape(storePick.selected.get(candidate.name))}">` : ''}
    ${checked && candidate.team_made_editable && storeCandidateData?.team_made_supported
      ? `<label class="suggest-stale-check"><input type="checkbox" data-store-team-made="${escape(candidate.name)}"${(storePick.teamMade.get(candidate.name) ?? candidate.team_made) ? ' checked' : ''}>允许同事提改进</label>` : ''}
    ${showReplaces ? `<div class="store-pick-replaces">
      <label class="store-pick-sublabel">
        <span>替代的旧技能名称（选填）${hint('填写本技能替代的旧技能英文原名，多个用逗号分隔；同事安装时若本机已有这些旧版，会提示选择保留、撤下或删除。留空可清除已标记的替代关系。')}</span>
        <input class="input store-pick-replaces-input" data-store-replaces="${escape(candidate.name)}" maxlength="1400"
          placeholder="例如：old-skill-a, old-skill-b（选填，多个用逗号分隔）"
          aria-label="${escape(`设置「${name}」替代的旧技能名称`)}" value="${escape(replacesValue)}">
      </label>
      <input class="input store-pick-replaces-note" data-store-replaces-note="${escape(candidate.name)}" maxlength="200"
        placeholder="替代说明（选填，例如：已合并旧版能力，建议切换）"
        aria-label="${escape(`给「${name}」填写替代说明`)}" value="${escape(replacesNote)}"${hasReplaces ? '' : ' hidden'}>
    </div>` : ''}
  </div>`;
}

function renderPick() {
  const query = $('store-pick-search').value.trim().toLowerCase();
  const rows = (storeCandidates || []).filter(item => !query ||
    [item.name, item.title, item.summary, item.group].some(value => String(value || '').toLowerCase().includes(query)));
  $('store-pick-list').innerHTML = rows.map(storePickRowHtml).join('')
    || `<div class="empty">${emptyInner('search', storeCandidates?.length ? '未找到匹配技能' : '暂无已启用技能')}</div>`;
  const count = storePick.selected.size;
  const shown = new Set(rows.map(item => item.name));
  const hidden = [...storePick.selected.keys()].filter(name => !shown.has(name)).length;
  $('store-publish-next').disabled = !count;
  $('store-publish-next').textContent = count ? `下一步：核对 ${count} 个` : '下一步：核对';
  $('store-publish-message').textContent = !count ? '选择要推荐给同事的技能。'
    : hidden ? `已选 ${count} 个，其中 ${hidden} 个不在当前搜索结果，仍会一起推荐。` : '';
}

debounceInput($('store-pick-search'), renderPick);

$('store-pick-list').addEventListener('change', event => {
  const box = event.target.closest('[data-store-pick]');
  if (!box) return;
  const name = box.dataset.storePick;
  if (box.checked) {
    const candidate = storeCandidates.find(item => item.name === name);
    storePick.selected.set(name, candidate?.note || '');
    storePick.replaces.set(name, (candidate?.replaces || []).join(', '));
    storePick.replacementNotes.set(name, candidate?.replacement_note || '');
  } else {
    storePick.selected.delete(name);
    storePick.replaces.delete(name);
    storePick.replacementNotes.delete(name);
  }
  renderPick();
  const again = $('store-pick-list').querySelector(`[data-store-pick="${CSS.escape(name)}"]`);
  again?.focus();
});

$('store-pick-list').addEventListener('input', event => {
  const teamMade = event.target.closest('[data-store-team-made]');
  if (teamMade) storePick.teamMade.set(teamMade.dataset.storeTeamMade, teamMade.checked);
  const note = event.target.closest('[data-store-note]');
  if (note) {
    storePick.selected.set(note.dataset.storeNote, note.value);
    return;
  }
  const replaces = event.target.closest('[data-store-replaces]');
  if (replaces) {
    const name = replaces.dataset.storeReplaces;
    storePick.replaces.set(name, replaces.value);
    const has = parseReplacesInput(replaces.value).length > 0;
    const noteField = replaces.closest('.store-pick-replaces')?.querySelector('[data-store-replaces-note]');
    if (noteField) noteField.hidden = !has;
    return;
  }
  const replacesNote = event.target.closest('[data-store-replaces-note]');
  if (replacesNote) storePick.replacementNotes.set(replacesNote.dataset.storeReplacesNote, replacesNote.value);
});

const reviewPairKey = (skill, requires) => skill + '|' + requires;

const reviewTitle = name => storeCandidates?.find(item => item.name === name)?.title || name;

/* 识别到的前置依赖：默认勾上，取消的记下来重新预览。 */
function storeDetectedHtml(plan) {
  const rows = plan.detected || [];
  if (!rows.length) return '';
  return `<section class="store-review-block">
    <h3 class="sub-title">识别到的前置依赖</h3>
    <ul class="store-detected">${rows.map(item => {
      const checked = item.adopted !== false && !storePick.rejected.has(reviewPairKey(item.skill, item.requires));
      return `<li>
        <label class="store-detected-main">
          <input type="checkbox" data-review-detected="${escape(item.skill)}|${escape(item.requires)}"${checked ? ' checked' : ''}>
          <span>${escape(reviewTitle(item.skill))} 需要 ${escape(reviewTitle(item.requires))}</span>
        </label>
        <p class="store-detected-evidence">“${escape(item.evidence)}”</p>
      </li>`;
    }).join('')}</ul>
    <p class="row-note">没识别出来的，可以在技能页的技能详情里添加依赖项后再上架。</p>
  </section>`;
}

/* 上架核对里的技能包小卡：和打包对话框共用样式。 */
function storeReviewPacksHtml(plan) {
  if (plan.packs_supported === false || !storePick.packs?.length) return '';
  return `<section class="store-review-block">
    <h3 class="sub-title">技能包</h3>
    <p class="row-note">默认一起打包；取消这个包只是这次不打，包里的技能照常上架。</p>
    <div class="store-review-packs">${storePick.packs.map((pack, index) => `<section class="pack-edit store-review-pack${pack.enabled ? '' : ' is-off'}" data-review-pack="${index}">
      <div class="pack-edit-head">
        <label class="pack-edit-toggle"><input type="checkbox" data-review-pack-enabled="${index}"${pack.enabled ? ' checked' : ''}> 这次一起打包</label>
        ${pack.existing ? '<span class="tag tag-quiet">现有技能包</span>' : ''}
      </div>
      <div class="pack-edit-body"${pack.enabled ? '' : ' hidden'}>
        <div class="pack-edit-field">
          <label>包名<input class="input" type="text" maxlength="20" data-review-pack-title="${index}" value="${escape(pack.title)}" aria-label="技能包名字"></label>
          ${pack.why ? `<span class="row-note">${escape(pack.why)}</span>` : ''}
        </div>
        <div class="pack-edit-field">
          <label>推荐语（选填）<input class="input" type="text" maxlength="200" data-review-pack-note="${index}" value="${escape(pack.note || '')}" placeholder="写一句这套技能能做什么，同事更容易看懂" aria-label="技能包推荐语"></label>
        </div>
        <p class="pack-edit-error" data-review-pack-error="${index}" role="alert">${escape(pack.error || '')}</p>
        <div class="pack-edit-chips">${pack.skills.map(name => `<span class="pack-chip">${escape(reviewTitle(name))}<button type="button" class="tag-remove" data-review-pack-remove="${index}:${escape(name)}" aria-label="${escape(`把「${reviewTitle(name)}」移出这个技能包`)}">${icon('close')}</button></span>`).join('')}</div>
        ${pack.skills.length < 2 ? '<p class="row-note">少于 2 个技能，这个包这次不会打包。</p>' : ''}
      </div>
    </section>`).join('')}</div>
  </section>`;
}

function storeReviewHtml(plan) {
  const errors = plan.errors?.length ? `<div class="banner banner-warn">
      <p>${icon('warning')} 以下技能暂不可上架，将跳过上传：</p>
      <ul class="confirm-items">${plan.errors.map(item => `<li>${escape(item.name)}：${escape(item.reason)}</li>`).join('')}</ul>
    </div>` : '';
  const rows = (plan.listings || []).map(item => {
    let what;
    if (item.kind === 'files') {
      what = `包含技能文件：共 ${number(item.files?.count || 0)} 个文件 (${sizeText(item.files?.size || 0)})`;
    } else if (item.kind === 'lark') {
      what = '飞书官方技能，仅上传名称与说明';
    } else if (item.version != null) {
      what = `公开技能，包含技能文件：共 ${number(item.files?.count || 0)} 个文件 (${sizeText(item.files?.size || 0)})；同事安装时从分享站下载`;
    } else {
      what = `公开技能，仅上传名称与来源${item.download_note ? `。${item.download_note}` : ''}`;
    }
    const blocked = item.files?.blocked || [];
    const blockedTitle = `有 ${blocked.length} 个文件或文件夹不会上传`;
    return `<li class="store-review-row">
      <p class="store-review-name"><strong>${escape(item.title || item.name)}</strong>${item.title && item.title !== item.name ? ` <span class="skill-id">${escape(item.name)}</span>` : ''}</p>
      <p class="row-note">${escape(what)}</p>
      <p class="store-review-note">${item.note ? `“${escape(item.note)}”` : `<span class="muted">未填写推荐语，将使用技能自带的简短说明。</span>`}</p>
      ${item.replaces?.length ? `<p class="row-note store-review-replaces">${icon('update-up')} 替代旧技能：${escape(item.replaces.join('、'))}${item.replacement_note ? `（${escape(item.replacement_note)}）` : ''}</p>` : ''}
      ${item.auto?.length ? `<p class="row-note">${icon('link')} ${escape(item.auto.map(name => storeCandidates?.find(row => row.name === name)?.title || name).join('、'))} 依赖此技能，将一并上架</p>` : ''}
      ${blocked.length ? `<details class="fold fold-inner store-blocked" open>
        <summary>${icon('lock')} ${blockedTitle}</summary>
        <ul class="confirm-items">${blocked.map(file => `<li><span class="mono">${escape(file.path)}</span>：${escape(file.reason)}</li>`).join('')}</ul>
      </details>` : ''}
    </li>`;
  }).join('');
  return errors + (rows ? `<ul class="store-review-list">${rows}</ul>` : '') + storeDetectedHtml(plan) + storeReviewPacksHtml(plan);
}

function storePackPayload({onlyValid = true} = {}) {
  return (storePick?.packs || []).filter(pack => pack.enabled && pack.skills.length >= 2
    && (!onlyValid || !packFieldError(pack))).map(pack => ({
      id: pack.id, title: pack.title.trim(), ...(pack.note?.trim() ? {note: pack.note.trim()} : {}), skills: pack.skills,
    }));
}

function updateReviewActions() {
  const plan = storePick?.plan;
  const count = plan?.listings?.length || 0;
  const invalid = (storePick?.packs || []).some(pack => pack.enabled && pack.skills.length >= 2 && packFieldError(pack));
  if (storePick) {
    $('store-publish-apply').disabled = !count || !teamCanWrite() || jobsBlocked() || invalid || storePick.previewing;
  }
  $('store-publish-apply').textContent = plan?.omission_code ? '省略拦下的文件并上架' : count ? `上架 ${count} 个` : '上架';
}

/* 重新核对：只更新手上的计划和提交令牌，不重画核对区，免得输入框里的光标跑掉。 */
async function previewStore({initial = false} = {}) {
  if (!storePick) return null;
  const pick = storePick;
  if (pick.previewing) {
    pick.pendingPreview = true;
    return null;
  }
  const invalid = (pick.packs || []).some(pack => pack.enabled && pack.skills.length >= 2 && packFieldError(pack));
  if (!initial && invalid) {
    $('store-publish-message').textContent = '技能包还没填好，请按提示修改后再继续。';
    updateReviewActions();
    return null;
  }
  const supportsReplaces = storeCandidateData?.replaces_supported !== false;
  const skills = [...pick.selected].map(([name, note]) => {
    const item = {name, ...(note.trim() ? {note: note.trim()} : {})};
    if (pick.teamMade.has(name)) item.team_made = pick.teamMade.get(name);
    if (supportsReplaces) {
      const replacesList = parseReplacesInput(pick.replaces?.get(name) || '');
      const rnote = (pick.replacementNotes?.get(name) || '').trim();
      item.replaces = replacesList;
      item.replacement_note = replacesList.length ? rnote : '';
    }
    return item;
  });
  const body = {skills};
  if (!initial && pick.rejected.size) body.rejected = [...pick.rejected].map(key => key.split('|'));
  if (!initial) body.packs = storePackPayload();
  pick.previewing = true;
  $('store-publish-apply').disabled = true;
  $('store-publish-message').textContent = initial ? '正在核对上传文件…' : '正在重新核对…';
  try {
    const plan = await api('/api/team/listings/preview', body);
    if (storePick !== pick) return null;
    const omissionsChanged = plan.omission_code !== pick.plan?.omission_code;
    pick.plan = plan;
    if (initial && $('store-review').hidden) return plan;
    if (initial) {
      pick.packs = (plan.packs || []).map(pack => ({id: pack.id, title: pack.title, note: pack.note || '',
        skills: [...pack.skills], why: pack.why, existing: Boolean(pack.existing), enabled: true, error: ''}));
    }
    if (initial || omissionsChanged) $('store-review').innerHTML = storeReviewHtml(plan);
    $('store-publish-message').textContent = plan.message || '';
    updateReviewActions();
    return plan;
  } catch (error) {
    if (storePick === pick) {
      pick.plan = null;
      $('store-publish-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
      updateReviewActions();
    }
    return null;
  } finally {
    if (storePick === pick) {
      pick.previewing = false;
      updateReviewActions();
      if (pick.pendingPreview) {
        pick.pendingPreview = false;
        previewStore();
      }
    }
  }
}

function schedulePackPreview() {
  if (!storePick) return;
  clearTimeout(storePick.timer);
  storePick.timer = setTimeout(() => {
    if (!storePick) return;
    storePick.timer = null;
    previewStore();
  }, 500);
}

function flushPackPreview() {
  if (!storePick?.timer) return;
  clearTimeout(storePick.timer);
  storePick.timer = null;
  previewStore();
}

$('store-review').addEventListener('change', event => {
  if (!storePick) return;
  const detected = event.target.closest('[data-review-detected]');
  if (detected) {
    const key = detected.dataset.reviewDetected;
    if (detected.checked) storePick.rejected.delete(key); else storePick.rejected.add(key);
    previewStore();
    return;
  }
  const enabled = event.target.closest('[data-review-pack-enabled]');
  if (enabled) {
    const index = Number(enabled.dataset.reviewPackEnabled);
    storePick.packs[index].enabled = enabled.checked;
    const row = $('store-review').querySelector(`[data-review-pack="${index}"]`);
    row?.querySelector('.pack-edit-body')?.toggleAttribute('hidden', !enabled.checked);
    row?.classList.toggle('is-off', !enabled.checked);
    updateReviewActions();
    previewStore();
  }
});

$('store-review').addEventListener('input', event => {
  if (!storePick) return;
  const title = event.target.closest('[data-review-pack-title]');
  const note = event.target.closest('[data-review-pack-note]');
  const field = title || note;
  if (!field) return;
  const index = Number(title ? title.dataset.reviewPackTitle : note.dataset.reviewPackNote);
  const pack = storePick.packs[index];
  if (title) pack.title = title.value; else pack.note = note.value;
  pack.error = packFieldError(pack);
  const error = $('store-review').querySelector(`[data-review-pack-error="${index}"]`);
  if (error) error.textContent = pack.error;
  updateReviewActions();
  schedulePackPreview();
});

$('store-review').addEventListener('focusout', event => {
  if (event.target.closest('[data-review-pack-title], [data-review-pack-note]')) flushPackPreview();
});

$('store-review').addEventListener('click', event => {
  if (!storePick) return;
  const remove = event.target.closest('[data-review-pack-remove]');
  if (!remove) return;
  const [index, name] = remove.dataset.reviewPackRemove.split(':');
  const pack = storePick.packs[Number(index)];
  pack.skills = pack.skills.filter(item => item !== name);
  pack.error = packFieldError(pack);
  $('store-review').innerHTML = storeReviewHtml(storePick.plan);
  updateReviewActions();
  previewStore();
});

$('store-publish-next').addEventListener('click', async () => {
  showPublishStep('review');
  storePick.plan = null;
  storePick.packs = null;
  storePick.rejected.clear();
  $('store-review').replaceChildren();
  $('store-publish-apply').disabled = true;
  $('store-publish-apply').textContent = '上架';
  await previewStore({initial: true});
  if (storePick?.plan && !$('store-review').hidden) $('store-publish-apply').focus();
});

$('store-publish-back').addEventListener('click', () => {
  if (!storePick) return;
  if (storePick.timer) {
    clearTimeout(storePick.timer);
    storePick.timer = null;
  }
  storePick.plan = null;
  storePick.packs = null;
  storePick.rejected.clear();
  showPublishStep('pick');
  renderPick();
  $('store-pick-search').focus();
});

$('store-publish-apply').addEventListener('click', async event => {
  if (!storePick || storePublishing) return;
  const previousOmissions = storePick.plan?.omission_code;
  if (storePick.timer) {
    clearTimeout(storePick.timer);
    storePick.timer = null;
    await previewStore();
  }
  const plan = storePick?.plan;
  if (plan?.omission_code !== previousOmissions) return;
  if (!plan || $('store-publish-apply').disabled) return;
  storePublishing = true;
  $('store-publish-back').disabled = $('store-publish-close').disabled = true;
  await withBusy(event.currentTarget, '正在上架…', async () => {
    try {
      const result = await api('/api/team/listings/apply', {review: plan.review, allow_omissions: Boolean(plan.omission_code)});
      storePublishing = false;
      if (result.matches === false) {
        storePick.plan = null;
        $('store-publish-message').textContent = result.message;
      } else {
        $('store-publish-dialog').close();
        toast({text: result.message});
        forgetCandidates();
      }
      await loadStore();
      if (state.storeMine || result.matches === false) await loadCandidates().catch(() => {});
      renderTeam();
    } catch (error) {
      $('store-publish-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
    }
  });
  storePublishing = false;
  $('store-publish-back').disabled = $('store-publish-close').disabled = false;
  if (storePick) updateReviewActions();
});

$('store-publish-close').addEventListener('click', () => $('store-publish-dialog').close());
$('store-publish-dialog').addEventListener('cancel', event => { if (storePublishing) event.preventDefault(); });
$('store-publish-dialog').querySelector('form').addEventListener('submit', event => event.preventDefault());

function llmBody() {
  return {provider: $('llm-provider').value, base_url: $('llm-base-url').value, model: $('llm-model').value};
}

$('extra-source-form').addEventListener('submit', event => {
  event.preventDefault();
  const path = $('extra-source-path').value.trim();
  withBusy($('extra-source-add'), '正在保存目录…', async () => {
    try {
      await saveExtraSource(path, false);
      $('extra-source-path').value = '';
    } catch (error) {
      $('extra-source-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
      toast({error_id: error.error_id, text: error.message, tone: 'error'});
    }
  });
});

$('extra-sources').addEventListener('click', event => {
  const button = event.target.closest('[data-extra-index]');
  if (!button) return;
  const path = extraSourcePaths[Number(button.dataset.extraIndex)];
  if (!path) return;
  withBusy(button, '正在移除…', async () => {
    try {
      await saveExtraSource(path, true);
    } catch (error) {
      $('extra-source-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
      toast({error_id: error.error_id, text: error.message, tone: 'error'});
    }
  });
});

$('llm-provider').addEventListener('change', () => {
  [$('llm-base-url').value, $('llm-model').value] = LLM_DEFAULTS[$('llm-provider').value];
  updateLlmKeyPlaceholder();
});
$('llm-base-url').addEventListener('input', updateLlmKeyPlaceholder);

$('labels-settings').addEventListener('click', () => gotoPlace('settings/ai'));

/* 保存并试一下：连得上就接着整理还没整理完的技能。 */
$('llm-ask-copy').addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(LABELS_ASK);
    showCopied($('llm-ask-copy'), '已复制，粘贴给你的 Agent');
  } catch {
    toast({text: COPY_FAILED, tone: 'warn'});
  }
});
$('llm-fold').addEventListener('click', event => { if (event.target.closest('summary')) llmFoldTouched = true; });
$('llm-form').addEventListener('submit', event => {
  event.preventDefault();
  withBusy($('llm-save'), '正在保存并测试…', async () => {
    const unlock = lockControls(['#llm-form input', '#llm-form select', '#llm-clear']);
    labelsAutoAttempted = true;
    let saved = false;
    try {
      await api('/api/settings/llm', {...llmBody(), api_key: $('llm-key').value});
      saved = true;
      $('llm-key').value = '';
      const result = await api('/api/settings/llm/test', {});
      $('llm-message').textContent = result.message;
      if (!result.ok) appendFeedback($('llm-message'), result.error_id);
      toast({text: result.message, tone: result.ok ? 'ok' : 'error', error_id: result.error_id});
      await refreshTable(true);
      if (result.ok && state.table.labels_pending) startLabels('missing');
    } catch (error) {
      $('llm-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
      toast({error_id: error.error_id, text: error.message, tone: 'error'});
    } finally {
      unlock();
      if (saved) await refreshSettings();
    }
  });
});

$('llm-clear').addEventListener('click', async event => {
  const ok = await confirmDialog({
    title: '删除已保存的密钥？',
    lines: ['删除后不会再自动整理技能的中文名、说明和分组，已经整理好的会保留。'],
    okText: '删除密钥',
  });
  if (!ok) return;
  await withBusy(event.currentTarget, '正在删除…', async () => {
    try {
      await api('/api/settings/llm', {...llmBody(), clear_key: true});
      $('llm-key').value = '';
      await refreshTable(true);
      await refreshSettings();
      toast({text: '已删除密钥。'});
    } catch (error) {
      toast({error_id: error.error_id, text: error.message, tone: 'error'});
    }
  });
});

/* 整理中文名、说明和分组在后台跑，进度显示在页头任务条上。 */
async function startLabels(mode) {
  if (labelsRunning) return;
  labelsRunning = true;
  labelsDone = 0;   // 新的一轮，进度从头看
  labelsAutoAttempted = true;
  renderLabelCounts();
  setTask('labels', {text: '正在准备技能名单…'});
  try {
    const progress = await api('/api/labels/progress');
    if (!progress.running) await api('/api/labels/run', {mode});
    pollLabels();
  } catch (error) {
    labelsRunning = false;
    renderLabelCounts();
    setTask('labels', {error_id: error.error_id, text: error.message, tone: 'error', retry: () => startLabels('missing')});
  }
}

const nextLabelPoll = callback => setTimeout(callback, 1000);

async function pollLabels() {
  try {
    const progress = await api('/api/labels/progress');
    if (progress.running) {
      setTask('labels', progress.total
        ? {text: `正在整理中文名和说明 ${progress.done}/${progress.total}`, ratio: progress.done / progress.total}
        : {text: '正在准备技能名单…'});
      // 每整理完一批，后台就存一次；这时刷一下列表，新装的技能不用等整轮做完就有中文名。
      // 只在 done 变了的那一次刷，不是每秒都刷。
      if (progress.done > labelsDone) {
        labelsDone = progress.done;
        await refreshTable(true);
      }
      nextLabelPoll(pollLabels);
      return;
    }
    labelsRunning = false;
    await refreshTable(true);
    if (progress.error) throw Object.assign(new Error(progress.error), {error_id: progress.error_id});
    clearTask('labels');
    toast({text: progress.message});
  } catch (error) {
    labelsRunning = false;
    renderLabelCounts();
    setTask('labels', {error_id: error.error_id, text: error.message, tone: 'error', retry: () => startLabels('missing')});
    toast({error_id: error.error_id, text: error.message, tone: 'error'});
  }
}

$('labels-missing').addEventListener('click', () => startLabels('missing'));

$('labels-all').addEventListener('click', async () => {
  const ok = await confirmDialog({
    title: '重新整理全部中文名？',
    lines: ['会重新整理全部中文名、分组和中文说明，原来的会留一份备份。'],
    okText: '重新整理全部',
  });
  if (ok) startLabels('all');
});

async function refreshLog() {
  try {
    state.logs = await api('/api/log');
    rememberUndoneOps();
    renderLog();
    renderJobs();   // 已撤销的记录不再给任务列表里的「撤销」
    syncToastReminders();
  } catch (error) {
    toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
  }
}

async function refreshEverything() {
  // Agent 名单和盘点独立读取，不阻挡写操作的完成提示：盘点要翻遍整个主目录，可能十几秒。
  // 盘点只在诊断块或技能详情打开时才在后台重读，否则用到再读。
  const tasks = [refreshTable(), refreshLog()];
  const needInventory = (state.page === 'settings' && state.settingsBlock === 'diagnostics') || Boolean(state.detail);
  if (needInventory) refreshInventory({changed: true});
  else {
    state.inventory = null;
    inventoryOutdated = true;   // 正在读的那次也可能是写入前的
  }
  if (state.page === 'cleanup' || state.cleanup) tasks.push(loadCleanup());
  await Promise.all(tasks);
  refreshAgents().catch(error => toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true}));
}

/* ==================== 设置页的 agent 一栏：接入新 agent、不再管理 ==================== */

/* 正在管理的 agent 一行一个；下面是接口发现的新 agent 和已经忽略的。
   忽略名单后台会改成对象数组（带名字、目录、技能数、原因）；还是编号数组时跳过不显示。 */
function ignoredAgents(view) {
  return (view?.ignored || []).filter(item => item && typeof item === 'object');
}

function renderAgents() {
  const view = state.agentsView;
  const discovery = view?.discovery || {};
  const locked = writeBusy || !state.table?.write_allowed ? ' disabled' : '';
  $('agents-scan').disabled = Boolean(discovery.running || writeBusy);
  $('agents-scan').setAttribute('aria-busy', String(Boolean(discovery.running)));
  $('agents-scan').querySelector('span').textContent = discovery.running ? '正在扫描…' : '重新扫描 Agent';
  const checked = discovery.checked_at ? `上次检查：${new Date(discovery.checked_at).toLocaleString('zh-CN')}` : '';
  // 下面还列着可以接入的，就说还有几个，不说「没有更多」。
  const joinable = (view?.suggested || []).length;
  const found = discovery.message === '没有更多新的 Agent' && joinable ? `有 ${joinable} 个 Agent 可以接入` : discovery.message;
  $('agents-scan-status').textContent = discovery.error || [found, checked].filter(Boolean).join(' · ')
    || '每次打开都会自动检查新安装的 Agent，也可以重新扫描。';
  if (discovery.error) appendFeedback($('agents-scan-status'), discovery.error_id);
  const managed = view?.managed || [];
  const suggested = view?.suggested || [];
  const ignored = ignoredAgents(view);
  $('agents-empty').hidden = !view || managed.length > 0;
  $('agents-managed').innerHTML = managed.map(agent => {
    const shared = (agent.shared_with || []).map(nameOf);
    const info = [
      escape(agent.activation_text || ''),
      shareHtml(shared, `${nameOf(agent.id)} 与${shared.join('、')} 存在共用的技能文件夹。`),
    ].filter(Boolean).join(' · ');
    const leave = agent.can_leave
      ? `<button class="btn btn-small btn-quiet" data-agent-leave="${escape(agent.id)}"${locked}>不再管理…</button>`
      : `<span class="item-note agent-share">${icon('lock')}至少保留一个</span>`;
    return `<div class="item-row">
      <div>
        <div class="item-title">${swatch(agent.id)} ${escape(agent.name)}</div>
        <div class="item-note">${info}</div>
      </div>
      <span class="item-end">${leave}</span>
    </div>`;
  }).join('');

  // 新发现的 agent：先列名字与识别依据，接入时再核对技能数量。
  const row = (agent, action) => {
    const found = agent.skill_count === undefined ? '' : `找到 ${number(agent.skill_count)} 个技能`;
    const where = rootsText(agent.skill_roots);
    const why = [where ? `在 ${where} 里${found}` : found, agent.reason].filter(Boolean).join('。');
    return `<div class="item-row">
      <div>
        <div class="item-title">${escape(agent.name)}${agent.ignored ? ' <span class="tag tag-quiet">已忽略</span>' : ''}</div>
        <div class="item-note">${agent.skill_count === undefined ? '' : `${number(agent.skill_count)} 个技能`}${why ? hint(why) : ''}</div>
      </div>
      <span class="item-end">${action}</span>
    </div>`;
  };
  $('agents-suggested-box').hidden = !suggested.length;
  $('agents-suggested').innerHTML = suggested.map(agent => row(agent,
    `${agentJoinButton(agent)}<button class="btn btn-small" data-agent-ignore="${escape(agent.id)}"${locked}>忽略</button>`)).join('');
  $('agents-ignored-box').hidden = !ignored.length;
  $('agents-ignored').innerHTML = ignored.map(agent => row({...agent, ignored: true}, agentJoinButton(agent))).join('');
}

$('agents-scan').addEventListener('click', async () => {
  if (state.agentsView?.discovery?.running || writeBusy) return;
  $('agents-scan').disabled = true;
  $('agents-scan-status').textContent = '正在扫描 Agent…';
  try {
    await api('/api/agents/scan', {});
    await refreshAgents();
  } catch (error) {
    state.agentsView.discovery = {...state.agentsView.discovery, running: false, error_id: error.error_id, error: error.message + '，请重试。'};
    renderAgents();
  }
});

/* 还没整理过时，agent 一栏指回技能页的首次整理。 */
$('agents-migration-link').addEventListener('click', () => showPage('skills'));

/* 不再管理：先预览，确认框里说明会失去哪些技能，再写入。 */
async function leaveAgent(id) {
  let plan;
  try {
    plan = await api('/api/agents/leave/preview', {agent: id});
  } catch (error) {
    toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
    return;
  }
  const lost = plan.lost_skills || [];
  const ok = await confirmDialog({
    title: `不再管理 ${nameOf(id)}？`,
    lines: [plan.message],
    groups: lost.length ? [{label: `${nameOf(id)} 以后看不到这几个技能`, items: lost.map(name => ({name}))}] : [],
    note: '以后可以在设置里重新接入。',
    okText: '不再管理',
  });
  if (!ok) return;
  await runWrite({
    button: document.querySelector(`[data-agent-leave="${id}"]`),
    busyText: '正在处理…',
    work: async () => {
      const result = await api('/api/agents/leave/apply', {agent: id, plan_id: plan.plan_id, revision: plan.revision, confirmed: true});
      await refreshEverything();
      return result;
    },
    success: result => ({
      text: result.message || `不再管理 ${nameOf(id)}`,
      undo: undoButton => undoOperation(result.id, {skills: lost, message: result.message, button: undoButton}),
    }),
  });
}

/* 忽略建议：不弹确认框，写完在提示条上给撤销。 */
async function ignoreAgent(id) {
  const button = document.querySelector(`[data-agent-ignore="${id}"]`);
  await runWrite({
    button,
    busyText: '正在忽略…',
    work: async () => {
      const plan = await api('/api/agents/ignore/preview', {agent: id});
      const result = await api('/api/agents/ignore/apply', {agent: id, plan_id: plan.plan_id, revision: plan.revision, confirmed: true});
      await refreshEverything();
      return result;
    },
    success: result => ({
      text: result.message || `已忽略 ${nameOf(id)}`,
      undo: undoButton => undoOperation(result.id, {message: result.message, button: undoButton}),
    }),
  });
}

let joinPlan = null;
let joiningAgent = null;

/* 已发现的 agent 一次点击完成读取和接入；只有新技能存在多份不同内容时才需要选版本。 */
async function joinAgent(id, button) {
  if (writeBusy || !state.table?.write_allowed) return;
  joiningAgent = {id, text: '正在读取…'};
  let choicePlan = null;
  let sharedNames = [];
  await runWrite({
    button, busyText: '正在读取…', taskText: `正在读取 ${nameOf(id)} 的技能…`,
    work: async () => {
      renderRailNotes();
      renderAgents();
      const plan = await api('/api/agents/join/preview', {agents: [id]});
      if (plan.skills.some(skill => skill.action === 'choose' && !skill.options.some(option => option.id === 'store'))) {
        choicePlan = {...plan, requests: [id]};
        return null;
      }
      const profiles = plan.profiles || [];
      sharedNames = profiles.filter(profile => profile.id !== id).map(profile => profile.name).filter(Boolean);
      if (!profiles.length) sharedNames = (plan.agents || []).filter(agent => agent !== id).map(nameOf);
      const together = sharedNames.join('、');
      joiningAgent.text = together ? `正在接入，一并接入 ${together}…` : '正在接入…';
      setTask('write', {text: together ? `正在接入 ${nameOf(id)}，一并接入 ${together}…` : `正在接入 ${nameOf(id)}…`});
      renderRailNotes();
      renderAgents();
      const result = await api('/api/agents/join/apply', {
        agents: [id], plan_id: plan.plan_id, revision: plan.revision, confirmed: true,
      });
      await refreshEverything();
      await refreshAgents();
      return result;
    },
    success: result => {
      if (!result) return null;
      const missing = sharedNames.filter(name => !(result.message || '').includes(name));
      const text = result.message || '新 Agent 已接入';
      return {
        text: missing.length ? `${text}，一并接入 ${missing.join('、')}` : text,
        reminder: newSessionReminderText(result.new_session_agents || [], 'update'),
        reminderSource: result.id ? {operationIds: [result.id], agents: result.new_session_agents || [], kind: 'update'} : null,
        undo: undoButton => undoOperation(result.id, {message: result.message, button: undoButton}),
      };
    },
  });
  joiningAgent = null;
  if (choicePlan) {
    joinPlan = choicePlan;
    renderJoin(joinPlan);
    $('agents-join-dialog').showModal();
  }
}

async function showJoinPreview(agents) {
  if (writeBusy) return;
  try {
    joinPlan = await api('/api/agents/join/preview', {agents});
    joinPlan.requests = agents;
  } catch (error) {
    toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
    return;
  }
  renderJoin(joinPlan);
  $('agents-join-dialog').showModal();
}

$('agent-add-submit').addEventListener('click', async () => {
  const name = $('agent-add-name').value.trim();
  const folder = $('agent-add-folder').value.trim();
  if (!name || !folder) {
    toast({text: '请填写名字和技能文件夹。', tone: 'error', sticky: true});
    return;
  }
  await showJoinPreview([{name, skill_root: folder}]);
});

$('agents-managed').addEventListener('click', event => {
  const button = event.target.closest('[data-agent-leave]');
  if (button) leaveAgent(button.dataset.agentLeave);
});

/* 只提交用户点选的 agent；后台计算共用目录需要一起接入的完整名单。 */
for (const id of ['rail-notes', 'agents-suggested', 'agents-ignored']) {
  $(id).addEventListener('click', event => {
    const join = event.target.closest('[data-agent-join]');
    const ignore = event.target.closest('[data-agent-ignore]');
    if (join) joinAgent(join.dataset.agentJoin, join);
    else if (ignore) ignoreAgent(ignore.dataset.agentIgnore);
  });
}

/* 每一类的解释放进说明图标，主行只留“这一类：几个”。 */
const JOIN_ACTIONS = [
  ['linked', '已经在用技能库', '直接记下分配。'],
  ['link', '内容一致，改成统一管理', '改为使用技能库里的那份。'],
  ['import', '收进技能库', '技能库里还没有，会添加进去。'],
  ['choose', '内容不同，需要你选', '每一条单独选，默认保留技能库里的版本。'],
  ['skipped', '原样留着', '这些内容不动。'],
];

function joinRows(plan, action) {
  return plan.skills.filter(skill => skill.action === action);
}

function joinChoiceRow(skill) {
  const options = skill.options.map(option => `<p class="join-option"><label class="check">
    <input type="radio" name="join-choice-${escape(skill.name)}" data-join-choice="${escape(skill.name)}" value="${escape(option.id)}" ${option.id === skill.default ? 'checked' : ''}>
    ${option.origin === 'store' ? '用技能库里的（默认）' : '用这个 Agent 里的'}</label>
    <span class="mono">${pathLabel(option.path)}</span></p>`).join('');
  return `<details class="fold fold-inner join-choice" data-join-row="${escape(skill.name)}">
    <summary>${escape(skill.name)} <span class="tag tag-quiet">内容不同</span></summary>
    <p class="item-note">${escape(skill.reason)}</p>
    ${options}
    ${skill.comparison ? `<details class="fold fold-inner"><summary data-join-compare="${escape(skill.name)}">看看差别</summary><pre></pre></details>` : ''}
    <p class="item-note" data-join-warn hidden>选择此版本后，所有已分配的 Agent 将统一使用此内容。</p>
    <p class="item-note">${(skill.entries || []).map(pathLabel).join('、')}</p>
  </details>`;
}

function renderJoin(plan) {
  $('join-summary').textContent = (plan.profiles || []).map(profile => `${profile.name}（${rootsLabel(profile.skill_roots)}）`).join('；')
    || '本次没有待接入的 Agent。';
  $('join-counts').innerHTML = JOIN_ACTIONS.map(([action, label, note]) => {
    const count = joinRows(plan, action).length;
    return count ? `<p><strong>${escape(label)}：${count} 个</strong>${hint(note)}</p>` : '';
  }).join('') || '<p class="item-note">没有读到任何技能。</p>';
  $('join-choices').innerHTML = joinRows(plan, 'choose').map(joinChoiceRow).join('');
  const skipped = plan.skipped || [];
  $('join-skipped-box').hidden = !skipped.length;
  $('join-skipped').innerHTML = skipped.map(item => `<p class="mono">${pathLabel(item.path)} · ${escape(item.reason)}</p>`).join('');
  $('join-message').textContent = `${(plan.skills || []).length} 个技能会分配给 ${(plan.profiles || []).map(profile => profile.name).join('、')}。`;
  $('join-apply').disabled = false;
}

$('join-close').addEventListener('click', () => $('agents-join-dialog').close());

$('join-choices').addEventListener('change', event => {
  const input = event.target.closest('[data-join-choice]');
  if (!input) return;
  const row = input.closest('[data-join-row]');
  if (row) row.querySelector('[data-join-warn]').hidden = input.value === 'store';
});

$('join-choices').addEventListener('click', async event => {
  const name = event.target.dataset.joinCompare;
  if (!name) return;
  const pre = event.target.parentElement.querySelector('pre');
  if (pre.textContent) return;
  const skill = (joinPlan?.skills || []).find(item => item.name === name);
  pre.textContent = skill?.comparison || '两份内容没有文本差别。';
});

$('join-apply').addEventListener('click', async event => {
  if (!joinPlan) return;
  const choices = Object.fromEntries([...document.querySelectorAll('[data-join-choice]:checked')].map(input => [input.dataset.joinChoice, input.value]));
  await runWrite({
    button: event.currentTarget,
    busyText: '正在接入…',
    onError: error => { $('join-message').innerHTML = escape(error.message) + feedbackButton(error.error_id); },
    work: async () => {
      const result = await api('/api/agents/join/apply', {agents: joinPlan.requests, plan_id: joinPlan.plan_id, revision: joinPlan.revision, choices, confirmed: true});
      $('agents-join-dialog').close();
      joinPlan = null;
      await refreshEverything();
      return result;
    },
    success: result => ({
      text: result.message || '新 Agent 已接入',
      reminder: newSessionReminderText(result.new_session_agents || [], 'update'),
      reminderSource: result.id ? {operationIds: [result.id], agents: result.new_session_agents || [], kind: 'update'} : null,
      undo: undoButton => undoOperation(result.id, {message: result.message, button: undoButton}),
    }),
  });
});

/* ==================== 技能详情：右侧面板 ==================== */

function entriesFor(name) {
  const rows = [];
  for (const root of state.inventory?.roots || []) {
    if (root.category !== 'user') continue;
    for (const skill of root.skills || []) {
      if (skill.name === name) rows.push({root, skill});
    }
  }
  return rows;
}

function renderDetail(assignmentsOnly = false) {
  const skill = state.table?.skills.find(s => s.name === state.detail);
  if (!skill) { closeDetail(); return; }
  $('detail-title').textContent = skill.title || skill.name;
  if (skill.read_only) {
    $('detail-body').innerHTML = `<p class="detail-summary">由 ${escape(skill.owner)} 维护，Skill Pilot 只读展示。</p>
      <p class="item-note">${skill.external_missing ? '暂未找到可用入口，请在原应用中检查安装。' : '入口保持原样，更新和启用请在原应用中操作。'}</p>
      <h3 class="sub-title">Agent 使用情况</h3><div class="who">${state.agents.map(agent =>
        `<div class="who-row"><span class="who-name">${swatch(agent.id)}${escape(agent.name)}</span><p>${skill.assigned_agents.includes(agent.id) ? '已启用' : '未启用'}</p></div>`).join('')}</div>
      ${skill.version ? `<p class="item-note">技能版本：${escape(skill.version)}</p>` : ''}
      <h3 class="sub-title">Agent 实际读取的说明</h3><p class="detail-desc">${escape(skill.description)}</p>`;
    return;
  }
  const locked = Boolean(writeBusy) || !state.table.write_allowed;
  const disabledFor = new Set(state.agents.filter(agent => (state.inventory?.disabled?.[agent.id]?.names || []).includes(skill.name)).map(agent => agent.id));

  const who = state.agents.map(agent => {
    const job = assignmentJobAt(skill.name, agent.id);
    const jobChange = job ? assignmentJobChange(job, skill.name, agent.id) : null;
    const on = jobChange ? jobChange.enabled : assignedAfter(skill.name, agent.id);
    const pending = !job && on !== assignedNow(skill.name, agent.id);
    let text;
    if (job && !jobCalm(job)) text = job.status === 'running' ? '处理中：已提交，正在写入' : '排队中：已提交，等待处理';
    else if (rowWaits(pending)) text = pendingNote(skill.name, agent.id);
    else if (!on) text = cellNote(skill, agent) || (disabledFor.has(agent.id) ? `${agent.name} 中已停用` : '未启用');
    else text = '已启用';
    if (skill.plugin_notes?.[agent.id]) text += '。' + skill.plugin_notes[agent.id];
    return `<div class="who-row${rowWaits(pending) ? ' is-pending' : ''}${job ? ' is-job' : ''}">
      <span class="who-name">${swatch(agent.id)}${escape(agent.name)}</span>
      <p${rowWaits(pending) ? ' class="is-pending"' : ''}>${escape(text)}</p>
      ${switchHtml(skill, agent, on, rowWaits(pending), locked || Boolean(job), job)}
    </div>`;
  }).join('');

  const whoProjects = (state.projects || []).map(project => {
    const job = projectJobAt(skill.name, project.id);
    const jobChange = job ? projectJobChange(job, skill.name, project.id) : null;
    const on = jobChange ? jobChange.enabled : projectAssignedAfter(skill.name, project.id);
    const pending = !job && on !== projectAssignedNow(skill.name, project.id);
    const unavailable = Boolean(project.missing || project.blocked);
    let text;
    if (project.missing) text = '未找到文件夹';
    else if (project.blocked) text = '位置需核对';
    else if (job && !jobCalm(job)) text = job.status === 'running' ? '处理中：已提交，正在写入' : '排队中：已提交，等待处理';
    else if (rowWaits(pending)) text = on ? '待应用：即将启用到此项目' : '待应用：即将从此项目撤下（保留本地文件）';
    else text = on ? '已启用' : '未启用';
    return `<div class="who-row${rowWaits(pending) ? ' is-pending' : ''}${job ? ' is-job' : ''}">
      <span class="who-name">${icon('folder')}${escape(project.name)}</span>
      <p${rowWaits(pending) ? ' class="is-pending"' : ''}>${escape(text)}</p>
      ${projectSwitchHtml(skill, project, on, rowWaits(pending), locked || unavailable || Boolean(job), job)}
    </div>`;
  }).join('');

  // 拨动详情里的开关时，只更新状态和说明，保留正在滑动的按钮。
  if (assignmentsOnly) {
    const patchWho = (selector, markup, attr) => {
      const box = $('detail-body').querySelector(selector);
      if (!box) return !markup;
      const rows = [...box.querySelectorAll('.who-row')];
      const template = document.createElement('template');
      template.innerHTML = markup;
      const next = [...template.content.children];
      if (rows.length !== next.length || rows.some((row, index) => row.querySelector('.switch')?.dataset?.[attr] !== next[index].querySelector('.switch')?.dataset?.[attr])) return false;
      rows.forEach((row, index) => {
        row.className = next[index].className;
        row.querySelector('p').replaceWith(next[index].querySelector('p'));
        const button = row.querySelector('.switch'), updated = next[index].querySelector('.switch');
        button.className = updated.className;
        button.setAttribute('aria-checked', updated.getAttribute('aria-checked'));
        button.setAttribute('aria-label', updated.getAttribute('aria-label'));
        button.disabled = updated.disabled;
      });
      return true;
    };
    if (patchWho('.who-agents', who, 'agent') && patchWho('.who-projects', whoProjects, 'project')) return;
  }

  const requires = skill.requires.map(name => `<span class="chip"><button data-open="${escape(name)}">${escape(titleOf(name))}</button>
      <button class="chip-x" data-dep-remove="${escape(skill.name)}" data-dep-name="${escape(name)}"
        aria-label="${escape('移除依赖项 ' + titleOf(name))}" ${locked ? 'disabled' : ''}>移除</button></span>`).join('');
  const requiredBy = (state.table?.skills || []).filter(s => s.requires.includes(skill.name))
    .map(s => `<span class="chip chip-solo"><button data-open="${escape(s.name)}">${escape(titleOf(s.name))}</button></span>`).join('');
  const options = (state.table?.skills || [])
    .filter(s => s.name !== skill.name && !skill.requires.includes(s.name))
    .sort((a, b) => compareZh(titleOf(a.name), titleOf(b.name)))
    .map(s => `<option value="${escape(s.name)}">${escape(s.title ? `${s.title}（${s.name}）` : s.name)}</option>`).join('');

  const entries = entriesFor(skill.name).map(({root, skill: entry}) => {
    const manual = (entry.manual_only_for || []).map(nameOf);
    const status = [
      entry.broken ? '链接已失效' : entry.kind === 'link' ? '共享技能入口' : '存放完整文件',
      (root.readers || []).map(nameOf).join(' / '),
      manual.length ? `${manual.join('、')} 只允许手动调用` : '',
      entry.model_invocable === false ? '只允许手动调用' : '',
      entry.name_mismatch ? '名称与文件夹名称不同' : '',
      entry.warning || '',
    ].filter(Boolean).join(' · ');
    return `<li><p class="entry-path">${pathLabel(entry.path)}</p><p class="entry-status">${escape(status)}</p></li>`;
  }).join('');

  const update = updateRow(skill.name);
  const teamCard = storeCard(skill.source?.team?.key);
  const suggestLocalHtml = teamCard?.kind === 'files'
    ? `<section class="store-get store-get-quiet"><p class="store-get-line">${icon('team')}<span>团队商店 · 第 ${number(teamCard.revision || 1)} 版</span></p>
      ${teamCard.can_suggest ? `<div class="store-get-actions"><button class="btn btn-small" type="button" data-store-suggest="${escape(teamCard.key)}"${locked ? ' disabled' : ''}>AI 帮我提改进</button></div>` : ''}</section>` : '';
  const tags = detailTagsHtml(skill, locked || detailTagBusy);
  const zh = skill.description_zh;
  // 有些说明本来就是中文，这时没有“英文原文”可说
  const original = /[\u4e00-\u9fff]/.test(skill.description) ? '查看原文' : '查看英文原文';

  $('detail-body').innerHTML = `
    ${skill.title ? `<p class="detail-id">${escape(skill.name)}</p>` : ''}
    ${update ? detailUpdateHtml(update) : ''}
    ${suggestLocalHtml}
    ${skill.summary ? `<p class="detail-summary">${escape(skill.summary)}</p>` : ''}
    ${tags}

    <h3 class="sub-title">Agent 分配情况</h3>
    <div class="who who-agents">${who}</div>
    ${whoProjects ? `<h3 class="sub-title">项目分配情况</h3><div class="who who-projects">${whoProjects}</div>` : ''}

    <h3 class="sub-title">前置依赖${hint('启用此技能时，所依赖的技能将一并启用。')}</h3>
    ${requires ? `<div class="chips">${requires}</div>` : `<p class="item-note">${icon('link')} 无前置依赖</p>`}
    <details class="fold fold-inner">
      <summary>添加依赖项</summary>
      <p class="row-wrap">
        <select id="dep-select" class="input" aria-label="选择前置依赖"><option value="">选择技能…</option>${options}</select>
        <button class="btn btn-small" id="dep-add" data-dep-add="${escape(skill.name)}" disabled>${icon('plus')}<span>添加依赖</span></button>
        ${hint(`添加后，已启用「${titleOf(skill.name)}」的 Agent 将一并启用此依赖，支持撤销。`)}
      </p>
    </details>
    ${requiredBy ? `<h3 class="sub-title">被以下技能依赖</h3><div class="chips">${requiredBy}</div>` : ''}

    <h3 class="sub-title">${zh ? '说明' : 'Agent 实际读取的说明'} <span class="sub-note">· 约 ${tokenText(skill.description_tokens)} Token</span>${hint('Agent 启动新对话时会加载此说明，Token 按文本长度估算。')}</h3>
    ${zh ? `<p class="detail-desc">${escape(zh)}</p>
      <details class="fold fold-inner"><summary>${original}（Agent 实际读取的文本）</summary><p class="detail-desc">${escape(skill.description)}</p></details>`
      : `<p class="detail-desc">${escape(skill.description)}</p>`}

    <h3 class="sub-title">其他</h3>
    <p><button class="btn btn-small btn-quiet" data-release="${escape(skill.name)}" ${locked ? 'disabled' : ''}>不再管理（保留原文件）</button></p>
    <dl class="detail-list">
      <dt>来源</dt><dd>${escape(skill.source_label || '未记录')}</dd>
      <dt>本地修改</dt><dd>${skill.local_modified ? `${icon('edit')} 已修改${hint('此技能已有本地修改，更新前需选择保留的内容。')}` : `${icon('check-circle')} 未修改`}</dd>
      <dt>更新提醒</dt><dd><div class="segmented watch-modes" role="group" aria-label="更新提醒">${['all', 'description', 'off'].map(mode => {
        const label = {all: '全部提醒', description: '说明变了才提醒', off: '不提醒'}[mode];
        const on = (skill.update_watch || 'all') === mode;
        return `<button class="seg" type="button" data-watch="${mode}" data-watch-skill="${escape(skill.name)}" aria-pressed="${on}" ${!on && locked ? 'disabled' : ''}>${escape(label)}</button>`;
      }).join('')}</div></dd>
      <dt>分组</dt><dd>${escape(groupOf(skill.name))}</dd>
    </dl>

    <details class="fold fold-inner">
      <summary data-hint="包含本地文件路径与入口状态，供排查参考。">技术细节</summary>
      <dl class="detail-list">
        <dt>存放位置</dt><dd class="mono">${pathLabel(homePath() + '/.skill-pilot/store/' + skill.name)}</dd>
      </dl>
      ${entries ? `<ul class="entry-list">${entries}</ul>` : '<p class="item-note">未找到此技能在 Agent 目录中的入口。</p>'}
    </details>`;
}

let detailOpener = null;
let detailHeld = [];
let detailScrollLock = null;

/* 折叠起来的内容不能走到；折叠标题本身还在，可以展开。 */
function closedDetailsHides(element) {
  const summary = element.closest('summary');
  let node = summary ? summary.parentElement?.parentElement : element.parentElement;
  while (node) {
    if (node.tagName === 'DETAILS' && !node.open) return true;
    node = node.parentElement;
  }
  return false;
}

/* 面板里能用 Tab 走到的控件。禁用的、藏起来的、折叠起来的都不算。 */
function detailTabbables(panel) {
  return [...panel.querySelectorAll('*')].filter(element => {
    if (element.tabIndex < 0 || element.disabled) return false;
    if (element.tagName === 'INPUT' && String(element.type || '').toLowerCase() === 'hidden') return false;
    if (element.tagName === 'A' && !element.hasAttribute('href')) return false;
    if (element.closest('[hidden]')) return false;
    if (closedDetailsHides(element)) return false;
    return true;
  });
}

/* 详情开着时，Tab 和 Shift+Tab 只在面板里转圈，焦点不落到遮罩后面。 */
function trapDetailTab(event) {
  const panel = $('detail-panel');
  // 开始收起后就不再拦 Tab，免得焦点被拉回正在消失的面板。
  if (!(state.detail || state.storeDetail) || panel.hidden) return;
  const items = detailTabbables(panel);
  if (!items.length) {
    event.preventDefault();
    return;
  }
  const first = items[0];
  const last = items[items.length - 1];
  const active = document.activeElement;
  const inside = panel.contains(active);
  const atStart = !inside || active === first;
  const atEnd = !inside || active === last;
  if (event.shiftKey ? atStart : atEnd) {
    event.preventDefault();
    (event.shiftKey ? last : first).focus();
  }
}

/* 详情开着时，后面的页面不能被点到，也不能被键盘走到。
   确认框另外盖在上面，不在这里拦。 */
function detailBackground() {
  return [...document.body.children].filter(element =>
    element.id !== 'detail-panel' && element.id !== 'panel-scrim' && element.id !== 'tip'
      && element.tagName !== 'DIALOG' && element.tagName !== 'DATALIST');
}

/* 详情开着时，后面的页面不再跟着翻页键滚动；面板里的长内容仍可自己滚动。 */
function setDetailScrollLock(lock) {
  const root = document.documentElement;
  if (lock) {
    if (detailScrollLock) return;
    detailScrollLock = {root: root.style.overflow, body: document.body.style.overflow};
    root.style.overflow = 'hidden';
    document.body.style.overflow = 'hidden';
    return;
  }
  if (!detailScrollLock) return;
  root.style.overflow = detailScrollLock.root;
  document.body.style.overflow = detailScrollLock.body;
  detailScrollLock = null;
}

function holdDetailBackground(hold) {
  if (hold) {
    if (detailHeld.length) return;
    detailHeld = detailBackground().filter(element => !element.inert);
    for (const element of detailHeld) element.inert = true;
    setDetailScrollLock(true);
    return;
  }
  for (const element of detailHeld) if (element.isConnected) element.inert = false;
  detailHeld = [];
  setDetailScrollLock(false);
}

function openDetail(name) {
  if (state.detail !== name || $('detail-panel').hidden) detailOpener = document.activeElement?.closest('#skills-list, #updates-unchecked, #cleanup-rows') ? document.activeElement : null;
  state.detail = name;
  renderDetail();
  showDetailPanel(() => state.detail === name);
  if (state.inventory === null && typeof refreshInventory === 'function') {
    refreshInventory();
  }
  if (state.team?.configured && !state.store && !state.storeError) {
    loadStore().then(() => { if (state.detail === name) renderDetail(); }).catch(() => {});
  }
}

/* 技能详情和团队商店的详情共用这块面板。stillOpen 判断动画开始前用户有没有换走。 */
function renderSuggestDiffLines(text) {
  return String(text || '').split('\n').map(line => {
    const escaped = escape(line);
    if (line.startsWith('+++ ') || line.startsWith('--- ') || line.startsWith('@@')) {
      return `<span class="suggest-diff-meta">${escaped}</span>`;
    }
    if (line.startsWith('+')) return `<span class="suggest-diff-add">${escaped}</span>`;
    if (line.startsWith('-')) return `<span class="suggest-diff-del">${escaped}</span>`;
    return `<span>${escaped}</span>\n`;
  }).join('');
}

function suggestFilesHtml(summary, files, blocked = []) {
  const added = summary?.added?.length || 0;
  const modified = summary?.modified?.length || 0;
  const removed = summary?.removed?.length || 0;
  const chips = [
    added ? `<span class="tag tag-ok">新增 ${number(added)} 个文件</span>` : '',
    modified ? `<span class="tag">修改 ${number(modified)} 个文件</span>` : '',
    removed ? `<span class="tag tag-warn">删除 ${number(removed)} 个文件</span>` : '',
    summary?.unchanged_count ? `<span class="tag tag-quiet">未变 ${number(summary.unchanged_count)} 个</span>` : '',
  ].filter(Boolean).join('');
  const scriptWarn = summary?.has_scripts
    ? `<div class="banner banner-warn">${icon('warning')} 这次改动包含脚本或可执行文件，请逐行核对内容。</div>` : '';
  const blockedHtml = blocked.length
    ? `<details class="fold"><summary>已自动拦下 ${number(blocked.length)} 个疑似敏感文件</summary><ul class="list">${blocked.map(item =>
      `<li><span class="mono">${escape(item.path)}</span> — ${escape(item.reason)}</li>`).join('')}</ul></details>` : '';
  const statusMap = {added: ['tag-ok', '新增'], modified: ['tag', '修改'], removed: ['tag-warn', '删除']};
  const fileRows = (files || []).map((file, index) => {
    const [tone, label] = Object.hasOwn(statusMap, file.status) ? statusMap[file.status] : ['tag-quiet', '有改动'];
    const badges = [
      `<span class="tag ${tone}">${escape(label)}</span>`,
      file.is_script ? '<span class="tag tag-warn">脚本/可执行</span>' : '',
      file.mode_changed ? '<span class="tag tag-quiet">权限有变</span>' : '',
      file.truncated ? '<span class="tag tag-quiet">部分省略</span>' : '',
    ].filter(Boolean).join('');
    const preview = file.binary
      ? `<p class="muted" style="padding:10px 12px;margin:0">${escape(file.preview || '这是非文本文件，无法显示文字改动。')}</p>`
      : `<pre class="suggest-diff">${renderSuggestDiffLines(file.preview)}</pre>`;
    return `<details class="suggest-file"${index === 0 ? ' open' : ''}>
      <summary><span class="suggest-file-path">${escape(file.path)}</span>${badges}</summary>
      ${preview}
    </details>`;
  }).join('');
  return `<div class="suggest-summary">${chips}</div>${scriptWarn}${blockedHtml}<div class="suggest-files">${fileRows || '<p class="muted">没有文件改动。</p>'}</div>`;
}

let suggestDialogState = null;

async function suggestionAi(body, active) {
  const route = '/api/team/suggestions/ai';
  let job = await api(route, body);
  while (job.running && active()) {
    await new Promise(nextLabelPoll);
    if (!active()) return {};
    job = await api(route + '?id=' + encodeURIComponent(job.id));
  }
  return job;
}

async function openSuggestDialog(cardKey) {
  const readOnly = state.table ? !state.table.write_allowed : !state.writeAllowed;
  if (readOnly) {
    toast({text: '只读预览，不能提交改进建议。', tone: 'warn'});
    return;
  }
  suggestDialogState = {cardKey, review: '', busy: false};
  $('store-suggest-title').textContent = '提交改进建议';
  $('store-suggest-lead').textContent = '正在比对本机技能与线上最新版本…';
  $('store-suggest-body').innerHTML = '<p class="muted" role="status">正在读取文件改动…</p>';
  $('store-suggest-note-wrap').hidden = true;
  $('store-suggest-note').value = '';
  $('store-suggest-message').textContent = '';
  $('store-suggest-message').hidden = true;
  $('store-suggest-submit').disabled = true;
  const dialog = $('store-suggest-dialog');
  if (!dialog.open) dialog.showModal();
  const current = suggestDialogState;
  try {
    const data = await api('/api/team/suggestions/preview', {card_key: cardKey});
    if (suggestDialogState !== current) return;
    current.review = data.review || '';
    const revText = data.base_revision ? `（基于第 ${number(data.base_revision)} 版）` : '';
    const staleHint = data.stale
      ? '<p class="row-note">提示：你修改的是较早版本，下方已与线上最新版比较。</p>' : '';
    $('store-suggest-lead').textContent = `「${data.title || data.skill_name}」将提交给 ${data.target_member_name} 审核${revText}。采纳后团队会看到你的名字。`;
    $('store-suggest-body').innerHTML = '<p class="row-note" role="status"></p><button class="btn btn-small" type="button" hidden>重试</button>' + staleHint + suggestFilesHtml(data.summary, data.files, data.blocked || []);
    $('store-suggest-note-wrap').hidden = false;
    $('store-suggest-submit').disabled = false;
    $('store-suggest-note').focus();
    const status = $('store-suggest-body').firstElementChild;
    const retry = status.nextElementSibling;
    const active = () => suggestDialogState === current;
    retry.onclick = async () => {
      retry.hidden = true;
      status.textContent = 'AI 正在整理改进说明…';
      const job = await suggestionAi({review: current.review}, active).catch(() => ({retry: true}));
      if (!active()) return;
      if (job.summary && !$('store-suggest-note').value) $('store-suggest-note').value = job.summary;
      status.textContent = job.summary ? '' : [job.message, '直接对你的 Agent 说：「帮我提这项技能的改进」。'].filter(Boolean).join(' ');
      retry.hidden = !job.retry;
    };
    await retry.onclick();
  } catch (error) {
    if (suggestDialogState !== current) return;
    $('store-suggest-lead').textContent = '';
    $('store-suggest-body').innerHTML = `<p class="row-note is-error" role="alert">${escape(error.message)}${feedbackButton(error.error_id)}</p>`;
  }
}

$('store-suggest-close')?.addEventListener('click', () => {
  if (suggestDialogState?.busy) return;
  $('store-suggest-dialog').close();
});
$('store-suggest-dialog')?.addEventListener('cancel', event => {
  if (suggestDialogState?.busy) event.preventDefault();
});
$('store-suggest-dialog')?.addEventListener('close', () => { suggestDialogState = null; });
$('store-suggest-dialog')?.querySelector('form')?.addEventListener('submit', event => event.preventDefault());

$('store-suggest-submit')?.addEventListener('click', async event => {
  if (!suggestDialogState || suggestDialogState.busy || !suggestDialogState.review) return;
  const message = $('store-suggest-note').value.trim();
  if (!message) {
    $('store-suggest-message').textContent = '请填写修改说明，方便原作者了解这次改进。';
    $('store-suggest-message').hidden = false;
    $('store-suggest-note').focus();
    return;
  }
  $('store-suggest-message').hidden = true;
  suggestDialogState.busy = true;
  $('store-suggest-close').disabled = true;
  await withBusy(event.currentTarget, '正在提交…', async () => {
    try {
      const result = await api('/api/team/suggestions/submit', {review: suggestDialogState.review, message});
      $('store-suggest-dialog').close();
      await loadStore();
      renderTeam();
      const panel = $('detail-panel');
      if (panel && !panel.hidden) {
        const nextFocus = $('detail-body')?.querySelector('[data-store-suggest], [data-store-suggestions-open]')
          || $('detail-close');
        nextFocus?.focus({preventScroll: true});
      }
      toast({text: result.message || '改进建议已提交，等待原作者审核。'});
    } catch (error) {
      $('store-suggest-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
      $('store-suggest-message').hidden = false;
    } finally {
      if (suggestDialogState) suggestDialogState.busy = false;
      $('store-suggest-close').disabled = false;
    }
  });
});

let reviewDialogState = null;
let reviewListSequence = 0;
let reviewOpener = null;

function suggestionStatusLabel(status) {
  const map = {
    pending: ['tag-warn', '待审核'],
    accepted: ['tag-ok', '已采纳发布'],
    rejected: ['tag-quiet', '已退回'],
    withdrawn: ['tag-quiet', '已撤回'],
  };
  return Object.hasOwn(map, status) ? map[status] : ['tag-quiet', '未知状态'];
}

async function openReviewDialog({skill = '', role = 'incoming', opener = null} = {}) {
  reviewOpener = opener || document.activeElement;
  reviewDialogState = {skill, role, items: [], selectedId: '', detail: null, loading: true, detailLoading: false, busy: false};
  $('store-review-title').textContent = skill ? `「${skill}」的改进建议` : '改进建议';
  $('store-review-sub').textContent = role === 'incoming'
    ? '审阅同事提交的改进，可采纳并发布为新版，或退回保留原版。'
    : '查看你提交给原作者的改进建议及审核进度。';
  $('store-review-message').hidden = true;
  const dialog = $('store-review-dialog');
  if (!dialog.open) dialog.showModal();
  await loadReviewList();
}

async function loadReviewList() {
  if (!reviewDialogState) return;
  const current = reviewDialogState;
  const seq = ++reviewListSequence;
  current.loading = true;
  renderReviewDialog();
  try {
    const params = new URLSearchParams({role: current.role, status: 'all'});
    if (current.skill) params.set('skill', current.skill);
    const data = await api('/api/team/suggestions?' + params.toString());
    if (reviewDialogState !== current || seq !== reviewListSequence) return;
    current.items = data.suggestions || [];
    current.loading = false;
    const keep = current.items.find(item => item.id === current.selectedId);
    const first = keep || current.items.find(item => item.status === 'pending') || current.items[0];
    current.selectedId = first ? first.id : '';
    current.detail = null;
    renderReviewDialog();
    if (current.selectedId) await loadReviewDetail(current.selectedId);
  } catch (error) {
    if (reviewDialogState !== current || seq !== reviewListSequence) return;
    current.loading = false;
    $('store-review-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
    $('store-review-message').hidden = false;
    renderReviewDialog();
  }
}

async function loadReviewDetail(id) {
  if (!reviewDialogState || !id) return;
  const current = reviewDialogState;
  current.selectedId = id;
  current.detailLoading = true;
  current.detail = null;
  renderReviewDialog();
  try {
    const detail = await api('/api/team/suggestions/detail?id=' + encodeURIComponent(id));
    if (reviewDialogState !== current || current.selectedId !== id) return;
    current.detail = detail;
    current.detailLoading = false;
    renderReviewDialog();
  } catch (error) {
    if (reviewDialogState !== current || current.selectedId !== id) return;
    current.detailLoading = false;
    current.detail = {error: error.message || '没能读取建议详情，请稍后重试。', error_id: error.error_id};
    renderReviewDialog();
  }
}

function renderReviewDialog() {
  const st = reviewDialogState;
  if (!st) return;
  for (const btn of $('store-review-tabs').querySelectorAll('[data-review-role]')) {
    btn.setAttribute('aria-pressed', String(btn.dataset.reviewRole === st.role));
  }
  glideSelection($('store-review-tabs'));
  const listEl = $('store-review-list');
  const detailEl = $('store-review-detail');
  if (st.loading) {
    listEl.innerHTML = '<p class="muted" role="status">正在读取改进建议…</p>';
    detailEl.innerHTML = '';
    return;
  }
  if (!st.items.length) {
    listEl.innerHTML = `<p class="muted">${st.role === 'incoming' ? '暂无收到的改进建议。' : '暂未提交过改进建议。'}</p>`;
    detailEl.innerHTML = '<p class="muted">选择左侧条目查看改动详情。</p>';
    return;
  }
  listEl.innerHTML = st.items.map(item => {
    const [tone, label] = suggestionStatusLabel(item.status);
    const who = st.role === 'incoming' ? `${item.author_name} 提交` : `给 ${item.target_member_name}`;
    return `<button class="suggest-item" type="button" data-review-pick="${escape(item.id)}" aria-current="${item.id === st.selectedId}">
      <div class="suggest-item-top">
        <span class="suggest-item-title">${escape(item.skill_name)}</span>
        <span class="tag ${tone}">${escape(label)}</span>
      </div>
      <div class="suggest-item-meta">${escape(who)} · ${escape(friendlyDate(item.created_at))}${item.stale && item.status === 'pending' ? ' · 原版本已推进' : ''}</div>
      <p class="suggest-item-msg">${escape(item.message)}</p>
    </button>`;
  }).join('');

  if (st.detailLoading) {
    detailEl.innerHTML = '<p class="muted" role="status">正在读取改动对比…</p>';
    return;
  }
  const detail = st.detail;
  if (!detail) {
    detailEl.innerHTML = '<p class="muted">请选择一条建议查看详情。</p>';
    return;
  }
  if (detail.error) {
    detailEl.innerHTML = `<p class="row-note is-error" role="alert">${escape(detail.error)}${feedbackButton(detail.error_id)}</p>`;
    return;
  }
  const [tone, label] = suggestionStatusLabel(detail.status);
  const readOnly = state.table ? !state.table.write_allowed : !state.writeAllowed;
  const staleWarn = detail.status === 'pending' && detail.diff?.stale
    ? `<div class="banner banner-warn">${icon('warning')} 线上已更新到第 ${number(detail.current_revision || 1)} 版。${detail.role === 'incoming' ? '可请你的 Agent 融合改动，或退回建议。' : ''}</div>` : '';
  const reviewNoteInfo = detail.status !== 'pending' && detail.review_note
    ? `<p class="row-note">审核说明：${escape(detail.review_note)}</p>` : '';
  let actionBlock = '';
  if (detail.status === 'pending' && detail.role === 'incoming') {
    actionBlock = `<div class="suggest-review-actions">
      <label class="suggest-field"><span>审核说明（选填，退回时可说明原因）</span>
        <input id="store-review-note" type="text" class="input" maxlength="300" placeholder="例如：已合并并发布新版 / 暂不采纳，请补充说明"></label>
      ${!detail.diff?.stale && detail.team_made !== false ? `<label class="suggest-field"><span>给全组看的变化（选填，不填自动概括）</span>
        <input id="store-release-note" type="text" class="input" maxlength="80"${readOnly || st.busy ? ' disabled' : ''}></label>` : ''}
      ${detail.team_made === false ? '<p class="row-note">这个技能已关闭改进建议，可以退回。</p>' : ''}
      <div class="suggest-review-btns">
        <button class="btn" type="button" data-review-reject="${escape(detail.id)}"${readOnly || st.busy ? ' disabled' : ''}>退回</button>
        <button class="btn btn-primary" type="button" data-review-accept="${escape(detail.id)}"${readOnly || st.busy || detail.diff?.stale || detail.team_made === false ? ' disabled' : ''}>采纳并发布第 ${number((detail.current_revision || 1) + 1)} 版</button>
      </div>
      ${readOnly ? '<p class="row-note">只读预览，不能审核或发布技能。</p>' : ''}
    </div>`;
  } else if (detail.status === 'pending' && detail.role === 'outgoing') {
    actionBlock = `<div class="suggest-review-actions">
      <div class="suggest-review-btns">
        <button class="btn" type="button" data-review-withdraw="${escape(detail.id)}"${readOnly || st.busy ? ' disabled' : ''}>撤回这条建议</button>
      </div>
    </div>`;
  }
  const baseRevText = detail.base_revision
    ? ` · 基于第 ${number(detail.base_revision)} 版`
    : (detail.base_version ? ` · 基于较早版本（${String(detail.base_version).slice(0, 8)}）` : ' · 基于较早版本');
  detailEl.innerHTML = `
    <div class="suggest-detail-head">
      <div><strong>${escape(detail.skill_name)}</strong> <span class="muted">· ${escape(detail.author_name)} 提交于 ${escape(friendlyDate(detail.created_at))}${escape(baseRevText)}</span></div>
      <span class="tag ${tone}">${escape(label)}</span>
    </div>
    <p class="suggest-detail-msg">${escape(detail.message)}</p>
    ${detail.status === 'pending' && detail.role === 'incoming' ? '<button class="btn btn-small" type="button" data-review-ai>AI 帮我看</button><p class="suggest-detail-msg" role="status" data-review-summary></p>' : ''}
    ${reviewNoteInfo}
    ${staleWarn}
    ${detail.merged ? '<p class="row-note">原建议，发布时已融合。</p>' : ''}
    ${suggestFilesHtml(detail.diff?.summary, detail.diff?.files)}
    ${actionBlock}`;
}

$('store-review-tabs')?.addEventListener('click', event => {
  const btn = event.target.closest('[data-review-role]');
  if (!btn || !reviewDialogState || reviewDialogState.busy) return;
  reviewDialogState.role = btn.dataset.reviewRole;
  reviewDialogState.skill = '';
  $('store-review-title').textContent = '改进建议';
  $('store-review-sub').textContent = reviewDialogState.role === 'incoming'
    ? '审阅同事提交的改进，可采纳并发布为新版，或退回保留原版。'
    : '查看你提交给原作者的改进建议及审核进度。';
  loadReviewList();
});

$('store-review-list')?.addEventListener('click', event => {
  const btn = event.target.closest('[data-review-pick]');
  if (!btn || !reviewDialogState || reviewDialogState.busy) return;
  loadReviewDetail(btn.dataset.reviewPick);
});

$('store-review-detail')?.addEventListener('click', async event => {
  if (!reviewDialogState || reviewDialogState.busy) return;
  const aiBtn = event.target.closest('[data-review-ai]');
  if (aiBtn) {
    const detail = reviewDialogState.detail;
    const status = aiBtn.nextElementSibling;
    await withBusy(aiBtn, 'AI 正在看…', async () => {
      const job = await suggestionAi({id: detail.id, current_version: detail.current_version},
        () => status.isConnected && $('store-review-dialog').open).catch(error => ({message: error.message}));
      status.textContent = job.summary || job.message || '直接对你的 Agent 说：「审核团队建议」。';
    });
    return;
  }
  const acceptBtn = event.target.closest('[data-review-accept]');
  const rejectBtn = event.target.closest('[data-review-reject]');
  const withdrawBtn = event.target.closest('[data-review-withdraw]');
  if (!acceptBtn && !rejectBtn && !withdrawBtn) return;
  const detail = reviewDialogState.detail;
  const note = $('store-review-note')?.value?.trim() || '';
  $('store-review-message').hidden = true;
  reviewDialogState.busy = true;
  const btn = acceptBtn || rejectBtn || withdrawBtn;
  const label = acceptBtn ? '正在发布新版…' : rejectBtn ? '正在退回…' : '正在撤回…';
  await withBusy(btn, label, async () => {
    try {
      let result;
      if (acceptBtn) {
        result = await api('/api/team/suggestions/accept', {
          id: acceptBtn.dataset.reviewAccept,
          review_note: note,
          release_note: $('store-release-note')?.value?.trim() || '',
          expected_current_version: detail?.diff?.current_version || '',
        });
      } else if (rejectBtn) {
        result = await api('/api/team/suggestions/reject', {
          id: rejectBtn.dataset.reviewReject,
          review_note: note,
        });
      } else {
        result = await api('/api/team/suggestions/withdraw', {id: withdrawBtn.dataset.reviewWithdraw});
      }
      toast({text: result.message || '操作已完成。'});
      forgetCandidates();
      await loadStore();
      if (state.storeMine) await loadCandidates().catch(() => {});
      renderTeam();
      if (reviewDialogState) reviewDialogState.busy = false;
      await loadReviewList();
    } catch (error) {
      $('store-review-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
      $('store-review-message').hidden = false;
      if (reviewDialogState) reviewDialogState.busy = false;
      if (error.stale) await loadReviewDetail(reviewDialogState.selectedId);
    } finally {
      if (reviewDialogState) reviewDialogState.busy = false;
    }
  });
});

$('store-review-close')?.addEventListener('click', () => {
  if (reviewDialogState?.busy) return;
  $('store-review-dialog').close();
});
$('store-review-dialog')?.addEventListener('cancel', event => {
  if (reviewDialogState?.busy) event.preventDefault();
});
$('store-review-dialog')?.addEventListener('close', () => {
  reviewDialogState = null;
  let target = (reviewOpener && reviewOpener.isConnected && !reviewOpener.hidden && !reviewOpener.disabled)
    ? reviewOpener : null;
  if (!target) {
    const panel = $('detail-panel');
    if (panel && !panel.hidden) {
      target = $('detail-body')?.querySelector('[data-store-suggestions-open], [data-store-suggest]') || $('detail-close');
    } else {
      target = $('store-mine') || $('store-all-title');
    }
  }
  reviewOpener = null;
  target?.focus({preventScroll: true});
});

function showDetailPanel(stillOpen) {
  const panel = $('detail-panel');
  if (panel.classList) {
    if (String(state.storeDetail || '').startsWith('doc:')) panel.classList.add('is-doc');
    else panel.classList.remove('is-doc');
  }
  const already = !panel.hidden && panel.classList?.contains('is-open');
  panel.hidden = false;
  $('panel-scrim').hidden = false;
  $('detail-body').scrollTop = 0;
  if (already) play($('detail-body'), [{opacity: 0.2}, {opacity: 1}]);   // 面板开着换了一项：只换里面的
  requestAnimationFrame(() => {
    if (!stillOpen() || panel.hidden) return;
    panel.classList.add('is-open');
  });
  // 先把焦点放进面板，再锁住后面的页面，避免焦点在中途落到页脚并带着页面滚。
  $('detail-close').focus();
  holdDetailBackground(true);
}

let docDetail = null;
let docDetailSequence = 0;

function docSafeBaseUrl(value) {
  return typeof value === 'string'
    && /^\/doc-file\/[0-9a-f]{32}\/[0-9a-f]{32}\/[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\/$/.test(value)
    && !/\/\.\.(?:\/|$)/.test(value) ? value : '';
}

function docResolveAsset(raw, fileMap) {
  const cleaned = String(raw || '').trim().replace(/^\.\//, '');
  if (!cleaned || cleaned.startsWith('/') || cleaned.split('/').some(seg => seg === '' || seg === '.' || seg === '..')) return null;
  if (fileMap.has(cleaned)) return fileMap.get(cleaned);
  try {
    const decoded = decodeURIComponent(cleaned);
    if (fileMap.has(decoded)) return fileMap.get(decoded);
  } catch { /* ignore malformed percent-encoding */ }
  return null;
}

function docSafeExternalUrl(raw) {
  try {
    const parsed = new URL(String(raw || '').trim());
    if (parsed.protocol === 'https:' || parsed.protocol === 'http:') return parsed.href;
  } catch { /* reject invalid URLs */ }
  return '';
}

function docEncodePath(path) {
  return String(path).split('/').map(part => encodeURIComponent(part)).join('/');
}

function docMdInline(text, fileMap, baseUrl) {
  const parts = String(text || '').split(/(`[^`\n]+`)/g);
  return parts.map((segment, index) => {
    if (index % 2 === 1) return `<code>${escape(segment.slice(1, -1))}</code>`;
    const tokens = [];
    const stash = html => {
      const marker = `\u0000${tokens.length}\u0000`;
      tokens.push(html);
      return marker;
    };
    let work = segment.replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, (_, alt, src) => {
      const asset = baseUrl ? docResolveAsset(src, fileMap) : null;
      if (asset && asset.is_image) {
        return stash(`<img class="doc-md-img" src="${escape(baseUrl + docEncodePath(asset.path))}" alt="${escape(alt)}" loading="lazy">`);
      }
      return stash(escape(alt ? `[图片：${alt}]` : '[图片]'));
    });
    work = work.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, href) => {
      const asset = baseUrl ? docResolveAsset(href, fileMap) : null;
      if (asset) {
        return stash(`<a href="${escape(baseUrl + docEncodePath(asset.path))}" target="_blank" rel="noopener noreferrer">${escape(label)}</a>`);
      }
      const external = docSafeExternalUrl(href);
      if (external) {
        return stash(`<a href="${escape(external)}" target="_blank" rel="noopener noreferrer">${escape(label)}</a>`);
      }
      return stash(escape(label));
    });
    work = escape(work)
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
    return work.replace(/\u0000(\d+)\u0000/g, (_, idx) => tokens[Number(idx)] || '');
  }).join('');
}

function docMdHtml(source, files = [], fileBaseUrl = '') {
  const baseUrl = docSafeBaseUrl(fileBaseUrl);
  const fileMap = new Map((Array.isArray(files) ? files : []).map(item => [item.path, item]));
  const out = [];
  let list = '', table = false, fence = false, quote = [];
  const flushQuote = () => {
    if (!quote.length) return;
    out.push(`<blockquote>${quote.map(line => `<p>${docMdInline(line, fileMap, baseUrl)}</p>`).join('')}</blockquote>`);
    quote = [];
  };
  const close = () => {
    flushQuote();
    if (list) out.push(`</${list}>`);
    if (table) out.push('</tbody></table></div>');
    list = ''; table = false;
  };
  for (const line of String(source || '').replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n')) {
    if (/^```/.test(line.trim())) { close(); fence = !fence; out.push(fence ? '<pre class="md-pre">' : '</pre>'); continue; }
    if (fence) { out.push(escape(line) + '\n'); continue; }
    const quoteLine = /^>\s?(.*)$/.exec(line);
    if (quoteLine) {
      if (list || table) {
        if (list) out.push(`</${list}>`);
        if (table) out.push('</tbody></table></div>');
        list = ''; table = false;
      }
      quote.push(quoteLine[1]);
      continue;
    }
    flushQuote();
    if (/^\s*(?:[-*_]\s*){3,}$/.test(line)) { close(); out.push('<hr>'); continue; }
    const cells = /^\s*\|(.+)\|\s*$/.exec(line);
    if (cells) {
      if (/^\s*\|[\s:|-]+\|\s*$/.test(line)) continue;
      const row = cells[1].split('|').map(cell => docMdInline(cell.trim(), fileMap, baseUrl));
      if (!table) { close(); table = true; out.push(`<div class="md-table"><table><thead><tr>${row.map(c => `<th>${c}</th>`).join('')}</tr></thead><tbody>`); }
      else out.push(`<tr>${row.map(c => `<td>${c}</td>`).join('')}</tr>`);
      continue;
    }
    const heading = /^(#{1,4})\s+(.*)$/.exec(line);
    const taskItem = /^\s*[-*]\s+\[([ xX])\]\s+(.*)$/.exec(line);
    const item = taskItem ? null : /^\s*(?:[-*]|\d+\.)\s+(.*)$/.exec(line);
    if (heading) { close(); const level = heading[1].length + 2; out.push(`<h${level}>${docMdInline(heading[2], fileMap, baseUrl)}</h${level}>`); }
    else if (taskItem) {
      if (list !== 'ul') { close(); list = 'ul'; out.push('<ul>'); }
      const checked = taskItem[1].toLowerCase() === 'x';
      out.push(`<li><input type="checkbox" disabled${checked ? ' checked' : ''} aria-label="${checked ? '已完成' : '未完成'}"> ${docMdInline(taskItem[2], fileMap, baseUrl)}</li>`);
    } else if (item) {
      const kind = /^\s*\d+\./.test(line) ? 'ol' : 'ul';
      if (list !== kind) { close(); list = kind; out.push(`<${kind}>`); }
      out.push(`<li>${docMdInline(item[1], fileMap, baseUrl)}</li>`);
    } else if (line.trim()) { close(); out.push(`<p>${docMdInline(line, fileMap, baseUrl)}</p>`); }
    else close();
  }
  if (fence) out.push('</pre>');
  close();
  return out.join('');
}

async function openDocDetail(key, opener = null) {
  const row = storeDocByKey(key);
  if (!row) return;
  storeOpener = opener;
  storeOpenerArea = opener?.closest('#store-shelves, #store-list')?.id || null;
  state.storeDetail = key;
  const seq = ++docDetailSequence;
  docDetail = {key, loading: true, error: '', data: null};
  $('detail-panel').classList.add('is-doc');
  renderDocDetail();
  showDetailPanel(() => state.storeDetail === key);
  try {
    const data = await api('/api/team/docs/detail?key=' + encodeURIComponent(key));
    if (seq !== docDetailSequence || state.storeDetail !== key) return;
    docDetail = {key, loading: false, error: '', data};
    renderDocDetail();
  } catch (error) {
    if (seq !== docDetailSequence || state.storeDetail !== key) return;
    docDetail = {key, loading: false, error: error.message || '没能读取分享文档，请稍后重试。', data: null};
    renderDocDetail();
  }
}

function renderDocDetail() {
  const row = storeDocByKey(state.storeDetail);
  const data = docDetail?.data;
  const title = data?.title || row?.title || '分享文档';
  if (!row && !data) { closeDetail(); return; }
  $('detail-title').textContent = title;
  const body = $('detail-body');
  if (docDetail?.loading) {
    body.innerHTML = '<p class="muted" role="status">正在读取分享文档…</p>';
    return;
  }
  if (docDetail?.error) {
    body.innerHTML = `<p class="row-note is-error" role="alert">${escape(docDetail.error)}</p>`;
    return;
  }
  if (!data) return;
  const mine = Boolean(row?.mine || (state.store?.member?.id && data.member?.id === state.store.member.id));
  const readOnly = state.table ? !state.table.write_allowed : !state.writeAllowed;
  const metaParts = [
    data.category ? `<span class="tag tag-quiet">${escape(data.category)}</span>` : '',
    `<span>${escape(`${data.member?.name || '成员'} 发布`)}</span>`,
    `<span>${escape(`更新于 ${friendlyDate(data.updated_at)}`)}</span>`,
  ].filter(Boolean).join('');
  const actions = mine ? `<div class="doc-reader-actions">
    <button class="btn btn-small" type="button" data-doc-edit${readOnly ? ' disabled title="只读预览，不能编辑文档"' : ''}>编辑文档</button>
    <button class="btn btn-small btn-quiet" type="button" data-doc-delete="${escape(data.id)}"${readOnly ? ' disabled title="只读预览，不能删除文档"' : ''}>删除</button>
  </div>` : '';
  const baseUrl = docSafeBaseUrl(data.file_base_url);
  const files = Array.isArray(data.files) ? data.files : [];
  const attachmentsHtml = files.length && baseUrl ? `<section class="doc-attachments">
    <h3 class="sub-title">附带文件（${number(files.length)} 个）</h3>
    <ul>${files.map(file => `<li>
      <span class="mono">${escape(file.path)}</span>
      <span class="row-wrap"><span class="muted">${escape(sizeText(file.size))}</span>
        <a class="link-btn" href="${escape(baseUrl + docEncodePath(file.path))}" target="_blank" rel="noopener noreferrer">${file.is_image ? '查看原图' : '下载'}</a></span>
    </li>`).join('')}</ul>
  </section>` : '';
  body.innerHTML = `
    <div class="doc-reader-head">
      <div class="doc-reader-meta">${metaParts}</div>
      ${actions}
    </div>
    ${data.summary ? `<p class="doc-reader-summary">${escape(data.summary)}</p>` : ''}
    <article class="doc-md">${docMdHtml(data.content, files, baseUrl)}</article>
    ${attachmentsHtml}
    ${typeof discussionMountHtml === 'function' ? discussionMountHtml('doc', data.key) : ''}`;
  if (typeof ensureDiscussions === 'function') ensureDiscussions('doc', data.key);
}

let docDialogState = null;

function openDocDialog(existing = null) {
  const readOnly = state.table ? !state.table.write_allowed : !state.writeAllowed;
  if (readOnly) {
    toast({text: '只读预览，不能上传或编辑分享文档。', tone: 'warn'});
    return;
  }
  docDialogState = {
    id: existing?.id || '',
    fileCount: existing?.file_count || 0,
    connectionId: state.store?.connection_id || '',
    expectedUpdatedAt: existing?.updated_at || '',
    previous: existing ? {
      id: existing.id || '',
      title: existing.title || '',
      category: existing.category || '',
      summary: existing.summary || '',
      content: existing.content || '',
      expected_connection: state.store?.connection_id || '',
    } : null,
    warningConfirmed: false,
    busy: false,
  };
  $('store-doc-dialog-title').textContent = existing ? '编辑分享文档' : '上传分享文档';
  $('store-doc-title').value = existing?.title || '';
  $('store-doc-category').value = existing?.category || '';
  $('store-doc-summary').value = existing?.summary || '';
  $('store-doc-content').value = existing?.content || '';
  const usedCats = new Set(['Workshop 纪要', '工具指南', '业务复盘']);
  for (const row of storeDocs()) if (row.category) usedCats.add(row.category);
  $('store-doc-category-list').innerHTML = [...usedCats].map(cat => `<option value="${escape(cat)}"></option>`).join('');
  const attNote = $('store-doc-attachments-note');
  if (existing?.file_count) {
    attNote.textContent = `这篇文档已附带 ${number(existing.file_count)} 个文件，保存文字修改时会保留原有附件。`;
    attNote.hidden = false;
  } else {
    attNote.textContent = '';
    attNote.hidden = true;
  }
  $('store-doc-warning').textContent = '';
  $('store-doc-warning').hidden = true;
  $('store-doc-message').textContent = '';
  $('store-doc-message').hidden = true;
  $('store-doc-save').textContent = existing ? '保存修改' : '发布文档';
  const dialog = $('store-doc-dialog');
  if (!dialog.open) dialog.showModal();
  $('store-doc-title').focus();
}

function resetDocDialogWarning() {
  if (!docDialogState) return;
  docDialogState.warningConfirmed = false;
  $('store-doc-warning').hidden = true;
  $('store-doc-warning').textContent = '';
  $('store-doc-save').textContent = docDialogState.id ? '保存修改' : '发布文档';
}

for (const id of ['store-doc-title', 'store-doc-category', 'store-doc-summary', 'store-doc-content']) {
  $(id)?.addEventListener('input', resetDocDialogWarning);
}

$('store-doc-pick-file')?.addEventListener('click', () => $('store-doc-file-input')?.click());
$('store-doc-file-input')?.addEventListener('change', async event => {
  const file = event.target.files?.[0];
  event.target.value = '';
  if (!file) return;
  if (file.size > 256 * 1024) {
    $('store-doc-message').textContent = '文档正文不能超过 256 KB，请精简后再导入。';
    $('store-doc-message').hidden = false;
    return;
  }
  try {
    const text = await file.text();
    $('store-doc-content').value = text;
    if (!$('store-doc-title').value.trim()) {
      const heading = text.split(/\r?\n/).map(l => l.trim()).find(l => l.startsWith('#'));
      $('store-doc-title').value = heading ? heading.replace(/^#+\s*/, '').slice(0, 200) : file.name.replace(/\.[^.]+$/, '').slice(0, 200);
    }
    $('store-doc-message').hidden = true;
    resetDocDialogWarning();
  } catch {
    $('store-doc-message').textContent = '没能读取选中的文件，请确认它是 UTF-8 文本文件。';
    $('store-doc-message').hidden = false;
  }
});

$('store-doc-close')?.addEventListener('click', () => {
  if (docDialogState?.busy) return;
  $('store-doc-dialog').close();
});
$('store-doc-dialog')?.addEventListener('cancel', event => {
  if (docDialogState?.busy) event.preventDefault();
});
$('store-doc-dialog')?.addEventListener('close', () => { docDialogState = null; });
$('store-doc-dialog')?.querySelector('form')?.addEventListener('submit', event => event.preventDefault());

async function restoreDocSnapshot(snapshot, button) {
  let ok = false;
  await withBusy(button, '正在恢复…', async () => {
    try {
      const restored = await api('/api/team/docs/save', snapshot);
      ok = true;
      await loadStore();
      renderTeam();
      if (state.storeDetail && state.storeDetail === restored.key) openDocDetail(restored.key);
      toast({text: `已恢复分享文档「${snapshot.title}」。`});
    } catch (error) {
      toast({error_id: error.error_id, text: error.message || '没能恢复分享文档，请稍后重试。', tone: 'error', sticky: true});
    }
  });
  if (!ok) throw new Error('restore failed');
}

async function undoCreatedDoc(id, title, expectedConnection, expectedUpdatedAt, button) {
  let ok = false;
  await withBusy(button, '正在撤销…', async () => {
    try {
      await api('/api/team/docs/remove', {
        id,
        expected_connection: expectedConnection,
        expected_updated_at: expectedUpdatedAt || '',
      });
      ok = true;
      if (state.storeDetail?.startsWith('doc:')) closeDetail();
      await loadStore();
      renderTeam();
      toast({text: `已撤销发布「${title}」。`});
    } catch (error) {
      toast({error_id: error.error_id, text: error.message || '没能撤销发布，请稍后重试。', tone: 'error', sticky: true});
    }
  });
  if (!ok) throw new Error('undo failed');
}

$('store-doc-save')?.addEventListener('click', async event => {
  if (!docDialogState || docDialogState.busy) return;
  const previous = docDialogState.previous;
  const connId = docDialogState.connectionId || state.store?.connection_id || '';
  const payload = {
    id: docDialogState.id || '',
    title: $('store-doc-title').value.trim(),
    category: $('store-doc-category').value.trim(),
    summary: $('store-doc-summary').value.trim(),
    content: $('store-doc-content').value,
    expected_connection: connId,
    ...(docDialogState.expectedUpdatedAt ? {expected_updated_at: docDialogState.expectedUpdatedAt} : {}),
  };
  $('store-doc-message').hidden = true;
  docDialogState.busy = true;
  const lockIds = ['store-doc-close', 'store-doc-title', 'store-doc-category', 'store-doc-summary', 'store-doc-content', 'store-doc-import'];
  for (const fieldId of lockIds) {
    const el = $(fieldId);
    if (el) el.disabled = true;
  }
  const button = event.currentTarget;
  let needWarningConfirm = false;
  await withBusy(button, '正在提交…', async () => {
    try {
      if (!docDialogState.warningConfirmed) {
        const preview = await api('/api/team/docs/preview', payload);
        if (preview.warnings?.length) {
          docDialogState.warningConfirmed = true;
          needWarningConfirm = true;
          $('store-doc-warning').textContent = preview.warnings.join(' ');
          $('store-doc-warning').hidden = false;
          return;
        }
      }
      const saved = await api('/api/team/docs/save', payload);
      const editedKey = saved.key;
      const wasOpen = state.storeDetail && state.storeDetail === editedKey;
      $('store-doc-dialog').close();
      await loadStore();
      if (!state.storeMine && !storeQuery()) state.storeView = 'docs';
      renderTeam();
      if (wasOpen) openDocDetail(editedKey);
      const undoAction = previous
        ? undoBtn => restoreDocSnapshot({...previous, expected_updated_at: saved.updated_at || ''}, undoBtn)
        : undoBtn => undoCreatedDoc(saved.id, saved.title || payload.title, connId, saved.updated_at || '', undoBtn);
      toast({
        text: saved.message || '分享文档已保存。',
        undo: undoAction,
      });
    } catch (error) {
      $('store-doc-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
      $('store-doc-message').hidden = false;
    } finally {
      if (docDialogState) docDialogState.busy = false;
      for (const fieldId of lockIds) {
        const el = $(fieldId);
        if (el) el.disabled = false;
      }
    }
  });
  if (needWarningConfirm) button.textContent = '确认已脱敏，继续发布';
});

async function deleteStoreDoc(id, title, button) {
  const connId = state.store?.connection_id || '';
  const expectedUpdatedAt = docDetail?.data && docDetail.data.id === id ? (docDetail.data.updated_at || '') : '';
  const snapshot = docDetail?.data && docDetail.data.id === id ? {
    id: docDetail.data.id,
    title: docDetail.data.title || '',
    category: docDetail.data.category || '',
    summary: docDetail.data.summary || '',
    content: docDetail.data.content || '',
    expected_connection: connId,
    create_only: true,
  } : null;
  const hasFiles = Boolean(docDetail?.data?.file_count);
  const docKey = state.storeDetail;
  const discCount = Number(state.store?.discussion_counts?.[docKey] || 0);
  const lines = [
    '删除后同事将无法在分享文档中查看这篇文章。',
    hasFiles ? '附带的图片或文件会一并删除（撤销仅恢复文字正文，附件需重新上传）。' : '删除后可在提示条里撤销恢复正文。',
  ];
  if (state.store?.discussions_supported) {
    lines.push(discCount > 0
      ? `该文档下的 ${number(discCount)} 条讨论留言也会一并清除，撤销恢复后不会找回。`
      : '若该文档下已有讨论留言，也会一并清除且不会随撤销找回。');
  }
  const confirmed = await confirmDialog({
    title: `删除「${title}」`,
    lines,
    okText: '删除文档',
    danger: true,
  });
  if (!confirmed) return;
  const cardsBefore = [...$('store-shelves').querySelectorAll('.doc-card')];
  const prevIndex = cardsBefore.findIndex(el => el.dataset.docOpen === docKey);
  await withBusy(button, '正在删除…', async () => {
    try {
      const result = await api('/api/team/docs/remove', {
        id,
        expected_connection: connId,
        expected_updated_at: expectedUpdatedAt,
      });
      if (state.storeDetail?.startsWith('doc:')) closeDetail();
      await loadStore();
      renderTeam();
      const cardsAfter = [...$('store-shelves').querySelectorAll('.doc-card')];
      const nextTarget = cardsAfter[Math.min(Math.max(0, prevIndex), cardsAfter.length - 1)]
        || (!$('store-doc-publish')?.hidden ? $('store-doc-publish') : null)
        || $('store-tab-overview');
      nextTarget?.focus({preventScroll: true});
      toast({
        text: result.message || '已删除分享文档。',
        undo: snapshot ? undoBtn => restoreDocSnapshot(snapshot, undoBtn) : null,
      });
    } catch (error) {
      toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
    }
  });
}

function closeDetail() {
  const panel = $('detail-panel');
  panel.classList.remove('is-open');
  const storeKey = state.storeDetail;
  state.detail = null;
  state.storeDetail = null;
  storeGet = null;
  githubDetail = null;
  githubDetailSequence += 1;   // 关掉后回来的详情结果直接丢掉
  if (typeof docDetail !== 'undefined') docDetail = null;
  if (typeof docDetailSequence !== 'undefined') docDetailSequence += 1;
  $('panel-scrim').hidden = true;
  setTimeout(() => {
    if (state.detail || state.storeDetail) return;
    panel.classList.remove('is-open');
    panel.hidden = true;
  }, 200);
  holdDetailBackground(false);
  if (storeKey) {
    if (typeof clearDiscussionCache === 'function') {
      clearDiscussionCache(storeKey.startsWith('doc:') ? 'doc' : 'skill', storeKey);
    }
    // 商店的卡片、列表行、文档卡或热门仓库可能已经重画过：按编号找回来，把焦点还给它。
    const github = storeKey.startsWith('github-repo:');
    const doc = storeKey.startsWith('doc:');
    const selector = github
      ? `[data-github-open="${CSS.escape(storeKey.slice('github-repo:'.length))}"]`
      : doc
        ? `[data-doc-open="${CSS.escape(storeKey)}"]`
        : `[data-store-open="${CSS.escape(storeKey)}"]`;
    const fallback = github
      ? (state.storeGithubCategory && $('store-shelves')?.querySelector(`[data-github-category="${CSS.escape(state.storeGithubCategory)}"]`))
        || $('store-shelves')?.querySelector('[data-github-category=""]')
        || $('store-shelves')?.querySelector('#shelf-github')
      : doc
        ? $('store-shelves')?.querySelector('#shelf-docs-search')
          || $('store-shelves')?.querySelector('#shelf-docs')
          || $('store-search')
          || $('store-tab-overview')
        : null;
    const opener = (storeOpener?.isConnected ? storeOpener
      : (storeOpenerArea && $(storeOpenerArea)?.querySelector(selector)) || $('page-team').querySelector(selector))
      || fallback;
    opener?.focus();
    storeOpener = null;
    return;
  }
  // 列表可能已经重画过：按技能名找回打开详情的那一行，把焦点还给它。
  const openerName = detailOpener?.dataset?.open || detailOpener?.dataset?.updateUp;   // 从技能名或更新小箭头打开的
  const openerList = detailOpener?.hasAttribute('data-unchecked-detail') ? $('updates-unchecked') : $('skills-list');
  const opener = detailOpener?.isConnected ? detailOpener
    : openerName ? openerList.querySelector(`[data-open="${CSS.escape(openerName)}"]`) : null;
  opener?.focus();
  detailOpener = null;
}

function onDetailKey(event) {
  if (document.querySelector('dialog[open]')) return;
  // 新式下拉框展开时，Esc 先让浏览器收起列表；不支持新式下拉框的浏览器没有 :open，先确认支持再判断。
  if (event.key === 'Escape' && CSS.supports('appearance', 'base-select')
      && event.target.closest?.('select')?.matches(':open')) return;
  if (event.key === 'Tab') trapDetailTab(event);
  else if (event.key === 'Escape' && !$('detail-panel').hidden) closeDetail();
}

$('detail-close').addEventListener('click', closeDetail);
$('panel-scrim').addEventListener('click', closeDetail);
document.addEventListener('keydown', onDetailKey);

/* ---------- 团队商店轻量讨论区（技能 / 成品 / 分享文档详情共用） ---------- */
const discussionCache = new Map();
let discussionSeq = 0;

function discussionConnId() {
  return state.store?.connection_id || '';
}

function discussionId(targetType, targetKey) {
  return `${discussionConnId()}|${targetType}|${targetKey}`;
}

function discussionTimeLabel(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return friendlyDate(iso);
  const pad = n => String(n).padStart(2, '0');
  const hhmm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const nowDate = new Date();
  const sameDay = d.getFullYear() === nowDate.getFullYear()
    && d.getMonth() === nowDate.getMonth() && d.getDate() === nowDate.getDate();
  if (sameDay) return `今天 ${hhmm}`;
  const sameYear = d.getFullYear() === nowDate.getFullYear();
  return sameYear
    ? `${d.getMonth() + 1}月${d.getDate()}日 ${hhmm}`
    : `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日 ${hhmm}`;
}

function discussionTimeFull(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  const pad = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function discussionCodePoints(text) {
  return [...String(text || '')].length;
}

function getDiscussionEntry(targetType, targetKey) {
  const id = discussionId(targetType, targetKey);
  if (!discussionCache.has(id)) {
    discussionCache.set(id, {
      loading: false, loaded: false, unsupported: false, offline: false, error: '', comments: [],
      count: Number(state.store?.discussion_counts?.[targetKey] || 0),
      replyTo: null, draft: '', undoSnapshot: null, busy: false, seq: 0,
    });
  }
  return discussionCache.get(id);
}

function clearDiscussionCache(targetType, targetKey) {
  if (!targetType) { discussionCache.clear(); return; }
  discussionCache.delete(discussionId(targetType, targetKey));
}

function findDiscussionHost(targetType, targetKey) {
  const sel = `[data-disc-type="${CSS.escape(targetType)}"][data-disc-key="${CSS.escape(targetKey)}"]`;
  return $('detail-body')?.querySelector(sel) || $('deliverable-dialog-body')?.querySelector(sel) || null;
}

function discussionThreadHtml(entry, canWrite) {
  const count = entry.loaded ? entry.comments.length : entry.count;
  const heading = `<div class="disc-head">
    <h3>讨论区</h3>
    <span class="disc-count">${entry.unsupported ? '当前分享站暂不支持' : count ? `${number(count)} 条留言` : '暂无留言'}</span>
  </div>`;
  let content = '';
  if (entry.unsupported) {
    content = '<p class="disc-empty">当前连接的分享站版本较旧，暂不支持讨论区。</p>';
  } else if (entry.loading && !entry.loaded) {
    content = '<p class="disc-empty" role="status">正在加载留言…</p>';
  } else if (entry.offline) {
    content = '<p class="disc-empty" role="status">当前连不上分享站，暂无法查看或发表留言。<button class="link-btn" type="button" data-disc-retry>重试</button></p>';
  } else if (entry.error) {
    content = `<p class="row-note is-error" role="alert">${escape(entry.error)} <button class="link-btn" type="button" data-disc-retry>重试</button></p>`;
  } else if (!entry.comments.length) {
    content = '<p class="disc-empty">还没有留言，欢迎补充使用经验或提问。</p>';
  } else {
    content = `<ul class="disc-list">${entry.comments.map(item => {
      const quote = item.reply_to_id
        ? `<p class="disc-reply-quote">${item.reply_to_deleted
            ? '回复的留言已删除'
            : `回复 ${escape(item.reply_to_author || '成员')}${item.reply_to_excerpt ? `：${escape(item.reply_to_excerpt)}` : ''}`}</p>`
        : '';
      const actions = canWrite ? `<span class="disc-item-actions">
        <button class="link-btn" type="button" data-disc-reply="${escape(item.id)}"${entry.busy ? ' disabled' : ''}>回复</button>
        ${item.can_delete ? `<button class="link-btn" type="button" data-disc-delete="${escape(item.id)}"${entry.busy ? ' disabled' : ''}>删除</button>` : ''}
      </span>` : '';
      return `<li class="disc-item" data-disc-item="${escape(item.id)}">
        <div class="disc-item-head">
          <span class="disc-item-meta"><strong>${escape(item.author?.name || '成员')}</strong><time datetime="${escape(item.created_at)}" title="${escape(discussionTimeFull(item.created_at))}">${escape(discussionTimeLabel(item.created_at))}</time></span>
          ${actions}
        </div>
        ${quote}
        <p class="disc-body">${escape(item.body)}</p>
      </li>`;
    }).join('')}</ul>`;
  }
  const undoBar = entry.undoSnapshot && canWrite ? `<div class="disc-reply-bar" role="status">
    <span>已删除你的留言</span>
    <span class="disc-item-actions">
      <button class="link-btn" type="button" data-disc-undo${entry.busy ? ' disabled' : ''}>撤销恢复</button>
      <button class="link-btn" type="button" data-disc-undo-dismiss${entry.busy ? ' disabled' : ''}>知道了</button>
    </span>
  </div>` : '';
  return heading + undoBar + content;
}

function discussionComposerHtml(entry, canWrite) {
  if (entry.unsupported || entry.offline || entry.error || !entry.loaded) return '';
  if (!canWrite) return '<p class="row-note">只读预览，不能发表或删除留言。</p>';
  const replyBar = entry.replyTo ? `<div class="disc-reply-bar">
    <span>正在回复 ${escape(entry.replyTo.author)}${entry.replyTo.excerpt ? `：${escape(entry.replyTo.excerpt)}` : ''}</span>
    <button class="link-btn" type="button" data-disc-reply-cancel${entry.busy ? ' disabled' : ''}>取消回复</button>
  </div>` : '';
  const len = discussionCodePoints(entry.draft.trim());
  const counter = len > 1000
    ? `已超出上限（${number(len)} / 1000 字）`
    : len > 800 ? `已写 ${number(len)} / 1000 字` : '纯文本显示，最多 1000 字';
  return `<div class="disc-composer">
    ${replyBar}
    <textarea class="input disc-input" data-disc-input rows="3" aria-label="发表留言" placeholder="${entry.replyTo ? `回复 ${escape(entry.replyTo.author)}…` : '写下你的经验、补充或问题…'}"${entry.busy ? ' disabled' : ''}>${escape(entry.draft)}</textarea>
    <div class="disc-composer-foot">
      <span class="disc-hint${len > 1000 ? ' is-error' : ''}" data-disc-hint>${counter}</span>
      <button class="btn btn-small btn-primary" type="button" data-disc-submit${entry.busy || len > 1000 ? ' disabled' : ''}>${entry.replyTo ? '发送回复' : '发表留言'}</button>
    </div>
  </div>`;
}

function discussionInnerHtml(targetType, targetKey) {
  const entry = getDiscussionEntry(targetType, targetKey);
  const canWrite = !teamReadOnly();
  return `<div class="disc-thread">${discussionThreadHtml(entry, canWrite)}</div><div class="disc-composer-wrap">${discussionComposerHtml(entry, canWrite)}</div>`;
}

function discussionMountHtml(targetType, targetKey) {
  if (!state.store?.discussions_supported) return '';
  return `<section class="disc-section" data-disc-type="${escape(targetType)}" data-disc-key="${escape(targetKey)}" aria-label="讨论区">${discussionInnerHtml(targetType, targetKey)}</section>`;
}

function renderDiscussionHost(targetType, targetKey, {threadOnly = false} = {}) {
  const host = findDiscussionHost(targetType, targetKey);
  if (!host) return;
  const entry = getDiscussionEntry(targetType, targetKey);
  const canWrite = !teamReadOnly();
  const activeInput = document.activeElement?.matches?.('[data-disc-input]') && host.contains(document.activeElement)
    ? document.activeElement : null;
  if (threadOnly && activeInput && host.querySelector('.disc-thread') && entry.loaded && !entry.error && !entry.unsupported) {
    host.querySelector('.disc-thread').innerHTML = discussionThreadHtml(entry, canWrite);
    return;
  }
  const selStart = activeInput ? activeInput.selectionStart : null;
  const selEnd = activeInput ? activeInput.selectionEnd : null;
  if (activeInput) entry.draft = activeInput.value;
  host.innerHTML = discussionInnerHtml(targetType, targetKey);
  if (activeInput) {
    const restored = host.querySelector('[data-disc-input]');
    if (restored && !restored.disabled) {
      restored.focus({preventScroll: true});
      if (selStart !== null && selEnd !== null) {
        try { restored.setSelectionRange(selStart, selEnd); } catch {}
      }
    }
  }
}

async function ensureDiscussions(targetType, targetKey, force = false) {
  if (!state.store?.discussions_supported) return;
  const entry = getDiscussionEntry(targetType, targetKey);
  if (entry.loading && !force) return;
  if (entry.loaded && !force) return;
  const seq = ++discussionSeq;
  entry.seq = seq;
  entry.loading = true;
  entry.offline = false;
  entry.error = '';
  renderDiscussionHost(targetType, targetKey, {threadOnly: true});
  try {
    const connId = discussionConnId();
    const query = `target_type=${encodeURIComponent(targetType)}&target_key=${encodeURIComponent(targetKey)}`
      + (connId ? `&expected_connection=${encodeURIComponent(connId)}` : '');
    const data = await api('/api/team/discussions?' + query);
    if (entry.seq !== seq) return;
    entry.loading = false;
    if (data.discussions_supported === false) {
      entry.loaded = true;
      entry.unsupported = true;
      entry.comments = [];
      entry.count = 0;
      if (state.store) state.store.discussions_supported = false;
    } else {
      entry.loaded = true;
      entry.unsupported = false;
      entry.comments = Array.isArray(data.comments) ? data.comments : [];
      entry.count = entry.comments.length;
      if (entry.replyTo && !entry.comments.some(c => c.id === entry.replyTo.id)) entry.replyTo = null;
      if (state.store?.discussion_counts) {
        if (entry.count) state.store.discussion_counts[targetKey] = entry.count;
        else delete state.store.discussion_counts[targetKey];
      }
    }
  } catch (error) {
    if (entry.seq !== seq) return;
    entry.loading = false;
    const msg = String(error.message || '');
    if (error.status === 502 || /连不上|离线|网络|Failed to fetch/i.test(msg)) {
      entry.offline = true;
      entry.error = '';
    } else {
      entry.error = msg || '没能加载讨论区，请稍后重试。';
    }
  }
  renderDiscussionHost(targetType, targetKey, {threadOnly: true});
}

async function submitDiscussion(targetType, targetKey, button) {
  const entry = getDiscussionEntry(targetType, targetKey);
  if (entry.busy) return;
  const host = findDiscussionHost(targetType, targetKey);
  const input = host?.querySelector('[data-disc-input]');
  const body = (input ? input.value : entry.draft).trim();
  if (!body) {
    toast({text: '请先填写留言内容。', tone: 'warn'});
    input?.focus();
    return;
  }
  if (discussionCodePoints(body) > 1000) {
    toast({text: '单条留言最多 1000 字，请精简后再发送。', tone: 'warn'});
    input?.focus();
    return;
  }
  entry.draft = input ? input.value : entry.draft;
  entry.busy = true;
  if (input) input.disabled = true;
  const replyToId = entry.replyTo?.id || '';
  const connId = state.store?.connection_id || '';
  let posted = false;
  await withBusy(button, '正在发送…', async () => {
    try {
      const result = await api('/api/team/discussions/post', {
        target_type: targetType,
        target_key: targetKey,
        body,
        reply_to_id: replyToId,
        expected_connection: connId,
      });
      entry.draft = '';
      entry.replyTo = null;
      posted = true;
      toast({text: result.message || '留言已发布。'});
    } catch (error) {
      toast({error_id: error.error_id, text: error.message || '没能发布留言，请稍后重试。', tone: 'error', sticky: true});
    } finally {
      entry.busy = false;
    }
  });
  if (posted) {
    await ensureDiscussions(targetType, targetKey, true);
    findDiscussionHost(targetType, targetKey)?.querySelector('[data-disc-input]')?.focus({preventScroll: true});
  } else {
    renderDiscussionHost(targetType, targetKey);
    findDiscussionHost(targetType, targetKey)?.querySelector('[data-disc-input]')?.focus({preventScroll: true});
  }
}

async function undoDeletedDiscussion(targetType, targetKey, button) {
  const entry = getDiscussionEntry(targetType, targetKey);
  const snapshot = entry.undoSnapshot;
  if (!snapshot || entry.busy) return;
  entry.busy = true;
  let restored = false;
  await withBusy(button, '正在恢复…', async () => {
    try {
      await api('/api/team/discussions/post', {
        target_type: snapshot.targetType,
        target_key: snapshot.targetKey,
        body: snapshot.body,
        reply_to_id: snapshot.replyToId || '',
        expected_connection: snapshot.connId || '',
      });
      entry.undoSnapshot = null;
      restored = true;
      toast({text: '已重新发布这条留言。'});
    } catch (error) {
      toast({error_id: error.error_id, text: error.message || '没能恢复留言，请稍后重试。', tone: 'error', sticky: true});
    } finally {
      entry.busy = false;
    }
  });
  if (restored) {
    await ensureDiscussions(targetType, targetKey, true);
    findDiscussionHost(targetType, targetKey)?.querySelector('[data-disc-input]')?.focus({preventScroll: true});
  } else {
    renderDiscussionHost(targetType, targetKey);
  }
}

async function deleteDiscussionItem(targetType, targetKey, commentId, button) {
  const entry = getDiscussionEntry(targetType, targetKey);
  if (entry.busy) return;
  const targetRow = entry.comments.find(c => c.id === commentId);
  const myId = state.store?.member?.id || '';
  const isOwn = Boolean(targetRow && myId && targetRow.author?.id === myId);
  const confirmed = await confirmDialog({
    title: '删除这条留言',
    lines: [isOwn ? '删除后可在讨论区上方点「撤销恢复」重新发出。' : '删除后其他成员将不再看到这条留言，且无法恢复。'],
    okText: '删除留言',
    danger: true,
  });
  if (!confirmed) return;
  const prevIndex = entry.comments.findIndex(c => c.id === commentId);
  const connId = discussionConnId();
  const snapshot = isOwn ? {
    targetType,
    targetKey,
    body: targetRow.body,
    replyToId: targetRow.reply_to_deleted ? '' : (targetRow.reply_to_id || ''),
    connId,
  } : null;
  entry.busy = true;
  renderDiscussionHost(targetType, targetKey);
  let deleted = false;
  try {
    const result = await api('/api/team/discussions/delete', {
      id: commentId,
      expected_connection: connId,
    });
    if (entry.replyTo?.id === commentId) entry.replyTo = null;
    entry.undoSnapshot = snapshot;
    deleted = true;
    toast({text: result.message || '已删除留言。'});
  } catch (error) {
    toast({error_id: error.error_id, text: error.message || '没能删除留言，请稍后重试。', tone: 'error', sticky: true});
  } finally {
    entry.busy = false;
  }
  if (deleted) {
    await ensureDiscussions(targetType, targetKey, true);
  } else {
    renderDiscussionHost(targetType, targetKey);
  }
  const host = findDiscussionHost(targetType, targetKey);
  if (host) {
    const items = [...host.querySelectorAll('[data-disc-item]')];
    const nextItem = items[Math.min(Math.max(0, prevIndex), items.length - 1)];
    const target = host.querySelector('[data-disc-undo]') || nextItem?.querySelector('button') || host.querySelector('[data-disc-input]') || $('detail-close');
    target?.focus({preventScroll: true});
  }
}

function bindDiscussionContainer(container) {
  if (!container) return;
  container.addEventListener('click', event => {
    const host = event.target.closest('[data-disc-type][data-disc-key]');
    if (!host) return;
    const {discType: targetType, discKey: targetKey} = host.dataset;
    const entry = getDiscussionEntry(targetType, targetKey);
    if (event.target.closest('[data-disc-retry]')) {
      ensureDiscussions(targetType, targetKey, true);
      return;
    }
    const replyBtn = event.target.closest('[data-disc-reply]');
    if (replyBtn) {
      const found = entry.comments.find(c => c.id === replyBtn.dataset.discReply);
      if (found) {
        const compact = String(found.body || '').replace(/\s+/g, ' ').trim();
        entry.replyTo = {
          id: found.id,
          author: found.author?.name || '成员',
          excerpt: compact.length <= 40 ? compact : compact.slice(0, 39) + '…',
        };
        renderDiscussionHost(targetType, targetKey);
        findDiscussionHost(targetType, targetKey)?.querySelector('[data-disc-input]')?.focus();
      }
      return;
    }
    if (event.target.closest('[data-disc-reply-cancel]')) {
      entry.replyTo = null;
      renderDiscussionHost(targetType, targetKey);
      findDiscussionHost(targetType, targetKey)?.querySelector('[data-disc-input]')?.focus();
      return;
    }
    const submitBtn = event.target.closest('[data-disc-submit]');
    if (submitBtn) {
      submitDiscussion(targetType, targetKey, submitBtn);
      return;
    }
    const undoBtn = event.target.closest('[data-disc-undo]');
    if (undoBtn) {
      undoDeletedDiscussion(targetType, targetKey, undoBtn);
      return;
    }
    if (event.target.closest('[data-disc-undo-dismiss]')) {
      entry.undoSnapshot = null;
      renderDiscussionHost(targetType, targetKey);
      findDiscussionHost(targetType, targetKey)?.querySelector('[data-disc-input]')?.focus({preventScroll: true});
      return;
    }
    const delBtn = event.target.closest('[data-disc-delete]');
    if (delBtn) {
      deleteDiscussionItem(targetType, targetKey, delBtn.dataset.discDelete, delBtn);
    }
  });
  container.addEventListener('input', event => {
    const input = event.target.closest('[data-disc-input]');
    if (!input) return;
    const host = input.closest('[data-disc-type][data-disc-key]');
    if (!host) return;
    const entry = getDiscussionEntry(host.dataset.discType, host.dataset.discKey);
    entry.draft = input.value;
    const hint = host.querySelector('[data-disc-hint]');
    const submitBtn = host.querySelector('[data-disc-submit]');
    const len = discussionCodePoints(input.value.trim());
    if (hint) {
      hint.textContent = len > 1000
        ? `已超出上限（${number(len)} / 1000 字）`
        : len > 800 ? `已写 ${number(len)} / 1000 字` : '纯文本显示，最多 1000 字';
      hint.classList.toggle('is-error', len > 1000);
    }
    if (submitBtn) submitBtn.disabled = entry.busy || len > 1000;
  });
  container.addEventListener('keydown', event => {
    if (!(event.ctrlKey || event.metaKey) || event.key !== 'Enter') return;
    const input = event.target.closest('[data-disc-input]');
    if (!input) return;
    const host = input.closest('[data-disc-type][data-disc-key]');
    const submitBtn = host?.querySelector('[data-disc-submit]');
    if (host && submitBtn && !submitBtn.disabled) {
      event.preventDefault();
      submitDiscussion(host.dataset.discType, host.dataset.discKey, submitBtn);
    }
  });
}

bindDiscussionContainer($('detail-body'));
bindDiscussionContainer($('deliverable-dialog-body'));

$('detail-body').addEventListener('change', event => {
  if (event.target.id === 'dep-select') $('dep-add').disabled = !event.target.value || Boolean(writeBusy);
  else if (event.target.dataset.updateChoice) chooseUpdate(event.target);
});

$('detail-body').addEventListener('input', event => {
  if (event.target.id !== 'detail-tag-input') return;
  $('detail-tag-error').hidden = true;
  updateDetailTagAdd();
});

$('detail-body').addEventListener('submit', event => {
  if (event.target.id !== 'detail-tag-form') return;
  event.preventDefault();
  const input = event.target.querySelector('#detail-tag-input');
  writeDetailTag('add', input?.value || '');
});

$('detail-body').addEventListener('click', async event => {
  const button = event.target.closest('button');
  if (!button) return;
  if (button.dataset.githubInstall !== undefined) { queueGithubInstall(button.dataset.githubInstall, button); return; }
  if (button.dataset.release) {
    try {
      const name = button.dataset.release;
      const plan = await api('/api/external/preview', {name});
      const ok = await confirmDialog({title: `不再管理「${titleOf(name)}」`,
        lines: [`以后由 ${plan.owner} 自己维护，Skill Pilot 只展示、不改动。`,
          `${plan.agents.map(nameOf).join('、')} 仍能照常使用。`,
          '技能库里的这份会清掉，原应用的文件保持原样。'],
        note: '操作前会自动备份，可在操作记录中撤销。', okText: '不再管理'});
      if (!ok) return;
      await runWrite({button, busyText: '正在处理…', work: async () => {
        const result = await api('/api/external/release', {name, revision: plan.revision, plan_id: plan.plan_id, confirmed: true});
        await refreshEverything();
        return result;
      }, success: result => ({text: result.message,
        undo: undoButton => undoOperation(result.id, {message: result.message, button: undoButton})})});
    } catch (error) { toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true}); }
    return;
  }
  if (button.dataset.githubDetailRetry) { loadGithubDetail(button.dataset.githubDetailRetry); return; }
  if (button.dataset.githubDigestRetry) { retryGithubDigest(button.dataset.githubDigestRetry, button); return; }
  if (button.dataset.goto) { closeDetail(); gotoPlace(button.dataset.goto); return; }
  if (button.dataset.skill && button.dataset.agent) { toggleAssignment(button.dataset.skill, button.dataset.agent); return; }
  if (button.dataset.skill && button.dataset.project) { toggleProjectAssignment(button.dataset.skill, button.dataset.project); return; }
  if (button.dataset.open) { openDetail(button.dataset.open); return; }
  if (button.dataset.tagRemove) { await writeDetailTag('remove', button.dataset.tagRemove); return; }
  if (button.dataset.tagPick) {
    // 点详情里的标签：关掉面板，回到列表按它筛
    closeDetail();
    state.tag = button.dataset.tagPick;
    renderSkillTable();
    window.scrollTo({top: 0, behavior: 'auto'});
    return;
  }
  if (button.dataset.watch) {
    if (button.getAttribute('aria-pressed') === 'true') return;
    const track = button.closest('.segmented');
    for (const other of track.children) if (other.dataset.watch) other.setAttribute('aria-pressed', String(other === button));
    glideSelection(track);
    const mode = button.dataset.watch;
    const name = button.dataset.watchSkill;
    const words = {
      all: '提醒全部更新',
      description: '仅在技能说明变动时提醒，辅助资料变动不提醒',
      off: '暂停更新提醒',
    };
    await runWrite({
      busyText: '正在保存…',
      work: async () => {
        await api('/api/updates/watch', {name, mode, revision: state.table.revision, confirmed: true});
        await refreshEverything();
        return true;
      },
      success: () => ({text: `「${titleOf(name)}」${words[mode]}，下次检查更新时生效。`}),
    });
    if (state.detail === name) renderDetail();
    return;
  }
  if (await handleUpdateButton(button)) return;
  const addName = button.dataset.depAdd;
  const removeName = button.dataset.depRemove;
  if (addName) {
    const requires = $('dep-select')?.value;
    if (!requires) return;
    await decideDependency(addName, requires, true, button);
  } else if (removeName) {
    await decideDependency(removeName, button.dataset.depName, false, button);
  }
});

async function decideDependency(skill, requires, confirmed, button) {
  await runWrite({
    button,
    busyText: '正在处理…',
    work: async () => {
      const result = await api('/api/dependencies', {decisions: [{skill, requires, confirmed}], revision: state.table.revision, confirmed: true});
      await refreshEverything();
      return result;
    },
    success: result => ({
      text: confirmed ? `以后启用「${titleOf(skill)}」会一并启用「${titleOf(requires)}」，正在用它的 Agent 也已启用。`
        : `启用「${titleOf(skill)}」不再自动启用「${titleOf(requires)}」，现在的分配不变。`,
      undo: result?.id ? undoButton => undoOperation(result.id, {skills: [skill, requires], message: result.message, button: undoButton}) : null,
      reminder: confirmed ? newSessionReminderText(result?.new_session_agents || []) : '',
      reminderSource: confirmed && result?.id ? {operationIds: [result.id], agents: result.new_session_agents || [], kind: 'enable'} : null,
    }),
  });
}

/* ==================== 安装技能：左栏粘贴框 + 概要卡片，详细挑选再开窗口 ==================== */

let railReview = null;            // 左栏卡片记着的这次读取结果
let installSummaryExpanded = false; // 读到多个技能时，卡片是否已经展开全部
let dialogReview = null;          // 安装窗口这次显示的结果，点「安装」时用它
let installReadErrorId = '';
let installReadError = '';        // 读取失败的原因；卡片上带「重试」
let installInspectSequence = 0;   // 读取的先后顺序：后发的记更大的号，旧结果回来时丢掉
let installInspectedUrl = '';     // 已经读过（或正在读）的链接，同一个链接不重复读
let installReadingUrl = '';       // 正在读的链接，避免同一个链接同时读两次
let installInspectTimer = null;   // 输入停下来之后再读
let linkBatch = null;             // 一次粘贴多个链接时的批量卡片：{links: [{id, key}], duplicates, ignored, over, queued, expanded}
let installTargets = new Set();   // 卡片上勾的「同时启用到」；默认不勾，只装进技能库，每读一个新链接清空
const INSTALL_URL_PATTERN = /^https:\/\/github\.com\/\S+\/\S+/;

/* 能直接装的：不在同名名单里的。已经装过和要先对比的都不算。 */
function installReadyNames(review) {
  const conflicts = new Set((review.conflicts || []).map(item => item.name));
  return (review.skills || []).filter(skill => !conflicts.has(skill.name)).map(skill => skill.name);
}

/* 一句话用途：取说明里的第一句。太长就截断，卡片上不铺开整篇说明。 */
function installPurpose(description) {
  const text = String(description || '').replace(/\s+/g, ' ').trim();
  if (!text) return '';
  const end = text.search(/[。！？!?]|\.(?!\d)/);
  const sentence = end < 0 ? text : text.slice(0, end + 1);
  return sentence.length > 160 ? sentence.slice(0, 160).trimEnd() + '…' : sentence;
}

/* 概要：每个技能的名字和一句话用途，再加上几个能直接装、几个已经装过、几个同名要先对比。 */
function installSummary(review) {
  const skills = review.skills || [];
  const conflicts = review.conflicts || [];
  const installed = conflicts.filter(item => item.same_content).length;
  const compare = conflicts.length - installed;
  const ready = installReadyNames(review).length;
  if (!skills.length) return {title: '未在此链接中找到技能', notes: [], items: []};
  const notes = [];
  if (ready) notes.push(`${ready} 个可直接安装`);
  if (installed) notes.push(`${installed} 个已安装`);
  if (compare) notes.push(`${compare} 个存在同名内容，需核对`);
  const byName = new Map(conflicts.map(item => [item.name, item]));
  const items = skills.map(skill => {
    const conflict = byName.get(skill.name);
    const status = conflict ? (conflict.same_content ? '已安装' : '需核对') : '';
    return {name: skill.name, purpose: installPurpose(skill.description), status};
  });
  return {title: `已获取 ${skills.length} 个技能`, notes, items};
}

/* 「同时启用到」：列出全部 Agent，默认都不勾；不勾就只装进技能库。 */
function installTargetsHtml(writable) {
  if (!state.agents.length) return '';
  const boxes = state.agents.map(agent => `<label class="check install-target" title="${escape(agent.name)}">
    <input type="checkbox" data-install-target="${escape(agent.id)}"${installTargets.has(agent.id) ? ' checked' : ''}${writable ? '' : ' disabled'}>
    <span>${escape(agent.name)}</span></label>`).join('');
  return `<fieldset class="install-targets">
    <legend class="item-note">同时启用到${hint('不勾选时只装进技能库，之后可在技能页启用。')}</legend>
    <div class="install-target-list">${boxes}</div>
  </fieldset>`;
}

/* 左栏卡片：不另开窗口就能看到装什么、有什么用，并可勾选同时启用到哪些 Agent。多于三个先显示前三个。 */
function installSummaryCard(review, expanded, writable) {
  const summary = installSummary(review);
  const ready = installReadyNames(review);
  const conflicts = review.conflicts || [];
  const pickable = ready.length + conflicts.filter(item => !item.same_content).length > 0;
  const preview = 3;
  const shown = expanded ? summary.items : summary.items.slice(0, preview);
  const hidden = summary.items.length - shown.length;
  const items = shown.map(item => {
    const tag = item.status
      ? `<span class="tag ${item.status === '需核对' ? 'tag-warn' : 'tag-quiet'}">${escape(item.status)}</span>`
      : '';
    const purpose = item.purpose ? `<span class="install-summary-purpose">${escape(item.purpose)}</span>` : '';
    const detail = purpose || tag ? `<p class="item-note install-summary-detail">${purpose}${tag}</p>` : '';
    return `<li><p class="install-summary-name">${escape(item.name)}</p>${detail}</li>`;
  }).join('');
  const more = hidden
    ? '<button type="button" class="link-btn" data-install-more>查看全部</button>'
    : (expanded && summary.items.length > preview ? '<button type="button" class="link-btn" data-install-more="open">收起</button>' : '');
  const allReady = ready.length === summary.items.length;
  return `<p class="rail-note-title">${icon('plus')}<strong>${escape(summary.title)}</strong></p>
    ${items ? `<ul class="install-summary">${items}</ul>` : ''}
    ${more}
    ${summary.notes.length ? `<p class="item-note">${escape(summary.notes.join('，'))}。</p>` : ''}
    ${pickable ? installTargetsHtml(writable) : ''}
    <div class="install-actions">
      ${ready.length ? `<button class="btn btn-small btn-primary" data-install-all${writable ? '' : ' disabled'}>${allReady ? '全部安装' : `安装 ${ready.length} 个`}</button>` : ''}
      <div class="install-actions-row">
        ${pickable ? '<button class="btn btn-small" data-install-pick>挑选安装</button>' : ''}
        ${installDismissButton()}
      </div>
    </div>`;
}

const installDismissButton = () =>
  `<button class="btn btn-quiet btn-iconic" data-install-dismiss aria-label="关闭安装摘要" title="关闭">${icon('close')}</button>`;

/* 左栏安装区：粘贴框下面按状态显示一张卡片（正在读取 / 概要 / 没读成），读取不挡住页面。 */
function renderInstallRail() {
  const card = $('install-card');
  const kind = linkBatch ? 'batch' : installReadingUrl ? 'reading' : installReadError ? 'error' : railReview ? 'review' : '';
  if (card.dataset.kind === kind) { paintInstallRail(card); return; }
  const shown = Boolean(card.dataset.kind);
  card.dataset.kind = kind;
  if (shown && kind) resize(card, 'height', () => paintInstallRail(card));
  else paintInstallRail(card);
  // 粘贴框在左栏最下面，卡片常在窗口外：展开以后把它带到眼前。
  if (kind) setTimeout(() => {
    if (card.dataset.kind === kind) card.scrollIntoView({behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'nearest'});
  }, prefersReducedMotion() ? 0 : motionMs('base') + 30);
}

/* 左栏比窗口高时，跟着页面滚到底边露出来再停住；一直钉着顶边的话，下面的粘贴框和安装卡片够不着。 */
function fitRail() {
  const rail = document.querySelector('#page-skills .rail');
  rail.style.setProperty('--rail-top', `${Math.min(16, innerHeight / (rail.currentCSSZoom || 1) - rail.offsetHeight - 16)}px`);
}
new ResizeObserver(fitRail).observe(document.querySelector('#page-skills .rail'));
addEventListener('resize', fitRail);

function paintInstallRail(card) {
  const writable = Boolean(state.table?.write_allowed) && !writeBusy && !jobsBlocked();
  $('install-url').disabled = !writable;
  if (linkBatch) {
    const focused = card.contains(document.activeElement) ? linkBatchFocusKey(document.activeElement) : '';
    card.hidden = false;
    card.innerHTML = linkBatchCard(linkBatch, writable);
    if (focused) card.querySelector(focused)?.focus();
    return;
  }
  if (installReadingUrl) {
    card.hidden = false;
    card.innerHTML = `<p class="rail-note-title"><strong>正在读取…</strong></p>
      <p class="item-note">正在解析技能名称、用途与安装状态。</p>`;
    return;
  }
  if (installReadError) {
    card.hidden = false;
    card.innerHTML = `<p class="rail-note-title">${icon('warning')}<strong>解析未完成</strong></p>
      <p class="item-note">${escape(installReadError)}${feedbackButton(installReadErrorId)}</p>
      <div class="install-actions-row">
        <button class="btn btn-small" data-install-retry${writable ? '' : ' disabled'}>重试</button>
        ${installDismissButton()}
      </div>`;
    return;
  }
  if (!railReview) {
    card.hidden = true;
    card.innerHTML = '';
    return;
  }
  // 卡片会因写入状态变化重画：正在勾的那个 Agent 保住焦点。
  const focused = card.contains(document.activeElement) ? document.activeElement.dataset.installTarget : '';
  card.hidden = false;
  card.innerHTML = installSummaryCard(railReview, installSummaryExpanded, writable);
  if (focused) card.querySelector(`[data-install-target="${CSS.escape(focused)}"]`)?.focus();
}

/* 收起卡片。装好了连粘贴框一起清空；用户点关闭只收卡片，链接留着还能再按回车重读。 */
function clearInstallRail(clearUrl = false) {
  linkBatch = null;
  railReview = null;
  installReadError = '';
  installInspectedUrl = '';
  installSummaryExpanded = false;
  installTargets = new Set();
  if (clearUrl) $('install-url').value = '';
  renderInstallRail();
}

/* 打开安装窗口：挑一挑时带上左栏刚读到的结果；收编遇到同名时不带，只看差别。 */
function openInstall(review = null) {
  dialogReview = review;
  $('install-message').textContent = '';
  $('install-skills').innerHTML = '';
  $('incoming-conflicts').hidden = true;
  $('incoming-comparisons').innerHTML = '';
  $('install-apply').disabled = true;
  // 带上卡片里勾的 Agent；默认都不勾，只装进技能库。
  $('install-agents').innerHTML = state.agents
    .map(a => `<label class="check"><input type="checkbox" data-install-agent="${escape(a.id)}"${review && installTargets.has(a.id) ? ' checked' : ''}> ${swatch(a.id)}${escape(a.name)}</label>`).join('');
  $('install-dialog').showModal();
  if (review) renderInstallSkills(review);
}

/* 读取链接：粘贴、按回车，或输入停下来约 0.6 秒且内容像完整的 GitHub 链接时自动进行。
   同一个链接读过就不再读；读取中换了链接，旧的结果回来直接丢掉。 */
async function inspectInstall(force = false) {
  const url = $('install-url').value.trim();
  if (startLinkBatch(url)) return;
  if (!url || url === installReadingUrl) return;
  if (!force && (url === installInspectedUrl || !INSTALL_URL_PATTERN.test(url))) return;
  installInspectedUrl = url;
  installReadingUrl = url;
  linkBatch = null;   // 换成读这一个；上一批已经在装的，在后台任务里继续
  const sequence = ++installInspectSequence;
  railReview = null;
  installReadError = '';
  installSummaryExpanded = false;
  installTargets = new Set();
  renderInstallRail();
  try {
    const review = await api('/api/install/inspect', {url});
    if (sequence !== installInspectSequence) return;
    railReview = review;
    installReadingUrl = '';
    renderInstallRail();
  } catch (error) {
    if (sequence !== installInspectSequence) return;
    railReview = null;
    installInspectedUrl = '';   // 没读成，再粘贴同一个链接还要能重读（不只是靠「重试」）
    installReadingUrl = '';
    installReadError = error.message;
    installReadErrorId = error.error_id;
    renderInstallRail();
  }
}

/* 「全部安装」：只装能直接装的，装进技能库，并启用到卡片上勾的 Agent；不弹确认框，完成提示带撤销。 */
async function installAllReady(button) {
  const review = railReview;
  const skills = review ? installReadyNames(review) : [];
  if (!skills.length || jobsBlocked()) return;
  const agents = state.agents.map(agent => agent.id).filter(id => installTargets.has(id));
  const result = await submitJob({
    kind: 'install',
    review_id: review.id,
    skills,
    agents,
  }, {button, busyText: '正在提交…'});
  if (!result) return;
  // 只清掉这次提交的那份读取结果；用户如果已经读了另一个链接，那份留着。
  if (railReview?.id === review.id) clearInstallRail(true);
}

/* ==================== 一次粘贴多个 GitHub 链接：识别、去重，逐个加入安装队列 ==================== */

const GITHUB_LINK_LIMIT = 20;   // 和后台一致：一次最多这么多个

/* 一段文字里的一个 GitHub 链接 → 「作者/仓库」或「作者/仓库/tree/分支/文件夹」。
   指向 SKILL.md 的文件链接按它所在的文件夹算；问题页、其他文件等不是技能链接，返回空。 */
function githubLinkId(raw) {
  const text = String(raw).replace(/[.,;:!?'"`)\]}>]+$/, '');
  // 浏览器读链接时会把「..」悄悄算掉，先按原文拒绝，和后台保持一致。
  if (/\/(\.|%2e){1,2}(\/|$)/i.test(text)) return '';
  let url;
  try {
    url = new URL(text);
  } catch {
    return '';
  }
  if (!['http:', 'https:'].includes(url.protocol) || !/^(www\.)?github\.com$/i.test(url.hostname) || url.username || url.password) return '';
  let parts;
  try {
    parts = url.pathname.split('/').filter(Boolean).map(decodeURIComponent);
  } catch {
    return '';
  }
  if (parts.length < 2 || parts.some(part => part === '.' || part === '..' || /[\s?#%\\]/.test(part))) return '';
  const owner = parts[0], name = parts[1].replace(/\.git$/i, '');
  if (!/^[A-Za-z0-9_.-]+$/.test(owner) || !/^[A-Za-z0-9_.-]+$/.test(name)) return '';
  const repository = `${owner}/${name}`;
  if (parts.length === 2) return repository;
  if (parts[2] === 'tree' && parts.length >= 4) return `${repository}/tree/${parts.slice(3).join('/')}`;
  if (parts[2] === 'blob' && parts.length >= 5 && parts.at(-1) === 'SKILL.md') return `${repository}/tree/${parts.slice(3, -1).join('/')}`;
  return '';
}

/* 找出全部链接并去重：仓库名不分大小写，文件夹分。 */
function githubLinksIn(text) {
  const found = String(text || '').match(/https?:\/\/(?:www\.)?github\.com\/[^\s<>"'`，。、；：！？（）【】《》「」]+/gi) || [];
  const links = [], seen = new Set();
  let duplicates = 0, ignored = 0;
  for (const raw of found) {
    const id = githubLinkId(raw);
    if (!id) { ignored += 1; continue; }
    const [repository, ...folder] = id.split('/tree/');
    const same = `${repository.toLowerCase()}\n${folder.join('/tree/')}`;
    if (seen.has(same)) { duplicates += 1; continue; }
    seen.add(same);
    links.push({id, key: `github:${id}`});
  }
  return {links, duplicates, ignored};
}

/* 粘贴或回车时内容里有两个以上技能链接：收起单个链接的卡片，换成批量卡片。 */
function startLinkBatch(text) {
  const found = githubLinksIn(text);
  if (found.links.length < 2) return false;
  installInspectSequence += 1;   // 正在读的单个链接作废
  clearInstallRail(true);
  installReadingUrl = '';
  linkBatch = {
    links: found.links.slice(0, GITHUB_LINK_LIMIT),
    duplicates: found.duplicates,
    ignored: found.ignored,
    over: Math.max(0, found.links.length - GITHUB_LINK_LIMIT),
    queued: false,
    expanded: false,
  };
  renderInstallRail();
  return true;
}

const linkBatchTitle = id => {
  const [repository, ...rest] = id.split('/tree/');
  const folder = rest.join('/tree/');
  return folder ? `${repository} · ${folder.split('/').at(-1)}` : repository;
};

/* 每个链接在安装队列里的状态；没加入或已从队列清除时为空。 */
const linkBatchItems = batch => batch.links.map(link => ({link, item: batch.queued ? storeQueueItem(link.key) : null}));
const linkBatchFailed = batch => linkBatchItems(batch).filter(({item}) => item?.status === 'failed').map(({link}) => link);

/* 这批装好的和本来就有的技能名，去重后用来「去启用」。 */
function linkBatchNames(batch) {
  const names = [];
  for (const {item} of linkBatchItems(batch)) {
    if (item && !queueActive(item)) names.push(...(item.installed || []), ...(item.reuse || []));
  }
  return [...new Set(names)];
}

function linkBatchState(item) {
  if (!item) return '';
  if (item.status === 'waiting') return '<span class="tag tag-quiet">排队中</span>';
  if (item.status === 'running') return '<span class="tag">正在安装</span>';
  const installed = item.installed?.length || 0, reuse = item.reuse?.length || 0, skipped = item.skipped?.length || 0;
  if (item.status === 'failed') {
    return `<span class="tag ${installed ? 'tag-warn' : 'tag-danger'}">${installed ? '部分装好' : '没装成'}</span><span class="install-summary-purpose">${escape(item.message || '原因未知')}</span>`;
  }
  const parts = [installed && `装好 ${installed} 个`, reuse && `${reuse} 个本来就有`, skipped && `${skipped} 个同名保留本机`].filter(Boolean);
  return `<span class="tag tag-ok">完成</span><span class="install-summary-purpose">${escape(parts.join('，') || '没有新技能')}</span>`;
}

function linkBatchCard(batch, writable) {
  const rows = linkBatchItems(batch);
  const preview = 3;
  const shown = batch.expanded ? rows : rows.slice(0, preview);
  const hidden = rows.length - shown.length;
  const list = shown.map(({link, item}) => {
    const status = linkBatchState(item);
    return `<li><p class="install-summary-name" title="${escape(link.id)}">${escape(linkBatchTitle(link.id))}</p>${status ? `<p class="item-note install-summary-detail">${status}</p>` : ''}</li>`;
  }).join('');
  const more = hidden
    ? '<button type="button" class="link-btn" data-link-batch-more>查看全部</button>'
    : (batch.expanded && rows.length > preview ? '<button type="button" class="link-btn" data-link-batch-more="open">收起</button>' : '');
  const disabled = writable ? '' : ' disabled';
  if (!batch.queued) {
    const notes = [
      batch.duplicates && `去掉 ${batch.duplicates} 个重复链接`,
      batch.ignored && `${batch.ignored} 个不是技能链接，已跳过`,
      batch.over && `一次最多 ${GITHUB_LINK_LIMIT} 个，其余 ${batch.over} 个请下一批再粘贴`,
    ].filter(Boolean);
    return `<p class="rail-note-title">${icon('plus')}<strong>识别到 ${batch.links.length} 个 GitHub 链接</strong></p>
      <ul class="install-summary">${list}</ul>
      ${more}
      ${notes.length ? `<p class="item-note">${escape(notes.join('；'))}。</p>` : ''}
      <p class="item-note">逐个装进技能库：已安装的跳过，同名但内容不同的保留本机这份。</p>
      <div class="install-actions">
        <button class="btn btn-small btn-primary" data-link-batch-install${disabled}>全部安装</button>
        <div class="install-actions-row">${installDismissButton()}</div>
      </div>`;
  }
  const active = rows.filter(({item}) => item && queueActive(item)).length;
  const failed = rows.filter(({item}) => item?.status === 'failed').length;
  const names = linkBatchNames(batch);
  const title = active ? `正在安装，还剩 ${active} 个链接` : names.length ? `这批有 ${names.length} 个技能可以启用` : '这批没有装成技能';
  const note = !active && failed ? `<p class="item-note">${failed} 个链接没装完，装好的已保留，可只重试没装完的。</p>` : '';
  return `<p class="rail-note-title">${icon(active ? 'plus' : failed ? 'warning' : 'check-circle')}<strong>${escape(title)}</strong></p>
    <ul class="install-summary">${list}</ul>
    ${more}
    ${note}
    <div class="install-actions">
      ${!active && names.length ? `<button class="btn btn-small btn-primary" data-link-batch-assign${disabled}>去启用这 ${names.length} 个</button>` : ''}
      <div class="install-actions-row">
        ${!active && failed ? `<button class="btn btn-small" data-link-batch-retry${disabled}>重试未完成项</button>` : ''}
        ${installDismissButton()}
      </div>
    </div>`;
}

/* 卡片因队列刷新重画时保住焦点：按按钮种类找回来。 */
function linkBatchFocusKey(element) {
  const name = ['linkBatchInstall', 'linkBatchRetry', 'linkBatchAssign', 'linkBatchMore', 'installDismiss']
    .find(key => element.dataset?.[key] !== undefined);
  return name ? `[data-${name.replace(/[A-Z]/g, letter => '-' + letter.toLowerCase())}]` : '';
}

async function queueLinkBatch(batch, links, button) {
  if (!links.length || jobsBlocked()) return;
  await withBusy(button, '正在加入…', async () => {
    try {
      const result = await addToStoreQueue({links: links.map(link => `https://github.com/${link.id}`)});
      batch.queued = true;
      // 同一个仓库可能早就在排队，用的是另一种大小写：按后台实际的那一条找进度。
      links.forEach((link, index) => { link.key = result.links?.[index] || link.key; });
      applyQueue(result, {force: true});
    } catch (error) {
      toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
    }
  });
  if (linkBatch === batch) renderInstallRail();
}

const installLinkBatch = button => linkBatch && queueLinkBatch(linkBatch, linkBatch.links, button);
const retryLinkBatch = button => linkBatch && queueLinkBatch(linkBatch, linkBatchFailed(linkBatch), button);

/* 「去启用这 N 个」：刚装好的还不在技能表里就先补读，然后直接打开「启用到…」。 */
async function assignLinkBatch() {
  const names = linkBatch ? linkBatchNames(linkBatch) : [];
  if (!names.length) return;
  if (names.some(name => !state.skillIndex.get(name))) {
    try {
      await refreshTable();
    } catch (error) {
      toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
      return;
    }
  }
  if (!names.some(name => state.skillIndex.get(name))) {
    toast({text: '技能清单尚未刷新，请稍后重试。', tone: 'error'});
    return;
  }
  if (!currentAgent()) {
    toast({text: '还没有接入 Agent，接入后才能启用。'});
    return;
  }
  pickInstalledForAssign(names);
}

$('install-url').addEventListener('input', () => {
  clearTimeout(installInspectTimer);
  installInspectTimer = setTimeout(() => inspectInstall(), 600);
});
$('install-url').addEventListener('paste', event => {
  clearTimeout(installInspectTimer);
  // 输入框会吞掉换行，多行粘贴的链接会连成一串；先按原文找链接，找到两个以上就走批量。
  if (startLinkBatch(event.clipboardData?.getData('text') || '')) {
    event.preventDefault();
    return;
  }
  setTimeout(() => inspectInstall(), 0);
});
$('install-url').addEventListener('keydown', event => {
  if (event.key !== 'Enter') return;
  event.preventDefault();   // 回车＝明确要读，链接不完全像也读一次，读不成由后台说明原因
  clearTimeout(installInspectTimer);
  inspectInstall(true);
});

/* 卡片上的勾选：只记下来，不重画卡片。 */
$('install-rail').addEventListener('change', event => {
  const id = event.target.dataset?.installTarget;
  if (!id) return;
  if (event.target.checked) installTargets.add(id); else installTargets.delete(id);
});

/* 卡片上的按钮：重试、全部安装、查看全部、挑一挑、关闭。 */
$('install-rail').addEventListener('click', event => {
  const button = event.target.closest('button');
  if (!button) return;
  if (button.dataset.linkBatchInstall !== undefined) installLinkBatch(button);
  else if (button.dataset.linkBatchRetry !== undefined) retryLinkBatch(button);
  else if (button.dataset.linkBatchAssign !== undefined) assignLinkBatch();
  else if (button.dataset.linkBatchMore !== undefined) {
    linkBatch.expanded = button.dataset.linkBatchMore !== 'open';
    renderInstallRail();
    $('install-card').querySelector('[data-link-batch-more]')?.focus();
  }
  else if (button.dataset.installRetry !== undefined) { clearTimeout(installInspectTimer); inspectInstall(true); }
  else if (button.dataset.installAll !== undefined) installAllReady(button);
  else if (button.dataset.installMore !== undefined) {
    installSummaryExpanded = button.dataset.installMore !== 'open';
    renderInstallRail();
    const moreButton = $('install-card').querySelector('[data-install-more]');
    if (moreButton) moreButton.focus();
  }
  else if (button.dataset.installPick !== undefined) openInstall(railReview);
  else if (button.dataset.installDismiss !== undefined) clearInstallRail();
});

/* 找到的技能默认全勾；已经装过的显示“已经装过”且不能勾，同名但内容不同的默认不勾。 */
function renderInstallSkills(review) {
  const conflicts = new Map((review.conflicts || []).map(item => [item.name, item]));
  const skills = review.skills || [];
  $('install-skills').innerHTML = skills.map(skill => {
    const conflict = conflicts.get(skill.name);
    if (conflict?.same_content) {
      return `<div>
        <label class="check"><input type="checkbox" data-install-skill="${escape(skill.name)}" disabled> ${escape(skill.name)}</label>
        <p class="item-note"><span class="tag tag-quiet">${icon('check-circle')}已安装</span>${hint('内容和本机这份一样，不用再装。')}</p>
      </div>`;
    }
    return `<div>
      <label class="check"><input type="checkbox" data-install-skill="${escape(skill.name)}"${conflict ? '' : ' checked'}> ${escape(skill.name)}</label>
      <p class="item-note">${escape((skill.description || '').slice(0, 160))}</p>
      ${conflict ? `<p class="item-note"><span class="tag tag-warn">${icon('warning')}已有同名技能</span>${hint('安装时会先让你对比两份内容。')}</p>` : ''}
    </div>`;
  }).join('') || '<p class="item-note">未在此链接中找到技能。</p>';
  const allInstalled = skills.length > 0 && skills.every(skill => conflicts.get(skill.name)?.same_content);
  $('install-message').textContent = !skills.length ? '未在此链接中找到技能。'
    : allInstalled ? '这些技能都已安装'
    : `找到 ${skills.length} 个技能。`;
  renderInstallApply();
  // 焦点落到「安装」上，接着按一下回车就能装；全装过时按钮点不动，焦点留在原来的位置。
  if (!$('install-apply').disabled) $('install-apply').focus();
}

/* 至少勾了一个技能、而且当前能改也没在写入，才能点「安装」。 */
function renderInstallApply() {
  $('install-apply').disabled = !dialogReview || Boolean(writeBusy) || jobsBlocked() || !state.table?.write_allowed
    || !document.querySelector('[data-install-skill]:checked');
}

$('install-skills').addEventListener('change', renderInstallApply);
$('install-close').addEventListener('click', () => $('install-dialog').close());

async function showIncomingConflicts(result, reviewId) {
  $('incoming-conflicts').hidden = false;
  $('incoming-comparisons').innerHTML = '';
  const conflicts = result.conflicts || [];
  let shown = 0;
  for (const conflict of conflicts) {
    const skillName = conflict.name || conflict.skill;
    const incoming = [...(state.table?.new_skills || []), ...(state.table?.changed_skills || [])]
      .find(s => s.name === skillName && (!conflict.incoming || s.path === conflict.incoming));
    try {
      const comparison = await api('/api/incoming/compare', {
        name: skillName,
        review_id: reviewId,
        relative: incoming?.relative,
        ...(conflict.project ? {project: conflict.project, entry: conflict.entry} : {}),
      });
      const item = document.createElement('details');
      item.className = 'fold fold-inner';
      item.open = true;
      const summary = document.createElement('summary');
      summary.textContent = conflict.project ? `${skillName}（项目：${projectNameOf(conflict.project)}）` : skillName;
      const pre = document.createElement('pre');
      pre.textContent = comparison.comparison;
      item.append(summary, pre);
      $('incoming-comparisons').append(item);
      shown += 1;
    } catch (error) {
      toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
    }
  }
  return shown === conflicts.length;
}

/* 只点一次安装：不再弹确认框，装完直接关窗、刷新列表，中文名在后台补。 */
$('install-apply').addEventListener('click', async event => {
  const button = event.currentTarget;
  const review = dialogReview;
  if (!review) return;
  const skills = [...document.querySelectorAll('[data-install-skill]:checked')].map(input => input.dataset.installSkill);
  const agents = [...document.querySelectorAll('[data-install-agent]:checked')].map(input => input.dataset.installAgent);
  if (!skills.length) { $('install-message').textContent = '请至少勾选一个技能。'; return; }
  const result = await submitJob({
    kind: 'install',
    review_id: review.id,
    skills,
    agents,
  }, {
    button,
    busyText: '正在提交…',
    onError: error => { $('install-message').innerHTML = escape(error.message) + feedbackButton(error.error_id); },
  });
  if (!result) return;
  $('install-dialog').close();
  if (railReview?.id === review.id) clearInstallRail(true);
});

/* ==================== 检查更新：结果显示在技能列表和详情里 ==================== */

/* 检查只查有 agent 在用的技能。查出有新版的，列表里在开关左边出现一个小箭头；
   点它：简单的直接更新（能撤销），改过、有脚本、飞书、被卡住的打开详情，让用户看了再定。 */
const updateState = {
  review: null,
  rows: new Map(),      // 技能名 → 检查结果的那一行
  choices: new Map(),   // 技能名 → upstream / keep / merge（你改过时怎么处理）
  open: new Set(),      // 展开了完整对比的技能
  merges: new Map(),
  explanations: new Map(),
  notices: new Map(),
  signature: '',
  uncheckedHtml: '',
  failedOpen: false,
  starting: false,
  busy: false,
};

const UPDATES_CHIP = '__updates__';

/* 有新版、还没更新的那一行；没有就是 null。更新成功后后台会把 has_update 改成 false。 */
const updateRow = name => {
  const row = updateState.rows.get(name);
  return row?.has_update ? row : null;
};

/* 简单的更新：本机没改过、不是飞书、没被卡住。
   拿不准你改没改过时 local_modified 是空值，也不算简单。 */
const isSimpleUpdate = row => row.local_modified === false
  && row.source?.kind !== 'lark' && !row.blocked_reason && !row.download_error && !row.needs_review;

const updatesWritable = () => Boolean(state.table?.write_allowed && updateState.review?.write_allowed) && !jobsBlocked();

async function refreshUpdates() {
  try {
    const review = await api('/api/updates/progress');
    if (review) showReview(review);
  } catch (error) {
    setTask('updates', {error_id: error.error_id, text: error.message, tone: 'error', retry: () => refreshUpdates()});
  }
}

function showReview(review) {
  if (review.id !== updateState.review?.id) {
    updateState.choices = new Map();
    updateState.open = new Set();
    updateState.merges = new Map();
    updateState.notices = new Map();
    updateState.explanations = new Map();
    updateState.failedOpen = false;
  }
  updateState.review = review;
  updateState.rows = new Map(review.skills.map(row => [row.name, row]));
  if (review.running) {
    // 只写进度，不列正在查哪些来源：来源名对用户没有用，还会让这一行忽长忽短
    setTask('updates', {
      text: review.total ? `正在检查更新 ${review.done}/${review.total}` : '正在检查更新…',
      ratio: review.total ? review.done / review.total : null,
    });
  } else {
    if (review.error) setTask('updates', {text: review.error, error_id: review.error_id, tone: 'error', retry: () => checkUpdates()});
    else clearTask('updates');
  }
  renderUpdateBar();
  // 查出新结果、或更新完一批，列表和详情才重画；进度没变就不动，免得打断正在做的事。
  const signature = [review.id, review.done, review.running, review.update_count].join('|');
  if (signature !== updateState.signature) {
    updateState.signature = signature;
    renderSkillTable();
    if (state.detail) renderDetail();
  }
  if (homeVisible) renderHomeTodos();
}

/* 后台给出的跳过原因和名单；兼容只有数量的旧结果。 */
function uncheckedReasons(review) {
  const items = (Array.isArray(review.unchecked) ? review.unchecked : []).filter(item => Number(item.count) > 0);
  const count = items.reduce((sum, item) => sum + Number(item.count), 0);
  const text = items.length === 1
    ? items[0].reason
    : items.map(item => `${number(item.count)} 个${item.reason}`).join('，');
  return {count, text, single: items.length === 1, known: Array.isArray(review.unchecked)};
}

/* 检查时间用这次检查自己的记录，不用页脚的盘点时间。 */
function updateCheckedAtText(value) {
  const time = Date.parse(value);
  if (Number.isNaN(time)) return '';
  const date = new Date(time);
  const clock = `${date.getHours()}:${String(date.getMinutes()).padStart(2, '0')}`;
  return `${friendlyDate(value)} ${clock}`;
}

/* 查了几个、几个没查、原因、什么时候查的。没查过的不说成最新。 */
function updateResultSentence(review) {
  const rows = review.skills || [];
  const waiting = rows.filter(row => row.has_update).length;
  const failed = rows.filter(row => row.error).length;
  const skipped = uncheckedReasons(review);
  const when = updateCheckedAtText(review.checked_at);
  const finish = text => when ? `${text}（${when} 检查）。` : `${text}。`;
  if (!review.total) {
    let why = '暂无技能';
    if (!skipped.known) why = '本次未记录检查范围';
    else if (skipped.count) {
      const detail = skipped.single ? `${number(skipped.count)} 个技能${skipped.text}` : skipped.text;
      why = `${detail}，已跳过检查`;
    }
    return finish(`全库检查：暂无可检查的技能：${why}`);
  }
  const outcome = waiting ? `${number(waiting)} 个有可用更新`
    : (failed || skipped.count || !skipped.known) ? '未发现可用更新'
    : '均为最新版本';
  const lead = `全库检查：已检查 ${number(review.total)} 个技能，${outcome}`;
  if (!skipped.count) return finish(lead);
  return finish(`${lead}；${number(skipped.count)} 个跳过检查：${skipped.text}`);
}

function renderUncheckedSkills(review, checking) {
  const panel = $('updates-unchecked');
  const groups = (Array.isArray(review?.unchecked) ? review.unchecked : []).filter(group => Number(group.count) > 0);
  panel.hidden = checking || !groups.length;
  if (panel.hidden) return;
  const count = groups.reduce((sum, group) => sum + Number(group.count), 0);
  $('updates-unchecked-summary').textContent = `查看未检查清单（${number(count)}）`;
  const content = groups.map(group => {
    const names = Array.isArray(group.names) ? group.names : [];
    const rows = names.map(name => {
      const skill = state.table?.skills.find(item => item.name === name);
      if (!skill) return '';
      const agents = skill.assigned_agents.map(nameOf).join('、');
      return `<li><button class="link-btn" data-open="${escape(name)}" data-unchecked-detail>${nameHtml(name)}</button>
        <span class="item-note">${agents ? `已启用：${escape(agents)}` : '未启用'}</span></li>`;
    }).join('');
    return `<section class="unchecked-group"><h3>${escape(group.reason)} · ${number(group.count)} 个</h3>
      ${group.description ? `<p>${escape(group.description)}</p>` : ''}
      ${rows ? `<ul>${rows}</ul>` : '<p>这次检查未记录技能名单，重新检查后即可查看。</p>'}</section>`;
  }).join('');
  const list = $('updates-unchecked-list');
  if (updateState.uncheckedHtml !== content) {
    list.innerHTML = content;
    updateState.uncheckedHtml = content;
  }
}

$('updates-unchecked').addEventListener('click', event => {
  const button = event.target.closest('[data-unchecked-detail]');
  if (button) openDetail(button.dataset.open);
});

/* 工具栏：检查按钮（带进度）和“全部更新”。
   查完后在下面写清范围；有新版时数量仍在“全部更新”上。 */
function renderUpdateBar() {
  const review = updateState.review;
  const checking = updateState.starting || Boolean(review?.running);
  const rows = review?.skills || [];
  const waiting = rows.filter(row => row.has_update);
  const batch = waiting.filter(row => !row.blocked_reason && !updateJobFor(row.name));
  const failed = rows.filter(row => row.error);
  const downloads = rows.filter(row => row.has_update && (row.download_error || row.update_stage === 'download'));
  const notUpdated = rows.filter(row => row.update_stage !== 'download' && (row.update_error || (row.has_update && row.blocked_reason)));
  const problems = [...failed, ...downloads, ...notUpdated];
  const failureCounts = [failed.length ? `${failed.length} 个检查失败` : '',
    downloads.length ? `${downloads.length} 个下载失败` : '',
    notUpdated.length ? `${notUpdated.length} 个安装未完成` : ''].filter(Boolean).join('，');

  const check = $('updates-check');
  check.disabled = checking || Boolean(writeBusy);
  check.setAttribute('aria-busy', String(checking));
  check.querySelector('span').textContent = !checking ? '检查更新'
    : review?.running && review.total ? `检查中 ${review.done}/${review.total}` : '检查中…';

  const all = $('updates-all');
  all.hidden = !batch.length;
  all.innerHTML = `${icon('update-up', 'btn-icon')}<span>全部更新</span><span class="n">${batch.length}</span>`;
  all.disabled = checking || updateState.busy || Boolean(writeBusy) || !updatesWritable();

  const sentence = !review || checking ? '' : review.error || updateResultSentence(review);
  const skipped = review ? uncheckedReasons(review) : {count: 0, known: false};
  const allCurrent = sentence && review.total && !waiting.length && !failed.length && !skipped.count && skipped.known;
  const mark = !sentence ? '' : waiting.length ? icon('update-up', 'ico-up') : allCurrent ? icon('check-circle', 'ico-ok') : icon('info');
  const status = sentence ? `<span>${mark}${escape(sentence)}</span>` : '';
  $('updates-status').innerHTML = status + (review?.error ? feedbackButton(review.error_id) : '')
    + (problems.length && !checking ? `<button class="link-btn" data-failed-toggle aria-expanded="${updateState.failedOpen}">${icon('warning')}${failureCounts}</button>` : '');
  renderUncheckedSkills(review, checking);
  const panel = $('updates-failed');
  panel.hidden = !problems.length || checking || !updateState.failedOpen;
  panel.innerHTML = problems.map(row => `<p><strong>${nameHtml(row.name)}</strong>：${escape(row.error || row.download_error || row.update_error || row.blocked_reason)}${feedbackButton(row.error_id)}
    ${row.download_error ? `<button class="link-btn" data-update-problem="${escape(row.name)}">查看技能</button>` : ''}</p>`).join('');
}

$('updates-status').addEventListener('click', event => {
  if (!event.target.closest('[data-failed-toggle]')) return;
  updateState.failedOpen = !updateState.failedOpen;
  renderUpdateBar();
});

$('updates-failed').addEventListener('click', event => {
  const button = event.target.closest('[data-update-problem]');
  if (button) openDetail(button.dataset.updateProblem);
});

async function checkUpdates() {
  updateState.starting = true;
  renderUpdateBar();
  if (homeVisible) renderHomeTodos();
  setTask('updates', {text: '正在准备检查名单…'});
  try {
    showReview(await api('/api/updates/check', {}));
  } catch (error) {
    setTask('updates', {error_id: error.error_id, text: error.message, tone: 'error', retry: () => checkUpdates()});
  } finally {
    updateState.starting = false;
    renderUpdateBar();
    if (homeVisible) renderHomeTodos();
  }
}

$('updates-check').addEventListener('click', checkUpdates);
setInterval(() => { if (updateState.review?.running && !updateState.busy) refreshUpdates(); }, 1200);

$('updates-all').addEventListener('click', event => {
  const names = (updateState.review?.skills || []).filter(row => row.has_update && !row.blocked_reason).map(row => row.name);
  applyUpdates(names, event.currentTarget);
});

/* 列表里的小箭头。 */
function clickUpdateUp(name, button = null) {
  const row = updateRow(name);
  if (!row || updateJobFor(name)) return;
  if (isSimpleUpdate(row) && updatesWritable()) applyUpdates([name], button);
  else openDetail(name);
}

/* 详情里的“有新版”：看改了什么，再决定怎么更新。
   “让 Codex 解释 / 交给 Codex 合并”实际是交给 Codex 这个工具做的，
   和被管理的 agent 无关，所以名字照写 Codex。 */
function detailUpdateHtml(row) {
  const choice = updateState.choices.get(row.name) || 'upstream';
  const merge = updateState.merges.get(row.name);
  const notice = updateState.notices.get(row.name);
  const explanation = updateState.explanations.get(row.name);
  const job = updateJobFor(row.name);
  const canAct = updatesWritable() && !row.blocked_reason && !updateState.busy && !writeBusy && !job;
  if (row.download_error) {
    const github = row.source?.kind === 'github';
    const paired = row.source?.kind === 'lark';
    return `<section class="detail-update" aria-labelledby="detail-update-title">
      <h3 id="detail-update-title">下载失败</h3>
      <p class="item-note">${escape(row.download_error)}${feedbackButton(row.error_id)}</p>
      <button type="button" class="btn btn-small" ${paired ? 'data-update-one' : 'data-update-fetch'}="${escape(row.name)}" ${canAct ? '' : 'disabled'}>重试下载</button>
      ${github ? `<details class="fold fold-inner">
        <summary>使用本地技能文件夹</summary>
        <p class="item-note">从原来源取得这次查到的版本，解压后粘贴包含技能说明文件的完整文件夹路径。${row.commit ? ' 版本标识 ' + escape(row.commit.slice(0, 7)) + '。' : ''}</p>
        <label>技能文件夹路径 <input class="input" data-update-folder></label>
        <button type="button" class="btn btn-small" data-update-offline="${escape(row.name)}" ${canAct ? '' : 'disabled'}>核对文件夹</button>
      </details>` : `<p class="item-note">${paired ? '也可在飞书工具中按官方步骤手动升级整组技能。' : '也可请上架人通过团队分享站重新提供这份技能。'}</p>`}
    </section>`;
  }
  const asks = row.local_modified !== false;   // 改过、或拿不准时，让用户选这份怎么处理
  return `<section class="detail-update" aria-labelledby="detail-update-title">
    <h3 id="detail-update-title"><svg class="btn-icon" aria-hidden="true" focusable="false"><use href="#sp-update-up"/></svg>有新版</h3>
    <p class="update-summary">${row.file_count ? `${number(row.file_count)} 个文件有变化，新增 ${number(row.added_lines)} 行，删除 ${number(row.removed_lines)} 行` : escape(row.status)}${row.updated_at ? ' · 上游 ' + escape(friendlyDate(row.updated_at)) + '更新' : ''}</p>
    ${job ? `<p class="item-note is-job">这项更新已加入队列，${job.status === 'running' ? '处理中。' : '排队中。'}</p>` : ''}
    ${row.blocked_reason ? `<div class="risk-block"><p>${escape(row.blocked_reason)}</p></div>` : ''}
    ${row.update_error ? `<p class="item-note">${row.update_stage === 'download' ? '下载失败' : '安装失败'}：${escape(row.update_error)}${feedbackButton(row.error_id)}</p>` : ''}
    ${row.needs_review ? '<p class="item-note">更新包已核对完整，请查看下方内容变化再更新。</p>' : ''}
    ${row.script_files?.length ? `<div class="risk-block">
      <p><strong>脚本或执行权限发生变化，请先核对</strong></p>
      <p>${row.script_files.map(escape).join('、')}</p>
      ${(row.risk_hits || []).map(hit => `<p class="risk-line">${escape(hit.file)}：${escape(hit.line)}</p>`).join('')}
    </div>` : ''}
    ${row.baseline_uncertain ? '<p class="item-note">无法确认此技能是否有本地修改，默认使用新版。</p>' : ''}
    <div class="update-links">
      <button class="link-btn" data-update-diff="${escape(row.name)}">${updateState.open.has(row.name) ? '收起完整对比' : '查看完整对比'}</button>
      <button class="link-btn" data-update-explain="${escape(row.name)}" ${canAct ? '' : 'disabled'}>让 Codex 解释</button>
      ${asks ? `<button class="link-btn" data-update-merge="${escape(row.name)}" ${canAct ? '' : 'disabled'}>交给 Codex 合并</button>` : ''}
    </div>
    <div class="update-actions">
      ${asks ? `<label class="update-choice">${row.baseline_uncertain ? '本地修改状态未确认' : '此技能已有本地修改'}，更新时
        <select class="input" data-update-choice="${escape(row.name)}" ${canAct ? '' : 'disabled'}>
          <option value="upstream" ${choice === 'upstream' ? 'selected' : ''}>使用新版</option>
          <option value="keep" ${choice === 'keep' ? 'selected' : ''}>保留本地版本</option>
          ${merge ? `<option value="merge" ${choice === 'merge' ? 'selected' : ''}>采用已核对的合并结果</option>` : ''}
        </select></label>` : '<span></span>'}
      <button class="btn btn-primary btn-small" data-update-one="${escape(row.name)}" ${canAct ? '' : 'disabled'}>${job ? (job.status === 'running' ? '处理中' : '排队中') : row.source?.kind === 'lark' ? '更新整组飞书技能' : '更新'}</button>
    </div>
    ${explanation ? `<div class="update-extra"><p>${escape(explanation)}</p></div>` : ''}
    ${notice ? `<div class="update-extra">${notice.pre ? `<pre>${escape(notice.pre)}</pre>` : `<p class="item-note">${escape(notice.text)}${feedbackButton(notice.error_id)}</p>`}</div>` : ''}
    ${merge ? `<div class="update-extra">
      <p><strong>合并预览</strong></p>
      <p>${escape(merge.explanation)}</p>
      ${merge.script_files?.length ? `<div class="risk-block"><p><strong>合并后脚本或执行权限有变化</strong></p><p>${merge.script_files.map(escape).join('、')}</p></div>` : ''}
      <details class="fold fold-inner" open><summary>合并后与本机的差别</summary><pre>${escape(merge.comparison || '内容相同')}</pre></details>
      ${merge.accepted ? '<p class="item-note">已选用这份合并结果，点「更新」后写入。</p>'
        : `<p><button class="btn btn-small" data-update-accept="${escape(row.name)}" ${canAct ? '' : 'disabled'}>我已看过这份合并结果</button></p>`}
    </div>` : ''}
    ${updateState.open.has(row.name) ? `<details class="fold fold-inner" open><summary>完整对比</summary>
      <div class="comparisons">
        ${asks && row.your_changes ? `<div><h4>你的改动</h4><pre>${escape(row.your_changes.comparison || '没有文本变化')}</pre></div>` : ''}
        <div><h4>${row.baseline_uncertain ? '新版与本机的差别' : '新版改了什么'}</h4><pre>${escape(row.comparison || '内容相同')}</pre></div>
      </div>
    </details>` : ''}
  </section>`;
}

/* “你改过”的选择：选“保留我的”时先让后台找出你改过的地方，找不到就退回用新版。 */
async function chooseUpdate(select) {
  const name = select.dataset.updateChoice;
  updateState.choices.set(name, select.value);
  if (select.value !== 'keep') return;
  updateState.busy = true;
  updateState.notices.set(name, {text: '正在检查本地修改…'});
  renderDetail();
  try {
    const result = await api('/api/updates/calibrate', {review_id: updateState.review.id, name});
    updateState.notices.set(name, result.comparison ? {pre: result.comparison} : {text: '未发现本地修改。'});
  } catch (error) {
    updateState.choices.set(name, 'upstream');
    updateState.notices.set(name, {error_id: error.error_id, text: error.message});
    toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
  } finally {
    updateState.busy = false;
    renderDetail();
    renderUpdateBar();
  }
}

async function withDetailWork(button, label, work) {
  await withBusy(button, label, async () => {
    try {
      await work();
    } catch (error) {
      toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
    }
    renderDetail();
  });
}

/* 详情里“有新版”区的按钮。处理了返回 true。 */
async function handleUpdateButton(button) {
  const {updateDiff, updateExplain, updateMerge, updateAccept, updateOne, updateFetch, updateOffline} = button.dataset;
  if (updateDiff) {
    if (updateState.open.has(updateDiff)) updateState.open.delete(updateDiff); else updateState.open.add(updateDiff);
    renderDetail();
  } else if (updateFetch || updateOffline) {
    const folder = updateOffline ? button.closest('details').querySelector('[data-update-folder]').value : undefined;
    await withBusy(button, '正在核对…', async () => {
      try {
        showReview(await api('/api/updates/prepare', {review_id: updateState.review.id, name: updateFetch || updateOffline, folder}));
        if (updateOffline) updateState.open.add(updateOffline);
        renderDetail();
      } catch (error) {
        toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
      }
    });
  } else if (updateOne) {
    await applyUpdates([updateOne], button);
  } else if (updateExplain) {
    await withDetailWork(button, '正在解释…', async () => {
      updateState.explanations.set(updateExplain, (await api('/api/updates/explain', {review_id: updateState.review.id, name: updateExplain})).explanation);
    });
  } else if (updateMerge) {
    await withDetailWork(button, '正在合并…', async () => {
      const result = await api('/api/updates/merge', {review_id: updateState.review.id, name: updateMerge});
      updateState.merges.set(updateMerge, {id: result.merge_id, accepted: false, explanation: result.explanation,
        script_files: result.script_files, comparison: result.comparison});
    });
  } else if (updateAccept) {
    updateState.merges.get(updateAccept).accepted = true;
    updateState.choices.set(updateAccept, 'merge');
    renderDetail();
  } else {
    return false;
  }
  return true;
}

/* 更新能撤销，直接做；会盖掉本地修改、或要连飞书工具整组升级时，先列出来问一句。 */
async function applyUpdates(names, button = null) {
  const review = updateState.review;
  if (!review || updateState.busy || !names.length || jobsBlocked()) return null;
  const lark = names.some(name => updateState.rows.get(name)?.source?.kind === 'lark');
  if (lark) {
    names = [...new Set([...names, ...review.skills.filter(s => s.has_update && s.source?.kind === 'lark').map(s => s.name)])];
    if (names.some(name => updateJobFor(name))) {
      toast({text: '这组飞书技能正在更新，请等这项完成后再试。', tone: 'error', sticky: true});
      return null;
    }
  } else {
    names = names.filter(name => !updateJobFor(name));
    if (!names.length) return null;
  }
  const choices = {};
  const mergeIds = {};
  const reviewed = {};
  for (const name of names) {
    const row = updateState.rows.get(name);
    if (row?.needs_review) reviewed[name] = row.normalized_tree_sha || row.tree_sha;
    const choice = updateState.choices.get(name) || 'upstream';
    choices[name] = choice;
    if (choice === 'merge') {
      const merge = updateState.merges.get(name);
      if (!merge?.accepted) {
        if (names.length > 1) continue;
        toast({text: `「${titleOf(name)}」：请先生成合并结果，并确认已看过。`, tone: 'error', sticky: true});
        return null;
      }
      mergeIds[name] = merge.id;
    }
  }
  const overwrites = names.length > 1 && names.some(name => {
    const row = updateState.rows.get(name);
    return choices[name] === 'upstream' && (row.local_modified || row.baseline_uncertain)
      || choices[name] === 'merge' && !mergeIds[name];
  });
  if (overwrites || lark) {
    const items = names.map(name => {
      const row = updateState.rows.get(name);
      const notes = [
        choices[name] === 'keep' ? '保留我的' : choices[name] === 'merge'
          ? mergeIds[name] ? '用已核对的合并结果' : '合并结果尚未确认，本次会跳过'
          : row.local_modified ? '已有本地修改，将替换为新版' : row.baseline_uncertain ? '本地修改状态未确认，将替换为新版' : '',
        row.script_files?.length ? '脚本有变化' : '',
        row.download_error ? '会先重试下载，有本地改动的技能需另行核对' : '',
        row.source?.kind === 'lark' ? '飞书技能，整组一起更新' : '',
      ].filter(Boolean);
      return {name, note: notes.join('；')};
    });
    const ok = await confirmDialog({
      title: '更新这些技能',
      lines: [`会尝试更新 ${names.length} 个技能，没成功的会列出原因，其他技能继续更新。`, lark ? '飞书技能要整组一起更新，会同时升级飞书工具和全部飞书技能。' : ''],
      groups: [{label: `更新 ${names.length} 个技能`, items}],
      note: '更新后可以撤销。', okText: '更新',
    });
    if (!ok) return null;
  }
  const result = await submitJob({
    kind: 'update',
    review_id: review.id,
    skills: names,
    choices,
    merge_ids: mergeIds,
    reviewed,
    confirm_lark_cli: lark,
  }, {button, busyText: '正在提交…'});
  renderUpdateBar();
  if (state.detail) renderDetail();
  return result;
}

/* ==================== 清理页：一张表，分「在用」和「未启用」两栏 ==================== */

const CLEANUP_SOURCES = {github: 'GitHub', lark: '飞书官方', team: '团队商店', skip: '自制'};
const CLEANUP_FILTERS = ['agent', 'group', 'tag', 'source'];

const cleanupSelection = () => state.cleanupTab === 'on' ? state.cleanupSelected : state.idleSelected;
const cleanupLocked = () => Boolean(writeBusy) || jobsBlocked() || !state.table?.write_allowed;
const cleanupSelectableRows = rows => rows.filter(skill => !cleanupJobFor(skill.name));
const cleanupFiltersActive = () => Object.values(state.cleanupFilters).some(Boolean);
const cleanupSourceKind = skill => skill?.source_kind || '';
const cleanupSourceLabel = kind => CLEANUP_SOURCES[kind] || kind;

/* 撤下前给了谁、什么时候撤下的，都直接看技能表这一行。 */
function cleanupMeta(skill) {
  return {
    withdrawn: Boolean(skill?.withdrawn),
    withdrawn_at: skill?.withdrawn_at ?? null,
    previous_agents: Array.isArray(skill?.previous_agents) ? skill.previous_agents : [],
    previous_projects: Array.isArray(skill?.previous_projects) ? skill.previous_projects : [],
  };
}

const skillInUseNow = name => (state.saved[name] || []).length > 0 || (state.projectSaved[name] || []).length > 0;

/* 在用：至少给了一个 Agent 或项目。未启用：全局和项目都没给，包括撤下来的和从没启用过的。 */
function cleanupTabSkills(tab = state.cleanupTab) {
  return (state.table?.skills || []).filter(skill => !skill.read_only).filter(skill => {
    const assigned = (state.saved[skill.name] || []).length > 0 || (state.projectSaved?.[skill.name] || []).length > 0;
    return tab === 'on' ? assigned : !assigned;
  });
}

const cleanupAgentIds = (skill, tab = state.cleanupTab) => {
  if (tab === 'on') {
    return [
      ...(state.saved[skill.name] || []),
      ...(state.projectSaved?.[skill.name] || []).map(id => `project:${id}`),
    ];
  }
  const meta = cleanupMeta(skill);
  return [
    ...meta.previous_agents,
    ...meta.previous_projects.map(id => `project:${id}`),
  ];
};

function cleanupMatchesFilters(skill) {
  const {agent, group, tag, source} = state.cleanupFilters;
  return (!agent || cleanupAgentIds(skill).includes(agent))
    && (!group || groupOf(skill.name) === group)
    && (!tag || (skill.tags || []).includes(tag))
    && (!source || cleanupSourceKind(skill) === source);
}

/* 在用栏占用多的在前；未启用栏按撤下时间新的在前，没撤下过的排后面。 */
function cleanupVisibleRows() {
  const query = $('cleanup-search').value.trim().toLowerCase();
  const rows = cleanupTabSkills()
    .filter(skill => matchesQuery(skill, query))
    .filter(cleanupMatchesFilters);
  const cmp = typeof compareZh === 'function' ? compareZh : (a, b) => a.localeCompare(b, 'zh-CN');
  const byTitle = (a, b) => cmp(titleOf(a.name), titleOf(b.name));
  if (state.cleanupTab === 'on') {
    return rows.sort((a, b) => b.description_tokens - a.description_tokens || byTitle(a, b));
  }
  const when = skill => {
    const time = Date.parse(cleanupMeta(skill).withdrawn_at || '');
    return Number.isNaN(time) ? 0 : time;
  };
  return rows.sort((a, b) => {
    const aw = cleanupMeta(a).withdrawn, bw = cleanupMeta(b).withdrawn;
    if (aw !== bw) return aw ? -1 : 1;
    if (aw) {
      const byDate = when(b) - when(a);
      if (byDate) return byDate;
    }
    return b.description_tokens - a.description_tokens || byTitle(a, b);
  });
}

function cleanupFilterOptions(skills) {
  const options = {agent: new Map(), group: new Map(), tag: new Map(), source: new Map()};
  const add = (map, key) => { if (key) map.set(key, (map.get(key) || 0) + 1); };
  const hasGroups = Boolean(state.table?.groups?.length);
  for (const skill of skills) {
    for (const id of cleanupAgentIds(skill)) add(options.agent, id);
    if (hasGroups) add(options.group, groupOf(skill.name));
    for (const tag of skill.tags || []) add(options.tag, tag);
    const source = cleanupSourceKind(skill);
    if (CLEANUP_SOURCES[source]) add(options.source, source);
  }
  return options;
}

function cleanupOptionEntries(key, map) {
  const entries = [...map.entries()].filter(([, count]) => count > 0);
  const cmp = typeof compareZh === 'function' ? compareZh : (a, b) => a.localeCompare(b, 'zh-CN');
  if (key === 'agent') {
    const order = new Map(state.agents.map((agent, index) => [agent.id, index]));
    entries.sort((a, b) => (order.get(a[0]) ?? 999) - (order.get(b[0]) ?? 999)
      || cmp(nameOf(a[0]), nameOf(b[0])));
  } else if (key === 'source') {
    const order = Object.keys(CLEANUP_SOURCES);
    entries.sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0]));
  } else {
    const groupLast = value => key === 'group' && value === '未分组' ? 1 : 0;
    entries.sort((a, b) => groupLast(a[0]) - groupLast(b[0])
      || b[1] - a[1] || cmp(a[0], b[0]));
  }
  return entries;
}

const cleanupOptionLabel = (key, value) => {
  if (key === 'agent') {
    return String(value).startsWith('project:') ? `项目：${projectNameOf(String(value).slice(8))}` : nameOf(value);
  }
  return key === 'source' ? cleanupSourceLabel(value) : value;
};

/* 筛选只在当前栏真有可选项时出现，选项后面带数量。下拉框不重画，键盘选择不会丢焦点。 */
function renderCleanupFilters(skills) {
  const options = cleanupFilterOptions(skills);
  let visible = false;
  for (const key of CLEANUP_FILTERS) {
    const wrap = $(`cleanup-filter-${key}-wrap`);
    const select = $(`cleanup-filter-${key}`);
    const entries = cleanupOptionEntries(key, options[key]);
    if (!entries.length) {
      state.cleanupFilters[key] = '';
      wrap.hidden = true;
      select.innerHTML = '';
      delete select.dataset.signature;
      continue;
    }
    visible = true;
    wrap.hidden = false;
    const total = skills.length;
    const signature = `${total}|${entries.map(([value, count]) => `${value}:${count}:${cleanupOptionLabel(key, value)}`).join('|')}`;
    if (select.dataset.signature !== signature) {
      select.innerHTML = `<option value="">全部</option>` + entries.map(([value, count]) =>
        `<option value="${escape(value)}">${escape(cleanupOptionLabel(key, value))}（${count}）</option>`).join('');
      select.dataset.signature = signature;
    }
    if (state.cleanupFilters[key] && !options[key].has(state.cleanupFilters[key])) state.cleanupFilters[key] = '';
    select.value = state.cleanupFilters[key];
    select.disabled = Boolean(writeBusy);
  }
  $('cleanup-filters').hidden = !visible;
  $('cleanup-clear-filters').hidden = !cleanupFiltersActive();
  $('cleanup-clear-filters').disabled = Boolean(writeBusy);
}

function renderCleanupTabs(allSkills) {
  const nOn = allSkills.filter(skill => skillInUseNow(skill.name)).length;
  const disabled = Boolean(writeBusy) ? ' disabled' : '';
  renderButtons($('cleanup-tabs'), `<button type="button" class="seg" data-cleanup-tab="on" aria-pressed="${state.cleanupTab === 'on'}"${disabled}>已启用<span class="n">${nOn}</span></button>
    <button type="button" class="seg" data-cleanup-tab="off" aria-pressed="${state.cleanupTab === 'off'}"${disabled}>未启用<span class="n">${allSkills.length - nOn}</span></button>`, 'data-cleanup-tab');
}

const cleanupAgentTags = (agentIds, projectIds = []) => [
  ...(agentIds || []).map(id => `<span class="agent-tag">${swatch(id)}${escape(nameOf(id))}</span>`),
  ...(projectIds || []).map(id => `<span class="agent-tag project-tag">${icon('folder')}项目：${escape(projectNameOf(id))}</span>`),
].join('');

function cleanupRowHtml(skill, locked) {
  const job = cleanupJobFor(skill.name);
  const selected = !job && cleanupSelection().has(skill.name);
  const meta = cleanupMeta(skill);
  const agents = state.cleanupTab === 'on'
    ? `<div class="cleanup-agents">${cleanupAgentTags(state.saved[skill.name] || [], state.projectSaved[skill.name] || [])}</div>`
    : (meta.previous_agents.length || meta.previous_projects.length)
      ? `<div class="cleanup-agent-cell">
          <div><span class="cleanup-was">撤下前：</span><span class="cleanup-agents">${cleanupAgentTags(meta.previous_agents, meta.previous_projects)}</span></div>
          ${meta.withdrawn_at ? `<span class="cell-note">撤下于 ${escape(friendlyDate(meta.withdrawn_at))}</span>` : ''}
        </div>`
      : '<span class="muted">尚未在任何 Agent 或项目启用</span>';
  const label = state.cleanupTab === 'on' ? `选择要撤下的 ${titleOf(skill.name)}` : `选择 ${titleOf(skill.name)}`;
  const jobNote = job
    ? `<p class="row-note is-job">${job.status === 'running' ? '处理中：正在写入' : '排队中：已提交，等待处理'}</p>`
    : '';
  return `<tr${selected ? ' class="is-selected"' : ''}${job ? ' class="is-job"' : ''}>
    <td class="col-check"><label class="check-hit"><input type="checkbox" data-cleanup="${escape(skill.name)}"
      aria-label="${escape(label + (job ? '，' + (job.status === 'running' ? '处理中' : '排队中') : ''))}" ${selected ? 'checked' : ''} ${locked || job ? 'disabled' : ''}></label></td>
    <td><button type="button" class="cleanup-name" data-open="${escape(skill.name)}">${nameHtml(skill.name)}</button>${jobNote}${skill.summary ? `<p class="skill-desc">${escape(skill.summary)}</p>` : ''}</td>
    <td>${agents}</td>
    <td class="col-num">${tokenText(skill.description_tokens)}</td>
  </tr>`;
}

function cleanupEmptyHtml() {
  if ($('cleanup-search').value.trim() || cleanupFiltersActive()) return emptyInner('search', '未找到匹配技能');
  return state.cleanupTab === 'on'
    ? emptyInner('check-circle', '没有可撤下的技能')
    : emptyInner('cleanup', '暂无未启用的技能');
}

function syncCleanupSelectAll(rows) {
  const box = $('cleanup-select-all');
  const selected = cleanupSelection();
  const selectable = cleanupSelectableRows(rows);
  const chosen = selectable.filter(skill => selected.has(skill.name)).length;
  box.disabled = cleanupLocked() || !selectable.length;
  box.checked = selectable.length > 0 && chosen === selectable.length;
  box.indeterminate = chosen > 0 && chosen < selectable.length;
  box.setAttribute('aria-label', selectable.length ? `全选当前列表的 ${selectable.length} 个技能` : '当前列表没有可选择的技能');
}

function renderCleanup() {
  if (state.page !== 'cleanup') return;
  // 还没整理过就没有可清理的名单。先说明，不去读，免得报错后列表一直停在“正在读取…”。
  const pending = awaitingFirstOrganization();
  $('cleanup-pending').hidden = !pending;
  $('cleanup-ready').hidden = pending;
  if (pending) {
    hideActionBar();
    return;
  }
  const known = new Map((state.table?.skills || []).map(skill => [skill.name, skill]));
  // 已经不符合所在栏的选择自动去掉：在用的现在没分给任何 Agent，未启用的又被分配回去了。
  if (state.table) {
    for (const name of [...state.cleanupSelected]) {
      if (!known.has(name) || !skillInUseNow(name) || cleanupJobFor(name)) state.cleanupSelected.delete(name);
    }
    for (const name of [...state.idleSelected]) {
      if (!known.has(name) || skillInUseNow(name) || cleanupJobFor(name)) state.idleSelected.delete(name);
    }
  }
  renderCleanupTabs((state.table?.skills || []).filter(skill => !skill.read_only));
  renderCleanupFilters(cleanupTabSkills());
  const rows = cleanupVisibleRows();
  $('cleanup-result-count').textContent = state.table && (cleanupFiltersActive() || $('cleanup-search').value.trim()) ? `找到 ${rows.length} 个` : '';
  const on = state.cleanupTab === 'on';
  $('cleanup-token-head').setAttribute('aria-sort', on ? 'descending' : 'none');
  $('cleanup-token-head').title = on ? '按 Token 占用从高到低排列' : '未启用栏按撤下时间从新到旧排列';
  $('cleanup-token-sort').hidden = !on;
  const body = $('cleanup-rows');
  const scope = JSON.stringify([state.cleanupTab, state.cleanupFilters]);
  const sameScope = cleanupScope === scope + $('cleanup-search').value;
  const markup = !state.table
    ? '<tr><td class="empty" colspan="4">正在读取技能列表…</td></tr>'
    : rows.map(skill => cleanupRowHtml(skill, cleanupLocked())).join('')
      || `<tr><td class="empty" colspan="4">${cleanupEmptyHtml()}</td></tr>`;
  const draw = () => { body.innerHTML = markup; };
  if (markup === cleanupMarkup) {
    // 读回来的和眼前一样，不重画；只把没被接受的勾选改回去。
    for (const input of body.querySelectorAll('input[data-cleanup]')) input.checked = input.defaultChecked;
  } else if (sameScope) rearrange(body, row => row.querySelector('[data-cleanup]')?.dataset.cleanup, draw); else draw();
  cleanupMarkup = markup;
  cleanupScope = scope + $('cleanup-search').value;
  swapContent(body, scope);
  syncCleanupSelectAll(rows);
  renderCleanupActionBar();
}

function cleanupPickHtml(name) {
  const meta = cleanupMeta(state.skillIndex.get(name));
  const detail = state.cleanupTab === 'on'
    ? (state.saved[name] || []).map(nameOf).join('、')
    : meta.previous_agents.map(nameOf).join('、') || '尚未启用过';
  return `<li><p>「${escape(titleOf(name))}」<small>${escape(detail)}</small></p>
    <button class="btn btn-quiet btn-small" data-cleanup-unpick="${escape(name)}"${cleanupLocked() ? ' disabled' : ''}>取消选择</button></li>`;
}

/* 已选里被搜索或筛选藏起来的：托盘和确认框都要说清，操作照样包括它们。 */
function cleanupHidden(names) {
  const shown = new Set(cleanupVisibleRows().map(skill => skill.name));
  return names.filter(name => !shown.has(name));
}
const cleanupHiddenLine = (hidden, verb) => hidden.length
  ? `其中 ${hidden.length} 个不在当前列表（被搜索或筛选隐藏），也会一并${verb}。` : '';
const cleanupConfirmItems = (names, hidden) => names.map(name => ({name, note: hidden.includes(name) ? '不在当前列表' : ''}));

/* 只留当前列表里的已选，去掉被藏起来的。 */
function keepVisibleCleanup() {
  for (const name of cleanupHidden([...cleanupSelection()])) cleanupSelection().delete(name);
  renderCleanup();
}

let cleanupScope = '';
let cleanupMarkup = '';

/* 底部托盘：两栏各记各的选择。在用栏说能释放多少 Token；未启用栏说哪几个能恢复。 */
function renderCleanupActionBar() {
  if (state.page !== 'cleanup') return;
  if (awaitingFirstOrganization()) return hideActionBar();
  const names = [...cleanupSelection()];
  if (!names.length) return hideActionBar();
  const locked = cleanupLocked();
  const restorable = state.cleanupTab === 'off'
    ? names.filter(name => cleanupMeta(state.skillIndex.get(name)).withdrawn)
    : [];
  let note = '';
  if (state.cleanupTab === 'on') {
    const savings = state.agents.map(agent => {
      const cost = names.filter(name => (state.saved[name] || []).includes(agent.id))
        .reduce((sum, name) => sum + (state.skillIndex.get(name)?.description_tokens || 0), 0);
      return cost ? `${agent.name} 可少占用约 ${tokenText(cost)} Token` : '';
    }).filter(Boolean);
    note = [savings.join('、'), '撤下后保留本地文件，随时可恢复'].filter(Boolean).join('。');
  } else if (!restorable.length) {
    note = '尚未启用过的技能请到技能页启用。';
  } else if (restorable.length < names.length) {
    note = `已选里共 ${restorable.length} 个可恢复；尚未启用过的技能请到技能页启用。`;
  } else {
    note = '恢复后按撤下前的分配重新启用。';
  }
  const picked = names.map(cleanupPickHtml).join('');
  const collapsed = names.length > 6;
  const hidden = cleanupHidden(names);
  const shownCount = names.length - hidden.length;
  // 未启用栏：删除包括全部隐藏的；恢复只包括其中撤下过的，按真实数字分开说。
  const hiddenRestorable = hidden.filter(name => restorable.includes(name)).length;
  if (hidden.length) note = (state.cleanupTab === 'on' ? `下面的操作也会包括这 ${hidden.length} 个。`
    : `删除会包括这 ${hidden.length} 个${hiddenRestorable ? `，恢复会包括其中 ${hiddenRestorable} 个` : ''}。`) + note;
  const keep = hidden.length && shownCount
    ? [{label: `只留当前列表的 ${shownCount} 个`, kind: 'btn btn-quiet', disabled: locked, action: () => keepVisibleCleanup()}] : [];
  showActionBar({
    text: hidden.length ? `已选 ${names.length} 个技能，其中 ${hidden.length} 个不在当前列表` : `已选 ${names.length} 个技能`,
    note,
    items: collapsed ? '' : picked,
    extra: collapsed ? `<details class="fold fold-inner cleanup-picked"><summary>已选名单（${names.length}）</summary><ul class="action-list">${picked}</ul></details>` : '',
    buttons: state.cleanupTab === 'on' ? [
      {label: '全部取消', kind: 'btn btn-quiet', disabled: locked, action: () => { state.cleanupSelected.clear(); renderCleanup(); }},
      ...keep,
      {label: `删除 (${names.length})`, kind: 'btn btn-danger-ink is-apart', disabled: locked, action: button => applyCleanupDelete(button)},
      {label: `撤下 (${names.length})`, kind: 'btn btn-primary', disabled: locked, action: button => applyCleanup(button)},
    ] : [
      {label: '全部取消', kind: 'btn btn-quiet', disabled: locked, action: () => { state.idleSelected.clear(); renderCleanup(); }},
      ...keep,
      {label: `删除 (${names.length})`, kind: 'btn btn-danger-ink is-apart', disabled: locked, action: button => applyCleanupDelete(button)},
      {label: `恢复 (${restorable.length})`, kind: 'btn btn-primary', disabled: locked || !restorable.length, action: button => applyCleanupRestore(button)},
    ],
  });
}

async function loadCleanup() {
  if (!state.agentsView) {
    try { await refreshAgents(); } catch { /* 没读到 agent 状态时，下面仍按清理名单的结果说明原因。 */ }
  }
  if (awaitingFirstOrganization()) {
    state.cleanup = null;
    renderCleanup();
    if (homeVisible) renderHomeTodos();
    return;
  }
  try {
    state.cleanup = await api('/api/cleanup');
  } catch (error) {
    toast({error_id: error.error_id, text: '清理信息读取失败：' + error.message, tone: 'error'});
  }
  renderCleanup();
  if (homeVisible) renderHomeTodos();
}

/* 提交成功后去掉这次提交的勾选；别的栏、别的技能的选择都留着。 */
function dropCleanupSelection(names) {
  for (const name of names) {
    state.cleanupSelected.delete(name);
    state.idleSelected.delete(name);
  }
  renderCleanup();
}

/* 撤下：先请后台核对一遍。能随时恢复，直接做；会影响别的技能、你的文件，或选中的不在眼前时才先问。 */
async function applyCleanup(button) {
  const skills = [...state.cleanupSelected];
  if (!skills.length || cleanupLocked()) return;
  let plan;
  try {
    plan = await withBusy(button, '正在核对…', () => api('/api/cleanup/preview', {skills}));
  } catch (error) {
    toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
    return;
  }
  const files = new Set((plan.path_warnings || []).map(warning => warning.file));
  const hidden = cleanupHidden(skills);
  const surprising = hidden.length || files.size || plan.dependency_warnings?.length;
  const ok = !surprising || await confirmDialog({
    title: '撤下这些技能',
    lines: [`将从全部 Agent 撤下这 ${skills.length} 个技能，保留本地文件，随时可恢复。`,
            cleanupHiddenLine(hidden, '撤下'),
            ...(plan.dependency_warnings || []),
            files.size ? `有 ${files.size} 份文件引用了当前技能位置，撤下后可能需要调整引用。` : ''],
    groups: [{label: '要撤下的技能', items: cleanupConfirmItems(skills, hidden)}],
    note: '可通过提示条或操作记录撤销本次操作。', okText: '撤下',
  });
  if (!ok) return;
  const result = await submitJob({
    kind: 'cleanup_withdraw',
    skills,
    seen: {
      dependency_warnings: plan.dependency_warnings || [],
      path_warnings: plan.path_warnings || [],
    },
  }, {button, busyText: '正在提交…'});
  if (result) dropCleanupSelection(skills);
}

/* 删除：先核对。核对失败只弹提示，不弹确认框；确认按钮用提醒色。 */
async function applyCleanupDelete(button) {
  const tab = state.cleanupTab;
  const selection = tab === 'on' ? state.cleanupSelected : state.idleSelected;
  const skills = [...selection];
  if (!skills.length || cleanupLocked()) return;
  let plan;
  try {
    plan = await withBusy(button, '正在核对…', () => api('/api/cleanup/delete/preview', {skills}));
  } catch (error) {
    toast({error_id: error.error_id, text: error.message, tone: 'error', sticky: true});
    return;
  }
  const targets = Array.isArray(plan.skills) && plan.skills.length ? plan.skills : skills;
  const files = new Set((plan.path_warnings || []).map(warning => warning.file));
  const irreplaceable = new Set(plan.irreplaceable || []).size;
  const hidden = cleanupHidden(targets);
  const ok = await confirmDialog({
    title: '删除这些技能',
    lines: [
      `将从技能库删除这 ${targets.length} 个技能，所有 Agent 都不能再使用。`,
      cleanupHiddenLine(hidden, '删除'),
      ...(plan.dependency_warnings || []),
      irreplaceable ? `其中 ${irreplaceable} 个是自制或改过的技能，删除后无法从网上重新获取。` : '',
      files.size ? `有 ${files.size} 份文件引用了当前技能位置，删除后可能需要调整引用。` : '',
    ],
    groups: [{label: '要删除的技能', items: cleanupConfirmItems(targets, hidden)}],
    note: '可通过提示条或操作记录撤销。只能撤销最近 10 次操作。',
    okText: '删除',
    danger: true,
  });
  if (!ok) return;
  const result = await submitJob({
    kind: 'cleanup_delete',
    skills: targets,
    seen: {
      dependency_warnings: plan.dependency_warnings || [],
      path_warnings: plan.path_warnings || [],
      irreplaceable: plan.irreplaceable || [],
    },
  }, {button, busyText: '正在提交…'});
  if (result) dropCleanupSelection([...new Set([...skills, ...targets])]);
}

/* 恢复：只提交选中里确实撤下过的，按撤下前的分配重新启用。 */
async function applyCleanupRestore(button) {
  const skills = [...state.idleSelected].filter(name => cleanupMeta(state.skillIndex.get(name)).withdrawn);
  if (!skills.length || cleanupLocked()) return;
  const hidden = cleanupHidden(skills);
  const ok = !hidden.length || await confirmDialog({
    title: '恢复这些技能',
    lines: [`将按撤下前的分配重新启用这 ${skills.length} 个技能。`, cleanupHiddenLine(hidden, '恢复')],
    groups: [{label: '要恢复的技能', items: cleanupConfirmItems(skills, hidden)}],
    note: '可通过提示条或操作记录撤销本次操作。', okText: '恢复',
  });
  if (!ok) return;
  const result = await submitJob({kind: 'restore', skills}, {button, busyText: '正在提交…'});
  if (result) dropCleanupSelection(skills);
}

debounceInput($('cleanup-search'), renderCleanup);

$('cleanup-tabs').addEventListener('click', event => {
  const button = event.target.closest('[data-cleanup-tab]');
  if (!button) return;
  state.cleanupTab = button.dataset.cleanupTab === 'off' ? 'off' : 'on';
  renderCleanup();
});

$('cleanup-filters').addEventListener('change', event => {
  const select = event.target.closest('select[data-cleanup-filter]');
  if (!select) return;
  state.cleanupFilters[select.dataset.cleanupFilter] = select.value;
  renderCleanup();
});

$('cleanup-clear-filters').addEventListener('click', () => {
  for (const key of Object.keys(state.cleanupFilters)) state.cleanupFilters[key] = '';
  renderCleanup();
});

$('cleanup-select-all').addEventListener('change', event => {
  const names = cleanupSelectableRows(cleanupVisibleRows()).map(skill => skill.name);
  const selection = cleanupSelection();
  for (const name of names) {
    if (event.target.checked) selection.add(name); else selection.delete(name);
  }
  for (const input of $('cleanup-rows').querySelectorAll('input[data-cleanup]')) {
    if (!names.includes(input.dataset.cleanup)) continue;
    input.checked = event.target.checked;
    input.closest('tr')?.classList.toggle('is-selected', event.target.checked);
  }
  syncCleanupSelectAll(cleanupVisibleRows());
  renderCleanupActionBar();
});

$('cleanup-rows').addEventListener('change', event => {
  const name = event.target.dataset.cleanup;
  if (!name) return;
  if (event.target.checked) cleanupSelection().add(name); else cleanupSelection().delete(name);
  event.target.closest('tr')?.classList.toggle('is-selected', event.target.checked);
  syncCleanupSelectAll(cleanupVisibleRows());
  renderCleanupActionBar();
});

$('cleanup-rows').addEventListener('click', event => {
  const open = event.target.closest('[data-open]');
  if (open) { openDetail(open.dataset.open); return; }
  const row = event.target.closest('tr');
  if (!row || event.target.closest('input, label, button, a')) return;
  const box = row.querySelector('input[data-cleanup]');
  if (box && !box.disabled) box.click();
});

$('cleanup-organize').addEventListener('click', () => showPage('skills'));


/* ==================== 操作记录页 ==================== */

function renderLog() {
  if (state.page !== 'settings') {
    if (homeVisible) renderHomeLog();
    return;
  }
  $('log-list').innerHTML = state.logs.slice(0, 10).map(record => `<li class="${record.undone ? 'is-undone' : ''}">
    <span class="log-time">${escape(new Date(record.time).toLocaleString('zh-CN'))}</span>
    <div class="log-body">
      <p>${escape(namedMessage(record.message, record.skills))}</p>
      ${record.undone ? `<p class="item-note"><span class="tag tag-quiet">${icon('undo')}已撤销</span></p>` : record.undo_of ? `<p class="item-note"><span class="tag tag-quiet">${icon('undo')}这是一次撤销</span></p>` : ''}
      ${(record.skills || []).length ? `<details class="fold fold-inner"><summary>涉及 ${record.skills.length} 个技能</summary>
        <p class="item-note">${record.skills.map(name => escape(titleOf(name))).join('、')}</p></details>` : ''}
    </div>
    <span class="log-end">${record.undone || record.undo_of || !state.table?.write_allowed || writeBusy ? ''
      : `<button class="btn btn-small btn-quiet" data-undo="${escape(record.id)}">${icon('undo')}<span>撤销…</span></button>`}</span>
  </li>`).join('') || `<li><div class="empty">${emptyInner('log', '暂无操作记录', hint('做过分配、更新、清理之后，都会记在这里。'))}</div></li>`;
}

$('log-export').addEventListener('click', async () => {
  try {
    await withBusy($('log-export'), '正在导出…', async () => {
      const records = await api('/api/log');
      downloadTextFile('skill-pilot-operations.json', JSON.stringify(records, null, 2) + '\n');
      toast({text: `已导出全部 ${records.length} 条操作记录。`});
    });
  } catch (error) {
    toast({error_id: error.error_id, text: error.message, tone: 'error'});
  }
});

$('log-list').addEventListener('click', async event => {
  const button = event.target.closest('[data-undo]');
  if (!button) return;
  const id = button.dataset.undo;
  const record = state.logs.find(item => item.id === id);
  await undoOperation(id, {skills: record?.skills || [], message: record?.message || '', button, ask: true});
});

/* ==================== 诊断与备份页 ==================== */

const CATEGORIES = {user: '用户技能', builtin: '软件内置', plugin: '插件技能', plugin_cache: '插件或市场缓存',
                    vendor: '下载的候选库', unknown_agent: '疑似新 Agent', ignored: '已忽略',
                    backup_temp: '备份或临时目录', reference: '参考资料'};

/* 扫描条目里的 agent 编号翻成名字，再写成一句给人看的话。 */
function manualOnlyText(skill) {
  const names = (skill.manual_only_for || []).map(nameOf);
  return names.length ? `<p class="item-note">${escape(names.join('、') + ' 只允许手动调用')}</p>` : '';
}

const disabledBySkillCache = new WeakMap();

function disabledAgentsFor(skillName, data = state.inventory) {
  const disabled = data?.disabled;
  if (!disabled || typeof disabled !== 'object') return [];
  let map = disabledBySkillCache.get(disabled);
  if (!map) {
    map = new Map();
    for (const [id, value] of Object.entries(disabled)) {
      for (const name of value?.names || []) {
        let list = map.get(name);
        if (!list) { list = []; map.set(name, list); }
        list.push(id);
      }
    }
    disabledBySkillCache.set(disabled, map);
  }
  return map.get(skillName) || [];
}

function disabledText(skill, data = state.inventory) {
  const names = disabledAgentsFor(skill.name, data).map(nameOf);
  return names.length ? `<p class="item-note">${escape(names.join('、') + ' 已停用')}</p>` : '';
}

function renderInventoryRows() {
  if (state.page !== 'settings' || !state.inventory) return;
  const data = state.inventory;
  const search = $('inventory-search')?.value.toLowerCase() || '';
  const includeReadonly = $('include-readonly').checked;
  const chosen = $('root-filter').value;
  const rows = data.roots
    .filter(root => (!chosen || root.path === chosen) && (includeReadonly || root.category === 'user'))
    .flatMap(root => (root.skills || []).map(skill => ({skill, root})))
    .filter(({skill}) => (skill.name + ' ' + skill.description).toLowerCase().includes(search));
  $('inventory-count').textContent = `显示 ${rows.length} 个目录入口。同一个技能在不同目录里会各列一行。`;
  $('inventory-rows').innerHTML = rows.map(({skill, root}) => `<tr>
    <td><div class="skill-line"><strong>${escape(skill.name)}</strong>${skill.name_mismatch ? '<span class="tag tag-quiet">名称与文件夹名称不同</span>' : ''}</div>
      <p class="skill-desc" title="${escape(skill.description)}">${escape(skill.description)}</p></td>
    <td><p class="mono">${pathLabel(skill.path)}</p>${skill.link_target ? `<p class="item-note">指向 ${pathLabel(skill.link_target)}</p>` : ''}
      <p class="item-note">${escape((root.readers || []).map(nameOf).join(' / '))} · ${escape(CATEGORIES[root.category] || root.category)}</p></td>
    <td>${escape(skill.broken ? '链接已失效' : skill.kind === 'link' ? '链接到另一位置' : '存放完整文件')}
      ${manualOnlyText(skill)}${disabledText(skill, data)}
      ${skill.model_invocable === false ? '<p class="item-note">只允许手动调用</p>' : ''}
      ${skill.warning ? `<p class="item-note">${escape(skill.warning)}</p>` : ''}</td>
    <td class="col-num">${number(skill.description_chars)}</td>
  </tr>`).join('') || '<tr><td class="empty" colspan="4">没有符合条件的技能。</td></tr>';
}

function renderDiagnostics() {
  if (state.page !== 'settings' || !state.inventory) return;
  const data = state.inventory;
  renderMigrationStatus();

  $('conflict-count').textContent = data.conflicts.length ? `${data.conflicts.length} 组` : '没有';
  $('conflict-list').innerHTML = data.conflicts.map(conflict => `<details class="fold fold-inner">
    <summary>${escape(conflict.name)}<span class="tag tag-quiet">${conflict.versions.length} 种内容</span></summary>
    ${conflict.versions.map((version, index) => `<div class="version">
      <p><strong>第 ${index + 1} 份</strong>${version.copies[0].version ? ' · 版本 ' + escape(version.copies[0].version) : ''}</p>
      ${version.copies.map(copy => `<p class="mono">${pathLabel(copy.path)}</p>`).join('')}
    </div>`).join('')}
  </details>`).join('') || '<p class="empty">没有发现同名不同内容的技能。</p>';

  const rootSelect = $('root-filter');
  const current = rootSelect.value;
  rootSelect.innerHTML = '<option value="">全部用户技能目录</option>'
    + data.roots.map(root => `<option value="${escape(root.path)}">${pathLabel(root.path)}（${root.entry_count} 个入口）</option>`).join('');
  rootSelect.value = current;

  renderInventoryRows();

  $('root-list').innerHTML = data.roots.map(root => `<tr>
    <td class="mono">${pathLabel(root.path)}${root.exists ? '' : '<p class="item-note">目录还不存在</p>'}
      ${root.unresolved_links.length ? `<p class="item-note">另有 ${root.unresolved_links.length} 个目录链接已失效。</p>` : ''}</td>
    <td>${escape(CATEGORIES[root.category] || root.category)}</td>
    <td class="col-num">${number(root.entry_count)}</td>
    <td class="col-num">${number(root.broken_count)}</td>
  </tr>`).join('');

  $('agent-list').innerHTML = data.agents.map(agent => `<details class="fold fold-inner">
    <summary>${escape(agent.name)}
      <span class="tag tag-quiet">${agent.status === 'ignored' ? '已忽略' : agent.status === 'discovered' ? '已发现，尚未接入' : '已登记'}</span></summary>
    <p>${escape(agent.visibility_note || '')}</p>
    ${(agent.skill_roots?.length ? agent.skill_roots : agent.evidence || []).map(path => `<p class="mono">${pathLabel(path)}</p>`).join('')}
  </details>`).join('');

  $('discovery-note').textContent = data.discovery_note;
  $('candidate-list').innerHTML = data.candidates.filter(c => !c.default_hidden).map(candidate => `<details class="fold fold-inner">
    <summary>${escape(CATEGORIES[candidate.category] || candidate.category)}
      <span class="tag tag-quiet">${candidate.entry_count} 个目录入口</span></summary>
    <p class="mono">${pathLabel(candidate.path)}</p>
    <p>${candidate.skills.map(s => escape(s.name)).join('、')}</p>
  </details>`).join('')
  + (data.errors.length ? `<details class="fold fold-inner"><summary>有 ${data.errors.length} 个位置没读完整</summary>
      <p class="item-note">系统限制或文件读取失败，已保留为「未知」，不会当作空目录。</p>
      ${data.errors.map(error => `<p class="mono">${pathLabel(error.path)}<br>${escape(error.message)}</p>`).join('')}
    </details>` : '');
}

$('include-readonly').addEventListener('change', () => {
  if ($('include-readonly').checked === false && $('root-filter').value) {
    const root = state.inventory.roots.find(r => r.path === $('root-filter').value);
    if (root && root.category !== 'user') $('root-filter').value = '';
  }
  renderInventoryRows();
});
debounceInput($('inventory-search'), renderInventoryRows);
$('root-filter').addEventListener('change', () => {
  const root = state.inventory?.roots.find(r => r.path === $('root-filter').value);
  if (root && root.category !== 'user') $('include-readonly').checked = true;
  renderInventoryRows();
});

/* 整理与还原：还没整理过时，技能页主区域直接显示首次整理（选 agent → 核对保留哪份 → 完成）；
   整理过以后技能页照常列技能，「还原到整理前」和「已有备份」留在设置 → 诊断与备份 → 整理与还原。 */
let migrationPlan = null;
let backupId = null;

/* 首次整理能选的 agent：只列有盘点档案的（后台接得了的）。
   只是「发现的新 agent」要等整理完，在设置 → agent 里按文件夹接入。 */
function migrationChoices() {
  const suggested = state.agentsView?.suggested;
  if (suggested?.length) {
    const known = suggested.filter(item => item.profile_available);
    return (known.length ? known : suggested).map(item => ({id: item.id, name: item.name}));
  }
  return (migrationPlan?.agent_catalog || []).map(item => ({id: item.id, name: item.name}));
}

/* 打开时后台还在找 Agent，名单会边找边长：取消过的勾选要留着，一个都没有时说清楚在等什么。 */
function renderMigrationChoices() {
  const choices = migrationChoices();
  const skipped = new Set([...document.querySelectorAll('[data-migration-agent]:not(:checked)')].map(input => input.dataset.migrationAgent));
  $('migration-agents').innerHTML = choices
    .map(item => `<label class="check"><input type="checkbox" data-migration-agent="${escape(item.id)}" ${skipped.has(item.id) ? '' : 'checked'}> ${escape(item.name)}</label>`).join('')
    || `<p class="item-note" role="status">${state.agentsView?.discovery?.running ? '正在找这台电脑上的 Agent…' : '这台电脑上还没找到 Agent。装好以后重新打开 Skill Pilot，就会列在这里。'}</p>`;
  $('migration-preview').hidden = !choices.length;
  const groups = state.agentsView?.must_select_together || [];
  $('migration-groups').textContent = groups.map(group => {
    const names = group.map(nameOf);
    return names.length > 1 ? `${names.join('、')} 的技能文件夹有关联，要一起整理。` : '';
  }).filter(Boolean).join(' ');
}

/* 共用一个目录的 agent：勾一个就一起勾上，取消时一起取消。 */
$('migration-agents').addEventListener('change', event => {
  const id = event.target.dataset.migrationAgent;
  if (!id) return;
  for (const group of state.agentsView?.must_select_together || []) {
    if (!group.includes(id)) continue;
    for (const other of group) {
      const input = document.querySelector(`[data-migration-agent="${other}"]`);
      if (input) input.checked = event.target.checked;
    }
  }
});

/* 出错时写在看得见的那一块：技能页的引导，或者设置里的整理与还原。 */
function migrationError(error) {
  const box = $(state.page === 'settings' ? 'migration-error-settings' : 'migration-error');
  box.innerHTML = escape(error.message) + feedbackButton(error.error_id);
  box.hidden = false;
}

function clearMigrationError() {
  for (const id of ['migration-error', 'migration-error-settings']) {
    $(id).hidden = true;
    $(id).textContent = '';
  }
}

function migrationStep(step) {
  for (const id of ['select', 'review', 'complete']) $('migration-' + id).hidden = id !== step;
  clearMigrationError();
}

/* 还没整理过：技能页主区域显示首次整理，技能列表先收起来。
   整理过：引导不再出现，设置里的整理与还原留一句说明和已有备份。 */
function awaitingFirstOrganization() {
  return Boolean(state.agentsView) && !(state.agentsView.managed || []).length;
}

function renderFirstRun() {
  const fresh = awaitingFirstOrganization();
  $('first-run').hidden = !fresh;
  $('skills-split').hidden = fresh;
  return fresh;
}

function renderMigrationStatus() {
  const migrated = !renderFirstRun();
  $('migration-done').hidden = !migrated;
  $('migration-pointer').hidden = migrated;
  if (migrated) {
    for (const id of ['select', 'review', 'complete']) $('migration-' + id).hidden = true;
    $('migration-restore').hidden = !backupId;
    $('migration-done-text').innerHTML = `${icon('check-circle')}<span>整理完成</span>${hint('可在设置的 Agent 页面接入新 Agent。')}`;
  } else {
    renderMigrationChoices();
    if ($('migration-review').hidden && $('migration-select').hidden) migrationStep('select');   // 名单更新不打断正在选、正在核对的
  }
  return migrated;
}

$('migration-preview').addEventListener('click', event => withBusy(event.currentTarget, '正在核对…', async () => {
  try {
    const agents = [...document.querySelectorAll('[data-migration-agent]:checked')].map(input => input.dataset.migrationAgent);
    if (!agents.length) throw new Error('请至少选择一个 Agent。');
    migrationPlan = await api('/api/migration/plan?agents=' + agents.join(','));
    renderMigrationReview(migrationPlan);
    migrationStep('review');
  } catch (error) {
    migrationError(error);
  }
}));

/* 引导开头已经写了「整理前会先备份，完成后能还原」，这一行只在只读模式下出现。 */
function renderMigrationMode(writeAllowed) {
  $('migration-mode').hidden = writeAllowed;
  $('migration-mode').textContent = writeAllowed ? '' : '只读模式下可以预览，不能整理。';
}

function renderMigrationReview(plan) {
  renderMigrationMode(plan.write_allowed);
  $('migration-summary').textContent = `共 ${plan.skills.length} 个技能，${plan.conflicts.length} 组内容需要核对。相同内容会直接合并，原来的技能入口会保留。`;
  $('migration-counts').innerHTML = (plan.agents || []).map(id => {
    const before = plan.before[id];
    const after = plan.after[id];
    if (!before || !after) return '';
    return `<details class="fold fold-inner"><summary>${escape(nameOf(id))}：可调用 ${before.available.length} → ${after.available.length} 个；自动可用 ${before.automatic.length} → ${after.automatic.length} 个</summary>
      <p class="item-note">整理前：${escape(before.available.join('、'))}</p>
      <p class="item-note">整理后：${escape(after.available.join('、'))}</p></details>`;
  }).join('') || '<p class="item-note">没有需要核对的 Agent。</p>';
  $('migration-versions').innerHTML = plan.conflicts.map(skill => `<details class="fold fold-inner" open>
    <summary>${escape(skill.name)}<span class="tag tag-quiet">${escape(skill.reason)}</span></summary>
    ${skill.options.map((option, index) => `<p><label class="check">
      <input type="radio" name="choice-${escape(skill.name)}" data-choice="${escape(skill.name)}" value="${escape(option.id)}" ${option.id === skill.default ? 'checked' : ''}>
      第 ${index + 1} 份${option.version ? ' · 版本 ' + escape(option.version) : ''}${option.id === skill.default ? ' · 默认选择' : ''}</label></p>
      <p class="mono">${option.paths.map(pathLabel).join('<br>')}</p>`).join('')}
    <details class="fold fold-inner"><summary data-compare="${escape(skill.name)}">查看完整差异</summary><pre></pre></details>
  </details>`).join('') || '<p class="item-note">没有同名不同内容的技能。</p>';
  $('migration-names').innerHTML = plan.skills.filter(s => s.name_mismatch)
    .map(s => `<p>${escape(s.name)}：${s.entries.map(escape).join('、')}</p>`).join('') || '<p class="item-note">所有名称都一致。</p>';
  $('migration-skipped').innerHTML = plan.skipped
    .map(s => `<p class="mono">${pathLabel(s.path)} · ${escape(s.reason)}</p>`).join('') || '<p class="item-note">没有跳过的目录。</p>';
  $('migration-apply').disabled = !plan.write_allowed;
}

$('migration-versions').addEventListener('click', async event => {
  const name = event.target.dataset.compare;
  if (!name) return;
  const pre = event.target.parentElement.querySelector('pre');
  if (pre.textContent) return;
  try {
    const query = new URLSearchParams({agents: migrationPlan.agents.join(','), plan_id: migrationPlan.plan_id, name});
    pre.textContent = (await api('/api/migration/compare?' + query)).comparison;
  } catch (error) {
    migrationError(error);
  }
});

$('migration-back').addEventListener('click', () => migrationStep('select'));

/* 整理完：引导里的结果写一句，再刷新各区块，最后把引导收起来（技能页照常显示）。 */
/* 整理完、或者还原到整理前：先刷新 agent 状态，按「有没有在管理的 agent」决定要不要读技能表。
   还原以后还没有技能表，这里不能去读（否则会报「请先完成首次整理」），技能页要回到首次整理。 */
async function finishMigration(title, result) {
  $('migration-result').textContent = title;
  $('migration-result-detail').textContent = result.message;
  migrationStep('complete');
  refreshInventory({changed: true});
  await refreshAgents().catch(() => {});
  if (renderMigrationStatus()) {
    try {
      await refreshTable();
    } catch (error) {
      toast({error_id: error.error_id, text: '技能清单读取失败：' + error.message + ' 关掉页面，重新打开 Skill Pilot 再试。', tone: 'error', sticky: true});
    }
    await loadCleanup();
  } else {
    state.table = null;
  }
  await refreshLog();
  await refreshMigrationStatus();
  // 备份还原成功会解除后台队列的停止状态，页头任务入口也要跟着恢复。
  readJobs({force: true});
  return result;
}

$('migration-apply').addEventListener('click', async event => {
  const button = event.currentTarget;
  if (!migrationPlan?.write_allowed) return;
  await runWrite({
    button,
    busyText: '正在整理…',
    onError: migrationError,
    work: async () => {
      const choices = Object.fromEntries([...document.querySelectorAll('[data-choice]:checked')].map(input => [input.dataset.choice, input.value]));
      const result = await api('/api/migration/apply', {confirmed: true, agents: migrationPlan.agents, plan_id: migrationPlan.plan_id, choices});
      backupId = result.backup_id;
      return finishMigration('整理好了', result);
    },
    // 完成提示里带“撤销”：撤销就是回到整理前，用的还是同一份备份。
    success: result => ({text: '整理好了', undo: button => restoreBackup(result.backup_id, button)}),
  });
});

/* 还原是整库退回：整理之后新装、改过的技能会一起退掉，所以不管从哪儿点，都先说清楚再问。
   返回是否真的还原了，没还原成时提示里的「撤销」要留着。 */
async function restoreBackup(id, button = null) {
  const ok = await confirmDialog({
    title: '还原到整理前？',
    lines: ['将各 Agent 的技能恢复至整理前的状态，整理之后装过、改过的技能会一起退掉。'],
    note: '还原本身也会记在操作记录里。', okText: '还原', danger: true,
  });
  if (!ok) return false;
  return Boolean(await runWrite({
    button,
    busyText: '正在还原…',
    onError: migrationError,
    work: async () => finishMigration('已还原到整理前', await api('/api/restore', {confirmed: true, backup_id: id})),
    success: () => ({text: '已经还原到整理前的样子'}),
  }));
}

$('migration-restore').addEventListener('click', event => restoreBackup(backupId, event.currentTarget));

$('migration-backups').addEventListener('toggle', async event => {
  if (!event.currentTarget.open) return;
  const list = $('migration-backup-list');
  if (!list.children.length) list.innerHTML = '<p class="item-note" role="status">正在读取…</p>';
  try {
    const saved = await api('/api/backups');
    list.innerHTML = saved.map(backup => `<div class="item-row">
      <span class="mono">${escape(backup.backup_id)}</span>
      <span class="item-end"><button class="btn btn-small" data-restore-backup="${escape(backup.backup_id)}" ${state.writeAllowed ? '' : 'disabled'}>还原这份备份</button></span>
    </div>`).join('') || '<p class="item-note">暂无整理备份。</p>';
  } catch (error) {
    list.innerHTML = '';
    migrationError(error);
  }
});

$('migration-backup-list').addEventListener('click', event => {
  const button = event.target.closest('[data-restore-backup]');
  if (button) restoreBackup(button.dataset.restoreBackup, button);
});

/* 整理与还原的按钮状态看 /api/status。
   还没整理过时不会读技能表，右上角「只读预览」也要跟着只读状态走。已经有技能表时，标记仍由技能表决定。 */
async function refreshMigrationStatus() {
  try {
    const status = await api('/api/status');
    state.writeAllowed = !status.read_only;
    renderTeamSettings();
    if (!state.table) $('mode-badge').hidden = state.writeAllowed;
    renderMigrationMode(state.writeAllowed);
    $('migration-apply').disabled = !state.writeAllowed;
  } catch (error) {
    migrationError(error);
  }
}

/* ==================== 首页：技能总数、各 agent、技能都用在哪、要处理的事 ==================== */

/* 首页只用看板已经读到的数据，不新增接口。所有规则都在这一节里，
   下面「需要你看一眼」的 homeTodos() 只读输入、不改页面，方便用 node 单独测试。 */

let homeIntroPlayed = false;    // 这次打开看板后，开场是否已经播过
let homeIntroPending = false;
let homeIntroTimeline = null;
let homeMotionMedia = null;
let homeMotionOn = false;
let homeDots = [];
let homeAgents = [];
let homeAgentCards = [];
let homeFocusedAgent = null;

const homeDur = value => homeMotionOn ? value : 0;
const homeNumber = value => Number(value || 0).toLocaleString('zh-CN');
const homeWhoText = () => state.agents.length ? `个技能，分给 ${homeNumber(state.agents.length)} 个 Agent` : '个技能，还没有接入 Agent';

function homeSkillCount() {
  return (state.table?.skills || []).length;
}

function homeInUseCount() {
  return (state.table?.skills || []).filter(skill =>
    (state.saved[skill.name] || []).length > 0 || (state.projectSaved?.[skill.name] || []).length > 0
  ).length;
}

function homeAgentInfo() {
  return state.agents.map(agent => {
    const load = agentLoad(agent.id);
    const catalog = state.catalog.get(agent.id);
    return {
      id: agent.id,
      name: agent.name,
      activation: catalog?.activation_text || agent.activation_text || agent.activation || '',
      count: load.countNow,
      tokens: load.now,
      color: agentColor(agent.id),
      shared: (catalog?.shared_with || []).map(nameOf).filter(Boolean),
    };
  });
}

/* 分组顺序跟技能表一致，没分组的放最后；同名只出现一次。 */
function homeGroupNames() {
  const names = [];
  const seen = new Set();
  for (const group of state.table?.groups || []) {
    if (!group.name || seen.has(group.name)) continue;
    seen.add(group.name);
    names.push(group.name);
  }
  if ((state.table?.skills || []).some(skill => groupOf(skill.name) === '未分组') && !seen.has('未分组')) names.push('未分组');
  return names;
}

/* 「需要你看一眼」的纯函数：输入是只读快照，返回按顺序排好的条目。
   条目里的 action 是直接动作（目前只有现在检查），target 是跳转位置。 */
function homeTodos(input) {
  const data = input || {};
  const program = data.program || {};
  const updates = data.updates || {};
  const items = [];

  const programDue = Boolean(program.write_allowed) && (
    program.phase === 'ready'
    || (program.running && program.phase === 'apply')
    || Boolean(program.available)
    || (program.phase === 'error' && (program.failedAction === 'apply' || program.failed_action === 'apply')));
  if (programDue) {
    const ready = program.phase === 'ready';
    const applying = Boolean(program.running && program.phase === 'apply');
    const failed = program.phase === 'error' && (program.failedAction === 'apply' || program.failed_action === 'apply');
    const currentVersion = String(program.current_version || '').trim();
    const latestVersion = String(program.latest_version || '').trim();
    const pendingVersion = String(program.pending_version || program.latest_version || '').trim();
    items.push({
      key: 'program',
      icon: 'update-up',
      tone: ready || failed ? 'warm' : 'calm',
      title: ready ? '新版本已安装，刷新后生效' : applying ? 'Skill Pilot 正在后台升级' : failed ? '程序升级未完成' : 'Skill Pilot 发现新版本',
      text: ready
        ? (pendingVersion
          ? `已安装新版 ${pendingVersion}${currentVersion ? `（当前运行 ${currentVersion}）` : ''}，刷新页面即可启用，数据与设置完整保留。`
          : 'Skill Pilot 已更新完毕，刷新页面即可启用新版，数据与设置完整保留。')
        : applying
          ? (latestVersion ? `正在升级至 ${latestVersion}，等待当前任务完成后将自动继续。` : '等待当前任务完成后将自动继续。')
          : failed
            ? (latestVersion
              ? `本次尝试升级至 ${latestVersion}${currentVersion ? `（当前 ${currentVersion}）` : ''} 未完成，可前往版本设置查看原因并重试。`
              : '升级遇到问题，可前往版本设置查看原因并重试。')
          : latestVersion
            ? `发现新版 ${latestVersion}${currentVersion ? `（当前 ${currentVersion}）` : ''}，可在版本设置下载更新包并安装。`
            : '发现新版 Skill Pilot，可在版本设置下载更新包并安装。',
      label: ready ? '前往刷新' : '查看版本',
      target: 'settings/version',
    });
  }

  const fresh = Number(data.new_skills || 0);
  if (fresh > 0) {
    items.push({
      key: 'new-skills',
      icon: 'inbox',
      tone: 'warm',
      title: `发现 ${homeNumber(fresh)} 个还没统一管理的新技能`,
      text: '统一管理后，可以启用到其他 Agent，也能检查更新。',
      label: '前往处理',
      target: 'skills',
    });
  }

  const review = updates.review;
  const checking = Boolean(updates.starting || review?.running);
  if (checking) {
    items.push({
      key: 'updates-checking',
      icon: 'updates',
      tone: 'calm',
      title: '正在检查技能更新',
      text: review?.total
        ? `正在比对各技能的最新版本（已完成 ${homeNumber(review.done)} / ${homeNumber(review.total)} 项）。`
        : '正在比对已启用技能的最新版本。',
      label: '',
    });
  } else if (!review) {
    items.push({
      key: 'updates-unchecked',
      icon: 'updates',
      tone: 'warm',
      title: '尚未检查技能更新',
      text: '检查已启用且有远程来源的技能是否有可用更新。',
      label: '立即检查',
      action: 'check-updates',
      disabled: Boolean(updates.locked),
    });
  } else if (Number(updates.count || 0) > 0) {
    items.push({
      key: 'updates-found',
      icon: 'update-up',
      tone: 'warm',
      title: `${homeNumber(updates.count)} 个技能有可用更新`,
      text: '检测到新版本，可查看变动详情或一键更新。',
      label: '查看更新',
      target: 'skills/updates',
    });
  }

  const suggested = data.suggested || [];
  if (suggested.length) {
    items.push({
      key: 'suggested',
      icon: 'plus',
      tone: 'calm',
      title: `检测到 ${homeNumber(suggested.length)} 个新 Agent`,
      text: `${suggested.join('、')} 已安装，可接入 Skill Pilot 统一管理。`,
      label: '前往接入',
      target: 'settings/agents',
    });
  }

  if (!data.llm_configured) {
    const pending = Number(data.labels_pending || 0);
    items.push({
      key: 'ai',
      icon: 'sparkle',
      tone: 'calm',
      title: '未配置 AI 整理服务',
      text: pending > 0
        ? `尚有 ${homeNumber(pending)} 个技能缺少中文名称或说明。可以对你常用的 AI 说「用 Skill Pilot 帮我整理待处理的技能」，或配置 AI 服务自动整理。`
        : '配置 AI 服务后，将自动为新技能生成中文名称、说明与用途分组。',
      label: '前往配置',
      target: 'settings/ai',
    });
  }

  // 连上团队后不再占一条：团队页在导航里本来就看得到，不算要处理的事。
  if (data.team && !data.team.member) {
    items.push({
      key: 'team',
      icon: 'team',
      tone: 'calm',
      title: '未连接团队分享站',
      text: '连接团队分享站后，可浏览同事推荐的技能并一键安装。',
      label: '前往连接',
      target: 'settings/team',
    });
  }
  return items;
}

function homeTodosInput() {
  const ignored = new Set((state.agentsView?.ignored || []).map(item => (item && typeof item === 'object') ? item.id : item));
  const suggested = (state.agentsView?.suggested || [])
    .filter(item => !ignored.has(item.id))
    .map(item => item.name);
  const updatesCount = (state.table?.skills || []).filter(skill => updateRow(skill.name)).length;
  return {
    program: {...programUpdate, failedAction: programFailedAction},
    updates: {review: updateState.review, count: updatesCount, starting: updateState.starting, locked: Boolean(writeBusy)},
    new_skills: new Set((state.table?.new_skills || []).map(skill => skill.name)).size,
    suggested,
    llm_configured: Boolean(state.table?.llm_configured),
    labels_pending: Number(state.table?.labels_pending || 0),
    team: state.team,
  };
}

function renderHomeGuide() {
  const fresh = awaitingFirstOrganization();
  $('home-guide-title').textContent = fresh ? '首次启动：整理本地技能库' : '技能清单尚未读取';
  $('home-guide-text').textContent = fresh
    ? '将本机已有的分散技能统一归集，一站式管理分配与更新。整理前将自动创建完整备份，随时可一键还原。'
    : '暂时无法读取技能清单。请前往技能页重试，或重新打开 Skill Pilot。';
  $('home-organize').textContent = fresh ? '开始整理技能库 →' : '前往技能管理 →';
}

function homeSetNumbersNow() {
  if (!state.table) return;
  $('home-total').textContent = homeNumber(homeSkillCount());
}

function homeSetNumbersZero() {
  $('home-total').textContent = '0';
}

function homeCountTo(element, to, duration = 0.6, ease = 'expo.out') {
  if (!element) return;
  if (!window.gsap || !homeMotionOn) { element.textContent = homeNumber(to); return; }
  element._homeCount = element._homeCount || {value: 0};
  const proxy = element._homeCount;
  window.gsap.to(proxy, {
    value: Number(to || 0), duration: homeDur(duration), ease, snap: {value: 1}, overwrite: true,
    onUpdate: () => { element.textContent = homeNumber(proxy.value); },
  });
}

function renderHomeHero() {
  homeSetNumbersNow();
  $('home-who').textContent = homeWhoText();
  const idle = homeSkillCount() - homeInUseCount();
  $('home-idle').textContent = idle ? `${homeNumber(idle)} 个还没启用` : '';
}

function renderHomeMap() {
  const box = $('home-map');
  const skills = state.table?.skills || [];
  const inUse = homeInUseCount();
  box.innerHTML = homeGroupNames().map(group => {
    const list = skills
      .filter(skill => groupOf(skill.name) === group)
      .sort((a, b) => ((state.saved[b.name] || []).length + (state.projectSaved?.[b.name] || []).length)
        - ((state.saved[a.name] || []).length + (state.projectSaved?.[a.name] || []).length));
    if (!list.length) return '';
    const dots = list.map(skill => {
      const usingAgents = (state.saved[skill.name] || []).map(nameOf);
      const usingProjects = (state.projectSaved?.[skill.name] || []).map(id => `项目：${projectNameOf(id)}`);
      const totalUsing = usingAgents.length + usingProjects.length;
      const kind = totalUsing >= 2 ? 'on' : totalUsing === 1 ? 'n1' : 'idle';
      const label = titleOf(skill.name);
      const allUsing = [...usingAgents, ...usingProjects];
      const who = allUsing.length ? `已启用：${allUsing.join('、')}` : '还没在任何 Agent 或项目启用';
      return `<button type="button" class="home-dot ${kind}" tabindex="-1" data-home-skill="${escape(skill.name)}" data-kind="${kind}" aria-label="${escape(`${label}：${who}`)}"></button>`;
    }).join('');
    return `<div class="home-cluster">
      <button type="button" class="home-cluster-name" data-home-group="${escape(group)}"><span>${escape(group)}</span><em>${homeNumber(list.length)}</em></button>
      <div class="home-dots">${dots}</div>
    </div>`;
  }).join('');
  box.setAttribute('aria-label', `${homeNumber(skills.length)} 个技能按分组排列，${homeNumber(inUse)} 个已启用`);
  homeDots = [...box.querySelectorAll('.home-dot')];
  homeFocusedAgent = null;
}

function renderHomeAgents() {
  const box = $('home-agents');
  homeAgents = homeAgentInfo();
  if (!homeAgents.length) {
    box.innerHTML = '<p class="home-empty">尚未接入任何 Agent。</p>';
    homeAgentCards = [];
    return;
  }
  const max = Math.max(1, ...homeAgents.map(agent => agent.tokens));
  box.querySelector('.home-empty')?.remove();
  renderButtons(box, homeAgents.map(agent => {
    const width = Math.max(agent.tokens ? 2 : 0, agent.tokens / max * 100).toFixed(1);
    return `<button type="button" class="home-agent" data-home-agent="${escape(agent.id)}" style="--c:${agent.color}">
      <span class="home-agent-top"><span class="home-agent-name" title="${escape(agent.name)}"><span class="swatch" aria-hidden="true"></span><span class="home-agent-label">${escape(agent.name)}</span></span>${agent.activation ? `<span class="home-agent-act" title="${escape(agent.activation)}">${escape(agent.activation)}</span>` : ''}</span>
      <span class="home-agent-n">${homeNumber(agent.count)}<small>个技能</small></span>
      <span class="home-bar"><i style="--w:${width}%"></i></span>
      <span class="home-agent-tok"><span class="home-agent-per">每次对话</span>约 <b>${tokenText(agent.tokens)} Token</b></span>
      ${agent.shared.length ? `<span class="home-agent-share">和 ${escape(agent.shared.join('、'))} 共用</span>` : ''}
    </button>`;
  }).join(''), 'data-home-agent');
  homeAgentCards = [...box.querySelectorAll('.home-agent')];
  homeFocusedAgent = null;
}

const HOME_ARROW = '<span class="home-arrow" aria-hidden="true">→</span>';

function renderHomeTodos() {
  if (!homeVisible) return;
  const box = $('home-todos');
  const items = homeTodos(homeTodosInput());
  const markup = items.map(item => {
    const action = item.action
      ? `<button type="button" class="home-todo-go" data-home-action="${escape(item.action)}"${item.disabled ? ' disabled' : ''}>${escape(item.label)}${HOME_ARROW}</button>`
      : item.target
        ? `<button type="button" class="home-todo-go" data-home-target="${escape(item.target)}">${escape(item.label)}${HOME_ARROW}</button>`
        : '';
    return `<div class="home-todo${item.target ? ' is-link' : ''}" data-key="${escape(item.key)}">
      <span class="home-todo-ico ${escape(item.tone || '')}" aria-hidden="true">${icon(item.icon)}</span>
      <span class="home-todo-text"><b>${escape(item.title)}</b><span>${escape(item.text)}</span></span>
      ${action}
    </div>`;
  }).join('') || `<div class="home-done">${icon('check-circle')}<span>没有要处理的事</span></div>`;
  // 要处理的事排在下半页，总览里留一个数字入口；只是建议的（接入、配置）不算进去。
  const due = items.filter(item => item.tone === 'warm').length;
  const jump = $('home-todo-jump');
  jump.hidden = !due;
  if (due) jump.textContent = `${homeNumber(due)} 件事待处理`;
  if (box.dataset.shown === markup) return;
  rearrange(box, row => row.dataset.key || 'done', () => { box.innerHTML = markup; });
  box.dataset.shown = markup;
}

function homeLogTime(value) {
  const time = Date.parse(value);
  if (Number.isNaN(time)) return String(value || '');
  const date = new Date(time);
  return `${date.getMonth() + 1} 月 ${date.getDate()} 日 ${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`;
}

function renderHomeLog() {
  if (!homeVisible) return;
  const rows = (state.logs || []).slice(0, 1);
  $('home-log').innerHTML = rows.map(record => `<li>
    <time>${escape(homeLogTime(record.time))}</time>
    <span class="${record.undone ? 'is-undone' : ''}">${escape(namedMessage(record.message, record.skills))}${record.undone ? '（已撤销）' : ''}</span>
  </li>`).join('') || '<li class="home-log-empty">暂无操作记录</li>';
}

function renderHome({animate = 'none'} = {}) {
  if (!homeVisible) return;
  $('home-loading').hidden = true;
  const ready = Boolean(state.table);
  $('home-guide').hidden = ready;
  $('home-main').hidden = !ready;
  if (!ready) {
    renderHomeGuide();
    return;
  }
  if (homeIntroTimeline) { killHomeIntro(); homeSetNumbersNow(); }
  renderHomeHero();
  renderHomeMap();
  renderHomeAgents();
  renderHomeTodos();
  renderHomeLog();
  ensureHomeMotion();
  if (animate === 'intro' && !homeIntroPlayed) homeIntroPending = true;
  if (homeIntroPending) {
    homeIntroPending = false;
    if (homeMotionOn) playHomeIntro();
    else { homeIntroPlayed = true; homeSetNumbersNow(); }
  }
}

/* 这次打开后第一次显示首页：播一次不到 1 秒的开场，从上到下依次就位；一动手就直接到位。 */
function ensureHomeMotion() {
  if (homeMotionMedia || !window.gsap) return;
  const gsap = window.gsap;
  homeMotionMedia = gsap.matchMedia();
  homeMotionMedia.add('(prefers-reduced-motion: no-preference)', () => {
    homeMotionOn = true;
    return () => { homeMotionOn = false; };
  });
  homeMotionMedia.add('(prefers-reduced-motion: reduce)', () => {
    homeMotionOn = false;
    homeIntroPlayed = true;
    killHomeIntro();
    homeSetNumbersNow();
  });
}

function playHomeIntro() {
  if (!window.gsap || !homeMotionOn || !state.table) {
    homeIntroPlayed = true;
    homeSetNumbersNow();
    return;
  }
  homeIntroPlayed = true;
  homeSetNumbersZero();
  const gsap = window.gsap;
  const hero = $('home-hero');
  const total = (state.table.skills || []).length;
  const labels = [hero.querySelector('.home-big'), $('home-who'), $('home-actions')].filter(Boolean);
  const names = [...hero.querySelectorAll('.home-cluster-name')];
  const bars = homeAgentCards.map(card => card.querySelector('.home-bar i')).filter(Boolean);
  const input = new AbortController();
  const timeline = gsap.timeline({
    // power4.out 和样式里的 --ease 是同一条曲线；播完把写在元素上的样式清掉，后面的悬停、按下照常。
    defaults: {ease: 'power4.out', duration: 0.36, clearProps: 'transform,opacity'},
    onComplete: () => {
      input.abort();
      homeIntroTimeline = null;
    },
  });
  homeIntroTimeline = timeline;
  // 空数组会让 GSAP 在控制台报「target 找不到」，所以先滤掉空的目标。
  const addFrom = (targets, vars, position) => {
    const list = (Array.isArray(targets) ? targets : [targets]).filter(Boolean);
    if (list.length) timeline.from(list, vars, position);
  };
  const spread = (list, amount) => ({amount: Math.min(amount, list.length * 0.04)});
  addFrom(labels, {y: 8, opacity: 0, stagger: spread(labels, 0.1)}, 0.06);
  timeline.add(() => homeCountTo($('home-total'), total, 0.7), 0.08);
  globalThis.SPPixel?.intro(timeline);
  addFrom(hero.querySelector('.home-map-wrap'), {y: 12, opacity: 0}, 0.1);
  addFrom([hero.querySelector('.home-map-head'), ...names], {opacity: 0, stagger: spread(names, 0.12)}, 0.14);
  addFrom(homeDots, {opacity: 0, duration: 0.24, stagger: {amount: Math.min(0.26, homeDots.length * 0.01)}}, 0.18);
  addFrom(homeAgentCards,
    {y: 12, opacity: 0, stagger: spread(homeAgentCards, 0.12)}, 0.3);
  addFrom([...document.querySelectorAll('#page-home .home-lower > section')], {y: 12, opacity: 0, stagger: 0.04}, 0.38);
  addFrom(bars, {scaleX: 0, transformOrigin: 'left center', stagger: spread(bars, 0.12)}, 0.42);
  for (const name of ['pointerdown', 'keydown', 'wheel', 'touchmove']) {
    globalThis.addEventListener?.(name, () => { input.abort(); killHomeIntro(); homeSetNumbersNow(); },
      {capture: true, passive: true, signal: input.signal});
  }
}

function killHomeIntro() {
  const timeline = homeIntroTimeline;
  homeIntroTimeline = null;
  // 直接把还没播完的画面推到终点，别留下半透明或隐藏的元素；不触发中途的数字回调。
  if (timeline) { timeline.progress(1, true); timeline.kill(); }
}

/* ---------- 首页的指向效果：点到的放大，指着的 Agent 点亮它启用的技能 ---------- */

function homeShowTip(dot) {
  const name = dot.dataset.homeSkill || '';
  const skill = state.skillIndex.get(name);
  const using = [
    ...(state.saved[name] || []).map(nameOf),
    ...(state.projectSaved?.[name] || []).map(id => `项目：${projectNameOf(id)}`),
  ];
  const tip = $('home-tip');
  if (!tip) return;
  tip.innerHTML = `<b>${escape(skill?.title || name)}</b><span>${escape(using.length ? `已启用：${using.join('、')}` : '还没在任何 Agent 或项目启用')}</span>`;
  const box = dot.getBoundingClientRect();
  const width = Math.min(280, innerWidth - 16);
  tip.style.left = `${Math.max(8, Math.min(innerWidth - width - 8, box.left + box.width / 2 - width / 2))}px`;
  tip.style.top = `${Math.max(8, box.top - tip.offsetHeight - 10)}px`;
  tip.classList.add('show');
  tip.setAttribute('aria-hidden', 'false');
}

function homeHideTip() {
  const tip = $('home-tip');
  if (!tip) return;
  tip.classList.remove('show');
  tip.setAttribute('aria-hidden', 'true');
}

function homeFocusAgent(id) {
  if (id === homeFocusedAgent) return;
  homeFocusedAgent = id;
  const agent = id ? homeAgents.find(item => item.id === id) : null;
  const hero = $('home-hero');
  const using = agent && new Set((state.table?.skills || [])
    .filter(skill => (state.saved[skill.name] || []).includes(agent.id))
    .map(skill => skill.name));
  // 亮度和颜色的变化交给样式过渡：快速划过几张卡片时，每一步都从眼前的样子接着变。
  if (agent) {
    hero.style.setProperty('--hit', agent.color);
  }
  globalThis.SPPixel?.focus(id, agent ? agent.count / Math.max(1, homeSkillCount()) : 1);
  // 亮起来的方块一颗接一颗；用延迟而不是排队，快速划过时每次都直接奔最终的样子。
  let lit = 0;
  for (const dot of homeDots) {
    const hit = Boolean(using?.has(dot.dataset.homeSkill));
    dot.style.setProperty('--wait', hit ? `${Math.round(380 * lit++ / using.size)}ms` : '0ms');
    dot.classList.toggle('is-hit', hit);
    dot.classList.toggle('is-dim', Boolean(using) && !hit);
  }
  homeCountTo($('home-total'), agent ? agent.count : homeSkillCount(), motionMs('base') / 1000);
  $('home-who').innerHTML = agent
    ? agent.count ? `个技能，正在给 <b>${escape(agent.name)}</b> 用` : `个技能，<b>${escape(agent.name)}</b> 还没有分配`
    : escape(homeWhoText());
}

function homeOpenGroup(group) {
  state.chip = group;
  state.tag = '';
  const agent = currentAgent();
  const has = Boolean(agent) && (state.table?.skills || [])
    .some(skill => groupOf(skill.name) === group && assignedNow(skill.name, agent.id));
  state.tab = has ? 'on' : 'off';
  showPage('skills');
  renderSkillTable();
}

function homeOpenSkill(name) {
  if (!state.skillIndex.get(name)) return;
  state.chip = '';
  state.tag = '';
  homeHideTip();
  showPage('skills');
  openDetail(name);
}

function homeOpenAgent(id) {
  showPage('skills');
  pickAgent(id);
}

function homeGoto(target) {
  if (target === 'skills/updates') {
    state.chip = UPDATES_CHIP;
    state.tag = '';
    showPage('skills');
    renderSkillTable();
    return;
  }
  gotoPlace(target);
}

/* ---------- 首页的一次性事件：容器不换，里面重画也不用重新绑 ---------- */

$('brand-home').addEventListener('click', () => showPage('home'));
$('home-manage').addEventListener('click', () => showPage('skills'));
$('home-todo-jump').addEventListener('click', () => {
  $('home-todo-sec').scrollIntoView({behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'start'});
  $('home-todo-title').focus({preventScroll: true});
});
$('home-organize').addEventListener('click', () => showPage('skills'));
$('home-log-all').addEventListener('click', () => gotoPlace('settings/log'));

$('home-map').addEventListener('click', event => {
  const group = event.target.closest('[data-home-group]');
  if (group) { homeOpenGroup(group.dataset.homeGroup); return; }
  const dot = event.target.closest('[data-home-skill]');
  if (dot) homeOpenSkill(dot.dataset.homeSkill);
});

$('home-agents').addEventListener('click', event => {
  const card = event.target.closest('[data-home-agent]');
  if (card) homeOpenAgent(card.dataset.homeAgent);
});

$('home-todos').addEventListener('click', event => {
  const action = event.target.closest('[data-home-action]');
  if (action) {
    if (action.dataset.homeAction === 'check-updates') checkUpdates();
    return;
  }
  const target = event.target.closest('[data-home-target]');
  if (target) { homeGoto(target.dataset.homeTarget); return; }
  // 整行也能点：文字区域没有单独的按钮，点到行里就去它对应的那一页。
  const row = event.target.closest('.home-todo');
  const rowTarget = row?.querySelector('[data-home-target]');
  if (rowTarget) homeGoto(rowTarget.dataset.homeTarget);
});

$('home-map').addEventListener('pointerover', event => {
  const dot = event.target.closest('[data-home-skill]');
  if (dot) homeShowTip(dot);
});
$('home-map').addEventListener('pointerout', event => {
  const dot = event.target.closest('[data-home-skill]');
  if (dot && !dot.contains(event.relatedTarget)) homeHideTip();
});
$('home-agents').addEventListener('pointerover', event => {
  const card = event.target.closest('[data-home-agent]');
  if (card) homeFocusAgent(card.dataset.homeAgent);
});
$('home-agents').addEventListener('pointerleave', () => homeFocusAgent(null));
$('home-agents').addEventListener('focusin', event => {
  const card = event.target.closest('[data-home-agent]');
  if (card) homeFocusAgent(card.dataset.homeAgent);
});
$('home-agents').addEventListener('focusout', event => {
  if (!$('home-agents').contains(event.relatedTarget)) homeFocusAgent(null);
});

/* ==================== 启动 ==================== */

function renderFooter() {
  const inventoried = state.inventory?.generated_at;
  const generated = inventoried || state.tableReadAt;
  const label = inventoried ? '盘点于' : '名单读取于';
  $('footer-time').textContent = generated ? `${label} ${new Date(generated).toLocaleString('zh-CN')}` : '';
}

async function refreshProgram() {
  const response = await fetch('/api/runtime/refresh', {method: 'POST', headers});
  if (response.status === 404 || response.status === 405) {
    toast({text: '这次需要关闭全部 Skill Pilot 页面后重开一次，以后程序更新只需刷新。', tone: 'error', sticky: true});
    return true;
  }
  const change = await response.json();
  if (!response.ok) throw Object.assign(new Error(change.error), {error_id: change.error_id});
  if (!change.supported || !change.changed) return true;
  setTask('program', {text: change.busy ? '等当前操作完成后，自动应用新版…' : '正在应用新版…'});
  for (;;) {
    await new Promise(resolve => setTimeout(resolve, 400));
    let status;
    try { status = await api('/api/status'); } catch { continue; }
    if (status.reload_error) throw Object.assign(new Error(status.reload_error), {error_id: status.error_id});
    if (status.version !== change.version || !status.reloading) {
      location.reload();
      return false;
    }
  }
}

async function openStartupLink(teamReady) {
  const url = new URL(location.href);
  const target = url.searchParams.get('open');
  if (target === null) return;
  const token = url.searchParams.get('token');
  url.search = token === null ? '' : new URLSearchParams({token}).toString();
  history.replaceState(null, '', url);

  if (target === 'skills') {
    showPage('skills');
    return;
  }
  const skill = /^team\/skill\/([^/]+)$/.exec(target)?.[1];
  const deliverable = /^team\/deliverable\/(.+)\/discuss$/.exec(target)?.[1].trim();
  if (target !== 'team' && !skill && !deliverable) return;

  await teamReady;
  if (state.page !== 'home') return;
  if (!state.team?.configured || !state.team.member || state.team.error) {
    toast({text: '请先在设置里连接团队分享站。'});
    return;
  }
  await showPage('team', teamReady);
  if (state.page !== 'team') return;
  if (state.storeError) {
    toast({text: '团队目录没能打开，请稍后重试。'});
    return;
  }
  if (skill) {
    const cards = state.store?.cards || [];
    const card = cards.find(item => item.key === skill)
      || cards.find(item => item.name.toLowerCase() === skill.toLowerCase());
    if (card) openStoreDetail(card.key);
    else toast({text: '团队里没有找到链接指向的技能。'});
  }
  if (deliverable) {
    setStoreView('deliverables');
    const rows = state.store?.deliverables || [];
    const title = deliverable.toLowerCase();
    const matches = rows.filter(row => row.title.trim().toLowerCase().includes(title));
    const row = rows.find(item => item.key === deliverable)
      || rows.find(item => item.id === deliverable || item.key.split(':').pop() === deliverable)
      || rows.find(item => item.title.trim().toLowerCase() === title)
      || (matches.length === 1 ? matches[0] : null);
    if (!row) toast({text: '团队里没有找到链接指向的成品。'});
    else if (!state.store.discussions_supported) toast({text: '当前团队分享站还没有讨论区。'});
    else await openDeliverable(row.key, 'discuss');
  }
}

const MAJOR_RELEASE_NOTICE = {
  id: '2027-01-cocreate',
  title: '重磅更新：团队技能共创上线',
  highlights: [
    ['自制技能默认开放共创', '同事改好后可以一键提建议，省去私聊来回传文件。'],
    ['你的 Agent 讲清改动，帮你合并', '在对话或看板里就能看懂改了什么，多人同时改的内容也能合在一起，一键发布新版。'],
    ['每次发布都有记录和署名', '自动记录每一版改了什么，全组都能看到谁参与了共创。'],
  ],
  invite: '也欢迎你来一起做 Skill Pilot。到 GitHub 提 Issue 反馈建议，或提交 PR 分享你的改进。',
  github: 'https://github.com/Simonlau4/skill-pilot',
};

function showMajorReleaseNotice(teamReady) {
  if (awaitingFirstOrganization() || document.querySelector('dialog[open], #detail-panel:not([hidden])')) return;
  const notice = MAJOR_RELEASE_NOTICE;
  const readKey = 'skill-pilot:major-release-read';
  try {
    if (localStorage.getItem(readKey) === notice.id) return;
  } catch {
    // 无法记住已读时跳过，避免每次打开都打扰。
    return;
  }

  const dialog = $('major-release-dialog');
  $('major-release-title').textContent = notice.title;
  $('major-release-highlights').innerHTML = notice.highlights.map(([title, description]) =>
    `<li><strong>${escape(title)}</strong><p>${escape(description)}</p></li>`).join('');
  $('major-release-invite').textContent = notice.invite;
  $('major-release-github').href = notice.github;

  let pressedBackdrop = false;
  dialog.addEventListener('pointerdown', event => { pressedBackdrop = event.target === dialog; });
  dialog.addEventListener('click', event => {
    if (pressedBackdrop && event.target === dialog) dialog.close();
  });
  dialog.addEventListener('close', () => {
    try { localStorage.setItem(readKey, notice.id); } catch { /* 仍可正常关闭和切页。 */ }
    if (dialog.returnValue === 'team') showPage('team', teamReady);
  }, {once: true});
  dialog.showModal();
}

async function start() {
  heartbeat();
  setInterval(heartbeat, 10000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) heartbeat(); });
  addEventListener('pagehide', () => {
    fetch('/api/heartbeat?closing=1&page=' + pageId, {method: 'POST', headers, keepalive: true}).catch(() => {});
  });
  try {
    if (!await refreshProgram()) return;
  } catch (error) {
    setTask('program', {error_id: error.error_id, text: error.message || '新版没能应用，请刷新重试。', tone: 'error', retry: () => location.reload()});
    return;
  }
  renderAgentSummary();
  renderSkillTable();
  renderTasks();
  // 打开页面即并发读取独立状态：更新进度、日志、后台任务和团队连接互不阻塞。
  refreshProgramUpdate();
  const logPromise = refreshLog();
  refreshUpdates();
  // 打开或刷新看板时读一次后台任务；有等待或处理中的任务再每秒轮询。
  readJobs({force: true});
  // 连没连上分享站决定页头有没有「团队」；分享站慢也不挡页面。
  const teamReady = refreshTeam();
  // 先问 /api/agents：还没整理过时，技能页要显示首次整理，不去读还没有的技能表。
  await refreshAgents().catch(() => {});
  renderFooter();
  try {
    if (renderMigrationStatus()) await refreshTable();
  } catch (error) {
    toast({error_id: error.error_id, text: '技能清单读取失败：' + error.message + ' 关掉页面，重新打开 Skill Pilot 再试。', tone: 'error', sticky: true});
  }
  await logPromise;
  refreshMigrationStatus();
  // 打开看板和刷新页面都先到首页，不再看地址栏停在哪一页。
  showPage('home');
  await openStartupLink(teamReady).catch(() => toast({text: '链接没能打开，请稍后重试。'}));
  showMajorReleaseNotice(teamReady);
}

start();


/* 本机错误诊断：只在用户操作时生成环境摘要。 */
async function refreshErrors() {
  try {
    const rows = await api('/api/diagnostics/errors');
    $('diag-errors').innerHTML = rows.map(row => {
      const version = row.environment?.app_version ? ` · ${row.environment.app_version}` : '';
      return `<div class="list-item"><div><strong>${escape(row.user_message)}</strong><p class="muted">${escape(new Date(row.time).toLocaleString())} · ${escape(row.action)}${escape(version)}</p></div><button class="btn btn-small" data-diagnostic="${escape(row.error_id)}">查看诊断</button>${feedbackButton(row.error_id)}</div>`;
    }).join('') || '<p class="muted">暂无错误记录。</p>';
  } catch (error) { toast({error_id: error.error_id, text: error.message, tone: 'error'}); }
}
async function showDiagnostic(errorId = '') {
  try {
    const result = await api('/api/diagnostics/bundle', errorId ? {error_id: errorId} : {});
    $('diag-text').value = result.text;
    $('diag-report').hidden = false;
  } catch (error) { toast({error_id: error.error_id, text: error.message, tone: 'error'}); }
}
$('diag-refresh').addEventListener('click', refreshErrors);
$('diag-bundle').addEventListener('click', () => withBusy($('diag-bundle'), '正在生成…', () => showDiagnostic()));
$('diag-errors').addEventListener('click', event => {
  const button = event.target.closest('[data-diagnostic]');
  if (button) withBusy(button, '正在生成…', () => showDiagnostic(button.dataset.diagnostic));
});
$('diag-copy').addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText($('diag-text').value);
    showCopied($('diag-copy'));
  } catch {
    $('diag-text').focus(); $('diag-text').select();
    toast({text: '请复制已选中的诊断内容。'});
  }
});
$('diag-export').addEventListener('click', () => {
  downloadTextFile('skill-pilot-diagnostics.json', $('diag-text').value, 'application/json;charset=utf-8');
});
$('diag-errors-box').addEventListener('toggle', () => { if ($('diag-errors-box').open) refreshErrors(); });

function feedbackButton(errorId) {
  return errorId ? `<button class="btn btn-small" type="button" data-feedback="${escape(errorId)}">反馈问题</button>` : '';
}

function appendFeedback(element, errorId) {
  if (errorId) element.insertAdjacentHTML('beforeend', feedbackButton(errorId));
}

const FEEDBACK_MAX_SHOTS = 3;
const FEEDBACK_MAX_SHOT_BYTES = 2 * 1024 * 1024;
const FEEDBACK_MAX_SHOTS_TOTAL = 5 * 1024 * 1024;

function formatFeedbackBytes(size) {
  const bytes = Math.max(0, Number(size) || 0);
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return bytes % 1024 === 0 ? `${bytes / 1024} KB` : `${(bytes / 1024).toFixed(1)} KB`;
  return bytes % (1024 * 1024) === 0 ? `${bytes / (1024 * 1024)} MB` : `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function detectFeedbackImage(bytes) {
  if (!(bytes instanceof Uint8Array)) return null;
  if (bytes.length >= 24 &&
      bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4E && bytes[3] === 0x47 &&
      bytes[4] === 0x0D && bytes[5] === 0x0A && bytes[6] === 0x1A && bytes[7] === 0x0A &&
      bytes[12] === 0x49 && bytes[13] === 0x48 && bytes[14] === 0x44 && bytes[15] === 0x52) {
    return {content_type: 'image/png', label: 'PNG'};
  }
  if (bytes.length >= 16 && bytes[0] === 0xFF && bytes[1] === 0xD8 && bytes[2] === 0xFF) {
    return {content_type: 'image/jpeg', label: 'JPEG'};
  }
  if (bytes.length >= 16 &&
      bytes[0] === 0x52 && bytes[1] === 0x49 && bytes[2] === 0x46 && bytes[3] === 0x46 &&
      bytes[8] === 0x57 && bytes[9] === 0x45 && bytes[10] === 0x42 && bytes[11] === 0x50 &&
      bytes[12] === 0x56 && bytes[13] === 0x50 && bytes[14] === 0x38 &&
      (bytes[15] === 0x20 || bytes[15] === 0x4C || bytes[15] === 0x58)) {
    return {content_type: 'image/webp', label: 'WebP'};
  }
  return null;
}

function bytesToBase64(bytes) {
  let binary = '';
  const step = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += step) {
    binary += String.fromCharCode.apply(null, bytes.subarray(offset, offset + step));
  }
  return btoa(binary);
}

function validateFeedbackFileBytes(bytes, currentCount, currentTotal, declaredType) {
  if (currentCount >= FEEDBACK_MAX_SHOTS) {
    return {ok: false, error: `最多只能附带 ${FEEDBACK_MAX_SHOTS} 张截图，请先移除已有截图。`};
  }
  if (!bytes || !bytes.length) {
    return {ok: false, error: '截图文件为空，请重新选择有效图片。'};
  }
  if (bytes.length > FEEDBACK_MAX_SHOT_BYTES) {
    return {ok: false, error: `单张截图不能超过 ${formatFeedbackBytes(FEEDBACK_MAX_SHOT_BYTES)}，请压缩或裁剪后再添加。`};
  }
  const detected = detectFeedbackImage(bytes);
  if (!detected) {
    return {ok: false, error: '仅支持 PNG、JPEG、WebP 格式的图片截图，已拦截不支持的文件。'};
  }
  const normalizedType = declaredType === 'image/jpg' ? 'image/jpeg' : (declaredType || '');
  if (normalizedType && normalizedType !== detected.content_type) {
    return {ok: false, error: '截图格式与文件内容不一致，仅支持 PNG、JPEG、WebP 图片。'};
  }
  if (currentTotal + bytes.length > FEEDBACK_MAX_SHOTS_TOTAL) {
    return {ok: false, error: `截图总大小不能超过 ${formatFeedbackBytes(FEEDBACK_MAX_SHOTS_TOTAL)}，请减少截图数量或缩小图片。`};
  }
  return {ok: true, content_type: detected.content_type, label: detected.label, size: bytes.length};
}

const FEEDBACK_MAX_IMAGE_DIM = 8192;
const FEEDBACK_MAX_IMAGE_PIXELS = 16000000;
const FEEDBACK_TYPE_LABELS = {'image/png': 'PNG', 'image/jpeg': 'JPEG', 'image/webp': 'WebP'};

function base64ByteLength(b64) {
  const padding = b64.endsWith('==') ? 2 : (b64.endsWith('=') ? 1 : 0);
  return Math.max(0, Math.floor((b64.length * 3) / 4) - padding);
}

function decodeFeedbackImage(previewUrl, contentType) {
  return new Promise(resolve => {
    if (typeof Image !== 'function') {
      resolve({ok: false});
      return;
    }
    const img = new Image();
    img.onload = () => {
      const width = img.naturalWidth || 0;
      const height = img.naturalHeight || 0;
      if (!(width > 0 && height > 0 && width <= FEEDBACK_MAX_IMAGE_DIM &&
            height <= FEEDBACK_MAX_IMAGE_DIM && width * height <= FEEDBACK_MAX_IMAGE_PIXELS)) {
        resolve({ok: false, reason: '图片分辨率超出支持范围，请裁剪或缩小后再试。'});
        return;
      }
      if (typeof document === 'undefined' || typeof document.createElement !== 'function') {
        resolve({ok: true, width, height});
        return;
      }
      try {
        const canvas = document.createElement('canvas');
        canvas.width = width;
        canvas.height = height;
        const ctx = canvas.getContext('2d');
        if (!ctx) {
          resolve({ok: false});
          return;
        }
        // Drawing onto canvas applies EXIF orientation, strips hidden metadata, and converts WebP to PNG/JPEG.
        ctx.drawImage(img, 0, 0, width, height);
        const candidates = contentType === 'image/png'
          ? [['image/png', undefined]]
          : contentType === 'image/jpeg'
            ? [['image/jpeg', 0.92], ['image/jpeg', 0.85]]
            : [['image/png', undefined], ['image/jpeg', 0.92], ['image/jpeg', 0.85]];
        let chosen = null;
        for (const [targetType, quality] of candidates) {
          const encodedUrl = quality === undefined
            ? canvas.toDataURL(targetType)
            : canvas.toDataURL(targetType, quality);
          const match = /^data:(image\/(?:png|jpeg));base64,([A-Za-z0-9+/=]+)$/.exec(encodedUrl);
          if (!match) continue;
          const outType = match[1];
          const outBase64 = match[2];
          const outSize = base64ByteLength(outBase64);
          chosen = {
            ok: true, width, height, content_type: outType,
            label: FEEDBACK_TYPE_LABELS[outType] || 'PNG',
            size: outSize, data: outBase64, previewUrl: encodedUrl,
          };
          if (outSize <= FEEDBACK_MAX_SHOT_BYTES) break;
        }
        if (!chosen) {
          resolve({ok: false});
        } else if (chosen.size > FEEDBACK_MAX_SHOT_BYTES) {
          resolve({ok: false, reason: `单张截图不能超过 ${formatFeedbackBytes(FEEDBACK_MAX_SHOT_BYTES)}，请压缩或裁剪后再添加。`});
        } else {
          resolve(chosen);
        }
      } catch {
        resolve({ok: false});
      }
    };
    img.onerror = () => resolve({ok: false});
    img.src = previewUrl;
  });
}

function discardFeedbackTicket(ticket) {
  if (!ticket) return;
  api('/api/diagnostics/preview-discard', {ticket}).catch(() => {});
}

let feedbackSequence = 0;
let feedbackDialogEpoch = 0;
let feedbackErrorId = '';
let feedbackTicket = '';
let feedbackSending = false;
let feedbackReadingFiles = 0;
let feedbackAttachments = [];
let feedbackAttachmentSeq = 0;
let feedbackCanAttach = false;
let feedbackAttachReason = '';
let feedbackSubmitted = false;
let feedbackViewerTrigger = null;
let feedbackViewerShotId = 0;
let feedbackViewerActualSize = false;
let feedbackPendingFocus = null;
let feedbackLastPayloadText = '';

function focusFeedbackFallback() {
  const dialog = $('feedback-dialog');
  if (dialog && !dialog.open) return;
  const pick = $('feedback-shot-pick');
  const controls = $('feedback-shots-controls');
  if (pick && controls && !controls.hidden && !pick.disabled) {
    pick.focus();
    return;
  }
  const note = $('feedback-note');
  if (note && !note.disabled) {
    note.focus();
    return;
  }
  const closeBtn = $('feedback-close');
  if (closeBtn && !closeBtn.disabled) closeBtn.focus();
}

function setFeedbackShotError(message) {
  const node = $('feedback-shots-error');
  node.textContent = message || '';
  node.hidden = !message;
}

function announceFeedbackShots(message) {
  const status = $('feedback-shots-status');
  if (!status) return;
  status.textContent = '';
  if (message) status.textContent = message;
}

function setFeedbackViewerActualSize(actual) {
  feedbackViewerActualSize = Boolean(actual);
  const stage = $('feedback-shot-viewer-stage');
  if (stage && stage.classList) stage.classList.toggle('is-actual-size', feedbackViewerActualSize);
  const zoom = $('feedback-shot-viewer-zoom');
  if (zoom) zoom.textContent = feedbackViewerActualSize ? '适应窗口' : '查看实际大小';
}

function renderFeedbackShots() {
  const list = $('feedback-shots-list');
  const pickBtn = $('feedback-shot-pick');
  const controls = $('feedback-shots-controls');
  const focusOnPick = typeof document !== 'undefined' && document.activeElement === pickBtn;
  let restoreFocus = feedbackPendingFocus;
  if (!restoreFocus && typeof document !== 'undefined' && document.activeElement &&
      typeof list.contains === 'function' && list.contains(document.activeElement)) {
    const active = document.activeElement;
    if (active.dataset && active.dataset.removeShot) restoreFocus = {kind: 'remove', id: Number(active.dataset.removeShot)};
    else if (active.dataset && active.dataset.viewShot) restoreFocus = {kind: 'view', id: Number(active.dataset.viewShot)};
  }
  const total = feedbackAttachments.reduce((sum, item) => sum + item.size, 0);
  $('feedback-shots-count').textContent = feedbackAttachments.length
    ? `已选 ${feedbackAttachments.length} / ${FEEDBACK_MAX_SHOTS} 张（${formatFeedbackBytes(total)} / ${formatFeedbackBytes(FEEDBACK_MAX_SHOTS_TOTAL)}）`
    : `最多 ${FEEDBACK_MAX_SHOTS} 张，单张不超过 ${formatFeedbackBytes(FEEDBACK_MAX_SHOT_BYTES)}`;
  const notice = $('feedback-shots-notice');
  notice.textContent = !feedbackCanAttach ? feedbackAttachReason : '';
  notice.hidden = feedbackCanAttach || !feedbackAttachReason;
  controls.hidden = !feedbackCanAttach;
  pickBtn.disabled = feedbackSending || feedbackSubmitted || feedbackReadingFiles > 0 || !feedbackCanAttach || feedbackAttachments.length >= FEEDBACK_MAX_SHOTS;
  if (!feedbackAttachments.length) {
    list.innerHTML = '';
    list.hidden = true;
    if ((restoreFocus && restoreFocus.kind === 'pick') ||
        (focusOnPick && (controls.hidden || (pickBtn.disabled && !feedbackSending && feedbackReadingFiles === 0)))) {
      feedbackPendingFocus = null;
      focusFeedbackFallback();
    }
    return;
  }
  list.hidden = false;
  list.innerHTML = feedbackAttachments.map((item, index) => `
    <li class="feedback-shot-item">
      <button class="feedback-shot-preview" type="button" data-view-shot="${item.id}" aria-label="查看截图 ${index + 1} 完整原图">
        <img class="feedback-shot-thumb" src="${item.previewUrl}" alt="截图 ${index + 1} 预览">
      </button>
      <div class="feedback-shot-meta">
        <span class="feedback-shot-caption">截图 ${index + 1} · ${escape(item.label)} · ${escape(formatFeedbackBytes(item.size))}</span>
        <button class="btn btn-small feedback-shot-remove" type="button" data-remove-shot="${item.id}" aria-label="移除截图 ${index + 1}"${feedbackSending || feedbackSubmitted || feedbackReadingFiles > 0 ? ' disabled' : ''}>移除</button>
      </div>
    </li>
  `).join('');
  if (restoreFocus) {
    feedbackPendingFocus = null;
    if (restoreFocus.kind === 'remove') {
      const target = typeof list.querySelector === 'function'
        ? list.querySelector(`[data-remove-shot="${restoreFocus.id}"]`)
        : null;
      if (target && !target.disabled) {
        target.focus();
      } else {
        const buttons = Array.from(list.querySelectorAll('.feedback-shot-remove')).filter(btn => !btn.disabled);
        if (buttons.length) buttons[Math.min(restoreFocus.index || 0, buttons.length - 1)].focus();
        else focusFeedbackFallback();
      }
    } else if (restoreFocus.kind === 'view' && typeof list.querySelector === 'function') {
      const target = list.querySelector(`[data-view-shot="${restoreFocus.id}"]`);
      if (target && !target.disabled) target.focus();
      else focusFeedbackFallback();
    } else if (restoreFocus.kind === 'pick') {
      focusFeedbackFallback();
    }
  } else if (focusOnPick && (controls.hidden || (pickBtn.disabled && !feedbackSending && feedbackReadingFiles === 0))) {
    focusFeedbackFallback();
  }
}

function openFeedbackShotViewer(shotId, trigger) {
  const index = feedbackAttachments.findIndex(item => item.id === shotId);
  if (index < 0) return;
  const item = feedbackAttachments[index];
  feedbackViewerTrigger = trigger || null;
  feedbackViewerShotId = shotId;
  const dims = item.width && item.height ? ` · ${item.width} × ${item.height}` : '';
  $('feedback-shot-viewer-title').textContent = `查看截图 ${index + 1} 原图`;
  $('feedback-shot-viewer-meta').textContent = `${item.label} · ${formatFeedbackBytes(item.size)}${dims}（已清除隐藏的拍摄和文件信息，发送前请确认画面不含密码、密钥或私人信息）`;
  const img = $('feedback-shot-viewer-img');
  img.src = item.previewUrl;
  img.alt = `截图 ${index + 1} 完整原图`;
  setFeedbackViewerActualSize(false);
  const viewer = $('feedback-shot-viewer');
  if (!viewer.open) viewer.showModal();
}

function removeFeedbackShot(shotId) {
  if (feedbackSending || feedbackSubmitted || feedbackReadingFiles > 0) return false;
  const removedIndex = feedbackAttachments.findIndex(item => item.id === shotId);
  if (removedIndex < 0) return false;
  feedbackAttachments.splice(removedIndex, 1);
  const oldTicket = feedbackTicket;
  feedbackTicket = '';
  discardFeedbackTicket(oldTicket);
  setFeedbackShotError('');
  if (feedbackAttachments.length) {
    const nextIdx = Math.min(removedIndex, feedbackAttachments.length - 1);
    feedbackPendingFocus = {kind: 'remove', id: feedbackAttachments[nextIdx].id, index: nextIdx};
    announceFeedbackShots(`已移除截图，剩余 ${feedbackAttachments.length} 张。`);
  } else {
    feedbackPendingFocus = {kind: 'pick'};
    announceFeedbackShots('已移除全部截图。');
  }
  renderFeedbackShots();
  updateFeedbackPreview();
  return true;
}

async function addFeedbackFiles(files) {
  const items = Array.from(files || []).filter(Boolean);
  if (!items.length || feedbackSending || feedbackSubmitted) return;
  if (!feedbackCanAttach) {
    setFeedbackShotError(feedbackAttachReason || '当前无法随反馈上传截图，请复制或导出纯文本诊断信息。');
    return;
  }
  const epoch = feedbackDialogEpoch;
  feedbackReadingFiles += 1;
  ++feedbackSequence;
  const staleTicket = feedbackTicket;
  feedbackTicket = '';
  discardFeedbackTicket(staleTicket);
  $('feedback-send').hidden = true;
  $('feedback-send').disabled = true;
  $('feedback-preview').hidden = true;
  if (!feedbackLastPayloadText) $('feedback-copy').disabled = $('feedback-export').disabled = true;
  $('feedback-message').textContent = '正在读取并核对截图…';
  renderFeedbackShots();
  const errors = [];
  let added = 0;
  const noteError = text => { if (text && !errors.includes(text)) errors.push(text); };
  try {
    for (const file of items) {
      if (epoch !== feedbackDialogEpoch || !$('feedback-dialog').open || feedbackSending || feedbackSubmitted) return;
      if (feedbackAttachments.length >= FEEDBACK_MAX_SHOTS) {
        noteError(`最多只能附带 ${FEEDBACK_MAX_SHOTS} 张截图，请先移除已有截图。`);
        continue;
      }
      if (typeof file.size === 'number' && file.size > FEEDBACK_MAX_SHOT_BYTES) {
        noteError(`单张截图不能超过 ${formatFeedbackBytes(FEEDBACK_MAX_SHOT_BYTES)}，请压缩或裁剪后再添加。`);
        continue;
      }
      let bytes;
      try {
        const buffer = typeof file.arrayBuffer === 'function'
          ? await file.arrayBuffer()
          : await new Promise((resolve, reject) => {
              const reader = new FileReader();
              reader.onload = () => resolve(reader.result);
              reader.onerror = () => reject(new Error('read failed'));
              reader.readAsArrayBuffer(file);
            });
        bytes = new Uint8Array(buffer);
      } catch {
        noteError('未能读取所选图片，请重新选择或粘贴截图。');
        continue;
      }
      if (epoch !== feedbackDialogEpoch || !$('feedback-dialog').open || feedbackSending || feedbackSubmitted) return;
      const currentTotal = feedbackAttachments.reduce((sum, item) => sum + item.size, 0);
      const checked = validateFeedbackFileBytes(bytes, feedbackAttachments.length, currentTotal, file.type || '');
      if (!checked.ok) {
        noteError(checked.error);
        continue;
      }
      const base64 = bytesToBase64(bytes);
      const rawPreviewUrl = `data:${checked.content_type};base64,${base64}`;
      const decoded = await decodeFeedbackImage(rawPreviewUrl, checked.content_type);
      if (epoch !== feedbackDialogEpoch || !$('feedback-dialog').open || feedbackSending || feedbackSubmitted) return;
      if (!decoded.ok) {
        noteError(decoded.reason || '图片内容已损坏，无法显示，请重新截图或选择有效图片。');
        continue;
      }
      const finalType = decoded.content_type || checked.content_type;
      const finalLabel = decoded.label || checked.label;
      const finalSize = typeof decoded.size === 'number' ? decoded.size : checked.size;
      const finalData = decoded.data || base64;
      const finalPreviewUrl = decoded.previewUrl || rawPreviewUrl;
      const liveTotal = feedbackAttachments.reduce((sum, item) => sum + item.size, 0);
      if (feedbackAttachments.length >= FEEDBACK_MAX_SHOTS) {
        noteError(`最多只能附带 ${FEEDBACK_MAX_SHOTS} 张截图，请先移除已有截图。`);
        continue;
      }
      if (liveTotal + finalSize > FEEDBACK_MAX_SHOTS_TOTAL) {
        noteError(`截图总大小不能超过 ${formatFeedbackBytes(FEEDBACK_MAX_SHOTS_TOTAL)}，请减少截图数量或缩小图片。`);
        continue;
      }
      feedbackAttachments.push({
        id: ++feedbackAttachmentSeq,
        content_type: finalType,
        label: finalLabel,
        size: finalSize,
        width: decoded.width,
        height: decoded.height,
        data: finalData,
        previewUrl: finalPreviewUrl,
      });
      added += 1;
    }
  } finally {
    // Only touch reading counter for the same dialog session so a closed dialog cannot affect a reopened one.
    if (epoch === feedbackDialogEpoch) {
      feedbackReadingFiles = Math.max(0, feedbackReadingFiles - 1);
      if ($('feedback-dialog').open) {
        setFeedbackShotError(errors.join(' '));
        renderFeedbackShots();
        if (added > 0) announceFeedbackShots(`已添加 ${added} 张截图，当前共 ${feedbackAttachments.length} 张。`);
        if (feedbackReadingFiles === 0 && !feedbackSending && !feedbackSubmitted) {
          updateFeedbackPreview({keepShotError: errors.length > 0});
        }
      }
    }
  }
}

document.addEventListener('click', event => {
  const button = event.target.closest('[data-feedback]');
  if (!button || feedbackSending) return;
  ++feedbackDialogEpoch;
  feedbackErrorId = button.dataset.feedback;
  feedbackAttachments = [];
  feedbackCanAttach = false;
  feedbackAttachReason = '';
  feedbackSubmitted = false;
  feedbackReadingFiles = 0;
  feedbackPendingFocus = null;
  feedbackViewerTrigger = null;
  feedbackViewerShotId = 0;
  feedbackLastPayloadText = '';
  $('feedback-note').value = '';
  $('feedback-text').value = '';
  $('feedback-summary').textContent = '';
  $('feedback-shot-input').value = '';
  setFeedbackShotError('');
  renderFeedbackShots();
  $('feedback-dialog').showModal();
  updateFeedbackPreview();
});
window.addEventListener('diagnostic-error', event => {
  if (event.detail?.error_id) toast({text: '页面出了点问题，请刷新重试。', tone: 'error', error_id: event.detail.error_id});
});

async function updateFeedbackPreview(options) {
  const keepShotError = Boolean(options && options.keepShotError);
  const sequence = ++feedbackSequence;
  const previousTicket = feedbackTicket;
  feedbackTicket = '';
  if (!keepShotError) setFeedbackShotError('');
  clearTimeout(feedbackNoteTimer);
  if (!options?.typed) $('feedback-send').hidden = true;
  $('feedback-send').disabled = true;
  $('feedback-preview').hidden = true;
  if (!feedbackLastPayloadText) {
    $('feedback-copy').disabled = $('feedback-export').disabled = true;
    $('feedback-text').value = '';
    $('feedback-summary').textContent = '';
  }
  if (!options?.typed) {
    $('feedback-identity').textContent = '正在核对署名与诊断信息…';
    $('feedback-message').textContent = '';
  }
  const note = $('feedback-note').value;
  const attachments = feedbackAttachments.map(({content_type, data}) => ({content_type, data}));
  try {
    const reqBody = {error_id: feedbackErrorId, note, attachments};
    if (previousTicket) reqBody.previous_ticket = previousTicket;
    const result = await api('/api/diagnostics/preview', reqBody);
    if (sequence !== feedbackSequence || !$('feedback-dialog').open) {
      discardFeedbackTicket(result.ticket);
      return;
    }
    feedbackTicket = result.ticket || '';
    feedbackCanAttach = Boolean(result.can_attach);
    feedbackAttachReason = result.attach_reason || '';
    feedbackSubmitted = Boolean(result.submitted);
    renderFeedbackShots();
    const payload = result.payload;
    const payloadText = JSON.stringify(payload, null, 2);
    feedbackLastPayloadText = payloadText;
    $('feedback-identity').textContent = result.member
      ? `将以 ${result.member.name} 的名义提交，方便维护者联系你。` : '暂时无法确认署名，可把诊断信息发给维护者。';
    const envSummary = [payload.os, payload.install_mode, 'Python ' + payload.python_version, payload.app_version];
    if (result.pending_app_version) envSummary.push('待刷新生效：' + result.pending_app_version);
    $('feedback-summary').innerHTML = `<p>${escape(payload.user_message || '主动反馈使用中的问题')}</p>
      <p class="muted">错误编号：${escape(payload.error_id)}<br>错误特征编号：${escape(payload.fingerprint)}</p>
      <p class="muted">${escape(envSummary.join(' · '))}</p>`;
    $('feedback-text').value = payloadText;
    $('feedback-message').textContent = result.reason || '核对内容后再发送。';
    $('feedback-send').hidden = !result.can_send;
    $('feedback-send').disabled = feedbackReadingFiles > 0;
    $('feedback-send').textContent = '发送到飞书表格';
    // Keep「更新预览」visible when temporarily offline or unable to send so users can re-check without losing their draft.
    $('feedback-preview').hidden = Boolean(result.can_send || result.submitted);
    $('feedback-copy').disabled = $('feedback-export').disabled = false;
  } catch (error) {
    if (sequence !== feedbackSequence) return;
    $('feedback-send').hidden = true;
    renderFeedbackShots();
    if (feedbackLastPayloadText) {
      $('feedback-text').value = feedbackLastPayloadText;
      $('feedback-copy').disabled = $('feedback-export').disabled = false;
      $('feedback-identity').textContent = '没能刷新诊断预览，下方仍保留上一次预览内容，可直接复制或导出。';
      $('feedback-message').innerHTML = escape(error.message) + ' 当前显示为上一次预览内容，仍可复制或导出，也可稍后重按「更新预览」。' + feedbackButton(error.error_id);
    } else {
      $('feedback-text').value = '';
      $('feedback-copy').disabled = $('feedback-export').disabled = true;
      $('feedback-identity').textContent = '没能生成诊断预览。';
      $('feedback-message').innerHTML = escape(error.message) + feedbackButton(error.error_id);
    }
    $('feedback-preview').hidden = false;
  }
}

$('feedback-shot-pick').addEventListener('click', () => {
  if (!feedbackSending && !feedbackSubmitted && feedbackReadingFiles === 0 && feedbackCanAttach) $('feedback-shot-input').click();
});
$('feedback-shot-input').addEventListener('change', () => {
  const input = $('feedback-shot-input');
  const files = Array.from(input.files || []);
  input.value = '';
  addFeedbackFiles(files);
});
$('feedback-shots-list').addEventListener('click', event => {
  const viewBtn = event.target.closest('[data-view-shot]');
  if (viewBtn) {
    openFeedbackShotViewer(Number(viewBtn.dataset.viewShot), viewBtn);
    return;
  }
  const removeBtn = event.target.closest('[data-remove-shot]');
  if (removeBtn) removeFeedbackShot(Number(removeBtn.dataset.removeShot));
});
function handleFeedbackViewerClose() {
  setFeedbackViewerActualSize(false);
  $('feedback-shot-viewer-img').removeAttribute('src');
  const trigger = feedbackViewerTrigger;
  const shotId = feedbackViewerShotId;
  feedbackViewerTrigger = null;
  feedbackViewerShotId = 0;
  const dialog = $('feedback-dialog');
  if (dialog && !dialog.open) return;
  if (trigger && trigger.isConnected && !trigger.disabled) {
    trigger.focus();
    return;
  }
  const list = $('feedback-shots-list');
  if (shotId && list && typeof list.querySelector === 'function') {
    const replacement = list.querySelector(`[data-view-shot="${shotId}"]`);
    if (replacement && !replacement.disabled) {
      replacement.focus();
      return;
    }
  }
  focusFeedbackFallback();
}

$('feedback-shot-viewer-zoom').addEventListener('click', () => setFeedbackViewerActualSize(!feedbackViewerActualSize));
$('feedback-shot-viewer-close').addEventListener('click', () => $('feedback-shot-viewer').close());
$('feedback-shot-viewer').addEventListener('close', handleFeedbackViewerClose);
document.addEventListener('paste', event => {
  if (!$('feedback-dialog').open || $('feedback-shot-viewer').open || feedbackSending || feedbackSubmitted) return;
  const clipboard = event.clipboardData;
  if (!clipboard) return;
  const files = [];
  if (clipboard.items && clipboard.items.length) {
    for (const item of clipboard.items) {
      if (item.kind === 'file') {
        const file = item.getAsFile();
        if (file) files.push(file);
      }
    }
  }
  if (!files.length && clipboard.files && clipboard.files.length) {
    files.push(...Array.from(clipboard.files));
  }
  if (!files.length) return;
  event.preventDefault();
  addFeedbackFiles(files);
});

let feedbackNoteTimer = null;
function feedbackNoteChanged() {
  ++feedbackSequence;
  const oldTicket = feedbackTicket;
  feedbackTicket = '';
  discardFeedbackTicket(oldTicket);
  // 发送按钮留在原处先不能按；停下来半秒，预览自己更新好。
  $('feedback-send').disabled = true;
  $('feedback-preview').hidden = !$('feedback-send').hidden;
  $('feedback-copy').disabled = $('feedback-export').disabled = true;
  $('feedback-message').textContent = '正在更新预览…';
  clearTimeout(feedbackNoteTimer);
  feedbackNoteTimer = setTimeout(() => { if ($('feedback-dialog').open) updateFeedbackPreview({typed: true}); }, 500);
}
$('feedback-note').addEventListener('input', feedbackNoteChanged);
$('feedback-preview').addEventListener('click', () => updateFeedbackPreview());
$('feedback-close').addEventListener('click', () => $('feedback-dialog').close());
function handleFeedbackClose() {
  if ($('feedback-shot-viewer').open) $('feedback-shot-viewer').close();
  ++feedbackSequence;
  ++feedbackDialogEpoch;
  const oldTicket = feedbackTicket;
  feedbackTicket = '';
  discardFeedbackTicket(oldTicket);
  feedbackAttachments = [];
  feedbackCanAttach = false;
  feedbackAttachReason = '';
  feedbackSubmitted = false;
  feedbackReadingFiles = 0;
  feedbackPendingFocus = null;
  feedbackViewerTrigger = null;
  feedbackViewerShotId = 0;
  feedbackLastPayloadText = '';
  $('feedback-text').value = '';
  $('feedback-shot-input').value = '';
  setFeedbackShotError('');
  renderFeedbackShots();
}

async function sendFeedback() {
  if (!feedbackTicket || feedbackSending || feedbackReadingFiles > 0) return;
  feedbackSending = true;
  const ticket = feedbackTicket;
  const sequence = feedbackSequence;
  $('feedback-send').disabled = true;
  $('feedback-send').textContent = '正在发送…';
  $('feedback-note').disabled = true;
  renderFeedbackShots();
  try {
    const result = await api('/api/diagnostics/submit', {ticket});
    if (sequence === feedbackSequence) {
      feedbackSubmitted = true;
      feedbackCanAttach = false;
      feedbackAttachReason = '';
      $('feedback-message').textContent = result && result.attachments_evicted
        ? '这条反馈此前已提交，但原留底截图已超过保留上限被清理；如需补充截图，请改用主动反馈重新发送。'
        : '已提交到飞书表格，谢谢你的反馈。';
      $('feedback-send').textContent = '已提交';
      feedbackTicket = '';
    }
    if (feedbackErrorId) document.querySelectorAll('[data-feedback]').forEach(button => {
      if (button.dataset.feedback === feedbackErrorId) { button.textContent = '已提交'; button.disabled = true; }
    });
  } catch (error) {
    if (sequence === feedbackSequence) {
      $('feedback-send').hidden = true;
      $('feedback-preview').hidden = false;
      $('feedback-message').textContent = error.message + ' 可点「更新预览」重新核对并重试，或复制、导出诊断信息发给维护者。';
      discardFeedbackTicket(ticket);
      feedbackTicket = '';
    }
  } finally {
    feedbackSending = false;
    $('feedback-note').disabled = false;
    renderFeedbackShots();
  }
}

$('feedback-dialog').addEventListener('close', handleFeedbackClose);
$('feedback-send').addEventListener('click', sendFeedback);
$('feedback-copy').addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText($('feedback-text').value);
    $('feedback-message').textContent = '诊断信息已复制。';
  } catch {
    $('feedback-text').closest('details').open = true;
    $('feedback-text').focus(); $('feedback-text').select();
    $('feedback-message').textContent = '已选中诊断信息，请用系统复制快捷键复制。';
  }
});
$('feedback-export').addEventListener('click', () => {
  downloadTextFile('skill-pilot-feedback.json', $('feedback-text').value, 'application/json;charset=utf-8');
});

/* ==================== 项目管理：添加、更改位置、移除与副本核对 ==================== */

const projectDialogState = {mode: 'add', projectId: '', preview: null, busy: false};

function resetProjectPreview() {
  projectDialogState.preview = null;
  $('project-preview').hidden = true;
  $('project-preview').innerHTML = '';
  $('project-dialog-error').hidden = true;
  $('project-dialog-error').textContent = '';
  $('project-dialog-submit').textContent = projectDialogState.mode === 'move' ? '更改位置' : '添加';
}

/* 停下来就自动核对这个文件夹；还没填完时读不到很正常，不报错。 */
let projectCheckTimer = null;
function checkProjectPath() {
  resetProjectPreview();
  clearTimeout(projectCheckTimer);
  projectCheckTimer = setTimeout(async () => {
    const body = projectDialogBody();
    if (!body || projectDialogState.busy || !$('project-dialog').open) return;
    try {
      const plan = await api(`/api/projects/${projectDialogState.mode}/preview`, body);
      if (!projectDialogState.busy && JSON.stringify(projectDialogBody()) === JSON.stringify(body)) showProjectPlan(plan, body);
    } catch { /* 按「添加」时再说清楚哪里不对 */ }
  }, 450);
}

function projectDialogBody() {
  const path = $('project-path').value.trim();
  const name = $('project-name').value.trim();
  if (!path) return null;
  return {path, ...(name ? {name} : {}), ...(projectDialogState.mode === 'move' ? {project: projectDialogState.projectId} : {})};
}

function showProjectPlan(plan, body) {
  projectDialogState.preview = {plan, body};
  resize($('project-dialog').querySelector('.dialog-body'), 'height', () => renderProjectPreview(plan));
}

function openProjectDialog(mode = 'add', projectId = '') {
  if (writeBusy || !state.table?.write_allowed) return;
  const project = mode === 'move' ? state.projectIndex.get(projectId) : null;
  if (mode === 'move' && !project) return;
  projectDialogState.mode = mode;
  projectDialogState.projectId = project ? project.id : '';
  projectDialogState.busy = false;
  $('project-dialog-title').textContent = mode === 'move' ? '更改项目位置' : '添加项目文件夹';
  $('project-dialog-lead').textContent = mode === 'move'
    ? `重新指定「${project.name}」对应的文件夹位置，已分配的专属技能会自动同步过去。`
    : '专属技能只在这个项目文件夹内生效，不会占其他对话的上下文。';
  $('project-path').value = project ? project.path : '';
  $('project-name').value = project ? project.name : '';
  resetProjectPreview();
  $('project-dialog').showModal();
  $('project-path').focus();
}

function renderProjectPreview(plan) {
  const box = $('project-preview');
  const lines = [];
  lines.push(`<p><strong>${escape(plan.project.name)}</strong> · <span class="mono">${escape(plan.project.path)}</span></p>`);
  const managed = (plan.copies || []).filter(c => c.state === 'managed').length;
  const diffs = (plan.copies || []).filter(c => c.state === 'different').length;
  const others = (plan.copies || []).filter(c => c.state === 'identical' || c.state === 'project_only').length;
  if (managed) lines.push(`<p>发现 ${managed} 个已经在用技能库的技能，会一起管理。</p>`);
  if (diffs) lines.push(`<p class="project-preview-warn">发现 ${diffs} 个与技能库内容不同的项目副本，添加后可核对处理，原文件保持不动。</p>`);
  else if (others) lines.push(`<p>发现 ${others} 个项目内独立技能副本，将保留原文件不动。</p>`);
  for (const warning of plan.warnings || []) {
    lines.push(`<p class="project-preview-warn">${escape(warning)}</p>`);
  }
  box.innerHTML = lines.join('');
  box.hidden = false;
}

async function submitProjectDialog(event) {
  event.preventDefault();
  if (projectDialogState.busy) return;
  const body = projectDialogBody();
  const errEl = $('project-dialog-error');
  errEl.hidden = true;
  if (!body) {
    errEl.textContent = '请填写项目文件夹的位置。';
    errEl.hidden = false;
    $('project-path').focus();
    return;
  }
  const mode = projectDialogState.mode;
  const submitBtn = $('project-dialog-submit');
  projectDialogState.busy = true;
  submitBtn.disabled = true;
  try {
    const seen = JSON.stringify(projectDialogState.preview?.body) === JSON.stringify(body);
    if (!seen) showProjectPlan(await api(`/api/projects/${mode}/preview`, body), body);
    const {plan, body: prevBody} = projectDialogState.preview;
    // 有要先知道的事（内容不同的副本、提醒）而人还没看到时停一下；其余一次做完。
    const surprise = (plan.warnings || []).length || (plan.copies || []).some(copy => copy.state === 'different');
    if (seen || !surprise) {
      const result = await runWrite({
        button: submitBtn,
        onError: error => {
          errEl.textContent = error.message || '没有完成，请核对位置后重试。';
          errEl.hidden = false;
          projectDialogState.preview = null;   // 情况可能变了，下次重新核对
        },
        busyText: mode === 'move' ? '正在更改…' : '正在添加…',
        work: async () => {
          const applied = await api(`/api/projects/${mode}/apply`, {
            ...prevBody,
            revision: plan.revision,
            confirmed: true,
          });
          await refreshTable(true);
          if (applied.project?.id) pickProject(applied.project.id);
          return applied;
        },
        success: applied => ({
          text: mode === 'move' ? `已更新项目「${applied.project?.name || ''}」位置。` : `已添加项目「${applied.project?.name || ''}」。`,
          undo: applied.id ? undoBtn => undoOperation(applied.id, {message: `${mode === 'move' ? '更改位置' : '添加项目'}「${applied.project?.name || ''}」`, button: undoBtn}) : null,
        }),
      });
      if (result) $('project-dialog').close();
    }
  } catch (error) {
    errEl.textContent = error.message || '操作未能完成，请核对路径后重试。';
    errEl.hidden = false;
  } finally {
    projectDialogState.busy = false;
    submitBtn.disabled = false;
  }
}

async function removeProject(projectId, button = null) {
  const project = state.projectIndex.get(projectId);
  if (!project || writeBusy || !state.table?.write_allowed) return;
  try {
    const plan = await api('/api/projects/remove/preview', {project: projectId});
    const ok = await confirmDialog({
      title: `不再管理「${project.name}」`,
      lines: [
        '项目会从 Skill Pilot 里移除，从技能库启用到这里的技能一并撤下。',
        '项目文件夹本身，以及它自带的技能，都不会动。',
        ...(plan.warnings || []),
      ],
      note: '之后可以在操作记录里撤销。',
      okText: '不再管理',
    });
    if (!ok) return;
    await runWrite({
      button,
      busyText: '正在移除…',
      work: async () => {
        const result = await api('/api/projects/remove/apply', {
          project: projectId,
          revision: plan.revision,
          confirmed: true,
        });
        if (state.project === projectId) state.project = null;
        await refreshTable(true);
        return result;
      },
      success: result => ({
        text: `已停止管理项目「${project.name}」。`,
        undo: result.id ? undoBtn => undoOperation(result.id, {message: `不再管理「${project.name}」`, button: undoBtn}) : null,
      }),
    });
  } catch (error) {
    toast({error_id: error.error_id, text: error.message || '移除项目失败。', tone: 'error', sticky: true});
  }
}

const projectCopyState = {projectId: '', items: [], busy: false};

function renderProjectCopyApply() {
  const chosen = projectCopyState.items.filter(item => item.choice !== 'keep').length;
  const apply = $('project-copy-apply');
  apply.disabled = projectCopyState.busy || !chosen || !state.table?.write_allowed;
  apply.textContent = chosen ? `确认处理 (${chosen})` : '确认处理';
}

function renderProjectCopyList() {
  const box = $('project-copy-list');
  const stateLabel = {
    different: {text: '内容不同', cls: 'tag-warn'},
    identical: {text: '内容相同', cls: 'tag-quiet'},
    project_only: {text: '项目自带', cls: 'tag'},
  };
  box.innerHTML = projectCopyState.items.map((item, index) => {
    const badge = stateLabel[item.state] || stateLabel.different;
    const canUseStore = item.state !== 'project_only';
    const projectLabel = item.state === 'project_only' ? '收进技能库并统一管理' : '采用项目版本更新技能库';
    const projectDesc = item.state === 'project_only'
      ? '将项目自带的技能收入技能库，并在本项目启用；原件备份，可撤销。'
      : '用项目中的版本覆盖技能库正本（同步更新所有共用处）；原件备份，可撤销。';
    const affected = [
      ...(item.affected_agents || []).map(nameOf),
      ...(item.affected_projects || []).map(id => `项目：${projectNameOf(id)}`),
    ];
    return `<div class="project-copy-card" data-copy-index="${index}">
      <div class="project-copy-head">
        <strong>${nameHtml(item.skill)}</strong>
        <span class="tag ${badge.cls}">${escape(badge.text)}</span>
      </div>
      <p class="item-note mono">${escape(item.entry)}</p>
      ${affected.length ? `<p class="item-note">当前共用位置：${escape(affected.join('、'))}</p>` : ''}
      ${(item.warnings || []).map(w => `<p class="row-note is-pending">${escape(w)}</p>`).join('')}
      <div class="project-copy-choices" role="radiogroup" aria-label="${escape('选择「' + item.skill + '」的处理方式')}">
        <label class="project-copy-choice">
          <input type="radio" name="project-copy-${index}" value="keep"${item.choice === 'keep' ? ' checked' : ''}>
          <span><strong>保留项目原文件不动</strong><small>不做任何改动，继续保留项目内的独立副本。</small></span>
        </label>
        ${canUseStore ? `<label class="project-copy-choice">
          <input type="radio" name="project-copy-${index}" value="store"${item.choice === 'store' ? ' checked' : ''}>
          <span><strong>改用技能库当前版本</strong><small>备份项目原件并切换为技能库统一入口，支持撤销。</small></span>
        </label>` : ''}
        <label class="project-copy-choice">
          <input type="radio" name="project-copy-${index}" value="project"${item.choice === 'project' ? ' checked' : ''}>
          <span><strong>${escape(projectLabel)}</strong><small>${escape(projectDesc)}</small></span>
        </label>
      </div>
      ${item.comparison ? `<details class="fold fold-inner"${item.state === 'different' ? ' open' : ''}>
        <summary>查看与技能库内容的差别</summary>
        <pre>${escape(item.comparison)}</pre>
      </details>` : ''}
    </div>`;
  }).join('') || '<p class="item-note">当前没有需要核对的独立副本。</p>';
  renderProjectCopyApply();
}

async function openProjectCopyDialog(projectId) {
  const project = state.projectIndex.get(projectId);
  if (!project) return;
  const entries = projectManageableCopies(project);
  if (!entries.length) return;
  const order = {different: 0, identical: 1, project_only: 2};
  entries.sort((a, b) => (order[a.state] ?? 9) - (order[b.state] ?? 9) || a.skill.localeCompare(b.skill));
  projectCopyState.projectId = projectId;
  projectCopyState.items = [];
  projectCopyState.busy = true;
  $('project-copy-title').textContent = `核对「${project.name}」的技能副本`;
  $('project-copy-message').textContent = '正在读取副本差异…';
  $('project-copy-list').innerHTML = '';
  renderProjectCopyApply();
  $('project-copy-dialog').showModal();
  try {
    const previews = await Promise.all(entries.map(entry =>
      api('/api/projects/copy/preview', {project: projectId, entry: entry.entry, choice: 'keep'})));
    projectCopyState.items = previews.map(p => ({...p, choice: 'keep'}));
    $('project-copy-message').textContent = `共找到 ${previews.length} 个独立副本，默认均保留原文件不动。`;
  } catch (error) {
    $('project-copy-message').textContent = error.message || '读取副本差异失败，请稍后重试。';
  } finally {
    projectCopyState.busy = false;
    renderProjectCopyList();
  }
}

async function applyProjectCopies() {
  const selected = projectCopyState.items.filter(item => item.choice !== 'keep');
  if (!selected.length || projectCopyState.busy || writeBusy || !state.table?.write_allowed) return;
  projectCopyState.busy = true;
  renderProjectCopyApply();
  const applyBtn = $('project-copy-apply');
  try {
    const result = await runWrite({
      button: applyBtn,
      onError: error => { $('project-copy-message').textContent = error.message || '处理副本未能完成，请重试。'; },
      busyText: '正在处理…',
      work: async () => {
        try {
          const applied = await api('/api/projects/copy/apply', {
            project: projectCopyState.projectId,
            items: selected.map(item => ({
              entry: item.entry,
              choice: item.choice,
              revision: item.revision,
            })),
            confirmed: true,
          });
          // 撤销时从最后一处往回退，整批由服务端按同一批次保留原件备份
          const ids = (applied?.operations || []).map(op => op.id).filter(Boolean).reverse();
          return {
            ids,
            complete: applied?.complete !== false,
            message: applied?.message || `已处理 ${ids.length} 个项目技能副本。`,
          };
        } finally {
          await refreshTable(true);
        }
      },
      success: result => ({
        text: result.message,
        tone: result.complete ? 'ok' : 'warn',
        undo: result.ids.length
          ? undoBtn => undoOperation(result.ids, {message: '处理项目技能副本', button: undoBtn})
          : null,
      }),
    });
    // 没做成时窗口留着，选好的不用重来；半批已处理项仍可通过提示条一键撤销。
    if (result?.complete) $('project-copy-dialog').close();
    else if (result) $('project-copy-message').textContent = result.message;
  } finally {
    projectCopyState.busy = false;
    renderProjectCopyApply();
  }
}

$('project-add-btn')?.addEventListener('click', () => openProjectDialog('add'));
$('project-empty-add')?.addEventListener('click', () => openProjectDialog('add'));
$('project-dialog-cancel')?.addEventListener('click', () => $('project-dialog').close());
$('project-path')?.addEventListener('input', checkProjectPath);
$('project-name')?.addEventListener('input', checkProjectPath);
$('project-dialog')?.querySelector('form')?.addEventListener('submit', submitProjectDialog);
$('project-copy-close')?.addEventListener('click', () => $('project-copy-dialog').close());
$('project-copy-list')?.addEventListener('change', event => {
  const card = event.target.closest('[data-copy-index]');
  if (!card || event.target.type !== 'radio') return;
  const item = projectCopyState.items[Number(card.dataset.copyIndex)];
  if (item) {
    item.choice = event.target.value;
    renderProjectCopyApply();
  }
});
$('project-copy-apply')?.addEventListener('click', applyProjectCopies);

// 脚本完整跑到这里：下次再加载不全时，可以重新自动刷新一次（见 diagnostics.js）。
try { sessionStorage.removeItem('reloaded-for-script'); } catch { /* 没有存储也不影响使用 */ }
