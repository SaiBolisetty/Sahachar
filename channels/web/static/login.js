// Sign in, or use an invite link to choose a PIN. The PIN goes to this server only, in the
// body of one request, and is never kept on the phone.
const $ = (selector) => document.querySelector(selector);
const invite = location.pathname.startsWith("/join/") ? location.pathname.slice(6) : null;

if (invite) {
  $("#lead").textContent = "Choose a PIN of six digits. You will use it to open your business on this and any other phone.";
  $("#phone-field").classList.add("hidden");
  $("#again-field").classList.remove("hidden");
  $("#pin-label").textContent = "Your new PIN";
  $("#pin").autocomplete = "new-password";
  $("#go").textContent = "Save my PIN and open";
  $("#foot").textContent = "Do not share this PIN. Whoever has it can open your business.";
}

function fail(message) {
  $("#error").textContent = message;
  $("#error").classList.remove("hidden");
  $("#go").disabled = false;
}

$("#form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("#error").classList.add("hidden");
  const pin = $("#pin").value.trim();
  if (!/^\d{6}$/.test(pin)) return fail("The PIN is six digits.");
  if (invite && pin !== $("#again").value.trim()) return fail("The two PINs are not the same.");
  if (!invite && $("#phone").value.replace(/\D/g, "").length < 10) return fail("Enter your ten digit phone number.");
  $("#go").disabled = true;
  try {
    const response = await fetch(invite ? "/api/join" : "/api/login", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(invite ? { invite, pin } : { phone: $("#phone").value, pin }),
    });
    if (response.ok) { location.replace("/"); return; }
    let detail = "That did not work. Try again.";
    try { detail = (await response.json()).detail || detail; } catch { /* not JSON */ }
    fail(typeof detail === "string" ? detail : "That did not work. Try again.");
  } catch { fail("No connection. Check the internet and try again."); }
});
