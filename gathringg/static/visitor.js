const $ = (s) => document.querySelector(s);

async function api(path, options = {}) {
  const r = await fetch(path, options);
  const data = await r.json().catch(() => ({}));
  if (!r.ok)
    throw Error(
      (path === "/api/register" || /^\/api\/sessions\/[^/]+\/register$/.test(path)) && r.status === 409 && data.detail === "Session changed"
        ? VisitorShared.sessionChangedMessage
        : typeof data.detail === "string"
        ? data.detail
        : "Check the form and try again.",
    );
  return data;
}

async function showTicket(ticket) {
  try {
    const s = await api("/api/ticket/" + encodeURIComponent(ticket));
    $("#title").textContent = "Your ticket";
    $("#card").innerHTML =
      VisitorShared.ticket(ticket, s, "visitor");
    $("#refresh").onclick = () => showTicket(ticket);
  } catch (e) {
    $("#card").textContent = e.message;
  }
}
async function start() {
  const ticket = new URLSearchParams(location.search).get("ticket");
  if (ticket) return showTicket(ticket);
  const sessionId = new URLSearchParams(location.search).get("session");
  if (sessionId === "") throw Error("Invalid session link.");
  const session = await api(sessionId ? "/api/sessions/" + encodeURIComponent(sessionId) : "/api/session");
  if (!session) {
    $("#card").textContent = "No active session.";
    return;
  }
  $("#title").textContent = session.name;
  if (!session.accepting) {
    $("#card").textContent = "Registration is currently closed.";
    return;
  }
  $("#card").innerHTML =
    VisitorShared.registration(session.fields, "visitor");
  $("#register").onsubmit = async (e) => {
    e.preventDefault();
    const answers = VisitorShared.registrationAnswers(session, new FormData(e.target));
    try {
      const result = await api(sessionId ? "/api/sessions/" + encodeURIComponent(sessionId) + "/register" : "/api/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ answers }),
      });
      history.replaceState(
        null,
        "",
        "/?ticket=" + encodeURIComponent(result.ticket),
      );
      await showTicket(result.ticket);
    } catch (error) {
      $("#notice").textContent = error.message;
    }
  };
}
start().catch((e) => {
  $("#card").textContent = e.message;
});
setInterval(() => {
  const ticket = new URLSearchParams(location.search).get("ticket");
  if (ticket && !document.hidden) showTicket(ticket);
}, 5000);
