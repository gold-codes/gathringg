const $ = (s) => document.querySelector(s);
let token = "",
  session = null,
  fields = [],
  hostGeneration = 0;
function revokeHost(previous) {
  fetch("/api/host/logout", {
    method: "POST",
    headers: { "X-Host-Token": previous },
  })
    .then((r) => {
      if (!r.ok) throw Error("Logout failed");
    })
    .catch(() => {
      $("#notice").textContent =
        "Signed out locally, but the host token could not be revoked and may still be valid.";
    });
}
function clearHost() {
  hostGeneration++;
  const previous = token;
  token = "";
  $("#hostContent").innerHTML = "";
  $("#logout").hidden = true;
  $("#notice").textContent = "";
  if (previous) revokeHost(previous);
}
// Templates are editable starting points; avoid collecting sensitive information by default.
const presets = {
  hospital: [
    { id: "name", label: "Patient name", type: "text", required: true },
  ],
  event: [
    { id: "name", label: "Name", type: "text", required: true },
    { id: "event", label: "Event or activity", type: "text", required: false },
  ],
  community: [
    { id: "name", label: "Name", type: "text", required: true },
    {
      id: "activity",
      label: "Activity or group",
      type: "text",
      required: false,
    },
  ],
  university: [
    { id: "name", label: "Name", type: "text", required: true },
    {
      id: "department",
      label: "Department or course",
      type: "text",
      required: false,
    },
  ],
  sports: [
    { id: "name", label: "Name", type: "text", required: true },
    { id: "activity", label: "Sport or club", type: "text", required: false },
  ],
  general: [{ id: "name", label: "Name", type: "text", required: true }],
};
const esc = (s) =>
  String(s ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
async function api(path, options = {}) {
  let generation = hostGeneration;
  const requestToken = token;
  try {
    const r = await fetch(path, {
      ...options,
      headers: {
        "Content-Type": "application/json",
        ...(requestToken ? { "X-Host-Token": requestToken } : {}),
        ...(options.headers || {}),
      },
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) {
      if (
        r.status === 403 &&
        requestToken &&
        token === requestToken &&
        generation === hostGeneration &&
        path !== "/api/host/login"
      ) {
        clearHost();
        generation = hostGeneration;
        if (!$("#host").hidden) host();
      }
      throw Error(
        typeof data.detail === "string"
          ? data.detail
          : "Check the form and try again.",
      );
    }
    return data;
  } catch (error) {
    error.hostGeneration = generation;
    throw error;
  }
}
function notify(e) {
  if (e.hostGeneration !== undefined && e.hostGeneration !== hostGeneration)
    return;
  $("#notice").textContent = e.message || e;
}

async function visitor() {
  session = await api("/api/session");
  $("#sessionTitle").textContent = session?.name || "Your visit starts here.";
  const ticket = new URLSearchParams(location.search).get("ticket");
  if (ticket) return showTicket(ticket);
  if (!session) {
    $("#visitorCard").textContent = "No active session.";
    return;
  }
  if (!session.accepting) {
    $("#visitorCard").textContent = "Registration is currently closed.";
    return;
  }
  $("#visitorCard").innerHTML =
    VisitorShared.registration(session.fields, "host");
  $("#register").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const answers = VisitorShared.answers(session.fields, new FormData(e.target));
      const r = await api("/api/register", {
        method: "POST",
        body: JSON.stringify({ answers }),
      });
      history.replaceState(
        null,
        "",
        "/?ticket=" + encodeURIComponent(r.ticket),
      );
      await showTicket(r.ticket);
    } catch (err) {
      notify(err);
    }
  };
}
async function showTicket(ticket) {
  try {
    const s = await api("/api/ticket/" + encodeURIComponent(ticket));
    $("#sessionTitle").textContent = "Your ticket";
    $("#visitorCard").innerHTML =
      VisitorShared.ticket(ticket, s, "host");
    $("#refresh").onclick = () => showTicket(ticket);
  } catch (e) {
    $("#visitorCard").textContent = e.message;
  }
}
async function host() {
  const generation = hostGeneration;
  if (!token) {
    $("#hostContent").innerHTML =
      '<div class="card"><h2>Host sign in</h2><form id="login"><label>Database passphrase<input name="password" type="password" autocomplete="current-password" required></label><button class="primary">Sign in</button></form></div>';
    $("#login").onsubmit = async (e) => {
      e.preventDefault();
      const password = e.target.password.value;
      e.target.password.value = "";
      try {
        const result = await api("/api/host/login", {
          method: "POST",
          body: JSON.stringify({ password }),
        });
        if (generation !== hostGeneration) {
          revokeHost(result.token);
          return;
        }
        token = result.token;
        $("#notice").textContent = "";
        $("#logout").hidden = false;
        await host();
      } catch (err) {
        if (generation === hostGeneration) notify(err);
      }
    };
    return;
  }
  session = await api("/api/session");
  if (generation !== hostGeneration) return;
  if (!session) return setup(generation);
  let rows = await api("/api/registrations");
  if (generation !== hostGeneration) return;
  $("#hostContent").innerHTML =
    `<div class="stats"><div><b>${rows.length}</b><span>Registrations</span></div><div><b>${rows.filter((r) => r.status === "waiting").length}</b><span>Waiting</span></div><div><b>${rows.filter((r) => r.status === "completed").length}</b><span>Completed</span></div></div><div class="card"><div class="bar"><div><h2>${esc(session.name)}</h2><p class="muted">${session.accepting ? "Accepting registrations" : "Registration paused"} · Expires ${esc(new Date(session.expires * 1000).toLocaleString())}</p></div><div><button id="refreshHost">Refresh dashboard</button> <button id="toggle">${session.accepting ? "Pause" : "Resume"}</button> <button id="end" class="danger">End session</button></div></div><h3>Queue</h3><div id="queue">${rows.length ? rows.map((r) => `<article><div><strong>${esc(Object.values(r.answers).join(" · "))}</strong><small>${esc(r.status)} · ${esc(r.ticket.slice(0, 8))}</small></div><select aria-label="Status for ${esc(Object.values(r.answers).join(" · ") || r.ticket.slice(0, 8))}" data-ticket="${esc(r.ticket)}"><option ${r.status === "waiting" ? "selected" : ""}>waiting</option><option ${r.status === "called" ? "selected" : ""}>called</option><option ${r.status === "completed" ? "selected" : ""}>completed</option></select></article>`).join("") : '<p class="muted">No registrations yet.</p>'}</div></div>`;
  $("#refreshHost").onclick = () => host().catch(notify);
  $("#toggle").onclick = async () => {
    try {
      await api("/api/session/accepting", {
        method: "POST",
        body: JSON.stringify({ accepting: !session.accepting }),
      });
      await host();
    } catch (e) {
      notify(e);
    }
  };
  $("#end").onclick = async () => {
    if (confirm("End this session and delete its registrations?")) {
      try {
        await api("/api/session", { method: "DELETE" });
        await host();
      } catch (e) {
        notify(e);
      }
    }
  };
  document.querySelectorAll("[data-ticket]").forEach((el) => {
    el.dataset.previous = el.value;
    el.onchange = async () => {
      const previous = el.dataset.previous;
      try {
        await api(
          "/api/registrations/" +
            encodeURIComponent(el.dataset.ticket) +
            "/status",
          { method: "POST", body: JSON.stringify({ status: el.value }) },
        );
        await host();
      } catch (e) {
        el.value = previous;
        notify(e);
      }
    };
  });
}
async function setup(generation) {
  const templates = await api("/api/templates");
  if (generation !== hostGeneration) return;
  const templateFields = (id) =>
    (presets[id] || presets.general).map((f) => ({ ...f }));
  fields = templateFields(templates[0]?.id);
  $("#hostContent").innerHTML =
    `<div class="card"><h2>Create a session</h2><form id="setup"><div class="grid"><label>Session name<input name="name" required maxlength="120" placeholder="e.g. Community open day"></label><label>Template<select name="template">${templates.map((t) => `<option value="${t.id}">${esc(t.name)}</option>`).join("")}</select></label><label>Session lifetime<select name="database_hours"><option value="24">24 hours</option><option value="48">48 hours</option><option value="72">72 hours</option><option value="168">1 week</option><option value="336">2 weeks</option></select></label><label>Record lifetime<select name="record_hours"><option value="24">24 hours</option><option value="72" selected>72 hours</option><option value="168">1 week</option><option value="336">2 weeks</option><option value="504">3 weeks</option></select></label></div><h3>Registration form</h3><p class="muted">Add and arrange the information you need. Only collect what is necessary.</p><div id="fields"></div><button type="button" id="add">+ Add field</button><hr><button class="primary">Start session →</button></form></div>`;
  const draw = () => {
    $("#fields").innerHTML = fields
      .map(
        (f, i) =>
          `<div class="builder"><input aria-label="Field label" data-i="${i}" data-key="label" value="${esc(f.label)}" required><select aria-label="Field type" data-i="${i}" data-key="type">${["text", "number", "date", "dropdown", "checkbox", "radio"].map((t) => `<option ${t === f.type ? "selected" : ""}>${t}</option>`).join("")}</select><label class="option"><input type="checkbox" data-i="${i}" data-key="required" ${f.required ? "checked" : ""}> Required</label>${["dropdown", "radio"].includes(f.type) ? `<input aria-label="Options separated by commas" data-i="${i}" data-key="options" value="${esc((f.options || []).join(", "))}" placeholder="Options, separated by commas" required>` : ""}<button type="button" aria-label="Move field up" data-move="${i}" data-dir="-1">↑</button><button type="button" aria-label="Move field down" data-move="${i}" data-dir="1">↓</button><button type="button" aria-label="Remove field" data-remove="${i}">×</button></div>`,
      )
      .join("");
    document.querySelectorAll("[data-key]").forEach(
      (el) =>
        (el.onchange = () => {
          let f = fields[el.dataset.i],
            k = el.dataset.key;
          f[k] =
            k === "required"
              ? el.checked
              : k === "options"
                ? el.value
                    .split(",")
                    .map((x) => x.trim())
                    .filter(Boolean)
                : el.value;
          if (k === "type") draw();
        }),
    );
    document.querySelectorAll("[data-remove]").forEach(
      (el) =>
        (el.onclick = () => {
          fields.splice(+el.dataset.remove, 1);
          draw();
        }),
    );
    document.querySelectorAll("[data-move]").forEach(
      (el) =>
        (el.onclick = () => {
          let i = +el.dataset.move,
            j = i + +el.dataset.dir;
          if (j >= 0 && j < fields.length) {
            [fields[i], fields[j]] = [fields[j], fields[i]];
            draw();
          }
        }),
    );
  };
  draw();
  let selectedTemplate = $('[name="template"]').value;
  $('[name="template"]').onchange = (e) => {
    const next = e.target.value;
    if (
      JSON.stringify(fields) !==
        JSON.stringify(templateFields(selectedTemplate)) &&
      !confirm("Changing the template replaces your edited fields. Continue?")
    ) {
      e.target.value = selectedTemplate;
      return;
    }
    selectedTemplate = next;
    fields = templateFields(next);
    draw();
  };
  $("#add").onclick = () => {
    fields.push({
      id: "f" + crypto.randomUUID().replaceAll("-", ""),
      label: "New field",
      type: "text",
      required: false,
    });
    draw();
  };
  $("#setup").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const d = Object.fromEntries(new FormData(e.target));
      d.database_hours = +d.database_hours;
      d.record_hours = +d.record_hours;
      d.fields = fields;
      await api("/api/session", { method: "POST", body: JSON.stringify(d) });
      await host();
    } catch (err) {
      notify(err);
    }
  };
}
$("#hostTab").onclick = () => {
  $("#host").hidden = false;
  $("#visitor").hidden = true;
  host().catch(notify);
};
$("#visitorTab").onclick = () => {
  clearHost();
  $("#host").hidden = true;
  $("#visitor").hidden = false;
  visitor().catch(notify);
};
$("#logout").onclick = () => {
  clearHost();
  $("#notice").textContent = "";
  host().catch(notify);
};
visitor().catch(notify);
setInterval(() => {
  if (document.hidden) return;
  if (
    !$("#host").hidden &&
    token &&
    $("#queue") &&
    !$("#queue").contains(document.activeElement)
  )
    host().catch(notify);
  else if (!$("#visitor").hidden) {
    const ticket = new URLSearchParams(location.search).get("ticket");
    if (ticket) showTicket(ticket);
  }
}, 5000);
