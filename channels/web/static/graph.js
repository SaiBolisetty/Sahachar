import { $, $$, api, cssVar, dayAndClock, el, guardText, initSellers, initStatus, initTheme, inr, paintBudget, seller, toast } from "/static/common.js";

const KIND_COLOR = { business: "--accent", person: "--green", item: "--gold", material: "--brown", place: "--blue", order: "--purple", reminder: "--teal" };
const KIND_LABEL = {
  business: ["the business", "businesses"], person: ["person", "people"], item: ["product", "products"],
  material: ["raw material", "raw materials"], place: ["place", "places"], order: ["order", "orders"],
  reminder: ["reminder", "reminders"],
};
const countLabel = (kind, n) => {
  const [one, many] = KIND_LABEL[kind] || [kind, kind + "s"];
  return kind === "business" && n === 1 ? one : `${n} ${n === 1 ? one : many}`;
};

let cy = null;
let snapshot = null;
let turns = [];
let layersOn = { orders: true, reminders: true };
let replayAt = null;            // null = live; otherwise a timestamp in ms
let selection = null;           // { type: "node" | "order" | "reminder" | "turn", id }
let firstLayoutDone = false;
let timer = null;
let pendingTurn = new URLSearchParams(location.search).get("turn");

const colorOf = (kind) => cssVar(KIND_COLOR[kind] || "--ink-3");
const fill = (node, ...kids) => node.replaceChildren(...kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false));
const short = (text, n = 26) => (text && text.length > n ? text.slice(0, n - 1) + "…" : text || "");

// ---------- build graph elements from a snapshot ----------

function build(data) {
  const elements = new Map();
  const entityIds = new Set(data.nodes.map((n) => n.id));
  for (const n of data.nodes) {
    const pending = Number(n.pending_inr || 0);
    elements.set(n.id, { group: "nodes", data: {
      id: n.id, type: "entity", kind: n.kind, name: n.name,
      label: n.name + (pending > 0 ? `\n${inr(pending)} due` : ""),
      size: n.kind === "business" ? 50 : 26 + Math.min(Number(n.mentions || 0), 14) * 1.6,
      color: colorOf(n.kind), created: Date.parse(n.created_at), turn: n.created_turn || "",
    } });
  }
  for (const e of data.edges) {
    if (!entityIds.has(e.from_entity_id) || !entityIds.has(e.to_entity_id)) continue;
    const attrs = e.attributes || {};
    const extra = attrs.times ? ` ×${attrs.times}` : "";
    elements.set(e.id, { group: "edges", data: {
      id: e.id, source: e.from_entity_id, target: e.to_entity_id, type: "rel",
      label: e.relation.replaceAll("_", " ") + extra, created: Date.parse(e.created_at), turn: e.created_turn || "",
    } });
  }
  if (layersOn.orders) {
    for (const o of data.orders) {
      const id = "o:" + o.id;
      const balance = Number(o.balance_inr || 0);
      elements.set(id, { group: "nodes", data: {
        id, type: "order", kind: "order", name: `Order #${o.order_no}`,
        label: `#${o.order_no} ${o.status}\n${inr(o.total_inr)}${balance > 0 ? " · due " + inr(balance) : " · paid"}`,
        size: 24, color: colorOf("order"), created: Date.parse(o.placed_at), turn: "",
      } });
      if (o.customer_entity_id && entityIds.has(o.customer_entity_id)) {
        elements.set(id + ">c", { group: "edges", data: { id: id + ">c", source: o.customer_entity_id, target: id, type: "op", label: "", created: Date.parse(o.placed_at) } });
      }
      for (const item of o.item_entities || []) {
        if (entityIds.has(item)) elements.set(`${id}>${item}`, { group: "edges", data: { id: `${id}>${item}`, source: id, target: item, type: "op", label: "", created: Date.parse(o.placed_at) } });
      }
    }
  }
  if (layersOn.reminders) {
    for (const c of data.commitments) {
      const id = "c:" + c.id;
      const when = c.remind_at || c.due_at;
      elements.set(id, { group: "nodes", data: {
        id, type: "reminder", kind: "reminder", name: c.title,
        label: `⏰ ${short(c.title, 24)}` + (when ? `\n${dayAndClock(when)}` : ""),
        size: 22, color: colorOf("reminder"), created: Date.parse(c.created_at), turn: "",
      } });
      const orderNode = c.about_order_id ? "o:" + c.about_order_id : null;
      const target = (orderNode && elements.has(orderNode)) ? orderNode
        : (c.about_entity_id && entityIds.has(c.about_entity_id)) ? c.about_entity_id : data.business_id;
      elements.set(id + ">a", { group: "edges", data: { id: id + ">a", source: id, target, type: "op", label: "", created: Date.parse(c.created_at) } });
    }
  }
  return elements;
}

function style() {
  const ink = cssVar("--ink"), ink3 = cssVar("--ink-3"), bg = cssVar("--bg"), surface = cssVar("--surface");
  const line = cssVar("--ink-3"), accent = cssVar("--accent"), gold = cssVar("--gold");
  const font = "Segoe UI, system-ui, Nirmala UI, Noto Sans Telugu, sans-serif";
  return [
    { selector: "node", style: {
      "background-color": "data(color)", label: "data(label)", color: ink, "font-size": 11, "font-family": font,
      "font-weight": 600, "text-wrap": "wrap", "text-max-width": 120, "text-valign": "bottom", "text-margin-y": 5,
      width: "data(size)", height: "data(size)", "border-width": 2, "border-color": surface, "line-height": 1.25,
      "text-background-color": bg, "text-background-opacity": 0.8, "text-background-padding": 2,
      "text-background-shape": "roundrectangle", "transition-property": "border-width, border-color, opacity",
      "transition-duration": "250ms",
    } },
    { selector: 'node[kind = "business"]', style: { "font-size": 13, "border-width": 3 } },
    { selector: 'node[type = "order"]', style: { shape: "round-diamond", "font-weight": 500, "font-size": 10 } },
    { selector: 'node[type = "reminder"]', style: { shape: "round-rectangle", "font-weight": 500, "font-size": 10 } },
    { selector: "edge", style: {
      "curve-style": "bezier", width: 1.5, "line-color": line, "line-opacity": 0.55, "target-arrow-color": line,
      "target-arrow-shape": "triangle", "arrow-scale": 0.8, label: "data(label)", "font-size": 9, color: ink3,
      "font-family": font, "text-rotation": "autorotate", "text-background-color": bg, "text-background-opacity": 0.9, "min-zoomed-font-size": 6,
      "text-background-padding": 1.5,
    } },
    { selector: 'edge[type = "op"]', style: { "line-style": "dashed", "target-arrow-shape": "none", width: 1, "line-opacity": 0.4 } },
    { selector: ".dim", style: { opacity: 0.13, "text-opacity": 0.2 } },
    { selector: "node.hit", style: { "border-width": 4, "border-color": accent, "z-index": 20 } },
    { selector: "edge.hit", style: { "line-color": accent, "target-arrow-color": accent, width: 2.8, "line-opacity": 1, color: ink, "z-index": 20 } },
    { selector: "node.fresh", style: { "border-width": 6, "border-color": gold } },
    { selector: "edge.fresh", style: { "line-color": gold, "target-arrow-color": gold, width: 3, "line-opacity": 1 } },
    { selector: "node:selected", style: { "border-width": 5, "border-color": accent } },
    { selector: ".gone", style: { display: "none" } },
  ];
}

function runLayout(first) {
  cy.resize();
  // On the first layout, give the simulation the canvas's own proportions so a wide canvas
  // gets a wide graph instead of a tall one squeezed into the middle.
  // Readable at natural size for a small graph; the area grows as the graph does.
  const grow = Math.max(1, Math.sqrt(cy.nodes().length / 16));
  const box = first ? { boundingBox: { x1: 0, y1: 0, w: Math.max(cy.width(), 400) * grow, h: Math.max(cy.height(), 300) * grow } } : {};
  const layout = cy.layout({
    ...box,
    name: "cose", animate: first ? false : "end", animationDuration: 450, randomize: first, fit: first, padding: 46,
    nodeRepulsion: () => 14000, idealEdgeLength: (e) => (e.data("type") === "op" ? 70 : 115),
    edgeElasticity: () => 90, gravity: 0.35, numIter: 1500, nodeOverlap: 24, componentSpacing: 90,
    nodeDimensionsIncludeLabels: true,
  });
  if (first) layout.one("layoutstop", fitAll);
  layout.run();
}

function fitAll() {
  cy.resize();
  const shown = cy.elements().not(".gone");
  if (shown.nonempty()) cy.fit(shown, 46);
}

function sync(data) {
  const next = build(data);
  const first = !firstLayoutDone;
  cy.startBatch();
  cy.elements().forEach((e) => { if (!next.has(e.id())) e.remove(); });
  const added = [];
  for (const group of ["nodes", "edges"]) {
    for (const [id, def] of next) {
      if (def.group !== group) continue;
      const current = cy.getElementById(id);
      if (current.nonempty()) { current.data(def.data); continue; }
      if (group === "nodes" && !first) {
        // Start a new node beside something it will connect to, so it grows out of the graph.
        const anchorId = [...next.values()].find((x) => x.group === "edges" && (x.data.source === id || x.data.target === id));
        const anchor = anchorId ? cy.getElementById(anchorId.data.source === id ? anchorId.data.target : anchorId.data.source) : cy.collection();
        const base = anchor.nonempty() ? anchor.position() : { x: 0, y: 0 };
        def.position = { x: base.x + (Math.random() - 0.5) * 120, y: base.y + (Math.random() - 0.5) * 120 };
      }
      added.push(cy.add(def));
    }
  }
  cy.endBatch();
  if (first) {
    if (cy.nodes().length) { runLayout(true); firstLayoutDone = true; }
  } else if (added.length) {
    runLayout(false);
    for (const a of added) { a.addClass("fresh"); setTimeout(() => a.removeClass("fresh"), 7000); }
  }
  syncReplayRange();
  applyReplay();
  $("#canvas-empty").classList.toggle("hidden", data.nodes.length > 1 || data.orders.length > 0);
  paintLegend(data);
}

function paintLegend(data) {
  const counts = {};
  for (const n of data.nodes) counts[n.kind] = (counts[n.kind] || 0) + 1;
  if (layersOn.orders && data.orders.length) counts.order = data.orders.length;
  if (layersOn.reminders && data.commitments.length) counts.reminder = data.commitments.length;
  $("#legend").replaceChildren(...Object.entries(counts).map(([kind, n]) => el("span", {},
    el("i", { class: "swatch" + (kind === "order" ? " sq" : ""), style: `background:${colorOf(kind)}` }),
    countLabel(kind, n))));
}

// ---------- replay ----------
// The slider steps through the memory one addition at a time, in the order things were
// learned, rather than by the clock: an hour of silence should not be an hour of slider.

function stamps() {
  return cy.elements().map((e) => e.data("created")).filter(Boolean).sort((a, b) => a - b);
}

function syncReplayRange() {
  const slider = $("#replay");
  const n = stamps().length;
  slider.max = n;
  if (replayAt === null) slider.value = n;
}

function setReplayStep(step) {
  const all = stamps();
  replayAt = step >= all.length ? null : (step <= 0 ? all[0] - 1 : all[step - 1]);
  $("#replay").value = Math.min(step, all.length);
  applyReplay();
}

function applyReplay() {
  const live = replayAt === null;
  const all = stamps();
  cy.startBatch();
  cy.elements().forEach((e) => { e.toggleClass("gone", !live && (e.data("created") || 0) > replayAt); });
  cy.endBatch();
  const shown = cy.elements().not(".gone");
  $("#replay-count").textContent = `${shown.nodes('[type = "entity"]').length} nodes · ${shown.edges('[type = "rel"]').length} links`;
  if (live) {
    $("#replay-label").textContent = "Now";
  } else {
    const step = all.filter((t) => t <= replayAt).length;
    const latest = cy.elements().filter((e) => e.data("created") === replayAt).nodes().map((n) => n.data("name")).slice(0, 2).join(", ");
    $("#replay-label").textContent = `Step ${step} of ${all.length} · ` +
      new Date(replayAt).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit", second: "2-digit" }) +
      (latest ? ` · learned ${latest}` : "");
  }
  $("#replay-live").classList.toggle("hidden", live);
  $("#live").classList.toggle("paused", !live);
  $("#live-text").textContent = live ? "Live" : "Replaying";
}

let player = null;
function togglePlay() {
  const button = $("#replay-play");
  if (player) { clearInterval(player); player = null; button.textContent = "▶ Play"; return; }
  let step = 0;
  setReplayStep(0);
  button.textContent = "❚❚ Pause";
  player = setInterval(() => {
    step += 1;
    setReplayStep(step);
    if (step >= stamps().length) { clearInterval(player); player = null; button.textContent = "▶ Play"; }
  }, 320);
}

// ---------- highlighting ----------

function clearHighlight() { cy.elements().removeClass("dim hit"); }

function highlight(collection) {
  clearHighlight();
  if (collection.empty()) return;
  cy.elements().not(collection).addClass("dim");
  collection.addClass("hit");
}

function focusOn(collection) {
  // Bring the nodes and what they connect to into view, without zooming in so far that
  // one node fills the screen.
  if (collection.empty()) return;
  const around = collection.union(collection.neighborhood()).not(".gone");
  const box = around.boundingBox();
  const zoom = Math.min(1.2, cy.width() / (box.w + 140), cy.height() / (box.h + 110));
  cy.animate({ zoom: Math.max(zoom, cy.minZoom()), center: { eles: around }, duration: 380 });
}

// ---------- inspector ----------

const pane = { inspect: $("#pane-inspect"), turns: $("#pane-turns"), layers: $("#pane-layers") };

function showTab(name) {
  $$(".tab").forEach((t) => t.classList.toggle("on", t.dataset.tab === name));
  for (const [key, node] of Object.entries(pane)) node.classList.toggle("hidden", key !== name);
}

function section(title, ...children) { return [el("h3", { text: title }), ...children.flat()]; }

function inspectHome() {
  if (!snapshot) return;
  const L = snapshot.layers;
  fill(pane.inspect, 
    el("span", { class: "kind", text: "memory graph" }),
    el("h2", { text: snapshot.business.name || "This business" }),
    el("p", { class: "muted", style: "margin-top:6px", text:
      "Every circle is something the assistant has learned about this business. Lines are how those things connect. Nothing here was typed into a form: it was all picked up from conversation." }),
    ...section("Right now",
      el("div", { class: "stats" },
        el("span", {}, el("b", { text: L.nodes }), "nodes"), el("span", {}, el("b", { text: L.edges }), "links"),
        el("span", {}, el("b", { text: L.facts }), "facts"), el("span", {}, el("b", { text: L.orders_open }), "open orders"),
        el("span", {}, el("b", { text: L.reminders_open }), "reminders"), el("span", {}, el("b", { text: L.turns }), "turns"))),
    ...section("How to read it",
      el("div", { class: "item", text: "Click a node to see everything known about it and where it was learned." }),
      el("div", { class: "item", text: "Open Turns and pick a message to see exactly which memory it pulled in, which tools ran, and which nodes it touched." }),
      el("div", { class: "item", text: "Drag the slider at the bottom to replay the graph growing from its first node." }),
      el("div", { class: "item", text: "Memory layers shows the other kinds of memory that are not on the canvas." })),
  );
}

async function inspectNode(id) {
  selection = { type: "node", id };
  showTab("inspect");
  fill(pane.inspect, el("p", { class: "muted", text: "Loading…" }));
  let d;
  try { d = await api(`/api/node/${id}?seller_id=${seller.id}`); } catch (e) { fill(pane.inspect, el("p", { text: e.message })); return; }
  if (selection?.id !== id) return;
  const n = d.node, card = d.card || {};
  const facts = d.facts.map((f) => el("div", { class: "item" },
    el("span", { class: f.valid_to ? "old" : "" }, el("b", { text: f.predicate.replaceAll("_", " ") }), " = ", typeof f.object_value === "string" ? f.object_value : JSON.stringify(f.object_value)),
    el("div", { class: "meta" }, f.valid_to ? "replaced " + dayAndClock(f.valid_to) : "current", " · learned " + dayAndClock(f.valid_from),
      f.turn_id ? [" · ", el("button", { class: "linkish", text: "from this turn", onclick: () => inspectTurn(f.turn_id) })] : null)));
  const links = d.edges.map((e) => {
    const outgoing = e.from_entity_id === n.id;
    const otherId = outgoing ? e.to_entity_id : e.from_entity_id;
    const attrs = Object.entries(e.attributes || {}).map(([k, v]) => `${k.replaceAll("_", " ")}: ${v}`).join(", ");
    return el("div", { class: "item" },
      outgoing ? [el("span", { class: "muted", text: e.relation.replaceAll("_", " ") + " → " }), el("button", { class: "linkish", text: e.to_name, onclick: () => selectNode(otherId) })]
        : [el("button", { class: "linkish", text: e.from_name, onclick: () => selectNode(otherId) }), el("span", { class: "muted", text: " → " + e.relation.replaceAll("_", " ") })],
      el("div", { class: "meta" }, attrs ? attrs + " · " : "", "since " + dayAndClock(e.created_at),
        e.turn_id ? [" · ", el("button", { class: "linkish", text: "from this turn", onclick: () => inspectTurn(e.turn_id) })] : null));
  });
  const orders = d.orders.map((o) => el("div", { class: "item" },
    el("b", { text: `#${o.order_no}` }), ` ${o.lines || ""}`,
    el("span", { class: "badge", text: o.status }),
    el("div", { class: "meta", text: `${inr(o.total_inr)} · ${Number(o.balance_inr) > 0 ? inr(o.balance_inr) + " still due" : "paid"} · placed ${dayAndClock(o.placed_at)}` })));
  const money = d.ledger.map((x) => el("div", { class: "item" },
    el("b", { text: (x.direction === "in" ? "+ " : "− ") + inr(x.amount_inr) }), ` ${x.category || ""}`,
    x.method ? el("span", { class: "badge", text: x.method }) : null,
    el("div", { class: "meta", text: dayAndClock(x.occurred_at) + (x.order_no ? ` · order #${x.order_no}` : "") + (x.note ? ` · ${x.note}` : "") })));
  const reminders = (card.reminders || []).map((r) => el("div", { class: "item" }, el("b", { text: r.title }),
    el("span", { class: "badge", text: r.kind }), el("div", { class: "meta", text: r.when ? dayAndClock(r.when) : "no time set" })));
  const mentions = d.mentions.map((m) => el("div", { class: "item" },
    el("button", { class: "linkish", text: m.text || "(a tap)", onclick: () => inspectTurn(m.turn_id) }),
    el("div", { class: "meta", text: dayAndClock(m.occurred_at) })));
  const pending = Number(card.pending_inr || 0);
  fill(pane.inspect, 
    el("span", { class: "kind" }, el("i", { class: "swatch", style: `background:${colorOf(n.kind)}` }), n.kind),
    el("h2", { text: n.name }),
    (n.aliases || []).length ? el("p", { class: "muted", text: "also called " + n.aliases.join(", ") }) : null,
    el("dl", { class: "kv", style: "margin-top:10px" },
      n.phone ? [el("dt", { text: "phone" }), el("dd", { text: n.phone })] : null,
      card.price_inr !== undefined && card.price_inr !== null ? [el("dt", { text: "price" }), el("dd", { text: `${inr(card.price_inr)} per ${card.unit}` })] : null,
      n.kind === "person" ? [el("dt", { text: "owes" }), el("dd", { text: pending > 0 ? inr(pending) : "nothing" })] : null,
      (card.stock || []).map((s) => [el("dt", { text: "in stock" }), el("dd", { text: `${s.qty} ${s.unit}` })]),
      Object.entries(n.attributes || {}).map(([k, v]) => [el("dt", { text: k.replaceAll("_", " ") }), el("dd", { text: String(v) })]),
      [el("dt", { text: "first seen" }), el("dd", { text: dayAndClock(n.created_at) })],
      [el("dt", { text: "semantic index" }), el("dd", { text: n.embedded ? "embedded, searchable by meaning" : "not embedded yet" })]),
    ...(facts.length ? section("Facts", facts) : []),
    ...(links.length ? section("Links", links) : []),
    ...(orders.length ? section("Orders", orders) : []),
    ...(money.length ? section("Money", money) : []),
    ...(reminders.length ? section("Reminders", reminders) : []),
    ...(d.episodes.length ? section("Appears in these days", d.episodes.map((ep) => el("div", { class: "item" }, ep.summary, el("div", { class: "meta", text: new Date(ep.period_start).toDateString() })))) : []),
    ...(mentions.length ? section("Came up in", mentions) : []),
  );
}

function inspectOrder(id) {
  const o = snapshot.orders.find((x) => "o:" + x.id === id);
  if (!o) return;
  selection = { type: "order", id };
  showTab("inspect");
  const customer = snapshot.nodes.find((n) => n.id === o.customer_entity_id);
  fill(pane.inspect, 
    el("span", { class: "kind" }, el("i", { class: "swatch sq", style: `background:${colorOf("order")}` }), "order · operational state"),
    el("h2", { text: `Order #${o.order_no}` }),
    el("dl", { class: "kv", style: "margin-top:10px" },
      el("dt", { text: "customer" }), el("dd", {}, customer ? el("button", { class: "linkish", text: customer.name, onclick: () => selectNode(customer.id) }) : "unknown"),
      el("dt", { text: "what" }), el("dd", { text: o.lines || "" }),
      el("dt", { text: "status" }), el("dd", { text: o.status }),
      el("dt", { text: "total" }), el("dd", { text: inr(o.total_inr) }),
      el("dt", { text: "still due" }), el("dd", { text: Number(o.balance_inr) > 0 ? inr(o.balance_inr) : "nothing, fully paid" }),
      el("dt", { text: "placed" }), el("dd", { text: dayAndClock(o.placed_at) }),
      o.due_at ? [el("dt", { text: "needed by" }), el("dd", { text: dayAndClock(o.due_at) })] : null),
    el("p", { class: "muted", style: "margin-top:12px", text: "The total is computed by the database from the lines and saved prices. What is still due is the total minus money received in the ledger. Neither number is ever written by the model." }));
}

function inspectReminder(id) {
  const c = snapshot.commitments.find((x) => "c:" + x.id === id);
  if (!c) return;
  selection = { type: "reminder", id };
  showTab("inspect");
  const about = snapshot.nodes.find((n) => n.id === c.about_entity_id);
  fill(pane.inspect, 
    el("span", { class: "kind" }, el("i", { class: "swatch", style: `background:${colorOf("reminder")}` }), `${c.kind} · commitment`),
    el("h2", { text: c.title }),
    el("dl", { class: "kv", style: "margin-top:10px" },
      el("dt", { text: "status" }), el("dd", { text: c.status }),
      el("dt", { text: "reminds at" }), el("dd", { text: c.remind_at ? dayAndClock(c.remind_at) : "no reminder time" }),
      about ? [el("dt", { text: "about" }), el("dd", {}, el("button", { class: "linkish", text: about.name, onclick: () => selectNode(about.id) }))] : null,
      el("dt", { text: "created" }), el("dd", { text: dayAndClock(c.created_at) })),
    el("p", { class: "muted", style: "margin-top:12px", text: "The time was resolved in code from the owner's own words, in the business's timezone. When it fires, any amount owed is looked up fresh at that moment." }));
}

async function inspectTurn(turnId) {
  selection = { type: "turn", id: turnId };
  showTab("inspect");
  $$(".turn").forEach((t) => t.classList.toggle("on", t.dataset.id === turnId));
  fill(pane.inspect, el("p", { class: "muted", text: "Loading…" }));
  let t;
  try { t = await api(`/api/turn/${turnId}?seller_id=${seller.id}`); } catch (e) { fill(pane.inspect, el("p", { text: e.message })); return; }
  if (selection?.id !== turnId) return;

  const touched = cy.collection();
  for (const id of t.entities || []) touched.merge(cy.getElementById(id));
  for (const id of t.edges || []) touched.merge(cy.getElementById(id));
  touched.merge(cy.elements().filter((e) => e.data("turn") === turnId));
  // Orders and reminders are not graph nodes in the database, so they carry no turn id.
  // Anything that came into being while this turn was running was made by it.
  const from = Date.parse(t.at) - 300, to = (t.reply?.at ? Date.parse(t.reply.at) : Date.parse(t.at) + 30_000) + 300;
  const made = cy.elements().filter((e) => e.data("created") >= from && e.data("created") <= to);
  touched.merge(made);
  highlight(touched.union(touched.nodes().edgesWith(touched.nodes())));
  made.addClass("fresh");
  setTimeout(() => made.removeClass("fresh"), 6000);
  focusOn(touched.nodes());

  const ctx = t.context || {};
  const stage = (cls, label, ...body) => el("div", { class: "stage " + cls }, el("div", { class: "label", text: label }), el("div", { class: "body" }, body.flat()));
  const stages = [stage("s-owner", "1 · The owner said", el("b", { text: t.text || "" }),
    el("div", { class: "muted", text: `${dayAndClock(t.at)} · ${t.channel}` }))];
  if (t.heard) {
    stages.push(stage("", "2 · Speech to text", `${t.heard.model} turned ${t.heard.seconds ? t.heard.seconds.toFixed(1) + " s of " : ""}audio into text in ${t.heard.ms} ms`,
      el("div", { class: "muted", text: `language ${t.heard.language || "not reported"}` })));
  }
  const mentions = (ctx.mentions || []).map((m) => el("div", {}, el("button", { class: "linkish", text: m.name, onclick: () => selectNode(m.id) }),
    el("span", { class: "muted", text: ` · ${m.kind} · matched “${m.matched}” · ${m.score}` })));
  const semantic = (ctx.semantic || []).slice(0, 5).map((s) => el("div", { class: "muted", text: `${s.source}: ${short(s.content, 70)} · ${s.score}` }));
  stages.push(stage("", "Memory pulled in",
    mentions.length ? [el("div", { class: "muted", text: "Named in the message, in any script:" }), mentions] : el("div", { class: "muted", text: "Nobody and nothing was named." }),
    semantic.length ? [el("div", { class: "muted", style: "margin-top:6px", text: "Close in meaning (embeddings):" }), semantic] : null,
    ctx.stats ? el("div", { class: "muted", style: "margin-top:6px", text:
      `Context sent: ${ctx.stats.products} products, ${ctx.stats.known_nodes} known nodes, ${ctx.stats.thread_turns} recent lines, ${ctx.stats.open_questions} open questions, ${ctx.stats.chars} characters` }) : null,
    ctx.text ? el("details", { class: "ctx", style: "margin-top:6px" }, el("summary", { text: "Show the exact context the model saw" }), el("pre", { text: ctx.text })) : null));
  if (!t.steps.length) stages.push(stage("s-tool", "Tools", el("div", { class: "muted", text: "No tool was called. The answer came from the context and the assistant's own knowledge." })));
  t.steps.forEach((s, i) => {
    const p = s.proposal;
    stages.push(stage("s-tool", `Tool ${i + 1} of ${t.steps.length}`,
      el("div", {}, el("b", { class: "mono", text: s.tool }), el("span", { class: `badge ${s.status}`, text: s.status }),
        s.ms !== null && s.ms !== undefined ? el("span", { class: "badge", text: `${s.ms} ms` }) : null),
      el("pre", { text: JSON.stringify(s.args, null, 1) }),
      p ? el("div", { style: "margin-top:4px" }, "Code decided: ",
        el("span", { class: `badge ${p.decision}`, text: p.decision === "auto" ? "save now" : "ask the owner first" }),
        el("span", { class: `badge ${p.risk === "money" ? "money" : ""}`, text: `risk ${p.risk}` }),
        el("span", { class: "badge", text: `model confidence ${p.confidence}` }),
        p.outcome ? el("span", { class: `badge ${p.outcome}`, text: p.outcome }) : null) : null,
      s.result?.summary ? el("div", { style: "margin-top:4px", text: s.result.summary }) : null,
      s.result?.question ? el("div", { style: "margin-top:4px", text: "Asked: " + s.result.question }) : null,
      s.result?.why?.length ? el("div", { class: "muted", text: "Because " + s.result.why.join("; ") }) : null,
      s.result?.notes?.length ? el("div", { class: "muted", text: "Assumed: " + s.result.notes.join(" ") }) : null,
      s.result?.problems?.length ? el("div", { class: "muted", text: s.result.problems.join(" ") }) : null,
      s.touched?.length ? el("div", { style: "margin-top:4px" }, el("span", { class: "muted", text: "Nodes touched: " }),
        s.touched.map((x, k) => [k ? ", " : "", el("button", { class: "linkish", text: x.name, onclick: () => selectNode(x.id) })])) : null));
  });
  if (t.reply) {
    stages.push(stage("s-reply", "The assistant replied", el("b", { text: t.reply.text || "" }),
      guardText(t.reply.guard) ? el("div", { class: "muted", text: guardText(t.reply.guard) }) : null,
      el("div", { class: "muted", text: t.reply.model
        ? `${t.reply.model} · ${t.reply.llm_calls ?? "?"} model calls · ${t.reply.tokens_in} in / ${t.reply.tokens_out} out tokens${t.reply.tokens_cached ? ` (${t.reply.tokens_cached} cached, ${Math.round(t.reply.tokens_cached / t.reply.tokens_in * 100)}%)` : ""} · ${inr(t.reply.cost_inr || 0)} · ${((t.reply.ms || 0) / 1000).toFixed(1)} s`
        : "No model was used for this turn." }),
      t.reply.timing ? el("div", { class: "muted", text:
        `Time went to: memory ${t.reply.timing.context_ms} ms · model ${t.reply.timing.model_ms} ms · tools ${t.reply.timing.tools_ms} ms` }) : null));
  }
  fill(pane.inspect, 
    el("span", { class: "kind", text: "one turn, start to finish" }),
    el("div", { class: "trace", style: "margin-top:10px" }, stages),
    el("button", { class: "btn small", style: "margin-top:4px", text: "Clear highlight", onclick: () => { clearHighlight(); selection = null; inspectHome(); $$(".turn").forEach((x) => x.classList.remove("on")); } }));
}

function selectNode(id) {
  const node = cy.getElementById(id);
  if (node.empty()) { toast("That node is not on the canvas right now."); return; }
  cy.elements().unselect();
  node.select();
  highlight(node.closedNeighborhood());
  focusOn(node.closedNeighborhood());
  const type = node.data("type");
  if (type === "order") inspectOrder(id);
  else if (type === "reminder") inspectReminder(id);
  else inspectNode(id);
}

// ---------- turns and layers ----------

function paintTurns() {
  $("#turn-count").textContent = turns.length;
  if (!turns.length) { fill(pane.turns, el("p", { class: "muted", text: "No messages yet. Each one will appear here with a full trace." })); return; }
  fill(pane.turns, ...turns.map((t) => {
    const button = el("button", { class: "turn" + (selection?.type === "turn" && selection.id === t.id ? " on" : ""), dataset: { id: t.id }, onclick: () => inspectTurn(t.id) },
      el("div", { class: "said", text: t.text || "" }),
      t.reply ? el("div", { class: "reply", text: t.reply }) : null,
      el("div", { class: "meta" }, dayAndClock(t.occurred_at),
        el("span", { class: "badge", text: `${t.tool_calls} tool${t.tool_calls === 1 ? "" : "s"}` }),
        el("span", { class: "badge", text: `${(t.entities || []).length} node${(t.entities || []).length === 1 ? "" : "s"}` })));
    return button;
  }));
}

function paintLayers() {
  if (!snapshot) return;
  const L = snapshot.layers, U = snapshot.usage;
  const layer = (title, where, text, ...stats) => el("div", { class: "layer" },
    el("h4", {}, title, el("span", { class: "mono muted", text: where })), el("p", { text }),
    el("div", { class: "stats" }, stats.map(([n, label]) => el("span", {}, el("b", { text: n }), label))));
  const episodes = snapshot.episodes.map((ep) => el("div", { class: "item" }, ep.summary,
    el("div", { class: "meta", text: new Date(ep.period_start).toDateString() + ` · ${(ep.entity_ids || []).length} nodes` })));
  fill(pane.layers, 
    el("p", { class: "muted", style: "margin-bottom:12px", text: "The canvas shows the graph. These are all the kinds of memory behind the assistant, and what is in each one right now." }),
    layer("Business graph", "entities · edges · facts", "People, products, materials and places, how they connect, and what is known about each. Grows on every turn.",
      [L.nodes, "nodes"], [L.edges, "links"], [L.facts, "facts"], [L.facts_superseded, "older values kept"]),
    layer("Semantic index", "pgvector", "Embeddings of nodes, facts and days, so things can be found by meaning and across scripts.",
      [`${L.nodes_embedded}/${L.nodes}`, "nodes embedded"], [`${L.facts_embedded}/${L.facts}`, "facts embedded"]),
    layer("Catalogue and prices", "items · item_prices · recipes", "What is sold and for how much. Price changes are versioned, so old orders keep their price.", [L.products, "products"]),
    layer("Owner's words", "vocabulary", "The owner's own phrases and what they mean. Saved only once the owner has said or confirmed it.", [L.vocabulary, "phrases"]),
    layer("Operational state", "orders · ledger · commitments · calendar", "The live working set. Totals and balances are computed by the database, never written by the model.",
      [L.orders_open, "open orders"], [L.orders, "orders in all"], [L.ledger_rows, "money rows"], [L.reminders_open, "reminders"], [L.calendar_marks, "calendar marks"]),
    layer("Conversation buffer", "thread_turns", "The last lines of the conversation, kept for 72 hours so that “make it three instead” makes sense.", [L.thread_turns, "lines held"]),
    el("div", { class: "layer" },
      el("h4", {}, "Episodes", el("span", { class: "mono muted", text: "episodes" })),
      el("p", { text: "One summary per day, with the nodes involved. This is what lets it recall last month. Built each night, or now:" }),
      el("div", { class: "stats" }, el("span", {}, el("b", { text: L.episodes }), "days summarised"),
        el("button", { class: "btn small", text: "Summarise today", onclick: summariseToday })),
      episodes.length ? el("div", { style: "margin-top:8px" }, episodes) : null),
    layer("Event log", "events (append-only)", "Every message, context bundle, tool call, result and reply. It cannot be edited. Everything else can be rebuilt from it.",
      [L.events, "events"], [L.turns, "turns"]),
    layer("Decisions and learning", "proposals · eval_cases", "Each write is a proposal that code either saved or put to the owner. Answered questions become test cases.",
      [L.writes_auto, "saved directly"], [L.writes_asked, "asked first"], [L.questions_open, "waiting"], [L.eval_cases, "labelled examples"], [L.capability_requests, "things it could not do"]),
    U ? layer("Cost this month", "usage_monthly", "Model tokens, embeddings and speech, against the monthly budget. Rates are estimates set in the environment.",
      [inr(Number(U.cost_inr).toFixed(2)), `of ${inr(U.budget_inr)}`], [U.turns, "turns"], [Number(U.tokens_in).toLocaleString("en-IN"), "tokens in"], [Number(U.tokens_out).toLocaleString("en-IN"), "tokens out"], [`${Number(U.stt_seconds).toFixed(0)} s`, "of speech"]) : null,
  );
}

async function summariseToday(event) {
  event.target.disabled = true; event.target.textContent = "Summarising…";
  try {
    const r = await api("/api/episode", { json: { seller_id: seller.id } });
    toast(r.built ? "Today is summarised and added to memory." : "Nothing happened today to summarise.");
    await refresh();
  } catch (e) { toast(e.message); }
}

// ---------- data ----------

async function refresh() {
  if (!seller.id || document.hidden) return;
  try {
    const [graph, turnList] = await Promise.all([
      api(`/api/graph?seller_id=${seller.id}`), api(`/api/turns?seller_id=${seller.id}&limit=60`)]);
    snapshot = graph;
    sync(graph);
    if (graph.usage) paintBudget($("#meter"), { used_inr: graph.usage.cost_inr, limit_inr: graph.usage.budget_inr });
    const changed = turnList.turns.length !== turns.length || turnList.turns[0]?.id !== turns[0]?.id || turnList.turns[0]?.reply !== turns[0]?.reply;
    turns = turnList.turns;
    if (changed) paintTurns();
    paintLayers();
    if (!selection) inspectHome();
    if (pendingTurn) { const id = pendingTurn; pendingTurn = null; setTimeout(() => inspectTurn(id), 350); }
  } catch (e) { $("#live-text").textContent = "Offline"; $("#live").classList.add("paused"); }
}

function openBusiness(id) {
  $("#nav-chat").href = "/";
  snapshot = null; turns = []; selection = null; firstLayoutDone = false; replayAt = null;
  if (cy) cy.elements().remove();
  fill(pane.inspect); fill(pane.turns); fill(pane.layers);
  clearInterval(timer);
  refresh();
  timer = setInterval(refresh, 4000);
}

// ---------- start ----------

cy = cytoscape({ container: $("#cy"), style: style(), minZoom: 0.25, maxZoom: 2.6, wheelSensitivity: 0.25, boxSelectionEnabled: false });
cy.on("tap", "node", (event) => selectNode(event.target.id()));
cy.on("tap", (event) => {
  if (event.target === cy) { clearHighlight(); cy.elements().unselect(); selection = null; inspectHome(); $$(".turn").forEach((x) => x.classList.remove("on")); }
});
cy.on("mouseover", "node", () => { $("#cy").style.cursor = "pointer"; });
cy.on("mouseout", "node", () => { $("#cy").style.cursor = "default"; });

$$(".tab").forEach((tab) => tab.addEventListener("click", () => showTab(tab.dataset.tab)));
$$(".toggle").forEach((button) => button.addEventListener("click", () => {
  const layer = button.dataset.layer;
  if (layer === "entities") return;
  layersOn[layer] = !layersOn[layer];
  button.classList.toggle("on", layersOn[layer]);
  if (snapshot) sync(snapshot);
}));
$("#fit").addEventListener("click", () => cy.animate({ fit: { eles: cy.elements().not(".gone"), padding: 46 }, duration: 350 }));
// The canvas changes size with the window and the side panel; keep the graph in view unless
// the person is looking at something specific.
new ResizeObserver(() => { if (cy && !selection) fitAll(); else if (cy) cy.resize(); }).observe($("#cy"));
$("#search").addEventListener("input", (event) => {
  const q = event.target.value.trim().toLowerCase();
  if (!q) { clearHighlight(); return; }
  const hits = cy.nodes().filter((n) => (n.data("name") || "").toLowerCase().includes(q));
  highlight(hits.union(hits.connectedEdges()));
  focusOn(hits);
});
$("#replay").addEventListener("input", (event) => setReplayStep(Number(event.target.value)));
$("#replay-live").addEventListener("click", () => setReplayStep(Infinity));
$("#replay-play").addEventListener("click", togglePlay);
document.addEventListener("themechange", () => {
  cy.style(style());
  cy.nodes().forEach((n) => n.data("color", colorOf(n.data("kind"))));
  if (snapshot) paintLegend(snapshot);
});
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });

initTheme($("#theme"));
initStatus($("#status")).catch(() => {});
initSellers($("#seller"), openBusiness).catch((e) => toast("Could not reach the server: " + e.message));
