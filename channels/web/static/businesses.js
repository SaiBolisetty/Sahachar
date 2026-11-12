// The operator's list of businesses: state, last activity, this month's figures and spend; learned words on demand.
import { api, el, inr } from "/static/common.js";

const when = (iso) => (iso ? new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }) : "never");

function row(b) {
  const state = b.state === "onboarded" ? "onboarded" : b.state === "getting to know" ? "getting" : "";
  const words = el("tr", { class: "hidden" }, el("td", { colspan: "10" }, el("div", { class: "words" })));
  const open = el("button", { class: "link", type: "button", text: "Words", onclick: async () => {
    words.classList.toggle("hidden");
    const box = words.querySelector(".words");
    if (box.childElementCount) return;
    box.append(el("span", { text: "Loading…" }));
    try {
      const { words: list } = await api(`/api/learned-words?seller_id=${encodeURIComponent(b.id)}`);
      box.replaceChildren(...(list.length ? list.map((w) => el("span", { class: w.kind === "not_entity" ? "no" : "",
        text: w.kind === "not_entity" ? `“${w.phrase}” is never a person` : `${w.phrase} → ${w.means ?? "?"} · ${w.used}` })) : [el("span", { text: "Nothing learned yet." })]));
    } catch (e) { box.replaceChildren(el("span", { text: e.message })); }
  } });
  return [el("tr", {},
    el("td", {}, el("a", { href: `/?seller=${encodeURIComponent(b.id)}`, text: b.business }), b.test ? el("span", { class: "tag test", text: " test" }) : null),
    el("td", {}, `${b.owner} · ${b.phone}`, el("div", { class: "muted", text: b.language + (b.consented ? " · agreed" : " · not agreed yet") })),
    el("td", {}, el("span", { class: "tag " + state, text: b.state })),
    el("td", {}, when(b.last_at), b.last_channel ? el("div", { class: "muted", text: b.last_channel }) : null),
    el("td", { class: "n" }, `${b.orders_month} · ${inr(b.value_month)}`),
    el("td", { class: "n", text: String(b.page_orders_month) }),
    el("td", { class: "n", text: String(b.helpers) }),
    el("td", { class: "n", text: String(b.turns_month) }),
    el("td", { class: "n", text: inr(b.spend_month) }),
    el("td", {}, open)), words];
}

(async () => {
  try {
    const { businesses } = await api("/api/businesses");
    document.getElementById("rows").replaceChildren(...businesses.flatMap(row));
    const spend = businesses.reduce((s, b) => s + Number(b.spend_month || 0), 0);
    document.getElementById("sum").textContent = `${businesses.length} businesses · ${inr(spend)} spent this month`;
  } catch (e) {
    document.getElementById("rows").replaceChildren(el("tr", {}, el("td", { colspan: "10", text: e.message })));
  }
})();
