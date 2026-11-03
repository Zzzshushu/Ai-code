// 提示词模板页：列表 + 编辑（增删改 / 启停 / 预览）
const KIND_LABEL = {brief: "爆款再创作", creative: "借鉴式创作", scene: "按场景生图"};

const state = {
  items: [],
  kinds: {},
  placeholders: {},
  scenes: [],
  current: null,     // 正在编辑的模板 id（null = 新建）
};

function msg(text, ok = true) {
  const el = $("#ed-msg");
  el.textContent = text || "";
  el.style.color = ok ? "#047857" : "#b91c1c";
}

function renderList() {
  const kind = $("#flt-kind").value;
  const rows = state.items.filter(t => !kind || t.kind === kind);
  $("#flt-count").textContent = `${rows.length} / ${state.items.length} 个模板`;
  if (!rows.length) {
    $("#tlist").innerHTML = `<div class="empty">还没有模板，点右上「＋ 新建模板」。</div>`;
    return;
  }
  $("#tlist").innerHTML = rows.map(t => `
    <div class="titem ${t.id === state.current ? "cur" : ""}" onclick="editTemplate(${t.id})">
      <div class="tname">
        ${esc(t.name)}
        <span class="tag ${t.enabled ? "ok" : "failed"}">${t.enabled ? "启用" : "停用"}</span>
        ${t.builtin ? `<span class="tag raw">内置</span>` : ""}
      </div>
      <div class="tmeta">
        <span class="tag ai">${esc(KIND_LABEL[t.kind] || t.kind)}</span>
        <span>类目：${esc(t.category || "全部")}</span>
        <span>场景：${esc(sceneLabel(t.scene))}</span>
      </div>
    </div>`).join("");
}

function sceneLabel(key) {
  if (!key) return "全部";
  if (key === "brief") return "爆款再创作";
  const hit = state.scenes.find(s => s.key === key);
  return hit ? hit.label : key;
}

function sceneOptions(selected) {
  const opts = [`<option value="">全部场景</option>`];
  state.scenes.forEach(s => opts.push(
    `<option value="${esc(s.key)}" ${s.key === selected ? "selected" : ""}>${esc(s.label)}</option>`));
  return opts.join("");
}

function syncKindUI() {
  const kind = $("#ed-kind").value;
  $("#ed-hint").textContent = "可用占位符：" + (state.placeholders[kind] || "");
  // brief 模板作用于整批图，不按场景取图：场景固定 brief、不可选
  if (kind === "brief") {
    $("#ed-scene").value = "brief";
    $("#ed-scene").disabled = true;
  } else {
    $("#ed-scene").disabled = false;
    if ($("#ed-scene").value === "brief") $("#ed-scene").value = "";
  }
}

function fillForm(t) {
  $("#ed-title").textContent = t ? `编辑：${t.name}` : "新建模板";
  $("#ed-name").value = t ? t.name : "";
  $("#ed-kind").value = t ? t.kind : "brief";
  $("#ed-category").value = t ? (t.category || "") : "";
  $("#ed-scene").innerHTML = sceneOptions(t ? t.scene : "");
  $("#ed-content").value = t ? t.content : "";
  $("#ed-note").value = t ? (t.note || "") : "";
  $("#btn-toggle").style.display = t ? "" : "none";
  $("#btn-del").style.display = t ? "" : "none";
  $("#btn-toggle").textContent = t && t.enabled ? "停用" : "启用";
  $("#ed-prev").style.display = "none";
  msg("");
  syncKindUI();
}

function editTemplate(id) {
  const t = state.items.find(x => x.id === id);
  if (!t) return;
  state.current = id;
  fillForm(t);
  renderList();
}

function newTemplate() {
  state.current = null;
  fillForm(null);
  renderList();
}

async function load() {
  const cfg = await (await fetch("/api/prompts")).json();
  state.items = cfg.items || [];
  state.kinds = cfg.kinds || {};
  state.placeholders = cfg.placeholders || {};
  state.scenes = cfg.scenes || [];
  if (state.current && !state.items.some(t => t.id === state.current)) state.current = null;
  renderList();
  if (state.current) editTemplate(state.current);
}

async function save() {
  const body = {
    name: $("#ed-name").value.trim(),
    kind: $("#ed-kind").value,
    category: $("#ed-category").value.trim(),
    scene: $("#ed-scene").value,
    content: $("#ed-content").value,
    note: $("#ed-note").value.trim(),
  };
  if (!body.name) return msg("请填模板名", false);
  if (!body.content.trim()) return msg("模板内容不能为空", false);
  const url = state.current ? `/api/prompts/${state.current}` : "/api/prompts";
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

async function toggle() {
  const t = state.items.find(x => x.id === state.current);
  if (!t) return;
  const r = await fetch(`/api/prompts/${t.id}`, {
    method: "PUT",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({enabled: !t.enabled}),
  });
  if (!r.ok) return msg("操作失败", false);
  await load();
  msg(t.enabled ? "已停用（回退内置模板）" : "已启用");
}

async function del() {
  const t = state.items.find(x => x.id === state.current);
  if (!t) return;
  if (!confirm(`确定删除模板「${t.name}」？删除后回退内置模板。`)) return;
  const r = await fetch(`/api/prompts/${t.id}`, {method: "DELETE"});
  if (!r.ok) return msg("删除失败", false);
  state.current = null;
  await load();
  fillForm(null);
  msg("已删除");
}

async function preview() {
  const content = $("#ed-content").value;
  if (!content.trim()) return msg("先填模板内容", false);
  const r = await fetch("/api/prompts/preview", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({kind: $("#ed-kind").value, content}),
  });
  if (!r.ok) return msg("预览失败", false);
  const data = await r.json();
  $("#ed-prev").textContent = data.text;
  $("#ed-prev").style.display = "block";
  msg("预览用的是示例商品/需求，{xxx} 未替换说明占位符名写错了");
}

$("#flt-kind").addEventListener("change", renderList);
$("#ed-kind").addEventListener("change", syncKindUI);
$("#btn-new").addEventListener("click", newTemplate);
$("#btn-save").addEventListener("click", save);
$("#btn-preview").addEventListener("click", preview);
$("#btn-toggle").addEventListener("click", toggle);
$("#btn-del").addEventListener("click", del);
$("#btn-cancel").addEventListener("click", newTemplate);

(async () => {
  await loadSummary().catch(() => {});
  await load();
  fillForm(null);
  setInterval(() => loadSummary().catch(() => {}), 15000);
})();
