// 产图模块：跨商品浏览 / 筛选 / 挑选 / 人工审核 / 导出
let ASSETS = [];
let FILT = {status: "", review: "", scene: "", picked: false, q: ""};

const REVIEW_LABEL = {pending: "待审", approved: "已通过", rejected: "已驳回"};

async function loadGen() {
  ASSETS = await (await fetch("/api/assets?limit=500")).json();
  renderScenes();
  render();
}

function renderScenes() {
  const scenes = new Set();
  for (const a of ASSETS) if (a.scene_label) scenes.add(a.scene_label);
  const sel = $("#flt-scene");
  const cur = sel.value;
  sel.innerHTML = `<option value="">全部</option>` +
    [...scenes].sort().map(s => `<option value="${esc(s)}">${esc(s)}</option>`).join("");
  sel.value = cur;
}

function filtered() {
  let items = ASSETS.slice();
  if (FILT.status) items = items.filter(a => a.status === FILT.status);
  if (FILT.review) items = items.filter(a => (a.review_status || "pending") === FILT.review);
  if (FILT.scene) items = items.filter(a => a.scene_label === FILT.scene);
  if (FILT.picked) items = items.filter(a => a.pick);
  if (FILT.q) {
    const q = FILT.q.toLowerCase();
    items = items.filter(a => (a.product?.title || "").toLowerCase().includes(q));
  }
  return items;
}

function render() {
  const items = filtered();
  $("#gallery").innerHTML = items.map(card).join("") ||
    `<div class="empty">还没有产物，先在「原图」页跑一轮管线。</div>`;
  $("#flt-count").textContent = `共 ${items.length} 张`;
  const approved = items.filter(a => (a.review_status || "pending") === "approved").length;
  $("#flt-approved").textContent = `已通过 ${approved}`;
}

function card(a) {
  const p = a.product || {};
  const status = a.status || "pending";
  const review = a.review_status || "pending";
  const q = a.quality_score != null ? `质量 ${a.quality_score}` : "-";
  const cost = a.cost != null ? money(a.cost) : "";
  const variant = a.variant === "default" ? "默认构图" : esc(a.variant || "");
  return `<div class="gcard${a.pick ? " picked" : ""}" id="asset-${a.id}" data-pick="${a.pick || 0}">
    ${a.url
      ? `<img src="${imgUrl(a.thumb_url || a.url, a.id)}" loading="lazy" onclick="openAsset(${a.id})" onerror="retryImg(this)">`
      : `<div class="note">${esc(a.error || "无产物")}</div>`}
    <div class="body">
      <div class="pt">#${p.rank ?? "-"} ${esc(p.title || "")}</div>
      <div class="meta">
        <span class="tag ${status}">${status}</span>
        <span class="tag review-${review}">${REVIEW_LABEL[review] || review}</span>
        <span class="tag v">${variant}</span>
        <span>${esc(a.scene_label || a.scene || "")}</span>
      </div>
      <div class="meta"><span>${q}</span><span>${cost}</span><span>${esc(a.model || "")}</span></div>
      <div class="actions">
        <button class="pick${a.pick ? " on" : ""}" onclick="pickAsset(${a.id}, loadGen)">${a.pick ? "★ 已选" : "☆ 挑选"}</button>
        <span class="rev">
          <button class="mini ok${review === "approved" ? " on" : ""}" title="审核通过" onclick="reviewAsset(${a.id}, 'approve')">✓</button>
          <button class="mini no${review === "rejected" ? " on" : ""}" title="驳回" onclick="reviewAsset(${a.id}, 'reject')">✕</button>
          <a class="mini" title="下载单张" href="/api/assets/${a.id}/download">⤓</a>
        </span>
      </div>
      ${a.review_note ? `<div class="note-inline">${esc(a.review_note)}</div>` : ""}
    </div>
  </div>`;
}

async function reviewAsset(id, action) {
  let note = null;
  if (action === "reject") note = window.prompt("驳回原因（可留空）：", "") ?? null;
  if (action === "reject" && note === null) return;
  const r = await fetch(`/api/assets/${id}/review`, {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({action, note}),
  });
  if (!r.ok) { alert("审核失败：" + (await r.text())); return; }
  await loadGen();
}

async function exportZip() {
  const items = filtered();
  if (!items.length) { alert("当前筛选下没有可导出的产物"); return; }
  const body = {ids: items.map(a => a.id)};
  // 未按审核状态筛选时，默认只导出已审核通过的
  body.review_status = FILT.review ? "all" : "approved";
  const r = await fetch("/api/assets/export", {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  });
  if (!r.ok) { alert("导出失败：" + (await r.text())); return; }
  const data = await r.json();
  const a = document.createElement("a");
  a.href = data.url;
  a.download = data.file.split("/").pop();
  document.body.appendChild(a);
  a.click();
  a.remove();
  $("#export-info").textContent = `已导出 ${data.count} 张 → ${data.file}`;
}

function openAsset(id) {
  const a = ASSETS.find(x => x.id === id);
  if (!a || !a.url) return;
  const img = new Image();
  img.src = imgUrl(a.url, Date.now());
  const p = a.product || {};
  zoom(img, `${a.scene_label || a.scene || ""} · ${a.model || ""} · ${p.title || ""}`, a.prompt || "");
}

document.addEventListener("DOMContentLoaded", () => {
  loadGen();
  loadSummary();
  $("#flt-status").addEventListener("change", e => { FILT.status = e.target.value; render(); });
  $("#flt-review").addEventListener("change", e => { FILT.review = e.target.value; render(); });
  $("#flt-scene").addEventListener("change", e => { FILT.scene = e.target.value; render(); });
  $("#flt-picked").addEventListener("change", e => { FILT.picked = e.target.checked; render(); });
  $("#flt-q").addEventListener("input", e => { FILT.q = e.target.value.trim(); render(); });
  $("#btn-export").addEventListener("click", exportZip);
  setInterval(async () => {
    const s = await (await fetch("/api/summary")).json();
    if (s.running) loadGen();
  }, 8000);
});
