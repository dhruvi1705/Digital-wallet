const state = {
  userId: "alice",
  users: [],
  wallet: null,
  filter: "all",
  balanceHidden: false,
  processing: false,
};
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const paise = (n) =>
  `₹${(n / 100).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const short = (n) => n / 100;
const escapeHtml = (s) =>
  String(s ?? "").replace(
    /[&<>'"]/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" })[
        c
      ],
  );
const uuid = () =>
  crypto.randomUUID
    ? crypto.randomUUID()
    : ([1e7] + -1e3 + -4e3 + -8e3 + -1e11).replace(/[018]/g, (c) =>
        (
          c ^
          (crypto.getRandomValues(new Uint8Array(1))[0] & (15 >> (c / 4)))
        ).toString(16),
      );
async function api(url, options = {}) {
  const r = await fetch(url, options);
  const d = await r.json().catch(() => ({ error: "Invalid server response" }));
  if (!r.ok) throw new Error(d.error || "Request failed");
  return d;
}
function toast(message, error = false) {
  const t = document.createElement("div");
  t.className = `toast${error ? " error" : ""}`;
  t.textContent = message;
  $("#toastRegion").appendChild(t);
  setTimeout(() => t.remove(), 3200);
}
function icons() {
  if (window.lucide) lucide.createIcons({ attrs: { "stroke-width": 1.7 } });
}

async function loadUsers() {
  state.users = await api("/api/users");
  const sel = $("#accountSwitch");
  sel.innerHTML = state.users
    .map(
      (u) =>
        `<option value="${u.id}">${u.name} · ${u.account_type === "merchant" ? "Merchant" : "Personal"}</option>`,
    )
    .join("");
  sel.value = state.userId;
}
async function loadWallet() {
  state.wallet = await api(`/api/wallet/${state.userId}`);
  const u = state.users.find((x) => x.id === state.userId) || {};
  if ($("#profileName")) $("#profileName").textContent = u.name || state.userId;
  if ($("#profileType"))
    $("#profileType").textContent =
      u.account_type === "merchant" ? "Merchant wallet" : "Personal wallet";
  if ($("#profileInitial"))
    $("#profileInitial").textContent = (u.name || "?")[0];
  if ($("#balanceValue"))
    $("#balanceValue").textContent = state.balanceHidden
      ? "••••••"
      : paise(state.wallet.balance_paise);
  if ($("#walletDetailBalance"))
    $("#walletDetailBalance").textContent = paise(state.wallet.balance_paise);
  if ($("#walletId"))
    $("#walletId").textContent = `VAULT-${state.userId.toUpperCase()}`;
  if ($("#walletDetailId"))
    $("#walletDetailId").textContent = `VAULT-${state.userId.toUpperCase()}`;
}
async function loadSummary() {
  const s = await api(`/api/transactions/${state.userId}/summary`);
  $("#receivedValue").textContent = paise(s.received_paise);
  $("#sentValue").textContent = paise(s.sent_paise);
  $("#transactionCount").textContent =
    s.transaction_count.toLocaleString("en-IN");
  drawChart(s.activity);
  drawBalanceChart(s.balance_history || []);
}

function partyInitial(name) {
  return (name || "V")
    .split(/\s+/)
    .map((x) => x[0])
    .slice(0, 2)
    .join("")
    .toUpperCase();
}
function transactionDirection(t) {
  if (t.transaction_type === "topup") return "incoming";
  if (t.sender_id === state.userId) return "outgoing";
  return "incoming";
}
function txName(t) {
  if (t.transaction_type === "topup") return "Simulated bank top-up";
  if (t.sender_id === state.userId) return t.receiver_name || "Recipient";
  return t.sender_name || "Sender";
}
function renderTable(rows, container, history = false) {
  if (!rows.length) {
    container.innerHTML = `<div class="empty-state"><i data-lucide="receipt-text"></i><h3>No transactions yet</h3><p>Wallet activity will appear here after a top-up or payment.</p></div>`;
    icons();
    return;
  }
  const out = `<div class="table-wrap"><table class="table"><thead><tr><th>Account</th><th>Type</th><th>ID</th><th>Date & time</th><th style="text-align:right">Amount</th><th>Status</th></tr></thead><tbody>${rows
    .map((t) => {
      const dir = transactionDirection(t);
      const sign = dir === "incoming" ? "+" : "−";
      const date = new Date(t.created_at + "Z");
      return `<tr class="table-row-click" data-tx="${t.id}"><td><div class="party"><div class="party-avatar">${partyInitial(txName(t))}</div><div><strong>${escapeHtml(txName(t))}</strong><small>${t.transaction_type === "topup" ? "Bank funding" : dir === "incoming" ? "Received" : "Sent"}</small></div></div></td><td>${t.transaction_type === "topup" ? "Top-up" : t.transaction_type === "payment" ? "Merchant payment" : "Transfer"}</td><td class="mono">${t.id.slice(0, 8)}</td><td>${date.toLocaleDateString("en-IN", { day: "2-digit", month: "short" })}, ${date.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" })}</td><td class="amount ${dir}">${sign}${paise(t.amount_paise)}</td><td><span class="status">Successful</span></td></tr>`;
    })
    .join("")}</tbody></table></div>`;
  container.innerHTML = out;
  $$(".table-row-click").forEach(
    (r) =>
      (r.onclick = () =>
        showTransactionDetail(rows.find((t) => t.id === r.dataset.tx))),
  );
}
async function loadTransactions() {
  const search = $("#transactionSearch")?.value || "";
  const rows = await api(
    `/api/transactions/${state.userId}?filter=${state.filter}&search=${encodeURIComponent(search)}&limit=100`,
  );
  renderTable(rows.slice(0, 5), $("#recentTable"), false);
  renderTable(rows, $("#historyTable"), true);
}

function drawChart(activity) {
  const c = $("#activityChart"),
    ctx = c.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const rect = c.getBoundingClientRect();
  c.width = rect.width * dpr;
  c.height = 180 * dpr;
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, rect.width, 180);
  const data =
    activity && activity.length
      ? activity
      : [{ day: "Today", income: 0, expenditure: 0 }];
  const labels = data.map((x) => (x.day === undefined ? "" : x.day.slice(5)));
  const income = data.map((x) => x.income / 100),
    expense = data.map((x) => x.expenditure / 100);
  const max = Math.max(...income, ...expense, 100);
  const left = 28,
    bottom = 150,
    top = 18,
    width = rect.width - left - 12,
    height = bottom - top;
  ctx.strokeStyle = "#EDF0EA";
  ctx.lineWidth = 1;
  for (let i = 0; i < 4; i++) {
    const y = top + (height * i) / 3;
    ctx.beginPath();
    ctx.moveTo(left, y);
    ctx.lineTo(rect.width - 10, y);
    ctx.stroke();
  }
  function line(vals, color) {
    ctx.beginPath();
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    vals.forEach((v, i) => {
      const x =
        left +
        (vals.length === 1 ? width / 2 : (width * i) / (vals.length - 1));
      const y = bottom - (v / max) * height;
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    });
    ctx.stroke();
    vals.forEach((v, i) => {
      const x =
          left +
          (vals.length === 1 ? width / 2 : (width * i) / (vals.length - 1)),
        y = bottom - (v / max) * height;
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc(x, y, 3, 0, Math.PI * 2);
      ctx.fill();
    });
  }
  line(income, "#9CB5A0");
  line(expense, "#17382D");
  ctx.fillStyle = "#87938D";
  ctx.font = "9px Manrope";
  labels.forEach((l, i) => {
    const x =
      left +
      (labels.length === 1 ? width / 2 : (width * i) / (labels.length - 1));
    ctx.fillText(l, x - 10, bottom + 18);
  });
}
function drawBalanceChart(history) {
  const c = $("#balanceChart"),
    ctx = c.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const rect = c.getBoundingClientRect();
  c.width = rect.width * dpr;
  c.height = 120 * dpr;
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, rect.width, 120);
  const data =
    history && history.length
      ? history
      : [{ timestamp: "Today", balance_paise: 0 }];
  const labels = data.map((x) =>
    typeof x.timestamp === "string" && x.timestamp !== "Today"
      ? x.timestamp.slice(5, 10)
      : "Today",
  );
  const balances = data.map((x) => (x.balance_paise || 0) / 100);
  const max = Math.max(...balances, 100);
  const left = 28,
    bottom = 100,
    top = 20,
    width = rect.width - left - 12,
    height = bottom - top;
  ctx.strokeStyle = "#EDF0EA";
  ctx.lineWidth = 1;
  for (let i = 0; i < 4; i++) {
    const y = top + (height * i) / 3;
    ctx.beginPath();
    ctx.moveTo(left, y);
    ctx.lineTo(rect.width - 10, y);
    ctx.stroke();
  }
  function area(vals, color) {
    ctx.beginPath();
    ctx.fillStyle = color;
    ctx.moveTo(left, bottom);
    vals.forEach((v, i) => {
      const x =
        left +
        (vals.length === 1 ? width / 2 : (width * i) / (vals.length - 1));
      const y = bottom - (v / max) * height;
      ctx.lineTo(x, y);
    });
    ctx.lineTo(width + left, bottom);
    ctx.fill();
  }
  area(balances, "#9CB5A0");
  ctx.fillStyle = "#87938D";
  ctx.font = "9px Manrope";
  labels.forEach((l, i) => {
    const x =
      left +
      (labels.length === 1 ? width / 2 : (width * i) / (labels.length - 1));
    ctx.fillText(l, x - 10, bottom + 18);
  });
}

async function refreshAll() {
  await loadWallet();
  await loadSummary();
  await loadTransactions();
  if ($("#integrityView").classList.contains("active")) await loadIntegrity();
}
async function loadIntegrity() {
  const r = await api("/api/integrity");
  const ok = r.status === "verified";
  $("#integrityGrid").innerHTML =
    `<article class="integrity-card status-card ${ok ? "" : "attention"}"><span>Ledger reconciliation status</span><strong>${ok ? "Verified · All records reconciled" : "Attention required"}</strong></article><article class="integrity-card"><span>Total wallet funds</span><strong>${paise(r.wallet_total_paise)}</strong></article><article class="integrity-card"><span>Total external funding</span><strong>${paise(r.external_funding_paise)}</strong></article><article class="integrity-card"><span>Total ledger debits</span><strong>${paise(r.total_debits)}</strong></article><article class="integrity-card"><span>Total ledger credits</span><strong>${paise(r.total_credits)}</strong></article><article class="integrity-card"><span>Ledger difference</span><strong>${paise(Math.abs(r.ledger_difference))}</strong></article><article class="integrity-card"><span>Negative balance violations</span><strong>${r.negative_balance_violations}</strong></article><article class="integrity-card"><span>Duplicate transaction violations</span><strong>${r.duplicate_transaction_violations}</strong></article><article class="integrity-card"><span>Wallet-to-ledger mismatches</span><strong>${r.wallet_ledger_mismatches}</strong></article><article class="integrity-card"><span>Last reconciliation time</span><strong>${new Date(r.last_reconciliation_time).toLocaleString("en-IN")}</strong></article>`;
}

function openView(name) {
  $$(".view").forEach((v) => v.classList.remove("active"));
  $(`#${name}View`)?.classList.add("active");
  $$(".nav-item").forEach((n) =>
    n.classList.toggle("active", n.dataset.view === name),
  );
  const titles = {
    overview: "Overview",
    transactions: "Transactions",
    wallet: "Wallet",
    integrity: "Ledger & Integrity",
    reliability: "Reliability Lab",
  };
  $("#pageTitle").textContent = titles[name];
  $("#sidebar").classList.remove("open");
  if (name === "integrity") loadIntegrity();
}

function openModal(type) {
  if (state.processing) return;
  const back = $("#modalBackdrop"),
    body = $("#modalBody");
  back.hidden = false;
  const u = state.users.find((x) => x.id === state.userId) || {};
  $("#modalEyebrow").textContent =
    type === "topup"
      ? "Simulated bank funding"
      : type === "payment"
        ? "Merchant payment"
        : "Wallet transfer";
  $("#modalTitle").textContent =
    type === "topup"
      ? "Add money"
      : type === "payment"
        ? "Pay Shop"
        : "Send money";
  if (type === "topup") {
    body.innerHTML = `<form class="modal-form" id="actionForm"><div class="field"><label>Selected wallet</label><div class="wallet-picker"><div class="party-avatar">${u.name?.[0] || "?"}</div><div><strong>${u.name || ""}</strong><small>Available ${paise(state.wallet.balance_paise)}</small></div></div></div><div class="field"><label for="topupAmount">Amount</label><input id="topupAmount" name="amount" inputmode="decimal" placeholder="0.00" autocomplete="off"><div class="quick-amounts"><button type="button" data-amount="100">₹100</button><button type="button" data-amount="500">₹500</button><button type="button" data-amount="1000">₹1,000</button><button type="button" data-amount="2000">₹2,000</button></div></div><div class="field"><label>Funding method</label><div class="bank-method"><i data-lucide="landmark"></i><div><strong>Simulated bank account</strong><small>Demo funds only · No real money</small></div></div></div><div class="form-error" id="formError"></div><button class="submit-btn" type="submit">Confirm ₹ top-up</button></form>`;
    $$("[data-amount]").forEach(
      (b) =>
        (b.onclick = () => {
          $("#topupAmount").value = b.dataset.amount;
          updateTopupButton();
        }),
    );
    $("#topupAmount").oninput = updateTopupButton;
    $("#actionForm").onsubmit = (e) => submitTopup(e);
  } else {
    const recipients = state.users.filter(
      (x) =>
        x.id !== state.userId &&
        (type === "payment" ? x.account_type === "merchant" : true),
    );
    body.innerHTML = `<form class="modal-form" id="actionForm"><div class="field"><label>${type === "payment" ? "Merchant" : "Recipient"}</label><div class="recipient-list">${recipients.map((r) => `<button type="button" class="recipient-option ${r.id === recipients[0]?.id ? "selected" : ""}" data-recipient="${r.id}"><div class="party-avatar">${partyInitial(r.name)}</div><div><strong>${r.name}</strong><small>${r.account_type === "merchant" ? "Merchant" : "Personal wallet"}</small></div></button>`).join("")}</div></div><div class="field"><label for="payAmount">Amount</label><input id="payAmount" name="amount" inputmode="decimal" placeholder="0.00"><small style="display:block;color:#7C8981;margin-top:6px">Available balance: ${paise(state.wallet.balance_paise)}</small></div><div class="field"><label for="payNote">Payment note <span style="color:#87938D">(optional)</span></label><input id="payNote" maxlength="120" placeholder="What is this for?"></div><div class="summary-row"><span>Recipient</span><strong id="recipientSummary">${recipients[0]?.name || "None"}</strong></div><div class="summary-row total"><span>Total</span><strong id="paymentSummary">₹0.00</strong></div><div class="form-error" id="formError"></div><button class="submit-btn" type="submit">Confirm ${type === "payment" ? "payment" : "transfer"}</button></form>`;
    $$(".recipient-option").forEach(
      (b) =>
        (b.onclick = () => {
          $$(".recipient-option").forEach((x) =>
            x.classList.remove("selected"),
          );
          b.classList.add("selected");
          $("#recipientSummary").textContent =
            state.users.find((u) => u.id === b.dataset.recipient)?.name || "";
        }),
    );
    $("#payAmount").oninput = () =>
      ($("#paymentSummary").textContent = isNaN(
        short(Number($("#payAmount").value)),
      )
        ? "₹0.00"
        : paise(Math.round(Number($("#payAmount").value) * 100)));
    $("#actionForm").onsubmit = (e) => submitTransfer(e, type);
  }
  icons();
}
function updateTopupButton() {
  const v = Number($("#topupAmount").value || 0);
  const btn = $("#actionForm .submit-btn");
  if (btn)
    btn.textContent = `Confirm ${Number.isFinite(v) && v > 0 ? "₹" + v.toLocaleString("en-IN") : "₹"} top-up`;
}
function closeModal() {
  $("#modalBackdrop").hidden = true;
}

async function submitTopup(e) {
  e.preventDefault();
  if (state.processing) return;
  const amount = $("#topupAmount").value,
    error = $("#formError");
  error.textContent = "";
  try {
    state.processing = true;
    const btn = $("#actionForm .submit-btn");
    btn.disabled = true;
    btn.textContent = "Processing…";
    await api("/api/wallet/topup", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": uuid(),
      },
      body: JSON.stringify({ user_id: state.userId, amount }),
    });
    closeModal();
    toast("Money added successfully");
    await refreshAll();
    showReceipt({
      transaction_type: "topup",
      amount_paise: Math.round(Number(amount) * 100),
      sender_name: "Simulated bank",
      receiver_name: (state.users.find((u) => u.id === state.userId) || {})
        .name,
      created_at: new Date().toISOString(),
      id: crypto.randomUUID ? crypto.randomUUID() : uuid(),
    });
  } catch (err) {
    error.textContent = err.message;
    toast(err.message, true);
  } finally {
    state.processing = false;
  }
}
async function submitTransfer(e, type) {
  e.preventDefault();
  if (state.processing) return;
  const selected = $(".recipient-option.selected"),
    recipient = selected?.dataset.recipient,
    amount = $("#payAmount").value,
    error = $("#formError");
  error.textContent = "";
  if (!recipient) {
    error.textContent = "Select a recipient";
    return;
  }
  try {
    state.processing = true;
    const btn = $("#actionForm .submit-btn");
    btn.disabled = true;
    btn.textContent = "Processing…";
    const tx = await api("/api/wallet/transfer", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": uuid(),
      },
      body: JSON.stringify({
        sender_id: state.userId,
        recipient_id: recipient,
        amount,
        operation: type === "payment" ? "payment" : "transfer",
        note: $("#payNote").value,
      }),
    });
    closeModal();
    toast(
      tx.duplicate
        ? "Original transaction returned"
        : type === "payment"
          ? "Payment successful"
          : "Transfer successful",
    );
    await refreshAll();
    showReceipt(tx);
  } catch (err) {
    error.textContent = err.message;
    toast(err.message, true);
  } finally {
    state.processing = false;
  }
}

function showReceipt(tx) {
  const txId = tx.id || tx.transaction_id || "";
  const date = tx.created_at
    ? new Date(
        tx.created_at.endsWith("Z") || tx.created_at.includes("+")
          ? tx.created_at
          : tx.created_at + "Z",
      )
    : new Date();
  const sender =
    tx.sender_name ||
    (state.users.find((u) => u.id === tx.sender_id) || {}).name ||
    "Alice";
  const recipient =
    tx.receiver_name ||
    (state.users.find((u) => u.id === tx.receiver_id) || {}).name ||
    "Recipient";
  $("#receiptBody").innerHTML =
    `<div class="receipt-amount">${paise(tx.amount_paise)}</div><div class="receipt-details"><div class="receipt-row"><span>Sender</span><strong>${escapeHtml(sender)}</strong></div><div class="receipt-row"><span>Recipient</span><strong>${escapeHtml(recipient)}</strong></div><div class="receipt-row"><span>Transaction ID</span><strong class="mono" id="receiptTxId">${escapeHtml(txId)}</strong></div><div class="receipt-row"><span>Date & time</span><strong>${date.toLocaleString("en-IN")}</strong></div><div class="receipt-row"><span>Transaction type</span><strong>${tx.transaction_type === "topup" ? "Simulated top-up" : tx.transaction_type === "payment" ? "Merchant payment" : "Transfer"}</strong></div><div class="receipt-actions"><button class="copy-btn" id="copyTx">Copy transaction ID</button><button class="primary-btn" id="receiptClose">Close</button></div></div>`;
  $("#receiptBackdrop").hidden = false;
  $("#copyTx").onclick = async () => {
    await navigator.clipboard.writeText(txId);
    toast("Transaction ID copied");
  };
  $("#receiptClose").onclick = () => ($("#receiptBackdrop").hidden = true);
}
async function showTransactionDetail(tx) {
  try {
    const data = await api(`/api/transactions/${state.userId}/${tx.id}/audit`);
    const t = data.transaction;
    const ledgerRows = data.ledger_entries
      .map(
        (e) =>
          `<div class="audit-row"><span>${escapeHtml(e.entry_type)} · ${escapeHtml(e.account_id)}</span><strong>${paise(e.amount_paise)}</strong></div>`,
      )
      .join("");
    const auditRows = data.audit_events.length
      ? data.audit_events
          .map(
            (e) =>
              `<div class="audit-row"><span>${escapeHtml(e.event_type)}<small>${escapeHtml(e.created_at)}</small></span><strong>${escapeHtml(e.details || "Recorded")}</strong></div>`,
          )
          .join("")
      : `<div class="empty-state"><h3>No audit events recorded</h3><p>This transaction has no matching application audit event.</p></div>`;
    $("#auditBody").innerHTML =
      `<div class="audit-details"><div class="receipt-row"><span>Transaction ID</span><strong class="mono">${escapeHtml(t.id)}</strong></div><div class="receipt-row"><span>Idempotency key</span><strong class="mono">${escapeHtml(t.idempotency_key || "Not recorded")}</strong></div><div class="receipt-row"><span>Sender</span><strong>${escapeHtml(t.sender_name || "Simulated bank")}</strong></div><div class="receipt-row"><span>Recipient</span><strong>${escapeHtml(t.receiver_name || "—")}</strong></div><div class="receipt-row"><span>Amount</span><strong>${paise(t.amount_paise)}</strong></div><div class="receipt-row"><span>Status</span><strong>${escapeHtml(t.status)}</strong></div><div class="receipt-row"><span>Timestamp</span><strong>${new Date(t.created_at + "Z").toLocaleString("en-IN")}</strong></div><h3>Ledger entries</h3>${ledgerRows || '<p class="muted">No ledger entries</p>'}<h3>Recorded audit events</h3>${auditRows}</div>`;
    $("#auditBackdrop").hidden = false;
  } catch (err) {
    toast(err.message, true);
  }
}

async function runReliability() {
  const btn = $("#runReliability");
  btn.disabled = true;
  btn.textContent = "Running isolated test…";
  try {
    const payload = await api("/api/reliability/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        scenario: $("#labScenario").value,
        initial_balance: $("#labInitial").value,
        payment_amount: $("#labAmount").value,
        requests: $("#labRequests").value,
      }),
    });
    const r = payload.reconciliation;
    $("#labResults").innerHTML =
      `<div class="lab-result-grid"><article><span>Successful requests</span><strong>${payload.successful_requests}</strong></article><article><span>Rejected requests</span><strong>${payload.rejected_requests}</strong></article><article><span>Duplicate requests</span><strong>${payload.duplicate_requests}</strong></article><article><span>Execution duration</span><strong>${payload.execution_duration_ms} ms</strong></article><article><span>Alice final balance</span><strong>${paise(payload.final_balances.alice)}</strong></article><article><span>Bob final balance</span><strong>${paise(payload.final_balances.bob)}</strong></article><article><span>Missing funds</span><strong>${paise(payload.missing_funds_paise)}</strong></article><article><span>Reconciliation</span><strong class="${r.status === "verified" ? "ok-text" : "error-text"}">${r.status === "verified" ? "Verified" : "Attention"}</strong></article></div><p class="lab-disclaimer">Isolated temporary database · ${payload.transaction_count} simulated transaction records · no demonstration balances modified</p>`;
  } catch (err) {
    $("#labResults").innerHTML =
      `<div class="empty-state"><h3>Simulation failed</h3><p>${escapeHtml(err.message)}</p></div>`;
  } finally {
    btn.disabled = false;
    btn.textContent = "Run isolated simulation";
  }
}

async function init() {
  icons();
  $("#currentDate").textContent = new Date().toLocaleDateString("en-IN", {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
  });

  $("#accountSwitch").onchange = (e) => {
    state.userId = e.target.value;
    refreshAll().catch((err) => toast(err.message, true));
  };
  document.addEventListener("click", (event) => {
    const viewButton = event.target.closest("[data-view]");
    if (viewButton) openView(viewButton.dataset.view);
    const modalButton = event.target.closest("[data-modal]");
    if (modalButton) openModal(modalButton.dataset.modal);
  });
  $("#closeModal").onclick = closeModal;
  $("#modalBackdrop").onclick = (e) => {
    if (e.target === e.currentTarget) closeModal();
  };
  $("#closeReceipt").onclick = () => ($("#receiptBackdrop").hidden = true);
  $("#receiptBackdrop").onclick = (e) => {
    if (e.target === e.currentTarget) e.currentTarget.hidden = true;
  };
  $("#toggleBalance").onclick = () => {
    state.balanceHidden = !state.balanceHidden;
    $("#balanceValue").textContent = state.balanceHidden
      ? "••••••"
      : paise(state.wallet.balance_paise);
  };
  $("#menuBtn").onclick = () => $("#sidebar").classList.toggle("open");
  $("#transactionSearch").oninput = loadTransactions;
  $$("#filters button").forEach(
    (b) =>
      (b.onclick = () => {
        $$("#filters button").forEach((x) => x.classList.remove("active"));
        b.classList.add("active");
        state.filter = b.dataset.filter;
        loadTransactions();
      }),
  );
  $("#refreshIntegrity").onclick = loadIntegrity;
  $("#runReliability").onclick = runReliability;
  $("#exportTransactions").onclick = () =>
    (window.location.href = `/api/transactions/${state.userId}/export`);
  $("#closeAudit").onclick = () => ($("#auditBackdrop").hidden = true);
  $("#auditBackdrop").onclick = (e) => {
    if (e.target === e.currentTarget) e.currentTarget.hidden = true;
  };
  window.onresize = () => {
    if (state.wallet) refreshAll().catch(() => {});
  };

  try {
    await loadUsers();
    await refreshAll();
  } catch (err) {
    toast(
      "Live wallet data could not be loaded. Check that Python app.py is running.",
      true,
    );
  }
  icons();
}
window.addEventListener("DOMContentLoaded", init);
