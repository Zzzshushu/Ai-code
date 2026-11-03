// 爆款元素看板：抽元素 -> 聚合看板 -> 原图适配性评估
function profile() {
  return $("#b-profile").value || "shoes";
}

// 价格区间：空就不传，后端当“不限”。价格未知的商品不参与筛选（不会被剔）。
function priceParams() {
  const min = $("#b-minprice").value.trim();
  const max = $("#b-maxprice").value.trim();
  const out = {};
  if (min) out.min_price = min;
  if (max) out.max_price = max;
  return out;
}

function boardParams() {
  return new URLSearchParams({
    limit: +$("#b-limit").value || 100,
    category: $("#b-category").value.trim(),
    profile: profile(),
    exclude_noise: $("#b-nonoise").checked ? "true" : "false",
    ...priceParams(),
  });
}

// 换模板时刷新「常用品类」预设（鞋类：女鞋/运动鞋…；奢侈品：奢侈品/轻奢女包…）
async function syncPresets() {
  const q = new URLSearchParams({profile: profile(), category: $("#b-category").value.trim()});
  const data = await (await fetch("/api/elements/catalog?" + q)).json();
  const words = data.keywords || [];
  $("#b-presets").innerHTML = words.map(w =>
    `<button class="mini" style="margin-right:6px" onclick="usePreset('${esc(w)}')">${esc(w)}</button>`
  ).join("");
}

async function usePreset(word) {
  $("#b-category").value = word;
  await syncPresets().catch(() => {});   // 品类变了，常用词按基础品类重算
  loadBoard();
  loadProducts();
}

async function loadBoard() {
  const board = await (await fetch("/api/elements/board?" + boardParams())).json();
  LAST_BOARD = board;
  const adv = (board.advice || []).map(t => `<div>· ${esc(t)}</div>`).join("");
  $("#summary").innerHTML = esc(board.summary || "") +
    (adv ? `<div style="margin-top:8px;padding-top:8px;border-top:1px dashed #fcd34d">` +
           `<b>建议关注</b>${adv}</div>` : "");
  const noise = board.skipped_noise ? ` · 已排除服务类 ${board.skipped_noise}` : "";
  const price = board.skipped_price ? ` · 价格剔除 ${board.skipped_price}` : "";
  const unknown = board.unknown_price ? ` · 价格未知 ${board.unknown_price}（未参与筛选）` : "";
  $("#b-count").textContent = `样本 ${board.sample} / 候选 ${board.candidates}${noise}${price}${unknown}`;
  renderDims(board);
}

const PALETTE = ["#2563eb", "#f59e0b", "#10b981", "#ef4444", "#8b5cf6", "#06b6d4", "#f43f5e"];

// 环形饼图：用 stroke-dasharray 画弧，避免手算路径。
// 只画前 6 个取值，其余合并成「其他」，否则小切片看不清也放不下图例。
function donut(values) {
  if (!values || !values.length) return "";
  const top = values.slice(0, 6);
  const rest = values.slice(6);
  const restCount = rest.reduce((a, v) => a + v.count, 0);
  if (restCount) top.push({value: `其他 ${rest.length} 项`, count: restCount, share: restCount / (values.reduce((a, v) => a + v.count, 0) || 1)});
  const total = top.reduce((a, v) => a + v.count, 0) || 1;
  const R = 26, C = 2 * Math.PI * R;
  let offset = 0;
  const arcs = top.map((v, i) => {
    const frac = v.count / total;
    const seg = `<circle r="${R}" cx="40" cy="40" fill="none" stroke="${PALETTE[i % PALETTE.length]}"
      stroke-width="15" stroke-dasharray="${(frac * C).toFixed(2)} ${C.toFixed(2)}"
      stroke-dashoffset="${(-offset * C).toFixed(2)}" transform="rotate(-90 40 40)"><title>${esc(v.value)} ${(frac * 100).toFixed(0)}%</title></circle>`;
    offset += frac;
    return seg;
  }).join("");
  const legend = top.map((v, i) =>
    `<div class="lg"><i style="background:${PALETTE[i % PALETTE.length]}"></i>${esc(v.value)} <b>${(v.count / total * 100).toFixed(0)}%</b></div>`).join("");
  return `<svg width="80" height="80" viewBox="0 0 80 80">${arcs}
      <text x="40" y="44" text-anchor="middle" font-size="11" fill="#667085">${total}款</text></svg>
    <div class="lgs">${legend}</div>`;
}

let LAST_BOARD = null;
function exportCSV() {
  const b = LAST_BOARD;
  if (!b) return alert("先刷新看板");
  const lines = [["维度", "取值", "款数", "占比", "置信度"]];
  (b.dimensions || []).forEach(d => (d.values || []).forEach(v =>
    lines.push([d.label, v.value, v.count, (v.share * 100).toFixed(1) + "%", (v.confidence * 100).toFixed(0) + "%"])));
  const head = `# ${b.profile_label || b.profile} / ${b.category || "全部"} / 样本 ${b.sample}
# ${b.summary || ""}
` +
    (b.advice || []).map(t => `# 建议：${t}`).join("\n") + "\n";
  const csv = head + lines.map(r => r.map(c => `"${String(c).replace(/"/g, '""')}"`).join(",")).join("\n");
  download(new Blob(["﻿" + csv], {type: "text/csv;charset=utf-8"}),
           `爆款元素_${b.profile}_${b.category || "all"}.csv`);
}
function exportJSON() {
  const b = LAST_BOARD;
  if (!b) return alert("先刷新看板");
  download(new Blob([JSON.stringify(b, null, 2)], {type: "application/json"}), `爆款元素_${b.profile}_${b.category || "all"}.json`);
}
function download(blob, name) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 3000);
}

function renderDims(board) {
  const host = $("#dims");
  if (!board.dimensions || !board.dimensions.length) {
    host.innerHTML = `<div class="thint">还没有元素数据，点「开始分析」。</div>`;
    return;
  }
  host.innerHTML = board.dimensions.map(dim => {
    const rows = dim.values.slice(0, 7).map((v, i) => {
      const exs = (v.examples || []).slice(0, 2).map(e => e.url
        ? `<img loading="lazy" src="${imgUrl(e.url)}" title="${esc(e.title || '')}"
             onerror="retryImg(this)" onclick="window.open('${e.url}','_blank')">` : "").join("");
      return `<div class="row-el">
        <div class="nm">${esc(v.value)}</div>
        <div class="bar${i === 0 ? " lead" : ""}">
          <i style="width:${Math.max(2, v.share * 100)}%"></i>
          <em>${(v.share * 100).toFixed(0)}% · ${v.count} 款 · 置信 ${(v.confidence * 100).toFixed(0)}%</em>
        </div>
        <div class="exs">${exs}</div>
      </div>`;
    }).join("");
    return `<div class="dim"><h3>${esc(dim.label)} <span>${esc(dim.key)}</span></h3>
      <div class="dimb"><div class="bars">${rows}</div><div class="pie">${donut(dim.values)}</div></div></div>`;
  }).join("");
}

async function startAnalyze() {
  $("#btn-analyze").disabled = true;
  $("#btn-pipeline").disabled = true;
  const r = await fetch("/api/elements/analyze", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({
      category: $("#b-category").value.trim() || null,
      limit: +$("#b-limit").value || 100,
      force: $("#b-force").checked,
      profile: profile(),
      exclude_noise: $("#b-nonoise").checked,
      ...priceParams(),
    }),
  });
  if (!r.ok) {
    alert((await r.json()).detail || "启动失败");
    $("#btn-analyze").disabled = false;
    $("#btn-pipeline").disabled = false;
    return;
  }
  pollStatus();
}

const PHASE_TEXT = {collecting: "采集商品中…", images: "下载图片中…", analyzing: "逐图抽取元素…"};

// 排序选项随数据源切换：目前只有京东联盟是榜单口径（sortType 1/2/3）
const SORT_OPTIONS = {
  jd_union: [
    ["1", "2 小时热销榜"],
    ["2", "高佣榜"],
    ["3", "24 小时热销榜"],
  ],
};

function syncSortOptions() {
  const src = $("#p-source").value;
  const opts = SORT_OPTIONS[src];
  $("#p-sort-label").style.display = opts ? "" : "none";
  if (!opts) return;
  $("#p-sort").innerHTML = opts.map(([v, label]) =>
    `<option value="${esc(v)}">${esc(label)}</option>`).join("");
}

async function startPipeline() {
  const r = await fetch("/api/elements/pipeline", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({
      source: $("#p-source").value,
      limit: +$("#p-limit").value || 100,
      category: $("#b-category").value.trim() || null,
      sort: $("#p-sort").value || "sales",
      profile: profile(),
      exclude_noise: $("#b-nonoise").checked,
      ...priceParams(),
    }),
  });
  if (!r.ok) {
    alert((await r.json()).detail || "启动失败");
    return;
  }
  $("#btn-analyze").disabled = true;
  $("#btn-pipeline").disabled = true;
  pollStatus();
}

async function stopRun() {
  const r = await fetch("/api/cancel", {method: "POST"});
  const data = await r.json().catch(() => ({}));
  const btn = $("#btn-stop");
  if (!data.ok) { alert(data.reason || "取消失败"); return; }
  btn.disabled = true;
  btn.textContent = "正在停止…";
  $("#prog-txt").textContent = "已请求停止：当前这一件做完就停，已下的图会保留。";
}

async function pollStatus() {
  $("#prog").style.display = "block";
  const timer = setInterval(async () => {
    const s = await (await fetch("/api/elements/status")).json();
    $("#btn-stop").disabled = !s.running;
    const pct = s.total ? Math.round((s.done / s.total) * 100) : 0;
    $("#prog i").style.width = pct + "%";
    const phase = PHASE_TEXT[s.phase] || "";
    let msg;
    if (s.running) {
      msg = phase
        ? (s.phase === "analyzing"
            ? `${phase} ${s.done}/${s.total}（${pct}%）· 新增 ${s.analyzed} · 跳过 ${s.skipped} · 失败 ${s.failed}${s.current ? " · " + s.current : ""}`
            : `${phase}${s.current ? " · " + s.current : ""}`)
        : `分析中 ${s.done}/${s.total}（${pct}%）…`;
    } else {
      const dp = s.dropped || {};
      const cut = (dp.dropped_price || dp.dropped_noise)
        ? `（筛掉：价格 ${dp.dropped_price || 0} · 服务类 ${dp.dropped_noise || 0}）` : "";
      msg = s.error ? `出错：${s.error}`
                    : `完成：采集 ${s.collected ?? 0} · 新增 ${s.analyzed} · 跳过 ${s.skipped} · 失败 ${s.failed}${cut}`;
    }
    $("#prog-txt").textContent = msg;
    if (!s.running) {
      clearInterval(timer);
      $("#btn-analyze").disabled = false;
      $("#btn-pipeline").disabled = false;
      if (!s.error) {
        await loadBoard();
        await loadProducts();
      }
    }
  }, 1500);
}

async function loadProducts() {
  const list = await (await fetch("/api/elements/products")).json();
  const sel = $("#s-product");
  const current = sel.value;
  sel.innerHTML = list.length
    ? list.map(p => `<option value="${p.id}">#${p.rank ?? "-"} ${esc((p.title || "").slice(0, 32))}</option>`).join("")
    : `<option value="">（还没有已分析商品）</option>`;
  if (current) sel.value = current;
}

async function evaluate() {
  const productId = $("#s-product").value;
  if (!productId) {
    alert("还没有已分析商品：先点「开始分析」，或到「原图」页跑一次采集");
    return;
  }
  $("#suit-out").innerHTML = `<div class="thint" style="margin-top:8px">评估中…（会调用一次多模态模型）</div>`;
  const params = new URLSearchParams({
    product_id: productId,
    limit: +$("#b-limit").value || 100,
    category: $("#b-category").value.trim(),
    profile: profile(),
    exclude_noise: $("#b-nonoise").checked ? "true" : "false",
    ...priceParams(),
  });
  if ($("#s-force").checked) params.set("force", "1");
  const r = await fetch("/api/elements/suitability?" + params);
  if (!r.ok) {
    $("#suit-out").innerHTML = `<div class="thint" style="margin-top:8px">失败：${esc((await r.json()).detail || "")}</div>`;
    return;
  }
  renderSuit(await r.json());
}

function renderSuit(data) {
  const items = (data.items || []).map(it => `
    <div class="suit-item">
      <div class="top">
        <span>${esc(it.label)} · <b>${esc(it.value)}</b></span>
        <span class="${it.fit ? "fit-yes" : "fit-no"}">${it.fit ? "适合" : "不建议"} ${it.score}</span>
      </div>
      <div class="thint">${esc(it.reason || "")}</div>
    </div>`).join("");
  $("#suit-out").innerHTML = `
    ${data.image_url ? `<img class="orig" src="${imgUrl(data.image_url)}" onerror="retryImg(this)">` : ""}
    <div class="kvs">原图：#${data.product?.rank ?? "-"} ${esc(data.product?.title || "")}</div>
    <div class="sumcard" style="margin:8px 0">${esc(data.overall || "")}${data.cached ? ` <span class="thint">（缓存）</span>` : ""}</div>
    ${items || `<div class="thint">没有返回可评估的元素，可点「重新评估」重试（返回空的原因见上方提示）。</div>`}`;
}

document.addEventListener("DOMContentLoaded", async () => {
  $("#btn-analyze").onclick = startAnalyze;
  $("#btn-pipeline").onclick = startPipeline;
  // 采集行的「奢侈品」勾选框：勾上就切奢侈品模板 + 价格门槛，不勾就回到鞋类
  const luxBox = $("#p-lux");
  const applyLux = (on) => {
    $("#b-profile").value = on ? "luxury" : "shoes";
    $("#b-minprice").value = on ? 1000 : "";
    syncPresets().catch(() => {});
    loadBoard();
  };
  luxBox.onchange = () => applyLux(luxBox.checked);
  $("#b-profile").addEventListener("change", () => {
    luxBox.checked = $("#b-profile").value === "luxury";
  });
  $("#btn-stop").onclick = stopRun;
  $("#btn-stop").disabled = true;
  $("#btn-refresh").onclick = loadBoard;
  $("#btn-csv").onclick = exportCSV;
  $("#btn-json").onclick = exportJSON;
  $("#btn-suit").onclick = evaluate;
  $("#p-source").addEventListener("change", syncSortOptions);
  syncSortOptions();
  // 换模板不动品类：奢侈品是「在当前品类上叠奢侈属性」，
  // 把女鞋改成「奢侈品」反而会搜出一堆包袋配饰。只重算常用词。
  $("#b-profile").addEventListener("change", async () => {
    // 模板自带默认价格下限（奢侈品 500，挡掉莆田平替）
    const cat = await (await fetch("/api/elements/catalog?profile=" + profile() +
                                   "&category=" + encodeURIComponent($("#b-category").value.trim()))).json();
    const meta = (cat.profiles || []).find(p => p.key === cat.profile) || {};
    $("#b-minprice").value = meta.min_price == null ? "" : meta.min_price;
    await syncPresets();
    loadBoard();
    loadProducts();
  });
  await syncPresets().catch(() => {});
  $("#b-category").addEventListener("change", () => { syncPresets(); loadBoard(); loadProducts(); });
  $("#b-nonoise").addEventListener("change", loadBoard);
  $("#b-minprice").addEventListener("change", loadBoard);
  $("#b-maxprice").addEventListener("change", loadBoard);
  loadSummary().catch(() => {});
  try {
    const s = await (await fetch("/api/elements/status")).json();
    if (s.running) {
      $("#btn-analyze").disabled = true;
      $("#btn-pipeline").disabled = true;
      pollStatus();
    } else if (s.finished_at) {
      $("#prog-txt").textContent = `上次完成：新增 ${s.analyzed} · 跳过 ${s.skipped} · 失败 ${s.failed}`;
    }
  } catch (e) { /* 忽略 */ }
  loadBoard();
  loadProducts();
});
