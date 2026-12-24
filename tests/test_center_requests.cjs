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
    messagePage: null,
    loadOlderMessagesIfNearTop: () => {},
    renderMessages: x => { centerContent.innerHTML = x[0]; },
    renderMediaGrid: x => { centerContent.innerHTML = x[0]; },
    document: { createElement: () => ({}) },
    fetch: url => new Promise(resolve => pending.push({
      url, succeed: text => resolve({ok: true, json: async () => url.startsWith("/api/messages")
        ? { messages: [text], count: 1, total: 1, next_before: null } : [text]}),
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

function pagingHarness() {
  const pending = [];
  const toasts = [];
  const prepended = [];
  const centerContent = { scrollTop: 0, scrollHeight: 1000 };
  const context = vm.createContext({
    centerContent, centerRequestId: 1, encodeURIComponent,
    messagePage: { url: "/api/messages?paged=1&chat_id=A&", requestId: 1, loading: false, total: 500, shown: 200, nextBefore: { ts: 5, id: "m 5" } },
    prependMessages: rows => prepended.push(...rows),
    showToast: text => toasts.push(text),
    fetch: url => new Promise(resolve => pending.push({
      url,
      succeed: (messages, next_before) => resolve({ ok: true, json: async () => ({ messages, count: messages.length, total: null, next_before }) }),
      fail: () => resolve({ ok: false }),
    })),
  });
  vm.runInContext(["loadOlderMessagesIfNearTop", "loadOlderMessages"].map(appFunction).join("\n"), context);
  return { context, pending, prepended, toasts, centerContent };
}

test("a chat asks for its newest page instead of the whole history", () => {
  const { context, pending } = harness();
  context.loadCenterContent();
  assert.match(pending[0].url, /paged=1/);
  assert.doesNotMatch(pending[0].url, /limit=0/);
  context.loadCenterContent("old message");
  assert.match(pending[1].url, /include_id=old%20message/);
});

test("scrolling near the top loads each older page once and stops at the start", async () => {
  const { context, pending, prepended, centerContent } = pagingHarness();
  centerContent.scrollTop = 5000;
  context.loadOlderMessagesIfNearTop();
  assert.equal(pending.length, 0);
  centerContent.scrollTop = 100;
  const first = context.loadOlderMessagesIfNearTop();
  context.loadOlderMessagesIfNearTop();
  assert.equal(pending.length, 1, "a page already on its way must not be requested again");
  assert.match(pending[0].url, /before_ts=5&before_id=m%205/);
  pending[0].succeed(["m3", "m4"], null);
  await first;
  assert.deepEqual(prepended, ["m3", "m4"]);
  assert.equal(context.messagePage.shown, 202);
  await context.loadOlderMessagesIfNearTop();
  assert.equal(pending.length, 1);
});

test("an older page that arrives after switching chats is dropped", async () => {
  const { context, pending, prepended } = pagingHarness();
  const late = context.loadOlderMessages();
  context.centerRequestId = 2;
  pending[0].succeed(["from A"], null);
  await late;
  assert.deepEqual(prepended, []);
});

test("a failed older page is reported and can be retried", async () => {
  const { context, pending, prepended, toasts } = pagingHarness();
  const failed = context.loadOlderMessages();
  pending[0].fail();
  await failed;
  assert.equal(toasts.length, 1);
  const retry = context.loadOlderMessages();
  pending[1].succeed(["m4"], null);
  await retry;
  assert.deepEqual(prepended, ["m4"]);
});

function insightHarness() {
  const pending = [];
  let lastRendered = "";
  let lastErrorText = null;
  function makeEl(tag) {
    const el = { tag, className: "", textContent: "", children: [], appendChild(c) { this.children.push(c); } };
    return el;
  }
  const insightContainer = {
    innerHTML: "",
    replaceChildren(node) {
      lastErrorText = node.children.map(c => c.textContent).join(" | ");
      insightContainer.innerHTML = lastErrorText;
    },
  };
  const context = vm.createContext({
    insightContainer,
    insightRequestId: 0,
    currentLang: "zh-TW",
    encodeURIComponent,
    renderInsight: x => { lastRendered = x.summary; insightContainer.innerHTML = x.summary; },
    document: { createElement: makeEl },
    fetch: (url, opts) => new Promise((resolve, reject) => pending.push({
      url,
      opts,
      succeed: summary => resolve({ ok: true, status: 200, json: async () => ({ summary }) }),
      notFound: () => resolve({ ok: false, status: 404, json: async () => ({}) }),
      fail: () => resolve({ ok: false, status: 500 }),
      rejectWith: err => reject(err),
    })),
  });
  vm.runInContext(
    ["renderInsightLoadError", "loadChatInsight"].map(appFunction).join("\n"),
    context,
  );
  return { context, pending, pane: () => insightContainer.innerHTML, rendered: () => lastRendered, errorText: () => lastErrorText };
}

test("late insight response cannot replace the next chat and skips stale 404 analyze", async () => {
  const { context, pending, rendered } = insightHarness();
  const first = context.loadChatInsight("chatA");
  const second = context.loadChatInsight("chatB");
  assert.equal(pending.length, 2);
  pending[1].succeed("insight-B");
  await second;
  pending[0].notFound();
  await first;
  assert.equal(pending.length, 2, "stale 404 must not fire POST /api/analyze");
  assert.equal(rendered(), "insight-B");
});

test("current insight errors render via textContent without HTML interpolation", async () => {
  const { context, pending, errorText } = insightHarness();
  const req = context.loadChatInsight("chatA");
  pending[0].rejectWith(new Error("<img onerror=alert(1)>"));
  await req;
  assert.match(errorText(), /<img onerror=alert\(1\)>/);
});

test("endpoint locality check distinguishes loopback from remote hosts", () => {
  const fnSrc = appFunction("isEndpointLocalhost");
  const ctx = vm.createContext({ URL });
  vm.runInContext(fnSrc, ctx);
  assert.equal(ctx.isEndpointLocalhost("http://127.0.0.1:11434/v1"), true);
  assert.equal(ctx.isEndpointLocalhost("http://localhost:11434/v1"), true);
  assert.equal(ctx.isEndpointLocalhost("http://[::1]:11434/v1"), true);
  assert.equal(ctx.isEndpointLocalhost("https://api.openai.com/v1"), false);
});

test("startup sync banner keeps polling past 60 attempts and hides on completion", async () => {
  const fnSrc = appFunction("pollStartupSyncStatus");
  let bannerDisplay = "none";
  let bannerText = "";
  let scheduled = null;
  let chatsRefreshed = false;
  let toastMsg = "";
  const statuses = [
    { startup_sync: { state: "running" } },
    { startup_sync: { state: "done", messages_synced: 3, media_archived: 1 } },
  ];
  const ctx = vm.createContext({
    startupSyncHandled: false,
    startupSyncPollStartedAt: 0,
    startupSyncErrorCount: 0,
    currentLang: "zh-TW",
    currentChatId: null,
    chatsCache: [],
    Date,
    Math,
    String,
    globalSyncBanner: { style: { setProperty: (_k, v) => { bannerDisplay = v; } } },
    globalSyncBannerText: { set textContent(v) { bannerText = v; } },
    fetchStatus: async () => statuses.shift(),
    fetchChats: async () => { chatsRefreshed = true; },
    showToast: (m) => { toastMsg = m; },
    setTimeout: (fn) => { scheduled = fn; },
  });
  vm.runInContext(fnSrc, ctx);
  await ctx.pollStartupSyncStatus(65);
  assert.equal(bannerDisplay, "flex");
  assert.match(bannerText, /已耗時/);
  assert.equal(typeof scheduled, "function");
  await scheduled();
  assert.equal(bannerDisplay, "none");
  assert.equal(chatsRefreshed, true);
  assert.match(toastMsg, /新增 3 則訊息/);
});

test("built-in LINE reply modal defaults to safe draft staging and updates submit label on auto-send toggle", () => {
  const fnSync = appFunction("syncReplySubmitLabel");
  const fnKey = appFunction("makeReplyIdempotencyKey");
  const btn = { textContent: "" };
  const chk = { checked: false };
  const ctx = vm.createContext({
    btnSubmitLineReply: btn,
    chkLineReplyAutoSend: chk,
    Date,
    Math,
  });
  vm.runInContext(fnSync + "\n" + fnKey, ctx);
  ctx.syncReplySubmitLabel();
  assert.match(btn.textContent, /填入 LINE 輸入框/);
  chk.checked = true;
  ctx.syncReplySubmitLabel();
  assert.match(btn.textContent, /送出至 LINE/);
  const k1 = ctx.makeReplyIdempotencyKey();
  const k2 = ctx.makeReplyIdempotencyKey();
  assert.match(k1, /^rv_/);
  assert.notEqual(k1, k2);
});

test("DOM extension sanitizer preserves lineReplyModal and cached_pending help offers batch upgrade actions", () => {
  const fnPurge = appFunction("purgeInjectedExtensionNodes");
  const removed = [];
  const makeNode = (id) => ({
    id,
    tagName: "DIV",
    classList: { contains: () => false },
    remove() {
      removed.push(id);
    },
  });
  const children = [makeNode("lineReplyModal"), makeNode("conceptHelpModal"), makeNode("rogueExtNode")];
  const ctx = vm.createContext({
    document: { body: { children } },
    Array,
    Set,
  });
  vm.runInContext(fnPurge, ctx);
  ctx.purgeInjectedExtensionNodes();
  assert.deepEqual(removed, ["rogueExtNode"]);

  assert.match(app, /badge_tone:\s*"amber"/);
  assert.match(app, /data-concept-action="upgrade-now"/);
  assert.match(app, /data-concept-action="open-line"/);
  assert.doesNotMatch(app, /點擊照片放大/);
});

test("pending thumbnails/media within 30-day retention open directly in LINE while expired items stay local", () => {
  const fnRet = appFunction("isWithinLineRetention");
  const now = 1_800_000_000_000;
  const ctx = vm.createContext({
    LINE_RETENTION_WINDOW_MS: 30 * 86400 * 1000,
    Date: { now: () => now },
    Number,
  });
  vm.runInContext(fnRet, ctx);
  assert.equal(ctx.isWithinLineRetention(now - 5 * 86400 * 1000), true);
  assert.equal(ctx.isWithinLineRetention(now - 29 * 86400 * 1000), true);
  assert.equal(ctx.isWithinLineRetention(now - 31 * 86400 * 1000), false);
  assert.equal(ctx.isWithinLineRetention(0), false);
  assert.match(app, /js-open-line-media/);
  assert.match(app, /\/api\/line-desktop\/open-message/);
});

test("settings_tabs.js classifies real index.html settings blocks into all 3 non-empty tabs", () => {
  const fs = require("node:fs");
  const path = require("node:path");
  const tabsJs = fs.readFileSync(path.join(__dirname, "..", "line_vault", "static", "settings_tabs.js"), "utf8");
  const idxHtml = fs.readFileSync(path.join(__dirname, "..", "line_vault", "static", "index.html"), "utf8");
  // Extract classifySettingsChild function
  const start = tabsJs.indexOf("function classifySettingsChild(");
  assert.notEqual(start, -1);
  let depth = 0, bodyStart = tabsJs.indexOf("{", start), end = -1;
  for (let i = bodyStart; i < tabsJs.length; i++) {
    if (tabsJs[i] === "{") depth++;
    else if (tabsJs[i] === "}" && --depth === 0) { end = i + 1; break; }
  }
  const fnSrc = tabsJs.slice(start, end);
  const ctx = vm.createContext({});
  vm.runInContext(fnSrc, ctx);

  // Extract settingsModal modal-body HTML
  const smIdx = idxHtml.indexOf('id="settingsModal"');
  const mbStart = idxHtml.indexOf('<div class="modal-body">', smIdx);
  const hmIdx = idxHtml.indexOf('id="helpModal"', mbStart);
  const bodyHtml = idxHtml.slice(mbStart, hmIdx);

  // Check key real blocks from index.html map to sync, ai, and cloud
  const makeEl = (html, cls = "") => ({
    nodeType: 1,
    innerHTML: html,
    textContent: html.replace(/<[^>]+>/g, " "),
    classList: { contains: (c) => cls.split(" ").includes(c) },
  });
  assert.equal(ctx.classifySettingsChild(makeEl('id="chkObsAutoDownload"')), "sync");
  assert.equal(ctx.classifySettingsChild(makeEl('id="selectWhisperModel"')), "ai");
  assert.equal(ctx.classifySettingsChild(makeEl('id="selectLlmMode"')), "ai");
  assert.equal(ctx.classifySettingsChild(makeEl('id="inputGeminiApiKey"')), "ai");
  assert.equal(ctx.classifySettingsChild(makeEl('id="toggleCloudMirrorEnabled"')), "cloud");
  assert.equal(ctx.classifySettingsChild(makeEl('id="inputChatTxtFile"', "settings-import-section")), "cloud");
  assert.ok(bodyHtml.includes('id="toggleCloudMirrorEnabled"'));
  assert.ok(bodyHtml.includes('id="inputChatTxtFile"'));
});

test("v2.0.0 right-panel 3-tab redesign, click-to-jump, non-inline reply buttons, and OAuth AI script", () => {
  const fs = require("node:fs");
  const path = require("node:path");
  const idxHtml = fs.readFileSync(path.join(__dirname, "..", "line_vault", "static", "index.html"), "utf8");
  const aiJs = fs.readFileSync(path.join(__dirname, "..", "line_vault", "static", "ai_assistant.js"), "utf8");

  // Regression guard: never reintroduce broken inline onclick JSON.stringify quoting
  assert.doesNotMatch(app, /onclick="copySuggestedReply\(/);
  assert.doesNotMatch(app, /onclick="openLineReplyModal\(/);

  // Event-listener wired buttons + right-panel 3 mini-tabs + click-to-jump
  assert.match(app, /js-copy-reply/);
  assert.match(app, /js-stage-line-reply/);
  assert.match(app, /insight-tabs-bar/);
  assert.match(app, /function jumpToMessageInChat\(/);
  assert.match(app, /js-analyze-single-msg/);

  // index.html loads ai_assistant.js and ai_assistant.js wires OAuth + per-message modal
  assert.match(idxHtml, /\/ai_assistant\.js/);
  assert.match(aiJs, /\/api\/ai\/oauth\/openrouter\/start/);
  assert.match(aiJs, /\/api\/messages\/analyze/);

  // Regression guard: styles.css body > * extension blocker must never hide .lv-lightbox-overlay
  const css = fs.readFileSync(path.join(__dirname, "..", "line_vault", "static", "styles.css"), "utf8");
  assert.match(css, /:not\(\.lv-lightbox-overlay\)/);
});
