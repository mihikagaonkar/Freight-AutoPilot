/**
 * FreightPay Autopilot — vanilla JS. Same-origin API (FastAPI).
 */
(function () {
  const API = "";

  const SAMPLE = {
    invoice: {
      invoice_number: "INV-DEMO-1",
      carrier_name: "ACME Lines",
      shipment_id: "SHP-9000",
      total_amount: "2550.00",
      line_items: [{ description: "Linehaul", amount: "2000.00" }],
      accessorial_charges: [{ code: "LIFTGATE", amount: "550.00" }],
    },
    shipment: {
      shipment_id: "SHP-9000",
      origin: "Dallas, TX",
      destination: "Phoenix, AZ",
      delivery_status: "DELIVERED",
      agreed_rate: "2000.00",
    },
    contract: {
      carrier_name: "ACME Lines",
      lane: "DAL-PHX",
      contracted_rate: "2000.00",
      tolerance_thresholds: { rate_abs: "50.00", rate_pct: "0" },
      accessorial_rules: [{ code: "LIFTGATE", max_amount: "500.00", allowed: true }],
    },
  };

  let lastInvoiceId = null;

  function $(sel) {
    return document.querySelector(sel);
  }

  async function loadDashboard() {
    const filter = $("#dash-filter").value;
    setMsg("#dash-msg", "", true);
    $("#dash-table-wrap").innerHTML = '<p class="empty">Loading…</p>';
    try {
      let url = "/api/invoices";
      if (filter) url += "?status=" + encodeURIComponent(filter);
      const rows = await fetchJson(url);
      if (!rows.length) {
        $("#dash-table-wrap").innerHTML = '<p class="empty">No rows.</p>';
        return;
      }
      let html =
        "<table><thead><tr><th>ID</th><th>Invoice #</th><th>Carrier</th><th>Engine</th><th>Lifecycle</th><th>Decision at</th></tr></thead><tbody>";
      rows.forEach((r) => {
        html += `<tr><td>${escapeHtml(String(r.id))}</td><td>${escapeHtml(r.invoice_number || "—")}</td><td>${escapeHtml(r.carrier_name || "—")}</td><td>${escapeHtml(r.engine_decision || "—")}</td><td>${escapeHtml(r.lifecycle_status || "—")}</td><td>${escapeHtml(formatTs(r.decision_at))}</td></tr>`;
      });
      html += "</tbody></table>";
      $("#dash-table-wrap").innerHTML = html;
    } catch (e) {
      $("#dash-table-wrap").innerHTML = "";
      setMsg("#dash-msg", e.message, false);
    }
  }

  function showView(name) {
    document.querySelectorAll(".view").forEach((v) => v.classList.remove("is-visible"));
    const el = document.getElementById("view-" + name);
    if (el) el.classList.add("is-visible");
    document.querySelectorAll(".nav-btn").forEach((b) => {
      b.classList.toggle("is-active", b.getAttribute("data-view") === name);
    });
    if (name === "dashboard") loadDashboard();
  }

  function auditStepLine(row) {
    const op = row.output_parsed;
    let detail = "";
    if (op && typeof op === "object" && !Array.isArray(op)) {
      if (op.detail) detail = op.detail;
      else if (op.rule_id != null)
        detail = String(op.rule_id) + (op.passed === false ? " · failed" : " · ok");
      else detail = JSON.stringify(op).slice(0, 400);
    } else if (row.output_json) {
      detail = String(row.output_json).slice(0, 400);
    }
    return {
      step: row.step_name || "—",
      source: row.source || "",
      when: row.timestamp || "",
      detail,
    };
  }

  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => showView(btn.getAttribute("data-view")));
  });

  async function fetchJson(url, opts) {
    const r = await fetch(API + url, {
      ...opts,
      headers: { "Content-Type": "application/json", ...(opts && opts.headers) },
    });
    const text = await r.text();
    let data;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = text;
    }
    if (!r.ok) {
      const msg = (data && data.detail) || text || r.statusText;
      throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
    }
    return data;
  }

  function formatTs(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  }

  function money(x) {
    if (x === undefined || x === null) return "—";
    const n = parseFloat(String(x).replace(/,/g, ""));
    if (Number.isNaN(n)) return String(x);
    return n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function sumLines(inv) {
    if (!inv || !inv.line_items) return 0;
    return inv.line_items.reduce((s, li) => s + parseFloat(li.amount || 0), 0);
  }

  function sumAcc(inv) {
    if (!inv || !inv.accessorial_charges) return 0;
    return inv.accessorial_charges.reduce((s, a) => s + parseFloat(a.amount || 0), 0);
  }

  function badgeClass(decision) {
    if (decision === "AUTO_APPROVE") return "badge badge-ok";
    if (decision === "REVIEW_REQUIRED") return "badge badge-review";
    return "badge badge-dispute";
  }

  function statusClass(sev, passed) {
    if (passed) return "status-pill status-pass";
    if (sev === "warn") return "status-pill status-warn";
    return "status-pill status-fail";
  }

  function renderComparison(dux, result) {
    const inv = dux && dux.invoice;
    const co = dux && dux.contract;
    const sh = dux && dux.shipment;
    const re = (result && result.rule_engine) || {};
    const ai = (result && result.ai_reasoning) || {};
    const steps = re.audit_steps || [];
    const decision = (re.decision || result.decision || "").toString();

    const base = sumLines(inv);
    const accTot = sumAcc(inv);

    let html = "";

    html += `<div class="panel"><h2>Engine decision</h2>`;
    html += `<p><span class="${badgeClass(decision)}">${escapeHtml(decision || "—")}</span></p>`;
    if (result.entity_link) {
      html += `<p class="meta-line"><strong>Invoice #</strong> ${escapeHtml(result.entity_link.invoice_number || "—")} · <strong>Carrier</strong> ${escapeHtml(result.entity_link.carrier_name || "—")} · <strong>Shipment</strong> ${escapeHtml(result.entity_link.shipment_key || "—")}</p>`;
    }
    html += `</div>`;

    html += `<div class="panel"><h2>Invoice vs contract</h2><div class="compare-grid">`;

    html += `<div class="compare-card"><h3>Invoice</h3>`;
    if (inv) {
      html += `<p class="meta-line"><strong>Number</strong> ${escapeHtml(inv.invoice_number)}</p>`;
      html += `<p class="meta-line"><strong>Carrier</strong> ${escapeHtml(inv.carrier_name)}</p>`;
      html += `<p class="meta-line"><strong>Shipment ID</strong> ${escapeHtml(inv.shipment_id || "—")}</p>`;
      html += `<p class="meta-line"><strong>Total</strong> ${money(inv.total_amount)}</p>`;
      html += `<p class="meta-line"><strong>Base (lines)</strong> ${money(base)}</p>`;
      html += `<p class="meta-line"><strong>Accessorials</strong> ${money(accTot)}</p>`;
      if (inv.line_items && inv.line_items.length) {
        html += `<table><thead><tr><th>Line</th><th>Amount</th></tr></thead><tbody>`;
        inv.line_items.forEach((li) => {
          html += `<tr><td>${escapeHtml(li.description || "—")}</td><td>${money(li.amount)}</td></tr>`;
        });
        html += `</tbody></table>`;
      }
      if (inv.accessorial_charges && inv.accessorial_charges.length) {
        html += `<table style="margin-top:0.5rem"><thead><tr><th>Code</th><th>Amount</th></tr></thead><tbody>`;
        inv.accessorial_charges.forEach((a) => {
          html += `<tr><td>${escapeHtml(a.code)}</td><td>${money(a.amount)}</td></tr>`;
        });
        html += `</tbody></table>`;
      }
    } else {
      html += `<p class="empty">No invoice in payload.</p>`;
    }
    html += `</div>`;

    html += `<div class="compare-card"><h3>Contract & execution</h3>`;
    if (co) {
      html += `<p class="meta-line"><strong>Carrier</strong> ${escapeHtml(co.carrier_name)}</p>`;
      html += `<p class="meta-line"><strong>Lane</strong> ${escapeHtml(co.lane || "—")}</p>`;
      html += `<p class="meta-line"><strong>Contracted rate</strong> ${money(co.contracted_rate)}</p>`;
      html += `<p class="meta-line"><strong>Tolerance</strong> ${escapeHtml(JSON.stringify(co.tolerance_thresholds))}</p>`;
      if (co.accessorial_rules && co.accessorial_rules.length) {
        html += `<table><thead><tr><th>Code</th><th>Max</th><th>Allowed</th></tr></thead><tbody>`;
        co.accessorial_rules.forEach((r) => {
          html += `<tr><td>${escapeHtml(r.code)}</td><td>${money(r.max_amount)}</td><td>${r.allowed ? "Yes" : "No"}</td></tr>`;
        });
        html += `</tbody></table>`;
      }
    } else {
      html += `<p class="empty">No contract in payload.</p>`;
    }
    if (sh) {
      html += `<p class="meta-line" style="margin-top:0.75rem"><strong>Shipment</strong> ${escapeHtml(sh.shipment_id)} · ${escapeHtml(sh.delivery_status || "")}</p>`;
      if (sh.agreed_rate != null) html += `<p class="meta-line"><strong>Agreed rate</strong> ${money(sh.agreed_rate)}</p>`;
    }
    html += `</div></div>`;

    if (co && inv) {
      const delta = base - parseFloat(co.contracted_rate || 0);
      html += `<div class="panel"><h2>Rate check</h2><table><tbody>`;
      html += `<tr><td>Base freight (sum of lines)</td><td>${money(base)}</td></tr>`;
      html += `<tr><td>Contracted rate</td><td>${money(co.contracted_rate)}</td></tr>`;
      html += `<tr><td>Delta (base − contract)</td><td>${money(delta)}</td></tr>`;
      html += `</tbody></table></div>`;
    }

    html += `<div class="panel"><h2>Rule engine</h2><table><thead><tr><th>Rule</th><th>Status</th><th>Detail</th></tr></thead><tbody>`;
    steps.forEach((s) => {
      const st = s.passed ? "Pass" : s.severity === "warn" ? "Warn" : "Fail";
      html += `<tr><td>${escapeHtml(s.rule_id)}</td><td class="${statusClass(s.severity, s.passed)}">${st}</td><td>${escapeHtml(s.detail || "")}</td></tr>`;
    });
    html += `</tbody></table></div>`;

    html += `<div class="panel"><h2>AI reasoning</h2>`;
    html += `<div class="metrics">`;
    html += `<div class="metric"><div class="metric-label">Severity</div><div class="metric-val">${escapeHtml(String(ai.severity || "—"))}</div></div>`;
    html += `<div class="metric"><div class="metric-label">Confidence</div><div class="metric-val">${ai.confidence != null ? Math.round(ai.confidence * 100) + "%" : "—"}</div></div>`;
    html += `</div>`;
    html += `<p class="ai-explain">${escapeHtml(ai.explanation || "—")}</p>`;
    if (ai.risk_factors && ai.risk_factors.length) {
      html += `<p><strong>Risk factors</strong></p><ul class="risk-list">`;
      ai.risk_factors.forEach((rf) => {
        html += `<li>${escapeHtml(String(rf))}</li>`;
      });
      html += `</ul>`;
    }
    if (ai.recommended_action) {
      html += `<p><strong>Recommended action</strong> ${escapeHtml(ai.recommended_action)}</p>`;
    }
    html += `</div>`;

    html += `<details class="tech"><summary>Technical JSON</summary><pre>${escapeHtml(JSON.stringify(result, null, 2))}</pre></details>`;

    return html;
  }

  function escapeHtml(s) {
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function parseDuxText() {
    const raw = $("#dux-json").value.trim();
    if (!raw) throw new Error("Paste DUX JSON first.");
    return JSON.parse(raw);
  }

  function setMsg(id, text, ok) {
    const el = $(id);
    if (!text) {
      el.innerHTML = "";
      return;
    }
    el.className = "msg " + (ok ? "msg-ok" : "msg-error");
    el.textContent = text;
  }

  $("#dux-json").value = JSON.stringify(SAMPLE, null, 2);

  $("#btn-ingest").addEventListener("click", async () => {
    setMsg("#review-msg", "", true);
    try {
      const body = parseDuxText();
      const res = await fetchJson("/ingest", { method: "POST", body: JSON.stringify(body) });
      lastInvoiceId = res.invoice_id;
      $("#ingest-hint").textContent = "Last ingested invoice_id: " + lastInvoiceId + " — click Evaluate ingested.";
      $("#human-actions").hidden = false;
      setMsg("#review-msg", "Ingested invoice_id " + lastInvoiceId, true);
    } catch (e) {
      setMsg("#review-msg", e.message, false);
    }
  });

  $("#btn-eval-ingested").addEventListener("click", async () => {
    setMsg("#review-msg", "", true);
    $("#result-root").innerHTML = "";
    if (!lastInvoiceId) {
      setMsg("#review-msg", "Ingest first or use one-shot evaluate.", false);
      return;
    }
    try {
      const data = await fetchJson("/evaluate/" + lastInvoiceId, { method: "POST" });
      const dux = parseDuxText();
      $("#result-root").innerHTML = renderComparison(dux, data.result);
      lastInvoiceId = data.result.persistence && data.result.persistence.invoice_id;
      $("#human-actions").hidden = false;
      setMsg("#review-msg", "Evaluation complete.", true);
    } catch (e) {
      setMsg("#review-msg", e.message, false);
    }
  });

  $("#btn-one-shot").addEventListener("click", async () => {
    setMsg("#review-msg", "", true);
    $("#result-root").innerHTML = "";
    try {
      const body = parseDuxText();
      const data = await fetchJson("/v1/evaluate", { method: "POST", body: JSON.stringify(body) });
      lastInvoiceId = data.result.persistence && data.result.persistence.invoice_id;
      $("#ingest-hint").textContent = lastInvoiceId ? "invoice_id: " + lastInvoiceId : "";
      $("#result-root").innerHTML = renderComparison(body, data.result);
      $("#human-actions").hidden = false;
      setMsg("#review-msg", "Evaluation complete.", true);
    } catch (e) {
      setMsg("#review-msg", e.message, false);
    }
  });

  $("#btn-approve").addEventListener("click", async function () {
    if (!lastInvoiceId) {
      alert("No invoice id — run an evaluation first.");
      return;
    }
    try {
      await fetchJson("/approve/" + lastInvoiceId, { method: "POST" });
      alert("Recorded APPROVED.");
    } catch (e) {
      alert(e.message);
    }
  });
  $("#btn-dispute").addEventListener("click", async function () {
    if (!lastInvoiceId) {
      alert("No invoice id — run an evaluation first.");
      return;
    }
    try {
      await fetchJson("/dispute/" + lastInvoiceId, { method: "POST" });
      alert("Recorded DISPUTE.");
    } catch (e) {
      alert(e.message);
    }
  });
  $("#btn-review").addEventListener("click", async function () {
    if (!lastInvoiceId) {
      alert("No invoice id — run an evaluation first.");
      return;
    }
    try {
      await fetchJson("/review/" + lastInvoiceId, { method: "POST" });
      alert("Recorded REVIEW.");
    } catch (e) {
      alert(e.message);
    }
  });

  $("#dash-refresh").addEventListener("click", loadDashboard);
  $("#dash-filter").addEventListener("change", loadDashboard);

  $("#btn-load-audit").addEventListener("click", async () => {
    const id = parseInt($("#audit-id").value, 10);
    setMsg("#audit-msg", "", true);
    $("#audit-root").innerHTML = "";
    if (!id || id < 1) {
      setMsg("#audit-msg", "Enter a valid invoice ID.", false);
      return;
    }
    try {
      const data = await fetchJson("/audit/" + id);
      const steps = Array.isArray(data) ? data : [];
      if (!steps.length) {
        $("#audit-root").innerHTML = '<p class="empty">No audit steps for this invoice.</p>';
        return;
      }
      let html = '<div class="panel"><h2>Trail</h2><ol class="audit-steps">';
      steps.forEach((row) => {
        const s = auditStepLine(row);
        html += `<li class="audit-step-item"><div class="audit-step-head"><span class="audit-kind">${escapeHtml(s.source)}</span> <strong>${escapeHtml(s.step)}</strong>`;
        if (s.when) html += ` <span class="audit-when">${escapeHtml(formatTs(s.when))}</span>`;
        html += `</div>`;
        if (s.detail) html += `<p class="audit-detail">${escapeHtml(s.detail)}</p>`;
        html += `</li>`;
      });
      html += "</ol></div>";
      html += `<details class="tech"><summary>Technical JSON</summary><pre>${escapeHtml(JSON.stringify(data, null, 2))}</pre></details>`;
      $("#audit-root").innerHTML = html;
    } catch (e) {
      setMsg("#audit-msg", e.message, false);
    }
  });
})();