// 选品推荐页：今天先做哪几件 + 为什么（排序与门槛见 hotshot/recommend.py）
let LAST = null;

function qs() {
  const p = new URLSearchParams();
  if ($("#f-cat").value) p.set("category", $("#f-cat").value);
  if ($("#f-platform").value) p.set("platform", $("#f-platform").value);
  p.set("limit", Math.max(1, +$("#f-limit").value || 10));
  const raw = $("#f-minscore").value.trim();
  const min = Number(raw);
  if (raw !== "" && Number.isFinite(min) && min >= 0) p.set("min_score", min);
  if ($("#f-proxy").checked) p.set("include_proxy", "true");
  return p;
}

function commissionLine(rev) {
  const parts = [];
  if (rev.commission_yuan != null) parts.push(`单件佣金 ${money(rev.commission_yuan)}`);
  if (rev.rate_pct != null) parts.push(`佣金率 ${rev.rate_pct}%`);
  if (rev.scale_yuan != null) parts.push(`${rev.volume_basis} ${rev.volume} → 约 ${money(rev.scale_yuan)}`);
  if (rev.scale_is_proxy) parts.push("（代理口径：该源不返回销量）");
  return parts.join(" · ") || "该源没返回佣金字段";
}

function pickCard(entry, index) {
  const reasons = (entry.reasons || []).map(r => `<li>${esc(r)}</li>`).join("");
  const warns = (entry.warnings || []).map(w => `<div class="rcwarn">⚠ ${esc(w)}</div>`).join("");
  const link = entry.url
    ? `<a href="${esc(entry.url)}" target="_blank" rel="noopener">打开原商品页 ↗</a>`
    : `<span class="thint">该数据源没返回直链</span>`;
  return `<section class="pcard rcard">
    <div class="head">
      <p class="title"><span class="rank-no">${index}</span> ${esc(entry.title || "(无标题)")}
        <span class="tag score">选品分 ${entry.score}</span></p>
      <p class="meta">${esc(srcName(entry.platform))} · ${entry.price != null ? money(entry.price) : "价格-"}${entry.rank != null ? ` · 榜位 #${entry.rank}` : ""} · ${esc(entry.category || "-")}</p>
      <p class="meta">佣金：${esc(commissionLine(entry.revenue || {}))}</p>
    </div>
    <div class="rbody">
      <div class="why"><b>为什么推荐</b><ul>${reasons || "<li>（没有分项明细，先点右侧「重算选品分」补齐）</li>"}</ul></div>
      ${warns}
      <p class="meta">${link}</p>
    </div>
  </section>`;
}

// 落选的：过了门槛但没进前 N，分差就是「换下一件」的代价
function droppedHtml(rows) {
  if (!rows || !rows.length) return "";
  const list = rows.map(r => `<li>${esc(r.title || "")}
      <span class="thint">选品分 ${r.score}${r.gap_to_cut != null ? ` · 差 ${r.gap_to_cut} 分` : ""}</span></li>`).join("");
  return `<details class="rcfold"><summary>落选但可用 ${rows.length} 件（按分排，差多少分一目了然）</summary><ul>${list}</ul></details>`;
}

// 被硬门槛挡掉的：每条都带原因，这才是「为什么没推它」的答案
function excludedHtml(rows, labels) {
  if (!rows || !rows.length) return "";
  const counts = {};
  rows.forEach(r => { counts[r.reason] = (counts[r.reason] || 0) + 1; });
  const summary = Object.keys(counts).map(code => `${counts[code]} 件：${labels[code] || code}`).join("；");
  const list = rows.map(r => `<li><b>${esc(labels[r.reason] || r.reason)}</b> — ${esc(r.title || "")}
      <span class="thint">${r.score != null ? `选品分 ${r.score}` : "没有选品分"}</span></li>`).join("");
  return `<details class="rcfold"><summary>被换下 ${rows.length} 件 —— ${esc(summary)}</summary><ul>${list}</ul></details>`;
}

function groupHtml(group, labels) {
  const items = group.items.length
    ? `<div class="grid">${group.items.map((e, i) => pickCard(e, i + 1)).join("")}</div>`
    : `<div class="empty">这一组的 ${group.candidates} 件候选全被换下，原因见下面那张折叠表。</div>`;
  return `<h2 class="gtitle">${esc(srcName(group.platform))} · ${esc(group.category || "未分类")}
      <span class="gcount">候选 ${group.candidates} 件 → 推荐 ${group.kept} 件</span></h2>
    ${items}${droppedHtml(group.dropped)}${excludedHtml(group.excluded, labels)}`;
}

async function loadRecs() {
  const data = await (await fetch("/api/recommendations?" + qs())).json();
  if (!data || !data.groups) return;
  LAST = data;
  const total = data.groups.reduce((sum, g) => sum + g.kept, 0);
  $("#p-count").textContent = `${data.groups.length} 组 · 共推荐 ${total} 件`;
  $("#notes").innerHTML = (data.notes || []).map(n => `<div class="note-banner">${esc(n)}</div>`).join("");
  $("#recs").innerHTML = data.groups.length
    ? data.groups.map(g => groupHtml(g, data.excluded_labels || {})).join("")
    : `<div class="empty">还没有候选：先在「原图」页跑一轮采集，或放宽上面的平台/品类筛选。</div>`;
  renderExclHelp(data.excluded_labels || {});
}

// 右侧「被换下的都是什么」：把本页用到的硬门槛逐条列出来，免得理由看不懂
function renderExclHelp(labels) {
  const order = ["unscored", "no_commission", "scale_too_small", "proxy_volume",
                 "below_floor", "no_selling_points"];
  $("#excl-help").innerHTML = order.filter(code => labels[code])
    .map(code => `<div class="kv"><b>${esc(code)}</b> — ${esc(labels[code])}</div>`).join("");
  const counts = {};
  (LAST ? LAST.groups : []).forEach(g => {
    Object.keys(g.excluded_counts || {}).forEach(code => {
      counts[code] = (counts[code] || 0) + g.excluded_counts[code];
    });
  });
  const hit = Object.keys(counts).map(code => `${code} ${counts[code]} 件`).join(" · ");
  $("#excl-help").innerHTML += `<div class="kv" style="margin-top:8px">本次命中：${esc(hit || "无")}</div>`;
}

// 算式与真实分布：权重/阈值全部来自 /api/selection/distribution，不在前端硬编码
async function loadFormula() {
  const d = await (await fetch("/api/selection/distribution")).json();
  const w = d.weights || {};
  const range = d.scale_range || [];
  $("#formula").innerHTML = `
    <div class="kv"><b>选品分 = 100 × Σ(权重 × 因子分) ÷ Σ(权重) × 竞品密度折扣</b></div>
    <table>
      <thead><tr><th>因子</th><th>权重</th><th>输入与满档线</th></tr></thead>
      <tbody>
        <tr><td>佣金规模</td><td class="num">${w.scale ?? "-"}</td>
            <td>单件佣金 × 销量代理；< ¥${range[0] ?? "-"} 记 0 分，≥ ¥${range[1] ?? "-"} 记满分（log 饱和）</td></tr>
        <tr><td>佣金率</td><td class="num">${w.rate ?? "-"}</td>
            <td>归一化佣金率；0% 记 0 分，≥ ${d.rate_ceil ?? "-"}% 记满分</td></tr>
        <tr><td>卖点丰富度</td><td class="num">${w.points ?? "-"}</td>
            <td>视觉模型数出的卖点条数；${d.points_full ?? "-"} 条记满分</td></tr>
      </tbody>
    </table>
    <div class="thint">竞品密度折扣 = 1 ÷ (1 + log10(同价位竞品数))：同平台同品类、价格 ±${d.band_pct ?? "-"}% 内的候选越多整分越低（1 件 ×1.0，10 件 ×0.5）。缺数据的因子会被剔除、权重按比例摊回其余因子——数据缺失不等于货不好。</div>`;
  renderDist(d);
}

async function renderDist() {
  const el = $("#dist");
  let d;
  try {
    const raw = $("#f-minscore").value.trim();
    const cut = Number(raw);
    const query = raw !== "" && Number.isFinite(cut) ? `?threshold=${cut}` : "";
    d = await (await fetch("/api/selection/distribution" + query)).json();
  } catch (err) {
    el.textContent = "";
    return;
  }
  if (!d.total) {
    el.textContent = "库里还没有商品，先跑一轮采集。";
    return;
  }
  const parts = [`共 ${d.total} 件（已打分 ${d.scored}、未打分 ${d.unscored}）`];
  if (d.median != null) parts.push(`中位 ${d.median} / 最高 ${d.max}`);
  if (d.threshold) {
    parts.push(d.threshold.value <= 0
      ? "门槛 0 = 不筛"
      : `门槛 ${d.threshold.value} 保留 ${d.threshold.kept}/${d.threshold.total} 件`);
  }
  el.textContent = parts.join("｜");
}

async function rescore() {
  const btn = $("#btn-rescore");
  btn.disabled = true;
  btn.textContent = "重算中…";
  try {
    const r = await (await fetch("/api/selection/rescore", {method: "POST"})).json();
    await loadRecs();
    await loadFormula();
    alert(`选品分已重算：看 ${r.scored} 件，${r.changed} 件分数有变化。`);
  } finally {
    btn.disabled = false;
    btn.textContent = "重算选品分";
  }
}

["f-platform", "f-cat", "f-limit", "f-proxy"].forEach(id =>
  $("#" + id).addEventListener("change", loadRecs));
$("#f-minscore").addEventListener("change", () => { loadRecs(); renderDist(); });
$("#btn-refresh").addEventListener("click", loadRecs);
$("#btn-rescore").addEventListener("click", rescore);

(async function boot() {
  await loadSummary();
  const [plats, cats] = await Promise.all([
    (await fetch("/api/platforms")).json().catch(() => []),
    (await fetch("/api/categories")).json().catch(() => []),
  ]);
  $("#f-platform").innerHTML = `<option value="">全部平台</option>` +
    plats.map(p => `<option value="${esc(p.name)}">${esc(srcName(p.name))}（${p.count}）</option>`).join("");
  $("#f-cat").innerHTML = `<option value="">全部品类</option>` +
    cats.map(c => `<option value="${esc(c.category)}">${esc(c.category)}（${c.count}）</option>`).join("");
  // 只有一组候选时才谈得上「今天推哪几件」：库里有几个平台就先选上一个，省一次手动点击。
  if (plats.length === 1) $("#f-platform").value = plats[0].name;
  await Promise.all([loadRecs(), loadFormula()]);
})();
