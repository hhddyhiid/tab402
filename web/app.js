(() => {
  "use strict";

  const POLL_MS = 8000;
  const STAGES = [["challenge", "Challenge"], ["policy", "Policy check"], ["sign", "Sign"], ["settle", "Settle"], ["receipt", "Receipt"]];
  const STAGE_MAP = { request: 0, challenge: 0, budget: 1, refuse: 1, sign: 2, settle: 3, receipt: 4, refused: 4 };
  // A token-protected instance is opened with ?token=...; the header is then sent on demo calls.
  const DEMO_TOKEN = (() => {
    try {
      const url = new URL(window.location.href);
      const t = url.searchParams.get("token");
      if (t) {
        sessionStorage.setItem("tab402-token", t);
        // drop the secret from the address bar and from history
        url.searchParams.delete("token");
        window.history.replaceState(null, "", url.toString());
      }
      return sessionStorage.getItem("tab402-token") || "";
    } catch { return ""; }
  })();

  let lastState = null, serverOffsetMs = 0, pollBusy = false, buySeq = 0;
  let sigSessions = "", sigResources = "", sigReceipts = "", prevStats = null;
  const prevSessions = new Map(), inFlightCards = new Map();
  const $ = (id) => document.getElementById(id);
  const hasOwn = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
  const num = (v) => (Number.isFinite(Number(v)) ? Number(v) : 0);
  // tUSD8 has 6 decimals. Show the value exactly as the chain holds it (trimmed), so a 3% fee and
  // the merchant's net are never rounded into each other: 0.194 stays 0.194, 0.0075 stays 0.0075.
  const formatUsd = (v) => {
    if (!Number.isFinite(Number(v))) return "—";
    const n = Number(v) / 1e6;
    if (n === 0) return "0.00 tUSD8";
    const fixed = n.toFixed(6).replace(/0+$/, "").replace(/\.$/, "");
    const padded = /^\d+\.\d$/.test(fixed) ? fixed + "0" : fixed;
    return padded + " tUSD8";
  };
  const shortHex = (v, h = 6, t = 4) => (typeof v !== "string" || !v ? "—" : (/^0x[0-9a-fA-F]{12,}$/.test(v) ? v.slice(0, h) + "…" + v.slice(-t) : v));
  const toMs = (ts) => (Number.isFinite(Number(ts)) && Number(ts) > 0 ? (Number(ts) < 1e12 ? Number(ts) * 1000 : Number(ts)) : 0);

  function el(tag, opts, ...children) {
    const node = document.createElement(tag);
    if (opts) {
      if (opts.className) node.className = opts.className;
      if (opts.text != null) node.textContent = String(opts.text);
      if (opts.type) node.type = opts.type;
      if (opts.disabled != null) node.disabled = Boolean(opts.disabled);
      if (opts.attrs) for (const [k, v] of Object.entries(opts.attrs)) if (v != null) node.setAttribute(k, String(v));
    }
    for (const c of children) if (c != null) node.append(typeof c === "string" ? document.createTextNode(c) : c);
    return node;
  }

  function formatExpiry(expiresAt, nowMs) {
    const expMs = toMs(expiresAt);
    if (!expMs) return "No expiry";
    const diff = Math.floor((expMs - nowMs) / 1000);
    if (diff <= 0) return "Expired";
    const d = Math.floor(diff / 86400), h = Math.floor((diff % 86400) / 3600), m = Math.floor((diff % 3600) / 60), s = diff % 60;
    if (d > 0) return "in " + d + "d " + h + "h";
    if (h > 0) return "in " + h + "h " + m + "m";
    return m > 0 ? "in " + m + "m " + s + "s" : "in " + s + "s";
  }

  function explorerUrl(baseStr, kind, value) {
    if (typeof baseStr !== "string" || !baseStr.trim() || (kind !== "tx" && kind !== "address")) return null;
    if (typeof value !== "string" || !/^[0-9a-zA-Z_-]+$/.test(value.trim())) return null;
    try {
      const base = new URL(baseStr.trim());
      if (base.protocol !== "http:" && base.protocol !== "https:") return null;
      const target = new URL(base.origin + base.pathname.replace(/\/+$/, "") + "/" + kind + "/" + encodeURIComponent(value.trim()));
      return target.origin === base.origin && (target.protocol === "http:" || target.protocol === "https:") ? target.toString() : null;
    } catch { return null; }
  }

  function explorerNode(explorer, kind, value, label) {
    const text = label || shortHex(value), href = explorerUrl(explorer, kind, value), title = typeof value === "string" ? value : "";
    if (href) return el("a", { className: "mono", text, attrs: { href, target: "_blank", rel: "noopener noreferrer", title } });
    return el("code", { className: "mono", text, attrs: title ? { title } : null });
  }

  function flashIf(node, changed) {
    if (!changed) return;
    node.classList.remove("num-flash");
    void node.offsetWidth;
    node.classList.add("num-flash");
  }

  function extractError(res, fallback) {
    const d = res.data;
    if (d && typeof d === "object" && !Array.isArray(d)) {
      for (const k of ["reason", "error", "message"]) if (typeof d[k] === "string" && d[k].trim()) return d[k].trim();
    }
    if (typeof d === "string" && d.trim()) return d.trim();
    const raw = (res.rawText || "").trim();
    if (raw && !raw.startsWith("<")) return raw.slice(0, 140);
    return res.error || (res.status ? fallback + " (HTTP " + res.status + ")" : fallback);
  }

  async function fetchJson(url, opts = {}) {
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    // a settlement waits for a block (~6s on Aevum), so mutating calls get a much longer budget
    const ms = opts.timeoutMs || 7000;
    const timer = ctrl ? setTimeout(() => ctrl.abort(), ms) : null;
    const headers = { ...(opts.headers || {}) };
    if (DEMO_TOKEN) headers["X-Demo-Token"] = DEMO_TOKEN;
    const init = { ...opts, headers, signal: ctrl ? ctrl.signal : undefined };
    delete init.timeoutMs;
    try {
      const res = await fetch(url, init);
      const rawText = await res.text();
      let data = null;
      try { data = rawText ? JSON.parse(rawText) : null; } catch { data = null; }
      return { ok: res.ok, status: res.status, data, rawText, error: null };
    } catch (err) {
      return { ok: false, status: 0, data: null, rawText: "", error: err && err.name === "AbortError" ? "Request timed out" : (err && err.message) || "Network error" };
    } finally { if (timer) clearTimeout(timer); }
  }

  const sessionMap = (sessions) => new Map(sessions.map((s) => [String(s && s.id || "").toLowerCase(), s]));
  function labelText(raw) {
    if (typeof raw !== "string" || !/^[0-9a-fA-F]{64}$/.test(raw)) return "";
    let out = "";
    for (let i = 0; i < raw.length; i += 2) {
      const code = parseInt(raw.slice(i, i + 2), 16);
      if (code === 0) break;
      if (code < 32 || code > 126) return "";
      out += String.fromCharCode(code);
    }
    return out.trim().length >= 2 ? out.trim().replace(/[_-]+/g, " ") : "";
  }

  const sessionName = (s, byId) => {
    if (s == null || s === "") return "Unknown session";
    if (typeof s === "object") {
      const label = labelText(s.label);
      if (label) return s.id != null ? label + " (#" + s.id + ")" : label;
      return s.id != null ? "Session " + s.id : "Session";
    }
    const found = byId.get(String(s).toLowerCase());
    if (found) return sessionName(found, byId);  // the card title already carries "(#id)"
    return "Session " + s;
  };

  function renderHeader(state) {
    $("network-text").textContent = (state.network || "Unknown network") + (state.chainId != null ? " · Chain " + state.chainId : "");
    $("network-badge").classList.remove("is-offline");
    // "Merchant received" is what THIS tab paid out (sum of its Charged events), not the whole
    // merchant wallet, which may hold funds from other tabs and runs.
    const bal = formatUsd(state.balance);
    const merch = formatUsd(Number.isFinite(Number(state.tabReceived)) ? state.tabReceived : 0);
    const count = Number.isFinite(Number(state.receiptCount)) ? Number(state.receiptCount)
      : (Array.isArray(state.receipts) ? state.receipts.length : 0);
    const balEl = $("stat-tab-balance"), merchEl = $("stat-merchant-balance"), countEl = $("stat-charges-count");
    balEl.textContent = bal; merchEl.textContent = merch; countEl.textContent = String(count);
    if (prevStats) { flashIf(balEl, prevStats.bal !== bal); flashIf(merchEl, prevStats.merch !== merch); flashIf(countEl, prevStats.count !== count); }
    prevStats = { bal, merch, count };
    $("stat-tab-addr").replaceChildren("Tab ", explorerNode(state.explorer, "address", state.tab));
    $("stat-merchant-addr").replaceChildren("Merchant ", explorerNode(state.explorer, "address", state.merchant));
    const sym = typeof state.tokenSymbol === "string" && state.tokenSymbol ? state.tokenSymbol : "tUSD8";
    $("stat-token-meta").replaceChildren(sym + " · ", explorerNode(state.explorer, "address", state.token));
    const fee = state.fee && typeof state.fee === "object" ? state.fee : {};
    const feeEl = $("stat-fee-collected");
    const feeText = formatUsd(num(fee.collected));
    feeEl.textContent = feeText;
    if (prevStats) flashIf(feeEl, prevStats.fee !== feeText);
    if (prevStats) prevStats.fee = feeText;
    $("stat-fee-meta").replaceChildren(
      (num(fee.percent)).toFixed(0) + "% of " + num(fee.charges) + " charge" + (num(fee.charges) === 1 ? "" : "s") + " · ",
      explorerNode(state.explorer, "address", fee.facilitator || "")
    );
  }

  function renderEconomics(state) {
    const fee = state.fee && typeof state.fee === "object" ? state.fee : {};
    const pct = Number.isFinite(Number(fee.percent)) ? Number(fee.percent) : 3;
    const net = Math.max(0, 100 - pct);
    $("fee-badge").textContent = pct.toFixed(0) + "% facilitator fee · live on chain";
    $("econ-merchant-share").textContent = net.toFixed(0) + "%";
    $("econ-fee-share").textContent = pct.toFixed(0) + "%";
    $("econ-net").textContent = net.toFixed(0) + "%";
    $("econ-collected").textContent = formatUsd(num(fee.collected));
    $("econ-collected-note").replaceChildren(
      "read from the tab's FeePaid events (", String(num(fee.charges)), " charge" + (num(fee.charges) === 1 ? "" : "s"),
      "); it goes to the facilitator ", explorerNode(state.explorer, "address", fee.facilitator || ""),
      " — here the merchant itself relays the settlement and pays the gas."
    );
  }

  function renderRegistry(state) {
    const reg = state.registry && typeof state.registry === "object" ? state.registry : {};
    const addr = reg.address && !/^0x0{40}$/i.test(reg.address) ? reg.address : "";
    $("registry-badge").textContent = reg.enforced ? "enforced on chain · ERC-8004-compatible" : "ERC-8004-compatible registry";
    $("registry-address").replaceChildren(addr ? explorerNode(state.explorer, "address", addr, shortHex(addr, 10, 6)) : "no registry set — any payee accepted");
    const cell = $("registry-merchant");
    if (reg.merchantRegistered === true) { cell.className = "badge badge-ok"; cell.textContent = "registered agent ✓"; }
    else if (reg.merchantRegistered === false) { cell.className = "badge badge-err"; cell.textContent = "not registered"; }
    else { cell.className = "badge badge-muted"; cell.textContent = reg.enforced ? "registry unreachable" : "gate off"; }
  }

  function updateCountdowns() {
    const nowMs = Date.now() + serverOffsetMs;
    for (const node of document.querySelectorAll("[data-expires-at]")) node.textContent = formatExpiry(node.getAttribute("data-expires-at"), nowMs);
  }

  function renderSessions(state) {
    const grid = $("sessions-grid"), sessions = Array.isArray(state.sessions) ? state.sessions : [];
    if (!sessions.length) {
      sigSessions = "empty";
      grid.replaceChildren(el("div", { className: "panel muted", text: "No spending sessions active." }));
      return;
    }
    const sig = JSON.stringify([state.explorer, sessions]);
    if (sig === sigSessions) { updateCountdowns(); return; }
    sigSessions = sig;

    const nowMs = Date.now() + serverOffsetMs, byId = sessionMap(sessions);
    // newest first: the sessions a visitor came to watch are the ones still live
    const ordered = [...sessions].sort((a, b) => num(b.id) - num(a.id));
    const live = [], closed = [];
    for (const s of ordered) {
      const card = renderSessionCard(s, { state, nowMs, byId });
      ((card.dataset.live === "1") ? live : closed).push(card);
    }
    const nodes = [...live];
    if (closed.length) {
      // closed sessions stay one click away instead of burying the live tree
      const box = el("details", { className: "session-history" });
      const sum = el("summary", { text: "History — " + closed.length + " closed session" + (closed.length > 1 ? "s" : "") + " (revoked or blocked)" });
      const inner = el("div", { className: "sessions-grid" }, ...closed);
      box.append(sum, inner);
      nodes.push(box);
    }
    grid.replaceChildren(...(nodes.length ? nodes : [el("div", { className: "panel muted", text: "No sessions yet." })]));
  }

  function renderSessionCard(s, ctx) {
    const { state, nowMs, byId } = ctx;
    {
      const id = String(s.id || ""), st = s.status && typeof s.status === "object" ? s.status : {};
      const live = typeof st.live === "boolean" ? st.live : Boolean(s.active);
      const revoked = !live && (s.active === false || num(st.code) === 1);
      const remWin = num(s.remaining && s.remaining.window != null ? s.remaining.window : Math.max(0, num(s.windowCap) - num(s.windowSpent)));
      const remTotal = num(s.remaining && s.remaining.total != null ? s.remaining.total : Math.max(0, num(s.totalCap) - num(s.totalSpent)));
      const winCap = num(s.windowCap), totalCap = num(s.totalCap), perCap = num(s.perChargeCap);
      const ratio = winCap > 0 ? Math.max(0, Math.min(1, remWin / winCap)) : (totalCap > 0 ? Math.max(0, Math.min(1, remTotal / totalCap)) : 0);
      const prev = prevSessions.get(id), delegated = num(s.depth) > 1 || num(s.parent) > 0;

      const badges = el("div", { className: "session-badges" });
      if (delegated) badges.append(el("span", { className: "badge badge-accent", text: "Sub-session · depth " + num(s.depth) }));
      const windowLeft = num(s.remaining && s.remaining.window != null ? s.remaining.window
        : Math.max(0, num(s.windowCap) - num(s.windowSpent)));
      const exhausted = live && windowLeft <= 0;
      badges.append(el("span", { className: "badge " + (live ? (exhausted ? "badge-warn" : "badge-ok") : "badge-err"),
        text: live ? (exhausted ? "Window exhausted" : "Live") : (revoked ? "Revoked" : "Blocked") }));

      const sub = el("div", { className: "session-sub" }, "Key ", explorerNode(state.explorer, "address", s.key));
      if (delegated && s.parent) sub.append(" · Parent: ", el("span", { text: sessionName(s.parent, byId) }));

      const card = el("article", { className: "session-card" + (live ? "" : " is-blocked") },
        el("div", { className: "session-head" }, el("div", null, el("h3", { className: "session-title", text: sessionName(s, byId) }), sub), badges)
      );
      if (!live) {
        const failing = st.failing ? sessionName(st.failing, byId) : sessionName(s, byId);
        card.append(el("div", { className: "refusal-box" }, el("strong", { text: "Refused by " + failing + ": " }), st.reason || st.code || "Session cannot authorize charges"));
      }
      const fill = el("div", { className: "budget-fill" });
      fill.style.width = (ratio * 100).toFixed(1) + "%";
      const track = el("div", { className: "budget-track", attrs: { role: "progressbar", "aria-label": sessionName(s, byId) + " remaining budget", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(Math.round(ratio * 100)) } }, fill);
      const winNode = el("span", { className: "budget-nums" + (prev && prev.remWin !== remWin ? " num-flash" : ""), text: formatUsd(remWin) + " / " + formatUsd(winCap || totalCap) + " left" });
      card.append(
        el("div", null, el("div", { className: "budget-row" }, el("span", { className: "muted", text: "Remaining window" }), winNode), track),
        el("div", { className: "session-metrics" },
          el("div", { className: "metric-cell" }, el("span", { text: "Lifetime left" }), el("strong", { className: prev && prev.remTotal !== remTotal ? "num-flash" : "", text: formatUsd(remTotal) + " / " + formatUsd(totalCap) })),
          el("div", { className: "metric-cell" }, el("span", { text: "Per-charge cap" }), el("strong", { className: prev && prev.perCap !== perCap ? "num-flash" : "", text: formatUsd(perCap) })),
          el("div", { className: "metric-cell" }, el("span", { text: "Expires" }), el("strong", { text: formatExpiry(s.expiresAt, nowMs), attrs: { "data-expires-at": String(s.expiresAt || "") } }))
        )
      );
      prevSessions.set(id, { remWin, remTotal, perCap });
      card.dataset.live = live ? "1" : "0";
      return card;
    }
  }

  function syncCardButtons(card, path) {
    const busy = inFlightCards.get(path) || null;
    for (const btn of card.querySelectorAll("button[data-agent]")) {
      const agent = btn.getAttribute("data-agent");
      btn.disabled = Boolean(busy);
      if (busy === agent) btn.replaceChildren(el("span", { className: "spinner", attrs: { "aria-hidden": "true" } }), "Buying…");
      else btn.textContent = agent === "a" ? "Agent A" : "Agent B";
    }
  }

  function renderResources(state) {
    const grid = $("resources-grid"), resources = Array.isArray(state.resources) ? state.resources : [];
    const sig = JSON.stringify(resources);
    if (sig === sigResources) return;
    sigResources = sig;
    if (!resources.length) {
      grid.replaceChildren(el("div", { className: "panel muted", text: "No paid API resources available." }));
      return;
    }
    grid.replaceChildren(...resources.map((r) => {
      const path = String(r.path || ""), title = String(r.title || path || "API Resource");
      const btnA = el("button", { type: "button", className: "btn btn-primary", text: "Agent A", attrs: { "data-agent": "a", "aria-label": "Buy " + title + " as Agent A" } });
      const btnB = el("button", { type: "button", className: "btn btn-secondary", text: "Agent B", attrs: { "data-agent": "b", "aria-label": "Buy " + title + " as Agent B" } });
      const card = el("article", { className: "resource-card" },
        el("div", null, el("div", { className: "resource-top" }, el("h3", { text: title }), el("span", { className: "resource-price", text: formatUsd(r.price) })), el("span", { className: "resource-path mono", text: path })),
        el("p", { className: "resource-summary", text: String(r.summary || "") }),
        el("div", { className: "resource-actions" }, btnA, btnB)
      );
      btnA.addEventListener("click", () => handleBuy(card, path, "a"));
      btnB.addEventListener("click", () => handleBuy(card, path, "b"));
      syncCardButtons(card, path);
      return card;
    }));
  }

  function renderStepperStages(states) {
    const labels = { idle: "Waiting", active: "In progress…", ok: "Passed", fail: "Failed" };
    $("stepper-stages").replaceChildren(...STAGES.map(([id, name], i) => {
      const st = states[i] || "idle";
      return el("li", { className: "stage-node is-" + st, attrs: { "data-stage": id } },
        el("div", { className: "stage-top" }, el("span", { text: (i + 1) + ". " + name })),
        el("div", { className: "stage-state", text: labels[st] || st })
      );
    }));
  }

  function renderStepperPending(agent, path) {
    $("stepper-summary").textContent = "Agent " + agent.toUpperCase() + " requesting " + path + "…";
    const out = $("stepper-outcome");
    out.hidden = false; out.className = "badge badge-accent"; out.textContent = "In flight";
    $("stepper-error").hidden = true; $("stepper-receipt").hidden = true; $("stepper-trace").hidden = true;
    renderStepperStages(["active", "idle", "idle", "idle", "idle"]);
  }

  function renderStepperResult(agent, path, res, explorer) {
    const body = res.data && typeof res.data === "object" && !Array.isArray(res.data) ? res.data : null;
    const steps = body && Array.isArray(body.steps) ? body.steps : [];
    const ok = Boolean(res.ok && body && body.ok !== false);
    const states = ["idle", "idle", "idle", "idle", "idle"];
    const trace = steps.map((step, i) => {
      const item = step && typeof step === "object" ? step : { detail: String(step || "") };
      const raw = item.action != null ? String(item.action) : "step", key = raw.trim().toLowerCase();
      const idx = hasOwn(STAGE_MAP, key) ? STAGE_MAP[key] : -1;
      const stepOk = item.ok !== false && key !== "refuse" && key !== "refused";
      if (idx >= 0 && states[idx] !== "fail") states[idx] = stepOk ? "ok" : "fail";
      const cls = idx === -1 ? (item.ok === false ? "badge-err" : "badge-muted") : (stepOk ? "badge-ok" : "badge-err");
      return el("li", { className: "trace-item" },
        el("span", { className: "badge " + cls, text: (item.n != null ? item.n : i + 1) + " · " + (raw || "step") }),
        el("span", { text: String(item.detail || (stepOk ? "Completed" : "Refused")) })
      );
    });
    if (!ok && !states.includes("fail")) states[0] = "fail";
    renderStepperStages(states);

    $("stepper-summary").textContent = "Agent " + agent.toUpperCase() + " → " + path;
    const out = $("stepper-outcome");
    out.hidden = false; out.className = "badge " + (ok ? "badge-ok" : "badge-err");
    out.textContent = ok ? "Settled" : ("Refused" + (res.status && res.status !== 200 ? " (" + res.status + ")" : ""));

    const errBox = $("stepper-error");
    errBox.hidden = ok;
    if (!ok) errBox.textContent = extractError(res, "Payment flow failed");

    const traceEl = $("stepper-trace");
    traceEl.hidden = trace.length === 0;
    if (trace.length) traceEl.replaceChildren(...trace);

    const rcBox = $("stepper-receipt"), pay = body && body.payment && typeof body.payment === "object" ? body.payment : null;
    if (ok && (pay || (body && body.data !== undefined))) {
      const items = [];
      if (pay && pay.amount != null) items.push(el("div", { className: "receipt-kv" }, el("span", { text: "Charged" }), el("strong", { text: formatUsd(pay.amount) })));
      if (pay && pay.fee != null) items.push(el("div", { className: "receipt-kv" }, el("span", { text: "Fee (3%)" }), el("code", { className: "mono", text: formatUsd(pay.fee) })));
      if (pay && pay.merchantAmount != null) items.push(el("div", { className: "receipt-kv" }, el("span", { text: "Merchant net" }), el("strong", { text: formatUsd(pay.merchantAmount) })));
      if (pay && pay.orderId) items.push(el("div", { className: "receipt-kv" }, el("span", { text: "Order" }), el("code", { className: "mono", text: String(pay.orderId) })));
      if (pay && pay.txHash) items.push(el("div", { className: "receipt-kv" }, el("span", { text: "Tx" }), explorerNode(explorer, "tx", String(pay.txHash))));
      if (body.data != null) {
        const preview = typeof body.data === "string" ? body.data : JSON.stringify(body.data);
        if (preview) items.push(el("div", { className: "receipt-kv" }, el("span", { text: "Payload" }), el("code", { className: "mono", text: preview.slice(0, 120) })));
      }
      rcBox.hidden = items.length === 0;
      if (items.length) rcBox.replaceChildren(...items);
    } else rcBox.hidden = true;
  }

  function renderReceipts(state) {
    const tbody = $("receipts-body"), receipts = Array.isArray(state.receipts) ? state.receipts : [];
    const sig = JSON.stringify([state.explorer, receipts]);
    if (sig === sigReceipts) return;
    sigReceipts = sig;
    if (!receipts.length) {
      tbody.replaceChildren(el("tr", null, el("td", { className: "empty-cell", text: "No settled charges yet. Trigger a Paid API call above to record an on-chain receipt.", attrs: { colspan: "6" } })));
      return;
    }
    const byId = sessionMap(Array.isArray(state.sessions) ? state.sessions : []);
    const ordered = receipts.slice().reverse();
    tbody.replaceChildren(...ordered.map((r) => el("tr", null,
      el("td", { text: sessionName(r.sessionId, byId) }),
      el("td", { className: "mono", text: formatUsd(r.amount) }),
      el("td", { className: "mono fee-cell", text: formatUsd(num(r.fee)) }),
      el("td", { className: "mono", text: formatUsd(num(r.merchantAmount != null ? r.merchantAmount : r.amount)) }),
      el("td", { className: "mono", text: shortHex(r.orderId, 10, 6), attrs: r.orderId ? { title: String(r.orderId) } : null }),
      el("td", null, explorerNode(state.explorer, "tx", r.txHash))
    )));
  }

  function renderState(state) {
    lastState = state;
    const srvMs = toMs(state.serverTime);
    if (srvMs) serverOffsetMs = srvMs - Date.now();
    renderHeader(state);
    renderEconomics(state);
    renderRegistry(state);
    renderSessions(state);
    renderResources(state);
    renderReceipts(state);
    const owner = $("owner-section");
    owner.hidden = !Boolean(state.demoMode);
    const authorized = state.demoAuthorized !== false;
    const note = $("owner-note");
    if (note) {
      note.textContent = authorized
        ? "Demo owner actions execute directly against the spending tab contract."
        : "Public demo: the owner switches (revoke / withdraw) need the demo token. Buying works for everyone.";
    }
    for (const id of ["btn-revoke", "btn-withdraw"]) {
      const b = $(id);
      if (b) { b.disabled = !authorized; b.title = authorized ? "" : "open the dashboard with ?token=… to use the owner controls"; }
    }
    // the withdraw button states the live balance instead of a stale fixed amount
    $("btn-withdraw").textContent = "Withdraw " + formatUsd(num(state.balance));
    const liveRoots = (Array.isArray(state.sessions) ? state.sessions : [])
      .filter((s) => s && num(s.depth) === 1 && s.active === true && (!s.status || s.status.live))
      .sort((a, b) => num(b.id) - num(a.id));
    $("btn-revoke").textContent = liveRoots.length ? "Revoke root session #" + liveRoots[0].id : "No live root to revoke";
    if (!liveRoots.length) $("btn-revoke").disabled = true;
  }

  async function refreshState() {
    if (pollBusy) return;
    pollBusy = true;
    try {
      const res = await fetchJson("/api/state", { timeoutMs: 20000 });
      if (res.ok && res.data && typeof res.data === "object" && !Array.isArray(res.data)) {
        $("reconnect-badge").hidden = true; $("global-error").hidden = true;
        renderState(res.data);
      } else {
        $("reconnect-badge").hidden = false; $("network-badge").classList.add("is-offline");
        if (!lastState) {
          $("network-text").textContent = "Reconnecting…";
          $("global-error").textContent = extractError(res, "Unable to load state");
          $("global-error").hidden = false;
        }
      }
    } finally { pollBusy = false; }
  }

  async function handleBuy(card, path, agent) {
    if (inFlightCards.has(path)) return;
    const seq = ++buySeq;
    inFlightCards.set(path, agent); syncCardButtons(card, path); renderStepperPending(agent, path);
    // on a phone the stepper is far below the card that was tapped: bring it into view
    const stepper = $("stepper-heading");
    if (stepper) stepper.scrollIntoView({ behavior: "smooth", block: "start" });
    try {
      const res = await fetchJson("/demo/buy?agent=" + encodeURIComponent(agent) + "&resource=" + encodeURIComponent(path), { timeoutMs: 60000 });
      if (seq === buySeq) renderStepperResult(agent, path, res, lastState ? lastState.explorer : "");
    } finally {
      inFlightCards.delete(path); syncCardButtons(card, path);
      refreshState();
      setTimeout(refreshState, 1500);  // the chain read right after mining can still be one block behind
    }
  }

  async function handleOwnerPost(btn, url, payload, pendingMsg) {
    const fb = $("owner-feedback");
    btn.disabled = true; fb.hidden = false; fb.textContent = pendingMsg;
    try {
      const res = await fetchJson(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload), timeoutMs: 60000 });
      const d = res.data && typeof res.data === "object" && !Array.isArray(res.data) ? res.data : null;
      if (res.ok && d) {
        const msg = d.status === 1 ? "Confirmed" : (d.revoked != null ? "Revoked session " + d.revoked : (d.withdrawn != null ? "Withdrew " + formatUsd(d.withdrawn) : "Done"));
        fb.replaceChildren(msg + (d.txHash ? " · Tx " : ""));
        if (d.txHash) fb.append(explorerNode(lastState ? lastState.explorer : "", "tx", String(d.txHash)));
      } else fb.textContent = extractError(res, "Action failed");
    } finally { btn.disabled = false; refreshState(); }
  }

  function init() {
    renderStepperStages(["idle", "idle", "idle", "idle", "idle"]);
    $("btn-revoke").addEventListener("click", () => {
      const sessions = lastState && Array.isArray(lastState.sessions) ? lastState.sessions : [];
      // only a *live* root is worth revoking: a revoked one would burn gas and change nothing
      const roots = sessions.filter((s) => s && num(s.depth) === 1 && s.active === true && (!s.status || s.status.live));
      const root = roots.sort((a, b) => num(b.id) - num(a.id))[0];  // newest live root, never a stale one
      if (!root || !root.id) { $("owner-feedback").hidden = false; $("owner-feedback").textContent = "No active root session to revoke."; return; }
      handleOwnerPost($("btn-revoke"), "/demo/revoke", { sessionId: root.id }, "Revoking root session…");
    });
    $("registry-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const box = $("registry-result");
      const addr = $("registry-payee").value.trim();
      if (!/^0x[0-9a-fA-F]{40}$/.test(addr)) {
        box.className = "registry-result bad";
        box.textContent = "An address is 0x followed by 40 hex characters.";
        return;
      }
      box.className = "registry-result muted";
      box.textContent = "Asking the registry on chain…";
      const res = await fetchJson("/api/registry?payee=" + encodeURIComponent(addr));
      const d = res.data && typeof res.data === "object" ? res.data : null;
      if (!res.ok || !d) {
        box.className = "registry-result bad";
        box.textContent = extractError(res, "Registry lookup failed.");
        return;
      }
      if (d.registered === true) {
        box.className = "registry-result ok";
        box.textContent = "Registered agent — the tab will pay this address.";
      } else if (d.registered === false) {
        box.className = "registry-result bad";
        box.textContent = "Not registered — the tab refuses every charge to this address (preview code 11).";
      } else {
        box.className = "registry-result muted";
        box.textContent = "No payee registry is set, so any payee is accepted.";
      }
    });
    $("verify-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const box = $("verify-result"), btn = $("verify-btn");
      const tx = $("verify-tx").value.trim();
      if (!/^0x[0-9a-fA-F]{64}$/.test(tx)) {
        box.hidden = false; box.replaceChildren(el("p", { className: "bad", text: "A transaction hash is 0x followed by 64 hex characters." }));
        return;
      }
      btn.disabled = true; box.hidden = false; box.replaceChildren(el("p", { className: "muted", text: "Reading the transaction from chain…" }));
      try {
        const res = await fetchJson("/api/verify?tx=" + encodeURIComponent(tx));
        const d = res.data && typeof res.data === "object" ? res.data : null;
        if (!res.ok || !d) {
          box.replaceChildren(el("p", { className: "bad", text: extractError(res, "Could not verify that hash.") }));
          return;
        }
        const rows = [];
        rows.push(el("p", { className: d.status === 1 ? "ok" : "bad",
          text: d.status === 1 ? "Mined successfully on chain " + d.chainId + " · block " + d.blockNumber : "Mined but reverted (status 0) · block " + d.blockNumber }));
        const kv = el("div", { className: "verify-kv" });
        const add = (k, v) => { kv.append(el("span", { text: k }), el("div", null, v)); };
        add("Transaction", explorerNode(lastState ? lastState.explorer : "", "tx", d.txHash));
        add("From", el("span", { className: "mono", text: d.from }));
        add("To (tab)", el("span", { className: "mono", text: d.to }) );
        add("Gas used", el("span", { className: "mono", text: String(d.gasUsed) }));
        add("This tab", el("span", { className: d.isThisTab ? "ok" : "bad", text: d.isThisTab ? "yes — the transaction targets " + d.tab : "no" }));
        rows.push(kv);
        if (d.charges && d.charges.length) {
          for (const c of d.charges) {
            rows.push(el("div", { className: "verify-kv" },
              el("span", { text: "Charged" }), el("div", { text: "session " + c.sessionId + " paid " + formatUsd(Number(c.amount)) + " to " + c.payee }),
              el("span", { text: "Order" }), el("div", { className: "mono", text: c.orderId }),
              el("span", { text: "Signer key" }), el("div", { className: "mono", text: c.signer }),
              el("span", { text: "Fee split" }), el("div", { className: "mono", text: "fee " + formatUsd(num(c.fee)) + " · merchant net " + formatUsd(Number(c.amount) - num(c.fee)) }),
              el("span", { text: "On-chain receipt" }), el("div", { className: "mono", text: c.receiptOnChain && c.receiptOnChain.amount ? ("stored: " + formatUsd(Number(c.receiptOnChain.amount)) + " to " + shortHex(c.receiptOnChain.payee)) : "—" }),
              el("span", { text: "Memo" }), el("div", { className: "mono", text: c.memo })
            ));
          }
        } else {
          rows.push(el("p", { className: "muted", text: "No Charged event in this transaction (a create, deposit, session or revoke transaction)." }));
        }
        box.replaceChildren(...rows);
      } finally { btn.disabled = false; }
    });

    $("btn-withdraw").addEventListener("click", () => {
      const available = lastState ? num(lastState.balance) : 0;
      if (available <= 0) {
        $("owner-feedback").hidden = false; $("owner-feedback").textContent = "Nothing left to withdraw.";
        return;
      }
      handleOwnerPost($("btn-withdraw"), "/demo/withdraw", { amount: available }, "Withdrawing " + formatUsd(available) + "…");
    });
    refreshState();
    setInterval(refreshState, POLL_MS);
    setInterval(() => { if (lastState) updateCountdowns(); }, 1000);
  }

  init();
})();
