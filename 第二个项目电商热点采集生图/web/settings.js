// 设置页：数据源暂停/恢复 + 默认值 + 预算限流 + 敏感词
const state = {sources: [], scenes: [], models: [], cfg: {}};

function msg(text, ok = true) {
  const el = $("#se-msg");
  el.textContent = text || "";
  el.style.color = ok ? "#047857" : "#b91c1c";
}

function renderSources() {
  const rows = state.sources.map(s => {
    const stateTag = !s.available && !s.paused
      ? `<span class="tag failed">未配置</span>`
      : s.paused
        ? `<span class="tag blocked">已暂停${s.manual === false ? "（风控自动）" : ""}</span>`
        : `<span class="tag ok">可用</span>`;
    const reason = s.paused ? esc(s.pause_reason || "人工停用") : esc(s.reason || "");
    const btn = s.paused
      ? `<button class="mini ok" onclick="switchSource('${esc(s.name)}','resume')">恢复</button>`
      : `<button class="mini no" onclick="switchSource('${esc(s.name)}','pause')">暂停</button>`;
    return `<div class="alert-item level-info">
      <span><b>${esc(srcName(s.name))}</b>（${esc(s.name)}）${stateTag}
      ${reason ? `<span class="thint">${reason}</span>` : ""}</span>${btn}</div>`;
  }).join("");
  $("#sources").innerHTML = rows || `<div class="empty">没有可用数据源</div>`;
}

async function renderCrawler() {
  const el = $("#crawler-status");
  try {
    const s = await (await fetch("/api/crawler/status")).json();
    const parts = [
      `UA 池 ${s.user_agents} 个${s.ua_fixed ? "（已固定）" : "（随机轮换）"}`,
      s.proxies_configured ? `代理池 ${s.proxies}/${s.proxies_configured} 可用` : "代理池未配置（直连）",
      `限速 ${Number(s.min_interval).toFixed(1)}s + 抖动 ${Number(s.jitter).toFixed(1)}s`,
      `robots 校验${s.respect_robots ? "开" : "关"}`,
      s.cookies ? "Cookie 已配置" : "Cookie 未配置",
    ];
    let text = `爬虫层：${parts.join("｜")}`;
    const blocks = s.recent_blocks || [];
    if (blocks.length) text += `｜最近风控：${esc(blocks[blocks.length - 1].reason)}`;
    el.textContent = text;
  } catch (err) {
    el.textContent = "";
  }
}

async function switchSource(name, action) {
  if (action === "pause" && !confirm(`暂停数据源「${srcName(name)}」？暂停后运行管线会拒绝该源，可随时恢复。`)) return;
  const r = await fetch("/pipeline/platforms", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({name, action}),
  });
  if (!r.ok) return msg("操作失败", false);
  await load();
  msg(action === "pause" ? "已暂停" : "已恢复");
}

function fillForm() {
  const c = state.cfg;
  $("#se-default_source").innerHTML = state.sources.map(s =>
    `<option value="${esc(s.name)}" ${s.name === c.default_source ? "selected" : ""}>${esc(srcName(s.name))}</option>`).join("");
  $("#se-default_model").innerHTML = [`<option value="">用 .env 默认（${esc(c.image_model || "")})</option>`]
    .concat(state.models.map(m => `<option value="${esc(m.model)}" ${m.model === c.default_model ? "selected" : ""}>${esc(m.model)} ¥${Number(m.price).toFixed(2)}</option>`))
    .join("");
  $("#se-default_category").value = c.default_category || "";
  $("#se-default_limit").value = c.default_limit ?? 3;
  $("#se-default_variants").value = c.default_variants ?? 2;
  $("#se-auto_scene").checked = c.auto_scene !== false;
  $("#se-scenes").innerHTML = state.scenes.map(s =>
    `<label><input type="checkbox" value="${esc(s.key)}" ${(c.default_scenes || []).includes(s.key) ? "checked" : ""}> ${esc(s.label)}</label>`).join("");
  $("#se-daily_limit").value = c.daily_limit ?? 200;
  $("#se-daily_cost_limit").value = c.daily_cost_limit ?? 30;
  $("#se-image_qps").value = c.image_qps ?? 1.0;
  $("#se-breaker_threshold").value = c.breaker_threshold ?? 3;
  $("#se-min_match_score").value = c.min_match_score ?? 0;
  $("#se-sensitive_words").value = (c.sensitive_words || []).join("\n");
  $("#se-words-hint").textContent = `内置违禁词 ${c.builtin_sensitive_count || 0} 个已自动生效，这里只填额外要拦的词。`;
}

// 选品分分布 + 阈值预览：阈值「设多少合适」只能看实际分布回答，
// 否则又回到「盲设一个数，跑完发现一件都没生」。
let distTimer = null;

async function renderScoreDist() {
  const el = $("#se-score-dist");
  if (!el) return;
  const raw = ($("#se-min_match_score").value || "").trim();
  // 只把能解析成数字的值发给接口：threshold 是 float，传非数字会 422
  const cut = Number(raw);
  const query = raw === "" || !Number.isFinite(cut) ? "" : `?threshold=${cut}`;
  let d;
  try {
    d = await (await fetch("/api/selection/distribution" + query)).json();
  } catch (err) {
    el.textContent = "";
    return;
  }
  if (!d.total) {
    el.textContent = "库里还没有商品，先跑一轮采集再来定阈值。";
    return;
  }
  const parts = [`共 ${d.total} 件商品（已打分 ${d.scored}、未打分 ${d.unscored}）`];
  if (d.median != null) parts.push(`分数 最低 ${d.min} / 中位 ${d.median} / 最高 ${d.max}`);
  if (d.threshold) {
    const t = d.threshold;
    parts.push(t.value <= 0
      ? "当前阈值 0 = 不筛，全部商品都会进生图"
      : `当前阈值 ${t.value} 会保留 ${t.kept}/${t.total} 件（${Math.round(t.ratio * 100)}%）`);
    if (t.value > 0 && d.unscored > 0) parts.push(`其中 ${d.unscored} 件还没打分，会被一并跳过`);
  }
  el.textContent = parts.join("｜");
}

async function load() {
  const cfg = await (await fetch("/api/settings")).json();
  state.cfg = cfg;
  state.sources = cfg.sources || [];
  state.scenes = cfg.scenes || [];
  state.models = cfg.models || [];
  renderSources();
  renderCrawler();
  fillForm();
  renderScoreDist();
}

const num = id => {
  const raw = $(id).value.trim();
  return raw === "" ? null : Number(raw);
};

async function save() {
  const body = {
    default_source: $("#se-default_source").value,
    default_category: $("#se-default_category").value.trim(),
    default_limit: num("#se-default_limit"),
    default_model: $("#se-default_model").value,
    default_variants: num("#se-default_variants"),
    auto_scene: $("#se-auto_scene").checked,
    default_scenes: [...document.querySelectorAll("#se-scenes input:checked")].map(i => i.value),
    daily_limit: num("#se-daily_limit"),
    daily_cost_limit: num("#se-daily_cost_limit"),
    image_qps: num("#se-image_qps"),
    breaker_threshold: num("#se-breaker_threshold"),
    min_match_score: num("#se-min_match_score"),
    sensitive_words: $("#se-sensitive_words").value.split("\n").map(s => s.trim()).filter(Boolean),
  };
  Object.keys(body).forEach(k => { if (body[k] === null) delete body[k]; });
  const r = await fetch("/api/settings", {
    method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) return msg(data.detail || "保存失败", false);
  await load();
  msg(`已保存 ${ (data.updated || []).length } 项，下一次运行生效`);
}

$("#btn-save").addEventListener("click", save);
$("#btn-reload").addEventListener("click", () => { load(); msg("已还原为当前保存值"); });
$("#se-min_match_score").addEventListener("input", () => {
  clearTimeout(distTimer);
  distTimer = setTimeout(renderScoreDist, 300);
});

(async () => {
  await loadSummary().catch(() => {});
  await load();
})();
