// 热度曲线页：拉 /api/trend/curves，用原生 SVG 画价格线与销量榜位次线。
const T = {};

function msg(text) {
  $("#list").innerHTML = text ? `<div class="empty">${esc(text)}</div>` : "";
}

function series(points, key) {
  return points.map((p, i) => [i, p[key]]).filter(x => x[1] != null);
}

function lineChart(points, key, {color = "#2563eb", invert = false, fmt = v => v} = {}) {
  const idx = series(points, key);
  if (idx.length < 2) return `<div class="mini-note">数据不足（需两轮以上快照）</div>`;
  const w = 340, h = 96, pad = 10;
  const vals = idx.map(x => x[1]);
  const min = Math.min(...vals), max = Math.max(...vals);
  const span = (max - min) || 1;
  const pts = idx.map(([i, v]) => {
    const ratio = (v - min) / span;
    return [
      pad + (i / (points.length - 1 || 1)) * (w - 2 * pad),
      pad + (invert ? ratio : 1 - ratio) * (h - 2 * pad),
    ];
  });
  const path = pts.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const dots = pts.map(([x, y]) => `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="2.6" fill="${color}"/>`).join("");
  return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">
    <polyline points="${path}" fill="none" stroke="${color}" stroke-width="2"/>
    ${dots}
    <text x="${w - pad}" y="11" text-anchor="end" font-size="9" fill="#98a2b3">${esc(fmt(max))}</text>
    <text x="${pad}" y="${h - 3}" font-size="9" fill="#98a2b3">${esc(fmt(min))}</text>
  </svg>`;
}

function render(data) {
  const items = data.items || [];
  $("#summary").innerHTML = `
    <div class="stat">样本商品<b>${items.length}</b></div>
    <div class="stat">有升温信号<b>${data.fired || 0}</b></div>
    <div class="stat">位次门槛<b>↑${data.min_rank_gain || 3}</b></div>
    <div class="stat">快照轮次要求<b>≥${data.min_points || 2}</b></div>`;
  if (!items.length) return msg("还没有快照数据，先去「定时任务」跑一次热度快照");
  $("#list").innerHTML = items.map(item => {
    const pts = item.points || [];
    const last = pts[pts.length - 1] || {};
    const fire = item.fire && item.fire.at ? item.fire : null;
    const reasons = fire && fire.reasons.length ? fire.reasons.join("；") : "";
    const rankNote = pts.some(p => p.rank != null) ? "" : "（本轮未记录位次）";
    return `<div class="tcard">
      <div class="ttl">${esc(item.title || "未命名商品")}${fire ? `<span class="badge-fire">🔥 ${esc(fmtShort(fire.at))}</span>` : ""}</div>
      <div class="meta">${esc(item.shop || "")} · 估价 ¥${last.price != null ? last.price : "-"} · 榜位 ${last.rank != null ? last.rank : "-"} · ${esc(fmtShort(item.latest_at))}</div>
      ${reasons ? `<div class="reason">升温理由：${esc(reasons)}</div>` : ""}
      <div class="charts">
        <div class="chart"><h4>价格曲线</h4>${lineChart(pts, "price", {color: "#dc2626", fmt: v => "¥" + v})}</div>
        <div class="chart"><h4>销量榜位次（越靠上越热）${esc(rankNote)}</h4>${lineChart(pts, "rank", {color: "#2563eb", invert: true, fmt: v => "#" + v})}</div>
      </div>
    </div>`;
  }).join("");
}

function fmtShort(iso) {
  if (!iso) return "-";
  const d = new Date(iso);
  if (isNaN(d)) return String(iso).slice(0, 16);
  const p = n => String(n).padStart(2, "0");
  return `${d.getMonth() + 1}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

async function load() {
  const category = $("#t-category").value.trim() || "女鞋";
  const limit = parseInt($("#t-limit").value, 10) || 60;
  const r = await fetch(`/api/trend/curves?category=${encodeURIComponent(category)}&limit=${limit}`);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) return msg(data.detail || "加载失败");
  render(data);
}

$("#btn-load").addEventListener("click", load);
(async () => {
  await loadSummary().catch(() => {});
  await load();
})();
