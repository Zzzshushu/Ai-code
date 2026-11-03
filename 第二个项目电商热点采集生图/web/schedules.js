// 定时任务页：列表 + 编辑（增删改 / 启停 / 立即执行）
const state = {items: [], sources: [], scenes: [], current: null, minInterval: 5};

function msg(text, ok = true) {
  const el = $("#ed-msg");
  el.textContent = text || "";
  el.style.color = ok ? "#047857" : "#b91c1c";
}

const fmtTime = iso => {
  if (!iso) return "-";
  const d = new Date(iso);
  if (isNaN(d)) return String(iso).slice(0, 16);
  const p = n => String(n).padStart(2, "0");
  return `${d.getMonth() + 1}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
};

const statusTag = s => s === "ok" ? `<span class="tag ok">成功</span>`
  : s === "failed" ? `<span class="tag blocked">失败</span>`
  : s === "skipped" ? `<span class="tag raw">顺延</span>`
  : `<span class="tag failed">未跑</span>`;

function triggerText(job) {
  const parts = [];
  if (job.every_minutes > 0) parts.push(`每 ${job.every_minutes} 分钟`);
  if (job.daily_at) parts.push(`每天 ${job.daily_at}`);
  return parts.join(" · ") || "未设置";
}

function paramsText(job) {
  const p = job.params || {};
  const isSnap = job.action === "snapshot";
  const src = p.source || state.sources[0] || "未指定";
  const parts = [isSnap ? "快照" : "管线", `源 ${src}${job.retired_source ? "（已下线）" : ""}`,
                 `${p.limit || (isSnap ? 100 : 3)} 个商品`];
  if (p.category) parts.push(`品类 ${p.category}`);
  if (isSnap) {
    parts.push(p.sort === "default" ? "综合序" : "销量序");
    parts.push(p.with_price === false ? "不补价" : "补价");
  }
  else if (p.style_desc) parts.push(`需求「${p.style_desc}」`);
  return parts.join(" · ");
}

// 上次结果一行说清楚：成功/失败/顺延 + 人话摘要。
// （之前快照任务是静默跑的，成功失败都没提示，用户不知道到底跑没跑成）
function resultLine(job) {
  if (!job.last_run_at) return "";
  const ok = job.last_status === "ok";
  const skipped = job.last_status === "skipped";
  const color = ok ? "#047857" : skipped ? "#b45309" : "#b91c1c";
  const icon = ok ? "✅ 成功" : skipped ? "⏳ 顺延" : "❌ 失败";
  const text = job.last_summary || (ok ? "已完成" : (job.last_error || "未成功"));
  return `<div class="tmeta"><span style="color:${color}">${icon} ${esc(fmtTime(job.last_run_at))}：${esc(text)}</span></div>`;
}

function renderList() {
  $("#flt-count").textContent = `${state.items.length} 个任务`;
  if (!state.items.length) {
    $("#slist").innerHTML = `<div class="empty">还没有定时任务，点左上「＋ 新建定时任务」。</div>`;
    return;
  }
  $("#slist").innerHTML = state.items.map(j => `
    <div class="titem ${j.id === state.current ? "cur" : ""}" onclick="editJob(${j.id})">
      <div class="tname">
        ${esc(j.name)}
        <span class="tag ${j.enabled ? "ok" : "failed"}">${j.enabled ? "启用" : "停用"}</span>
        ${j.action === "snapshot" ? `<span class="tag ai">快照</span>` : ""}
        ${j.retired_source ? `<span class="tag blocked" title="数据源 ${esc(j.retired_source)} 已下线：启用会被拒绝，请改成现在在用的源">源已下线</span>` : ""}
        ${statusTag(j.last_status)}
        ${j.running ? `<span class="tag ai">正在运行</span>` : ""}
      </div>
      <div class="tmeta">
        <span class="tag ai">${esc(triggerText(j))}</span>
        <span>下次：${esc(fmtTime(j.next_run_at))}</span>
        <span>上次：${esc(fmtTime(j.last_run_at))}</span>
      </div>
      <div class="tmeta"><span>${esc(paramsText(j))}</span></div>
      ${resultLine(j)}
      ${j.last_error ? `<div class="tmeta"><span style="color:#b91c1c">${esc(j.last_error)}</span></div>` : ""}
      <div class="tbtns" onclick="event.stopPropagation()">
        <button class="mini ok" onclick="runNow(${j.id})">立即执行</button>
        <button class="mini" onclick="toggleJob(${j.id})">${j.enabled ? "停用" : "启用"}</button>
        <button class="mini no" onclick="delJob(${j.id})">删除</button>
      </div>
    </div>`).join("");
}

function syncScenes(selected) {
  $("#se-scenes").innerHTML = state.scenes.map(s =>
    `<label><input type="checkbox" value="${esc(s.key)}" ${(selected || []).includes(s.key) ? "checked" : ""}> ${esc(s.label)}</label>`
  ).join("");
}

function fillForm(job) {
  $("#ed-title").textContent = job ? `编辑：${job.name}` : "新建定时任务";
  const p = (job && job.params) || {};
  $("#se-name").value = job ? job.name : "";
  $("#se-action").value = (job && job.action) || "pipeline";
  $("#se-withprice").checked = p.with_price !== false;
  $("#se-sort").value = p.sort || "sales";
  $("#se-every").value = job ? job.every_minutes : 60;
  $("#se-daily").value = job ? (job.daily_at || "") : "";
  $("#se-source").innerHTML = state.sources.map(s =>
    `<option value="${esc(s)}" ${s === (p.source || state.sources[0]) ? "selected" : ""}>${esc(srcName(s))}</option>`).join("");
  $("#se-limit").value = p.limit || 3;
  $("#se-category").value = p.category || "";
  $("#se-desc").value = p.style_desc || "";
  syncScenes(p.scenes);
  $("#se-creative").checked = p.creative !== false;
  $("#se-brief").checked = p.brief !== false;
  $("#se-autoscene").checked = p.auto_scene !== false;
  $("#se-enabled").checked = job ? !!job.enabled : true;
  $("#btn-toggle").style.display = job ? "" : "none";
  $("#btn-del").style.display = job ? "" : "none";
  $("#btn-run-now").style.display = job ? "" : "none";
  $("#btn-toggle").textContent = job && job.enabled ? "停用" : "启用";
  msg("");
}

function syncActionFields() {
  const snap = $("#se-action").value === "snapshot";
  $("#pipeline-fields").style.display = snap ? "none" : "";
  $("#snapshot-fields").style.display = snap ? "" : "none";
}

function editJob(id) {
  const job = state.items.find(x => x.id === id);
  if (!job) return;
  state.current = id;
  fillForm(job);
  renderList();
}

function newJob() {
  state.current = null;
  fillForm(null);
  renderList();
}

async function load() {
  const cfg = await (await fetch("/api/schedules")).json();
  state.items = cfg.items || [];
  state.sources = cfg.sources || [];
  state.minInterval = cfg.min_interval || 5;
  if (state.scenes.length === 0) {
    const pricing = await (await fetch("/api/pricing")).json();
    state.scenes = pricing.scenes || [];
  }
  if (state.current && !state.items.some(j => j.id === state.current)) state.current = null;
  renderList();
  if (state.current) editJob(state.current);
}

function collect() {
  return {
    name: $("#se-name").value.trim(),
    every_minutes: parseInt($("#se-every").value, 10) || 0,
    daily_at: $("#se-daily").value.trim(),
    enabled: $("#se-enabled").checked,
    action: $("#se-action").value || "pipeline",
    params: {
      source: $("#se-source").value || state.sources[0] || "",
      limit: parseInt($("#se-limit").value, 10) || 3,
      category: $("#se-category").value.trim() || null,
      with_price: $("#se-withprice").checked,
      sort: $("#se-sort").value || "sales",
      ...($("#se-action").value === "pipeline" ? {
        style_desc: $("#se-desc").value.trim() || null,
        scenes: [...document.querySelectorAll("#se-scenes input:checked")].map(i => i.value),
        creative: $("#se-creative").checked,
        brief: $("#se-brief").checked,
        auto_scene: $("#se-autoscene").checked,
      } : {}),
    },
  };
}

async function save() {
  const body = collect();
  if (!body.name) return msg("请填任务名", false);
  const url = state.current ? `/api/schedules/${state.current}` : "/api/schedules";
  const r = await fetch(url, {
    method: state.current ? "PUT" : "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) return msg(data.detail || "保存失败", false);
  state.current = state.current || data.id;
  await load();
  msg("已保存");
}

async function toggleJob(id) {
  const job = state.items.find(x => x.id === (id || state.current));
  if (!job) return;
  const r = await fetch(`/api/schedules/${job.id}`, {
    method: "PUT", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({enabled: !job.enabled}),
  });
  if (!r.ok) return msg("操作失败", false);
  await load();
  msg(job.enabled ? "已停用" : "已启用");
}

async function delJob(id) {
  const job = state.items.find(x => x.id === (id || state.current));
  if (!job) return;
  if (!confirm(`确定删除定时任务「${job.name}」？`)) return;
  const r = await fetch(`/api/schedules/${job.id}`, {method: "DELETE"});
  if (!r.ok) return msg("删除失败", false);
  if (state.current === job.id) { state.current = null; fillForm(null); }
  await load();
  msg("已删除");
}

async function runNow(id) {
  const job = state.items.find(x => x.id === (id || state.current));
  if (!job) return msg("先保存任务再执行", false);
  const r = await fetch(`/api/schedules/${job.id}/run`, {method: "POST"});
  const data = await r.json().catch(() => ({}));
  if (!r.ok) return msg(data.detail || "启动失败", false);
  const before = job.last_run_at;
  msg("已开始执行，等待结果…");
  await load();
  // 轮询到这一轮结束（last_run_at 变了），然后把结果直接告诉用户
  for (let i = 0; i < 240; i++) {
    await new Promise(res => setTimeout(res, 2000));
    const cfg = await (await fetch("/api/schedules")).json();
    state.items = cfg.items || [];
    renderList();
    const now = state.items.find(x => x.id === job.id);
    if (!now) break;
    if (now.last_run_at && now.last_run_at !== before) {
      const ok = now.last_status === "ok";
      msg(`${ok ? "✅ 成功" : "❌ 未成功"}：${now.last_summary || now.last_error || ""}`,
          ok);
      return;
    }
    if (now.running) msg("正在运行…（采集中，耐心等一下）");
  }
  msg("等待超时，请点「刷新」看最新状态", false);
}

$("#btn-new").addEventListener("click", newJob);
$("#btn-refresh").addEventListener("click", load);
$("#btn-save").addEventListener("click", save);
$("#se-action").addEventListener("change", syncActionFields);
$("#btn-run-now").addEventListener("click", () => runNow());
$("#btn-toggle").addEventListener("click", () => toggleJob());
$("#btn-del").addEventListener("click", () => delJob());
$("#btn-cancel").addEventListener("click", newJob);

(async () => {
  await loadSummary().catch(() => {});
  await load();
  fillForm(null);
  syncActionFields();
  setInterval(async () => {
    await loadSummary().catch(() => {});
    if (!document.hidden) await load().catch(() => {});
  }, 15000);
})();
