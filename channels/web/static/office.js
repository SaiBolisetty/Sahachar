// The back office: a screen for each part of the business, drawn from the same records the
// assistant reads. A tap here that changes something goes through the same checks as a sentence
// in the conversation, and shows up there too, so the assistant always knows what was done by hand.

import { $, $$, OWNER, api, el, inr, seller, toast } from "/static/common.js";
import { language, setLanguage, t } from "/static/i18n.js";
import { confirmCard, draft, previewBrief, shareCard } from "/static/chat.js";

const office = $("#office");
const pane = $("#view-office");
const sheet = $("#sheet");
const sheetBody = $("#sheet-body");
const TABS = ["talk", "today", "orders", "money", "more"];
const LOCALE = { te: "te-IN", hi: "hi-IN", en: "en-IN" };
const picked = { orders: "open" };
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
const get = (screen, query = "") => api(`/api/office/${screen}?seller_id=${encodeURIComponent(seller.id)}${query}`);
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
    const problem = onSave(Object.fromEntries(new FormData(node)));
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
  if (ask) {
    openSheet(null, confirmCard(ask, { onAnswered: (answer) => {
      closeSheet();
      if (answer) settle(answer, { said: true }); else show("talk");
    } }));
  } else if (share) openSheet(null, shareCard(share));
  else { closeSheet(); toast((result.reply || "").replace(/^✓\s*/, "")); }
  draw({ quiet: true });
  count();
}

async function act(payload, from = null) {
  if (from) from.disabled = true;
  try {
    settle(await api("/api/office/act", { json: { seller_id: seller.id, ...payload } }));
  } catch (e) { toast(e.message); } finally { if (from) from.disabled = false; }
}

async function remind(r, action, from) {
  from.disabled = true;
  try {
    const label = `${action === "done" ? "Done" : "Remind me tomorrow"}: ${r.title}`;
    settle(await api("/api/reminder", { json: { seller_id: seller.id, commitment: r.id, action, label } }));
  } catch (e) { toast(e.message); from.disabled = false; }
}

// ---------- pieces shared by screens ----------

function orderCard(o, { late = false } = {}) {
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
  return el("article", { class: "card" },
    el("div", { class: "line1" }, el("span", { class: "who", text: o.customer || "—" }), el("span", { class: "no", text: o.order }),
      tag(o.status), el("span", { class: "amt", text: inr(total) })),
    o.what ? el("div", { class: "what", text: o.what }) : null,
    el("div", { class: "meta" },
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
      button(t("reminders.tomorrow"), (e) => remind(r, "snooze", e.currentTarget), "small")) : null);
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

async function today() {
  const p = await get("today");
  const late = p.orders_overdue || [], due = p.orders_due || [], tasks = p.reminders_and_tasks || [], coming = p.coming_up || [];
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
  const hero = el("section", { class: "hero" },
    el("div", { class: "hero-top" },
      el("div", {}, el("div", { class: "hi", text: name ? t("today.hi", { name }) : t("nav.today") }),
        el("div", { class: "date", text: date + (p.calendar === "closed" ? " · " + t("today.closedday") : "") })),
      brief),
    el("span", { class: "bar" }),
    el("div", { class: "stats" },
      stat(inr(collect), t("today.collect"), "money", collect ? t("today.from", { n: p.people_owing }) : null),
      stat(String(due.length + late.length), t("today.due"), "orders"),
      stat(String(tasks.length), t("today.tasks"), "reminders")));
  return [
    hero,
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

async function orders() {
  const status = picked.orders;
  const data = await get("orders", "&status=" + status);
  const filters = el("div", { class: "filters" }, ["open", "all", "delivered", "cancelled"].map((s) =>
    el("button", { type: "button", class: s === status ? "on" : "", text: t("orders." + s), onclick: () => { picked.orders = s; draw(); } })));
  return [
    head(t("nav.orders"), data.orders.length && status === "open" ? shareButton("orders") : null),
    filters,
    data.orders.length ? el("div", { class: "list" }, data.orders.map((o) => orderCard(o))) : none(t("orders.none")),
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
    act({ action: "payment", person: v.person.trim(), amount_inr: amount, direction: v.direction });
    return null;
  });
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
        (amount) => act({ action: "payment", person: p.name, amount_inr: amount })), "small"),
      button(t("money.statement"), (e) => act({ action: "share", kind: "statement", person: p.name }, e.currentTarget), "small ghost")));
  const entry = (x) => {
    const came = x.what === "received";
    return el("div", { class: "row" },
      el("div", { class: "grow" }, el("div", { class: "t", text: x.with || role(x.for) || x.note || "—" }),
        el("div", { class: "s", text: [x.when, x.with ? role(x.for) : null, x.by, x.order].filter(Boolean).join(" · ") })),
      el("span", { class: "amt" + (came ? " in" : ""), text: (came ? "+ " : "− ") + inr(x.amount_inr) }));
  };
  return [
    head(t("nav.money"), button(t("money.add"), addEntry, "primary")),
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

// One person: what is known about them, their orders and payments, and what to do next.
async function person(p) {
  const owed = Number(p.pending_inr || 0);
  const top = el("div", { class: "person" }, avatar(p.name),
    el("div", { class: "grow" }, el("h2", { text: p.name }), el("div", { class: "s", text: [role(p.role), phone(p.phone)].filter(Boolean).join(" · ") }),
      p.still_needed?.length ? el("div", { class: "s todo", text: t("people.missing", { x: p.still_needed.map(role).join(", ") }) }) : null),
    owed > 0 ? el("span", { class: "amt owes", text: inr(owed) }) : null);
  const actions = el("div", { class: "actions" },
    owed > 0 ? button(t("orders.gotpaid"), () => askAmount(`${t("orders.gotpaid")} · ${p.name}`, owed,
      (amount) => act({ action: "payment", person: p.name, amount_inr: amount })), "small primary") : null,
    owed > 0 ? button(t("money.remind"), (e) => act({ action: "remind_payment", person: p.name }, e.currentTarget), "small") : null,
    p.orders ? button(t("money.statement"), (e) => act({ action: "share", kind: "statement", person: p.name }, e.currentTarget), "small") : null,
    button(t("people.ask"), () => { closeSheet(); show("talk"); draft(t("ask.person", { name: p.name })); }, "small ghost"));
  const rest = el("div", { class: "sheet-rest" }, el("div", { class: "skeleton" }));
  openSheet(null, [top, actions, rest]);
  try {
    const d = await api(`/api/node/${p.id}?seller_id=${encodeURIComponent(seller.id)}`);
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

async function people() {
  const data = await get("people");
  if (!data.people.length) return [head(t("nav.people")), none(t("people.none"))];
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
    head(t("nav.people")),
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

async function products() {
  const data = await get("products");
  const pictures = data._display?.images || {};
  const card = (p) => {
    const picture = pictures[p.id];
    return el("article", { class: "card product" + (p.active ? "" : " off") },
      el("div", { class: "product-row" },
        picture ? el("img", { class: "thumb", src: picture, alt: "" }) : el("span", { class: "thumb nopic" }, avatar(p.name)),
        el("div", { class: "product-main" },
          el("div", { class: "line1" }, el("span", { class: "who", text: p.name }), p.active ? null : el("span", { class: "tag", text: t("products.off") })),
          el("div", { class: "price" }, p.price_inr === null ? "—" : inr(p.price_inr), el("small", { text: " / " + p.unit })),
          el("div", { class: "meta" },
            p.sold_last_30_days ? el("span", { text: t("products.sold", { q: p.sold_last_30_days }) }) : null,
            p.also_called?.length ? el("span", { text: t("products.also", { x: p.also_called.join(", ") }) }) : null))),
      el("div", { class: "actions" },
        button(t("products.change"), () => askAmount(`${t("products.change")} · ${p.name}`, p.price_inr,
          (amount) => act({ action: "price", item: p.name, amount_inr: amount }), t("products.price")), "small"),
        button(picture ? t("products.repicture") : t("products.picture"), (e) => pickPicture(p, e.currentTarget), "small"),
        picture ? button(t("products.unpicture"), (e) => act({ action: "unpicture", item: p.name }, e.currentTarget), "small ghost") : null));
  };
  const missing = data.products.filter((p) => p.active && !pictures[p.id]).length;
  return [
    head(t("nav.products"), data.products.length ? shareButton("price_list", t("products.share")) : null,
      button(t("products.add"), addProduct, "primary")),
    data.products.length && missing && missing < data.products.length ? el("p", { class: "hint", text: t("products.missing", { n: missing }) }) : null,
    data.products.length ? el("div", { class: "grid2" }, data.products.map(card)) : none(t("products.none")),
  ];
}

async function reminders() {
  const data = await get("reminders");
  return [
    head(t("nav.reminders")),
    data.reminders.length ? el("div", { class: "rows" }, data.reminders.map((r) => taskRow(r))) : none(t("reminders.none")),
  ];
}

async function stock() {
  const rows = (await get("stock")).materials || [];
  return [
    head(t("nav.stock"), rows.length ? shareButton("stock") : null),
    rows.length ? el("div", { class: "rows" }, rows.map((m) => el("div", { class: "row" },
      el("div", { class: "grow t", text: m.material }), el("span", { class: "amt", text: m.in_stock })))) : none(t("stock.none")),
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
    head(t("nav.shared")),
    el("div", { class: "make" }, el("div", { class: "s", text: t("shared.new") }), make),
    links.length ? el("div", { class: "list" }, links.map(card)) : none(t("shared.none")),
  ];
}

// On a phone, everything that does not fit in the five tabs.
function more() {
  const go = (view) => el("button", { type: "button", onclick: () => show(view) }, icon(view, 26), t("nav." + view));
  const names = [["te", "తెలుగు"], ["hi", "हिन्दी"], ["en", "English"]];
  const notify = $("#notify");
  return [
    head(t("nav.more")),
    el("div", { class: "more-grid" }, ["people", "products", "reminders", "stock", "shared"].map(go)),
    eyebrow(t("more.language")),
    el("div", { class: "lang" }, names.map(([code, name]) =>
      el("button", { type: "button", dataset: { lang: code }, class: code === language() ? "on" : "", text: name }))),
    OWNER && !notify.classList.contains("hidden") ? button(t("menu.reminders"), () => notify.click()) : null,
    OWNER ? button(t("menu.logout"), () => $("#logout").click(), "ghost danger") : null,
  ];
}

const SCREENS = { today, orders, money, people, products, reminders, stock, shared, more };

// ---------- moving between screens ----------

async function draw({ quiet = false } = {}) {
  if (current === "talk" || !seller.id) return;
  const mine = ++drawn, view = current;
  if (!quiet) office.replaceChildren(head(t("nav." + view)), skeleton());
  try {
    const nodes = flat(await SCREENS[view]());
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
