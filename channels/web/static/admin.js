// The console's sign-in: three fields, one request, then the console itself.
const $ = (s) => document.querySelector(s);
const form = $("#form"), error = $("#error"), go = $("#go");

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  error.classList.add("hidden");
  go.disabled = true;
  try {
    const response = await fetch("/api/admin/login", {
      method: "POST", headers: { "Content-Type": "application/json" }, credentials: "same-origin",
      body: JSON.stringify({ user: $("#user").value.trim(), password: $("#password").value, code: $("#code").value.trim() }),
    });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || "That did not work.");
    }
    location.replace("/");
  } catch (e) {
    error.textContent = e.message;
    error.classList.remove("hidden");
    $("#code").value = "";
    $("#code").focus();
  } finally {
    go.disabled = false;
  }
});
