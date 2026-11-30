const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

function response(status, data = {}) {
  return { ok: status >= 200 && status < 300, status, json: async () => data };
}
function deferred() {
  let resolve, reject;
  const promise = new Promise((a, b) => {
    resolve = a;
    reject = b;
  });
  return { promise, resolve, reject };
}
function harness(fetch) {
  const elements = {};
  const element = (id) =>
    (elements[id] ||= {
      hidden: id === "#host" || id === "#logout",
      innerHTML: "",
      textContent: "",
      contains: () => false,
    });
  const context = vm.createContext({
    document: {
      querySelector: element,
      querySelectorAll: () => [],
      hidden: false,
    },
    fetch,
    location: { search: "" },
    URLSearchParams,
    setInterval: () => {},
    console,
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../gathringg/static/visitor-shared.js"), "utf8"), context);
  vm.runInContext(
    fs.readFileSync(path.join(__dirname, "../gathringg/static/app.js"), "utf8"),
    context,
  );
  return { context, element, run: (code) => vm.runInContext(code, context) };
}
const flush = () => new Promise((resolve) => setImmediate(resolve));

test("switching to visitor clears host errors and ignores delayed host errors", async () => {
  const pending = deferred();
  const h = harness((url) =>
    url === "/api/registrations"
      ? pending.promise
      : Promise.resolve(response(200, null)),
  );
  await flush();
  h.run("token = 'old'; document.querySelector('#host').hidden = false");
  h.element("#notice").textContent = "Old host error";
  const request = h.run("api('/api/registrations').catch(notify)");
  h.element("#visitorTab").onclick();
  assert.equal(h.element("#notice").textContent, "");
  pending.resolve(response(500, { detail: "Delayed host error" }));
  await request;
  assert.equal(h.element("#notice").textContent, "");
});

test("failed logout clears host state and warns revocation may have failed", async () => {
  const h = harness((url) =>
    url === "/api/host/logout"
      ? Promise.resolve(response(500))
      : Promise.resolve(response(200, null)),
  );
  await flush();
  h.run(
    "token = 'old'; document.querySelector('#hostContent').innerHTML = 'private'; document.querySelector('#logout').hidden = false",
  );
  h.element("#visitorTab").onclick();
  await flush();
  assert.equal(h.run("token"), "");
  assert.equal(h.element("#hostContent").innerHTML, "");
  assert.equal(h.element("#logout").hidden, true);
  assert.match(h.element("#notice").textContent, /revok|sign.out/i);
});

test("delayed old-token 403 does not clear new login", async () => {
  const pending = deferred();
  const h = harness((url) =>
    url === "/api/registrations"
      ? pending.promise
      : Promise.resolve(response(200, null)),
  );
  await flush();
  h.run("token = 'old'");
  const request = h.run("api('/api/registrations').catch(notify)");
  h.run(
    "clearHost(); token = 'new'; document.querySelector('#logout').hidden = false",
  );
  pending.resolve(response(403, { detail: "Forbidden" }));
  await request;
  assert.equal(h.run("token"), "new");
  assert.equal(h.element("#logout").hidden, false);
  assert.equal(h.element("#notice").textContent, "");
});

test("logout network rejection warns after immediately clearing local state", async () => {
  const pending = deferred();
  const h = harness((url) =>
    url === "/api/host/logout"
      ? pending.promise
      : Promise.resolve(response(200, null)),
  );
  await flush();
  h.run(
    "token = 'old'; document.querySelector('#hostContent').innerHTML = 'private'",
  );
  h.element("#logout").onclick();
  assert.equal(h.run("token"), "");
  assert.doesNotMatch(h.element("#hostContent").innerHTML, /private/);
  pending.reject(new Error("offline"));
  await flush();
  assert.match(h.element("#notice").textContent, /may still be valid/i);
});

test("a current-token 403 signs out but a successful logout does not warn", async () => {
  const h = harness((url) =>
    url === "/api/registrations"
      ? Promise.resolve(response(403, { detail: "Forbidden" }))
      : Promise.resolve(response(200, null)),
  );
  await flush();
  h.run("token = 'current'; document.querySelector('#logout').hidden = false");
  await h.run("api('/api/registrations').catch(notify)");
  await flush();
  assert.equal(h.run("token"), "");
  assert.equal(h.element("#logout").hidden, true);
  assert.equal(h.element("#notice").textContent, "Forbidden");
});
