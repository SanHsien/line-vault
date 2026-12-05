/* LINE Vault — OAuth & Local CLI AI Provider Hub + Per-Message AI Analysis Modal */
(function initLineVaultAiAssistant() {
  "use strict";

  let cachedProvidersData = null;

  async function fetchProviders() {
    try {
      const res = await fetch("/api/ai/providers");
      if (!res.ok) return null;
      cachedProvidersData = await res.json();
      renderSettingsOAuthCard();
      return cachedProvidersData;
    } catch (_err) {
      return null;
    }
  }

  function renderSettingsOAuthCard() {
    const body = document.querySelector("#settingsModal .modal-body");
    if (!body) return;
    let card = document.getElementById("lvOAuthAiCard");
    if (!card) {
      card = document.createElement("div");
      card.id = "lvOAuthAiCard";
      card.className = "settings-section-card";
      card.setAttribute("data-settings-group", "ai");
      const whisperCard = body.querySelector("#selectWhisperModel")?.closest(".settings-section-card");
      if (whisperCard) {
        body.insertBefore(card, whisperCard);
      } else {
        body.appendChild(card);
      }
    }
    const data = cachedProvidersData || { openrouter_connected: false, providers: [] };
    const orConn = Boolean(data.openrouter_connected);
    const cliHtml = (data.providers || [])
      .filter((p) => p.id.startsWith("cli_"))
      .map((p) => {
        const badgeCls = p.available ? "tag-green" : "tag-gray";
        const stTxt = p.available ? "✅ 已偵測（本機 OAuth）" : "未安裝";
        return `<span class="${badgeCls}" style="font-size:11px;padding:3px 8px;border-radius:999px;">${p.label.split(" (")[0]}：${stTxt}</span>`;
      })
      .join(" ");

    card.innerHTML = `
      <h4>🔐 AI OAuth 登入與多模型選擇（自由指定分析引擎）</h4>
      <div style="font-size:12px;color:var(--text-muted);margin-bottom:8px;line-height:1.5;">
        免手動複製 API Key！支援 <strong>OpenRouter OAuth 一鍵瀏覽器登入</strong>（可任選 Claude / GPT / Gemini / DeepSeek）與自動偵測本機已 OAuth 登入的 <strong>Claude / Codex / Gemini CLI</strong>。
      </div>
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;">
        <span class="${orConn ? "tag-green" : "tag-blue"}" style="font-size:12px;padding:4px 10px;border-radius:999px;">
          OpenRouter OAuth：${orConn ? "✅ 已授權連線（DPAPI 加密保存）" : "尚未授權"}
        </span>
        <button type="button" id="btnStartOpenRouterOAuth" class="btn btn-sm btn-accent">
          ${orConn ? "🔄 重新授權 OpenRouter" : "🔐 透過 OpenRouter OAuth 登入"}
        </button>
        ${orConn ? '<button type="button" id="btnDisconnectOpenRouter" class="btn btn-sm btn-outline">中斷授權</button>' : ""}
      </div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;">${cliHtml}</div>
    `;

    const btnLogin = document.getElementById("btnStartOpenRouterOAuth");
    if (btnLogin) {
      btnLogin.addEventListener("click", async () => {
        try {
          const r = await fetch("/api/ai/oauth/openrouter/start");
          const d = await r.json();
          if (d && d.auth_url) {
            window.open(d.auth_url, "lv_openrouter_oauth", "width=560,height=720");
          }
        } catch (_err) {
          // ignore
        }
      });
    }
    const btnDisc = document.getElementById("btnDisconnectOpenRouter");
    if (btnDisc) {
      btnDisc.addEventListener("click", async () => {
        await fetch("/api/ai/oauth/openrouter/disconnect", { method: "POST", body: "{}" });
        await fetchProviders();
      });
    }
  }

  function ensureSingleMsgModal() {
    let modal = document.getElementById("singleMsgAiModal");
    if (modal) return modal;
    modal = document.createElement("div");
    modal.id = "singleMsgAiModal";
    modal.className = "modal-overlay";
    modal.style.display = "none";
    modal.innerHTML = `
      <div class="modal-card" style="max-width:600px;">
        <div class="modal-header">
          <h3>🧠 單則訊息 AI 深度分析</h3>
          <button type="button" id="btnCloseSingleMsgAi" class="modal-close-btn">&times;</button>
        </div>
        <div class="modal-body">
          <div id="lvSingleMsgPreview" style="padding:10px 12px;border-radius:8px;background:var(--bg-card);border:1px solid var(--border-color);font-size:13px;line-height:1.5;margin-bottom:12px;max-height:120px;overflow-y:auto;"></div>
          <div class="settings-form-row" style="margin-bottom:10px;">
            <div class="settings-form-group" style="flex:1.4;margin-bottom:0;">
              <label style="font-size:12px;">選擇要使用的 AI 引擎：</label>
              <select id="lvSingleAiProvider" style="width:100%;padding:7px 10px;border-radius:6px;border:1px solid var(--border-color);background:var(--bg-card);color:var(--text-main);font-size:13px;"></select>
            </div>
            <div class="settings-form-group" style="flex:1;margin-bottom:0;" id="lvSingleAiModelWrap">
              <label style="font-size:12px;">模型：</label>
              <select id="lvSingleAiModel" style="width:100%;padding:7px 10px;border-radius:6px;border:1px solid var(--border-color);background:var(--bg-card);color:var(--text-main);font-size:13px;"></select>
            </div>
          </div>
          <div class="settings-form-group" style="margin-bottom:10px;">
            <label style="font-size:12px;">指定分析角度（選填，留空則進行綜合重點與回覆建議）：</label>
            <input type="text" id="lvSingleAiQuestion" placeholder="例如：這則報價有什麼風險？幫我擬一則委婉殺價回覆" />
          </div>
          <button type="button" id="btnRunSingleMsgAi" class="btn btn-primary" style="width:100%;justify-content:center;margin-bottom:12px;">
            ✨ 立即分析此則訊息
          </button>
          <div id="lvSingleAiResultBox" style="display:none;padding:12px;border-radius:8px;background:rgba(16,185,129,0.08);border:1px solid rgba(16,185,129,0.28);">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
              <strong style="font-size:13px;">📌 AI 分析結果</strong>
              <span id="lvSingleAiEngineBadge" class="engine-badge"></span>
            </div>
            <div id="lvSingleAiAnalysisText" style="font-size:13px;line-height:1.6;white-space:pre-wrap;margin-bottom:10px;"></div>
            <div id="lvSingleAiReplyWrap" style="display:none;padding-top:8px;border-top:1px solid var(--border-color);">
              <div style="font-size:12px;color:var(--text-muted);margin-bottom:4px;">💡 建議回覆草稿：</div>
              <div id="lvSingleAiReplyText" style="font-size:13px;line-height:1.5;margin-bottom:8px;white-space:pre-wrap;"></div>
              <div style="display:flex;gap:8px;flex-wrap:wrap;">
                <button type="button" id="btnSingleAiCopyReply" class="btn btn-sm btn-outline">📋 複製回覆</button>
                <button type="button" id="btnSingleAiStageLine" class="btn btn-sm btn-accent">✍️ 填入 LINE</button>
              </div>
            </div>
          </div>
        </div>
      </div>
    `;
    document.body.appendChild(modal);

    const closeFn = () => { modal.style.display = "none"; };
    document.getElementById("btnCloseSingleMsgAi").addEventListener("click", closeFn);
    modal.addEventListener("click", (e) => { if (e.target === modal) closeFn(); });

    const provSel = document.getElementById("lvSingleAiProvider");
    const modSel = document.getElementById("lvSingleAiModel");
    provSel.addEventListener("change", () => syncModelDropdown(provSel.value));

    let lastReplyText = "";
    document.getElementById("btnSingleAiCopyReply").addEventListener("click", () => {
      if (lastReplyText && typeof window.copySuggestedReply === "function") {
        window.copySuggestedReply(lastReplyText);
      }
    });
    document.getElementById("btnSingleAiStageLine").addEventListener("click", () => {
      if (lastReplyText && typeof window.lvOpenLineReplyWithText === "function") {
        closeFn();
        window.lvOpenLineReplyWithText(lastReplyText);
      }
    });

    document.getElementById("btnRunSingleMsgAi").addEventListener("click", async () => {
      const msgId = modal.getAttribute("data-target-msg-id") || "";
      if (!msgId) return;
      const btn = document.getElementById("btnRunSingleMsgAi");
      const resBox = document.getElementById("lvSingleAiResultBox");
      btn.disabled = true;
      btn.textContent = "⏳ AI 分析中...";
      try {
        const res = await fetch("/api/messages/analyze", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            message_id: msgId,
            provider: provSel.value,
            model: modSel.value || "",
            question: (document.getElementById("lvSingleAiQuestion").value || "").trim(),
          }),
        });
        const data = await res.json();
        resBox.style.display = "block";
        if (res.ok && data.success) {
          document.getElementById("lvSingleAiEngineBadge").textContent = data.engine_used || provSel.value;
          document.getElementById("lvSingleAiAnalysisText").textContent = data.analysis || "";
          lastReplyText = data.suggested_reply || "";
          const repWrap = document.getElementById("lvSingleAiReplyWrap");
          if (lastReplyText) {
            document.getElementById("lvSingleAiReplyText").textContent = lastReplyText;
            repWrap.style.display = "block";
          } else {
            repWrap.style.display = "none";
          }
        } else {
          document.getElementById("lvSingleAiEngineBadge").textContent = "error";
          document.getElementById("lvSingleAiAnalysisText").textContent = data.error || "分析失敗";
          document.getElementById("lvSingleAiReplyWrap").style.display = "none";
        }
      } catch (err) {
        resBox.style.display = "block";
        document.getElementById("lvSingleAiAnalysisText").textContent = "連線失敗：" + err.message;
      } finally {
        btn.disabled = false;
        btn.textContent = "✨ 立即分析此則訊息";
      }
    });

    return modal;
  }

  function syncModelDropdown(providerId) {
    const modSel = document.getElementById("lvSingleAiModel");
    const modWrap = document.getElementById("lvSingleAiModelWrap");
    if (!modSel || !cachedProvidersData) return;
    const found = (cachedProvidersData.providers || []).find((p) => p.id === providerId);
    const models = (found && found.models) ? found.models : ["default"];
    modSel.innerHTML = models.map((m) => `<option value="${m}">${m}</option>`).join("");
    if (modWrap) modWrap.style.display = models.length > 1 ? "" : "none";
  }

  async function openSingleMessageAnalyzer(msgId, previewText) {
    const data = (await fetchProviders()) || cachedProvidersData || { providers: [] };
    const modal = ensureSingleMsgModal();
    modal.setAttribute("data-target-msg-id", msgId);
    document.getElementById("lvSingleMsgPreview").textContent = previewText || msgId;
    document.getElementById("lvSingleAiResultBox").style.display = "none";

    const provSel = document.getElementById("lvSingleAiProvider");
    const provs = data.providers || [];
    provSel.innerHTML = provs
      .map((p) => `<option value="${p.id}" ${p.available ? "" : "disabled"}>${p.label}${p.available ? "" : "（未授權／未安裝）"}</option>`)
      .join("");
    const firstReady = provs.find((p) => p.available && p.id !== "local_rules") || provs.find((p) => p.available);
    if (firstReady) provSel.value = firstReady.id;
    syncModelDropdown(provSel.value);

    modal.style.display = "flex";
  }

  document.addEventListener("click", (e) => {
    const btn = e.target.closest(".js-analyze-single-msg");
    if (!btn) return;
    e.preventDefault();
    e.stopPropagation();
    const msgId = btn.getAttribute("data-msg-id") || "";
    const row = btn.closest(".message-row");
    const sender = row?.querySelector(".message-sender")?.textContent || "";
    const txt = row?.querySelector(".message-text")?.textContent || "";
    if (msgId) {
      openSingleMessageAnalyzer(msgId, `${sender ? sender + "：" : ""}${txt}`);
    }
  });

  window.addEventListener("message", (e) => {
    if (e.data && e.data.type === "lv_oauth_done") {
      fetchProviders();
    }
  });

  document.addEventListener("DOMContentLoaded", () => {
    fetchProviders();
  });
})();
