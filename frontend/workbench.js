import {draw} from './data-visual.js';

const $ = id => document.getElementById(id);
const statusNames = {continuing: '在靠续作', completed: '卸载完工', scheduled: '本班新排', queued: '候补', held: '留置'};
const reasons = {
  assigned:'按原班次排入', berth_retained:'在靠船保留原泊位', berth_retained_progress_missing:'缺当班进度，锁住原班额',
  berth_retained_quota_short:'保留原泊位但班额不足', deferred_to_last_feasible:'顺延到最后可行班次',
  unloaded_completed:'卸载完工，释放班额', tide_critical_over_quota:'赶潮占用超额班额',
  tide_quota_exhausted:'最后可行班次已无班额', budget_exhausted:'班额已满',
  custody_locked:'原单处于保护期', missing_clearance:'签认依据未齐', missed_window:'作业时窗已过',
  requires_evidence:'读数待补查', area_limit:'片区额度已满', cohort_limit:'分类额度已满',
  tide_window_unavailable:'适航潮窗不足一点五小时',
  unknown_or_sparse_cohort:'分类样本不足', insufficient_readings:'关键读数缺失', outlying_signals:'多项读数超出历史范围',
  local_baseline_better:'该类使用历史基线', baseline_better:'使用历史基线', holdout_too_small:'回验样本不足',
};
const getReason = value => reasons[value] || (value?.startsWith('channel_exhausted') ? '专用渠道用满' : '按单据保护规则留置');
const format = n => typeof n === 'number' ? new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 2}).format(n) : '—';
const shiftLabel = index => index == null ? '—' : `第${index + 1}班`;
let preview, picked, requestCount = 0, detailCount = 0;

function node(tag, text, cls){
  const element = document.createElement(tag);
  if(text != null) element.textContent = text;
  if(cls) element.className = cls;
  return element;
}

async function api(path, options){
  const result = await fetch(path, options);
  const data = await result.json();
  if(!result.ok){
    const messages = {register_changed:'登记台账已有新版本，请重算后复核。', plan_changed:'计划内容已更新，请重算。',
      nothing_to_publish:'当前交接单没有可签发的单据。', invalid_operator:'请填写有效签发人。',
      unknown_progress_ticket:'该单据不在当前班次可见范围。', progress_revision_mismatch:'进度修订与当前单据不一致。',
      progress_demand_mismatch:'原始班额与当前单据不一致。'};
    throw new Error(messages[data.detail] || (typeof data.detail === 'string' ? data.detail : '服务暂时无法处理此请求。'));
  }
  return data;
}

function filtered(){
  if(!preview) return [];
  return preview.plan.rows.filter(row => $('filter').value === 'all' || $('filter').value === row.status);
}

function renderList(){
  const rows = filtered();
  $('list').replaceChildren();
  if(!rows.length) $('list').append(node('li', '当前筛选下没有单据。', 'empty'));
  for(const row of rows){
    const line = node('li');
    const button = node('button', null, 'ticket');
    button.type = 'button';
    button.dataset.key = row.key;
    button.setAttribute('aria-pressed', String(row.key===picked));
    const identity = node('span', null, 'object');
    identity.append(node('strong', row.key), node('small', `${row.cohort} · ${shiftLabel(row.assigned_shift)}`));
    const badge = node('span', statusNames[row.status], `badge ${row.status}`);
    button.append(identity, node('span', format(row.remaining_half_hours), 'reading'), badge);
    button.addEventListener('click', () => select(row.key));
    line.append(button);
    $('list').append(line);
  }
  $('shown').textContent = `${rows.length} 张`;
  draw($('plot'), rows, preview, select);
}

function pair(parent, label, value){
  parent.append(node('dt', label), node('dd', value));
}

function renderShifts(){
  const grid = $('shift-grid');
  grid.replaceChildren();
  for(const shift of preview.plan.shifts){
    const card = node('article', null, 'shift-card');
    const head = node('header');
    head.append(node('h3', shift.label), node('small', shift.starts_at.slice(11,16)));
    card.append(head);
    const meter = node('div', 'meter');
    const spent = node('span', 'spent');
    const held = node('span', 'reserved');
    const free = node('span', 'free');
    const total = Math.max(1, shift.budget);
    spent.style.width = `${Math.min(100, shift.scheduled_demand/total*100)}%`;
    held.style.width = `${Math.min(100, shift.reserved_demand/total*100)}%`;
    free.style.width = `${Math.max(0, 100 - (shift.scheduled_demand + shift.reserved_demand)/total*100)}%`;
    meter.append(spent, held, free);
    card.append(meter);
    const rows = node('dl');
    pair(rows, '已排班额', `${shift.scheduled_demand} / ${shift.budget}`);
    pair(rows, '跨班保留', shift.reserved_demand);
    pair(rows, '剩余', shift.remaining);
    if(shift.overcommitted) pair(rows, '赶潮超额', shift.overcommitted);
    if(shift.tide_critical.length) pair(rows, '潮窗船', shift.tide_critical.join('、'));
    card.append(rows);
    grid.append(card);
  }
  const audit = node('dl');
  const a = preview.plan.audit;
  pair(audit, '班额总量', `${a.capacity} · 已排 ${a.scheduled} · 保留 ${a.reserved} · 余 ${a.remaining}`);
  pair(audit, '在靠 / 完工', `${a.counts.continuing} / ${a.counts.completed}`);
  pair(audit, '缺进度锁定', a.early_release_blocked);
  pair(audit, '跨班留额', a.spills);
  pair(audit, '缩班合计', a.reductions);
  $('shift-audit').replaceChildren(audit);
}

async function select(key){
  const ticket = preview.plan.rows.find(row => row.key===key);
  if(!ticket) return;
  const serial = ++detailCount;
  picked = key;
  $('detail-key').textContent = key;
  $('detail').setAttribute('aria-busy', 'true');
  $('progress-submit').disabled = false;
  $('progress-berth').value = ticket.berth || '';
  $('progress-unloaded').value = '';
  $('progress-remaining').value = '';
  $('progress-state').value = ticket.status === 'completed' ? 'completed' : 'working';
  for(const button of $('list').querySelectorAll('button')) button.setAttribute('aria-pressed', String(button.dataset.key===key));
  try {
    const data = await api(`/api/tickets/${encodeURIComponent(key)}`);
    if(serial!==detailCount) return;
    const details = node('dl');
    pair(details, '片区 / 分类', `${data.area} · ${data.cohort}`);
    pair(details, statusNames[ticket.status], getReason(ticket.reason));
    pair(details, '作业约束', ticket.rule);
    pair(details, '原泊位 / 现班次', `${ticket.original_berth || '—'} · ${shiftLabel(ticket.assigned_shift)}`);
    pair(details, '原始 / 剩余班额', `${ticket.demand + ticket.reduction} · ${ticket.demand}（缩 ${ticket.reduction}）`);
    pair(details, '剩余占泊半小时数', `${format(ticket.remaining_half_hours)} / 总 ${format(ticket.total_forecast)}`);
    pair(details, '同类实绩', format(ticket.basis.cohort_actual_half_hours));
    pair(details, '预测依据', ticket.basis.forecast_basis);
    if(ticket.spills_into.length) pair(details, '跨班留额', ticket.spills_into.map(shiftLabel).join('、'));
    pair(details, '距截止', `${format(ticket.remaining_hours)} 小时`);
    pair(details, '末班可行班次', shiftLabel(ticket.basis.last_feasible_shift));
    pair(details, '单据修订', `R${data.evidence.revision}`);
    if(data.review.fallback) pair(details, '预测依据', getReason(data.review.fallback));
    for(const [label,value] of Object.entries(data.measurements)) pair(details, label, format(value));
    const progress = ticket.evidence.progress;
    if(progress) pair(details, '当班进度', `${progress.state} · 已卸 ${format(progress.unloaded_m3)} m³ · 余 ${progress.remaining_slots ?? '—'} 班额`);
    $('detail').replaceChildren(details);
  } catch(error){
    if(serial===detailCount) $('detail').replaceChildren(node('p', error.message));
  } finally {
    if(serial===detailCount) $('detail').setAttribute('aria-busy', 'false');
  }
}

function stats(){
  const {audit, replan} = preview.plan;
  $('continuing').textContent = audit.counts.continuing + audit.counts.completed;
  $('scheduled').textContent = audit.counts.scheduled;
  $('queued').textContent = `${audit.counts.queued} / ${audit.counts.held}`;
  $('spent').textContent = `${audit.scheduled + audit.reserved} / ${audit.capacity}`;
  $('version').textContent = `交接 V${preview.version} · 进度 ${preview.progress.visible} 单 · 回验 ${preview.backcheck.overall.count} 单`;
  $('csv').href = `/api/handover.csv?budget=${preview.plan.budget}&shift_count=${preview.plan.shift_count}`;
  $('publish').disabled = !preview.plan.rows.some(row => ['scheduled','continuing'].includes(row.status));
  const review = node('dl');
  pair(review,'误差指标',preview.backcheck.metric);
  pair(review,'模型 / 历史基线',`${format(preview.backcheck.overall.model_loss)} / ${format(preview.backcheck.overall.baseline_loss)}`);
  pair(review,'进度有效时点',preview.plan.as_of);
  pair(review,'已收登记',`${preview.progress.records} 条，签发后新到 ${preview.progress.stale} 条`);
  $('evidence').replaceChildren(review);
  const basis = node('dl');
  for(const item of replan.moved.slice(0, 6)){
    pair(basis, `${item.key} · ${getReason(item.reason)}`, `原${shiftLabel(item.original_shift)} → ${shiftLabel(item.assigned_shift)} · 末班 ${shiftLabel(item.last_feasible_shift)}`);
  }
  for(const item of replan.continued.slice(0, 4)){
    pair(basis, item.key, `保留原泊位 ${item.berth || '—'} · 跨班 ${item.spills_into.map(shiftLabel).join('、') || '—'}`);
  }
  for(const item of replan.preemptions){
    pair(basis, `改排 ${item.key}`, `${shiftLabel(item.from_shift)} → ${shiftLabel(item.to_shift)} · 让给赶潮船 ${item.for}`);
  }
  if(!replan.moved.length && !replan.continued.length) basis.append(node('dt', '说明'), node('dd', '本班无需改排'));
  $('replan').replaceChildren(basis);
}

async function refresh(budget, shifts){
  const sequence = ++requestCount;
  ++detailCount;
  $('recalc').disabled = true;
  $('publish').disabled = true;
  $('message').textContent = '正在计算…';
  try {
    const result = await api(`/api/handover?budget=${budget}&shift_count=${shifts}`);
    if(sequence!==requestCount) return;
    preview = result;
    $('message').textContent = `已按每班 ${preview.plan.budget} 班额、${preview.plan.shift_count} 班计算`;
    stats();
    renderShifts();
    renderList();
    const key = filtered().find(row => row.key===picked)?.key || filtered()[0]?.key || preview.plan.rows[0]?.key;
    if(key) await select(key);
  } catch(error){
    if(sequence===requestCount) $('message').textContent = error.message;
  } finally {
    if(sequence===requestCount) $('recalc').disabled = false;
  }
}

$('plan-form').addEventListener('submit', event => {
  event.preventDefault();
  refresh($('budget').value, $('shifts').value);
});
$('filter').addEventListener('change', () => {
  renderList();
  const rows = filtered();
  if(rows.length && !rows.some(row => row.key===picked)) select(rows[0].key);
});

$('progress-form').addEventListener('submit', async event => {
  event.preventDefault();
  if(!preview || !picked) return;
  const ticket = preview.plan.rows.find(row => row.key===picked);
  if(!ticket) return;
  const now = new Date().toISOString();
  const body = {
    key: picked, manifest_revision: ticket.revision ?? 1, berth: $('progress-berth').value.trim() || ticket.original_berth || ticket.area,
    original_slots: ticket.demand + ticket.reduction,
    unloaded_m3: $('progress-unloaded').value === '' ? null : Number($('progress-unloaded').value),
    remaining_slots: $('progress-remaining').value === '' ? null : Number($('progress-remaining').value),
    state: $('progress-state').value, observed_at: now, received_at: now,
    operator: $('progress-operator').value.trim() || '当班登记员',
  };
  $('progress-submit').disabled = true;
  $('message').textContent = '正在登记进度…';
  try {
    await api('/api/progress', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)});
    $('progress-issued').textContent = `${picked} 进度已登记；晚到记录只进后续版本`;
    await refresh(preview.plan.budget, preview.plan.shift_count);
  } catch(error){
    $('message').textContent = error.message;
  } finally {
    $('progress-submit').disabled = false;
  }
});

$('signature').addEventListener('submit', async event => {
  event.preventDefault();
  if(!preview) return;
  const requested = preview;
  $('publish').disabled = true;
  $('recalc').disabled = true;
  $('message').textContent = '正在签出交接单…';
  try {
    const args = {budget: requested.plan.budget, shift_count: requested.plan.shift_count, expected_version: requested.version,
      document: requested.document, operator: $('operator').value.trim()};
    const reply = await api('/api/handovers',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(args)});
    const saved = await api(`/api/handovers/${reply.version}`);
    if(saved.release.document!==requested.document) throw new Error('保存结果和预览校验码不一致。');
    preview.version = reply.version + (reply.replay ? 0 : 0);
    $('issued').textContent = `${reply.replay ? '已登记版本' : '签出成功'} V${reply.version} · ${saved.plan.audit.counts.scheduled + saved.plan.audit.counts.continuing} 张 · 时点 ${saved.plan.as_of}`;
    $('message').textContent = '交接单已核对';
    const latest = await api('/api/handovers');
    preview.version = latest.version;
    stats();
  } catch(error){
    $('message').textContent = error.message;
  } finally {
    $('recalc').disabled = false;
    $('publish').disabled = !preview.plan.rows.some(row => ['scheduled','continuing'].includes(row.status));
  }
});

refresh($('budget').value, $('shifts').value);
