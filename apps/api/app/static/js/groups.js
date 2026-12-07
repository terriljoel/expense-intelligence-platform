"use strict";

// Expense groups: trips, events, shared costs (specs/groups GR13-GR15).
(() => {
  const $g = (selector) => document.querySelector(selector);
  const app = () => window.expenseApp;
  const esc = (value) => app().escapeHtml(value);
  const groupState = { groups: [], nets: {}, group: null, bills: [], balance: null, candidates: [] };

  const me = () => app().state.user.user_id;
  const kindLabel = { trip: "Trip", event: "Event", flat: "Shared flat", other: "Other" };
  // Households I can open; someone in several gets the GR14/GR15 choices.
  const myHouseholds = () => (app().state.households || []).filter((h) => ["owner", "member"].includes(h.role));
  const householdName = (id) => myHouseholds().find((h) => h.household_id === id)?.name || "another household";
  const person = (id) => groupState.group?.people.find((p) => p.user_id === id);
  const personName = (id) => {
    const found = person(id) || groupState.balance?.people.find((p) => p.user_id === id);
    return `${found?.display_name || "Someone"}${id === me() ? " (you)" : ""}`;
  };
  const signed = (value, currency) => `${Number(value) > 0 ? "+" : Number(value) < 0 ? "−" : ""}${app().money(Math.abs(Number(value)), currency)}`;

  async function load() {
    groupState.groups = await app().api("/groups");
    const balances = await Promise.all(groupState.groups.map((group) => app().api(`/groups/${group.id}/balance`).catch(() => null)));
    groupState.nets = Object.fromEntries(groupState.groups.map((group, index) => [group.id, balances[index]?.people.find((p) => p.user_id === me())?.net ?? null]));
    renderList();
    const form = $g("#group-create-form");
    if (!form.elements.currency.value) form.elements.currency.value = app().state.households.find((h) => h.is_active)?.default_currency || "EUR";
    if (groupState.group && !$g("#group-detail").hidden) await openGroup(groupState.group.id);
  }

  function renderList() {
    const { groups, nets } = groupState;
    $g("#group-count").textContent = `${groups.length} group${groups.length === 1 ? "" : "s"}`;
    $g("#group-list").innerHTML = groups.map((group) => {
      const net = nets[group.id];
      const status = group.status === "closed" ? `<span class="status">Closed</span>`
        : net === null || Number(net) === 0 ? `<span class="status">Settled</span>`
          : Number(net) > 0 ? `<span class="status ok plain-case">You get back ${app().money(net, group.currency)}</span>`
            : `<span class="status bad plain-case">You owe ${app().money(-net, group.currency)}</span>`;
      const dates = group.starts_on ? ` · ${app().formatDate(group.starts_on)}${group.ends_on ? ` – ${app().formatDate(group.ends_on)}` : ""}` : "";
      return `<button class="setting-item group-row" type="button" data-open-group="${group.id}"><span class="line-copy"><strong>${esc(group.name)}</strong><small>${kindLabel[group.kind] || "Group"}${dates} · ${group.people.length} people · ${esc(group.household_name)}</small></span><span class="line-actions">${status}</span></button>`;
    }).join("") || `<p class="muted">No groups yet. Create one for your next trip or event.</p>`;
  }

  async function openGroup(id) {
    const [group, bills, balance] = await Promise.all([
      app().api(`/groups/${id}`), app().api(`/groups/${id}/bills`), app().api(`/groups/${id}/balance`),
    ]);
    Object.assign(groupState, { group, bills, balance });
    groupState.candidates = group.can_manage && group.status === "open" ? await app().api(`/groups/${id}/candidates`) : [];
    $g("#group-index").hidden = true;
    $g("#group-detail").hidden = false;
    renderDetail();
    await renderBillForm();
  }

  function closeGroup() {
    groupState.group = null;
    $g("#group-detail").hidden = true;
    $g("#group-index").hidden = false;
    load().catch((error) => app().notify(error.message, true));
  }

  function renderDetail() {
    const { group, balance } = groupState;
    const open = group.status === "open";
    $g("#group-kind").textContent = kindLabel[group.kind] || "Group";
    $g("#group-name").textContent = group.name;
    const dates = group.starts_on ? `${app().formatDate(group.starts_on)}${group.ends_on ? ` – ${app().formatDate(group.ends_on)}` : ""} · ` : "";
    const manager = group.people.find((p) => p.is_manager);
    $g("#group-meta").textContent = `${dates}${group.currency} · home: ${group.household_name} · managed by ${manager?.display_name || "someone"}`;
    $g("#group-status").textContent = open ? "Open" : "Closed";
    $g("#group-status").className = `status ${open ? "ok" : ""}`;
    $g("#group-toggle-status").hidden = !group.can_manage;
    $g("#group-toggle-status").textContent = open ? "Close group" : "Reopen group";
    $g("#group-delete").hidden = !group.can_manage || groupState.bills.length > 0;
    $g("#group-bill-card").hidden = !open;

    // People, grouped by their own household (home household first).
    const byHousehold = new Map();
    group.people.forEach((p) => {
      const key = p.household_name || "Other";
      if (!byHousehold.has(key)) byHousehold.set(key, []);
      byHousehold.get(key).push(p);
    });
    $g("#group-people-count").textContent = `${group.people.length} people`;
    $g("#group-people").innerHTML = [...byHousehold].map(([name, people]) => `<div class="group-household"><span class="muted">${esc(name)}</span>${people.map((p) => `<span class="group-chip">${esc(p.display_name || "Someone")}${p.user_id === me() ? " (you)" : ""}${p.role === "guest" ? " · guest" : ""}${p.is_manager ? " · manager" : ""}${group.can_manage && open && !p.is_manager ? `<button class="chip-remove" type="button" data-remove-person="${p.user_id}" aria-label="Remove ${esc(p.display_name || "this person")}">×</button>` : ""}</span>`).join("")}</div>`).join("");
    const personForm = $g("#group-person-form");
    personForm.hidden = !groupState.candidates.length;
    personForm.elements.user_id.innerHTML = groupState.candidates.map((c) => `<option value="${c.user_id}">${esc(c.display_name || "Someone")}${c.role === "guest" ? " (guest)" : ""}${c.household_name ? ` · ${esc(c.household_name)}` : ""}</option>`).join("");

    const shareForm = $g("#group-my-share-form");
    shareForm.hidden = myHouseholds().length < 2 || !person(me());
    shareForm.elements.household_id.innerHTML = `<option value="">Where each bill is recorded</option>${myHouseholds().map((h) => `<option value="${h.household_id}">${esc(h.name)}</option>`).join("")}`;
    shareForm.elements.household_id.value = group.my_share_household_id || "";

    const mine = balance.people.find((p) => p.user_id === me());
    const net = Number(mine?.net || 0);
    $g("#group-kpis").innerHTML = [
      ["Group total", app().money(balance.total, group.currency), `${groupState.bills.filter((b) => b.status === "approved").length} bills`, true],
      ["Your share", app().money(mine?.share || 0, group.currency), "counts in your dashboard"],
      ["You paid", app().money(mine?.paid || 0, group.currency), `${groupState.bills.filter((b) => b.paid_by.some((p) => p.user_id === me())).length} bills`],
      [net < 0 ? "You owe" : "You get back", app().money(Math.abs(net), group.currency), net ? "see Settle up" : "all square"],
    ].map(([label, value, meta, accent]) => `<div class="kpi-card${accent ? " accent" : ""}"><span class="kpi-label">${label}</span><strong class="kpi-value">${value}</strong><span class="kpi-meta">${meta}</span></div>`).join("");

    renderBills();
    renderChart();
    renderSettle();
  }

  function renderBills() {
    const { group, bills } = groupState;
    $g("#group-bill-count").textContent = `${bills.length} bill${bills.length === 1 ? "" : "s"}`;
    $g("#group-bills").innerHTML = bills.map((bill) => {
      const everyone = bill.shares.length === group.people.length;
      const split = everyone ? `All ${bill.shares.length}` : bill.shares.map((s) => esc(s.display_name || "Someone")).join(", ");
      const mineShare = bill.shares.find((s) => s.user_id === me());
      const where = bill.is_ours ? "" : ` <span class="muted">· ${esc(bill.household_name)}</span>`;
      const draft = bill.status === "draft" ? ` <span class="status">Draft</span>` : "";
      const title = bill.is_ours ? `<button class="text-button" type="button" data-open-receipt="${bill.id}">${esc(bill.description || "Receipt")}</button>` : `<strong>${esc(bill.description || "Bill")}</strong>`;
      return `<tr><td>${app().formatDate(bill.purchase_date)}</td><td>${title}${where}${draft}</td><td>${bill.paid_by.map((p) => esc(p.display_name || "Someone")).join(", ")}</td><td>${split}</td><td class="num">${app().money(bill.total, bill.currency)}</td><td class="num">${mineShare ? app().money(mineShare.amount, bill.currency) : "—"}</td></tr>`;
    }).join("") || `<tr><td colspan="6" class="muted">No bills yet.</td></tr>`;
  }

  // Diverging bars: gets back (right, #00a888) and owes (left, #f47230).
  function renderChart() {
    const { group, balance } = groupState;
    const people = balance.people;
    const max = Math.max(...people.map((p) => Math.abs(Number(p.net))), 0);
    $g("#group-chart").innerHTML = max ? people.map((p) => {
      const net = Number(p.net);
      const width = `${(Math.abs(net) / max) * 100}%`;
      const tip = `${personName(p.user_id)}: paid ${app().money(p.paid, group.currency)}, share ${app().money(p.share, group.currency)}, settled ${app().money(Number(p.sent) - Number(p.received), group.currency)}`;
      return `<div class="group-bar-row" title="${esc(tip)}"><span class="group-bar-name"><strong>${esc(personName(p.user_id))}</strong><small>${esc(p.household_name || "")}</small></span><span class="group-bar-left">${net < 0 ? `<i class="group-bar owes" style="width:${width}"></i>` : ""}</span><span class="group-bar-right">${net > 0 ? `<i class="group-bar gets" style="width:${width}"></i>` : ""}</span><span class="group-bar-value"><strong>${signed(net, group.currency)}</strong><small>paid ${Number(p.paid).toFixed(2)} · share ${Number(p.share).toFixed(2)}</small></span></div>`;
    }).join("") : `<p class="muted">Everyone is square.</p>`;
    const totals = {};
    people.forEach((p) => { const key = p.household_name || "Other"; totals[key] = (totals[key] || 0) + Number(p.share); });
    $g("#group-household-totals").textContent = Object.keys(totals).length > 1
      ? `By household: ${Object.entries(totals).map(([name, amount]) => `${name} ${app().money(amount, group.currency)}`).join(" · ")}. Each household's dashboard counts only its own people's shares.`
      : "";
  }

  function renderSettle() {
    const { group, balance } = groupState;
    $g("#group-suggestions").innerHTML = balance.suggestions.map((t, index) => {
      const mayRecord = group.can_manage || [t.from_user_id, t.to_user_id].includes(me());
      return `<div class="line-item"><div class="line-copy"><strong>${esc(personName(t.from_user_id))} pays ${esc(personName(t.to_user_id))}</strong></div><div class="line-actions"><span class="receipt-amount">${app().money(t.amount, group.currency)}</span>${mayRecord ? `<button class="icon-button" type="button" data-record-transfer="${index}">Mark as paid</button>` : ""}</div></div>`;
    }).join("") || `<p class="muted">Nothing to settle.</p>`;
    $g("#group-settlements").innerHTML = balance.settlements.map((s) => `<div class="line-item"><div class="line-copy"><strong>${esc(personName(s.from_user_id))} paid ${esc(personName(s.to_user_id))} ${app().money(s.amount, s.currency)}</strong><small>${app().formatDate(s.settled_on)}${s.note ? ` · ${esc(s.note)}` : ""}</small></div></div>`).join("") || `<p class="muted">No payments recorded yet.</p>`;
  }

  // The add-bill form (GR4, GR14).
  async function renderBillForm() {
    const form = $g("#group-bill-form");
    const { group } = groupState;
    if (!form.elements.purchase_date.value) form.elements.purchase_date.value = app().today();
    const current = app().state.user.household_id;
    const recordLabel = $g("#group-record-in-label");
    recordLabel.hidden = myHouseholds().length < 2;
    const previous = form.elements.record_in_household_id.value;
    form.elements.record_in_household_id.innerHTML = myHouseholds().map((h) => `<option value="${h.household_id}">${esc(h.name)}${h.household_id === current ? " (current)" : ""}</option>`).join("");
    form.elements.record_in_household_id.value = previous || current;
    const recordIn = form.elements.record_in_household_id.value || current;
    // Payers: me; here also our guests, and for an owner our other members.
    const members = app().state.members || [];
    const payers = group.people.filter((p) => {
      if (p.user_id === me()) return true;
      if (recordIn !== current) return false;
      const member = members.find((m) => m.user_id === p.user_id);
      return member && member.role !== "linked" && (member.role === "guest" || app().canAdministerHousehold());
    });
    const payer = form.elements.payer_user_id.value;
    form.elements.payer_user_id.innerHTML = payers.map((p) => `<option value="${p.user_id}">${esc(p.display_name || "Someone")}${p.user_id === me() ? " (you)" : ""}${p.role === "guest" ? " (guest)" : ""}</option>`).join("");
    form.elements.payer_user_id.value = payers.some((p) => p.user_id === payer) ? payer : me();
    await renderMethods();
    const people = $g("#group-bill-people");
    const ticked = new Set([...people.querySelectorAll("input[type=checkbox]:checked")].map((box) => box.value));
    const fresh = !people.children.length;
    people.innerHTML = group.people.map((p) => `<div class="split-member"><label class="split-check"><input type="checkbox" value="${p.user_id}" ${fresh || ticked.has(p.user_id) ? "checked" : ""} /> ${esc(p.display_name || "Someone")}${p.user_id === me() ? " (you)" : ""}${p.household_name ? ` <small class="muted">· ${esc(p.household_name)}</small>` : ""}</label><input type="number" step="0.01" min="0" inputmode="decimal" data-share-value="${p.user_id}" aria-label="Amount for ${esc(p.display_name || "this person")}" /></div>`).join("");
    updateBillHint();
  }

  async function renderMethods() {
    const form = $g("#group-bill-form");
    const current = app().state.user.household_id;
    const recordIn = form.elements.record_in_household_id.value || current;
    const payer = form.elements.payer_user_id.value;
    const isGuest = person(payer)?.role === "guest";
    $g("#group-method-label").hidden = isGuest;
    let methods = [];
    if (!isGuest && payer === me()) {
      methods = await app().api(`/groups/${groupState.group.id}/my-payment-methods?household_id=${recordIn}`);
    } else if (!isGuest) {
      methods = (app().state.methods || []).filter((m) => m.user_id === payer && m.is_active);
    }
    form.elements.payment_method_id.innerHTML = methods.map((m) => `<option value="${m.id}">${esc(m.name)}${m.last_four ? ` •••• ${esc(m.last_four)}` : ""}</option>`).join("") || `<option value="">No payment method</option>`;
  }

  function billSelection() {
    const form = $g("#group-bill-form");
    const type = form.elements.split_type.value;
    return [...$g("#group-bill-people").querySelectorAll("input[type=checkbox]:checked")].map((box) => {
      const value = $g(`[data-share-value="${box.value}"]`).value;
      return { user_id: box.value, value: type === "equal" || value === "" ? null : value };
    });
  }

  function updateBillHint() {
    const form = $g("#group-bill-form");
    const type = form.elements.split_type.value;
    const amount = Number(form.elements.amount.value || 0);
    $g("#group-bill-people").querySelectorAll("[data-share-value]").forEach((input) => {
      const box = $g(`#group-bill-people input[type=checkbox][value="${input.dataset.shareValue}"]`);
      input.hidden = type === "equal";
      input.disabled = !box.checked;
      input.placeholder = type === "percentage" ? "%" : "0.00";
    });
    const chosen = billSelection();
    let hint = "";
    if (!chosen.length) hint = "Tick at least one person.";
    else if (type === "equal" && amount) hint = `${app().money(amount / chosen.length, groupState.group.currency)} each.`;
    else if (type === "fixed") {
      const sum = chosen.reduce((total, s) => total + Number(s.value || 0), 0);
      hint = Math.abs(sum - amount) < 0.005 ? "Amounts add up." : `Amounts add up to ${app().money(sum, groupState.group.currency)} of ${app().money(amount, groupState.group.currency)}.`;
    } else if (type === "percentage") {
      const sum = chosen.reduce((total, s) => total + Number(s.value || 0), 0);
      hint = Math.abs(sum - 100) < 0.005 ? "Percentages add up to 100." : `Percentages add up to ${sum}%.`;
    }
    $g("#group-bill-hint").textContent = hint;
  }

  // Receipt detail: put a receipt into a group, choose where my share counts.
  async function renderReceiptGroup(receipt) {
    const form = $g("#receipt-group-form");
    if (!form) return;
    if (!groupState.groups.length) groupState.groups = await app().api("/groups").catch(() => []);
    const options = groupState.groups.filter((g) => g.id === receipt.group_id || (g.status === "open" && g.currency === receipt.currency));
    form.elements.group_id.innerHTML = `<option value="">No group</option>${options.map((g) => `<option value="${g.id}">${esc(g.name)}${g.status === "closed" ? " (closed)" : ""}</option>`).join("")}`;
    form.elements.group_id.value = receipt.group_id || "";
    form.elements.group_id.disabled = receipt.status === "voided";
    const several = myHouseholds().length > 1;
    $g("#receipt-my-share-label").hidden = !several;
    form.elements.my_share_household_id.innerHTML = `<option value="keep">Keep as it is</option><option value="">Default</option>${myHouseholds().map((h) => `<option value="${h.household_id}">${esc(h.name)}</option>`).join("")}`;
    form.elements.my_share_household_id.value = "keep";
  }

  function bind() {
    $g("#group-create-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const form = event.currentTarget;
      const data = new FormData(form);
      const body = { name: data.get("name"), kind: data.get("kind"), currency: data.get("currency"), starts_on: data.get("starts_on") || null, ends_on: data.get("ends_on") || null };
      const group = await app().run(() => app().api("/groups", { method: "POST", body: JSON.stringify(body) }), "Group created").catch(() => null);
      if (group) { form.reset(); await openGroup(group.id); }
    });
    $g("#group-list").addEventListener("click", (event) => {
      const row = event.target.closest("[data-open-group]");
      if (row) openGroup(row.dataset.openGroup).catch((error) => app().notify(error.message, true));
    });
    $g("#back-to-groups").addEventListener("click", closeGroup);
    $g("#group-toggle-status").addEventListener("click", async () => {
      const { group } = groupState;
      const action = group.status === "open" ? "close" : "reopen";
      if (action === "close" && !confirm(`Close ${group.name}? No new bills or people; payments can still be recorded.`)) return;
      const result = await app().run(() => app().api(`/groups/${group.id}/${action}`, { method: "POST" }), action === "close" ? "Group closed" : "Group reopened").catch(() => null);
      if (result) await openGroup(group.id);
    });
    $g("#group-delete").addEventListener("click", async () => {
      const { group } = groupState;
      if (!confirm(`Delete ${group.name}?`)) return;
      const result = await app().run(() => app().api(`/groups/${group.id}`, { method: "DELETE" }), "Group deleted").catch(() => false);
      if (result !== false) closeGroup();
    });
    $g("#group-person-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const userId = event.currentTarget.elements.user_id.value;
      const result = await app().run(() => app().api(`/groups/${groupState.group.id}/people`, { method: "POST", body: JSON.stringify({ user_id: userId }) }), "Added to the group").catch(() => false);
      if (result !== false) await openGroup(groupState.group.id);
    });
    $g("#group-people").addEventListener("click", async (event) => {
      const button = event.target.closest("[data-remove-person]");
      if (!button) return;
      const result = await app().run(() => app().api(`/groups/${groupState.group.id}/people/${button.dataset.removePerson}`, { method: "DELETE" }), "Removed from the group").catch(() => false);
      if (result !== false) await openGroup(groupState.group.id);
    });
    $g("#group-my-share-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const value = event.currentTarget.elements.household_id.value || null;
      const result = await app().run(() => app().api(`/groups/${groupState.group.id}/my-share`, { method: "PUT", body: JSON.stringify({ household_id: value }) }), value ? `Your shares in this group now count in ${householdName(value)}` : "Your shares count where each bill is recorded").catch(() => false);
      if (result !== false) await openGroup(groupState.group.id);
    });
    const billForm = $g("#group-bill-form");
    billForm.addEventListener("change", (event) => {
      if (["record_in_household_id"].includes(event.target.name)) { renderBillForm().catch((error) => app().notify(error.message, true)); return; }
      if (event.target.name === "payer_user_id") renderMethods().catch((error) => app().notify(error.message, true));
      updateBillHint();
    });
    billForm.addEventListener("input", updateBillHint);
    billForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const data = new FormData(billForm);
      const current = app().state.user.household_id;
      const recordIn = data.get("record_in_household_id") || current;
      const payer = data.get("payer_user_id");
      const body = {
        description: data.get("description"),
        amount: data.get("amount"),
        purchase_date: data.get("purchase_date"),
        category: data.get("category") || "other",
        payer_user_id: payer,
        payment_method_id: person(payer)?.role === "guest" ? null : data.get("payment_method_id") || null,
        split_type: data.get("split_type"),
        shares: billSelection(),
        record_in_household_id: recordIn === current ? null : recordIn,
      };
      const bill = await app().run(() => app().api(`/groups/${groupState.group.id}/bills`, { method: "POST", body: JSON.stringify(body) }), "Bill added").catch(() => null);
      if (bill) {
        billForm.elements.description.value = "";
        billForm.elements.amount.value = "";
        await openGroup(groupState.group.id);
      }
    });
    $g("#group-bills").addEventListener("click", async (event) => {
      const button = event.target.closest("[data-open-receipt]");
      if (!button) return;
      app().switchView("receipts");
      await app().openReceipt(button.dataset.openReceipt);
    });
    $g("#group-suggestions").addEventListener("click", async (event) => {
      const button = event.target.closest("[data-record-transfer]");
      if (!button) return;
      const transfer = groupState.balance.suggestions[Number(button.dataset.recordTransfer)];
      const body = { ...transfer, settled_on: app().today() };
      const result = await app().run(() => app().api(`/groups/${groupState.group.id}/settlements`, { method: "POST", body: JSON.stringify(body) }), "Payment recorded").catch(() => null);
      if (result) await openGroup(groupState.group.id);
    });
    $g("#receipt-group-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const form = event.currentTarget;
      const receipt = app().state.receipt;
      const groupId = form.elements.group_id.value || null;
      const share = form.elements.my_share_household_id.value;
      const saved = await app().run(async () => {
        if (groupId !== (receipt.group_id || null)) {
          await app().api(`/receipts/${receipt.id}/group`, { method: "PUT", body: JSON.stringify({ group_id: groupId }) });
        }
        if (share !== "keep" && !$g("#receipt-my-share-label").hidden) {
          await app().api(`/receipts/${receipt.id}/my-share`, { method: "PUT", body: JSON.stringify({ household_id: share || null }) });
        }
      }, "Saved").then(() => true).catch(() => false);
      if (saved) { groupState.groups = []; await app().refreshReceipt(); }
    });
  }

  window.groups = { load, renderReceiptGroup };
  document.addEventListener("DOMContentLoaded", bind);
})();
