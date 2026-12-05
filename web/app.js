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

  let lastState = null, serverOffsetMs = 0, pollBusy = false, buySeq = 0, autoInspected = false;
  let sigSessions = "", sigResources = "", sigReceipts = "", sigMenu = "", prevStats = null;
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
      return { ok: res.ok, status: res.status, data, rawText, headers: res.headers, error: null };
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
      " — a separate wallet from the merchant on this deployment; the merchant relays the settlement itself, so the fee is what a facilitator would earn for doing that work."
    );
  }

  function renderMenu(state) {
    const menu = state.menu && typeof state.menu === "object" ? state.menu : {};
    const entries = Array.isArray(menu.entries) ? menu.entries : [];
    const grid = $("menu-grid"), badge = $("menu-badge"), note = $("menu-note");
    if (!grid) return;
    if (!entries.length) {
      badge.className = "badge badge-muted";
      badge.textContent = menu.supported === false ? "this tab predates the price list" : "no prices published";
      grid.replaceChildren(el("p", { className: "muted", text: "This deployment does not publish a menu; a charge is bounded by its caps only." }));
      note.textContent = "—";
      return;
    }
    badge.className = menu.enforced ? "badge badge-ok" : "badge badge-muted";
    badge.textContent = menu.enforced ? "enforced by the contract" : "published, not enforced";
    const sig = JSON.stringify([state.explorer, menu]);
    if (sig !== sigMenu) {
      sigMenu = sig;
      grid.replaceChildren(...entries.map((e) => {
        const ok = Boolean(e.published) && Boolean(e.matches);
        return el("article", { className: "menu-card" },
          el("div", { className: "menu-path", text: String(e.path || "") }),
          el("div", { className: "menu-price", text: formatUsd(num(e.price)) }),
          el("div", { className: "menu-meta", text: (e.published ? "published" : "not published") + (e.updatedAt ? " · updated " + new Date(num(e.updatedAt) * 1000).toLocaleString() : "") }),
          el("span", { className: "menu-flag " + (ok ? "ok" : "bad"), text: ok ? "settles at exactly this price" : (e.published ? "chain price ≠ the server's" : "no entry: refused (code 13)") })
        );
      }));
    }
    note.textContent = (menu.enforced
      ? "A charge for one of these resources settles at this exact amount, or not at all. "
      : "The menu is published but not enforced on this tab. ") +
      "Ask the contract yourself below — the price list lab card offers one base unit more than the published price and the tab refuses it.";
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
    renderMenu(state);
    renderSessions(state);
    renderResources(state);
    const buyTab = $("buy-tab");
    if (buyTab && state.tab) buyTab.textContent = String(state.tab);
    renderReceipts(state);
    renderTry();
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
        // show the tree once, without a click: the first thing a visitor should see is real chain state
        if (!autoInspected && res.data.tab && !walletState.account) {
          autoInspected = true;
          inspectTab(res.data.tab);
        }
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

  // ---- owner console: wallet + on-chain inspector ----------------------
  // The page never holds a key. A wallet signs the three owner actions; everything else here is
  // a `view` call the server makes against chain 44005 on behalf of whoever is looking.
  const AEVUM = {
    chainId: "0xabe5", // 44005
    name: "QDay Aevum Testnet",
    rpc: "https://rpc-test.qday.info",
    explorer: "https://explorer-test.qday.info",
    symbol: "QDAY",
  };
  // Function selectors, computed once from the signatures (keccak256 of the signature, first 4 bytes).
  const SELECTOR = {
    createTab: "0x18778e5f", // createTab()
    revokeSession: "0xf079c5b3", // revokeSession(uint16)
    withdraw: "0x2e1a7d4d", // withdraw(uint256)
    approve: "0x095ea7b3", // approve(address,uint256)
    deposit: "0xb6b55f25", // deposit(uint256)
    openSession: "0xa8d6e4ed", // openSession(address,uint16,(uint128,uint128,uint128,uint32,uint64,bool,bytes32),address[])
  };
  const walletState = { account: "", chainId: "", snapshot: null };

  const padAddress = (v) => (/^0x[0-9a-fA-F]{40}$/.test(String(v || "")) ? String(v).toLowerCase() : null);
  const word = (n) => {
    let v = BigInt(n);
    if (v < 0n) v = (1n << 256n) + v;
    return v.toString(16).padStart(64, "0");
  };

  function walletProvider() {
    const eth = typeof window !== "undefined" ? window.ethereum : null;
    return eth && typeof eth.request === "function" ? eth : null;
  }

  function walletSetStatus(text, kind) {
    const box = $("wallet-status");
    if (!box) return;
    box.hidden = !text;
    box.className = "wallet-status" + (kind ? " is-" + kind : "");
    box.textContent = text || "";
  }

  function walletSetBusy(busy) {
    for (const id of ["wallet-connect", "wallet-switch", "wallet-create-tab", "wallet-inspect-mine", "inspect-demo"]) {
      const b = $(id);
      if (b && !b.dataset.keepEnabled) b.disabled = busy;
    }
  }

  function walletError(err) {
    const code = err && (err.code || (err.data && err.data.code));
    if (code === 4001) return "Request rejected in the wallet — nothing was sent.";
    if (code === 4100) return "The wallet is locked: unlock it, then connect again.";
    if (code === 4902) return "This network is not in the wallet yet.";
    const msg = err && (err.message || (err.data && err.data.message));
    return msg ? String(msg).slice(0, 200) : "The wallet did not answer.";
  }

  const onRightChain = () => String(walletState.chainId || "").toLowerCase() === AEVUM.chainId;

  function renderWallet() {
    const connected = Boolean(walletState.account);
    $("wallet-connected").hidden = !connected;
    $("wallet-connect").textContent = connected ? "Reconnect wallet" : "Connect wallet";
    if (!connected) { $("wallet-tab").hidden = true; return; }
    $("wallet-account").textContent = walletState.account;
    const net = $("wallet-network");
    net.className = "wallet-network" + (onRightChain() ? "" : " is-bad");
    net.textContent = (walletState.chainId ? "chain " + parseInt(walletState.chainId, 16) : "unknown") + (onRightChain() ? " · QDay Aevum" : " · switch to 44005 to sign");
    $("wallet-switch").hidden = onRightChain();
    renderTry();
  }

  async function walletChain() {
    const p = walletProvider();
    if (!p) return null;
    try {
      walletState.chainId = String(await p.request({ method: "eth_chainId" }) || "");
    } catch { /* a wallet that cannot report its chain is treated as unknown */ }
    return walletState.chainId;
  }

  async function walletLoadTab() {
    const p = walletProvider();
    if (!p || !walletState.account) return;
    const box = $("wallet-tab");
    box.hidden = false;
    $("wallet-tab-address").textContent = "reading the factory…";
    $("wallet-tab-state").className = "badge";
    $("wallet-tab-state").textContent = "—";
    const res = await fetchJson("/api/tab?owner=" + encodeURIComponent(walletState.account));
    const d = res.data && typeof res.data === "object" ? res.data : null;
    if (!res.ok || !d) {
      $("wallet-tab-address").textContent = "—";
      $("wallet-tab-state").textContent = "unavailable";
      $("wallet-tab-state").className = "badge badge-warn";
      walletSetStatus(extractError(res, "Could not resolve this wallet's tab."), "bad");
      return;
    }
    if (!d.tab) {
      $("wallet-tab-address").textContent = "—";
      $("wallet-tab-state").textContent = "no factory configured";
      $("wallet-tab-state").className = "badge badge-warn";
      return;
    }
    $("wallet-tab-address").textContent = d.tab;
    const deployed = Boolean(d.deployed);
    $("wallet-tab-state").textContent = deployed ? "deployed" : "not created yet";
    $("wallet-tab-state").className = "badge " + (deployed ? "badge-ok" : "badge-warn");
    $("wallet-create-tab").hidden = deployed;
    $("wallet-inspect-mine").dataset.address = d.tab;
    $("wallet-inspect-mine").disabled = !deployed;
    for (const id of ["fund-form", "session-form"]) { const f = $(id); if (f) f.hidden = !deployed; }
    if (deployed) inspectTab(d.tab);
  }

  async function walletConnect() {
    const p = walletProvider();
    if (!p) {
      walletSetStatus("No wallet found in this browser. Install MetaMask (or a compatible wallet) to sign owner actions — the inspector below still reads any tab without one.", "bad");
      return;
    }
    walletSetBusy(true);
    walletSetStatus("Waiting for the wallet…");
    try {
      const accounts = await p.request({ method: "eth_requestAccounts" });
      const list = Array.isArray(accounts) ? accounts : [];
      if (!list.length) throw new Error("The wallet returned no account.");
      walletState.account = list[0];
      await walletChain();
      renderWallet();
      walletSetStatus(onRightChain() ? "Connected. Your tab is derived from this address by the factory." : "Connected, but on another network. Switch to QDay Aevum before signing.", onRightChain() ? "ok" : null);
      await walletLoadTab();
    } catch (err) {
      walletSetStatus(walletError(err), "bad");
    } finally { walletSetBusy(false); }
  }

  async function walletSwitchChain() {
    const p = walletProvider();
    if (!p) return;
    const params = [{ chainId: AEVUM.chainId, chainName: AEVUM.name, nativeCurrency: { name: "QDAY", symbol: AEVUM.symbol, decimals: 18 }, rpcUrls: [AEVUM.rpc], blockExplorerUrls: [AEVUM.explorer] }];
    walletSetBusy(true);
    try {
      try {
        await p.request({ method: "wallet_switchEthereumChain", params: [{ chainId: AEVUM.chainId }] });
      } catch (err) {
        const code = err && (err.code || (err.data && err.data.code));
        if (code !== 4902 && code !== -32603) throw err; // 4902: the chain is unknown to the wallet
        await p.request({ method: "wallet_addEthereumChain", params });
      }
      await walletChain();
      renderWallet();
      walletSetStatus(onRightChain() ? "On QDay Aevum. Owner actions are ready." : "The wallet still reports another network.", onRightChain() ? "ok" : "bad");
    } catch (err) {
      walletSetStatus(walletError(err), "bad");
    } finally { walletSetBusy(false); }
  }

  async function walletSend(to, data, label) {
    const p = walletProvider();
    if (!p || !walletState.account) { walletSetStatus("Connect a wallet first.", "bad"); return null; }
    if (!onRightChain()) { walletSetStatus("Switch the wallet to QDay Aevum (chain 44005) first.", "bad"); return null; }
    walletSetBusy(true);
    walletSetStatus(label + " — confirm in the wallet…");
    try {
      const tx = await p.request({ method: "eth_sendTransaction", params: [{ from: walletState.account, to, data, value: "0x0" }] });
      const explorer = lastState && lastState.explorer ? lastState.explorer : AEVUM.explorer;
      walletSetStatus(label + ": sent " + tx + " — waiting for it to mine.", "ok");
      const link = explorerNode(explorer, "tx", tx, "transaction " + shortHex(tx));
      const box = $("wallet-status");
      box.replaceChildren(el("span", { text: label + ": sent " }), link, el("span", { text: " — waiting for it to mine." }));
      // a mined tx is what changes the tree: wait for the block number to move past the snapshot
      const before = walletState.snapshot ? num(walletState.snapshot.asOfBlock) : 0;
      for (let i = 0; i < 16; i++) {
        await new Promise((r) => setTimeout(r, 2500));
        await walletLoadTab().catch(() => {});
        if (before && walletState.snapshot && num(walletState.snapshot.asOfBlock) > before) break;
      }
      return tx;
    } catch (err) {
      walletSetStatus(walletError(err), "bad");
      return null;
    } finally { walletSetBusy(false); }
  }

  async function walletCreateTab() {
    const d = walletState.snapshot || { factory: lastState && lastState.factory };
    const factory = (d && d.factory) || (lastState && lastState.factory) || "";
    if (!padAddress(factory)) { walletSetStatus("No SpendTabFactory is configured for this site.", "bad"); return; }
    await walletSend(factory, SELECTOR.createTab, "Create my tab");
  }

  async function walletRevoke(sessionId) {
    const snap = walletState.snapshot;
    if (!snap) return;
    await walletSend(snap.address, SELECTOR.revokeSession + word(sessionId), "Revoke session #" + sessionId);
  }

  async function walletWithdraw() {
    const snap = walletState.snapshot;
    if (!snap) return;
    if (num(snap.balance) <= 0) { walletSetStatus("This tab has nothing to withdraw.", "bad"); return; }
    await walletSend(snap.address, SELECTOR.withdraw + word(snap.balance), "Withdraw " + formatUsd(num(snap.balance)));
  }

  function inspectError(text) {
    const box = $("inspect-error");
    box.hidden = !text;
    box.textContent = text || "";
  }

  async function inspectTab(address) {
    const addr = String(address || "").trim();
    if (!/^0x[0-9a-fA-F]{40}$/.test(addr)) { inspectError("A tab address is 0x followed by 40 hex characters."); return; }
    inspectError("");
    $("inspect-address").value = addr;
    const result = $("inspect-result");
    result.hidden = false;
    $("inspect-summary").replaceChildren(el("p", { className: "muted", text: "Reading the tab from chain 44005…" }));
    $("inspect-tree").replaceChildren();
    walletSetBusy(true);
    try {
      const res = await fetchJson("/api/tab?address=" + encodeURIComponent(addr), { timeoutMs: 20000 });
      const d = res.data && typeof res.data === "object" ? res.data : null;
      if (!res.ok || !d || !d.address) {
        $("inspect-summary").replaceChildren(el("p", { className: "muted", text: "—" }));
        inspectError(extractError(res, "Could not read that tab."));
        return;
      }
      walletState.snapshot = d;
      renderInspect(d);
    } finally { walletSetBusy(false); }
  }

  function renderInspect(snap) {
    const explorer = snap.explorer || (lastState && lastState.explorer) || "";
    const isMine = walletState.account && padAddress(walletState.account) === padAddress(snap.owner);
    const byId = new Map((snap.sessions || []).map((s) => [num(s.id), s]));
    const summary = $("inspect-summary");
    const cell = (label, value, mono) => el("div", { className: "inspect-cell" }, el("span", { text: label }),
      (value && typeof value === "object" && value.nodeType) ? value
        : (mono || typeof value === "string" ? el("code", { className: mono ? "mono" : "", text: String(value) }) : el("strong", { text: String(value) })));
    summary.replaceChildren(...[
      cell("Owner", explorer ? explorerNode(explorer, "address", snap.owner) : snap.owner, true),
      cell("Tab balance", formatUsd(num(snap.balance)), false),
      cell("Facilitator fee", (num(snap.feeBps) / 100).toFixed(2) + "%" + (snap.facilitator && num(snap.feeBps) > 0 ? " → " + shortHex(snap.facilitator) : ""), false),
      cell("Payee registry", snap.registryEnforced ? shortHex(snap.payeeRegistry) : "none (any payee)", true),
      cell("Sessions", String(num(snap.sessionCount)) + (snap.truncated ? " (showing the newest " + (snap.sessions || []).length + ")" : ""), false),
      cell("Read at block", String(snap.asOfBlock || "—"), false),
      isMine ? cell("Owner actions", "This tab is yours — revoke or withdraw below with your wallet.", false) : null,
    ].filter(Boolean));

    const tree = $("inspect-tree");
    // The accounting view of this tab: one row per settled charge, joined to its fee. A link
    // rather than a button because the browser's own download is what an accountant expects.
    const exportControl = () => {
      const q = "address=" + encodeURIComponent(snap.address) + "&format=";
      const csv = el("a", { className: "btn btn-secondary", text: "Download the ledger (CSV)", attrs: { href: "/api/export?" + q + "csv", download: "tab402-audit-" + String(snap.address).slice(2, 10).toLowerCase() + ".csv" } });
      const json = el("a", { className: "btn btn-secondary", text: "JSON", attrs: { href: "/api/export?" + q + "json", download: "tab402-audit-" + String(snap.address).slice(2, 10).toLowerCase() + ".json" } });
      return el("div", { className: "owner-actions" }, csv, json);
    };
    const withdrawControl = () => {
      if (!isMine) return null;
      const withdraw = el("button", { type: "button", className: "btn btn-secondary", text: "Withdraw " + formatUsd(num(snap.balance)) + " to my wallet" });
      withdraw.addEventListener("click", walletWithdraw);
      return el("div", { className: "owner-actions" }, withdraw);
    };
    if (!snap.sessions || !snap.sessions.length) {
      // a funded tab with no sessions still has an owner with money to take back
      tree.replaceChildren(...[el("p", { className: "muted", text: "This tab has no sessions yet. An owner opens one with a per-charge cap, a window cap and a lifetime cap." }), withdrawControl(), exportControl()].filter(Boolean));
      return;
    }
    const children = new Map();
    for (const s of snap.sessions) {
      const key = num(s.parent);
      if (!children.has(key)) children.set(key, []);
      children.get(key).push(s);
    }
    const seen = new Set();
    const nodeFor = (s) => {
      if (!s || seen.has(num(s.id))) return null;
      seen.add(num(s.id));
      const st = s.status || {};
      const live = typeof st.live === "boolean" ? st.live : Boolean(s.active);
      const remWin = num(s.remaining && s.remaining.window != null ? s.remaining.window : Math.max(0, num(s.windowCap) - num(s.windowSpent)));
      const remTotal = num(s.remaining && s.remaining.total != null ? s.remaining.total : Math.max(0, num(s.totalCap) - num(s.totalSpent)));
      const winCap = num(s.windowCap), totalCap = num(s.totalCap), ratio = winCap > 0 ? Math.max(0, Math.min(1, remWin / winCap)) : (totalCap > 0 ? Math.min(1, remTotal / totalCap) : 0);
      const badges = el("div", { className: "session-badges" },
        el("span", { className: "badge " + (live ? "badge-ok" : "badge-err"), text: live ? "Live" : (num(st.code) === 1 ? "Revoked" : (num(st.code) === 2 ? "Expired" : "Blocked")) }),
        num(s.depth) > 1 ? el("span", { className: "badge badge-accent", text: "Depth " + num(s.depth) }) : null,
        s.allowDelegate ? el("span", { className: "badge badge-muted", text: "Can delegate" }) : null
      );
      const label = s.labelText || (num(s.depth) === 1 ? "Root session" : "Sub-session");
      const bar = el("div", { className: "tree-bar" + (ratio < 0.2 ? " is-low" : "") }, el("i", null));
      bar.firstChild.style.width = (ratio * 100).toFixed(1) + "%";
      const allow = s.hasAllowlist == null ? "allowlist unknown" : (s.hasAllowlist ? "allowlist · " + num(s.allowlistCount) + " payee" + (num(s.allowlistCount) === 1 ? "" : "s") : "any registered payee");
      const node = el("div", { className: "tree-node " + (live ? "is-live" : "is-dead") },
        el("div", { className: "tree-head" }, el("span", { className: "tree-id", text: "#" + num(s.id) }), el("span", { className: "tree-label", text: label }), badges),
        el("div", { className: "tree-meta" }, "key ", explorerNode(explorer, "address", s.key), " · " + allow + (num(s.parent) > 0 ? " · parent #" + num(s.parent) : " · root")),
        el("div", { className: "tree-budgets" },
          el("div", { className: "tree-budget" }, el("span", { text: "Per charge" }), el("strong", { text: formatUsd(num(s.perChargeCap)) })),
          el("div", { className: "tree-budget" }, el("span", { text: "This window" }), el("strong", { text: formatUsd(remWin) + " of " + formatUsd(winCap) }), bar, el("span", { text: "epoch " + formatEpoch(num(s.epochLength)) })),
          el("div", { className: "tree-budget" }, el("span", { text: "Lifetime" }), el("strong", { text: formatUsd(remTotal) + " of " + formatUsd(totalCap) })),
          el("div", { className: "tree-budget" }, el("span", { text: "Expires" }), el("strong", { text: formatExpiry(s.expiresAt, Date.now() + serverOffsetMs), attrs: { "data-expires-at": String(s.expiresAt || "") } }))
        )
      );
      if (isMine && live) {
        const revoke = el("button", { type: "button", className: "btn btn-danger", text: "Revoke #" + num(s.id), attrs: { "data-revoke": String(num(s.id)) } });
        revoke.addEventListener("click", () => walletRevoke(num(s.id)));
        node.append(el("div", { className: "owner-actions" }, revoke));
      }
      const kids = (children.get(num(s.id)) || []).filter((c) => !seen.has(num(c.id)));
      const ul = el("ul", { className: "tree-list" });
      for (const c of kids) { const n = nodeFor(c); if (n) ul.append(n); }
      const item = el("li", { className: "tree-item" }, node);
      if (ul.childElementCount) item.append(ul);
      return item;
    };
    const roots = (children.get(0) || []).filter((s) => byId.has(num(s.id)));
    const list = el("ul", { className: "tree-list" });
    for (const r of roots) { const n = nodeFor(r); if (n) list.append(n); }
    // a session whose parent fell outside the window still has to be visible, not silently dropped
    const orphans = (snap.sessions || []).filter((s) => num(s.parent) > 0 && !byId.has(num(s.parent)));
    if (orphans.length) {
      const note = el("div", { className: "muted tree-legend", text: "Parent outside the read window — showing " + orphans.length + " detached session" + (orphans.length > 1 ? "s" : "") + "." });
      const extra = el("ul", { className: "tree-list" });
      for (const o of orphans) { const n = nodeFor(o); if (n) extra.append(n); }
      list.append(el("li", { className: "tree-item" }, note, extra));
    }
    const leftover = (snap.sessions || []).filter((s) => !seen.has(num(s.id)));
    for (const s of leftover) { const n = nodeFor(s); if (n) list.append(n); }
    tree.replaceChildren(list);
    tree.append(exportControl());
    const withdraw = withdrawControl();
    if (withdraw) tree.append(withdraw);
  }

  // ---------------------------------------------------------------------------
  // tUSD8 amounts and owner calldata: the page writes the same bytes cast would.
  // ---------------------------------------------------------------------------
  function units6(text) {
    const raw = String(text == null ? "" : text).trim().replace(/_/g, "");
    if (!/^\d*(\.\d{0,6})?$/.test(raw) || !raw.replace(".", "")) return null;
    const [whole, frac = ""] = raw.split(".");
    const value = BigInt((whole || "0") + (frac + "000000").slice(0, 6));
    return value > 0n ? value : null;
  }

  // openSession(address,uint16,(uint128,uint128,uint128,uint32,uint64,bool,bytes32),address[])
  // The tuple is static, so it sits in the head and only the payee array is dynamic.
  function encOpenSession(key, policy, allowPayees) {
    const head = [
      padAddress(key).slice(2).padStart(64, "0"),
      word(policy.parent || 0),
      word(policy.perChargeCap),
      word(policy.windowCap),
      word(policy.totalCap),
      word(policy.epochLength),
      word(policy.expiresAt),
      word(policy.allowDelegate ? 1 : 0),
      word(policy.label || 0),
      word(10 * 32), // offset of the payee array, past ten head words
    ];
    const tail = [word(allowPayees.length), ...allowPayees.map((a) => padAddress(a).slice(2).padStart(64, "0"))];
    return SELECTOR.openSession + head.join("") + tail.join("");
  }

  async function walletFund() {
    const snap = walletState.snapshot;
    const token = (lastState && lastState.token) || "";
    if (!snap || !snap.address) { walletSetStatus("Read your tab first.", "bad"); return; }
    if (!padAddress(token)) { walletSetStatus("The token address is not loaded yet.", "bad"); return; }
    const amount = units6($("fund-amount") ? $("fund-amount").value : "");
    if (amount == null) { walletSetStatus("Enter an amount like 0.50.", "bad"); return; }
    const approve = await walletSend(token, SELECTOR.approve + snap.address.slice(2).padStart(64, "0") + word(amount), "Approve " + formatUsd(Number(amount)));
    if (!approve) return;
    await walletSend(snap.address, SELECTOR.deposit + word(amount), "Deposit " + formatUsd(Number(amount)));
  }

  async function walletOpenSession() {
    const snap = walletState.snapshot;
    if (!snap || !snap.address) { walletSetStatus("Read your tab first.", "bad"); return; }
    const keyRaw = ($("session-key") && $("session-key").value.trim()) || walletState.account;
    const key = padAddress(keyRaw);
    if (!key) { walletSetStatus("The session key must be an address (0x… 40 hex).", "bad"); return; }
    const perCharge = units6($("session-per-charge").value);
    const windowCap = units6($("session-window").value);
    const totalCap = units6($("session-total").value);
    const days = Number(($("session-days") && $("session-days").value) || 0);
    if (perCharge == null || windowCap == null || totalCap == null) { walletSetStatus("Caps must be amounts like 0.10.", "bad"); return; }
    if (!(perCharge <= windowCap && windowCap <= totalCap)) {
      walletSetStatus("The contract refuses per-charge > per-hour > lifetime. Fix the three caps.", "bad");
      return;
    }
    if (!(days >= 1 && days <= 365)) { walletSetStatus("Choose between 1 and 365 days.", "bad"); return; }
    const policy = {
      parent: 0,
      perChargeCap: perCharge,
      windowCap,
      totalCap,
      epochLength: 3600,
      expiresAt: BigInt(Math.floor(Date.now() / 1000) + Math.round(days * 86400)),
      allowDelegate: $("session-delegate") ? $("session-delegate").checked : false,
      label: 0n,
    };
    const payees = $("session-allowlist") && $("session-allowlist").checked && snap.payeeRegistry
      ? [lastState.merchant || ""].filter(Boolean)
      : [];
    const data = encOpenSession(key, policy, payees);
    const tx = await walletSend(snap.address, data, "Open a session for " + shortHex(key));
    if (tx) walletSetStatus("Session opened for " + shortHex(key) + " — it is in the tree below.", "ok");
  }

  // ---------------------------------------------------------------------------
  // "Try it as the agent": a session for the visitor's own wallet, then a charge signed in it.
  // No key of ours, no test tokens, no gas for the visitor.
  // ---------------------------------------------------------------------------
  const TRY = { session: null };

  function tryStatus(text, kind) {
    const box = $("try-session-state");
    if (!box) return;
    box.className = "try-state" + (kind ? " is-" + kind : " muted");
    box.textContent = text || "";
  }

  function renderTry() {
    if (!$("try-section")) return;
    const connected = Boolean(walletState.account);
    const account = $("try-account");
    if (account) { account.textContent = connected ? walletState.account : "not connected"; account.className = "mono " + (connected ? "ok" : "muted"); }
    const connect = $("try-connect");
    if (connect) connect.textContent = connected ? "Reconnect" : "Connect wallet";
    const open = $("try-session");
    if (open) open.disabled = !connected || Boolean(TRY.session);
    renderTryBuys();
  }

  function renderTryBuys() {
    const box = $("try-buys");
    if (!box) return;
    const resources = (lastState && Array.isArray(lastState.resources)) ? lastState.resources : [];
    if (!resources.length) { box.replaceChildren(el("p", { className: "muted", text: "Loading the price list…" })); return; }
    const ready = Boolean(walletState.account && TRY.session);
    box.replaceChildren(...resources.map((r) => {
      const price = num(r.price);
      const btn = el("button", { type: "button", className: "btn btn-secondary", text: "Sign & buy", attrs: { disabled: ready ? null : "disabled" } });
      btn.addEventListener("click", () => tryBuy(r.path));
      return el("div", { className: "try-buy" },
        el("div", { className: "try-buy-info" },
          el("strong", { text: r.path }),
          el("span", { className: "muted", text: formatUsd(price) + " · " + (r.summary || "") })),
        btn);
    }));
  }

  async function openTrySession() {
    if (!walletState.account) { tryStatus("Connect a wallet first.", "bad"); return; }
    const btn = $("try-session");
    if (btn) btn.disabled = true;
    tryStatus("Asking the demo owner to open a session for " + shortHex(walletState.account) + "…");
    const res = await fetchJson("/demo/session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ address: walletState.account }),
      timeoutMs: 90000,
    });
    const d = res.data && typeof res.data === "object" ? res.data : null;
    if (!res.ok || !d || !d.sessionId) {
      tryStatus(extractError(res, "The demo owner could not open a session."), "bad");
      if (btn) btn.disabled = false;
      return;
    }
    TRY.session = d;
    tryStatus("Session #" + d.sessionId + " is yours: " + formatUsd(num(d.policy.perChargeCap)) + " per charge, " + formatUsd(num(d.policy.windowCap)) + " per hour, two hours, this merchant only.", "ok");
    const out = $("try-session-result");
    if (out) {
      out.hidden = false;
      out.className = "try-result is-ok";
      out.replaceChildren(el("div", { className: "verify-kv" },
        el("span", { text: "Session" }), el("div", { text: "#" + d.sessionId + " for " + shortHex(d.key) }),
        el("span", { text: "Transaction" }), el("div", null, explorerNode((lastState && lastState.explorer) || "", "tx", d.txHash)),
        el("span", { text: "Rules" }), el("div", { text: "per charge " + formatUsd(num(d.policy.perChargeCap)) + " · per hour " + formatUsd(num(d.policy.windowCap)) + " · lifetime " + formatUsd(num(d.policy.totalCap)) + " · expires in two hours" })));
    }
    renderTry();
    const tab = d.tab || (lastState && lastState.tab);
    if (tab) inspectTab(tab).catch(() => {});
    refreshState();
  }

  async function tryBuy(path) {
    const out = $("try-buy-result");
    const say = (text, kind) => {
      if (!out) return;
      out.hidden = false;
      out.className = "try-result" + (kind ? " is-" + kind : "");
      out.replaceChildren(el("p", { className: kind || "", text }));
    };
    if (!TRY.session || !walletState.account) { say("Open your session in step 2 first.", "bad"); return; }
    const p = walletProvider();
    if (!p) { say("No wallet in this browser.", "bad"); return; }
    say("Asking the merchant for the 402 terms…");
    const challenge = await fetchJson(path, { timeoutMs: 20000 });
    const body = challenge.data && typeof challenge.data === "object" ? challenge.data : null;
    const terms = body && Array.isArray(body.accepts) ? body.accepts[0] : null;
    if (!terms || !terms.eip712) { say(extractError(challenge, "The merchant did not return a challenge."), "bad"); return; }
    if (!onRightChain()) {
      await walletSwitchChain();
      if (!onRightChain()) { say("The wallet has to be on QDay Aevum (44005) so the signature carries the right chain id.", "bad"); return; }
    }
    const typed = {
      domain: terms.eip712.domain,
      types: { Charge: terms.eip712.types.Charge },
      primaryType: "Charge",
      message: {
        sessionId: String(TRY.session.sessionId),
        payee: terms.payTo,
        amount: String(terms.maxAmountRequired),
        orderId: terms.orderId,
        deadline: String(terms.deadline),
        memo: terms.memo,
      },
    };
    let signature;
    try {
      say("Sign the charge in your wallet — this is the only thing your key does.");
      signature = await p.request({ method: "eth_signTypedData_v4", params: [walletState.account, JSON.stringify(typed)] });
    } catch (err) {
      say(walletError(err), "bad");
      return;
    }
    const payload = {
      x402Version: 1,
      sessionId: Number(TRY.session.sessionId),
      payTo: terms.payTo,
      amount: String(terms.maxAmountRequired),
      orderId: terms.orderId,
      deadline: Number(terms.deadline),
      memo: terms.memo,
      signature,
    };
    say("Signed. The merchant is settling it on chain (a block takes a few seconds)…");
    const paid = await fetchJson(path, { headers: { "X-PAYMENT": btoa(JSON.stringify(payload)) }, timeoutMs: 120000 });
    const data = paid.data && typeof paid.data === "object" ? paid.data : null;
    if (paid.ok && data) {
      let receipt = null;
      try {
        const raw = paid.headers && paid.headers.get ? paid.headers.get("X-PAYMENT-RESPONSE") : null;
        if (raw) receipt = JSON.parse(atob(raw));
      } catch { receipt = null; }
      const rows = [el("p", { className: "ok", text: "Settled on chain. " + (receipt && receipt.amount ? formatUsd(Number(receipt.amount)) + " left session #" + TRY.session.sessionId : "The body below is the paid response.") })];
      if (receipt) {
        rows.push(el("div", { className: "verify-kv" },
          el("span", { text: "Transaction" }), el("div", null, explorerNode((lastState && lastState.explorer) || "", "tx", receipt.txHash)),
          el("span", { text: "Fee split" }), el("div", { className: "mono", text: "merchant " + formatUsd(Number(receipt.merchantAmount || 0)) + " · fee " + formatUsd(Number(receipt.fee || 0)) })));
      }
      const summary = data.data || data.result || data.body || null;
      rows.push(el("pre", { className: "try-data", text: JSON.stringify(summary || data, null, 2).slice(0, 1200) }));
      if (out) { out.hidden = false; out.className = "try-result is-ok"; out.replaceChildren(...rows); }
      refreshState();
      return;
    }
    // The challenge above is a normal 402 ("payment required"): the refusal that matters is the
    // one the *paid* request came back with, so it is read first and never masked by the challenge.
    const reason = (data && (data.error || data.reason || data.detail)) || (paid.error || "") || (body && body.error) || "";
    const detail = (data && data.detail) || (body && body.detail) || "";
    say("Refused: " + (reason || "the charge did not settle") + (detail ? " — " + detail : "") + ". Nothing left your tab; the cap that refused it is shown in the tree.", "bad");
    refreshState();
  }

  function initTry() {
    const connect = $("try-connect");
    if (connect) connect.addEventListener("click", async () => { await walletConnect(); renderTry(); });
    const open = $("try-session");
    if (open) open.addEventListener("click", openTrySession);
    renderTry();
  }

  function initWallet() {
    $("wallet-connect").addEventListener("click", walletConnect);
    $("wallet-switch").addEventListener("click", walletSwitchChain);
    $("wallet-create-tab").addEventListener("click", walletCreateTab);
    if ($("wallet-fund")) $("wallet-fund").addEventListener("click", walletFund);
    if ($("wallet-open-session")) $("wallet-open-session").addEventListener("click", walletOpenSession);
    $("wallet-inspect-mine").addEventListener("click", (ev) => {
      const addr = ev.currentTarget.dataset.address;
      if (addr) inspectTab(addr);
    });
    $("inspect-form").addEventListener("submit", (ev) => {
      ev.preventDefault();
      inspectTab($("inspect-address").value);
    });
    $("inspect-demo").addEventListener("click", () => {
      const tab = lastState && lastState.tab;
      if (tab) inspectTab(tab);
      else inspectError("The demo tab address is not loaded yet.");
    });
    const p = walletProvider();
    if (p) {
      // a wallet that is already authorised reports its account without a prompt
      Promise.resolve(p.request({ method: "eth_accounts" })).then(async (accounts) => {
        const list = Array.isArray(accounts) ? accounts : [];
        if (!list.length) return;
        walletState.account = list[0];
        await walletChain();
        renderWallet();
        await walletLoadTab();
      }).catch(() => {});
      if (typeof p.on === "function") {
        p.on("accountsChanged", (accounts) => {
          const list = Array.isArray(accounts) ? accounts : [];
          walletState.account = list[0] || "";
          walletState.snapshot = null;
          renderWallet();
          if (walletState.account) walletLoadTab(); else walletSetStatus("Wallet disconnected.", null);
        });
        p.on("chainChanged", (id) => { walletState.chainId = String(id || ""); renderWallet(); });
      }
    } else {
      walletSetStatus("No injected wallet in this browser. The inspector below needs none — it reads the chain server-side.", null);
    }
  }

  // ---- the policy lab: ask the contract, no wallet ----------------------
  // Every card is one free `previewCharge` eth_call against the tab's real session tree. The
  // verdict is the contract's, and the transaction under it is a mined answer of the same kind.
  // a 60-second demo epoch should not read as "0.016666666666666666h"
  function formatEpoch(seconds) {
    if (!seconds) return "—";
    if (seconds % 3600 === 0) return seconds / 3600 + "h";
    if (seconds % 60 === 0) return seconds / 60 + "m";
    return seconds + "s";
  }

  function labBadge(r) {
    if (!r) return el("span", { className: "badge badge-muted", text: "no answer" });
    return el("span", { className: r.allowed ? "badge badge-ok" : "badge badge-err",
      text: r.allowed ? "accepted" : "refused · code " + r.code });
  }

  function renderLabCard(sc, payload) {
    const r = sc.result || null;
    const card = el("article", { className: "lab-card" + (r && r.allowed ? " is-ok" : "") },
      el("div", { className: "lab-card-top" }, el("h3", { text: sc.title }), labBadge(r)),
      el("p", { className: "lab-ask", text: sc.ask })
    );
    if (!r) {
      card.append(el("p", { className: "lab-verdict bad", text: "The contract could not answer: " + (sc.error || "unknown error") }));
      return card;
    }
    if (r.allowed) {
      card.append(el("p", { className: "lab-verdict ok", text: "The contract would settle " + formatUsd(r.gross) + " — " + formatUsd(r.merchantNet) + " to the merchant, " + formatUsd(r.fee) + " to the facilitator, in one transaction." }));
    } else {
      const who = r.refusedByAncestor
        ? r.failingSessionName + " in this chain refuses it, not the session that signed — that sub-agent's own permit is still live."
        : (r.failingSessionName || sc.sessionName) + " refuses it.";
      card.append(el("p", { className: "lab-verdict bad", text: "Refused: " + r.reason + ". " + who }));
    }
    if (sc.note) card.append(el("p", { className: "lab-note muted", text: sc.note }));
    if (r.publishedHuman) {
      card.append(el("p", { className: "lab-note muted", text: "Published on chain: " + r.publishedHuman + " tUSD8 for " + (sc.resource || "this resource") + "." }));
    }
    if (sc.evidence) {
      const ev = sc.evidence;
      card.append(el("p", { className: "lab-evidence" },
        el("span", { className: "lab-evidence-label", text: r.allowed
          ? "The same kind of settlement, mined on chain (a different charge): "
          : ev.exact
            ? "This refusal, mined on chain (status 0, same tree and same amount): "
            : "The same refusal, mined on chain (a different charge, same outcome): " }),
        el("span", { text: ev.of + " — " }),
        el("span", { className: "mono", text: ev.error }),
        document.createTextNode(" "),
        explorerNode(payload.explorer, "tx", ev.tx, shortHex(ev.tx, 8, 6))
      ));
    }
    return card;
  }

  async function loadLab(force) {
    const meta = $("lab-meta"), box = $("lab-cards");
    meta.textContent = "Asking the contract…";
    const res = await fetchJson("/api/lab" + (force ? "?force=1" : ""), { timeoutMs: 25000 });
    const d = res.data && typeof res.data === "object" ? res.data : null;
    if (!res.ok || !d) {
      meta.textContent = "The contract could not be asked right now.";
      box.replaceChildren(el("p", { className: "bad", text: extractError(res, "No answer from the tab.") }));
      return;
    }
    const list = Array.isArray(d.scenarios) ? d.scenarios : [];
    meta.textContent = list.length
      ? list.length + " questions asked of block " + d.asOfBlock + " on chain " + d.chainId + " · quote() is a read, nothing was signed or spent"
      : "This tab has no session tree to ask about yet.";
    box.replaceChildren(...list.map((sc) => renderLabCard(sc, d)));
  }

  async function labAsk(sessionId, amount, payee, resource) {
    const box = $("lab-answer");
    box.hidden = false;
    box.className = "lab-answer muted";
    box.textContent = "Asking the contract…";
    const q = "/api/preview?session=" + encodeURIComponent(sessionId) + "&amount=" + encodeURIComponent(amount)
      + (payee ? "&payee=" + encodeURIComponent(payee) : "")
      + (resource ? "&resource=" + encodeURIComponent(resource) : "");
    const res = await fetchJson(q, { timeoutMs: 25000 });
    const d = res.data && typeof res.data === "object" ? res.data : null;
    if (!res.ok || !d) {
      box.className = "lab-answer bad";
      box.textContent = extractError(res, "The contract could not answer.");
      return;
    }
    if (d.allowed) {
      box.className = "lab-answer ok";
      box.textContent = "Accepted. " + formatUsd(d.gross) + " → " + formatUsd(d.merchantNet) + " merchant + " + formatUsd(d.fee)
        + " facilitator. Session " + d.sessionId + " is live; a signature would settle exactly this.";
      return;
    }
    box.className = "lab-answer bad";
    box.textContent = "Refused — code " + d.code + ", " + d.reason + ". "
      + (d.refusedByAncestor
        ? d.failingSessionName + " in this chain refuses it; session " + d.sessionId + " itself is still active."
        : "Named session: " + (d.failingSessionName || ("#" + d.sessionId)) + ".");
  }

  function initLab() {
    $("lab-refresh").addEventListener("click", () => loadLab(true));
    $("lab-form").addEventListener("submit", (ev) => {
      ev.preventDefault();
      const sid = $("lab-session").value.trim(), amount = $("lab-amount").value.trim(), payee = $("lab-payee").value.trim();
      const resource = ($("lab-resource") && $("lab-resource").value.trim()) || "";
      if (!/^\d{1,5}$/.test(sid) || !/^\d+(\.\d+)?$/.test(amount)) {
        const box = $("lab-answer");
        box.hidden = false;
        box.className = "lab-answer bad";
        box.textContent = "A session is a number and an amount is a decimal like 0.25.";
        return;
      }
      labAsk(sid, amount, payee, resource);
    });
    setTimeout(() => loadLab(false), 700);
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
    initWallet();
    initTry();
    initLab();
    refreshState();
    setInterval(refreshState, POLL_MS);
    setInterval(() => { if (lastState) updateCountdowns(); }, 1000);
  }

  init();
})();
