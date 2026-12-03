const { readFileSync } = require("node:fs");
const { resolve } = require("node:path");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const { test } = require("node:test");

const app = readFileSync(process.env.LINE_VAULT_TEST_APP || resolve(__dirname, "../line_vault/static/app.js"), "utf8").replace(/\r\n/g, "\n");
function appFunction(name) {
  const pattern = new RegExp("  (?:async )?function " + name + "\\([^\\n]*?\\) \\{\\n[\\s\\S]*?\\n  \\}");
  const source = app.match(pattern);
  assert.ok(source, name);
  return source[0];
}
function harness() {
  const pending = [];
  const centerContent = { innerHTML: "", replaceChildren: x => { centerContent.innerHTML = x.textContent; } };
  const context = vm.createContext({
    centerContent, centerRequestId: 0, currentChatId: "A", activeTab: "messages",
    globalSearchQuery: "", dateFrom: "", dateTo: "",
    renderOnboardingGuide: () => { centerContent.innerHTML = "onboarding"; },
    renderMessages: x => { centerContent.innerHTML = x[0]; },
    renderMediaGrid: x => { centerContent.innerHTML = x[0]; },
    document: { createElement: () => ({}) },
    fetch: url => new Promise(resolve => pending.push({
      url, succeed: text => resolve({ok: true, json: async () => [text]}),
      fail: () => resolve({ok: false}),
    })),
  });
  vm.runInContext(["loadCenterContent", "loadMessages", "loadMedia", "renderCenterLoadError"]
    .filter(name => name !== "renderCenterLoadError" || app.includes("function renderCenterLoadError")).map(appFunction).join("\n"), context);
  return { context, pending, pane: () => centerContent.innerHTML };
}
for (const outcome of ["succeed", "fail"]) {
  test("late message " + outcome + " cannot replace the next chat", async () => {
    const { context, pending, pane } = harness();
    const first = context.loadCenterContent();
    assert.match(pending[0].url, /chat_id=A/);
    context.currentChatId = "B";
    const second = context.loadCenterContent();
    assert.match(pending[1].url, /chat_id=B/);
    pending[1].succeed("B");
    await second;
    pending[0][outcome]("A");
    await first;
    assert.equal(pane(), "B");
  });
}
test("same-chat refresh supersedes the older request, including bookmarks", async () => {
  const { context, pending, pane } = harness();
  context.activeTab = "bookmarks";
  const first = context.loadCenterContent();
  const second = context.loadCenterContent();
  assert.match(pending[1].url, /bookmarked=1/);
  pending[1].succeed("new");
  await second;
  pending[0].succeed("old");
  await first;
  assert.equal(pane(), "new");
});
test("switching tabs invalidates media failures", async () => {
  const { context, pending, pane } = harness();
  context.activeTab = "photos";
  const first = context.loadCenterContent();
  assert.match(pending[0].url, /media_type=image/);
  context.activeTab = "messages";
  const second = context.loadCenterContent();
  pending[1].succeed("messages");
  await second;
  pending[0].fail();
  await first;
  assert.equal(pane(), "messages");
});
test("returning to onboarding invalidates any pending request", async () => {
  const { context, pending, pane } = harness();
  const first = context.loadCenterContent();
  context.currentChatId = null;
  await context.loadCenterContent();
  pending[0].succeed("obsolete");
  await first;
  assert.equal(pane(), "onboarding");
});
test("current errors are shown; later refresh recovers", async () => {
  const { context, pending, pane } = harness();
  const first = context.loadCenterContent();
  pending[0].fail();
  await first;
  assert.match(pane(), /訊息讀取失敗/);
  const second = context.loadCenterContent();
  pending[1].succeed("recovered");
  await second;
  assert.equal(pane(), "recovered");
});
