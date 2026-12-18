'use strict';

const byId = (name) => document.getElementById(name);
const host = location.hostname === 'localhost' ? 'localhost' : '127.0.0.1';
byId('mail').href = `http://${host}:18180/threads`;
byId('server').href = `http://${host}:18181/`;
const intents = { activation: '激活诊断', reset: '通用重置', trial: '免费试用', renew: '授权续期' };
const states = {
  staged: '待审批', confirmed: '执行中', review: '待核实', diagnosed: '已诊断',
  executed: '已执行', rejected: '已拒绝', expired: '已过期', duplicate: '已处理', failed: '执行失败',
};
const matches = { none: '未确认客户', customer: '已匹配客户', license: '已匹配客户和授权' };
const actions = { create_trial: '创建试用授权', renew: '延长授权有效期', reset_all_serials: '重置该授权下的全部序列号' };
const reasons = {
  archive_read_only: '已完成只读匹配。',
  customer_unclear: '无法唯一确认联系人，请核实发件人和客户的关系。',
  customer_missing: '测试库没有匹配到客户，请先核实客户身份。',
  incomplete_mail: '缺少可核实的发件人或邮件正文。',
  ambiguous_match: '匹配到多个可能的对象，请核实客户、授权及序列号。',
  conflicting_fields: '来信中的请求字段不一致，需要客户确认。',
  target_missing: '缺少可匹配的授权码或序列号。',
  target_mismatch: '无法核实操作对象与客户的对应关系。',
  product_missing: '缺少可匹配的产品名称。',
  seats_missing: '缺少有效的试用席位数。',
  fields_unclear: '提案信息不完整，请核实申请内容。',
  expiry_missing: '请客户提供明确的新到期日，例如 2031-05-31。',
  expiry_invalid: '新到期日须晚于当前到期日和今天。',
  open_proposal: '本会话已有待处理提案，请先核实两次请求的关系。',
  already_handled: 'Agent 已从其他渠道接收该请求，本次未重复创建提案。',
  execution_failed: '执行未成功。请核对 License 后台的审计记录。',
  expired_license: '授权已过期，请核实是否需要续期。未更改授权。',
  no_serial: '未找到关联序列号，请核对激活记录。',
  check_activation: '授权在有效期内，已找到关联序列号。请核对设备和激活记录，未更改授权。',
};
const notes = {
  staged: '批准后会修改本地测试库。拒绝只会关闭这份提案。',
  confirmed: '已批准，正在核实执行结果，请勿重复操作。',
  executed: '测试操作已完成，结果已记入 License 后台的审计日志。',
  rejected: '提案已拒绝，未执行授权变更。',
  expired: '提案已过期，未执行授权变更。',
};
const tabs = [
  ['全部', () => true],
  ['待审批', (item) => item.state === 'staged'],
  ['待核实', (item) => item.state === 'review' || item.state === 'failed'],
  ['已结束', (item) => ['executed','rejected','diagnosed','duplicate','expired'].includes(item.state)],
];
const pageSize = 10;
let items = [];
let page = 1;
let tab = 0;
let selected = '';
let pending;
let loading = false;

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function statusOf(item) {
  return node('span', states[item.state], 'badge ' + item.state);
}

function timeOf(item, full = false) {
  const time = new Date(item.created.replace(' ', 'T') + 'Z');
  const date = time.toLocaleString('sv-SE', { timeZone: 'Asia/Shanghai' });
  return full ? date : date.slice(5, 16);
}

function showDetail(item) {
  const box = byId('details');
  box.replaceChildren();
  byId('actions').hidden = !item?.test || item.state !== 'staged' || !item.proposal_id || !actions[item.action];
  byId('conversation').hidden = !item;
  if (!item) {
    box.append(node('p','请选择一项任务查看详情。','empty'));
    return;
  }
  byId('conversation').href = byId('mail').href + '/' + item.conversation;
  const ticket = node('div', undefined, 'ticket');
  ticket.append(node('code',item.ticket), statusOf(item));
  box.append(ticket);
  function fields(rows) {
    const dl = node('dl');
    for (const [label, value] of rows) {
      if (value != null) dl.append(node('dt',label), node('dd',value));
    }
    box.append(dl);
  }
  fields([
    ['请求类型', intents[item.intent]],
    ['来源', item.test ? '联调样例' : '历史邮件 · 只读'],
    ['接收时间', timeOf(item, true)],
    ['匹配结果', matches[item.matched]],
    ['测试客户', item.customer],
    ['目标授权', item.target],
  ]);
  if (item.proposal_id) {
    box.append(node('h3','处理提案'));
    fields([
      ['提案编号', item.proposal_id],
      ['操作', actions[item.action]],
      ['测试产品', item.product],
      ['序列号', item.serial],
      ['席位数', item.seats],
      ['到期日', item.expires],
      ['审计编号', item.audit_id],
    ]);
  }
  const tip = node('div', undefined, 'tip');
  const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  const use = document.createElementNS(icon.namespaceURI, 'use');
  use.setAttribute('href', '#shield');
  icon.setAttribute('aria-hidden', 'true');
  icon.append(use);
  const message = reasons[item.reason] || notes[item.state] || '需要核实请求信息。';
  tip.append(icon, node('span',message + (item.test ? '' : ' 历史邮件仅供核实，无法执行变更。')));
  box.append(tip);
}

function render({ locate = false, scroll = false } = {}) {
  const query = byId('query').value.trim().toUpperCase();
  const origin = byId('origin').value;
  const intent = byId('intent').value;
  const filtered = items.filter((item) =>
    (!origin || item.test === (origin === 'fixture')) &&
    (!intent || intent === item.intent) && item.ticket.includes(query));
  tabs.forEach(([, match], i) => {
    const button = byId('tabs').children[i];
    button.setAttribute('aria-pressed', String(tab === i));
    button.firstElementChild.textContent = filtered.filter(match).length;
  });
  const results = filtered.filter(tabs[tab][1]);
  const pages = Math.max(1, Math.ceil(results.length / pageSize));
  const index = results.findIndex((item) => item.ticket === selected);
  if (locate && index !== -1) page = Math.floor(index / pageSize) + 1;
  page = Math.max(1, Math.min(pages, page));
  const start = (page - 1) * pageSize;
  const visible = results.slice(start, start + pageSize);
  const item = visible.find((row) => row.ticket === selected) || visible[0];
  selected = item?.ticket || '';
  const rows = byId('rows');
  rows.replaceChildren();
  for (const row of visible) {
    const tr = node('tr');
    tr.setAttribute('aria-current', String(row === item));
    const link = node('a', row.ticket);
    link.href = '#' + row.ticket;
    tr.addEventListener('click', (event) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey) return;
      event.preventDefault();
      selected = row.ticket;
      history.replaceState(null, '', '#' + selected);
      render({scroll:true});
    });
    for (const value of [link, intents[row.intent], row.test ? '联调样例' : '历史邮件', statusOf(row), timeOf(row)]) {
      const td = node('td');
      td.append(value);
      tr.append(td);
    }
    rows.append(tr);
  }
  byId('empty').hidden = !!item;
  byId('empty').textContent = '没有符合条件的任务';
  byId('count').textContent = '共 ' + results.length + ' 个任务';
  byId('page').textContent = page + ' / ' + pages;
  byId('prev').disabled = page === 1;
  byId('next').disabled = page === pages;
  showDetail(item);
  if (scroll && item && matchMedia('(max-width:1040px)').matches) {
    document.querySelector('aside').scrollIntoView({block:'start'});
  }
}

function notice(message) {
  byId('notice').textContent = message;
  byId('notice').hidden = !message;
}

function filter() {
  page = 1;
  selected = '';
  history.replaceState(null, '', location.pathname);
  render();
}

function locate() {
  const hash = location.hash.slice(1);
  selected = hash || items.find((row) => row.state === 'staged')?.ticket || '';
  tab = 0;
  for (const id of ['query','origin','intent']) byId(id).value = '';
  notice(hash && !items.some((row) => row.ticket === hash) ? '未找到此任务，请核对任务编号。' : '');
  render({locate:true, scroll:!!hash});
}

async function load(initial = false) {
  if (loading || byId('approval').open) return;
  loading = true;
  byId('refresh').disabled = true;
  try {
    const response = await fetch('/inbox', { cache: 'no-store' });
    if (!response.ok) throw Error();
    const data = await response.json();
    const changed = JSON.stringify(items) !== JSON.stringify(data.items);
    items = data.items;
    notice('');
    if (initial) locate();
    else if (changed || !selected) render({locate:true});
  } catch {
    notice('暂时无法读取 Agent 任务，请稍后刷新。');
  } finally {
    loading = false;
    byId('refresh').disabled = false;
  }
}

function requestDecision(decision) {
  const item = items.find((row) => row.ticket === selected);
  if (!item?.test || item.state !== 'staged' || !item.proposal_id) return;
  pending = {request_id:item.request_id, proposal_id:item.proposal_id, decision};
  const approve = decision === 'confirm';
  byId('title').textContent = approve ? '批准并执行测试操作' : '拒绝这份提案？';
  byId('summary').textContent = item.ticket + ' · ' + actions[item.action] +
    (approve ? '。此操作会修改本地测试库。' : '。拒绝后不会修改授权。');
  byId('submit').textContent = approve ? '确认执行' : '确认拒绝';
  byId('error').hidden = true;
  byId('approval').showModal();
}

byId('review').addEventListener('submit', async (event) => {
  event.preventDefault();
  const password = byId('password');
  if (!pending || byId('submit').disabled) return;
  byId('submit').disabled = byId('cancel').disabled = true;
  try {
    const response = await fetch('/decision', {
      method:'POST', headers:{'Content-Type':'application/json', 'X-Lab-Approval':password.value.trim()},
      body:JSON.stringify(pending),
    });
    if (response.status === 403) {
      byId('error').textContent = '审批口令不正确，请重新输入。';
      byId('error').hidden = false;
      password.focus();
      return;
    }
    byId('approval').close();
    if (!response.ok) {
      await load();
      notice(response.status === 409 ? '提案或操作对象已变化，请重新核实。' : '尚未确认操作结果，请先核对任务状态。');
      return;
    }
    const next = await response.json();
    items = items.map((item) => item.request_id === next.request_id ? next : item);
    tab = 0;
    selected = next.ticket;
    history.replaceState(null, '', '#' + selected);
    render({locate:true});
    notice('');
  } catch {
    byId('approval').close();
    notice('未收到执行结果，请刷新任务状态后再处理。');
  } finally {
    password.value = '';
    byId('submit').disabled = byId('cancel').disabled = false;
  }
});
byId('approval').addEventListener('cancel',(event) => { if (byId('cancel').disabled) event.preventDefault(); });
byId('approval').addEventListener('close', () => { byId('password').value = ''; pending = undefined; });
byId('cancel').onclick = () => byId('approval').close();
byId('confirm').onclick = () => requestDecision('confirm');
byId('reject').onclick = () => requestDecision('reject');
byId('refresh').onclick = () => load();
byId('query').oninput = byId('origin').onchange = byId('intent').onchange = filter;
for (const [code, label] of Object.entries(intents)) byId('intent').add(new Option(label,code));
tabs.forEach(([label], index) => {
  const button = node('button',label);
  button.append(node('span','0'));
  button.onclick = () => { tab = index; filter(); };
  byId('tabs').append(button);
});
function changePage(delta) {
  page += delta;
  history.replaceState(null, '', location.pathname);
  render();
}
byId('prev').onclick = () => changePage(-1);
byId('next').onclick = () => changePage(1);
window.addEventListener('hashchange', locate);
load(true);
setInterval(() => { if (!document.hidden) load(); }, 15000);
