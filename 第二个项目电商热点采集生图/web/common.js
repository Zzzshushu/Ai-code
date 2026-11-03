// HotShot 工作台共享工具
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
const money = v => "¥" + (Number(v ?? 0)).toFixed(2);
const SRC_NAMES = {csv: "商品清单", dangdang: "当当", jd_union: "京东联盟", taobao_union: "淘宝客", pdd_union: "多多进宝", selenium: "浏览器采集", web: "站点采集", union: "联盟API"};
const srcName = pl => SRC_NAMES[pl] || pl;

function imgUrl(u, ver) {
  u = u || "";
  return u + (u.includes("?") ? "&" : "?") + "v=" + encodeURIComponent(ver || Date.now());
}

function retryImg(el) {
  const tries = +(el.dataset.try || 0);
  if (tries < 3) {
    el.dataset.try = tries + 1;
    const base = el.src.split("?")[0] || el.src;
    el.src = base + (base.includes("?") ? "&" : "?") + "t=" + Date.now();
  }
}

const shortSrc = s => {
  if (!s) return "-";
  let v = String(s).replace(/^https?:\/\//, "");
  return v.length > 40 ? v.slice(0, 40) + "…" : v;
};

function badge(label, value, cls="") {
  return `<span class="badge">${label} <b class="${cls}">${value}</b></span>`;
}

async function loadSummary() {
  const s = await (await fetch("/api/summary")).json();
  const over = (s.daily_limit && s.today_count >= s.daily_limit)
            || (s.daily_cost_limit && s.today_cost >= s.daily_cost_limit);
  $("#badges").innerHTML =
    badge("商品", s.products) + badge("图片", s.images) +
    badge("产物", s.assets) +
    badge("通过", s.asset_ok) + badge("拦截", s.asset_blocked) +
    badge("总花费", money(s.total_cost), "money") +
    badge("今日", `${s.today_count}/${s.daily_limit} 张 · ${money(s.today_cost)}`, over ? "warn" : "") +
    (s.breaker === "open" ? badge("熔断", "已暂停生图", "danger") : "") +
    (s.alerts_unacknowledged ? badge("告警", s.alerts_unacknowledged, "warn") : "") +
    (s.running ? badge("运行中", s.stage || "…", "run") : "");
  return s;
}

function zoom(el, label, promptText) {
  const img = $("#lb-img");
  img.src = el.src;
  $("#lb-meta").textContent = label || "";
  const pre = $("#lb-prompt");
  if (promptText || (el.dataset && el.dataset.prompt)) {
    pre.style.display = "block";
    pre.textContent = promptText || el.dataset.prompt || "";
  } else {
    pre.style.display = "none";
  }
  $("#lightbox").style.display = "flex";
}

function hideLightbox() {
  $("#lightbox").style.display = "none";
}

async function pickAsset(id, onDone) {
  const el = document.getElementById("asset-" + id);
  const next = el && el.dataset.pick == 1 ? 0 : 1;
  const r = await fetch("/api/asset/" + id + "/pick", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({pick: next}),
  });
  if (!r.ok) return false;
  if (onDone) onDone(next);
  return next;
}
