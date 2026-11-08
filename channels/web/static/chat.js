import { $, OWNER, api, clock, dayAndClock, el, guardText, initSellers, initStatus, inr, paintBudget, seller, toast } from "/static/common.js";
import { language as screenLanguage, paint, startLanguage, t } from "/static/i18n.js";

const thread = $("#thread");
const scroller = $("#messages");
const input = $("#input");
const sendButton = $("#send");
const micButton = $("#mic");
const note = $("#note");
const restNote = () => { note.textContent = t("talk.note"); };

// Something in the records may have changed: the back-office screens draw themselves again.
const changed = () => window.dispatchEvent(new CustomEvent("records-changed"));

const SUGGESTIONS = {
  te: [
    "nenu em chestano, em ammutano cheptanu, gurthu pettuko",
    "repu Sai ki naaku dabbulu ivvalsinavi adi okasari gurthu chey",
    "nenu repu orders teskonu",
    "evaru naaku enta ivvali?",
    "customers ni ela penchukovali, emaina ideas cheppu",
    "order ready ayindi ani customer ki oka message rayi",
  ],
  hi: [
    "main kya banata aur bechta hoon bataata hoon, yaad rakhna",
    "kal Sai se paise lene hain, yaad dila dena",
    "kal main order nahi lunga",
    "kaun kitna dena hai?",
    "grahak kaise badhaun, kuch ideas do",
    "order taiyaar hai, grahak ke liye ek message likho",
  ],
  en: [
    "Let me tell you what I make and sell, remember it",
    "Remind me tomorrow that Sai owes me money",
    "I am not taking orders tomorrow",
    "Who owes me how much?",
    "How do I get more customers? Give me some ideas",
    "Write a message telling a customer their order is ready",
  ],
};

let busy = false;
let lastNotification = new Date(Date.now() - 60_000).toISOString();
let seenNotifications = new Set();
let language = "te";
let poller = null;

// ---------- rendering ----------

function scrollDown() { requestAnimationFrame(() => { scroller.scrollTop = scroller.scrollHeight; }); }

function emptyState() {
  const chips = (SUGGESTIONS[language] || SUGGESTIONS.en).map((text) =>
    el("button", { type: "button", text, onclick: () => { input.value = text; input.dispatchEvent(new Event("input")); input.focus(); } }));
  return el("div", { class: "empty", id: "empty" },
    el("span", { class: "bar" }),
    el("h2", { text: t("talk.title") }),
    el("p", { text: t("talk.text") }),
    el("div", { class: "suggest" }, chips));
}

function ownerBubble(text, { heard = null, tap = false } = {}) {
  $("#empty")?.remove();
  const node = el("div", { class: "msg owner" + (tap ? " tap" : "") }, el("div", { class: "bubble", text }));
  if (heard) {
    node.append(el("div", { class: "heard console-only" },
      `${t("note.heard")}: ${heard.model}, ${heard.ms} ms` + (heard.language ? ` · ${heard.language}` : "")));
  }
  thread.append(node);
  scrollDown();
  return node;
}

function typing() {
  const node = el("div", { class: "msg assistant", id: "typing" },
    el("div", { class: "bubble typing", "aria-label": "Working" }, el("i"), el("i"), el("i")));
  thread.append(node);
  scrollDown();
  return node;
}

// What a tool did, as a small tag under the reply. Whoever runs the service sees the tool's name.
// The owner sees plain words, and only for something that was saved or needs their yes.
function chip(step) {
  if (!OWNER) {
    const mark = { done: "✓", ok: "✓", needs_confirmation: "?", ambiguous: "?", error: "✕" }[step.status] || "·";
    return el("span", { class: `chip ${step.status || ""}`, title: step.summary || step.status || "" }, `${step.tool} ${mark}`);
  }
  const asking = step.status === "needs_confirmation";
  const key = "chip." + (asking ? "ask" : ["remember_entity", "remember_fact", "link_entities"].includes(step.tool) ? "noted" : step.tool);
  if (t(key) === key || !(asking || ["done", "ok"].includes(step.status))) return null;
  return el("span", { class: `chip ${step.status || ""}` }, t(key));
}

export function confirmCard(c, { onAnswered = null } = {}) {
  const card = el("div", { class: "card-q" },
    el("div", { class: "q", text: c.question }),
    c.why?.length ? el("div", { class: "why", text: "Checking because " + c.why.join("; ") + "." }) : null);
  const actions = el("div", { class: "actions" });
  const answer = async (choice, label) => {
    actions.querySelectorAll("button").forEach((b) => { b.disabled = true; });
    try {
      const result = await api("/api/confirm", { json: { seller_id: seller.id, proposal_id: c.proposal_id, answer: choice, label } });
      card.classList.add("answered");
      ownerBubble(label, { tap: true });
      assistantMessage(result);
      changed();
      onAnswered?.(result);
    } catch (e) {
      toast(e.message);
      actions.querySelectorAll("button").forEach((b) => { b.disabled = false; });
    }
  };
  for (const option of c.options || []) {
    if (option.id === "edit") {
      actions.append(el("button", { class: "btn small", type: "button", text: option.label, onclick: () => {
        if (onAnswered) { onAnswered(null); return; }      // from a back-office screen: go and say it
        input.focus();
        note.textContent = "Say or type what should change, and it will correct the saved question.";
      } }));
    } else {
      actions.append(el("button", { class: "btn small" + (option.id === "yes" ? " primary" : ""), type: "button",
        text: option.label, onclick: () => answer(option.id, option.label) }));
    }
  }
  card.append(actions);
  return card;
}

// How much of what went in the provider read from its cache, e.g. " (10,412 cached, 36%)".
function cachedShare(reply) {
  const cached = Number(reply.tokens_cached || 0), all = Number(reply.tokens_in || 0);
  return cached && all ? ` (${cached.toLocaleString("en-IN")} cached, ${Math.round(cached / all * 100)}%)` : "";
}

async function showInside(turnId, holder, button) {
  if (holder.childElementCount) { holder.replaceChildren(); button.textContent = "What happened inside"; return; }
  button.textContent = "Loading…";
  try {
    const t = await api(`/api/turn/${turnId}?seller_id=${seller.id}`);
    const box = el("div", { class: "inside" });
    if (t.heard) {
      box.append(el("h4", { text: "Heard" }),
        el("div", { text: `${t.heard.model} · ${t.heard.ms} ms · ${t.heard.language || "language not reported"}` }));
    }
    const ctx = t.context || {};
    box.append(el("h4", { text: "Memory pulled in" }));
    const mentions = (ctx.mentions || []).map((m) => `${m.name} (${m.kind}, matched “${m.matched}”)`);
    const semantic = (ctx.semantic || []).map((s) => `${s.content} · ${s.score}`);
    box.append(el("div", { text: mentions.length ? "By name: " + mentions.join("; ") : "Nobody was named." }));
    if (semantic.length) box.append(el("div", { class: "muted", text: "By meaning: " + semantic.slice(0, 4).join("; ") }));
    if (ctx.stats) {
      box.append(el("div", { class: "muted", text:
        `${ctx.stats.products} products, ${ctx.stats.known_nodes} known people and things, ${ctx.stats.thread_turns} recent lines, ${ctx.stats.chars} characters of context` }));
    }
    box.append(el("h4", { text: t.steps.length ? "Tools called" : "No tools were needed" }));
    for (const s of t.steps) {
      const row = el("div", { class: "step-row" },
        el("b", { class: "mono", text: s.tool }),
        el("span", { class: `badge ${s.status}`, text: s.status }),
        s.proposal ? el("span", { class: `badge ${s.proposal.decision}`, text: `${s.proposal.decision} · ${s.proposal.risk} · conf ${s.proposal.confidence}` }) : null,
        s.ms !== null ? el("span", { class: "badge", text: `${s.ms} ms` }) : null,
        el("pre", { text: JSON.stringify(s.args) }),
        s.result?.summary ? el("div", { text: s.result.summary }) : null,
        s.touched?.length ? el("div", { class: "muted", text: "Touched: " + s.touched.map((x) => x.name).join(", ") }) : null);
      box.append(row);
    }
    if (t.reply) {
      box.append(el("h4", { text: "Reply" }), el("div", { class: "muted", text:
        `${t.reply.model || "no model"} · ${t.reply.tokens_in || 0} in / ${t.reply.tokens_out || 0} out tokens${cachedShare(t.reply)} · ${inr(t.reply.cost_inr || 0)} · ${t.reply.ms || 0} ms` }));
      if (t.reply.timing) {
        box.append(el("div", { class: "muted", text:
          `Time went to: memory ${t.reply.timing.context_ms} ms · model ${t.reply.timing.model_ms} ms · tools ${t.reply.timing.tools_ms} ms` }));
      }
    }
    holder.replaceChildren(box);
    button.textContent = "Hide";
    scrollDown();
  } catch (e) { button.textContent = "What happened inside"; toast(e.message); }
}

// A bill is drawn as a picture by the server. The browser turns it into a PNG the owner can save.
async function savePicture(share, button) {
  try {
    const svg = await (await fetch(share.image)).text();
    const url = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml" }));
    const image = new Image();
    await new Promise((ok, fail) => { image.onload = ok; image.onerror = fail; image.src = url; });
    const canvas = document.createElement("canvas");
    canvas.width = image.naturalWidth * 2;
    canvas.height = image.naturalHeight * 2;
    const g = canvas.getContext("2d");
    g.scale(2, 2);
    g.drawImage(image, 0, 0);
    URL.revokeObjectURL(url);
    canvas.toBlob((blob) => {
      el("a", { href: URL.createObjectURL(blob), download: `bill-${share.order.replace("#", "")}.png` }).click();
      button.textContent = "Saved";
    }, "image/png");
  } catch (e) { toast("Could not save the picture: " + (e.message || "the browser refused")); }
}

// Where a web answer came from: the sites, and the search suggestion Google asks to be shown
// beside an answer built on its search. Google's markup goes into a frame that cannot run scripts.
function sourcesLine(sources) {
  const box = el("div", { class: "sources" }, el("span", { text: `${t("note.web")}${sources.as_of ? " · " + sources.as_of : ""}: ` }));
  // Google does not always name the sites it read. Then the searches it ran are shown instead,
  // each opening that search, so the owner can still see where the answer came from.
  const links = sources.links?.length ? sources.links : (sources.searched || []).map((q) => ({
    title: `“${q}”`, url: "https://www.google.com/search?q=" + encodeURIComponent(q) }));
  links.forEach((link, n) => {
    if (n) box.append(" · ");
    box.append(el("a", { href: link.url, target: "_blank", rel: "noopener noreferrer", text: link.title }));
  });
  if (sources.suggestions_html) {
    box.append(el("iframe", { class: "suggestions", title: "Search suggestions from Google", loading: "lazy",
      sandbox: "allow-popups allow-popups-to-escape-sandbox", srcdoc: sources.suggestions_html }));
  }
  return box;
}

// Something to forward: a message or a bill, with the customer's chat one tap away.
// Places a map lookup found: one card each, nearest first, each opening in Google Maps.
function placesBlock(found) {
  const far = (km) => (km < 1 ? `${Math.round(km * 1000 / 50) * 50} m` : `${km} km`);
  return el("div", { class: "places" },
    el("div", { class: "places-head" }, el("span", { class: "kicker", text: t("places.title", { what: found.what }) }),
      el("span", { class: "s", text: found.near })),
    found.places.map((p) => el("a", { class: "place", href: p.url, target: "_blank", rel: "noopener noreferrer" },
      el("div", { class: "place-top" }, el("span", { class: "place-name", text: p.name }),
        p.km !== null && p.km !== undefined ? el("span", { class: "place-km", text: far(p.km) }) : null),
      el("div", { class: "s", text: [p.kind, p.address].filter(Boolean).join(" · ") }),
      el("div", { class: "place-meta" },
        p.rating ? el("span", { class: "rating", text: `${p.rating} ★` + (p.ratings ? ` (${p.ratings})` : "") }) : null,
        p.open_now === true ? el("span", { class: "tag working", text: t("places.open") }) : null,
        p.open_now === false ? el("span", { class: "tag", text: t("places.closed") }) : null))),
    el("div", { class: "places-foot" },
      el("a", { href: found.more, target: "_blank", rel: "noopener noreferrer", text: t("places.all") }),
      el("span", { class: "s", text: t("places.source") })));
}

// A list is a page of its own behind a link: the card shows the first lines and where it goes.
export function shareCard(share) {
  const card = el("div", { class: "share-card" });
  const list = share.kind === "list";
  if (share.kind === "bill") card.append(el("img", { class: "bill", src: share.image, alt: `Bill for order ${share.order}` }));
  else if (list) {
    const lines = (share.preview || []).map((line) => el("li", { text: line }));
    const more = (share.count || 0) - lines.length;
    if (more > 0) lines.push(el("li", { text: t("share.more", { n: more }) }));
    else if (share.works_until) lines.push(el("li", { text: t("share.until", { d: share.works_until }) }));
    card.append(el("div", { class: "kicker", text: t("chip.share_list") }), el("div", { class: "title", text: share.title }),
      el("ul", { class: "lines" }, lines));
  } else {
    if (share.kind === "receipt") card.append(el("div", { class: "kicker", text: t("share.receipt") }));
    card.append(el("div", { class: "share-text", text: share.text }));
  }
  if (share.check) card.append(el("div", { class: "why", text: t("share.check", { x: share.check.join(", ") }) }));
  const copy = async (e) => {
    try { await navigator.clipboard.writeText(list ? share.url : share.text); e.target.textContent = t("common.copied"); }
    catch { toast("Could not copy. Select the text and copy it by hand."); }
  };
  const actions = el("div", { class: "actions" },
    el("a", { class: "btn small primary", href: share.link, target: "_blank", rel: "noopener noreferrer",
      text: share.to && share.phone ? t("share.wato", { name: share.to }) : t("share.wa") }),
    el("button", { class: "btn small", type: "button", text: list ? t("share.copylink") : t("share.copy"), onclick: copy }));
  if (list) actions.append(el("a", { class: "btn small ghost", href: share.page, target: "_blank", rel: "noopener", text: t("share.page") }));
  if (share.kind === "bill") {
    actions.append(el("button", { class: "btn small", type: "button", text: t("share.picture"), onclick: (e) => savePicture(share, e.target) }));
  }
  if (share.payment?.page) {
    actions.append(el("a", { class: "btn small ghost", href: share.payment.page, target: "_blank", rel: "noopener noreferrer", text: t("share.pay") }));
  }
  card.append(actions);
  if (share.to && !share.phone) card.append(el("div", { class: "why", text: t("share.nophone", { name: share.to }) }));
  return card;
}

function assistantMessage(result, { reminder = false } = {}) {
  $("#typing")?.remove();
  $("#empty")?.remove();
  const node = el("div", { class: "msg assistant" + (reminder ? " reminder" : "") },
    el("div", { class: "bubble", text: result.reply }));
  const chips = (result.steps || []).map(chip).filter(Boolean);
  if (chips.length) node.append(el("div", { class: "steps" }, chips));
  if (result.sources?.links?.length || result.sources?.searched?.length) node.append(sourcesLine(result.sources));
  if (result.places?.places?.length) node.append(placesBlock(result.places));
  for (const share of result.shares || []) node.append(shareCard(share));
  for (const c of result.confirmations || []) node.append(confirmCard(c));
  if (guardText(result.guard)) node.append(el("div", { class: "under console-only" }, guardText(result.guard)));
  if (result.turn_id && !OWNER) {
    const holder = el("div");
    const button = el("button", { type: "button", text: "What happened inside" });
    button.addEventListener("click", () => showInside(result.turn_id, holder, button));
    const meta = result.usage ? `${(result.usage.ms / 1000).toFixed(1)} s · ${inr(result.usage.cost_inr || 0)}` : (result.at ? dayAndClock(result.at) : "");
    node.append(el("div", { class: "under" }, meta, button,
      el("a", { href: `/graph?turn=${result.turn_id}`, text: "See it in the memory graph" })), holder);
  } else if (result.at) node.append(el("div", { class: "under" }, dayAndClock(result.at)));
  thread.append(node);
  if (result.budget) paintBudget($("#meter"), result.budget);
  scrollDown();
  return node;
}

function reminderMessage(n) {
  $("#empty")?.remove();
  const node = el("div", { class: "msg assistant reminder" }, el("div", { class: "bubble", text: n.text }));
  const actions = el("div", { class: "under-actions" });
  const row = el("div", { class: "actions" });
  for (const b of n.buttons || []) {
    row.append(el("button", { class: "btn small" + (b.id === "done" ? " primary" : ""), type: "button", text: b.label,
      onclick: async () => {
        row.querySelectorAll("button").forEach((x) => { x.disabled = true; });
        try {
          const result = await api("/api/reminder", { json: { seller_id: seller.id, commitment: n.commitment, action: b.id, label: b.label } });
          actions.classList.add("answered");
          ownerBubble(b.label, { tap: true });
          assistantMessage(result);
          changed();
        } catch (e) { toast(e.message); row.querySelectorAll("button").forEach((x) => { x.disabled = false; }); }
      } }));
  }
  actions.append(row);
  node.append(actions, el("div", { class: "under" }, clock(n.at)));
  thread.append(node);
  scrollDown();
}

// The morning brief: something the assistant says first, with nothing to tap.
function briefMessage(n) {
  $("#empty")?.remove();
  thread.append(el("div", { class: "msg assistant reminder" },
    el("div", { class: "bubble", text: n.text }),
    el("div", { class: "under" }, t("note.brief") + (n.at ? " · " + clock(n.at) : ""))));
  scrollDown();
}

/** What today's morning brief says, put into the conversation. True when there was one. */
export async function previewBrief() {
  if (!seller.id) return false;
  try {
    const brief = await api("/api/brief", { json: { seller_id: seller.id } });
    if (brief.sent) { briefMessage({ text: brief.text, at: new Date().toISOString() }); return true; }
    toast("No brief today: " + brief.reason + ".");
  } catch (e) { toast(e.message); }
  return false;
}

/** A tap in the back office is part of the conversation too: it shows here with what came of it. */
window.addEventListener("office-turn", (event) => {
  const result = event.detail;
  ownerBubble((result.text || "").replace(/^\((.*)\)$/, "$1"), { tap: true });
  assistantMessage({ ...result, confirmations: [] });      // the question is on the screen the owner is looking at
});

/** Put words in the box for the owner to send or change. */
export function draft(text) {
  input.value = text;
  input.dispatchEvent(new Event("input"));
  input.focus();
}

// ---------- sending ----------

function setBusy(state) {
  busy = state;
  sendButton.disabled = state || (!input.value.trim() && !photo);
  micButton.disabled = state && !recorder;
  $("#attach").disabled = state;
}

async function speak(text) {
  if (!$("#speak").checked || !text) return;
  try {
    const blob = await api("/api/tts", { json: { seller_id: seller.id, text }, blob: true });
    const audio = new Audio(URL.createObjectURL(blob));
    audio.addEventListener("ended", () => URL.revokeObjectURL(audio.src));
    await audio.play();
  } catch (e) { toast("Could not read the reply aloud: " + e.message); }
}

// Something lasting the owner said in passing, kept after the reply was already on screen.
function alsoNoted(node, result) {
  if (!node || !result?.noticed?.length) return;
  const said = result.noticed.map((k) => (k.predicate
    ? `${k.about}: ${k.predicate.replaceAll("_", " ")} = ${k.value}`
    : `${k.about} is a ${k.role.replaceAll("_", " ")}`)).join("; ");
  node.append(el("div", { class: "under" }, t("note.also") + said));
  scrollDown();
}

let lastWarm = 0;
function warm() {
  // The owner is about to send something. Opening the model connections now takes that wait
  // out of the reply.
  if (Date.now() - lastWarm < 20_000) return;
  lastWarm = Date.now();
  fetch("/api/warm", { method: "POST" }).catch(() => {});
}

// A turn arrives as it happens: tool calls as they finish, then the reply line by line.
// Every line shown has already passed the amount check on the server. The last event is the
// full, final result, and that is what stays on screen.
async function streamTurn(path, init, on = {}) {
  const response = await fetch(path, init);
  if (response.status === 401 && OWNER) { location.replace("/login"); throw new Error("Sign in first."); }
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try { detail = (await response.json()).detail || detail; } catch { /* not JSON */ }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "", final = null, live = null, early = null;
  const liveNode = () => {
    if (!live) {
      const bubble = el("div", { class: "bubble live" });
      const steps = el("div", { class: "steps" });
      live = { node: el("div", { class: "msg assistant", id: "live" }, bubble, steps), bubble, steps, lines: [] };
      const dots = $("#typing");
      if (dots) dots.before(live.node); else thread.append(live.node);
    }
    return live;
  };
  const handle = (event) => {
    if (event.type === "heard") on.heard?.(event);
    else if (event.type === "read") on.read?.(event);
    else if (event.type === "working") {
      // A tool has started. A web lookup takes a few seconds, so say what is happening.
      liveNode().steps.append(el("span", { class: "chip pending", dataset: { tool: event.tool } }, `${event.tool} …`));
    } else if (event.type === "step") {
      const l = liveNode();
      l.steps.querySelector(`.chip.pending[data-tool="${event.tool}"]`)?.remove();
      l.steps.append(chip(event));
    }
    else if (event.type === "line") {
      const l = liveNode();
      $("#typing")?.remove();
      l.lines.push(event.text);
      l.bubble.textContent = l.lines.join("\n");
    } else if (event.type === "reset") {
      if (live) { live.lines = []; live.bubble.textContent = ""; }
    } else if (event.type === "result") {
      // The reply is complete. The stream stays open a moment longer for anything noted in passing.
      early = event.result;
      live?.node.remove();
      on.result?.(early);
    } else if (event.type === "final") final = event.result;
    else if (event.type === "error") throw new Error(event.message);
    scrollDown();
  };
  try {
    for (;;) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
      let cut;
      while ((cut = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, cut);
        buffer = buffer.slice(cut + 1);
        if (line.trim()) handle(JSON.parse(line));
      }
      if (done) break;
    }
  } finally { live?.node.remove(); }
  if (!final && !early) throw new Error("the reply was cut off before it finished. The memory graph shows what was saved.");
  if (!early) on.result?.(final);
  return final || early;
}

// ---------- photos ----------

let photo = null;   // { blob, url }: a photo waiting to go with the next message

// A phone photo is several megabytes. At 1600 px on its long side it reads just as well and
// uploads in a moment, and drawing it afresh drops the location and device details inside the file.
async function shrink(file) {
  const bitmap = await createImageBitmap(file);
  const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  return new Promise((resolve, reject) =>
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("the browser could not prepare it"))), "image/jpeg", 0.85));
}

function clearPhoto({ keepUrl = false } = {}) {
  if (photo && !keepUrl) URL.revokeObjectURL(photo.url);
  photo = null;
  $("#attached").replaceChildren();
  $("#attached").classList.add("hidden");
  sendButton.disabled = busy || !input.value.trim();
}

async function attach(file) {
  if (!file || !file.type.startsWith("image/")) { toast("That is not a photo."); return; }
  try {
    const blob = await shrink(file);
    clearPhoto();
    photo = { blob, url: URL.createObjectURL(blob) };
    $("#attached").replaceChildren(
      el("img", { src: photo.url, alt: "The photo that will be sent" }),
      el("span", { class: "muted", text: "Add a line about it if you like, then send." }),
      el("button", { type: "button", class: "btn small ghost", text: "Remove", onclick: () => clearPhoto() }));
    $("#attached").classList.remove("hidden");
    sendButton.disabled = busy;
    warm();
    input.focus();
  } catch (e) { toast("Could not open that photo: " + e.message); }
}

async function sendText(text) {
  if (busy || !seller.id || (!text.trim() && !photo)) return;
  const sending = photo;
  clearPhoto({ keepUrl: true });      // the bubble keeps showing it
  setBusy(true);
  const mine = ownerBubble(text.trim());
  if (sending) mine.querySelector(".bubble").prepend(el("img", { class: "sent-photo", src: sending.url, alt: "The photo you sent" }));
  input.value = ""; input.style.height = "auto";
  restNote();
  typing();
  try {
    let request = {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seller_id: seller.id, text: text.trim() }),
    };
    if (sending) {
      const form = new FormData();
      form.append("seller_id", seller.id);
      form.append("text", text.trim());
      form.append("image", sending.blob, "photo.jpg");
      request = { method: "POST", body: form };
    }
    let answer = null;
    const result = await streamTurn(sending ? "/api/photo/stream" : "/api/turn/stream", request, {
      read: (event) => {
        // What was read from the photo, shown at once so a misreading is easy to spot.
        mine.append(el("details", { class: "read" }, el("summary", { text: t("note.read") }),
          el("div", { text: event.text })));
      },
      result: (r) => { answer = assistantMessage(r); speak(r.reply); changed(); setBusy(false); input.focus(); },
    });
    alsoNoted(answer, result);
  } catch (e) {
    $("#typing")?.remove();
    assistantMessage({ reply: "Something went wrong: " + e.message });
  } finally { setBusy(false); input.focus(); }
}

async function sendVoice(blob, durationMs) {
  setBusy(true);
  const placeholder = ownerBubble("…");
  typing();
  try {
    const form = new FormData();
    form.append("seller_id", seller.id);
    form.append("duration_ms", String(Math.round(durationMs)));
    form.append("audio", blob, blob.type.includes("wav") ? "voice.wav" : "voice.webm");
    let heardShown = false, answer = null;
    const result = await streamTurn("/api/voice/stream", { method: "POST", body: form }, {
      heard: (event) => {
        // What was heard is shown the moment speech-to-text returns, before the assistant answers.
        heardShown = true;
        placeholder.replaceWith(ownerBubble(event.text, { heard: event.heard }));
      },
      result: (r) => {
        placeholder.remove();
        $("#typing")?.remove();
        if (r.text && !heardShown) ownerBubble(r.text, { heard: r.heard });
        answer = assistantMessage(r);
        speak(r.reply);
        changed();
        setBusy(false);
      },
    });
    alsoNoted(answer, result);
  } catch (e) {
    placeholder.remove();
    $("#typing")?.remove();
    assistantMessage({ reply: "I could not use that recording: " + e.message });
  } finally { setBusy(false); }
}

// ---------- voice ----------

let recorder = null, chunks = [], startedAt = 0, ticker = null, stream = null;

async function toggleRecording() {
  if (recorder) { recorder.stop(); return; }
  if (busy) return;
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) { toast("This browser cannot record audio."); return; }
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 } });
  } catch { toast("Microphone permission was not given."); return; }
  const type = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"].find((t) => MediaRecorder.isTypeSupported(t)) || "";
  recorder = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
  chunks = []; startedAt = performance.now();
  recorder.addEventListener("dataavailable", (e) => { if (e.data.size) chunks.push(e.data); });
  recorder.addEventListener("stop", () => {
    const duration = performance.now() - startedAt;
    const blob = new Blob(chunks, { type: recorder.mimeType || "audio/webm" });
    stream.getTracks().forEach((t) => t.stop());
    clearInterval(ticker);
    recorder = null; stream = null;
    micButton.classList.remove("recording");
    micButton.setAttribute("aria-label", "Record a voice message");
    restNote();
    if (duration < 600) { toast("Hold on a little longer and speak."); return; }
    sendVoice(blob, duration);
  });
  recorder.start();
  micButton.classList.add("recording");
  micButton.setAttribute("aria-label", "Stop recording and send");
  ticker = setInterval(() => {
    const s = Math.floor((performance.now() - startedAt) / 1000);
    note.textContent = `Listening… 0:${String(s).padStart(2, "0")}  ·  tap the mic again to send`;
    if (s >= 28 && recorder) recorder.stop();
  }, 250);
}

// ---------- reminders that arrive ----------

async function pollNotifications() {
  if (!seller.id || document.hidden) return;
  try {
    const { notifications } = await api(`/api/notifications?seller_id=${seller.id}&after=${encodeURIComponent(lastNotification)}`);
    for (const n of notifications) {
      if (seenNotifications.has(n.id)) continue;
      seenNotifications.add(n.id);
      lastNotification = n.at;
      if (n.type === "brief_sent") briefMessage(n); else reminderMessage(n);
      speak(n.text);
      changed();
    }
  } catch { /* try again on the next tick */ }
}

// ---------- start ----------

async function openBusiness(id) {
  thread.replaceChildren();
  seenNotifications = new Set();
  lastNotification = new Date(Date.now() - 60_000).toISOString();
  $("#nav-graph").href = `/graph?seller=${id}`;
  let mine = null;
  try {
    const { sellers } = await api("/api/sellers");
    mine = sellers.find((s) => s.id === id) || null;
    language = (mine?.primary_language || "te").slice(0, 2);
    startLanguage(language);
    $("#top-name").textContent = mine?.business_name || mine?.display_name || "Sahachar";
    const { turns } = await api(`/api/turns?seller_id=${id}&limit=30`);
    if (!turns.length) thread.append(emptyState());
    for (const turn of turns.reverse()) {
      ownerBubble((turn.text || "").replace(/^\((.*)\)$/, "$1"), { tap: /^\(.*\)$/.test(turn.text || "") });
      if (turn.reply) assistantMessage({ reply: turn.reply, turn_id: turn.id, at: turn.occurred_at, steps: turn.tools || [],
        places: turn.places, sources: turn.sources });
    }
    if (!OWNER) {
      const graph = await api(`/api/graph?seller_id=${id}`);
      if (graph.usage) paintBudget($("#meter"), { used_inr: graph.usage.cost_inr, limit_inr: graph.usage.budget_inr });
    }
  } catch (e) { toast(e.message); }
  window.dispatchEvent(new CustomEvent("business-opened", { detail: { id, language, business: mine } }));
  refreshGetting();
  clearInterval(poller);
  poller = setInterval(pollNotifications, 12_000);
}

// ---------- a new owner's first minutes ----------
// The assistant leads: it asks, the owner talks. A strip above the box shows what it knows so far.

let getting = null;       // how far the first conversation has got, as the server last said

function paintGetting() {
  const running = Boolean(getting) && !getting.finished;
  $("#getting").classList.toggle("hidden", !running);
  if (!running) return;
  $("#getting-steps").replaceChildren(...getting.steps.map((step) =>
    el("li", { class: step.done ? "done" : step.key === getting.next ? "now" : "", text: t("onboard." + step.key) })));
  const opening = $("#opening .bubble");
  if (opening) opening.textContent = t("onboard.hello");
}

function finishedCard() {
  const notify = $("#notify");
  thread.append(el("div", { class: "msg assistant" }, el("div", { class: "card-q" },
    el("div", { class: "q", text: t("onboard.done") }), el("div", { class: "why", text: t("onboard.donetext") }),
    el("div", { class: "actions" },
      OWNER && !notify.classList.contains("hidden")
        ? el("button", { class: "btn small primary", type: "button", text: t("menu.reminders"), onclick: () => notify.click() }) : null,
      el("button", { class: "btn small", type: "button", dataset: { view: "today" }, text: t("onboard.see") })))));
  scrollDown();
}

async function refreshGetting() {
  if (!seller.id) return;
  try {
    getting = await api(`/api/onboarding?seller_id=${encodeURIComponent(seller.id)}`);
    if (!getting.finished && $("#empty")) {
      // Nothing has been said yet, so the assistant speaks first.
      $("#empty").replaceWith(el("div", { class: "msg assistant", id: "opening" }, el("div", { class: "bubble", text: t("onboard.hello") })));
    }
    paintGetting();
    if (getting.finished_now) finishedCard();
  } catch { /* the conversation works without the strip */ }
}

window.addEventListener("records-changed", refreshGetting);
$("#getting-skip").addEventListener("click", async () => {
  try {
    await api("/api/onboarding/skip", { json: { seller_id: seller.id } });
    if ($("#opening") && thread.childElementCount === 1) $("#opening").replaceWith(emptyState());
    await refreshGetting();
  } catch (e) { toast(e.message); }
});

// Which services an owner's words are sent to, by the chat model that is switched on. Meaning-based
// memory uses Google either way, so Google is always named.
const AI_SERVICES = { google: "Google", deepseek: "Deploy (DeepSeek), Google" };

/** A new owner reads what is kept and says yes, in their own language, before anything of theirs is taken in. */
function welcome(business) {
  return new Promise((resolve) => {
    const box = $("#welcome");
    const sent = async () => {
      const config = await api("/api/config").catch(() => ({}));
      $("#consent-sent").textContent = t("consent.sent", { ai: AI_SERVICES[config.provider] || AI_SERVICES.google });
    };
    window.addEventListener("language-changed", sent);
    startLanguage(business.primary_language);
    sent();
    box.classList.remove("hidden");
    $("#welcome-next").addEventListener("click", () => {
      $("#welcome-one").classList.add("hidden");
      $("#welcome-two").classList.remove("hidden");
    });
    $("#welcome-no").addEventListener("click", async () => {
      await fetch("/api/logout", { method: "POST" }).catch(() => {});
      location.replace("/login");
    });
    $("#welcome-yes").addEventListener("click", async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      try {
        await api("/api/consent", { json: { language: screenLanguage() } });
        box.classList.add("hidden");
        resolve();
      } catch (e) { toast(e.message); button.disabled = false; }
    });
  });
}

// The words around the conversation follow the language switch.
window.addEventListener("language-changed", () => {
  restNote();
  paintGetting();
  const empty = $("#empty");
  if (empty) empty.replaceWith(emptyState());
});

input.addEventListener("focus", warm);
input.addEventListener("input", () => {
  warm();
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 140) + "px";
  sendButton.disabled = busy || (!input.value.trim() && !photo);
});
input.addEventListener("paste", (e) => {
  const pasted = [...(e.clipboardData?.files || [])].find((f) => f.type.startsWith("image/"));
  if (pasted) { e.preventDefault(); attach(pasted); }
});
$("#attach").addEventListener("click", () => $("#file").click());
$("#file").addEventListener("change", (e) => { attach(e.target.files[0]); e.target.value = ""; });
input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); sendText(input.value); }
});
$("#composer").addEventListener("submit", (e) => { e.preventDefault(); sendText(input.value); });
micButton.addEventListener("click", () => { warm(); toggleRecording(); });

const connectDialog = $("#connect-dialog");
$("#connect").addEventListener("click", () => {
  $("#mcp-token").textContent = "Not created yet.";
  $("#mcp-cmd-wrap").classList.add("hidden");
  connectDialog.showModal();
});
$("#connect-close").addEventListener("click", () => connectDialog.close());
$("#connect-issue").addEventListener("click", async () => {
  try {
    const { token } = await api("/api/token", { json: { seller_id: seller.id } });
    const url = $("#mcp-url").textContent;
    $("#mcp-token").textContent = token;
    $("#mcp-cmd").textContent = `claude mcp add --transport http business-brain ${url} --header "Authorization: Bearer ${token}"`;
    $("#mcp-cmd-wrap").classList.remove("hidden");
  } catch (e) { toast(e.message); }
});

// ---------- the owner's own app ----------

function keyBytes(base64url) {
  const padded = (base64url + "=".repeat((4 - (base64url.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/");
  return Uint8Array.from(atob(padded), (ch) => ch.charCodeAt(0));
}

async function saveSubscription(subscription) {
  const { endpoint, keys } = subscription.toJSON();
  await api("/api/push/subscribe", { json: { endpoint, p256dh: keys.p256dh, auth: keys.auth } });
}

// Reminders and the morning brief reach the phone even when the app is closed, once the owner
// says yes. The browser only asks after a tap, so this is a button and never a pop-up on arrival.
async function setupReminders(registration, serverKey) {
  if (!serverKey || !("PushManager" in window) || !("Notification" in window)) return;
  const existing = await registration.pushManager.getSubscription();
  if (existing) { saveSubscription(existing).catch(() => {}); return; }
  if (Notification.permission === "denied") return;
  const button = $("#notify");
  button.classList.remove("hidden");
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      if (await Notification.requestPermission() !== "granted") { toast("Reminders stay off on this phone."); return; }
      await saveSubscription(await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(serverKey) }));
      button.classList.add("hidden");
      toast("Reminders will now reach this phone.");
    } catch (e) { toast("Could not turn reminders on: " + e.message); } finally { button.disabled = false; }
  });
}

async function setupOwner() {
  $("#logout").addEventListener("click", async () => {
    await fetch("/api/logout", { method: "POST" }).catch(() => {});
    location.replace("/login");
  });
  try {
    const me = await api("/api/me");
    $("#business-name").textContent = me.seller.business_name || me.seller.display_name;
    $("#top-name").textContent = $("#business-name").textContent;
    if (!me.consented) { await welcome(me.seller); refreshGetting(); }
    if ("serviceWorker" in navigator) await setupReminders(await navigator.serviceWorker.register("/sw.js"), me.push);
  } catch { /* the conversation works without any of this */ }
}

$("#invite").addEventListener("click", async () => {
  try {
    const made = await api("/api/invite", { json: { seller_id: seller.id } });
    $("#invite-link").textContent = made.link;
    $("#invite-copy").textContent = "Copy the link";
    $("#invite-dialog").showModal();
  } catch (e) { toast(e.message); }
});
$("#invite-close").addEventListener("click", () => $("#invite-dialog").close());
$("#invite-copy").addEventListener("click", async (e) => {
  try { await navigator.clipboard.writeText($("#invite-link").textContent); e.target.textContent = "Copied"; }
  catch { toast("Could not copy. Select the link and copy it by hand."); }
});
if (OWNER) setupOwner();
// On a phone the long hint wraps inside a one-line box. A short one fits.
if (matchMedia("(max-width: 520px)").matches) { input.dataset.tPlaceholder = "talk.short"; paint(); }

initStatus($("#status")).then((config) => {
  $("#mcp-url").textContent = config.mcp_url;
  if (!config.sarvam) { micButton.disabled = true; micButton.title = "Set SARVAM_API_KEY to use voice"; }
}).catch((e) => toast(e.message));
initSellers($("#seller"), openBusiness).catch((e) => toast("Could not reach the server: " + e.message));

// ---------- the console's own sign-in: show the way out when it is on ----------
if (!OWNER) {
  api("/api/admin/me").then((me) => {
    const out = $("#admin-out");
    if (!me?.user || !out) return;
    out.classList.remove("hidden");
    out.onclick = async () => { await api("/api/admin/logout", { json: {} }); location.href = "/admin/login"; };
  }).catch(() => { /* no admin sign-in configured: the console is open on this machine only */ });
}
