const $ = (s) => document.querySelector(s);
let token = "",
  session = null,
  fields = [],
  hostGeneration = 0,
  selectedSessionId = null,
  hostViewGeneration = 0,
  visitorOrigin = null;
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
  hostViewGeneration++;
  selectedSessionId = null;
  const previous = token;
  token = "";
  $("#hostContent").innerHTML = "";
  $("#logout").hidden = true;
  $("#notice").textContent = "";
  if (previous) revokeHost(previous);
}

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
      const error = Error(
        (path === "/api/register" || /^\/api\/sessions\/[^/]+\/register$/.test(path)) && r.status === 409 && data.detail === "Session changed"
          ? VisitorShared.sessionChangedMessage
          : typeof data.detail === "string"
          ? data.detail
          : "Check the form and try again.",
      );
      error.status = r.status;
      throw error;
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
  const sessionId = new URLSearchParams(location.search).get("session");
  const ticket = new URLSearchParams(location.search).get("ticket");
  if (ticket) return showTicket(ticket);
  if (sessionId === "") throw Error("Invalid session link.");
  session = await api(sessionId ? "/api/sessions/" + encodeURIComponent(sessionId) : "/api/session");
  $("#sessionTitle").textContent = session?.name || "Your visit starts here.";
  if (!session) {
    $("#visitorCard").textContent = "No active session.";
    return;
  }
  if (!session.accepting) {
    $("#visitorCard").textContent = "Registration is currently closed.";
    return;
  }
  const renderedSession = session;
  $("#visitorCard").innerHTML =
    VisitorShared.registration(renderedSession.fields, "host");
  $("#register").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const answers = VisitorShared.registrationAnswers(renderedSession, new FormData(e.target));
      const r = await api(sessionId ? "/api/sessions/" + encodeURIComponent(sessionId) + "/register" : "/api/register", {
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
  const view = ++hostViewGeneration;
  let sessions;
  let migrationNeeded = false;
  try {
    sessions = await api("/api/sessions");
    if (!Array.isArray(sessions)) throw Error("Invalid sessions response");
  } catch (error) {
    if (error.status !== 503 || error.message !== "Offline migration required") throw error;
    migrationNeeded = true;
    sessions = [];
  }
  if (generation !== hostGeneration || view !== hostViewGeneration) return;
  const legacySession = await api("/api/session");
  if (generation !== hostGeneration || view !== hostViewGeneration) return;
  const choices = [...(legacySession ? [{...legacySession, choice: "__legacy__", legacy: true}] : []),
    ...sessions.map(item => ({...item, choice: item.id, legacy: false}))];
  if (!choices.length) return setup(generation, migrationNeeded);
  if (!choices.some(item => item.choice === selectedSessionId)) selectedSessionId = choices[0].choice;
  const selected = choices.find(item => item.choice === selectedSessionId);
  session = selected;
  const base = selected.legacy ? "/api/session" : "/api/sessions/" + encodeURIComponent(selected.id);
  const rows = await api(selected.legacy ? "/api/registrations" : base + "/registrations");
  if (generation !== hostGeneration || view !== hostViewGeneration) return;
  let desks = null, deskMessage = "";
  if (!selected.legacy) {
    try {
      const result = await api(base + "/desks");
      if (!Array.isArray(result)) throw Error("Invalid desks response");
      desks = result;
    } catch (error) {
      if (generation !== hostGeneration || view !== hostViewGeneration) return;
      deskMessage = error.status === 409 ? "Service desks require a database upgrade." : "Service desks unavailable: " + error.message;
    }
  }
  if (generation !== hostGeneration || view !== hostViewGeneration) return;
  const config = await api("/api/host/visitor-config");
  if (generation !== hostGeneration || view !== hostViewGeneration) return;
  const visitorUrl = new URL("/", visitorOrigin || config.origin);
  if (!selected.legacy) visitorUrl.searchParams.set("session", selected.id);
  const statusOptions = r => {
    const transitions = {waiting: ["called"], called: ["waiting", "in_service"], in_service: ["completed"], completed: []};
    const statuses = selected.legacy ? ["waiting", "called", "completed"] : ["waiting", "called", "in_service", "completed"];
    return statuses.map(status => `<option ${desks !== null && status !== r.status && !(transitions[r.status] || []).includes(status) ? "disabled" : ""} ${r.status === status ? "selected" : ""}>${status}</option>`).join("");
  };
  const deskPanel = selected.legacy ? "" : desks === null ? `<div><p>${esc(deskMessage)}</p></div>` : `<section id="desks"><h3>Service desks</h3><form id="createDesk"><label>Desk name <input name="name" maxlength="120" required></label><button>Create desk</button></form>${desks.map(d => `<article><form data-desk-rename="${esc(d.id)}"><label>Desk name <input name="name" value="${esc(d.name)}" maxlength="120" required></label><button>Rename</button></form><span>${d.enabled ? "Enabled" : "Disabled"} · Waiting: ${rows.filter(r => r.desk_id === d.id && r.status === "waiting").length} · Called: ${rows.filter(r => r.desk_id === d.id && r.status === "called").length} · In service: ${rows.filter(r => r.desk_id === d.id && r.status === "in_service").length} · Completed: ${rows.filter(r => r.desk_id === d.id && r.status === "completed").length}</span> <button type="button" data-desk-toggle="${esc(d.id)}">${d.enabled ? "Disable" : "Enable"}</button> <button type="button" data-desk-next="${esc(d.id)}" ${d.enabled ? "" : "disabled"}>Call next</button></article>`).join("") || '<p class="muted">No desks yet.</p>'}</section>`;
  const assignment = r => desks === null ? "" : `<form data-assignment="${esc(r.ticket)}"><label>Desk for ${esc(Object.values(r.answers).join(" · ") || r.ticket.slice(0, 8))} <select name="desk_id" required><option value="">Choose a desk</option>${desks.filter(d => d.enabled || d.id === r.desk_id).map(d => `<option value="${esc(d.id)}" ${d.id === r.desk_id ? "selected" : ""}>${esc(d.name)}${d.enabled ? "" : " (disabled)"}</option>`).join("")}</select></label> <label>Priority <input type="number" name="priority" step="1" value="${esc(r.priority ?? 0)}" required></label> <button>Assign / transfer</button></form>`;
  $("#hostContent").innerHTML =
    `<div class="card"><label>Session <select id="sessionSelect">${choices.map((item) => `<option value="${esc(item.choice)}" ${item.choice === selected.choice ? "selected" : ""}>${esc(item.name)}${item.legacy ? " (legacy)" : ""}</option>`).join("")}</select></label> ${migrationNeeded ? "<p>Offline migration required for multiple sessions. The legacy session remains available.</p>" : '<button id="createSession">Create session</button>'}<p>Visitor listener origin (check address and port): <input id="visitorOrigin" type="url" value="${esc(visitorUrl.origin)}" aria-label="Visitor listener origin"></p><p>Visitor link: <a id="visitorLink" href="${esc(visitorUrl.href)}">${esc(visitorUrl.href)}</a></p></div><div class="stats"><div><b>${rows.length}</b><span>Registrations</span></div><div><b>${rows.filter((r) => r.status === "waiting").length}</b><span>Waiting</span></div><div><b>${rows.filter((r) => r.status === "completed").length}</b><span>Completed</span></div></div><div class="card"><div class="bar"><div><h2>${esc(session.name)}</h2><p class="muted">${session.accepting ? "Accepting registrations" : "Registration paused"} · Expires ${esc(new Date(session.expires * 1000).toLocaleString())}</p></div><div><button id="refreshHost">Refresh dashboard</button> <button id="toggle">${session.accepting ? "Pause" : "Resume"}</button> <button id="end" class="danger">End session</button></div></div>${deskPanel}<h3>Queue</h3><div id="queue">${rows.length ? rows.map((r) => `<article><div><strong>${esc(Object.values(r.answers).join(" · "))}</strong><small>${esc(r.status)} · ${esc(r.ticket.slice(0, 8))}</small></div>${assignment(r)}<select aria-label="Status for ${esc(Object.values(r.answers).join(" · ") || r.ticket.slice(0, 8))}" data-ticket="${esc(r.ticket)}">${statusOptions(r)}</select></article>`).join("") : '<p class="muted">No registrations yet.</p>'}</div></div>`;
  const stillCurrent = () => generation === hostGeneration && view === hostViewGeneration && selectedSessionId === selected.choice;
  const mutateDesk = async (path, method, body, focusKind, focusId) => {
    try {
      await api(path, {method, ...(body === undefined ? {} : {body: JSON.stringify(body)})});
      if (!stillCurrent()) return;
      await host();
      if (generation !== hostGeneration || view + 1 !== hostViewGeneration || selectedSessionId !== selected.choice) return;
      const target = focusKind === "create" ? $("#createDesk")?.querySelector("input") :
        [...document.querySelectorAll(`[data-${focusKind}]`)].find(el => el.dataset[focusKind.replace(/-([a-z])/g, (_, c) => c.toUpperCase())] === focusId);
      (target?.matches?.("form") ? target.querySelector("button") : target)?.focus();
    } catch (error) { if (stillCurrent()) notify(error); }
  };
  if (desks !== null) {
    $("#createDesk").onsubmit = e => { e.preventDefault(); const name = new FormData(e.target).get("name").trim(); if (name) return mutateDesk(base + "/desks", "POST", {name}, "create"); };
    document.querySelectorAll("[data-desk-rename]").forEach(el => el.onsubmit = e => { e.preventDefault(); const name = new FormData(el).get("name").trim(); if (name) return mutateDesk(base + "/desks/" + encodeURIComponent(el.dataset.deskRename), "PATCH", {name}, "desk-rename", el.dataset.deskRename); });
    document.querySelectorAll("[data-desk-toggle]").forEach(el => el.onclick = () => { const d = desks.find(item => String(item.id) === el.dataset.deskToggle); if (d) return mutateDesk(base + "/desks/" + encodeURIComponent(d.id), "PATCH", {enabled: !d.enabled}, "desk-toggle", String(d.id)); });
    document.querySelectorAll("[data-desk-next]").forEach(el => el.onclick = () => mutateDesk(base + "/desks/" + encodeURIComponent(el.dataset.deskNext) + "/call-next", "POST", undefined, "desk-next", el.dataset.deskNext));
    document.querySelectorAll("[data-assignment]").forEach(el => el.onsubmit = e => { e.preventDefault(); const data = new FormData(el), deskId = data.get("desk_id"), rawPriority = data.get("priority"), priority = Number(rawPriority); if (!deskId) { notify(Error("Choose a desk.")); return; } if (rawPriority === null || !String(rawPriority).trim() || !Number.isSafeInteger(priority)) { notify(Error("Priority must be a whole number.")); return; } return mutateDesk(base + "/registrations/" + encodeURIComponent(el.dataset.assignment) + "/assignment", "POST", {desk_id: deskId, priority}, "assignment", el.dataset.assignment); });
  }
  $("#visitorOrigin").onchange = (event) => {
    try {
      const url = new URL(event.target.value);
      if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || url.pathname !== "/" || url.search || url.hash) throw Error();
      visitorOrigin = url.origin;
      if (!selected.legacy) url.searchParams.set("session", selected.id);
      $("#visitorLink").href = url.href;
      $("#visitorLink").textContent = url.href;
      $("#notice").textContent = "";
    } catch (_) { $("#visitorLink").removeAttribute("href"); $("#visitorLink").textContent = "Invalid visitor origin"; $("#notice").textContent = "Enter a valid visitor origin, including its port."; }
  };
  $("#sessionSelect").onchange = async (event) => {
    selectedSessionId = event?.target?.value ?? $("#sessionSelect").value;
    $("#hostContent").innerHTML = "<p>Loading session…</p>";
    await host().catch(notify);
  };
  if (!migrationNeeded) $("#createSession").onclick = () => { hostViewGeneration++; setup(generation).catch(notify); };
  $("#refreshHost").onclick = () => host().catch(notify);
  $("#toggle").onclick = async () => {
    try {
      await api(base + "/accepting", {
        method: "POST",
        body: JSON.stringify({ accepting: !selected.accepting }),
      });
      await host();
    } catch (e) {
      notify(e);
    }
  };
  $("#end").onclick = async () => {
    if (confirm("End this session and delete its registrations?")) {
      try {
        await api(base, { method: "DELETE" });
        if (selectedSessionId === selected.choice) selectedSessionId = null;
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
          (selected.legacy ? "/api/registrations/" : base + "/registrations/") +
            encodeURIComponent(el.dataset.ticket) +
            "/status",
          { method: "POST", body: JSON.stringify({ status: el.value }) },
        );
        if (stillCurrent()) await host();
      } catch (e) {
        if (!stillCurrent()) return;
        el.value = previous;
        notify(e);
      }
    };
  });
}
async function setup(generation, migrationNeeded = false) {
  const view = hostViewGeneration;
  const templates = await api("/api/templates");
  if (generation !== hostGeneration || view !== hostViewGeneration) return;
  const templateFields = (id) =>
    (templates.find((t) => t.id === id)?.fields || []).map((f) => ({ ...f, ...(f.options ? {options: [...f.options]} : {}) }));
  fields = templateFields(templates[0]?.id);
  $("#hostContent").innerHTML =
    `<div class="card"><h2>Create a session</h2>${migrationNeeded ? "<p>Offline migration required for multiple sessions; you can continue using a legacy session.</p>" : ""}<form id="setup"><div class="grid"><label>Session name<input name="name" required maxlength="120" placeholder="e.g. Community open day"></label><label>Template<select name="template">${templates.map((t) => `<option value="${t.id}">${esc(t.name)}</option>`).join("")}</select></label><label>Session lifetime<select name="database_hours"><option value="24">24 hours</option><option value="48">48 hours</option><option value="72">72 hours</option><option value="168">1 week</option><option value="336">2 weeks</option></select></label><label>Record lifetime<select name="record_hours"><option value="24">24 hours</option><option value="72" selected>72 hours</option><option value="168">1 week</option><option value="336">2 weeks</option><option value="504">3 weeks</option></select></label></div><h3>Registration form</h3><p class="muted">Add and arrange the information you need. Only collect what is necessary.</p><div id="fields"></div><button type="button" id="add">+ Add field</button><hr><button class="primary">Start session →</button></form></div>`;
  const draw = () => {
    $("#fields").innerHTML = fields
      .map(
        (f, i) =>
          `<div class="builder"><input aria-label="Field label" data-i="${i}" data-key="label" value="${esc(f.label)}" maxlength="120" required><input aria-label="Field description" data-i="${i}" data-key="description" value="${esc(f.description || '')}" maxlength="500" placeholder="Optional description"><select aria-label="Field type" data-i="${i}" data-key="type">${["text", "textarea", "number", "date", "dropdown", "checkbox", "radio"].map((t) => `<option ${t === f.type ? "selected" : ""}>${t}</option>`).join("")}</select><label class="option"><input type="checkbox" data-i="${i}" data-key="required" ${f.required ? "checked" : ""}> Required</label>${["dropdown", "radio"].includes(f.type) ? `<input aria-label="Options separated by commas" data-i="${i}" data-key="options" value="${esc((f.options || []).join(", "))}" placeholder="Options, separated by commas" required>` : ""}<button type="button" aria-label="Move field ${i + 1}: ${esc(f.label)} up" data-move="${i}" data-dir="-1">↑</button><button type="button" aria-label="Move field ${i + 1}: ${esc(f.label)} down" data-move="${i}" data-dir="1">↓</button><button type="button" aria-label="Remove field ${i + 1}: ${esc(f.label)}" data-remove="${i}">×</button></div>`,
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
          if (k === "type") {
            draw();
            document.querySelector(`[data-i="${el.dataset.i}"][data-key="type"]`)?.focus();
          }
        }),
    );
    document.querySelectorAll("[data-remove]").forEach(
      (el) =>
        (el.onclick = () => {
          const i = +el.dataset.remove;
          fields.splice(i, 1);
          draw();
          (document.querySelector(`[data-i="${Math.min(i, fields.length - 1)}"][data-key="label"]`) || $("#add"))?.focus();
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
            document.querySelector(`[data-move="${j}"][data-dir="${el.dataset.dir}"]`)?.focus();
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
    document.querySelector(`[data-i="${fields.length - 1}"][data-key="label"]`)?.focus();
  };
  $("#setup").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const d = Object.fromEntries(new FormData(e.target));
      d.database_hours = +d.database_hours;
      d.record_hours = +d.record_hours;
      d.fields = fields;
      const created = await api(migrationNeeded ? "/api/session" : "/api/sessions", { method: "POST", body: JSON.stringify(d) });
      if (generation !== hostGeneration || view !== hostViewGeneration) return;
      selectedSessionId = migrationNeeded ? "__legacy__" : created.id;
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
    !$("#hostContent").contains(document.activeElement)
  )
    host().catch(notify);
  else if (!$("#visitor").hidden) {
    const ticket = new URLSearchParams(location.search).get("ticket");
    if (ticket) showTicket(ticket);
  }
}, 5000);
