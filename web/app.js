const state = { data: null, explorer: "" };

const fmt = (v, decimals = 6) => {
  if (v === undefined || v === null) return "—";
  const n = Number(v) / 10 ** decimals;
  return n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
};

const short = (a) => (a ? `${a.slice(0, 6)}…${a.slice(-4)}` : "—");

function link(hash) {
  if (!state.explorer) return `<code>${short(hash)}</code>`;
  return `<a href="${state.explorer}/tx/${hash}" target="_blank" rel="noreferrer"><code>${short(hash)}</code></a>`;
}

function sessionCard(s) {
  const windowPct = Math.min(100, (s.windowSpent / s.windowCap) * 100);
  const totalPct = Math.min(100, (s.totalSpent / s.totalCap) * 100);
  const state_ = s.active ? (s.parent ? "delegated" : "active") : "revoked";
  return `
    <div class="card session ${s.active ? "" : "off"}">
      <div class="row">
        <h3>Session ${s.id}</h3>
        <span class="pill ${state_}">${state_}</span>
      </div>
      <p class="muted">key <code>${short(s.key)}</code>${s.parent ? ` · parent ${s.parent}` : ""}</p>
      <div class="bar"><span style="width:${windowPct}%"></span></div>
      <p class="small">window ${fmt(s.windowSpent)} / ${fmt(s.windowCap)} tUSD8</p>
      <div class="bar total"><span style="width:${totalPct}%"></span></div>
      <p class="small">lifetime ${fmt(s.totalSpent)} / ${fmt(s.totalCap)} tUSD8</p>
      <p class="small muted">per charge ${fmt(s.perChargeCap)} tUSD8 · expires ${new Date(
        s.expiresAt * 1000
      ).toLocaleString()}</p>
    </div>`;
}

function resourceCard(r) {
  return `
    <div class="card resource">
      <h3>${r.title}</h3>
      <p class="muted">${r.summary}</p>
      <p class="price">${fmt(r.price)} tUSD8 <span class="muted">/ call</span></p>
      <p class="muted small"><code>${r.path}</code></p>
      <div class="row gap">
        <button data-agent="a" data-resource="${r.path}">Agent A buys</button>
        <button class="ghost" data-agent="b" data-resource="${r.path}">Agent B buys</button>
      </div>
    </div>`;
}

function render() {
  const d = state.data;
  if (!d) return;
  state.explorer = d.explorer || "";
  document.getElementById("net").textContent = `${d.network} · chain ${d.chainId}`;
  document.getElementById("balance").textContent = `${fmt(d.balance)} tUSD8`;
  document.getElementById("tabaddr").innerHTML = `<code>${d.tab}</code>`;
  document.getElementById("merchant").textContent = `${fmt(d.merchantBalance)} tUSD8`;
  document.getElementById("merchantaddr").innerHTML = `<code>${d.merchant}</code>`;
  document.getElementById("chargecount").textContent = String(d.receipts.length);

  document.getElementById("sessions").innerHTML = d.sessions.map(sessionCard).join("");
  document.getElementById("resources").innerHTML = d.resources.map(resourceCard).join("");

  const tbody = document.querySelector("#receipts tbody");
  tbody.innerHTML = d.receipts
    .slice()
    .reverse()
    .map(
      (r) => `<tr>
        <td>${r.sessionId}</td>
        <td>${fmt(r.amount)} tUSD8</td>
        <td><code>${short(r.orderId)}</code></td>
        <td>${link(r.txHash)}</td>
      </tr>`
    )
    .join("");

  const controls = document.getElementById("controls");
  controls.classList.toggle("hidden", !d.demoMode);
  document.getElementById("controlnote").textContent = d.demoMode
    ? "the owner key lives on this local demo server only"
    : "";

  document.querySelectorAll("button[data-resource]").forEach((b) => {
    b.onclick = () => buy(b.dataset.agent, b.dataset.resource);
  });
}

function logTitle(text) {
  const el = document.getElementById("log");
  el.innerHTML = "";
  const h = document.createElement("p");
  h.className = "logtitle";
  h.textContent = text;
  el.appendChild(h);
}

function logSteps(steps, reason) {
  const el = document.getElementById("log");
  steps.forEach((s) => {
    const p = document.createElement("p");
    p.className = s.ok ? "step" : "step bad";
    p.innerHTML = `<span class="n">${s.n}</span><b>${s.action}</b> ${s.detail}`;
    el.appendChild(p);
  });
  if (reason) {
    const p = document.createElement("p");
    p.className = "reason";
    p.textContent = `refused: ${reason}`;
    el.appendChild(p);
  }
}

async function buy(agent, resource) {
  logTitle(`agent ${agent.toUpperCase()} → ${resource}`);
  const resp = await fetch(`/demo/buy?agent=${encodeURIComponent(agent)}&resource=${encodeURIComponent(resource)}`);
  const body = await resp.json();
  logSteps(body.steps || [], body.reason);
  await refresh();
}

async function act(kind, payload) {
  const resp = await fetch(`/demo/${kind}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = await resp.json();
  logTitle(`${kind}: ${resp.status}`);
  const p = document.createElement("p");
  p.className = "step";
  p.textContent = JSON.stringify(body);
  document.getElementById("log").appendChild(p);
  await refresh();
}

async function refresh() {
  try {
    const resp = await fetch("/api/state");
    state.data = await resp.json();
    render();
  } catch (err) {
    document.getElementById("net").textContent = `offline: ${err}`;
  }
}

document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("revoke").onclick = () => act("revoke", { sessionId: 1 });
  document.getElementById("withdraw").onclick = () => act("withdraw", { amount: 1000000 });
  refresh();
  setInterval(refresh, 8000);
});
