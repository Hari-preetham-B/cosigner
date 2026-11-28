"use strict";

let csrfToken = null;
let currentStatus = null;

const byId = (id) => document.getElementById(id);

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (options.method && options.method !== "GET") {
    headers["Content-Type"] = "application/json";
    headers["X-CSRF-Token"] = csrfToken || "";
  }

  const response = await fetch(path, {
    ...options,
    headers,
    credentials: "same-origin",
    cache: "no-store"
  });

  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(body.detail || `Request failed (${response.status})`);
  }
  return body;
}

function showMessage(message, isError = false) {
  byId("message").textContent = message;
  byId("message").style.color = isError ? "#ff9aa7" : "#a9c6f0";
}

function cell(row, value) {
  const td = document.createElement("td");
  td.textContent = value === null || value === undefined ? "" : String(value);
  row.appendChild(td);
  return td;
}

function makeTable(headers, rows) {
  const table = document.createElement("table");
  const thead = document.createElement("thead");
  const headerRow = document.createElement("tr");
  headers.forEach((header) => cell(headerRow, header));
  thead.appendChild(headerRow);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  if (!rows.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = headers.length;
    td.textContent = "No records.";
    tr.appendChild(td);
    tbody.appendChild(tr);
  } else {
    rows.forEach((row) => tbody.appendChild(row));
  }
  table.appendChild(tbody);
  return table;
}

function statusPill(value) {
  const span = document.createElement("span");
  span.className = "pill";
  span.textContent = value;
  if (value === "SUCCEEDED" || value === "RUNNING" || value === "VALID") {
    span.classList.add("good");
  }
  if (value === "HALTED" || value === "UNKNOWN" || value === "FAILED") {
    span.classList.add("bad");
  }
  return span;
}

function addButton(parent, label, callback, className = "secondary") {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.textContent = label;
  button.addEventListener("click", callback);
  parent.appendChild(button);
  return button;
}

function renderItems(items) {
  const rows = items.map((item) => {
    const tr = document.createElement("tr");
    cell(tr, item.creditor_name);
    cell(tr, `${item.currency} ${(item.amount_minor / 100).toFixed(2)}`);
    cell(tr, item.due_date);
    cell(tr, item.sender_auth_level);
    const stateCell = document.createElement("td");
    stateCell.appendChild(statusPill(item.state));
    tr.appendChild(stateCell);

    const actionCell = document.createElement("td");
    if (item.state === "READY" && currentStatus.dispatch_allowed) {
      addButton(actionCell, "Prepare intent", () => preparePayment(item.item_id));
    }
    tr.appendChild(actionCell);
    return tr;
  });

  byId("items").replaceChildren(
    makeTable(["Creditor", "Amount", "Due date", "Sender auth", "State", "Action"], rows)
  );
}

function renderEffects(effects) {
  const rows = effects.map((effect) => {
    const tr = document.createElement("tr");
    cell(tr, effect.effect_id);
    cell(tr, effect.reference);
    cell(tr, `${effect.currency} ${(effect.amount_minor / 100).toFixed(2)}`);
    const stateCell = document.createElement("td");
    stateCell.appendChild(statusPill(effect.state));
    tr.appendChild(stateCell);

    const actionCell = document.createElement("td");
    if (effect.state === "UNKNOWN") {
      addButton(actionCell, "Reconcile", () => reconcile(effect.effect_id));
    }
    if (effect.state === "INTENT" && currentStatus.dispatch_allowed) {
      addButton(actionCell, "Review & approve", () => reviewApproval(effect.effect_id));
    }
    tr.appendChild(actionCell);
    return tr;
  });

  byId("effects").replaceChildren(
    makeTable(["Effect", "Reference", "Amount", "State", "Action"], rows)
  );
}

function renderPayees(payees) {
  const rows = payees.map((payee) => {
    const tr = document.createElement("tr");
    cell(tr, payee.creditor_name);
    cell(tr, payee.currency);
    cell(tr, payee.payee_id);
    const statusCell = document.createElement("td");
    statusCell.appendChild(statusPill(payee.active ? "ACTIVE" : "INACTIVE"));
    tr.appendChild(statusCell);
    cell(tr, payee.version);
    return tr;
  });

  byId("payees").replaceChildren(
    makeTable(["Creditor", "Currency", "Payee ID", "Status", "Version"], rows)
  );
}

async function refreshDashboard() {
  try {
    const status = await api("/api/status");
    currentStatus = status;

    byId("connection").textContent = "Connected";
    byId("kill-state").textContent = status.kill_switch.state;
    byId("kill-reason").textContent = status.kill_switch.reason || (
      status.dispatch_allowed ? "Payment dispatch is enabled." : "Payment dispatch is blocked."
    );
    byId("item-count").textContent = status.items.length;
    byId("effect-count").textContent = status.effects.length;
    byId("payee-count").textContent = status.payees.length;

    byId("halt").disabled = !status.dispatch_allowed;
    byId("reset").disabled = status.kill_switch.state !== "HALTED";

    renderItems(status.items);
    renderEffects(status.effects);
    renderPayees(status.payees);
  } catch (error) {
    showMessage(error.message, true);
  }
}

async function preparePayment(itemId) {
  try {
    const result = await api(`/api/items/${encodeURIComponent(itemId)}/prepare`, {
      method: "POST",
      body: "{}"
    });
    const preview = result.preview;
    const details = [
      `Creditor: ${preview.creditor_name}`,
      `Amount: ${preview.currency} ${(preview.amount_minor / 100).toFixed(2)}`,
      `Due date: ${preview.due_date}`,
      `Reference: ${preview.reference}`,
      `Payee ID: ${preview.payee_id}`
    ].join("\n");

    showMessage(`Payment intent prepared: ${preview.effect_id}. Review it in Payment activity.`);
    window.alert(`Payment intent created. No payment was sent.\n\n${details}`);
    await refreshDashboard();
  } catch (error) {
    showMessage(error.message, true);
  }
}

async function reviewApproval(effectId) {
  const effect = currentStatus.effects.find((entry) => entry.effect_id === effectId);
  if (!effect) return;

  const payee = currentStatus.payees.find((entry) => entry.payee_id === effect.payee_id);
  const details = [
    `Effect: ${effect.effect_id}`,
    `Creditor: ${payee ? payee.creditor_name : effect.payee_id}`,
    `Amount: ${effect.currency} ${(effect.amount_minor / 100).toFixed(2)}`,
    `Reference: ${effect.reference}`,
    `Payee version: ${effect.payee_version}`,
    "",
    "This will submit one synthetic payment to the local sandbox."
  ].join("\n");

  if (!window.confirm(`${details}\n\nContinue to explicit approval?`)) return;
  const phrase = window.prompt("Type APPROVE PAYMENT to authorize this exact payment intent.");
  if (phrase !== "APPROVE PAYMENT") {
    showMessage("Approval cancelled. No payment was submitted.");
    return;
  }

  try {
    const response = await api(`/api/effects/${encodeURIComponent(effectId)}/approve`, {
      method: "POST",
      body: JSON.stringify({
        confirmation: phrase,
        request_hash: effect.request_hash
      })
    });
    showMessage(`Payment effect status: ${response.effect.state}`);
    await refreshDashboard();
  } catch (error) {
    showMessage(error.message, true);
    await refreshDashboard();
  }
}

async function reconcile(effectId) {
  if (!window.confirm("Look up this payment in the sandbox? This will not submit or retry a payment.")) {
    return;
  }
  try {
    const result = await api(`/api/effects/${encodeURIComponent(effectId)}/reconcile`, {
      method: "POST",
      body: "{}"
    });
    showMessage(`Reconciliation result: ${result.effect.state}`);
    await refreshDashboard();
  } catch (error) {
    showMessage(error.message, true);
  }
}

async function haltDispatch() {
  const reason = window.prompt("Reason for halting payment dispatch:");
  if (!reason || !reason.trim()) return;
  if (!window.confirm("Confirm HALT. New payment dispatch will be blocked.")) return;

  try {
    await api("/api/kill-switch/halt", {
      method: "POST",
      body: JSON.stringify({ reason: reason.trim() })
    });
    showMessage("Payment dispatch halted.");
    await refreshDashboard();
  } catch (error) {
    showMessage(error.message, true);
  }
}

async function resetDispatch() {
  if (!window.confirm("Reset the kill switch and re-enable payment dispatch?")) return;
  const phrase = window.prompt("Type RESET KILL SWITCH to confirm:");
  if (phrase !== "RESET KILL SWITCH") return;

  try {
    await api("/api/kill-switch/reset", {
      method: "POST",
      body: JSON.stringify({ confirmation: phrase })
    });
    showMessage("Kill switch reset. Payment dispatch is enabled.");
    await refreshDashboard();
  } catch (error) {
    showMessage(error.message, true);
  }
}

async function showDashboard() {
  byId("login-panel").classList.add("hidden");
  byId("dashboard").classList.remove("hidden");
  byId("logout").classList.remove("hidden");
  await refreshDashboard();
}

async function checkSession() {
  try {
    const session = await api("/api/session");
    csrfToken = session.csrf_token;
    if (session.authenticated) {
      await showDashboard();
    } else {
      byId("login-panel").classList.remove("hidden");
      byId("dashboard").classList.add("hidden");
    }
  } catch (error) {
    byId("connection").textContent = "Unavailable";
    showMessage(error.message, true);
  }
}

byId("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  byId("login-error").textContent = "";
  try {
    const result = await api("/api/login", {
      method: "POST",
      body: JSON.stringify({ owner_token: byId("owner-token").value })
    });
    csrfToken = result.csrf_token;
    byId("owner-token").value = "";
    await showDashboard();
  } catch (error) {
    byId("login-error").textContent = error.message;
  }
});

byId("logout").addEventListener("click", async () => {
  try {
    await api("/api/logout", { method: "POST", body: "{}" });
    csrfToken = null;
    byId("logout").classList.add("hidden");
    byId("dashboard").classList.add("hidden");
    byId("login-panel").classList.remove("hidden");
    showMessage("Signed out.");
  } catch (error) {
    showMessage(error.message, true);
  }
});

byId("refresh").addEventListener("click", refreshDashboard);
byId("halt").addEventListener("click", haltDispatch);
byId("reset").addEventListener("click", resetDispatch);

checkSession();
