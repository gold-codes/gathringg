const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

for (const [script, title] of [
  ["visitor.js", "#title"],
  ["app.js", "#sessionTitle"],
]) {
  test(`${script} uses the same private-safe heading for reopened and newly issued tickets`, async () => {
    const elements = {};
    const element = (id) =>
      (elements[id] ||= {
        hidden: id === "#host" || id === "#logout",
        textContent: "",
        innerHTML: "",
      });
    const calls = [];
    const context = vm.createContext({
      document: {
        querySelector: element,
        querySelectorAll: () => [],
        hidden: false,
      },
      location: { search: "?ticket=abc" },
      URLSearchParams,
      setInterval: () => {},
      console,
      fetch: async (url) => {
        calls.push(url);
        return {
          ok: true,
          json: async () =>
            url === "/api/session"
              ? { name: "Fictional session" }
              : { status: "waiting", position: 1 },
        };
      },
    });
    vm.runInContext(fs.readFileSync(path.join(__dirname, "../gathringg/static/visitor-shared.js"), "utf8"), context);
    vm.runInContext(
      fs.readFileSync(
        path.join(__dirname, "../gathringg/static", script),
        "utf8",
      ),
      context,
    );
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(element(title).textContent, "Your ticket");
    element(title).textContent = "Fictional session";
    await vm.runInContext("showTicket('abc')", context);
    assert.equal(element(title).textContent, "Your ticket");
    assert.ok(!calls.some((url) => /registrations|host/.test(url)));
  });
}
