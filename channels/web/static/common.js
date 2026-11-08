// Shared by the chat page and the memory graph page.
// Everything that comes from the server is put on the page with textContent, never as HTML.

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2), value);
    else if (key === "dataset") Object.assign(node.dataset, value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return node;
}

// True in the owner's own app, where there is one business and a sign-in. The server sets the
// class on the page before any script runs.
export const OWNER = document.documentElement.classList.contains("owner-app");

export async function api(path, options = {}) {
  const init = { method: options.method || "GET", headers: {} };
  if (options.json !== undefined) {
    init.method = options.method || "POST";
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(options.json);
  } else if (options.form) {
    init.method = "POST";
    init.body = options.form;
  }
  const response = await fetch(path, init);
  if (response.status === 401 && OWNER) { location.replace("/login"); throw new Error("Sign in first."); }
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try { detail = (await response.json()).detail || detail; } catch { /* not JSON */ }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return options.blob ? response.blob() : response.json();
}

export const inr = (amount) => {
  const n = Number(amount || 0);
  return "₹" + n.toLocaleString("en-IN", { maximumFractionDigits: Number.isInteger(n) ? 0 : 2 });
};

// What the amount check did to a reply, in one line. Empty when it had nothing to say.
export function guardText(guard) {
  if (!guard) return "";
  const list = (values) => (values || []).map((v) => "₹" + v).join(", ");
  const parts = [];
  if (guard.invented_amounts?.length) {
    const how = {
      rewritten: "the assistant corrected its reply",
      replaced_with_tool_summaries: "the reply was replaced with what the tools saved",
      marked_as_estimates: "they were marked as estimates",
    }[guard.outcome] || "the reply was corrected";
    parts.push(`Amount check: ${list(guard.invented_amounts)} was in no record, so ${how}.`);
  }
  if (guard.estimates?.length) {
    parts.push(`General figures, not from the records, shown with ~: ${list(guard.estimates)}.`);
  }
  return parts.join(" ");
}

export function clock(iso) {
  if (!iso) return "";
  return new Date(iso).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
}

export function dayAndClock(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  const today = new Date();
  const sameDay = d.toDateString() === today.toDateString();
  const day = sameDay ? "" : d.toLocaleDateString("en-IN", { day: "numeric", month: "short" }) + ", ";
  return day + clock(iso);
}

export function toast(message, ms = 3200) {
  $$(".toast").forEach((t) => t.remove());
  const node = el("div", { class: "toast", role: "status", text: message });
  document.body.append(node);
  setTimeout(() => node.remove(), ms);
}

// ---------- theme ----------
export function initTheme(button) {
  const saved = localStorage.getItem("bb.theme");
  if (saved) document.documentElement.dataset.theme = saved;
  const isDark = () => (document.documentElement.dataset.theme
    || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark";
  const paint = () => { button.textContent = isDark() ? "☀" : "☾"; button.title = isDark() ? "Light mode" : "Dark mode"; };
  button.addEventListener("click", () => {
    const next = isDark() ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("bb.theme", next);
    paint();
    document.dispatchEvent(new CustomEvent("themechange"));
  });
  paint();
}

export const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

// ---------- businesses ----------
export const seller = {
  get id() { return new URLSearchParams(location.search).get("seller") || localStorage.getItem("bb.seller") || ""; },
  set id(value) { localStorage.setItem("bb.seller", value); },
};

export async function initSellers(select, onChange) {
  const dialog = buildSellerDialog(async (created) => {
    seller.id = created.seller_id;
    await refresh();
    onChange(seller.id);
  });
  async function refresh() {
    const { sellers } = await api("/api/sellers");
    select.replaceChildren(
      ...sellers.map((s) => el("option", { value: s.id, text: s.business_name || s.display_name })),
      OWNER ? null : el("option", { value: "__new", text: "+ New business…" }),
    );
    if (!sellers.length) { dialog.showModal(); return []; }
    const current = sellers.find((s) => s.id === seller.id) || sellers[sellers.length - 1];
    seller.id = current.id;
    select.value = current.id;
    return sellers;
  }
  select.addEventListener("change", () => {
    if (select.value === "__new") { select.value = seller.id; dialog.showModal(); return; }
    seller.id = select.value;
    const url = new URL(location.href);
    url.searchParams.delete("seller"); url.searchParams.delete("turn");
    history.replaceState(null, "", url);
    onChange(seller.id);
  });
  const sellers = await refresh();
  if (sellers.length) onChange(seller.id);
  return { refresh, sellers: () => api("/api/sellers") };
}

function buildSellerDialog(onCreated) {
  const error = el("div", { class: "error-text" });
  const field = (label, name, attrs = {}) => el("label", { class: "field" }, label, el("input", { name, required: true, ...attrs }));
  const language = el("select", { name: "language" },
    el("option", { value: "te", text: "Telugu" }), el("option", { value: "hi", text: "Hindi" }),
    el("option", { value: "en", text: "English" }));
  const form = el("form", { class: "dialog-body", method: "dialog" },
    el("h2", { text: "Add a business" }),
    el("p", { class: "muted", text: "This creates an empty memory. Everything else it learns by listening." }),
    field("Business name", "business_name", { placeholder: "Sai Pickles", autocomplete: "off" }),
    field("Owner's name", "display_name", { placeholder: "Sai", autocomplete: "off" }),
    field("Owner's WhatsApp number", "phone", { placeholder: "98480 12345", inputmode: "tel", autocomplete: "off" }),
    el("label", { class: "field" }, "Language they speak", language),
    error,
    el("div", { class: "dialog-actions" },
      el("button", { class: "btn ghost", type: "button", text: "Cancel", onclick: () => dialog.close() }),
      el("button", { class: "btn primary", type: "submit", text: "Create" })),
  );
  const dialog = el("dialog", {}, form);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.textContent = "";
    try {
      const created = await api("/api/sellers", { json: Object.fromEntries(new FormData(form)) });
      dialog.close();
      form.reset();
      await onCreated(created);
    } catch (e) { error.textContent = e.message; }
  });
  document.body.append(dialog);
  return dialog;
}

// ---------- status ----------
export async function initStatus(container) {
  const config = await api("/api/config");
  container.replaceChildren(
    el("span", { class: `pill hide-sm ${config.vertex ? "ok" : "bad"}`, title: `The chat model (${config.provider || "google"})` },
      el("i", { class: "dot" }), config.vertex ? config.model : "Chat model not configured"),
    el("span", { class: `pill hide-sm ${config.sarvam ? "ok" : "bad"}`, title: "Speech on Sarvam" },
      el("i", { class: "dot" }), config.sarvam ? `Sarvam ${config.stt_model}` : "Sarvam not configured"),
  );
  return config;
}

export function paintBudget(meter, budget) {
  if (!budget || !meter) return;
  const used = Number(budget.used_inr || 0), limit = Number(budget.limit_inr || 0);
  const fill = $(".meter-fill", meter);
  fill.style.width = limit ? Math.min(100, (used / limit) * 100) + "%" : "0%";
  fill.className = "meter-fill" + (budget.exceeded ? " over" : budget.warning ? " warn" : "");
  $(".meter-used", meter).textContent = `${inr(used.toFixed(2))} of ${inr(limit)}`;
}
