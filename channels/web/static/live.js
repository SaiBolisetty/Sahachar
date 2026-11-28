// Live voice: the owner talks, the assistant talks back, and either may stop the other.
// The microphone goes up a WebSocket as 16 kHz PCM; the reply comes down as 24 kHz PCM, with
// small JSON messages beside it for what is shown: words heard, words said, each action taken,
// and how long each reply took.

const WORDS = {
  en: {
    tap: "Tap and talk", connecting: "Connecting…", listening: "Listening", speaking: "Speaking",
    working: "Working on it", hintIdle: "Speak the way you always do.", hintOn: "Tap again to stop. You can interrupt at any time.",
    yes: "Yes, save", no: "No", trail: "What I did", replied: "Replied in", cut: "you interrupted",
    idle: "Stopped, to save cost. Tap to talk again.", noMic: "The microphone is not available here.",
    lost: "The connection dropped. Tap to talk again.", saved: "Saved", notSaved: "Not saved",
    flag: "I said an amount that is not in your records. Check it before you rely on it:",
    said_yes: "The owner tapped Yes on the screen", said_no: "The owner tapped No on the screen",
    privacy: "Your voice goes to Google's Gemini service, in the United States, to be understood.",
  },
  te: {
    tap: "నొక్కి మాట్లాడండి", connecting: "కలుపుతున్నాను…", listening: "వింటున్నాను", speaking: "చెబుతున్నాను",
    working: "చేస్తున్నాను", hintIdle: "మీరు ఎప్పుడూ మాట్లాడే విధంగానే చెప్పండి.", hintOn: "ఆపడానికి మళ్ళీ నొక్కండి. మధ్యలో ఎప్పుడైనా ఆపవచ్చు.",
    yes: "అవును, సేవ్ చేయి", no: "వద్దు", trail: "నేను చేసినవి", replied: "జవాబు", cut: "మీరు మధ్యలో ఆపారు",
    idle: "ఖర్చు కాకుండా ఆపాను. మళ్ళీ మాట్లాడడానికి నొక్కండి.", noMic: "ఇక్కడ మైక్ అందుబాటులో లేదు.",
    lost: "కనెక్షన్ తెగింది. మళ్ళీ నొక్కండి.", saved: "సేవ్ అయింది", notSaved: "సేవ్ కాలేదు",
    flag: "మీ లెక్కల్లో లేని మొత్తం చెప్పాను. నమ్మే ముందు సరిచూడండి:",
    said_yes: "The owner tapped Yes on the screen", said_no: "The owner tapped No on the screen",
    privacy: "అర్థం చేసుకోవడానికి మీ గొంతు అమెరికాలోని Google Gemini సేవకు వెళ్తుంది.",
  },
  hi: {
    tap: "दबाकर बोलिए", connecting: "जोड़ रहा हूँ…", listening: "सुन रहा हूँ", speaking: "बोल रहा हूँ",
    working: "कर रहा हूँ", hintIdle: "जैसे हमेशा बोलते हैं, वैसे ही बोलिए।", hintOn: "रोकने के लिए फिर दबाएँ। बीच में कभी भी टोक सकते हैं।",
    yes: "हाँ, सेव करो", no: "नहीं", trail: "मैंने क्या किया", replied: "जवाब", cut: "आपने बीच में रोका",
    idle: "खर्च बचाने के लिए रोक दिया। फिर बोलने के लिए दबाएँ।", noMic: "यहाँ माइक उपलब्ध नहीं है।",
    lost: "कनेक्शन टूट गया। फिर दबाएँ।", saved: "सेव हो गया", notSaved: "सेव नहीं हुआ",
    flag: "मैंने ऐसी रकम बोली जो आपके हिसाब में नहीं है। भरोसा करने से पहले देख लें:",
    said_yes: "The owner tapped Yes on the screen", said_no: "The owner tapped No on the screen",
    privacy: "समझने के लिए आपकी आवाज़ अमेरिका में Google की Gemini सेवा को जाती है।",
  },
};
const IDLE_MS = 45000;      // nothing heard or said for this long: stop, because an open line costs money
const $ = (id) => document.getElementById(id);
const el = { mic: $("mic"), state: $("state"), hint: $("hint"), heard: $("heard"), said: $("said"), ask: $("ask"),
  askQ: $("ask-q"), askRows: $("ask-rows"), yes: $("ask-yes"), no: $("ask-no"), flag: $("flag"),
  trailBox: $("trail-box"), trail: $("trail"), trailTitle: $("trail-title"), latency: $("latency"), privacy: $("privacy") };

let words = WORDS.en;
let sellerId = new URLSearchParams(location.search).get("seller_id") || "";
let socket = null, audio = null, micStream = null, micNode = null, idleTimer = null;
let playAt = 0, asking = null, on = false;
// Response time, as the owner experiences it: from the last moment they were speaking to the
// first sound of the reply. `quiet` follows the room's own noise, so a noisy shop is not "speech".
let quiet = 0.02, lastSpoke = 0, waiting = false, lastLatency = null;
const playing = new Set();

function speak(key) { el.state.textContent = words[key] || ""; }
function show(node, text) { node.textContent = text; node.hidden = !text; }

function setLanguage(code) {
  words = WORDS[(code || "en").slice(0, 2)] || WORDS.en;
  document.documentElement.lang = (code || "en").slice(0, 2);
  el.yes.textContent = words.yes;
  el.no.textContent = words.no;
  el.trailTitle.textContent = words.trail;
  el.privacy.textContent = words.privacy;
  if (!on) { speak("tap"); el.hint.textContent = words.hintIdle; }
}

async function whoAmI() {
  try {
    const got = await fetch("/api/me");
    if (got.status === 401) { location.href = "/login"; return; }
    if (got.ok) {
      const me = await got.json();
      sellerId = me.seller.id;
      setLanguage(me.seller.primary_language);
      return;
    }
  } catch { /* the console has no /api/me; it names the business in the address */ }
  setLanguage("en");
}

// -- sound out ---------------------------------------------------------------------------------

function play(buffer) {
  if (!audio || buffer.byteLength < 2) return;
  const pcm = new Int16Array(buffer, 0, Math.floor(buffer.byteLength / 2));
  const samples = new Float32Array(pcm.length);
  for (let i = 0; i < pcm.length; i++) samples[i] = pcm[i] / 32768;
  const piece = audio.createBuffer(1, samples.length, 24000);
  piece.copyToChannel(samples, 0);
  const source = audio.createBufferSource();
  source.buffer = piece;
  source.connect(audio.destination);
  if (waiting && lastSpoke) {
    waiting = false;
    lastLatency = Math.round(performance.now() - lastSpoke);
    showLatency(lastLatency);
    tell({ type: "latency", ms: lastLatency });
  }
  const at = Math.max(audio.currentTime + 0.03, playAt);
  source.start(at);
  playAt = at + piece.duration;
  playing.add(source);
  el.mic.classList.add("speaking");
  speak("speaking");
  source.onended = () => {
    playing.delete(source);
    if (!playing.size && on) { el.mic.classList.remove("speaking"); speak("listening"); }
  };
}

function hush() {
  for (const source of playing) { try { source.stop(); } catch { /* already over */ } }
  playing.clear();
  playAt = 0;
  el.mic.classList.remove("speaking");
}

// -- what is shown -----------------------------------------------------------------------------

function mark(status) {
  if (status === "done") return ["", "✓"];
  if (status === "needs_confirmation") return ["ask", "?"];
  if (status === "waiting_for_owner") return ["wait", "…"];
  if (status === "ok") return ["look", "i"];
  return ["no", "!"];
}

function addStep(step) {
  const [kind, sign] = mark(step.status);
  const row = document.createElement("li");
  if (kind) row.className = kind;
  const dot = document.createElement("span");
  dot.className = "mark";
  dot.textContent = sign;
  const what = document.createElement("span");
  what.className = "what";
  what.textContent = step.summary || step.tool.replaceAll("_", " ");
  const ms = document.createElement("span");
  ms.className = "ms";
  ms.textContent = `${step.ms} ms`;
  row.append(dot, what, ms);
  el.trail.prepend(row);
  el.trailBox.hidden = false;
}

function addTurnLine(turn) {
  const timed = turn.timing && turn.timing.voice_ms != null;
  const priced = turn.usage && turn.usage.priced && turn.usage.cost_inr > 0;
  if (!timed && !priced && !turn.interrupted) return;
  const row = document.createElement("li");
  row.className = "turn";
  const what = document.createElement("span");
  what.textContent = turn.interrupted ? words.cut : "";
  const ms = document.createElement("span");
  const cost = turn.usage && turn.usage.priced && turn.usage.cost_inr > 0 ? ` · ₹${turn.usage.cost_inr.toFixed(2)}` : "";
  const took = turn.timing && turn.timing.voice_ms != null ? turn.timing.voice_ms : null;
  ms.textContent = (took == null ? "" : `${words.replied} ${seconds(took)}`) + cost;
  row.append(what, ms);
  el.trail.prepend(row);
}

function seconds(ms) { return `${(ms / 1000).toFixed(1)} s`; }

function showLatency(ms) {
  el.latency.textContent = seconds(ms);
  el.latency.classList.toggle("slow", ms > 1500);
  el.latency.hidden = false;
}

function showAsk(ask) {
  asking = ask;
  el.askQ.textContent = ask.question || "";
  el.askRows.replaceChildren();
  for (const row of ask.readback || []) {
    const name = document.createElement("dt");
    name.textContent = row.label || row.k || "";
    const value = document.createElement("dd");
    value.textContent = row.v ?? "";
    if (row.big) value.className = "big";
    el.askRows.append(name, value);
  }
  el.yes.disabled = el.no.disabled = false;
  el.ask.hidden = false;
}

async function answer(reply) {
  if (!asking) return;
  const ask = asking;
  el.yes.disabled = el.no.disabled = true;
  try {
    const done = await fetch("/api/confirm", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seller_id: sellerId, proposal_id: ask.proposal_id, answer: reply }),
    });
    const body = done.ok ? await done.json() : null;
    const outcome = body && (body.reply || body.text) ? ` Result: ${body.reply || body.text}` : "";
    tell({ type: "tapped", text: `${reply === "yes" ? words.said_yes : words.said_no} for "${ask.question}".${outcome}` });
    el.ask.hidden = true;
    asking = null;
  } catch {
    el.yes.disabled = el.no.disabled = false;
  }
}

function tell(message) {
  if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message));
}

function restIdle() {
  clearTimeout(idleTimer);
  if (on) idleTimer = setTimeout(() => stop("idle"), IDLE_MS);
}

function onEvent(event) {
  if (event.type === "ready") {
    setLanguage(event.language);
    speak("listening");
    el.hint.textContent = words.hintOn;
  } else if (event.type === "heard") {
    if (el.said.textContent && !el.heard.dataset.fresh) { show(el.said, ""); show(el.flag, ""); }
    el.heard.dataset.fresh = "1";
    show(el.heard, event.text);
    restIdle();
  } else if (event.type === "said") {
    show(el.said, event.text);
    restIdle();
  } else if (event.type === "speaking") {
    showLatency(event.ms);
  } else if (event.type === "working") {
    if (!playing.size) speak("working");
  } else if (event.type === "step") {
    addStep(event);
    if (event.ask && event.ask.proposal_id) showAsk(event.ask);
    else if (event.tool === "confirm") { el.ask.hidden = true; asking = null; }
    restIdle();
  } else if (event.type === "interrupted") {
    hush();
    speak("listening");
  } else if (event.type === "turn") {
    delete el.heard.dataset.fresh;
    addTurnLine(event);
    if (event.flag && event.flag.invented_amounts) {
      show(el.flag, `${words.flag} ${event.flag.invented_amounts.map((a) => "₹" + a).join(", ")}`);
    }
  } else if (event.type === "error") {
    stop();
    el.hint.textContent = event.text || words.lost;
  }
}

// -- the line ----------------------------------------------------------------------------------

async function start() {
  if (on) return;
  if (!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode) { el.hint.textContent = words.noMic; return; }
  on = true;
  el.mic.setAttribute("aria-pressed", "true");
  speak("connecting");
  try {
    micStream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
    audio = new AudioContext();
    await audio.audioWorklet.addModule("/static/live-mic.js");
  } catch {
    stop();
    el.hint.textContent = words.noMic;
    return;
  }
  const query = sellerId && !document.cookie.includes("bb_session") ? `?seller_id=${encodeURIComponent(sellerId)}` : "";
  socket = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/live${query}`);
  socket.binaryType = "arraybuffer";
  const mine = socket;
  socket.onmessage = (message) => {
    if (typeof message.data === "string") onEvent(JSON.parse(message.data));
    else play(message.data);
  };
  socket.onclose = (closed) => {
    if (closed.code === 4401) { location.href = "/login"; return; }
    if (closed.code === 4428) { location.href = "/"; return; }
    if (socket === mine && on) { stop(); el.hint.textContent = words.lost; }
  };
  socket.onopen = () => {
    micNode = new AudioWorkletNode(audio, "mic");
    micNode.port.onmessage = (piece) => {
      if (socket && socket.readyState === WebSocket.OPEN) socket.send(piece.data);
      const pcm = new Int16Array(piece.data);
      let energy = 0;
      for (let i = 0; i < pcm.length; i += 8) energy += Math.abs(pcm[i]);
      const level = Math.min(1, energy / (pcm.length / 8) / 6000);
      el.mic.style.setProperty("--level", level.toFixed(2));
      if (!playing.size) {
        if (level > Math.max(0.05, quiet * 3)) { lastSpoke = performance.now(); waiting = true; }
        else quiet = quiet * 0.97 + level * 0.03;
      }
    };
    audio.createMediaStreamSource(micStream).connect(micNode);
    restIdle();
  };
}

function stop(why) {
  on = false;
  clearTimeout(idleTimer);
  tell({ type: "stop" });
  hush();
  if (socket) { const closing = socket; socket = null; try { closing.close(); } catch { /* gone */ } }
  if (micNode) { micNode.port.onmessage = null; micNode.disconnect(); micNode = null; }
  if (micStream) { micStream.getTracks().forEach((track) => track.stop()); micStream = null; }
  if (audio) { audio.close().catch(() => {}); audio = null; }
  el.mic.setAttribute("aria-pressed", "false");
  el.mic.style.removeProperty("--level");
  waiting = false; lastSpoke = 0;
  speak("tap");
  el.hint.textContent = why === "idle" ? words.idle : words.hintIdle;
}

el.mic.addEventListener("click", () => (on ? stop() : start()));
el.yes.addEventListener("click", () => answer("yes"));
el.no.addEventListener("click", () => answer("no"));
document.addEventListener("visibilitychange", () => { if (document.hidden && on) stop(); });
window.addEventListener("pagehide", () => { if (on) stop(); });

whoAmI();
