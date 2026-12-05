/* LINE Vault — Modular Settings 3-Tab Controller & Live OBS Batch Progress Pill */
(function initLineVaultSettingsTabsAndProgress() {
  "use strict";

  let activeTab = "sync";

  function classifySettingsChild(el) {
    if (!el || el.nodeType !== 1) return "sync";
    if (el.classList.contains("settings-tabs-bar")) return "always";
    const text = (el.textContent || "").trim();
    const html = el.innerHTML || "";
    if (
      html.includes("selectWhisperModel") ||
      html.includes("selectLlmMode") ||
      html.includes("inputGeminiApiKey") ||
      text.includes("離線語音轉繁中字幕") ||
      text.includes("AI 分析引擎") ||
      text.includes("Gemini 視覺")
    ) {
      return "ai";
    }
    if (
      html.includes("chkCloudMirrorEnabled") ||
      html.includes("btnOpenVaultFolder") ||
      html.includes("btnResetDemoData") ||
      html.includes("aboutVersion") ||
      text.includes("雲端鏡像") ||
      text.includes("關於 LINE Vault") ||
      text.includes("外部雲端")
    ) {
      return "cloud";
    }
    return "sync";
  }

  function applySettingsTab(tabKey) {
    activeTab = tabKey || "sync";
    const body = document.querySelector("#settingsModal .modal-body");
    if (!body) return;
    const bar = body.querySelector(".settings-tabs-bar");
    if (bar) {
      bar.querySelectorAll(".settings-tab-btn").forEach((btn) => {
        btn.classList.toggle("active", btn.getAttribute("data-settings-tab") === activeTab);
      });
    }
    Array.from(body.children).forEach((child) => {
      if (child.classList.contains("settings-tabs-bar")) return;
      const group = child.getAttribute("data-settings-group") || classifySettingsChild(child);
      child.setAttribute("data-settings-group", group);
      if (child.classList.contains("settings-divider")) {
        child.style.display = "none";
        return;
      }
      child.style.display = group === activeTab ? "" : "none";
    });
  }

  function initSettingsTabs() {
    const body = document.querySelector("#settingsModal .modal-body");
    if (!body || body.querySelector(".settings-tabs-bar")) return;
    const bar = document.createElement("div");
    bar.className = "settings-tabs-bar";
    bar.innerHTML = `
      <button type="button" class="settings-tab-btn active" data-settings-tab="sync">⚙️ 同步與媒體</button>
      <button type="button" class="settings-tab-btn" data-settings-tab="ai">🧠 AI 與語音</button>
      <button type="button" class="settings-tab-btn" data-settings-tab="cloud">☁️ 雲端與系統</button>
    `;
    bar.addEventListener("click", (e) => {
      const btn = e.target.closest(".settings-tab-btn");
      if (!btn) return;
      applySettingsTab(btn.getAttribute("data-settings-tab") || "sync");
    });
    body.insertBefore(bar, body.firstChild);
    applySettingsTab("sync");
  }

  function ensureObsProgressPill() {
    let pill = document.getElementById("obsProgressPill");
    if (pill) return pill;
    const actions = document.querySelector(".top-header .header-actions") || document.querySelector(".top-header");
    if (!actions) return null;
    pill = document.createElement("div");
    pill.id = "obsProgressPill";
    pill.className = "obs-progress-pill";
    pill.style.display = "none";
    pill.innerHTML = `
      <span id="obsProgressText">⬇️ 背景補齊原檔中...</span>
      <button type="button" id="btnCancelObsBatch" class="obs-progress-cancel" title="暫停背景批次下載">暫停</button>
    `;
    actions.insertBefore(pill, actions.firstChild);
    document.getElementById("btnCancelObsBatch").addEventListener("click", async () => {
      const btn = document.getElementById("btnCancelObsBatch");
      btn.disabled = true;
      btn.textContent = "停止中...";
      try {
        await fetch("/api/obs/cancel", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: "{}",
        });
      } catch (_err) {
        // ignore transient errors
      }
    });
    return pill;
  }

  function updateObsProgressUI(progress) {
    const pill = ensureObsProgressPill();
    if (!pill) return;
    if (!progress || !progress.running) {
      pill.style.display = "none";
      const btn = document.getElementById("btnCancelObsBatch");
      if (btn) {
        btn.disabled = false;
        btn.textContent = "暫停";
      }
      return;
    }
    const total = Number(progress.total || 0);
    const completed = Number(progress.completed || 0);
    const downloaded = Number(progress.downloaded || 0);
    const txt = document.getElementById("obsProgressText");
    if (txt) {
      txt.textContent = `⬇️ 背景補齊原檔：${completed}/${total}（已收 ${downloaded}）`;
    }
    pill.style.display = "inline-flex";
  }

  async function pollObsProgress() {
    try {
      const res = await fetch("/api/status");
      if (!res.ok) return;
      const data = await res.json();
      if (data && data.obs_progress) {
        updateObsProgressUI(data.obs_progress);
      }
    } catch (_err) {
      // ignore offline
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    initSettingsTabs();
    ensureObsProgressPill();
    setInterval(pollObsProgress, 3500);
  });

  window.LineVaultSettingsUI = {
    applyTab: applySettingsTab,
    updateObsProgress: updateObsProgressUI,
  };
})();
