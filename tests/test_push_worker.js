// Run with node --test tests/test_push_worker.js. No browser or push network needed.
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const {test} = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");

const code = readFileSync(join(__dirname, "../pwa/sw.js"), "utf8");
const scope = "https://assistant.example.test/app/";

function worker(windows = [], caches) {
  const handlers = {};
  const seen = {shown: [], opened: [], closed: 0};
  const self = {
    addEventListener: (name, handler) => { handlers[name] = handler; },
    registration: {scope, showNotification: async (...args) => { seen.shown.push(args); }},
    clients: {matchAll: async () => windows, openWindow: async (url) => { seen.opened.push(url); },
      claim: async () => { seen.claimed = true; }},
    skipWaiting: async () => { seen.skippedWaiting = true; },
  };
  vm.runInNewContext(code, {self, URL, Request, caches});
  return {
    seen,
    dispatch(name, data) {
      let promise;
      handlers[name]({...data, waitUntil: task => { promise = task; }});
      return promise;
    },
    notification(data) {
      return {data, close: () => { seen.closed++; }};
    },
  };
}

test("install fetches the current send scripts and activation removes the previous shell", async () => {
  const opened = [], deleted = [], requests = [];
  const caches = {
    open: async name => { opened.push(name); return {addAll: async items => { requests.push(...items); }}; },
    keys: async () => ["assistant-shell-v8", ...opened, "other-app"],
    delete: async name => { deleted.push(name); },
  };
  const w = worker([], caches);
  await w.dispatch("install");
  assert.equal(opened.length, 1);
  assert.ok(opened[0].startsWith("assistant-shell-"));
  assert.notEqual(opened[0], "assistant-shell-v8");
  for (const script of ["app.js", "tabs.js"]) {
    assert.equal(requests.find(request => request.url === scope + script)?.cache, "reload");
  }
  assert.equal(w.seen.skippedWaiting, true);
  await w.dispatch("activate");
  assert.deepEqual(deleted, ["assistant-shell-v8"]);
  assert.equal(w.seen.claimed, true);
});

test("reminder push shows a generic notification and opens the exact reminder", async () => {
  const w = worker();
  await w.dispatch("push", {data: {json: () => ({reminder: "42", body: "private reminder text"})}});
  const [[title, options]] = w.seen.shown;
  assert.equal(title, "Assistant");
  assert.equal(options.body, "A reminder is due.");
  assert.equal(options.tag, "reminder-42");
  await w.dispatch("notificationclick", {notification: w.notification(options.data)});
  assert.equal(w.seen.closed, 1);
  assert.deepEqual(w.seen.opened, [scope + "#reminder=42"]);
});

test("click navigates and focuses an existing app window", async () => {
  let navigated, focused;
  const w = worker([{
    url: scope + "#today",
    navigate: async url => { navigated = url; return {focus: async () => { focused = true; }}; },
  }]);
  await w.dispatch("notificationclick", {notification: w.notification({reminder: "123"})});
  assert.equal(navigated, scope + "#reminder=123");
  assert.equal(focused, true);
  assert.deepEqual(w.seen.opened, []);
});

test("test and malformed pushes open the app root", async () => {
  const w = worker();
  await w.dispatch("push", {data: {json: () => ({test: true})}});
  assert.equal(w.seen.shown[0][1].body, "Notifications are working.");
  await w.dispatch("push", {data: {json: () => { throw new Error("invalid data"); }}});
  assert.equal(w.seen.shown[1][1].body, "Open Assistant.");
  await w.dispatch("notificationclick", {notification: w.notification(w.seen.shown[0][1].data)});
  await w.dispatch("notificationclick", {notification: w.notification({reminder: "../outside"})});
  assert.deepEqual(w.seen.opened, [scope, scope]);
});
