// The back office: a screen for each part of the business, drawn from the same records the
// assistant reads. A tap here that changes something goes through the same checks as a sentence
// in the conversation, and shows up there too, so the assistant always knows what was done by hand.

import { $, $$, OWNER, api, el, inr, seller, toast } from "/static/common.js";
import { language, setLanguage, t } from "/static/i18n.js";
import { confirmCard, draft, previewBrief, readbackRows, shareCard, speak } from "/static/chat.js";

const office = $("#office");
const pane = $("#view-office");
const sheet = $("#sheet");
const sheetBody = $("#sheet-body");
const TABS = ["talk", "today", "orders", "money", "more"];
const LOCALE = { te: "te-IN", hi: "hi-IN", en: "en-IN" };
const picked = { orders: "open", ordersView: "list" };
let current = "talk";
let business = null;      // the business that is open
let drawn = 0;            // counts draws, so a slow answer for a screen already left is dropped

// ---------- small pieces ----------

function icon(name, size = 20) {
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("class", "ic");
  svg.setAttribute("width", size);
  svg.setAttribute("height", size);
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(NS, "use");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}

const button = (text, onclick, kind = "") => el("button", { class: "btn " + kind, type: "button", text, onclick });
const head = (title, ...buttons) => el("header", { class: "page-head" }, el("h1", { text: title }), buttons);
const eyebrow = (text) => el("h2", { class: "eyebrow", text });
const none = (title, text = null) => el("div", { class: "none" }, el("b", { text: title }), text);
const tag = (status) => el("span", { class: "tag " + status, text: t("status." + status) });
const skeleton = () => el("div", { class: "list" }, el("div", { class: "skeleton" }), el("div", { class: "skeleton" }), el("div", { class: "skeleton" }));
// Each screen's last copy is kept on the owner's own phone and shown, marked, when the server cannot be
// reached. Only in the owner's app, only the latest copy, and wiped at log-out.
let earlier = false;
async function get(screen, query = "") {
  const path = `/api/office/${screen}?seller_id=${encodeURIComponent(seller.id)}${query}`;
  const key = "bb.last:" + seller.id + ":" + screen + query;
  try {
    const fresh = await api(path);
    if (OWNER) { try { localStorage.setItem(key, JSON.stringify(fresh)); } catch { /* a full phone keeps nothing */ } }
    return fresh;
  } catch (e) {
    let kept = null;
    if (OWNER && (!navigator.onLine || e instanceof TypeError)) { try { kept = JSON.parse(localStorage.getItem(key) || "null"); } catch { kept = null; } }
    if (!kept) throw e;
    earlier = true;
    return kept;
  }
}
const flat = (nodes) => nodes.flat(Infinity).filter(Boolean);
const role = (text) => (text || "").replaceAll("_", " ");
// A phone number the way it is read out here: 98123 45678.
const phone = (text) => {
  const digits = String(text || "").replace(/\D/g, "").replace(/^91(?=\d{10}$)/, "");
  return digits.length === 10 ? digits.slice(0, 5) + " " + digits.slice(5) : (text || "");
};
const day = (iso) => (iso ? new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short" }) : "");

function avatar(name) {
  const text = (name || "?").trim();
  let first = text.slice(0, 1);
  try { first = [...new Intl.Segmenter().segment(text)][0]?.segment || first; } catch { /* an older browser */ }
  return el("span", { class: "avatar", text: first.toUpperCase() });
}

function shareButton(kind, label = t("orders.share")) {
  return el("button", { class: "btn", type: "button", onclick: (e) => act({ action: "share", kind }, e.currentTarget) }, icon("shared", 18), label);
}

// ---------- the sheet: one dialog for questions, forms and things to forward ----------

function openSheet(title, content, { close = true } = {}) {
  sheetBody.replaceChildren(...flat([
    title ? el("h2", { text: title }) : null, content,
    close ? el("div", { class: "dialog-actions" }, button(t("common.close"), closeSheet, "ghost")) : null]));
  if (!sheet.open) sheet.showModal();
}

function closeSheet() { if (sheet.open) sheet.close(); }
sheet.addEventListener("click", (e) => { if (e.target === sheet) closeSheet(); });

const field = (label, name, attrs = {}) => el("label", { class: "field" }, label, el("input", { name, autocomplete: "off", ...attrs }));
const amountField = (value = null, label = t("common.amount")) =>
  field(label, "amount", { inputmode: "decimal", placeholder: "0", value: value === null || value === undefined ? null : String(Number(value)) });

function rupees(text) {
  const n = Number(String(text || "").replace(/[₹,\s]/g, ""));
  return Number.isFinite(n) && n > 0 ? n : null;
}

/** A short form in the sheet. `onSave` returns words when something is missing, nothing when it went ahead. */
function form(title, fields, onSave, { sub = null } = {}) {
  const error = el("div", { class: "login-error hidden", role: "alert" });
  const node = el("form", { class: "form", novalidate: true }, fields, error,
    el("div", { class: "dialog-actions" }, button(t("common.cancel"), closeSheet, "ghost"),
      el("button", { class: "btn primary", type: "submit", text: t("common.save") })));
  node.addEventListener("submit", (e) => {
    e.preventDefault();
    const problem = onSave(Object.fromEntries(new FormData(node)), node);
    if (problem) { error.textContent = problem; error.classList.remove("hidden"); } else closeSheet();
  });
  openSheet(title, [sub ? el("p", { class: "muted", text: sub }) : null, node], { close: false });
  node.querySelector("input:not([type=radio])")?.select();
}

function askAmount(title, amount, onSave, label = t("common.amount")) {
  form(title, [amountField(amount, label)], (v) => {
    const n = rupees(v.amount);
    if (!n) return t("common.needamount");
    onSave(n);
    return null;
  });
}

// ---------- doing things ----------

/** What came of a tap: a question to answer, something to forward, or a line saying it is done. */
function settle(result, { said = false } = {}) {
  if (!said) window.dispatchEvent(new CustomEvent("office-turn", { detail: result }));
  const ask = result.confirmations?.[0];
  const share = result.shares?.[0];
  const exported = result.result?.export;
  if (exported?.files?.length) { openSheet(t("export.ready"), exportCard(exported)); draw({ quiet: true }); return; }
  if (ask) {
    openSheet(null, confirmCard(ask, { onAnswered: (answer) => {
      closeSheet();
      if (answer) settle(answer, { said: true }); else show("talk");
    } }));
  } else if (result.shares?.length > 1) openSheet(t("made.tell"), el("div", { class: "shares" }, result.shares.map(shareCard)));
  else if (share) openSheet(null, shareCard(share));
  else { closeSheet(); toast((result.reply || "").replace(/^✓\s*/, "")); }
  draw({ quiet: true });
  count();
}

/** One tap that does something. `say` is spoken once it is done (not when it became a question):
 *  money that came in is heard, the way a soundbox says it. */
async function act(payload, from = null, { say = null } = {}) {
  if (from) from.disabled = true;
  try {
    const result = await api("/api/office/act", { json: { seller_id: seller.id, ...payload } });
    settle(result);
    if (say && !result.confirmations?.length) speak(say);
  } catch (e) { toast(e.message); } finally { if (from) from.disabled = false; }
}

const heard = (amount, name) => (name ? t("say.received", { amount: inr(amount), name }) : t("say.received_plain", { amount: inr(amount) }));

async function remind(r, action, from) {
  from.disabled = true;
  try {
    const label = `${action === "done" ? "Done" : "Remind me tomorrow"}: ${r.title}`;
    settle(await api("/api/reminder", { json: { seller_id: seller.id, commitment: r.id, action, label } }));
  } catch (e) { toast(e.message); from.disabled = false; }
}

// ---------- pieces shared by screens ----------

/** Something waiting for the owner's word: an order from the shop page, a customer saying they paid, or a
 * question the assistant held. Answered with one tap; the words on the buttons say what the tap does. */
function waitingCard(q) {
  const answer = (value) => (e) => act({ action: "answer", proposal: q.proposal_id, answer: value, question: q.question }, e.currentTarget);
  if (q.kind === "page_order") {
    const how = q.fulfilment === "delivery" ? t("waiting.delivery", { a: q.address || "" }) : t("waiting.pickup");
    return el("article", { class: "card waiting" },
      el("div", { class: "line1" }, el("span", { class: "who", text: q.customer || "—" }), el("span", { class: "no", text: q.phone || "" }),
        el("span", { class: "tag received", text: t("waiting.neworder") }), el("span", { class: "amt", text: inr(q.total_inr) })),
      el("div", { class: "what", text: q.items }),
      el("div", { class: "meta" }, el("span", { text: how + (q.slot ? " · " + q.slot : "") }),
        q.pay && q.pay !== "upi" ? el("span", { class: "tag " + (q.pay === "khata" ? "owes" : "packed"), text: t("waiting.pay_" + q.pay) }) : null,
        q.note ? el("span", { text: "“" + q.note + "”" }) : null, el("span", { text: q.asked })),
      el("div", { class: "actions" },
        button(t("waiting.accept"), answer("yes"), "small primary"),
        button(t("waiting.decline"), answer("no"), "small ghost"),
        q.whatsapp ? el("a", { class: "btn small", href: q.whatsapp, target: "_blank", rel: "noopener", text: t("waiting.whatsapp") }) : null));
  }
  if (q.kind === "payment_claim") {
    return el("article", { class: "card waiting" },
      el("div", { class: "line1" }, el("span", { class: "who", text: q.customer || "—" }), el("span", { class: "no", text: q.order || "" }),
        el("span", { class: "tag packed", text: t("waiting.paid") }), el("span", { class: "amt in", text: inr(q.amount_inr) })),
      el("div", { class: "meta" }, el("span", { text: q.note || "" }), el("span", { text: q.asked })),
      el("div", { class: "actions" },
        button(t("waiting.received"), (e) => act({ action: "answer", proposal: q.proposal_id, answer: "yes", question: q.question },
          e.currentTarget, { say: heard(q.amount_inr, q.customer) }), "small primary"),
        button(t("waiting.notreceived"), answer("no"), "small ghost")));
  }
  return el("article", { class: "card waiting" + (q.readback?.length ? " has-readback" : "") },
    readbackRows(q) || el("div", { class: "what", text: q.question }),
    el("div", { class: "meta" }, el("span", { text: t("chip.ask") }), q.asked ? el("span", { text: q.asked }) : null),
    el("div", { class: "actions" },
      button(t("common.yes"), answer("yes"), "small primary"),
      button(t("common.no"), answer("no"), "small ghost")));
}

/** The files an export made, to download. */
function exportCard(x) {
  const label = (f) => (f.kind === "excel" ? "Excel · " : "CSV · ") + f.name;
  return el("div", { class: "export" },
    el("p", { class: "s", text: t("export.hint") }),
    el("div", { class: "rows" }, (x.files || []).map((f) => el("a", { class: "btn", href: f.link, download: f.name, text: label(f) }))));
}

function exportSheet() {
  openSheet(t("money.export"), el("div", { class: "export" },
    el("p", { class: "s", text: t("export.pick") }),
    el("div", { class: "rows" }, ["this_month", "last_month", "three_months"].map((p) =>
      button(t("export." + p), (e) => act({ action: "export", export: "all", period: p }, e.currentTarget), "")))));
}

/** An open order's quantities, date, discount, delivery and note; or cancel it. Lines typed as free words
 *  (no product behind them) are shown but not changed here: say the change instead. */
function editOrder(o, d) {
  const lines = d.lines || [];
  const qty = lines.map((x) => x.item
    ? field(`${x.name} (${x.unit || ""})`, "q:" + x.item, { value: x.qty, inputmode: "decimal" })
    : el("div", { class: "s", text: `${x.qty} × ${x.name}` }));
  const cancel = el("div", { class: "edit-danger" },
    button(t("edit.cancel_order"), (e) => { closeSheet(); act({ action: "order_status", order: o.order, status: "cancelled" }, e.currentTarget); }, "small danger"));
  form(`${t("edit.order")} · ${o.customer || ""} ${o.order}`, [
    lines.length ? el("div", { class: "edit-lines" }, eyebrow(t("edit.quantities")), qty) : null,
    el("p", { class: "s", text: t("edit.zero_removes") }),
    field(t("edit.due"), "due", { type: "date", value: d.due || "" }),
    field(t("edit.discount"), "discount", { inputmode: "decimal", value: Number(d.discount_inr) ? String(Number(d.discount_inr)) : "", placeholder: "0" }),
    field(t("edit.delivery"), "delivery", { inputmode: "decimal", value: Number(d.delivery_inr) ? String(Number(d.delivery_inr)) : "", placeholder: "0" }),
    field(t("edit.note"), "note", { value: d.notes || "", maxlength: "200" }),
    cancel,
  ], (v) => {
    const body = { action: "order_edit", order: o.order };
    const quantities = [];
    for (const x of lines.filter((l) => l.item)) {
      const n = typedNumber(v["q:" + x.item]);
      if (n === null || Number.isNaN(n)) return t("edit.badnumber");
      if (n !== Number(x.qty)) quantities.push({ item: x.item, qty: n });
    }
    if (quantities.length) body.quantities = quantities;
    if (v.due && v.due !== (d.due || "")) body.due = v.due;
    const discount = typedNumber(v.discount), delivery = typedNumber(v.delivery);
    if (Number.isNaN(discount) || Number.isNaN(delivery)) return t("edit.badnumber");
    if ((discount ?? 0) !== Number(d.discount_inr || 0)) body.discount_inr = discount ?? 0;
    if ((delivery ?? 0) !== Number(d.delivery_inr || 0)) body.delivery_inr = delivery ?? 0;
    const note = (v.note || "").trim();
    if (note && note !== (d.notes || "")) body.note = note;
    if (Object.keys(body).length === 2) return t("edit.nochange");
    act(body);
    return null;
  });
}

function orderCard(o, { late = false, edit = null } = {}) {
  const balance = Number(o.balance_inr || 0), total = Number(o.total_inr || 0);
  const closed = ["delivered", "cancelled"].includes(o.status);
  const next = closed ? null : ["packed", "shipped"].includes(o.status) ? ["delivered", t("orders.give")] : ["packed", t("orders.packed")];
  const actions = el("div", { class: "actions" });
  if (next) actions.append(button(next[1], (e) => act({ action: "order_status", order: o.order, status: next[0] }, e.currentTarget), "small primary"));
  if (balance > 0 && o.status !== "cancelled") {
    actions.append(button(t("orders.gotpaid"), () => askAmount(`${t("orders.gotpaid")} · ${o.customer || ""} ${o.order}`, balance,
      (amount) => act({ action: "order_paid", order: o.order, amount_inr: amount })), "small"));
  }
  if (o.status !== "cancelled") actions.append(button(t("orders.bill"), (e) => act({ action: "bill", order: o.order }, e.currentTarget), "small ghost"));
  if (edit && !closed) actions.append(button(t("edit.btn"), () => editOrder(o, edit), "small ghost"));
  return el("article", { class: "card" },
    el("div", { class: "line1" }, el("span", { class: "who", text: o.customer || "—" }), el("span", { class: "no", text: o.order }),
      tag(o.status), el("span", { class: "amt", text: inr(total) })),
    o.what ? el("div", { class: "what", text: o.what }) : null,
    el("div", { class: "meta" },
      o.from_page ? el("span", { text: o.fulfilment === "delivery" ? t("waiting.delivery", { a: o.address || "" }) : t("orders.frompage") }) : null,
      o.due ? el("span", { class: late ? "late" : "", text: t("orders.due", { d: o.due }) }) : null,
      o.placed ? el("span", { text: t("orders.placed", { d: o.placed }) }) : null,
      balance > 0 ? el("span", { class: "owes", text: t("orders.collect", { a: inr(balance) }) })
        : (total > 0 && o.status !== "cancelled" ? el("span", { class: "ok", text: t("orders.paid") }) : null)),
    actions.childElementCount ? actions : null);
}

function taskRow(r, { actions = true } = {}) {
  return el("div", { class: "row task" },
    el("div", { class: "grow" }, el("div", { class: "t", text: r.title }),
      el("div", { class: "s", text: [r.when, r.about, r.repeats ? t("reminders.repeats") : null].filter(Boolean).join(" · ") }),
      r.rests_on ? el("div", { class: "s basis", text: r.rests_on }) : null),
    r.overdue ? el("span", { class: "tag late", text: t("today.late") }) : null,
    actions && r.id ? el("div", { class: "row-actions" },
      button(t("reminders.done"), (e) => remind(r, "done", e.currentTarget), "small primary"),
      button(t("reminders.tomorrow"), (e) => remind(r, "snooze", e.currentTarget), "small"),
      button(t("edit.btn"), () => editReminder(r), "small ghost")) : null);
}

/** A reminder's words and time, or cancel it. The time is picked on the phone's own calendar and clock. */
function editReminder(r) {
  const cancel = el("div", { class: "edit-danger" },
    button(t("edit.cancel_reminder"), (e) => { closeSheet(); act({ action: "reminder_edit", ref: r.id, status: "cancelled", item: r.title }, e.currentTarget); }, "small danger"));
  form(t("edit.reminder"), [
    field(t("edit.what"), "title", { value: r.title || "", maxlength: "120" }),
    field(t("edit.when"), "when", { type: "datetime-local" }),
    el("p", { class: "s", text: r.when ? t("edit.now_at", { w: r.when }) : t("edit.no_time") }),
    cancel,
  ], (v) => {
    const body = { action: "reminder_edit", ref: r.id, item: r.title };
    const title = (v.title || "").trim();
    if (title && title !== r.title) body.name = title;
    if (v.when) body.when = v.when;
    if (!body.name && !body.when) return t("edit.nochange");
    act(body);
    return null;
  });
}

// ---------- screens ----------


// ---------- the calculator path: an amount, In or Out, one tap ----------
// Not everything deserves a sentence. A counter sale is typed the way it is typed into a
// calculator; the entry lands in the same ledger as a spoken one, through the same checks.

const WAYS = ["cash", "upi", "card"];
const HEADS = ["raw_material", "rent", "salary", "gas", "electricity", "transport", "packing", "other"];

function quickMoney() {
  let amount = "";
  let direction = "in";
  let choice = "cash";
  const shown = el("div", { class: "qm-amount", text: "₹0" });
  const who = el("input", { class: "qm-who", placeholder: t("quick.who"), maxlength: "80" });
  const choices = el("div", { class: "qm-choices" });
  const dirs = el("div", { class: "qm-dirs" });
  const paint = () => {
    shown.textContent = "₹" + (amount || "0");
    choices.replaceChildren(...(direction === "in" ? WAYS : HEADS).map((c) => el("button", {
      class: "pb" + (c === choice ? " on" : ""), type: "button", text: t("quick." + c), onclick: () => { choice = c; paint(); } })));
    dirs.replaceChildren(...["in", "out"].map((d) => el("button", { class: "qm-dir" + (direction === d ? " on" : ""), type: "button",
      text: d === "in" ? t("quick.in") : t("quick.out"),
      onclick: () => { direction = d; choice = d === "in" ? "cash" : "raw_material"; paint(); } })));
    who.placeholder = direction === "in" ? t("quick.who") : t("quick.whom");
  };
  const press = (k) => {
    if (k === "back") amount = amount.slice(0, -1);
    else if (k === "." && amount.includes(".")) return;
    else if (amount.replace(".", "").length < 7) amount = amount === "0" && k !== "." ? k : amount + k;
    paint();
  };
  const keys = ["1", "2", "3", "4", "5", "6", "7", "8", "9", ".", "0", "back"].map((k) =>
    el("button", { class: "qm-key" + (k === "back" ? " back" : ""), type: "button", text: k === "back" ? "\u232B" : k,
      "aria-label": k === "back" ? t("quick.back") : k, onclick: () => press(k) }));
  const save = el("button", { class: "btn primary qm-save", type: "button", text: t("quick.save"), onclick: async (e) => {
    const value = Number(amount);
    if (!value) { toast(t("common.needamount")); return; }
    e.currentTarget.disabled = true;
    try {
      const body = { action: "quick", direction, amount_inr: value, person: who.value.trim() || null };
      if (direction === "in") body.method = choice; else body.head = choice;
      const result = await api("/api/office/act", { json: { seller_id: seller.id, ...body } });
      amount = ""; who.value = ""; paint();
      settle(result);
      if (result.ok && result.reply) readBack(result.reply);
    } catch (err) { toast(err.message); } finally { e.currentTarget.disabled = false; }
  } });
  const card = el("section", { class: "card qm" },
    el("div", { class: "qm-top" }, dirs, shown),
    el("div", { class: "qm-keys" }, keys),
    choices, who, save);
  paint();
  return card;
}

// A short spoken read-back of what was recorded, for an owner whose hands are busy. Only when
// they have asked for replies to be read aloud; it is a speech call like any other.
async function readBack(text) {
  const wants = $("#speak");
  if (!wants || !wants.checked || !text) return;
  try {
    const blob = await api("/api/tts", { json: { seller_id: seller.id, text: text.replace(/^\u2713\s*/, "").slice(0, 160) }, blob: true });
    const audio = new Audio(URL.createObjectURL(blob));
    audio.addEventListener("ended", () => URL.revokeObjectURL(audio.src));
    await audio.play();
  } catch { /* the entry is saved either way */ }
}

/** The three questions of a morning, one card each, each spoken on a tap. */
function todayCards(p, ordersToday) {
  const speaker = (text) => el("button", { class: "round tc-say", type: "button", "aria-label": t("stage.listen"),
    onclick: (e) => { e.stopPropagation(); speak(text, { force: true }); } }, icon("speaker", 18));
  const cameIn = Number(p.came_in_inr || 0);
  const inNames = (p.came_in || []).map((x) => `${x.name || t("today.counter")} ${inr(x.amount_inr)}`).join(" · ");
  const making = (p.to_make || []).map((m) => `${m.product} ${m.qty}`).join(" · ");
  const top = (p.to_collect || [])[0];
  const card = (cls, view, label, big, small, extra = null, said = "") => el("article", { class: "tcard " + cls },
    el("div", { class: "tc-head" }, el("span", { class: "tc-l", text: label }), said ? speaker(said) : null),
    el("button", { class: "tc-main", type: "button", onclick: () => show(view) },
      el("span", { class: "tc-n", text: big }), small ? el("span", { class: "tc-s", text: small }) : null),
    extra);
  return el("div", { class: "tcards" },
    card("in", "money", t("today.came_in") + (p.came_in_count ? " · " + t("today.pay_n", { n: p.came_in_count }) : ""),
      cameIn ? inr(cameIn) : t("today.nothing_in"), inNames,
      null, cameIn ? t("say.in", { amount: inr(cameIn), n: p.came_in_count }) : ""),
    card("make", "making", t("today.to_make") + (ordersToday ? " · " + t("today.orders_n", { n: ordersToday }) : ""),
      making || (ordersToday ? t("today.orders_n", { n: ordersToday }) : t("today.nothing_make")), null,
      null, making ? t("say.make", { what: making }) : ""),
    top
      ? card("owe", "money", t("today.to_collect") + (top.days ? " · " + t("today.days", { n: top.days }) : ""),
        `${top.name} ${inr(top.pending_inr)}`, (p.to_collect.length > 1 ? t("today.and_more", { n: p.to_collect.length - 1 }) : null),
        el("button", { class: "btn small wa", type: "button",
          onclick: (e) => act({ action: "remind_payment", person: top.name }, e.currentTarget) }, t("today.remind_wa")),
        t("say.collect", { name: top.name, amount: inr(top.pending_inr), n: top.days || 0 }))
      : card("clear", "money", t("today.to_collect"), t("today.nobody_owes"), null));
}

/** The day in time order: what is late, then each order and reminder at its hour. */
function timeline(p, late, due, tasks) {
  const hour = (iso) => (iso ? new Date(iso).toLocaleTimeString(LOCALE[language()] || "en-IN", { hour: "numeric", minute: "2-digit" }) : "");
  const items = [
    ...late.map((o) => ({ at: o.at, late: true, kind: "order", o })),
    ...due.map((o) => ({ at: o.at, kind: "order", o })),
    ...tasks.map((r) => ({ at: r.at, late: r.overdue, kind: "task", r })),
  ].sort((a, b) => (a.late === b.late ? String(a.at || "").localeCompare(String(b.at || "")) : a.late ? -1 : 1));
  if (!items.length) return none(t("today.nothing"));
  return el("ol", { class: "timeline" }, items.map((x) => el("li", { class: x.late ? "late" : "" },
    el("span", { class: "tl-time", text: x.late ? t("today.overdue") : hour(x.at) }),
    x.kind === "order"
      ? el("div", { class: "tl-body" }, el("div", { class: "t", text: `${x.o.customer || ""} · ${x.o.order}` }),
        el("div", { class: "s", text: [x.o.what, Number(x.o.balance_inr) > 0 ? t("today.owes", { a: inr(x.o.balance_inr) }) : null].filter(Boolean).join(" · ") }))
      : el("div", { class: "tl-body" }, el("div", { class: "t", text: x.r.title }), x.r.about ? el("div", { class: "s", text: x.r.about }) : null))));
}

async function today() {
  const p = await get("today");
  const late = p.orders_overdue || [], due = p.orders_due || [], tasks = p.reminders_and_tasks || [], coming = p.coming_up || [];
  const waiting = p.waiting || [];
  const collect = Number(p.pending_money_inr || 0);
  const name = business?.display_name || "";
  const stat = (n, label, view, extra = null) => el("button", { class: "stat", type: "button", onclick: () => show(view) },
    el("div", { class: "n", text: n }), el("div", { class: "l" }, label, extra ? el("span", { class: "wide-only", text: " · " + extra }) : null));
  const brief = button(t("today.brief"), async (e) => {
    const b = e.currentTarget;
    b.disabled = true;
    if (await previewBrief()) show("talk"); else b.disabled = false;
  }, "small on-dark");
  const date = new Date().toLocaleDateString(LOCALE[language()] || "en-IN", { weekday: "long", day: "numeric", month: "long" });
  const listen = el("button", { class: "btn small on-dark", type: "button", onclick: async (e) => {
    const b = e.currentTarget;
    b.disabled = true;
    try {
      const said = await api("/api/brief", { json: { seller_id: seller.id } });
      if (said.text) await speak(said.text, { force: true }); else toast(t("today.nothing"));
    } catch (err) { toast(err.message); } finally { b.disabled = false; }
  } }, icon("speaker", 18), el("span", { text: t("today.listen") }));
  const hero = el("section", { class: "hero" },
    el("div", { class: "hero-top" },
      el("div", {}, el("div", { class: "hi", text: name ? t("today.hi", { name }) : t("nav.today") }),
        el("div", { class: "date", text: date + (p.calendar === "closed" ? " · " + t("today.closedday") : "") })),
      el("div", { class: "hero-actions" }, listen, brief)),
    el("span", { class: "bar" }),
    todayCards(p, due.length + late.length));
  const chips = [
    ...(p.stock_short || []).map((m) => el("button", { class: "tchip owes", type: "button", onclick: () => show("stock"),
      text: t("today.short", { m: m.material, q: m.to_buy }) })),
    p.festival ? el("button", { class: "tchip fest", type: "button", onclick: () => show("festival"),
      text: t("fest.chip", { name: p.festival.name, n: p.festival.days }) }) : null,
    el("button", { class: "tchip", type: "button", onclick: (e) => act({ action: "menu_card" }, e.currentTarget), text: t("card.make") }),
    p.quiet_regulars?.length ? el("button", { class: "tchip", type: "button", onclick: () => show("people"),
      text: t("today.quiet", { names: p.quiet_regulars.map((q) => q.name).join(", ") }) }) : null,
  ].filter(Boolean);
  const said = (p.feedback || []).map((f) => el("div", { class: "row said " + (f.good ? "good" : "bad") },
    el("span", { class: "said-mark", "aria-hidden": "true" }),
    el("div", { class: "grow" }, el("div", { class: "t", text: `${f.customer || "—"} · ${f.order || ""}` }),
      el("div", { class: "s", text: f.text ? "“" + f.text + "”" : t(f.good ? "said.good" : "said.bad") })),
    el("span", { class: "s", text: f.when })));
  let view = "cards";
  try { view = localStorage.getItem("bb.todayView") || "cards"; } catch { /* the default */ }
  const pick = el("div", { class: "seg views" }, [["cards", t("today.view_cards")], ["day", t("today.view_day")]].map(([v, label]) =>
    el("button", { type: "button", class: view === v ? "on" : "", text: label, onclick: () => {
      try { localStorage.setItem("bb.todayView", v); } catch { /* this visit only */ }
      draw({ quiet: true });
    } })));
  if (view === "day") return [hero, pick, timeline(p, late, due, tasks)];
  return [
    hero,
    pick,
    chips.length ? el("div", { class: "tchips" }, chips) : null,
    said.length ? [eyebrow(t("said.title")), el("div", { class: "rows" }, said)] : null,
    waiting.length ? [eyebrow(t("today.waiting")), el("div", { class: "list" }, waiting.map(waitingCard))] : null,
    quickMoney(),
    late.length ? [eyebrow(t("today.overdue")), el("div", { class: "list" }, late.map((o) => orderCard(o, { late: true })))] : null,
    eyebrow(t("today.due")),
    due.length ? el("div", { class: "list" }, due.map((o) => orderCard(o))) : none(t("today.nothing")),
    p.to_make?.length ? [eyebrow(t("today.make")),
      el("div", { class: "chips" }, p.to_make.map((m) => el("span", {}, m.product + " ", el("b", { text: m.qty }))))] : null,
    tasks.length ? [eyebrow(t("today.reminders")), el("div", { class: "rows" }, tasks.map((r) => taskRow(r)))] : null,
    coming.length ? [eyebrow(t("today.coming")), el("div", { class: "rows" }, coming.map((r) => taskRow(r, { actions: false })))] : null,
  ];
}

/** What to make today, by product: the owner's question is "how much avakaya", not "which order". */
async function making() {
  const b = await get("making");
  const product = (p) => el("article", { class: "card making" + (p.made ? " made" : "") },
    el("div", { class: "line1" }, el("span", { class: "mk-name", text: `${p.name} · ${p.qty}` }),
      el("span", { class: "tag " + (p.made ? "delivered" : "received"), text: p.made ? t("made.done") : t("today.orders_n", { n: p.orders.length }) })),
    el("div", { class: "chips mk-orders" }, p.orders.map((o) => el("span", { class: o.made ? "done" : o.late ? "late" : "",
      text: `${o.customer || o.order} ${o.qty}` + (o.due ? ` · ${o.due}` : "") }))),
    p.made ? null : el("div", { class: "actions" },
      button(t("made.btn"), (e) => act({ action: "made", item: p.name }, e.currentTarget), "primary"),
      el("span", { class: "s", text: t("made.hint") })));
  return [
    b.products?.length ? el("div", { class: "list making-list" }, b.products.map(product)) : none(t("today.nothing_make")),
    b.tomorrow?.length ? [eyebrow(t("making.tomorrow")), el("div", { class: "rows" }, b.tomorrow.map((p) =>
      el("div", { class: "row" }, el("div", { class: "grow" }, el("div", { class: "t", text: p.name })),
        el("span", { class: "s", text: `${p.qty} · ${t("today.orders_n", { n: p.orders })}` }))))] : null,
  ];
}

/** The festival fortnight on one screen: last year's week from the records, what can be made in a week now,
 *  who bought then and has gone quiet, when to open pre-orders. */
async function festival() {
  const f = await get("festival");
  const ly = f.last_year || {};
  const hero = el("section", { class: "card fest-hero" },
    el("div", { class: "fest-name", text: t("fest.title", { name: f.festival, n: f.days_left }) }),
    f.has_history
      ? el("div", { class: "stats" },
        el("div", { class: "stat light" }, el("div", { class: "n", text: String(ly.orders) }), el("div", { class: "l", text: t("fest.orders") })),
        el("div", { class: "stat light" }, el("div", { class: "n", text: inr(ly.value_inr) }), el("div", { class: "l", text: t("fest.value") })),
        ly.times_a_usual_week ? el("div", { class: "stat light" }, el("div", { class: "n", text: `${ly.times_a_usual_week}×` }),
          el("div", { class: "l", text: t("fest.usual") })) : null)
      : el("p", { class: "s", text: t("fest.nohistory") }),
    el("p", { class: "s", text: t("fest.preorders", { d: day(f.preorders_from) }) }));
  const rows = (f.products || []).map((p) => el("div", { class: "row" + (p.short ? " short" : "") },
    el("div", { class: "grow" }, el("div", { class: "t", text: p.name }),
      el("div", { class: "s", text: [p.last_year ? t("fest.lastyear", { q: p.last_year }) : null,
        p.per_week ? t("fest.perweek", { q: p.per_week }) : t("fest.nolimit"),
        p.lead_days ? t("today.days", { n: p.lead_days }) : null].filter(Boolean).join(" · ") })),
    p.short ? el("span", { class: "tag owes", text: t("fest.short") }) : null));
  const tell = f.tell?.count ? el("section", { class: "card" },
    el("div", { class: "t", text: t("fest.quiet", { n: f.tell.count }) }),
    el("div", { class: "s", text: f.tell.quiet_buyers.join(", ") }),
    el("div", { class: "actions" }, button(t("card.make"), (e) => act({ action: "menu_card" }, e.currentTarget), "primary"),
      button(t("fest.ask"), () => { show("talk"); draft(t("fest.draft", { name: f.festival })); }, "ghost"))) : null;
  return [head(t("fest.head")), hero, eyebrow(t("fest.products")), el("div", { class: "rows" }, rows), tell];
}

async function orders() {
  const status = picked.orders;
  const byProduct = picked.ordersView === "making";
  const views = el("div", { class: "seg views" }, [["list", t("making.by_order")], ["making", t("making.by_product")]].map(([v, label]) =>
    el("button", { type: "button", class: (picked.ordersView || "list") === v ? "on" : "", text: label,
      onclick: () => { picked.ordersView = v; draw(); } })));
  if (byProduct) return [head(t("nav.orders")), views, await making()];
  const data = await get("orders", "&status=" + status);
  const filters = el("div", { class: "filters" }, ["open", "all", "delivered", "cancelled"].map((s) =>
    el("button", { type: "button", class: s === status ? "on" : "", text: t("orders." + s), onclick: () => { picked.orders = s; draw(); } })));
  return [
    head(t("nav.orders"), data.orders.length && status === "open" ? shareButton("orders") : null),
    views,
    filters,
    data.orders.length ? el("div", { class: "list" }, data.orders.map((o) => orderCard(o, { edit: data._display?.edit?.[o.order] }))) : none(t("orders.none")),
  ];
}

function addEntry() {
  const way = el("div", { class: "seg" },
    el("label", {}, el("input", { type: "radio", name: "direction", value: "in", checked: true }), el("span", { text: t("money.in") })),
    el("label", {}, el("input", { type: "radio", name: "direction", value: "out" }), el("span", { text: t("money.out") })));
  form(t("money.add"), [way, field(t("money.who"), "person"), amountField()], (v) => {
    const amount = rupees(v.amount);
    if (!v.person?.trim()) return t("common.needname");
    if (!amount) return t("common.needamount");
    act({ action: "payment", person: v.person.trim(), amount_inr: amount, direction: v.direction }, null,
      { say: v.direction === "out" ? null : heard(amount, v.person.trim()) });
    return null;
  });
}

/** A money entry saved wrong: the right amount, or take it out. The old entry is kept in the history. */
function fixEntry(x, who) {
  const label = `${x.what === "received" ? "+" : "−"} ${inr(x.amount_inr)} · ${who} · ${x.when}`;
  const remove = el("div", { class: "edit-danger" },
    button(t("edit.remove_entry"), (e) => { closeSheet(); act({ action: "money_fix", ref: x.id, remove: true, note: label }, e.currentTarget); }, "small danger"));
  form(t("edit.fix_title"), [amountField(x.amount_inr, t("edit.right_amount")), remove], (v) => {
    const amount = rupees(v.amount);
    if (!amount) return t("common.needamount");
    if (amount === Number(x.amount_inr)) return t("edit.nochange");
    act({ action: "money_fix", ref: x.id, amount_inr: amount });
    return null;
  }, { sub: label });
}

function moneyOverview(sum) {
  const span = (name) => {
    const s = sum[name] || {};
    const heads = Object.entries(s.out_by_head || {}).slice(0, 4);
    const ways = Object.entries(s.in_by_method || {});
    return el("article", { class: "card span" },
      el("div", { class: "kicker", text: t("money." + name) }),
      el("div", { class: "span-row" },
        el("div", {}, el("div", { class: "s", text: t("money.in") }), el("div", { class: "amt in", text: "+ " + inr(s.in_inr || 0) })),
        el("div", {}, el("div", { class: "s", text: t("money.out") }), el("div", { class: "amt", text: "− " + inr(s.out_inr || 0) })),
        el("div", {}, el("div", { class: "s", text: t("money.left") }), el("div", { class: "amt" + (Number(s.left_inr) < 0 ? " owes" : ""), text: inr(s.left_inr || 0) }))),
      ways.length ? el("div", { class: "s", text: ways.map(([w, v]) => `${t("quick." + w)} ${inr(v)}`).join(" · ") }) : null,
      heads.length ? el("div", { class: "s", text: heads.map(([h, v]) => `${t("quick." + h)} ${inr(v)}`).join(" · ") }) : null);
  };
  return el("div", { class: "grid3" }, span("today"), span("this_week"), span("this_month"));
}

async function money() {
  const [dues, book, sum] = await Promise.all([get("dues"), get("money"), get("money_summary")]);
  const owed = Number(dues.total_pending_inr || 0), owing = dues.by_person || [], entries = book.entries || [];
  const stat = (n, label, kind = "") => el("div", { class: "stat light " + kind }, el("div", { class: "n", text: n }), el("div", { class: "l", text: label }));
  const due = (p) => el("article", { class: "card" },
    el("div", { class: "line1" }, avatar(p.name),
      el("div", { class: "grow" }, el("div", { class: "who", text: p.name }),
        el("div", { class: "s", text: [t("people.orders", { n: p.orders }), p.oldest ? t("money.since", { d: p.oldest }) : null].filter(Boolean).join(" · ") })),
      el("span", { class: "amt owes", text: inr(p.pending_inr) })),
    el("div", { class: "actions" },
      button(t("money.remind"), (e) => act({ action: "remind_payment", person: p.name }, e.currentTarget), "small primary"),
      button(t("orders.gotpaid"), () => askAmount(`${t("orders.gotpaid")} · ${p.name}`, p.pending_inr,
        (amount) => act({ action: "payment", person: p.name, amount_inr: amount }, null, { say: heard(amount, p.name) })), "small"),
      button(t("money.statement"), (e) => act({ action: "share", kind: "statement", person: p.name }, e.currentTarget), "small ghost")));
  const entry = (x) => {
    const came = x.what === "received";
    const who = x.with || role(x.for) || x.note || "—";
    return el("div", { class: "row" },
      el("div", { class: "grow" }, el("div", { class: "t", text: who }),
        el("div", { class: "s", text: [x.when, x.with ? role(x.for) : null, x.by, x.order].filter(Boolean).join(" · ") })),
      el("span", { class: "amt" + (came ? " in" : ""), text: (came ? "+ " : "− ") + inr(x.amount_inr) }),
      x.id ? button(t("edit.fix"), () => fixEntry(x, who), "small ghost") : null);
  };
  return [
    head(t("nav.money"), button(t("money.export"), exportSheet, "ghost"), button(t("money.add"), addEntry, "primary")),
    el("div", { class: "stats" }, stat(inr(owed), t("money.collect"), owed ? "owes" : ""),
      stat(inr(book.received_inr), t("money.received")), stat(inr(book.paid_out_inr), t("money.spent"))),
    eyebrow(t("money.where")),
    moneyOverview(sum),
    el("div", { class: "section-head" }, eyebrow(t("money.collect")), owing.length ? shareButton("dues", t("money.share")) : null),
    owing.length ? el("div", { class: "list" }, owing.map(due)) : none(t("money.nodue")),
    eyebrow(`${t("money.entries")} · ${t("money.days")}`),
    entries.length ? el("div", { class: "rows" }, entries.map(entry)) : none(t("money.noentries")),
  ];
}

/** A customer's or supplier's name, phone and other names. The old name stays findable as another name. */
function editPerson(p, before = []) {
  form(`${t("edit.person")} · ${p.name}`, [
    field(t("helpers.name"), "name", { value: p.name }),
    field(t("helpers.phone"), "phone", { value: p.phone || "", inputmode: "tel" }),
    field(t("edit.also"), "also", { value: before.join(", "), placeholder: t("edit.also_hint") }),
  ], (v) => {
    const name = (v.name || "").trim();
    if (!name) return t("common.needname");
    const body = { action: "person_edit", ref: p.id, person: p.name, name, ...otherNames(before, v.also) };
    const digits = (s) => String(s || "").replace(/\D/g, "").replace(/^91(?=\d{10}$)/, "");
    const typed = digits(v.phone);
    if (typed && typed !== digits(p.phone)) body.phone = typed;
    if (name === p.name && !body.phone && !body.aliases && !body.forget_aliases) return t("edit.nochange");
    act(body);
    return null;
  });
}

// One person: what is known about them, their orders and payments, and what to do next.
async function person(p) {
  const owed = Number(p.pending_inr || 0);
  const top = el("div", { class: "person" }, avatar(p.name),
    el("div", { class: "grow" }, el("h2", { text: p.name }), el("div", { class: "s", text: [role(p.role), phone(p.phone)].filter(Boolean).join(" · ") }),
      p.still_needed?.length ? el("div", { class: "s todo", text: t("people.missing", { x: p.still_needed.map(role).join(", ") }) }) : null),
    owed > 0 ? el("span", { class: "amt owes", text: inr(owed) }) : null);
  const actions = el("div", { class: "actions" },
    owed > 0 ? button(t("orders.gotpaid"), () => askAmount(`${t("orders.gotpaid")} · ${p.name}`, owed,
      (amount) => act({ action: "payment", person: p.name, amount_inr: amount }, null, { say: heard(amount, p.name) })), "small primary") : null,
    owed > 0 ? button(t("money.remind"), (e) => act({ action: "remind_payment", person: p.name }, e.currentTarget), "small") : null,
    p.orders ? button(t("money.statement"), (e) => act({ action: "share", kind: "statement", person: p.name }, e.currentTarget), "small") : null,
    button(t("people.ask"), () => { closeSheet(); show("talk"); draft(t("ask.person", { name: p.name })); }, "small ghost"),
    button(t("edit.btn"), () => editPerson(p, known), "small"));
  let known = [];     // their other names, once the details below have come
  const rest = el("div", { class: "sheet-rest" }, el("div", { class: "skeleton" }));
  openSheet(null, [top, actions, rest]);
  try {
    const d = await api(`/api/node/${p.id}?seller_id=${encodeURIComponent(seller.id)}`);
    known = d.node?.aliases || [];
    const facts = (d.facts || []).filter((f) => !f.valid_to && f.object_value).slice(0, 8);
    rest.replaceChildren(...flat([
      facts.length ? [eyebrow(t("people.facts")),
        el("dl", { class: "kv" }, facts.map((f) => [el("dt", { text: role(f.predicate) }), el("dd", { text: String(f.object_value) })]))] : null,
      d.orders?.length ? [eyebrow(t("people.recent")), el("div", { class: "rows flat" }, d.orders.slice(0, 5).map((o) =>
        el("div", { class: "row" },
          el("div", { class: "grow" }, el("div", { class: "t", text: `#${o.order_no} · ${o.lines || ""}` }),
            el("div", { class: "s" }, `${t("status." + o.status)} · ${day(o.placed_at)}`,
              Number(o.balance_inr) > 0 ? el("span", { class: "owes", text: " · " + t("orders.collect", { a: inr(o.balance_inr) }) }) : null)),
          el("span", { class: "amt", text: inr(o.total_inr) }))))] : null,
      d.ledger?.length ? [eyebrow(t("people.payments")), el("div", { class: "rows flat" }, d.ledger.slice(0, 5).map((x) =>
        el("div", { class: "row" },
          el("div", { class: "grow" }, el("div", { class: "t", text: x.direction === "in" ? t("money.received") : t("money.spent") }),
            el("div", { class: "s", text: [day(x.occurred_at), x.method, x.order_no ? "#" + x.order_no : null].filter(Boolean).join(" · ") })),
          el("span", { class: "amt" + (x.direction === "in" ? " in" : ""), text: inr(x.amount_inr) }))))] : null,
    ]));
  } catch { rest.replaceChildren(); }
}

/** Someone the owner wants to keep, typed in rather than spoken: a customer, a supplier, a helper. */
function addPerson() {
  const roles = ["customer", "supplier", "helper", "tenant", "student"];
  form(t("people.add"), [
    field(t("helpers.name"), "name"),
    field(t("helpers.phone"), "phone", { inputmode: "tel", placeholder: "98480 12345" }),
    el("label", { class: "field" }, t("people.role"), el("select", { name: "role" },
      roles.map((r) => el("option", { value: r, text: t("people.r_" + r) })))),
    field(t("edit.also"), "also", { placeholder: t("edit.also_hint") }),
  ], (v) => {
    const name = (v.name || "").trim();
    if (!name) return t("common.needname");
    const digits = String(v.phone || "").replace(/\D/g, "").replace(/^91(?=\d{10}$)/, "");
    const aliases = String(v.also || "").split(",").map((x) => x.trim()).filter(Boolean);
    act({ action: "person_add", name, role: v.role || "customer", phone: digits || null, aliases });
    return null;
  });
}

async function people() {
  const data = await get("people");
  const add = button(t("people.add"), addPerson, "primary");
  if (!data.people.length) return [head(t("nav.people"), add), none(t("people.none_add"))];
  const list = el("div", { class: "rows" });
  const row = (p) => el("button", { class: "row click", type: "button", onclick: () => person(p) }, avatar(p.name),
    el("div", { class: "grow" }, el("div", { class: "t" }, p.name, el("span", { class: "role", text: role(p.role) })),
      el("div", { class: "s", text: [p.orders ? t("people.orders", { n: p.orders }) : null,
        p.last_order ? t("people.last", { d: p.last_order }) : null, phone(p.phone)].filter(Boolean).join(" · ") }),
      p.still_needed?.length ? el("div", { class: "s todo", text: t("people.missing", { x: p.still_needed.map(role).join(", ") }) }) : null),
    Number(p.pending_inr) > 0 ? el("span", { class: "amt owes", text: inr(p.pending_inr) }) : null);
  const fill = (q) => {
    const found = data.people.filter((p) => !q || p.name.toLowerCase().includes(q) || (p.phone || "").includes(q));
    list.replaceChildren(...found.map(row));
    list.classList.toggle("hidden", !found.length);
  };
  fill("");
  return [
    head(t("nav.people"), add),
    el("input", { class: "search", type: "search", placeholder: t("people.search"), "aria-label": t("people.search"),
      oninput: (e) => fill(e.target.value.trim().toLowerCase()) }),
    list,
  ];
}

function addProduct() {
  form(t("products.add"), [field(t("products.name"), "item"), amountField(null, t("products.price")),
    field(t("products.unit"), "unit", { placeholder: "kg" })], (v) => {
    const amount = rupees(v.amount);
    if (!v.item?.trim()) return t("common.needname");
    if (!amount) return t("common.needamount");
    act({ action: "product", item: v.item.trim(), amount_inr: amount, unit: v.unit?.trim() || "pc" });
    return null;
  });
}

// A product's picture, shrunk on the phone before it goes anywhere: a camera photo is 3 to 8 MB,
// a catalogue picture needs about 200 KB. Browsers that cannot draw the file (HEIC) send it as it is.
const LONGEST_SIDE = 1280;
function shrink(file) {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      const scale = Math.min(1, LONGEST_SIDE / Math.max(img.width, img.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(img.width * scale);
      canvas.height = Math.round(img.height * scale);
      canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
      canvas.toBlob((blob) => resolve(blob || file), "image/jpeg", 0.82);
    };
    img.onerror = () => { URL.revokeObjectURL(url); resolve(file); };
    img.src = url;
  });
}

function pickPicture(p, from) {
  const input = el("input", { type: "file", accept: "image/*", style: "display:none" });
  input.onchange = async () => {
    const file = input.files?.[0];
    if (!file) return;
    from.disabled = true;
    try {
      const small = await shrink(file);
      if (small.size > 1_500_000) throw new Error(t("products.toobig"));
      const body = new FormData();
      body.append("seller_id", seller.id);
      body.append("item", p.name);
      body.append("image", small, "picture.jpg");
      settle(await api("/api/office/picture", { form: body }));
    } catch (e) { toast(e.message); } finally { from.disabled = false; input.remove(); }
  };
  document.body.append(input);
  input.click();
}

// ---------- editing what is already there ----------
// Each Edit form sends only what the owner changed, by the thing's id, through the same checks as a sentence.

const splitNames = (text) => String(text || "").split(/[,،]/).map((x) => x.trim()).filter(Boolean);
const sameName = (a, b) => String(a || "").trim().toLowerCase() === String(b || "").trim().toLowerCase();
/** The other names before and as typed now: which to add and which to stop using. */
function otherNames(before, text) {
  const after = splitNames(text);
  const aliases = after.filter((x) => !before.some((y) => sameName(x, y)));
  const forget = before.filter((y) => !after.some((x) => sameName(x, y)));
  return { ...(aliases.length ? { aliases } : {}), ...(forget.length ? { forget_aliases: forget } : {}) };
}
/** A number typed in a form: null when empty, NaN when it is not a number. */
function typedNumber(text) {
  const s = String(text ?? "").replace(/[₹,\s]/g, "");
  if (!s) return null;
  const n = Number(s);
  return Number.isFinite(n) && n >= 0 ? n : NaN;
}
const checkBox = (label, name, checked) => el("label", { class: "check" },
  el("input", { type: "checkbox", name, checked: Boolean(checked) }), el("span", { text: label }));
const GST_RATES = ["0", "0.25", "3", "5", "12", "18", "28"];

// ---------- a product's pictures: up to six, the first is the cover ----------
// Each change goes through at once (it is a stored file, not a typed field), and the Edit form comes back
// with what is true now, so the owner sees the strip change under their finger.
const MOST_PHOTOS = 6;

async function reopenProduct(id) {
  const data = await get("products");
  draw({ quiet: true });
  const p = data.products.find((x) => x.id === id);
  if (p) editProduct(p, data._display?.details?.[id] || {}, data._display?.photos?.[id] || []);
  else closeSheet();
}

async function photoStep(p, run) {
  try {
    const result = await run();
    if (result.confirmations?.length) { settle(result); return; }
    window.dispatchEvent(new CustomEvent("office-turn", { detail: result }));
    if (!result.ok) toast((result.reply || t("edit.photo_failed")).replace(/^✓\s*/, ""));
    await reopenProduct(p.id);
  } catch (e) { toast(e.message); }
}

const productAct = (p, more) => api("/api/office/act", { json: { seller_id: seller.id, action: "product_edit", ref: p.id, item: p.name, name: p.name, ...more } });

function addPhotos(p, have, from) {
  const input = el("input", { type: "file", accept: "image/*", multiple: true, style: "display:none" });
  input.onchange = async () => {
    const files = Array.from(input.files || []).slice(0, MOST_PHOTOS - have);
    input.remove();
    if (!files.length) return;
    if ((input.files?.length || 0) > files.length) toast(t("edit.photos_most", { n: MOST_PHOTOS }));
    from.disabled = true;
    await photoStep(p, async () => {
      let last = { ok: true };
      for (const file of files) {
        const small = await shrink(file);
        if (small.size > 1_500_000) throw new Error(t("products.toobig"));
        const body = new FormData();
        body.append("seller_id", seller.id);
        body.append("item", p.name);
        body.append("ref", p.id);
        body.append("mode", "add");
        body.append("image", small, "picture.jpg");
        last = await api("/api/office/picture", { form: body });
        if (!last.ok || last.confirmations?.length) break;
      }
      return last;
    });
  };
  document.body.append(input);
  input.click();
}

function photoStrip(p, photos) {
  const strip = el("div", { class: "photo-strip" });
  photos.forEach((ph, i) => {
    const cover = i === 0;
    strip.append(el("div", { class: "photo-tile" + (cover ? " cover" : "") },
      el("button", { type: "button", class: "photo-pick", "aria-label": cover ? t("edit.cover") : t("edit.make_cover"),
        title: cover ? t("edit.cover") : t("edit.make_cover"),
        onclick: cover ? null : (e) => { e.currentTarget.disabled = true; photoStep(p, () => productAct(p, { cover: ph.id })); } },
        el("img", { src: ph.url, alt: "" })),
      cover ? el("span", { class: "cover-tag", text: t("edit.cover") }) : null,
      el("button", { type: "button", class: "photo-x", "aria-label": t("edit.remove_photo", { n: i + 1 }), text: "×",
        onclick: (e) => { e.currentTarget.disabled = true; photoStep(p, () => productAct(p, { remove_images: [ph.id] })); } })));
  });
  if (photos.length < MOST_PHOTOS) {
    strip.append(el("button", { type: "button", class: "photo-add", onclick: (e) => addPhotos(p, photos.length, e.currentTarget) },
      el("span", { class: "plus", text: "+" }), el("span", { text: t("edit.add_photo") })));
  }
  return el("div", { class: "field photo-field" },
    el("span", {}, t("edit.photos"), el("small", { class: "s", text: " " + t("edit.photos_hint", { n: MOST_PHOTOS }) })),
    strip,
    photos.length > 1 ? el("small", { class: "s", text: t("edit.tap_cover") }) : null);
}

function editProduct(p, d = {}, photos = []) {
  const before = d.also_called || p.also_called || [];
  const said = d.description ?? p.description ?? "";
  const rate = d.gst_rate == null ? "" : String(Number(d.gst_rate));
  const gst = el("details", { class: "more-fields", open: Boolean(d.hsn || rate) }, el("summary", { text: t("edit.gst") }),
    field(t("edit.hsn"), "hsn", { value: d.hsn || "", inputmode: "numeric", maxlength: "8" }),
    el("label", { class: "field" }, t("edit.gst_rate"), el("select", { name: "gst_rate" },
      el("option", { value: "", text: "—" }),
      GST_RATES.map((r) => el("option", { value: r, text: r + "%", selected: r === rate })))));
  form(`${t("edit.product")} · ${p.name}`, [
    photoStrip(p, photos),
    field(t("products.name"), "name", { value: p.name }),
    el("label", { class: "field" }, el("span", {}, t("edit.description"), el("small", { class: "s", text: " " + t("edit.description_hint") })),
      el("textarea", { name: "description", rows: "3", maxlength: "600", placeholder: t("edit.description_eg") }, said)),
    amountField(p.price_inr, t("products.price")),
    field(t("products.unit"), "unit", { value: p.unit || "" }),
    field(t("edit.also"), "also", { value: before.join(", "), placeholder: t("edit.also_hint") }),
    field(t("edit.capacity", { unit: p.unit || "" }), "capacity", { value: d.daily_capacity == null ? "" : String(Number(d.daily_capacity)),
      inputmode: "decimal", placeholder: t("edit.nolimit") }),
    field(t("edit.lead"), "lead", { value: d.lead_days == null ? "" : String(d.lead_days), inputmode: "numeric", placeholder: "0" }),
    checkBox(t("edit.selling"), "active", p.active),
    gst,
  ], (v) => {
    const name = (v.name || "").trim();
    if (!name) return t("common.needname");
    const body = { action: "product_edit", ref: p.id, item: p.name, name };
    const price = rupees(v.amount);
    if ((v.amount || "").trim() && !price) return t("common.needamount");
    if (price && price !== Number(p.price_inr)) body.amount_inr = price;
    const unit = (v.unit || "").trim();
    if (unit && unit !== p.unit) body.unit = unit;
    const description = String(v.description || "").replace(/\s+/g, " ").trim();
    if (description !== String(said).replace(/\s+/g, " ").trim()) body.description = description;     // "" takes it off
    Object.assign(body, otherNames(before, v.also));
    const capacity = typedNumber(v.capacity), lead = typedNumber(v.lead);
    if (Number.isNaN(capacity) || Number.isNaN(lead) || (lead !== null && lead > 30)) return t("edit.badnumber");
    if ((capacity ?? 0) !== (Number(d.daily_capacity) || 0)) body.daily_capacity = capacity ?? 0;     // 0 takes the limit off
    if (Math.round(lead ?? 0) !== (Number(d.lead_days) || 0)) body.lead_days = Math.round(lead ?? 0);
    const active = v.active === "on";
    if (active !== Boolean(p.active)) body.active = active;
    const hsn = (v.hsn || "").replace(/\D/g, "");
    if (hsn && hsn !== (d.hsn || "")) body.hsn = hsn;
    if ((v.gst_rate || "") !== rate && v.gst_rate !== "") body.gst_rate = Number(v.gst_rate);
    const keys = Object.keys(body).filter((k) => !["action", "ref", "item", "name"].includes(k));
    if (!keys.length && name === p.name) return t("edit.nochange");
    act(body);
    return null;
  });
}

async function products() {
  const data = await get("products");
  const pictures = data._display?.images || {};
  const details = data._display?.details || {};
  const photos = data._display?.photos || {};
  const card = (p) => {
    const picture = pictures[p.id];
    const count = Number(p.pictures) || (picture ? 1 : 0);
    return el("article", { class: "card product" + (p.active ? "" : " off") },
      el("div", { class: "product-row" },
        el("span", { class: "thumb-wrap" },
          picture ? el("img", { class: "thumb", src: picture, alt: "" }) : el("span", { class: "thumb nopic" }, avatar(p.name)),
          count > 1 ? el("span", { class: "thumb-more", text: "+" + (count - 1), title: t("products.photos", { n: count }) }) : null),
        el("div", { class: "product-main" },
          el("div", { class: "line1" }, el("span", { class: "who", text: p.name }), p.active ? null : el("span", { class: "tag", text: t("products.off") })),
          el("div", { class: "price" }, p.price_inr === null ? "—" : inr(p.price_inr), el("small", { text: " / " + p.unit })),
          p.description ? el("p", { class: "product-desc", text: p.description }) : null,
          p.today ? el("span", { class: "tag " + { out: "owes", full: "owes", notice: "packed", left: "delivered" }[p.today.state],
            text: t("products.today_" + p.today.state, { left: p.today.left, n: p.today.days, next: p.today.next || "" }) }) : null,
          el("div", { class: "meta" },
            p.sold_last_30_days ? el("span", { text: t("products.sold", { q: p.sold_last_30_days }) }) : null,
            p.also_called?.length ? el("span", { text: t("products.also", { x: p.also_called.join(", ") }) }) : null))),
      el("div", { class: "actions" },
        button(t("edit.btn"), () => editProduct(p, details[p.id], photos[p.id] || []), "small primary"),
        button(t("products.change"), () => askAmount(`${t("products.change")} · ${p.name}`, p.price_inr,
          (amount) => act({ action: "price", item: p.name, amount_inr: amount }), t("products.price")), "small"),
        button(picture ? t("products.repicture") : t("products.picture"), (e) => pickPicture(p, e.currentTarget), "small"),
        // With several pictures, taking them off one by one belongs to the Edit form; this button takes all.
        picture && count < 2 ? button(t("products.unpicture"), (e) => act({ action: "unpicture", item: p.name }, e.currentTarget), "small ghost") : null));
  };
  const missing = data.products.filter((p) => p.active && !pictures[p.id]).length;
  return [
    head(t("nav.products"), data.products.length ? shareButton("price_list", t("products.share")) : null,
      data.products.length ? button(t("card.make"), (e) => act({ action: "menu_card" }, e.currentTarget), "ghost") : null,
      button(t("products.add"), addProduct, "primary")),
    data.products.length && missing && missing < data.products.length ? el("p", { class: "hint", text: t("products.missing", { n: missing }) }) : null,
    data.products.length ? el("div", { class: "grid2" }, data.products.map(card)) : none(t("products.none")),
  ];
}

/** A reminder typed in: what, when (the phone's own calendar and clock), about whom, how often. */
function addReminder() {
  form(t("reminders.add"), [
    field(t("edit.what"), "title", { maxlength: "120", placeholder: t("reminders.what_hint") }),
    field(t("reminders.when"), "when", { type: "datetime-local" }),
    field(t("reminders.about"), "about", { maxlength: "80", placeholder: t("reminders.about_hint") }),
    el("label", { class: "field" }, t("reminders.repeat"), el("select", { name: "repeat" },
      ["", "daily", "weekly", "monthly"].map((r) => el("option", { value: r, text: t("reminders.rep_" + (r || "once")) })))),
  ], (v) => {
    const title = (v.title || "").trim();
    if (!title) return t("reminders.needwhat");
    if (!v.when) return t("reminders.needwhen");
    act({ action: "reminder_add", name: title, when: v.when, person: (v.about || "").trim() || null, repeat: v.repeat || null });
    return null;
  });
}

async function reminders() {
  const data = await get("reminders");
  return [
    head(t("nav.reminders"), button(t("reminders.add"), addReminder, "primary")),
    data.reminders.length ? el("div", { class: "rows" }, data.reminders.map((r) => taskRow(r))) : none(t("reminders.none_add")),
  ];
}

/** Stock typed in: bought (with what it cost and from whom), used, or what is on hand right now. */
function addStock(names = [], material = "") {
  const kind = el("select", { name: "stock" }, ["in", "out", "count"].map((k) => el("option", { value: k, text: t("stock.k_" + k) })));
  const bought = el("div", { class: "form-pair" },
    amountField(null, t("stock.cost")), field(t("stock.from"), "person", { maxlength: "80" }));
  kind.addEventListener("change", () => bought.classList.toggle("hidden", kind.value !== "in"));
  form(material ? `${t("stock.add")} · ${material}` : t("stock.add"), [
    el("label", { class: "field" }, t("stock.what"), kind),
    field(t("stock.material"), "item", { value: material, list: "stock-names", maxlength: "80" }),
    el("datalist", { id: "stock-names" }, names.map((n) => el("option", { value: n }))),
    el("div", { class: "form-pair" }, field(t("stock.qty"), "qty", { inputmode: "decimal" }),
      field(t("stock.unit"), "unit", { value: "kg", maxlength: "12" })),
    bought,
  ], (v) => {
    const item = (v.item || "").trim();
    const qty = Number(String(v.qty || "").replace(",", "."));
    if (!item) return t("common.needname");
    if (!(qty > 0)) return t("stock.needqty");
    act({ action: "stock_move", stock: v.stock, item, qty, unit: (v.unit || "kg").trim(),
      amount_inr: v.stock === "in" ? rupees(v.amount) : null, person: v.stock === "in" ? (v.person || "").trim() || null : null });
    return null;
  });
}

async function stock() {
  const data = await get("stock");
  const rows = data.materials || [];
  const short = data.short || [];
  const names = rows.map((m) => m.material);
  return [
    head(t("nav.stock"), rows.length ? shareButton("stock") : null, button(t("stock.add"), () => addStock(names), "primary")),
    short.length ? el("section", { class: "card short-card" }, el("div", { class: "t", text: t("stock.short") }),
      el("div", { class: "rows" }, short.map((m) => el("div", { class: "row" }, el("div", { class: "grow" },
        el("div", { class: "t", text: m.material }), el("div", { class: "s", text: t("stock.have_need", { have: m.in_stock, need: m.needed }) })),
        el("span", { class: "amt owes", text: t("stock.buy", { q: m.to_buy }) }))))) : null,
    rows.length ? el("div", { class: "rows" }, rows.map((m) => el("button", { class: "row click", type: "button", onclick: () => addStock(names, m.material) },
      el("div", { class: "grow t", text: m.material }), el("span", { class: "amt", text: m.in_stock })))) : none(t("stock.none_add")),
  ];
}

async function shared() {
  const links = (await get("shared")).links || [];
  const make = el("div", { class: "filters" }, ["price_list", "orders", "dues", "to_make", "stock"].map((kind) =>
    el("button", { type: "button", text: t("kind." + kind), onclick: (e) => act({ action: "share", kind }, e.currentTarget) })));
  const card = (l) => {
    const live = l.state === "working";
    return el("article", { class: "card" + (live ? "" : " off") },
      el("div", { class: "line1" }, el("span", { class: "who", text: l.title }),
        el("span", { class: "tag " + (live ? "working" : ""), text: t("state." + l.state) })),
      el("div", { class: "meta" }, el("span", { text: t("kind." + l.kind) }), el("span", { text: t("shared.on", { d: l.shared_on }) }),
        live && l.works_until ? el("span", { text: t("shared.until", { d: l.works_until }) }) : null,
        el("span", { text: t("shared.opened", { n: l.opened || 0 }) })),
      live ? el("div", { class: "actions" },
        el("a", { class: "btn small primary", href: l.page, target: "_blank", rel: "noopener", text: t("shared.open") }),
        button(t("shared.copy"), async (e) => {
          const b = e.currentTarget;
          try { await navigator.clipboard.writeText(l.url); b.textContent = t("common.copied"); }
          catch { toast("Could not copy. Open the page and copy its address."); }
        }, "small"),
        button(t("shared.stop"), (e) => act({ action: "stop_sharing", view: l.id, item: l.title }, e.currentTarget), "small danger")) : null);
  };
  return [
    head(t("nav.shared"), button(t("card.make"), (e) => act({ action: "menu_card" }, e.currentTarget), "primary")),
    el("div", { class: "make" }, el("div", { class: "s", text: t("shared.new") }), make),
    links.length ? el("div", { class: "list" }, links.map(card)) : none(t("shared.none")),
  ];
}

// On a phone, everything that does not fit in the five tabs.
/** What it knows about the shop. There are no settings: each line is something the owner said once,
 *  and saying it again changes it. What customers see is marked; what is missing comes with a sentence to say. */
async function about() {
  const k = await get("about");
  const value = (v) => (typeof v === "string" ? v : JSON.stringify(v));
  const row = (f) => el("div", { class: "row" },
    el("div", { class: "grow" }, el("div", { class: "s", text: t("about." + f.key) }), el("div", { class: "t", text: value(f.value) })),
    f.on_page ? el("span", { class: "tag delivered", text: t("about.onpage") }) : null);
  const say = (key) => el("div", { class: "row" },
    el("div", { class: "grow" }, el("div", { class: "t", text: t("about." + key) }), el("div", { class: "s", text: "“" + t("about.say." + key) + "”" })),
    button(t("about.sayit"), () => { show("talk"); draft(t("about.say." + key)); }, "small"));
  return [
    head(t("nav.about")),
    el("p", { class: "hint", text: t("about.hint") }),
    k.facts?.length ? el("div", { class: "rows" }, k.facts.map(row)) : none(t("about.none")),
    k.missing?.length ? [eyebrow(t("about.missing")), el("div", { class: "rows" }, k.missing.map(say))] : null,
  ];
}

/** Family and helpers: who else uses this business on their own phone, and what they may change. The owner's. */
async function helpers() {
  const list = (await api(`/api/helpers?seller_id=${encodeURIComponent(seller.id)}`)).helpers || [];
  const POWERS = ["orders", "money", "shop"];
  const save = async (body, from) => {
    if (from) from.disabled = true;
    try { return await api("/api/helpers", { json: { seller_id: seller.id, ...body } }); }
    catch (e) { toast(e.message); return null; } finally { if (from) from.disabled = false; }
  };
  const row = (h) => el("article", { class: "card helper" },
    el("div", { class: "line1" }, avatar(h.name), el("span", { class: "who", text: h.name }), el("span", { class: "no", text: phone(h.phone) }),
      el("span", { class: "tag " + (h.state === "joined" ? "delivered" : "received"), text: t("helpers." + h.state) })),
    el("div", { class: "chips" }, POWERS.map((p) => el("button", { type: "button", class: h.powers.includes(p) ? "on" : "",
      text: t("helpers.power_" + p), onclick: async (e) => {
        const next = h.powers.includes(p) ? h.powers.filter((x) => x !== p) : [...h.powers, p];
        if (await save({ helper: h.id, powers: next.length ? next : ["orders"] }, e.currentTarget)) draw({ quiet: true });
      } }))),
    el("div", { class: "actions" }, button(t("helpers.remove"), async (e) => {
      if (await save({ helper: h.id, remove: true }, e.currentTarget)) { toast(t("helpers.removed", { name: h.name })); draw({ quiet: true }); }
    }, "small ghost danger")));
  const invite = () => {
    const picks = el("div", { class: "chips" }, POWERS.map((p) => el("label", { class: "chip-check" },
      el("input", { type: "checkbox", name: "power", value: p, checked: p === "orders" }), el("span", { text: t("helpers.power_" + p) }))));
    form(t("helpers.invite"), [field(t("helpers.name"), "name"), field(t("helpers.phone"), "phone"), picks], (v, box) => {
      const powers = [...box.querySelectorAll("input[name=power]:checked")].map((x) => x.value);
      save({ name: (v.name || "").trim(), phone: (v.phone || "").trim(), powers }).then((made) => {
        if (!made) return;
        const text = t("helpers.message", { name: (v.name || "").trim(), link: made.link });
        openSheet(t("helpers.send"), shareCard({ kind: "message", to: (v.name || "").trim(), phone: null, text,
          link: "https://wa.me/?text=" + encodeURIComponent(text) }));
        draw({ quiet: true });
      });
      return null;
    });
  };
  return [
    head(t("nav.helpers"), button(t("helpers.invite"), invite, "primary")),
    el("p", { class: "hint", text: t("helpers.hint") }),
    list.length ? el("div", { class: "list" }, list.map(row)) : none(t("helpers.none")),
  ];
}

function more() {
  const go = (view) => el("button", { type: "button", onclick: () => show(view) }, icon(view, 26), t("nav." + view));
  const names = [["te", "తెలుగు"], ["hi", "हिन्दी"], ["en", "English"]];
  const notify = $("#notify");
  return [
    head(t("nav.more")),
    el("div", { class: "more-grid" }, ["people", "products", "reminders", "stock", "shared", "about",
      ...(OWNER && !business?.helper ? ["helpers"] : [])].map(go)),
    el("label", { class: "switch big-switch" }, el("input", { type: "checkbox", id: "large-type",
      checked: document.documentElement.classList.contains("large"), onchange: (e) => {
        document.documentElement.classList.toggle("large", e.target.checked);
        try { localStorage.setItem("bb.large", e.target.checked ? "1" : "0"); } catch { /* this visit only */ }
      } }), el("span", { text: t("more.large") })),
    eyebrow(t("more.language")),
    el("div", { class: "lang" }, names.map(([code, name]) =>
      el("button", { type: "button", dataset: { lang: code }, class: code === language() ? "on" : "", text: name }))),
    OWNER && !notify.classList.contains("hidden") ? button(t("menu.reminders"), () => notify.click()) : null,
    OWNER ? button(t("menu.logout"), () => $("#logout").click(), "ghost danger") : null,
  ];
}

const SCREENS = { today, orders, money, people, products, reminders, stock, shared, more, festival, about, helpers };

// ---------- moving between screens ----------

async function draw({ quiet = false } = {}) {
  if (current === "talk" || !seller.id) return;
  const mine = ++drawn, view = current;
  if (!quiet) office.replaceChildren(head(t("nav." + view)), skeleton());
  try {
    earlier = false;
    const nodes = flat(await SCREENS[view]());
    if (earlier) nodes.unshift(el("p", { class: "offline-note", text: t("offline.earlier") }));
    if (mine === drawn) office.replaceChildren(...nodes);
  } catch (e) {
    if (mine === drawn && !quiet) office.replaceChildren(head(t("nav." + view)), none(t("common.failed"), e.message));
  }
}

// The number beside Today: orders that are due today or late.
async function count() {
  if (!seller.id) return;
  try {
    const p = await get("today");
    const n = (p.orders_overdue || []).length + (p.orders_due || []).length;
    $("#count-today").textContent = n;
    $("#count-today").classList.toggle("hidden", !n);
  } catch { /* the number is a convenience */ }
}

export function show(view, { push = true } = {}) {
  if (view === "making") { picked.ordersView = "making"; view = "orders"; }
  if (view !== "talk" && !SCREENS[view]) view = "talk";
  current = view;
  $("#view-talk").classList.toggle("hidden", view !== "talk");
  pane.classList.toggle("hidden", view === "talk");
  for (const b of $$("[data-view]")) {
    const other = b.closest(".tabs") && b.dataset.view === "more" && !TABS.includes(view);
    b.classList.toggle("on", b.dataset.view === view || Boolean(other));
  }
  if (push && (location.hash.slice(1) || "talk") !== view) {
    history.pushState(null, "", view === "talk" ? location.pathname + location.search : "#" + view);
  }
  if (view !== "talk") { pane.scrollTop = 0; draw(); }
}

document.addEventListener("click", (e) => {
  const lang = e.target.closest("[data-lang]");
  if (lang) { setLanguage(lang.dataset.lang); return; }
  const nav = e.target.closest("[data-view]");
  if (nav) show(nav.dataset.view);
});
window.addEventListener("popstate", () => show(location.hash.slice(1) || "talk", { push: false }));
window.addEventListener("business-opened", (e) => { business = e.detail.business; count(); draw(); });
window.addEventListener("records-changed", () => { draw({ quiet: true }); count(); });
window.addEventListener("language-changed", () => draw({ quiet: true }));

show(location.hash.slice(1) || "talk", { push: false });
