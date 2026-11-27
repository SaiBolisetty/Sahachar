// The operator's list of people who asked to join: approve (business + invite + the message to send), decline.
import { api, el } from "/static/common.js";

const TRADE = { pickles: "Pickles, podis", sweets: "Sweets, snacks", tailor: "Tailor, boutique", tiffin: "Tiffin, tea stall",
  hostel: "Hostel, PG", kirana: "Kirana, general store", bakery: "Home baker", other: "Other" };
const LANG = { te: "Telugu", hi: "Hindi", en: "English" };
const when = (iso) => (iso ? new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }) : "");
const spaced = (p) => `${p.slice(0, 5)} ${p.slice(5)}`;
let show = "new";

async function copy(text, button) {
  try { await navigator.clipboard.writeText(text); button.textContent = "Copied"; }
  catch { button.textContent = "Select the text and copy it"; }
  setTimeout(() => { button.textContent = "Copy the message"; }, 2200);
}

function sentBox(r, made) {
  const copyBtn = el("button", { class: "btn small", type: "button", text: "Copy the message" });
  copyBtn.addEventListener("click", () => copy(made.message, copyBtn));
  return el("div", { class: "sent" },
    el("b", { text: `Invite ready for ${r.name}. It works once, for ${made.valid_days} days.` }),
    el("pre", { text: made.message }),
    el("div", { class: "row" },
      el("a", { class: "btn primary small", href: made.whatsapp, target: "_blank", rel: "noopener", text: "Send on WhatsApp" }),
      copyBtn),
    el("span", { class: "muted", text: "WhatsApp opens with the message written; press send there. Nothing is sent by itself." }));
}

function card(r) {
  const box = el("div", { class: "req" + (r.status === "new" ? " new" : "") });
  const busy = (on) => box.querySelectorAll("button").forEach((b) => { b.disabled = on; });
  async function decide(decision, button) {
    busy(true);
    const before = button.textContent;
    button.textContent = "Working…";
    try {
      const made = await api("/api/leads/decide", { json: { id: r.id, decision } });
      if (decision === "decline") { await load(); return; }
      r.status = "approved";
      box.querySelector(".acts").replaceChildren(...actions(r));
      box.querySelector(".sent")?.remove();
      box.append(sentBox(r, made));
      box.classList.remove("new");
      refreshCounts();
    } catch (e) {
      alertIn(box, e.message);
      button.textContent = before;
    } finally { busy(false); }
  }
  function actions(row) {
    if (row.status === "approved") {
      return [el("span", { class: "tag approved", text: row.business_now ? `Business: ${row.business_now}` : "Approved" }),
        el("button", { class: "btn small", type: "button", text: "New invite", onclick: (e) => decide("invite_again", e.currentTarget) })];
    }
    const list = [el("button", { class: "btn primary", type: "button", text: row.phone_taken ? "Approve (number already a business)" : "Approve",
      onclick: (e) => decide("approve", e.currentTarget) })];
    if (row.status === "new") list.push(el("button", { class: "btn ghost small", type: "button", text: "Decline", onclick: (e) => decide("decline", e.currentTarget) }));
    else list.push(el("span", { class: "tag declined", text: "Declined" }));
    return list;
  }
  box.append(
    el("div", {},
      el("h2", { text: `${r.name} · ${r.business_name}` }),
      el("div", { class: "meta" },
        el("span", {}, el("b", { text: TRADE[r.trade] || r.trade })),
        el("span", { text: `+91 ${spaced(r.phone)}` }),
        r.city ? el("span", { text: r.city }) : null,
        el("span", { text: `Speaks ${LANG[r.language] || r.language}` }),
        el("span", { text: when(r.created_at) }),
        el("span", { class: "tag " + r.status, text: r.status })),
      r.note ? el("p", { class: "note", text: r.note }) : null),
    el("div", { class: "acts" }, ...actions(r)));
  return box;
}

function alertIn(box, text) {
  box.querySelector(".err")?.remove();
  box.append(el("p", { class: "err muted", style: "grid-column:1/-1;color:var(--kumkum)", text }));
}

let counts = { new: 0, approved: 0, declined: 0 };
function refreshCounts() {
  document.getElementById("sum").textContent = `${counts.new} new · ${counts.approved} approved · ${counts.declined} declined`;
}

async function load() {
  const list = document.getElementById("list");
  try {
    const data = await api(`/api/leads?status=${show}`);
    counts = data.counts;
    refreshCounts();
    list.replaceChildren(...(data.requests.length ? data.requests.map(card)
      : [el("div", { class: "empty", text: show === "new" ? "Nobody new yet. Requests from the front page appear here." : "Nothing here." })]));
  } catch (e) {
    list.replaceChildren(el("div", { class: "empty", text: e.message }));
  }
}

document.querySelectorAll("[data-show]").forEach((b) => b.addEventListener("click", () => {
  show = b.dataset.show;
  document.querySelectorAll("[data-show]").forEach((x) => x.classList.toggle("on", x === b));
  load();
}));
load();
