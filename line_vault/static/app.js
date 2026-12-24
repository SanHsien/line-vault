/**
 * LINE Vault - Front-end Application Logic
 */

document.addEventListener("DOMContentLoaded", () => {
  // Internationalization Dictionary
  const I18N = {
    "zh-TW": {
      langLabel: "English",
      subtitle: "Windows 11 本地對話與防過期媒體管理中心",
      kpiMonitored: "監控聊天室",
      kpiArchived: "永久保存媒體",
      kpiAction: "待辦追蹤",
      btnAbout: "關於",
      btnHelp: "使用說明",
      btnSettings: "金庫與同步設定",
      btnManualSync: "同步 LINE 訊息",
      btnAnalyzeAll: "重新分析全部",
      btnSeedDemo: "載入範例資料",
      btnClearDemo: "清除範例",
      deleteChat: "刪除聊天室",
      chatListTitle: "聊天室清單",
      filterAll: "全部",
      filterMonitored: "監控中",
      filterGroup: "群組",
      filterDirect: "個人",
      filterCommunity: "社群",
      filterChatPlaceholder: "過濾聊天室名稱...",
      globalSearchPlaceholder: "搜尋所有對話紀錄、相片、影片與文件檔案...",
      exportReport: "匯出報告",
      autoMonitor: "自動監控 & 防過期備份",
      tabMessages: "對話紀錄",
      tabBookmarks: "收藏訊息",
      tabPhotos: "相片牆",
      tabVideos: "影片庫",
      tabFiles: "檔案櫃",
      dateFrom: "從：",
      dateTo: "至：",
      btnFilter: "篩選",
      btnReset: "重設",
      insightTitle: "AI 智慧分析與行動建議",
      btnRefresh: "🔄 重新分析",
      noChatSelected: "請選擇聊天室",
      noChatSelectedSub: "尚未選擇",
      bookmarkAdded: "已加入訊息收藏！",
      bookmarkRemoved: "已取消訊息收藏",
      actionDone: "待辦事項已標記為完成！",
      actionUndone: "待辦事項已標記為未完成",
      importSuccess: "對話紀錄匯入成功！",
      exportSuccess: "報告已開始下載！",
      txtImportTitle: "📄 匯入 LINE 文字對話紀錄 (.txt)：",
      txtSelectFile: "選擇 .txt 檔案",
      txtStartImport: "開始解析匯入",
      noFileSelected: "未選擇任何檔案",
    },
    "en": {
      langLabel: "繁體中文",
      subtitle: "Windows 11 Local Chat & Anti-Expiration Media Vault",
      kpiMonitored: "Monitored Chats",
      kpiArchived: "Vaulted Media",
      kpiAction: "Action Items",
      btnAbout: "About",
      btnHelp: "Quick Guide",
      btnSettings: "Settings & Sync",
      btnManualSync: "Sync LINE Chats",
      btnAnalyzeAll: "Re-analyze All",
      btnSeedDemo: "Load Demo Data",
      btnClearDemo: "Clear Demo",
      deleteChat: "Delete Chat",
      chatListTitle: "Chats",
      filterAll: "All",
      filterMonitored: "Monitored",
      filterGroup: "Groups",
      filterDirect: "Direct",
      filterCommunity: "Community",
      filterChatPlaceholder: "Filter chat name...",
      globalSearchPlaceholder: "Search messages, photos, videos, and documents...",
      exportReport: "Export Report",
      autoMonitor: "Auto Monitor & Vault",
      tabMessages: "Messages",
      tabBookmarks: "Bookmarks",
      tabPhotos: "Photos",
      tabVideos: "Videos",
      tabFiles: "Files",
      dateFrom: "From:",
      dateTo: "To:",
      btnFilter: "Filter",
      btnReset: "Reset",
      insightTitle: "AI Insights & Action Plan",
      btnRefresh: "🔄 Re-analyze",
      noChatSelected: "Please select a chat",
      noChatSelectedSub: "Not selected",
      bookmarkAdded: "Message added to bookmarks!",
      bookmarkRemoved: "Message removed from bookmarks",
      actionDone: "Action item marked as completed!",
      actionUndone: "Action item marked as pending",
      importSuccess: "Chat history imported successfully!",
      exportSuccess: "Report download started!",
      txtImportTitle: "📄 Import LINE Chat Export (.txt):",
      txtSelectFile: "Select .txt file",
      txtStartImport: "Start Import",
      noFileSelected: "No file selected",
    }
  };

  let currentLang = localStorage.getItem("line_vault_lang") || "zh-TW";
  function t(key) {
    return (I18N[currentLang] && I18N[currentLang][key]) || (I18N["zh-TW"] && I18N["zh-TW"][key]) || key;
  }

  // State
  let currentChatId = null;
  let centerRequestId = 0;
  // Paging state of the message list on screen; replaced as a whole by every fresh load.
  let messagePage = null;
  let insightRequestId = 0;
  let currentChat = null;
  let activeTab = "messages";
  let chatFilter = "all";
  let chatSearchQuery = "";
  let globalSearchQuery = "";
  let dateFrom = "";
  let dateTo = "";
  let chatsCache = [];
  let hasGeminiApiKey = false;
  let pendingGeminiMediaId = null;

  // DOM Elements
  const btnOpenAbout = document.getElementById("btnOpenAbout");
  const txtBtnAbout = document.getElementById("txtBtnAbout");
  const aboutModal = document.getElementById("aboutModal");
  const btnCloseAbout = document.getElementById("btnCloseAbout");
  const aboutVersion = document.getElementById("aboutVersion");
  const aboutAuthor = document.getElementById("aboutAuthor");
  const aboutLicense = document.getElementById("aboutLicense");
  const aboutRepoLink = document.getElementById("aboutRepoLink");
  const updateStatusBox = document.getElementById("updateStatusBox");
  const btnCheckUpdate = document.getElementById("btnCheckUpdate");
  const btnDownloadUpdate = document.getElementById("btnDownloadUpdate");

  const btnOpenHelp = document.getElementById("btnOpenHelp");
  const txtBtnHelp = document.getElementById("txtBtnHelp");
  const helpModal = document.getElementById("helpModal");
  const btnCloseHelp = document.getElementById("btnCloseHelp");
  const btnHelpSeedDemo = document.getElementById("btnHelpSeedDemo");
  const btnHelpOpenSettings = document.getElementById("btnHelpOpenSettings");

  const btnThemeToggle = document.getElementById("btnThemeToggle");
  const themeToggleIcon = document.getElementById("themeToggleIcon");
  const themeToggleLabel = document.getElementById("themeToggleLabel");
  const themeOptBtns = document.querySelectorAll(".theme-opt-btn");

  const btnLangToggle = document.getElementById("btnLangToggle");
  const langToggleLabel = document.getElementById("langToggleLabel");
  const i18nSubtitle = document.getElementById("i18nSubtitle");
  const txtBtnSettings = document.getElementById("txtBtnSettings");
  const txtBtnAnalyzeAll = document.getElementById("txtBtnAnalyzeAll");
  const txtBtnSeedDemo = document.getElementById("txtBtnSeedDemo");
  const txtBtnClearDemo = document.getElementById("txtBtnClearDemo");
  const btnClearDemo = document.getElementById("btnClearDemo");
  const txtExportReport = document.getElementById("txtExportReport");
  const btnExportReport = document.getElementById("btnExportReport");
  const btnOpenInLine = document.getElementById("btnOpenInLine");
  const btnUpgradeOriginals = document.getElementById("btnUpgradeOriginals");
  const btnComposeLineReply = document.getElementById("btnComposeLineReply");
  const lineReplyModal = document.getElementById("lineReplyModal");
  const btnCloseLineReplyModal = document.getElementById("btnCloseLineReplyModal");
  const btnCancelLineReply = document.getElementById("btnCancelLineReply");
  const btnSubmitLineReply = document.getElementById("btnSubmitLineReply");
  const lineReplyTargetChatName = document.getElementById("lineReplyTargetChatName");
  const inputLineReplyText = document.getElementById("inputLineReplyText");
  const chkLineReplyAutoSend = document.getElementById("chkLineReplyAutoSend");
  const btnDeleteChat = document.getElementById("btnDeleteChat");
  const txtDeleteChat = document.getElementById("txtDeleteChat");
  const txtAutoMonitor = document.getElementById("txtAutoMonitor");

  const tabMessagesTxt = document.getElementById("tabMessagesTxt");
  const tabBookmarksTxt = document.getElementById("tabBookmarksTxt");
  const tabPhotosTxt = document.getElementById("tabPhotosTxt");
  const tabVideosTxt = document.getElementById("tabVideosTxt");
  const tabFilesTxt = document.getElementById("tabFilesTxt");

  const kpiMonitoredChats = document.getElementById("kpiMonitoredChats");
  const kpiArchivedMedia = document.getElementById("kpiArchivedMedia");
  const kpiActionItems = document.getElementById("kpiActionItems");
  const globalSearchInput = document.getElementById("globalSearchInput");
  const globalSearchClear = document.getElementById("globalSearchClear");
  const btnAnalyzeAll = document.getElementById("btnAnalyzeAll");
  const txtBtnManualSync = document.getElementById("txtBtnManualSync");
  const btnManualSync = document.getElementById("btnManualSync");
  const btnSeedDemo = document.getElementById("btnSeedDemo");
  const btnRefreshAnalysis = document.getElementById("btnRefreshAnalysis");
  const btnOpenSettings = document.getElementById("btnOpenSettings");

  // Settings Modal Elements
  const settingsModal = document.getElementById("settingsModal");
  const btnCloseSettings = document.getElementById("btnCloseSettings");
  const settingsVaultDir = document.getElementById("settingsVaultDir");
  const settingsFts5 = document.getElementById("settingsFts5");
  const settingsLineStatus = document.getElementById("settingsLineStatus");
  const inputLineDataDir = document.getElementById("inputLineDataDir");
  const inputMediaStorageDir = document.getElementById("inputMediaStorageDir");
  const btnPickMediaDir = document.getElementById("btnPickMediaDir");
  const inputLineDownloadDir = document.getElementById("inputLineDownloadDir");
  const btnPickDownloadDir = document.getElementById("btnPickDownloadDir");
  const selectMediaSubfolderMode = document.getElementById("selectMediaSubfolderMode");
  const btnMigrateMediaLayout = document.getElementById("btnMigrateMediaLayout");
  const chkAutoStickers = document.getElementById("chkAutoStickers");
  const chkAutoImages = document.getElementById("chkAutoImages");
  const chkAutoVideos = document.getElementById("chkAutoVideos");
  const chkAutoFiles = document.getElementById("chkAutoFiles");
  const inputTargetChatName = document.getElementById("inputTargetChatName");
  const btnModalSyncMcp = document.getElementById("btnModalSyncMcp");
  const btnModalScanLine = document.getElementById("btnModalScanLine");
  const toggleAutoSyncOnStartup = document.getElementById("toggleAutoSyncOnStartup");
  const toggleAutoUpdate = document.getElementById("toggleAutoUpdate");
  const inputAutoUpdateInterval = document.getElementById("inputAutoUpdateInterval");

  // Optional Whisper STT / Custom LLM / Gemini Extractor / Cloud Mirror DOM Elements
  const selectWhisperModel = document.getElementById("selectWhisperModel");
  const btnDownloadWhisperModel = document.getElementById("btnDownloadWhisperModel");
  const whisperModelStatusText = document.getElementById("whisperModelStatusText");
  const selectLlmMode = document.getElementById("selectLlmMode");
  const customLlmFieldsWrap = document.getElementById("customLlmFieldsWrap");
  const inputLlmEndpoint = document.getElementById("inputLlmEndpoint");
  const inputLlmModel = document.getElementById("inputLlmModel");
  const inputLlmApiKey = document.getElementById("inputLlmApiKey");
  const btnClearLlmKey = document.getElementById("btnClearLlmKey");
  const llmEgressWarningBox = document.getElementById("llmEgressWarningBox");
  const chkLlmEgressConfirmed = document.getElementById("chkLlmEgressConfirmed");
  const btnSaveAiLlmSettings = document.getElementById("btnSaveAiLlmSettings");
  const geminiKeyStatusBadge = document.getElementById("geminiKeyStatusBadge");
  const inputGeminiApiKey = document.getElementById("inputGeminiApiKey");
  const btnClearGeminiKey = document.getElementById("btnClearGeminiKey");
  const inputGeminiModel = document.getElementById("inputGeminiModel");
  const btnSaveGeminiSettings = document.getElementById("btnSaveGeminiSettings");
  const toggleCloudMirrorEnabled = document.getElementById("toggleCloudMirrorEnabled");
  const selectCloudMirrorMode = document.getElementById("selectCloudMirrorMode");
  const inputCloudMirrorEndpoint = document.getElementById("inputCloudMirrorEndpoint");
  const inputCloudMirrorRange = document.getElementById("inputCloudMirrorRange");
  const inputCloudMirrorToken = document.getElementById("inputCloudMirrorToken");
  const btnClearCloudToken = document.getElementById("btnClearCloudToken");
  const btnSaveCloudMirrorSettings = document.getElementById("btnSaveCloudMirrorSettings");
  const btnPreviewCloudMirror = document.getElementById("btnPreviewCloudMirror");
  const btnSyncCloudMirror = document.getElementById("btnSyncCloudMirror");
  const cloudMirrorStatusBox = document.getElementById("cloudMirrorStatusBox");
  const geminiConfirmModal = document.getElementById("geminiConfirmModal");
  const btnCloseGeminiModal = document.getElementById("btnCloseGeminiModal");
  const geminiConfirmPreviewBody = document.getElementById("geminiConfirmPreviewBody");
  const inputGeminiUserNote = document.getElementById("inputGeminiUserNote");
  const chkGeminiUploadConsent = document.getElementById("chkGeminiUploadConsent");
  const btnCancelGeminiExtract = document.getElementById("btnCancelGeminiExtract");
  const btnConfirmGeminiExtract = document.getElementById("btnConfirmGeminiExtract");

  // GUI Chat History Import Elements
  const txtImportSectionTitle = document.getElementById("txtImportSectionTitle");
  // Live Timer & Status Progress Elements
  const globalSyncBanner = document.getElementById("globalSyncBanner");
  const globalSyncBannerText = document.getElementById("globalSyncBannerText");
  const globalSyncBannerBadge = document.getElementById("globalSyncBannerBadge");
  const syncModalTimerNotice = document.getElementById("syncModalTimerNotice");
  const syncModalTimerText = document.getElementById("syncModalTimerText");
  const importTimerNotice = document.getElementById("importTimerNotice");
  const importTimerText = document.getElementById("importTimerText");

  function createProgressTimer(onTick) {
    const startTs = Date.now();
    let currentFormatted = "00:00";
    onTick(currentFormatted, 0);
    const timerId = setInterval(() => {
      const elapsedSec = Math.floor((Date.now() - startTs) / 1000);
      const mm = String(Math.floor(elapsedSec / 60)).padStart(2, "0");
      const ss = String(elapsedSec % 60).padStart(2, "0");
      currentFormatted = `${mm}:${ss}`;
      onTick(currentFormatted, elapsedSec);
    }, 1000);

    return {
      stop: () => {
        clearInterval(timerId);
        return currentFormatted;
      },
    };
  }

  const inputImportChatName = document.getElementById("inputImportChatName");
  const inputChatTxtFile = document.getElementById("inputChatTxtFile");
  const btnTriggerFileSelect = document.getElementById("btnTriggerFileSelect");
  const txtBtnSelectFile = document.getElementById("txtBtnSelectFile");
  const importFileStatus = document.getElementById("importFileStatus");
  const btnImportTxt = document.getElementById("btnImportTxt");
  const txtBtnStartImport = document.getElementById("txtBtnStartImport");

  const chatListContainer = document.getElementById("chatListContainer");
  const chatCountBadge = document.getElementById("chatCountBadge");
  const chatSearchInput = document.getElementById("chatSearchInput");
  const filterTabs = document.querySelectorAll(".pane-left .filter-tab");

  const activeChatAvatar = document.getElementById("activeChatAvatar");
  const activeChatTitle = document.getElementById("activeChatTitle");
  const activeChatSubtitle = document.getElementById("activeChatSubtitle");
  const centerMonitorToggle = document.getElementById("centerMonitorToggle");
  const viewTabs = document.querySelectorAll(".view-tab");

  const dateFilterFrom = document.getElementById("dateFilterFrom");
  const dateFilterTo = document.getElementById("dateFilterTo");
  const btnApplyDateFilter = document.getElementById("btnApplyDateFilter");
  const btnResetFilter = document.getElementById("btnResetFilter");
  const filterStatusText = document.getElementById("filterStatusText");
  const centerContent = document.getElementById("centerContent");

  const urgencyBadge = document.getElementById("urgencyBadge");
  const insightContainer = document.getElementById("insightContainer");
  const toastContainer = document.getElementById("toastContainer");

  function updateLanguageUI() {
    if (langToggleLabel) langToggleLabel.textContent = t("langLabel");
    if (i18nSubtitle) i18nSubtitle.textContent = t("subtitle");
    if (txtBtnAbout) txtBtnAbout.textContent = t("btnAbout");
    if (txtBtnHelp) txtBtnHelp.textContent = t("btnHelp");
    if (txtBtnSettings) txtBtnSettings.textContent = t("btnSettings");
    if (txtBtnManualSync) txtBtnManualSync.textContent = t("btnManualSync");
    if (txtBtnAnalyzeAll) txtBtnAnalyzeAll.textContent = t("btnAnalyzeAll");
    if (txtBtnSeedDemo) txtBtnSeedDemo.textContent = t("btnSeedDemo");
    if (txtBtnClearDemo) txtBtnClearDemo.textContent = t("btnClearDemo");
    if (txtExportReport) txtExportReport.textContent = t("exportReport");
    if (txtDeleteChat) txtDeleteChat.textContent = t("deleteChat");
    if (txtAutoMonitor) txtAutoMonitor.textContent = t("autoMonitor");

    if (tabMessagesTxt) tabMessagesTxt.textContent = t("tabMessages");
    if (tabBookmarksTxt) tabBookmarksTxt.textContent = t("tabBookmarks");
    if (tabPhotosTxt) tabPhotosTxt.textContent = t("tabPhotos");
    if (tabVideosTxt) tabVideosTxt.textContent = t("tabVideos");
    if (tabFilesTxt) tabFilesTxt.textContent = t("tabFiles");

    if (globalSearchInput) globalSearchInput.placeholder = t("globalSearchPlaceholder");
    if (chatSearchInput) chatSearchInput.placeholder = t("filterChatPlaceholder");

    if (txtImportSectionTitle) txtImportSectionTitle.textContent = t("txtImportTitle");
    if (txtBtnSelectFile) txtBtnSelectFile.textContent = t("txtSelectFile");
    if (txtBtnStartImport) txtBtnStartImport.textContent = t("txtStartImport");
  }

  // Utilities
  function showToast(message, icon = "✅") {
    const toast = document.createElement("div");
    toast.className = "toast";
    toast.innerHTML = `<span>${icon}</span><span>${message}</span>`;
    toastContainer.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = "0";
      toast.style.transform = "translateY(10px)";
      setTimeout(() => toast.remove(), 250);
    }, 2800);
  }

  function formatBytes(bytes) {
    if (!bytes || bytes === 0) return "0 B";
    const k = 1024;
    const sizes = ["B", "KB", "MB", "GB"];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + " " + sizes[i];
  }

  function formatTime(timestampMs) {
    if (!timestampMs) return "";
    const date = new Date(timestampMs);
    const m = (date.getMonth() + 1).toString().padStart(2, "0");
    const d = date.getDate().toString().padStart(2, "0");
    const h = date.getHours().toString().padStart(2, "0");
    const min = date.getMinutes().toString().padStart(2, "0");
    return `${m}/${d} ${h}:${min}`;
  }

  function highlightText(text, keyword) {
    if (!text) return "";
    if (!keyword) return escapeHtml(text);
    const escapedK = keyword.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const regex = new RegExp(`(${escapedK})`, "gi");
    return escapeHtml(text).replace(regex, '<mark style="background:#fef08a;color:#1e293b;padding:0 2px;border-radius:2px;">$1</mark>');
  }

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text;
    return div.innerHTML;
  }

  // Copy to clipboard
  window.copySuggestedReply = function(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => {
        showToast("已複製回覆草稿至剪貼簿！", "📋");
      }).catch(() => fallbackCopy(text));
    } else {
      fallbackCopy(text);
    }
  };

  function fallbackCopy(text) {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand("copy");
      showToast("已複製回覆草稿！", "📋");
    } catch (e) {
      showToast("複製失敗，請手動選取複製", "⚠️");
    }
    document.body.removeChild(ta);
  }

  // API Calls
  let startupSyncHandled = false;
  let startupSyncPollStartedAt = 0;
  let startupSyncErrorCount = 0;

  async function fetchStatus() {
    try {
      const res = await fetch("/api/status");
      if (!res.ok) return null;
      const data = await res.json();
      const stats = data.stats || {};
      hasGeminiApiKey = Boolean(data.has_gemini_api_key);
      kpiMonitoredChats.textContent = stats.monitored_chats || 0;
      kpiArchivedMedia.textContent = stats.archived_media_count || 0;
      kpiActionItems.textContent = stats.action_items_count || 0;
      const mainVersionBadge = document.getElementById("mainAppVersionBadge");
      if (mainVersionBadge && data.version) {
        mainVersionBadge.textContent = `v${data.version}`;
      }
      if (
        startupSyncPollStartedAt > 0 &&
        data.startup_sync &&
        data.startup_sync.state !== "running" &&
        globalSyncBanner
      ) {
        globalSyncBanner.style.setProperty("display", "none", "important");
      }
      return data;
    } catch (err) {
      console.error("fetchStatus error", err);
      return null;
    }
  }

  async function pollStartupSyncStatus(attempt = 0) {
    if (startupSyncHandled) return;
    if (startupSyncPollStartedAt === 0) startupSyncPollStartedAt = Date.now();
    const data = await fetchStatus();
    if (!data || !data.startup_sync) {
      startupSyncErrorCount += 1;
      if (startupSyncErrorCount >= 3) {
        startupSyncHandled = true;
        if (globalSyncBanner) globalSyncBanner.style.setProperty("display", "none", "important");
        return;
      }
      setTimeout(() => pollStartupSyncStatus(attempt + 1), 2000);
      return;
    }
    startupSyncErrorCount = 0;
    const ss = data.startup_sync;
    if (ss.state === "running") {
      const elapsedSec = Math.max(0, Math.floor((Date.now() - startupSyncPollStartedAt) / 1000));
      const mm = String(Math.floor(elapsedSec / 60)).padStart(2, "0");
      const ssTxt = String(elapsedSec % 60).padStart(2, "0");
      if (globalSyncBanner) globalSyncBanner.style.setProperty("display", "flex", "important");
      if (globalSyncBannerText) {
        globalSyncBannerText.textContent = currentLang === "en"
          ? `Auto-syncing new LINE messages since last sync... Elapsed ${mm}:${ssTxt}`
          : `開啟自動增量同步中（僅同步上次之後的新增 LINE 訊息）... 已耗時 ${mm}:${ssTxt}`;
      }
      setTimeout(() => pollStartupSyncStatus(attempt + 1), 2000);
      return;
    }
    startupSyncHandled = true;
    if (globalSyncBanner) globalSyncBanner.style.setProperty("display", "none", "important");
    if (ss.state === "error") {
      showToast(`開啟自動同步未完成: ${ss.error || "未知錯誤"}`, "⚠️");
      return;
    }
    if (ss.state === "done" && (ss.messages_synced > 0 || ss.media_archived > 0)) {
      showToast(
        currentLang === "en"
          ? `Startup sync done: +${ss.messages_synced || 0} messages, +${ss.media_archived || 0} media`
          : `開啟自動同步完成：新增 ${ss.messages_synced || 0} 則訊息、歸檔 ${ss.media_archived || 0} 件媒體`,
        "🚀"
      );
      await fetchChats();
      if (currentChatId) {
        loadCenterContent();
        loadChatInsight(currentChatId);
      } else if (chatsCache.length > 0) {
        selectChat(chatsCache[0]);
      }
    }
  }

  async function fetchChats() {
    try {
      let url = "/api/chats?";
      if (chatFilter === "monitored") url += "monitored=1&";
      else if (chatFilter === "group" || chatFilter === "direct" || chatFilter === "community" || chatFilter === "official") url += `chat_type=${chatFilter}&`;
      if (chatSearchQuery) url += `q=${encodeURIComponent(chatSearchQuery)}&`;

      const res = await fetch(url);
      if (!res.ok) return;
      chatsCache = await res.json();
      renderChatList(chatsCache);
    } catch (err) {
      chatListContainer.innerHTML = '<div class="loading-state">載入聊天室失敗</div>';
    }
  }

  function renderChatList(chats) {
    chatCountBadge.textContent = chats.length;
    if (chats.length === 0) {
      chatListContainer.innerHTML = `
        <div class="empty-state">
          <div class="empty-icon">💬</div>
          <h3>尚無聊天室資料</h3>
          <p>點擊下方按鈕即可 1 秒建立完整測試對話、加密相片、影片與 PDF 合約。</p>
          <button class="btn btn-accent btn-sm js-seed-demo-trigger" style="margin-top:12px;">
            <span>✨ 立即載入範例資料</span>
          </button>
        </div>
      `;
      chatListContainer.querySelectorAll(".js-seed-demo-trigger").forEach(btn => {
        btn.addEventListener("click", () => triggerSeedDemo());
      });
      return;
    }

    chatListContainer.innerHTML = "";
    chats.forEach(c => {
      const card = document.createElement("div");
      card.className = `chat-card ${c.chat_id === currentChatId ? "active" : ""}`;
      card.onclick = () => selectChat(c);

      const typeLabel = c.chat_type === "direct" ? "個人" : (c.chat_type === "community" ? "社群" : (c.chat_type === "official" ? "官方" : "群組"));
      const typeIcon = c.chat_type === "direct" ? "👤" : (c.chat_type === "community" ? "🌐" : (c.chat_type === "official" ? "🏢" : "👥"));
      const monitoredHtml = c.monitored
        ? '<span class="monitored-badge">🛡️ 監控備份中</span>'
        : "";
      const unreadHtml = c.unread_count > 0
        ? `<span class="unread-badge">${c.unread_count}</span>`
        : "";

      card.innerHTML = `
        <div class="chat-card-top">
          <span class="chat-card-title">
            <span>${typeIcon}</span>
            <span>${escapeHtml(c.chat_name)}</span>
          </span>
          <div style="display:flex;align-items:center;gap:6px;">
            <span class="chat-card-type-tag">${typeLabel}</span>
            <button type="button" class="btn-card-del" data-chat-id="${escapeHtml(c.chat_id)}" title="刪除此聊天室" style="background:transparent;border:none;color:var(--text-muted);cursor:pointer;font-size:12px;padding:2px 4px;border-radius:4px;">🗑️</button>
          </div>
        </div>
        <div class="chat-card-bottom">
          <span class="chat-card-time">${formatTime(c.last_message_at)}</span>
          <div class="chat-card-badges">
            ${monitoredHtml}
            ${unreadHtml}
          </div>
        </div>
      `;
      const delBtn = card.querySelector(".btn-card-del");
      if (delBtn) {
        delBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          deleteChatById(c.chat_id, c.chat_name);
        });
      }
      chatListContainer.appendChild(card);
    });
  }

  async function deleteChatById(chatId, chatName) {
    if (!chatId) return;
    try {
      const res = await fetch(`/api/chats/${encodeURIComponent(chatId)}/delete`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      if (!res.ok) throw new Error("刪除失敗");
      showToast(`已刪除聊天室「${chatName || chatId}」`, "🗑️");
      if (currentChatId === chatId) {
        currentChatId = null;
        currentChat = null;
        activeChatTitle.textContent = t("noChatSelected");
        activeChatSubtitle.textContent = t("noChatSelectedSub");
        if (btnExportReport) btnExportReport.disabled = true;
        if (btnOpenInLine) btnOpenInLine.disabled = true;
        if (btnUpgradeOriginals) btnUpgradeOriginals.disabled = true;
        if (btnComposeLineReply) btnComposeLineReply.disabled = true;
        if (btnDeleteChat) btnDeleteChat.disabled = true;
        centerMonitorToggle.disabled = true;
        centerMonitorToggle.checked = false;
      }
      await fetchStatus();
      await fetchChats();
      if (!currentChatId && chatsCache.length > 0) {
        selectChat(chatsCache[0]);
      } else if (!currentChatId) {
        loadCenterContent();
        insightContainer.innerHTML = `
          <div class="empty-state">
            <div class="empty-icon">🤖</div>
            <h3>尚無分析資料</h3>
            <p>選擇左側聊天室並開啟監控，AI 將即時提取對話摘要、重要待辦與建議回覆。</p>
          </div>
        `;
      }
    } catch (err) {
      showToast("刪除聊天室失敗: " + err.message, "❌");
    }
  }

  async function selectChat(chat) {
    currentChatId = chat.chat_id;
    currentChat = chat;

    if (btnExportReport) {
      btnExportReport.disabled = false;
    }
    if (btnOpenInLine) {
      btnOpenInLine.disabled = false;
    }
    if (btnUpgradeOriginals) {
      btnUpgradeOriginals.disabled = false;
    }
    if (btnComposeLineReply) {
      btnComposeLineReply.disabled = false;
    }
    if (btnDeleteChat) {
      btnDeleteChat.disabled = false;
    }

    // Update left pane active class
    document.querySelectorAll(".chat-card").forEach(el => el.classList.remove("active"));
    const activeEl = [...chatListContainer.children].find(
      el => el.querySelector(".chat-card-title span:last-child")?.textContent === chat.chat_name
    );
    if (activeEl) activeEl.classList.add("active");

    // Center header
    activeChatAvatar.textContent = chat.chat_type === "direct" ? "👤" : (chat.chat_type === "community" ? "🌐" : (chat.chat_type === "official" ? "🏢" : "👥"));
    activeChatTitle.textContent = chat.chat_name;
    const typeDesc = chat.chat_type === "direct" ? "個人對話" : (chat.chat_type === "community" ? "LINE 社群" : (chat.chat_type === "official" ? "官方帳號" : "多人群組"));
    activeChatSubtitle.textContent = `${typeDesc} • ID: ${chat.chat_id}`;
    centerMonitorToggle.disabled = false;
    centerMonitorToggle.checked = Boolean(chat.monitored);

    // Load active tab content
    loadCenterContent();

    // Load AI insights
    loadChatInsight(chat.chat_id);
  }

  function renderOnboardingGuide() {
    centerContent.innerHTML = `
      <div class="onboarding-card">
        <div class="onboarding-header">
          <span class="onboarding-header-icon">🚀</span>
          <div>
            <h3>歡迎使用 LINE Vault — 3 步快速開始與測試指南</h3>
            <p>100% 本地端離線運作 • 防過期媒體永久保存 • AI 重點與待辦提取</p>
          </div>
        </div>
        <div class="onboarding-steps">
          <div class="onboarding-step">
            <div class="step-badge">步驟 1</div>
            <div class="step-content">
              <h4>✨ 一鍵載入測試範例資料（推薦！1 秒立即體驗）</h4>
              <p>首次測試無須準備任何檔案！點擊下方按鈕即可自動建立 4 個擬真聊天室（含客戶交付群、加密 PNG 相片、MP4 影片、PDF 合約與 AI 分析），並自動選取第一個聊天室開始體驗。</p>
              <button class="btn btn-accent btn-sm js-seed-demo-trigger" style="margin-top:8px;">
                <span>✨ 立即載入範例資料並開始測試</span>
              </button>
            </div>
          </div>
          <div class="onboarding-step">
            <div class="step-badge">步驟 2</div>
            <div class="step-content">
              <h4>🔄 匯入您真實的 Windows 11 LINE 資料</h4>
              <p>支援「掃描本機 LINE 快取資料夾 (自動解密還原相片/影片)」、「匯入 LINE .txt 聊天紀錄備份」或「MCP 同步加密資料庫」。</p>
              <button class="btn btn-secondary btn-sm js-open-settings-trigger" style="margin-top:8px;">
                <span>⚙️ 開啟金庫與同步設定</span>
              </button>
            </div>
          </div>
          <div class="onboarding-step">
            <div class="step-badge">步驟 3</div>
            <div class="step-content">
              <h4>🛡️ 體驗防過期媒體庫、☆ 訊息收藏與 ✅ 待辦勾選</h4>
              <p>選取左側聊天室後，可切換上方「💬 對話紀錄 / ⭐ 收藏訊息 / 🖼️ 相片牆 / 🎬 影片庫 / 📁 檔案櫃」，在右側勾選待辦事項或點擊「📥 匯出報告」。</p>
            </div>
          </div>
        </div>
      </div>
    `;
    centerContent.querySelectorAll(".js-seed-demo-trigger").forEach(btn => {
      btn.addEventListener("click", () => triggerSeedDemo());
    });
    centerContent.querySelectorAll(".js-open-settings-trigger").forEach(btn => {
      btn.addEventListener("click", () => openSettingsModal());
    });
  }

  async function loadCenterContent(jumpTarget) {
    // Refreshes, filter changes and tab switches all supersede the previous pane request.
    const requestId = ++centerRequestId;
    if (!currentChatId && !globalSearchQuery && activeTab !== "bookmarks") {
      renderOnboardingGuide();
      return;
    }

    centerContent.innerHTML = '<div class="loading-state">載入金庫資料中...</div>';

    if (activeTab === "messages") {
      await loadMessages(requestId, false, jumpTarget);
    } else if (activeTab === "bookmarks") {
      await loadMessages(requestId, true);
    } else {
      await loadMedia(requestId);
    }
  }

  async function loadMessages(requestId, onlyBookmarked, jumpTarget) {
    let url = `/api/messages?paged=1&limit=200&`;
    if (currentChatId) url += `chat_id=${encodeURIComponent(currentChatId)}&`;
    if (globalSearchQuery) url += `q=${encodeURIComponent(globalSearchQuery)}&`;
    if (dateFrom) url += `date_from=${encodeURIComponent(dateFrom)}&`;
    if (dateTo) url += `date_to=${encodeURIComponent(dateTo)}&`;
    if (onlyBookmarked || activeTab === "bookmarks") url += `bookmarked=1&`;

    try {
      // A jump target may be older than the newest page: ask for a first page that reaches it.
      const res = await fetch(jumpTarget ? `${url}include_id=${encodeURIComponent(jumpTarget)}` : url);
      if (!res.ok) throw new Error("載入訊息失敗");
      const page = await res.json();
      if (requestId !== centerRequestId) return;
      messagePage = {
        url, requestId, loading: false,
        total: page.total, shown: page.count, nextBefore: page.next_before,
      };
      renderMessages(page.messages);
      loadOlderMessagesIfNearTop();
    } catch (err) {
      if (requestId === centerRequestId) renderCenterLoadError("訊息讀取失敗", err);
    }
  }

  function loadOlderMessagesIfNearTop() {
    if (centerContent.scrollTop < 600) return loadOlderMessages();
  }

  async function loadOlderMessages() {
    const page = messagePage;
    if (!page || !page.nextBefore || page.loading || page.requestId !== centerRequestId) return;
    page.loading = true;
    const before = page.nextBefore;
    try {
      const res = await fetch(`${page.url}before_ts=${before.ts}&before_id=${encodeURIComponent(before.id)}`);
      if (!res.ok) throw new Error("載入更早訊息失敗");
      const older = await res.json();
      if (page !== messagePage || page.requestId !== centerRequestId) return;
      page.nextBefore = older.next_before;
      page.shown += older.count;
      prependMessages(older.messages);
    } catch (err) {
      if (page === messagePage && page.requestId === centerRequestId) showToast("載入更早訊息失敗: " + err.message, "❌");
    } finally {
      page.loading = false;
    }
  }

  function prependMessages(messages) {
    const list = centerContent.querySelector(".message-list");
    if (!list) return;
    const fromBottom = centerContent.scrollHeight - centerContent.scrollTop;
    // The browser's own scroll anchoring would correct the position a second time.
    centerContent.style.overflowAnchor = "none";
    list.prepend(buildMessageRows(messages));
    centerContent.scrollTop = centerContent.scrollHeight - fromBottom;
    centerContent.style.overflowAnchor = "";
    updateMessageCount();
  }

  function updateMessageCount() {
    const { shown, total, nextBefore } = messagePage;
    filterStatusText.textContent = nextBefore
      ? `已載入最近 ${shown} 則，共 ${total} 則；往上捲動可載入更早訊息`
      : `共顯示全部 ${shown} 則對話紀錄`;
  }

  function renderCenterLoadError(label, error) {
    const state = document.createElement("div");
    state.className = "loading-state";
    state.textContent = `${label}: ${error.message}`;
    centerContent.replaceChildren(state);
  }

  function formatExtractionCardHtml(fields) {
    if (!fields || typeof fields !== "object") return "";
    const parts = [];
    if (fields.doc_type || fields.title_or_subject) {
      parts.push(`<b>[${escapeHtml(fields.doc_type || "other")}]</b> ${escapeHtml(fields.title_or_subject || "")}`);
    }
    if (fields.vendor_or_counterparty) parts.push(`對象：${escapeHtml(fields.vendor_or_counterparty)}`);
    if (fields.total_amount) parts.push(`金額：${escapeHtml((fields.currency ? fields.currency + " " : "") + fields.total_amount)}`);
    if (fields.document_date) parts.push(`日期：${escapeHtml(fields.document_date)}`);
    if (fields.effective_or_due_date) parts.push(`期限：${escapeHtml(fields.effective_or_due_date)}`);
    if (fields.reference_number) parts.push(`編號：${escapeHtml(fields.reference_number)}`);
    if (parts.length === 0) return "";
    return `<div class="extraction-summary-card">${parts.join(" ｜ ")}</div>`;
  }

  function isEndpointLocalhost(urlStr) {
    const val = (urlStr || "").trim();
    if (!val) return true;
    try {
      const u = new URL(val);
      const h = (u.hostname || "").toLowerCase();
      return h === "127.0.0.1" || h === "localhost" || h === "[::1]" || h === "::1";
    } catch (e) {
      return false;
    }
  }

  function refreshLlmEndpointUI() {
    const isCustom = selectLlmMode && selectLlmMode.value === "custom_endpoint";
    if (customLlmFieldsWrap) {
      customLlmFieldsWrap.style.display = isCustom ? "block" : "none";
    }
    if (llmEgressWarningBox && inputLlmEndpoint) {
      const ep = inputLlmEndpoint.value.trim();
      const needsWarn = Boolean(isCustom && ep && !isEndpointLocalhost(ep));
      llmEgressWarningBox.style.display = needsWarn ? "block" : "none";
    }
  }

  async function openGeminiConfirmModal(mediaId) {
    if (!geminiConfirmModal || !hasGeminiApiKey) return;
    pendingGeminiMediaId = mediaId;
    if (chkGeminiUploadConsent) chkGeminiUploadConsent.checked = false;
    if (btnConfirmGeminiExtract) btnConfirmGeminiExtract.disabled = true;
    if (inputGeminiUserNote) inputGeminiUserNote.value = "";
    if (geminiConfirmPreviewBody) {
      geminiConfirmPreviewBody.textContent = "正在產生送出前脫敏與檔案大小預覽...";
    }
    geminiConfirmModal.style.display = "flex";
    try {
      const res = await fetch(`/api/media/${encodeURIComponent(mediaId)}/extract-preview`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "預覽失敗");
      const rc = data.redaction_counts || {};
      const ctx = data.context_preview || {};
      if (geminiConfirmPreviewBody) {
        geminiConfirmPreviewBody.innerHTML = `
          <div><b>目標外部主機：</b><code>${escapeHtml(data.target_host)}</code>（模型：<code>${escapeHtml(data.model)}</code>）</div>
          <div><b>檔案類型與大小：</b><code>${escapeHtml(data.mime_type)}</code>・${formatBytes(data.size_bytes)}</div>
          <div><b>對話／檔名預先脫敏：</b>共遮罩 <b>${rc.total || 0}</b> 處機敏欄位（身分證 ${rc.tw_id || 0}、卡號 ${rc.card || 0}、手機 ${rc.phone || 0}、Email ${rc.email || 0}、密鑰 ${rc.secret || 0}）</div>
          <div style="margin-top:4px;"><b>脫敏檔名：</b><code>${escapeHtml(ctx.redacted_file_name || "")}</code></div>
          ${ctx.redacted_message_text ? `<div><b>脫敏對話附註：</b>${escapeHtml(ctx.redacted_message_text)}</div>` : ""}
        `;
      }
    } catch (err) {
      if (geminiConfirmPreviewBody) {
        geminiConfirmPreviewBody.textContent = `預覽失敗: ${err.message}`;
      }
    }
  }

  function closeGeminiConfirmModal() {
    pendingGeminiMediaId = null;
    if (geminiConfirmModal) geminiConfirmModal.style.display = "none";
  }

  function renderMessages(messages) {
    if (messages.length === 0) {
      filterStatusText.textContent = "查無符合條件的訊息";
      centerContent.innerHTML = `
        <div class="empty-state">
          <div class="empty-icon">💬</div>
          <h3>${activeTab === "bookmarks" ? "尚無收藏訊息" : "尚無對話紀錄"}</h3>
          <p>${activeTab === "bookmarks" ? "點擊訊息旁的 ⭐ 即可加入收藏清單。" : "此聊天室目前尚未有對話紀錄，或篩選條件無符合項目。"}</p>
        </div>
      `;
      return;
    }

    updateMessageCount();
    const list = document.createElement("div");
    list.className = "message-list";
    list.appendChild(buildMessageRows(messages));
    centerContent.innerHTML = "";
    centerContent.appendChild(list);
    centerContent.scrollTop = centerContent.scrollHeight;
  }

  function buildMessageRows(messages) {
    const frag = document.createDocumentFragment();

    messages.forEach(m => {
      const row = document.createElement("div");
      const isMine = m.sender_name === "我";
      row.className = `message-row ${isMine ? "mine" : "others"}`;
      if (m.message_id) row.setAttribute("data-msg-id", String(m.message_id));

      const msgChatIdAttr = escapeHtml(m.chat_id || currentChatId || "");
      const msgChatNameAttr = escapeHtml(m.chat_name || (currentChat ? currentChat.chat_name : "") || "");
      const msgIdAttr = escapeHtml(m.message_id || "");
      const isOriginalArchived = Boolean(m.media_id && m.media_status === "archived" && m.source_role !== "thumbnail");
      const withinRetention = isWithinLineRetention(m.timestamp_ms);

      let mediaHtml = "";
      if (m.source_role === "sticker" || m.content_type === "sticker") {
        if (m.media_id) {
          mediaHtml = `
            <div class="sticker-bubble" style="padding:4px;margin-top:4px;">
              <img src="/api/media/file/${m.media_id}" alt="貼圖" style="max-width:140px;max-height:140px;display:block;" loading="lazy" />
            </div>
          `;
        }
      } else if (m.content_type === "image") {
        const extractBtnHtml = hasGeminiApiKey && m.media_id
          ? `<button type="button" class="btn btn-sm btn-outline btn-gemini-extract" data-media-id="${escapeHtml(m.media_id)}">🧾 萃取收據／合約</button>`
          : "";
        if (m.media_id) {
          const imgTitle = isOriginalArchived
            ? "點擊檢視已永久保存的原圖"
            : "點擊檢視已解密還原的縮圖";
          const linkHtml = `<a href="/api/media/file/${m.media_id}" target="_blank" title="${imgTitle}">
              <img src="/api/media/file/${m.media_id}" alt="${escapeHtml(m.file_name || '相片')}" loading="lazy" />
            </a>`;
          const downloadObsBtnHtml = (!isOriginalArchived && withinRetention && msgIdAttr)
            ? `<button type="button" class="btn btn-sm btn-accent js-download-obs-media" data-msg-id="${msgIdAttr}" data-chat-id="${msgChatIdAttr}" title="直接透過本機 LINE 工作階段下載高畫質原圖進金庫">⬇️ 下載高畫質原圖</button>`
            : "";
          const openLineBtnHtml = (!isOriginalArchived && withinRetention && msgChatIdAttr)
            ? `<button type="button" class="btn btn-sm btn-outline js-open-chat-in-line" data-chat-id="${msgChatIdAttr}" title="切換至 LINE 該聊天室">📱 在 LINE 開啟</button>`
            : "";
          const actionRowHtml = (downloadObsBtnHtml || extractBtnHtml || openLineBtnHtml)
            ? `<div class="media-action-row media-hover-actions">${downloadObsBtnHtml}${openLineBtnHtml}${extractBtnHtml}</div>`
            : "";
          mediaHtml = `
            <div class="media-preview-box">${linkHtml}</div>
            ${actionRowHtml}
            ${formatExtractionCardHtml(m.extracted_fields)}
          `;
        } else {
          const clickCls = withinRetention ? "pending-media-box clickable-line-card js-download-obs-media" : "pending-media-box";
          const dataAttrs = withinRetention ? `data-msg-id="${msgIdAttr}" data-chat-id="${msgChatIdAttr}"` : "";
          const hintTxt = withinRetention
            ? (currentLang === "en" ? "Click to download original photo directly into vault" : "點擊直接下載高畫質原圖至金庫")
            : (currentLang === "en" ? "Cloud retention expired" : "已超過 LINE 雲端保存期限");
          mediaHtml = `
            <div class="${clickCls}" ${dataAttrs} style="padding:10px 14px;border-radius:8px;background:rgba(255,255,255,0.05);border:1px dashed var(--border-color);margin-top:6px;display:flex;align-items:center;gap:10px;">
              <span style="font-size:22px;">🖼️</span>
              <div style="flex:1;">
                <div style="font-size:12px;font-weight:600;color:var(--text-main);">${escapeHtml(m.text_content || (currentLang === "en" ? "[Photo]" : "[相片]"))}</div>
                <div style="font-size:11px;color:var(--text-muted);">${hintTxt}</div>
              </div>
            </div>
          `;
        }
      } else if (m.content_type === "video") {
        if (isOriginalArchived) {
          mediaHtml = `
            <div class="media-preview-box">
              <video controls preload="metadata">
                <source src="/api/media/file/${m.media_id}" type="${m.mime_type || 'video/mp4'}">
                您的瀏覽器不支援影片播放。
              </video>
            </div>
          `;
        } else if (m.media_id) {
          // Video currently has a saved preview thumbnail: display clean thumbnail with play badge
          const innerImg = `<img src="/api/media/file/${m.media_id}" alt="${escapeHtml(m.file_name || '影片')}" loading="lazy" /><span class="video-thumb-play-badge">▶</span>`;
          const vidActions = (withinRetention && msgIdAttr)
            ? `<div class="media-action-row media-hover-actions"><button type="button" class="btn btn-sm btn-accent js-download-obs-media" data-msg-id="${msgIdAttr}" data-chat-id="${msgChatIdAttr}" title="直接透過本機 LINE 工作階段下載完整 MP4 影片並播放">⬇️ 下載完整影片</button><button type="button" class="btn btn-sm btn-outline js-open-chat-in-line" data-chat-id="${msgChatIdAttr}" title="切換至 LINE 該聊天室">📱 在 LINE 開啟</button></div>`
            : "";
          mediaHtml = `<div class="media-preview-box"><a href="/api/media/file/${m.media_id}" target="_blank" class="video-thumb-overlay-wrap" title="點擊檢視已解密還原的影片縮圖">${innerImg}</a></div>${vidActions}`;
        } else {
          const clickCls = withinRetention ? "pending-media-box clickable-line-card js-download-obs-media" : "pending-media-box";
          const dataAttrs = withinRetention ? `data-msg-id="${msgIdAttr}" data-chat-id="${msgChatIdAttr}"` : "";
          const hintTxt = withinRetention
            ? (currentLang === "en" ? "Click to download original video directly" : "點擊直接下載完整影片並播放")
            : (currentLang === "en" ? "Cloud retention expired" : "已超過 LINE 雲端保存期限");
          mediaHtml = `
            <div class="${clickCls}" ${dataAttrs} style="padding:10px 14px;border-radius:8px;background:rgba(255,255,255,0.05);border:1px dashed var(--border-color);margin-top:6px;display:flex;align-items:center;gap:10px;">
              <span style="font-size:22px;">🎬</span>
              <div style="flex:1;">
                <div style="font-size:12px;font-weight:600;color:var(--text-main);">${escapeHtml(m.file_name || m.text_content || (currentLang === "en" ? "[Video]" : "[影片]"))}</div>
                <div style="font-size:11px;color:var(--text-muted);">${hintTxt}</div>
              </div>
            </div>
          `;
        }
      } else if (m.content_type === "audio") {
        const transcriptHtml = m.transcript_text
          ? `<div class="transcript-box">🎙️ ${escapeHtml(m.transcript_text)}</div>`
          : "";
        if (isOriginalArchived) {
          mediaHtml = `
            <div class="audio-vault-card" data-audio-media-id="${escapeHtml(m.media_id)}">
              <div class="audio-vault-controls">
                <audio controls preload="metadata">
                  <source src="/api/media/file/${m.media_id}" type="${m.mime_type || 'audio/wav'}">
                </audio>
                <button type="button" class="btn btn-sm btn-secondary btn-transcribe-audio" data-media-id="${escapeHtml(m.media_id)}">
                  🎙️ 離線轉繁中字幕
                </button>
              </div>
              ${transcriptHtml}
            </div>
          `;
        } else {
          const clickCls = withinRetention ? "pending-media-box clickable-line-card js-download-obs-media" : "pending-media-box";
          const dataAttrs = withinRetention ? `data-msg-id="${msgIdAttr}" data-chat-id="${msgChatIdAttr}"` : "";
          const hintTxt = withinRetention
            ? (currentLang === "en" ? "Click to download and play this voice message" : "點擊直接下載語音原檔並播放")
            : (currentLang === "en" ? "Cloud retention expired" : "已超過 LINE 雲端保存期限");
          mediaHtml = `
            <div class="${clickCls}" ${dataAttrs} style="padding:10px 14px;border-radius:8px;background:rgba(255,255,255,0.05);border:1px dashed var(--border-color);margin-top:6px;display:flex;align-items:center;gap:10px;">
              <span style="font-size:22px;">🎙️</span>
              <div style="flex:1;">
                <div style="font-size:12px;font-weight:600;color:var(--text-main);">${escapeHtml(m.text_content || (currentLang === "en" ? "[Voice Message]" : "[語音訊息]"))}</div>
                <div style="font-size:11px;color:var(--text-muted);">${hintTxt}</div>
              </div>
            </div>
            ${transcriptHtml}
          `;
        }
      } else if (m.media_id || m.file_name || m.content_type === "file") {
        const icon = m.format_name === "pdf" ? "📄" : (m.format_name === "zip" ? "📦" : "📎");
        if (isOriginalArchived) {
          const fileUrl = `/api/media/file/${m.media_id}`;
          const downloadAttr = `download="${escapeHtml(m.file_name || 'attachment')}"`;
          const canExtractPdf = Boolean(hasGeminiApiKey && m.format_name === "pdf");
          const extractBtnHtml = canExtractPdf
            ? `<button type="button" class="btn btn-sm btn-outline btn-gemini-extract" data-media-id="${escapeHtml(m.media_id)}">🧾 萃取收據／合約</button>`
            : "";
          mediaHtml = `
            <div class="file-attachment-card">
              <span class="file-attachment-icon">${icon}</span>
              <div class="file-attachment-info">
                <div class="file-attachment-name">${escapeHtml(m.file_name || "附件檔案")}</div>
                <div class="file-attachment-size">${formatBytes(m.media_size_bytes)}</div>
              </div>
              ${extractBtnHtml}
              <a href="${fileUrl}" ${downloadAttr} class="btn btn-sm btn-outline">下載</a>
            </div>
            ${formatExtractionCardHtml(m.extracted_fields)}
          `;
        } else {
          const clickCls = withinRetention ? "file-attachment-card clickable-line-card js-download-obs-media" : "file-attachment-card";
          const dataAttrs = withinRetention ? `data-msg-id="${msgIdAttr}" data-chat-id="${msgChatIdAttr}"` : "";
          const subTxt = withinRetention
            ? (currentLang === "en" ? "Click to download original file directly" : "點擊直接下載原檔至金庫")
            : (currentLang === "en" ? "Cloud retention expired" : "已超過 LINE 雲端保存期限");
          mediaHtml = `
            <div class="${clickCls}" ${dataAttrs} title="${escapeHtml(subTxt)}">
              <span class="file-attachment-icon">${icon}</span>
              <div class="file-attachment-info">
                <div class="file-attachment-name">${escapeHtml(m.file_name || m.text_content || "附件檔案")}</div>
                <div class="file-attachment-size">${subTxt}</div>
              </div>
            </div>
          `;
        }
      }

      const shieldBadge = isOriginalArchived
        ? '<span class="shield-badge-archived">🛡️ 已永久防過期備份<button type="button" class="btn-help" data-help="archived_media" title="已永久保存說明">?</button></span>'
        : "";

      const isBm = Boolean(m.bookmarked);
      const starIcon = isBm ? "⭐" : "☆";
      const starClass = isBm ? "btn-bookmark-msg bookmarked" : "btn-bookmark-msg";
      const starTitle = isBm ? "取消收藏" : "收藏訊息";

      row.innerHTML = `
        <span class="message-sender">${escapeHtml(m.sender_name || "成員")}</span>
        <div class="message-bubble">
          <div class="message-text">${highlightText(m.text_content, globalSearchQuery)}</div>
          ${mediaHtml}
        </div>
        <div class="message-meta">
          <span>${formatTime(m.timestamp_ms)}</span>
          ${shieldBadge}
          <button type="button" class="btn-ai-msg js-analyze-single-msg" data-msg-id="${msgIdAttr}" title="用 AI 分析此則訊息（可自由選擇 AI）">🧠</button>
          <button class="${starClass}" data-msg-id="${m.message_id}" title="${starTitle}">${starIcon}</button>
        </div>
      `;

      const starBtn = row.querySelector(".btn-bookmark-msg");
      if (starBtn) {
        starBtn.addEventListener("click", async (e) => {
          e.stopPropagation();
          const msgId = starBtn.getAttribute("data-msg-id");
          try {
            const res = await fetch(`/api/messages/${encodeURIComponent(msgId)}/bookmark`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({}),
            });
            if (!res.ok) throw new Error("收藏更新失敗");
            const updated = await res.json();
            const nowBm = Boolean(updated.bookmarked);
            m.bookmarked = nowBm;
            starBtn.className = nowBm ? "btn-bookmark-msg bookmarked" : "btn-bookmark-msg";
            starBtn.textContent = nowBm ? "⭐" : "☆";
            starBtn.title = nowBm ? "取消收藏" : "收藏訊息";
            showToast(nowBm ? t("bookmarkAdded") : t("bookmarkRemoved"), "⭐");
            if (activeTab === "bookmarks" && !nowBm) {
              row.remove();
            }
          } catch (err) {
            showToast("收藏失敗: " + err.message, "❌");
          }
        });
      }

      frag.appendChild(row);
    });

    return frag;
  }

  async function loadMedia(requestId) {
    let typeParam = "all";
    if (activeTab === "photos") typeParam = "image";
    else if (activeTab === "videos") typeParam = "video";
    else if (activeTab === "files") typeParam = "file";

    let url = `/api/media?media_type=${typeParam}&limit=0&`;
    if (currentChatId) url += `chat_id=${encodeURIComponent(currentChatId)}&`;
    if (globalSearchQuery) url += `q=${encodeURIComponent(globalSearchQuery)}&`;

    try {
      const res = await fetch(url);
      if (!res.ok) throw new Error("載入媒體庫失敗");
      const mediaList = await res.json();
      if (requestId === centerRequestId) renderMediaGrid(mediaList);
    } catch (err) {
      if (requestId === centerRequestId) renderCenterLoadError("媒體讀取失敗", err);
    }
  }

  function renderMediaGrid(mediaList) {
    if (mediaList.length === 0) {
      filterStatusText.textContent = "查無符合媒體";
      centerContent.innerHTML = `
        <div class="empty-state">
          <div class="empty-icon">${activeTab === "photos" ? "🖼️" : (activeTab === "videos" ? "🎬" : "📁")}</div>
          <h3>金庫無相符項目</h3>
          <p>本分類中尚未有已永久留存的媒體檔案。</p>
        </div>
      `;
      return;
    }

    filterStatusText.textContent = `共保存 ${mediaList.length} 個永久媒體檔案`;
    const grid = document.createElement("div");
    grid.className = "media-grid";

    mediaList.forEach(item => {
      const card = document.createElement("div");
      card.className = "media-card";
      const isThumbOnly = item.source_role === "thumbnail";
      const withinRet = isWithinLineRetention(item.timestamp_ms);

      let thumbHtml = "";
      if (item.media_type === "image") {
        const imgTag = `<img src="/api/media/file/${item.media_id}" alt="${escapeHtml(item.file_name)}" loading="lazy" />`;
        thumbHtml = `<a href="/api/media/file/${item.media_id}" target="_blank" title="${isThumbOnly ? "點擊檢視已解密還原的縮圖" : "點擊檢視永久保存的原圖"}" style="display:contents;">${imgTag}</a>`;
      } else if (item.media_type === "video") {
        thumbHtml = `<span class="fallback-icon">🎬</span>`;
      } else {
        const icon = item.format_name === "pdf" ? "📄" : (item.format_name === "zip" ? "📦" : "📁");
        thumbHtml = `<span class="fallback-icon">${icon}</span>`;
      }

      const isPdfOrImage = item.media_type === "image" || item.format_name === "pdf";
      const extractBtnHtml = hasGeminiApiKey && isPdfOrImage && !isThumbOnly
        ? `<button type="button" class="btn btn-sm btn-outline btn-gemini-extract" data-media-id="${escapeHtml(item.media_id)}">🧾 萃取收據／合約</button>`
        : "";
      const whisperBtnHtml = item.media_type === "audio" && !isThumbOnly
        ? `<button type="button" class="btn btn-sm btn-secondary btn-transcribe-audio" data-media-id="${escapeHtml(item.media_id)}">🎙️ 離線轉繁中字幕</button>`
        : "";
      const transcriptBlock = item.transcript_text
        ? `<div class="transcript-box">🎙️ ${escapeHtml(item.transcript_text)}</div>`
        : "";
      const primaryActionHtml = (isThumbOnly && withinRet && item.message_id)
        ? `<button type="button" class="btn btn-sm btn-accent js-download-obs-media" data-msg-id="${escapeHtml(item.message_id)}" data-chat-id="${escapeHtml(item.chat_id || '')}" style="flex:1;text-align:center;justify-content:center;">⬇️ 下載高畫質原檔</button>`
        : `<a href="/api/media/file/${item.media_id}" download="${escapeHtml(item.file_name)}" class="btn btn-sm btn-outline" style="flex:1;text-align:center;justify-content:center;">下載檔案</a>`;
      const metaBadgeHtml = isThumbOnly
        ? ""
        : '<span class="shield-badge-archived">🛡️ 永久保存</span>';

      card.innerHTML = `
        <div class="media-card-thumb">${thumbHtml}</div>
        <div class="media-card-body">
          <div class="media-card-title" title="${escapeHtml(item.file_name)}">${escapeHtml(item.file_name)}</div>
          <div class="media-card-meta">
            <span>${formatBytes(item.size_bytes)}</span>
            ${metaBadgeHtml}
          </div>
          ${transcriptBlock}
          ${formatExtractionCardHtml(item.extracted_fields)}
          <div class="media-action-row">
            ${primaryActionHtml}
            ${whisperBtnHtml}
            ${extractBtnHtml}
          </div>
        </div>
      `;
      grid.appendChild(card);
    });

    centerContent.innerHTML = "";
    centerContent.appendChild(grid);
  }

  function renderInsightLoadError(error) {
    const box = document.createElement("div");
    box.className = "empty-state";
    const icon = document.createElement("div");
    icon.className = "empty-icon";
    icon.textContent = "⚠️";
    const heading = document.createElement("h3");
    heading.textContent = "分析載入未完成";
    const msg = document.createElement("p");
    msg.textContent = error && error.message ? error.message : String(error || "未知錯誤");
    box.appendChild(icon);
    box.appendChild(heading);
    box.appendChild(msg);
    insightContainer.replaceChildren(box);
  }

  async function loadChatInsight(chatId) {
    const requestId = ++insightRequestId;
    if (!chatId) return;
    insightContainer.innerHTML = '<div class="loading-state">AI 智慧分析中...</div>';
    try {
      let res = await fetch(`/api/insights/${encodeURIComponent(chatId)}`);
      if (requestId !== insightRequestId) return;
      if (res.status === 404) {
        // Trigger auto analyze
        res = await fetch(`/api/analyze/${encodeURIComponent(chatId)}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ lang: currentLang }),
        });
        if (requestId !== insightRequestId) return;
      }
      if (!res.ok) {
        const errPayload = await res.json().catch(() => ({}));
        throw new Error(errPayload.error || "取得分析失敗");
      }
      const insight = await res.json();
      if (requestId === insightRequestId) renderInsight(insight);
    } catch (err) {
      if (requestId === insightRequestId) renderInsightLoadError(err);
    }
  }

  let activeInsightTab = "replies";

  async function jumpToMessageInChat(msgId, fallbackText) {
    const findRowById = () => [...centerContent.querySelectorAll(".message-row[data-msg-id]")]
      .find((r) => r.getAttribute("data-msg-id") === msgId) || null;
    const findRow = () => {
      let targetRow = msgId ? findRowById() : null;
      if (!targetRow && fallbackText) {
        const needle = String(fallbackText).replace(/\.\.\.$/, "").trim().slice(0, 18);
        if (needle) {
          const rows = centerContent.querySelectorAll(".message-row");
          for (const r of rows) {
            if ((r.textContent || "").includes(needle)) {
              targetRow = r;
              break;
            }
          }
        }
      }
      return targetRow;
    };
    const doScroll = (behavior = "smooth") => {
      const targetRow = findRow();
      if (!targetRow) {
        showToast("目前對話檢視中找不到對應訊息", "⚠️");
        return;
      }
      targetRow.scrollIntoView({ behavior, block: "center" });
      targetRow.classList.remove("lv-msg-highlight");
      void targetRow.offsetWidth;
      targetRow.classList.add("lv-msg-highlight");
      setTimeout(() => targetRow.classList.remove("lv-msg-highlight"), 2400);
    };

    if (activeTab !== "messages") {
      activeTab = "messages";
      viewTabs.forEach((t) => t.classList.toggle("active", t.getAttribute("data-tab") === "messages"));
      await loadCenterContent(msgId);
      setTimeout(() => doScroll("auto"), 80);  // possibly thousands of rows away: no animation
      return;
    }
    if (msgId && !findRowById() && messagePage && messagePage.nextBefore) {
      // Not loaded yet: fetch a page that reaches back to the message, then scroll to it.
      await loadCenterContent(msgId);
      setTimeout(() => doScroll("auto"), 80);  // possibly thousands of rows away: no animation
      return;
    }
    // Without an id only the text can identify the message: page back until it shows up.
    while (!msgId && fallbackText && !findRow() && messagePage && messagePage.nextBefore) {
      const before = messagePage.nextBefore;
      await loadOlderMessages();
      if (!messagePage || messagePage.nextBefore === before) break;
    }
    doScroll();
  }

  function renderInsight(insight) {
    // Urgency pill
    const urgency = insight.urgency || "normal";
    urgencyBadge.className = `urgency-pill ${urgency}`;
    urgencyBadge.textContent = urgency === "high" ? "緊急行動" : (urgency === "medium" ? "待辦關注" : "狀態正常");

    const summary = insight.summary || "暫無對話重點摘要。";
    const actionItems = insight.action_items || [];
    const importantFiles = insight.important_files || [];
    const suggestedReplies = insight.suggested_replies || [];

    const pendingActions = actionItems.map((item, idx) => ({ item, idx })).filter((x) => !x.item.done);
    const doneActions = actionItems.map((item, idx) => ({ item, idx })).filter((x) => x.item.done);

    const renderActionCard = ({ item, idx }) => {
      const srcMid = escapeHtml(item.source_message_id || item.message_id || "");
      return `
        <div class="action-item-card p-${item.priority} ${item.done ? 'done' : ''}" data-idx="${idx}" data-src-msg-id="${srcMid}">
          <div class="action-item-header">
            <label style="display:flex;align-items:center;cursor:pointer;" class="js-stop-jump">
              <input type="checkbox" class="action-checkbox" data-idx="${idx}" ${item.done ? 'checked' : ''} />
              <span class="action-category-tag">${getCategoryLabel(item.category)}</span>
            </label>
            <span class="action-priority-badge ${item.priority}">${(item.priority || "medium").toUpperCase()}</span>
          </div>
          <div class="action-item-title js-jump-msg ${item.done ? 'done' : ''}" data-msg-id="${srcMid}" title="點擊跳轉至該則對話">${escapeHtml(item.title)}</div>
          <div class="action-item-footer">
            <span>👤 ${escapeHtml(item.assignee || "團隊")}</span>
            <span>⏳ ${escapeHtml(item.due_hint || "無指定期限")}</span>
          </div>
        </div>
      `;
    };

    let actionItemsHtml = "";
    if (actionItems.length === 0) {
      actionItemsHtml = '<p style="font-size:12px;color:var(--text-sub);">對話中未偵測到明確期限、金流或待辦要求。</p>';
    } else {
      const visiblePending = pendingActions.slice(0, 6);
      const hiddenPending = pendingActions.slice(6);
      actionItemsHtml = visiblePending.map(renderActionCard).join("");
      if (hiddenPending.length > 0) {
        actionItemsHtml += `
          <details class="insight-collapse-group">
            <summary>展開其餘 ${hiddenPending.length} 項待處理項目</summary>
            <div style="display:flex;flex-direction:column;gap:8px;margin-top:8px;">
              ${hiddenPending.map(renderActionCard).join("")}
            </div>
          </details>
        `;
      }
      if (doneActions.length > 0) {
        actionItemsHtml += `
          <details class="insight-collapse-group">
            <summary>✓ 已完成（${doneActions.length} 項・已自動收合）</summary>
            <div style="display:flex;flex-direction:column;gap:8px;margin-top:8px;">
              ${doneActions.map(renderActionCard).join("")}
            </div>
          </details>
        `;
      }
    }

    // Compact Media Status (replaces long noisy file-inspection list)
    const archivedFiles = importantFiles.filter((f) => f.status === "archived");
    const pendingFiles = importantFiles.filter((f) => f.status !== "archived");
    const renderFileRow = (f) => {
      const fMid = escapeHtml(f.message_id || "");
      return `
        <div class="file-health-item js-jump-msg" data-msg-id="${fMid}" title="點擊跳轉至該則檔案訊息" style="cursor:pointer;">
          <span class="file-health-name" title="${escapeHtml(f.file_name)}">${escapeHtml(f.file_name)}</span>
          <span class="file-health-status ${f.status}">
            ${f.status === "archived" ? "🛡️ 已歸檔" : "⏳ 待下載"}
          </span>
        </div>
      `;
    };

    let filesHtml = "";
    if (importantFiles.length === 0) {
      filesHtml = '<p style="font-size:12px;color:var(--text-sub);">本聊天室暫無附件或媒體流通。</p>';
    } else {
      const summaryBar = `
        <div class="media-health-summary-bar">
          <span>🛡️ 已永久歸檔 <strong>${archivedFiles.length}</strong>・待補齊 <strong>${pendingFiles.length}</strong></span>
          ${pendingFiles.length > 0 ? '<button type="button" class="btn btn-sm btn-accent js-insight-upgrade-now">⚡ 立即補齊</button>' : ""}
        </div>
      `;
      const topPending = pendingFiles.slice(0, 8);
      const restPending = pendingFiles.slice(8);
      let listHtml = topPending.map(renderFileRow).join("");
      if (restPending.length > 0) {
        listHtml += `<details class="insight-collapse-group"><summary>展開其餘 ${restPending.length} 筆待補齊項目</summary><div style="margin-top:6px;">${restPending.map(renderFileRow).join("")}</div></details>`;
      }
      if (archivedFiles.length > 0) {
        listHtml += `<details class="insight-collapse-group"><summary>🛡️ 已永久保存檔案（${archivedFiles.length} 筆）</summary><div style="margin-top:6px;">${archivedFiles.slice(0, 20).map(renderFileRow).join("")}</div></details>`;
      }
      filesHtml = summaryBar + listHtml;
    }

    // Suggested Replies HTML (NO inline onclick quoting bugs!)
    let repliesHtml = suggestedReplies.length === 0
      ? '<p style="font-size:12px;color:var(--text-sub);">暫無建議回覆草稿。</p>'
      : suggestedReplies.map((r, idx) => `
      <div class="suggested-reply-card">
        <div class="suggested-reply-header">
          <span class="reply-label">${escapeHtml(r.label)}</span>
          <span class="reply-tone">${escapeHtml(r.tone)}</span>
        </div>
        <div class="reply-text">${escapeHtml(r.text)}</div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          <button type="button" class="copy-reply-btn js-copy-reply" data-reply-idx="${idx}">
            📋 複製回覆
          </button>
          <button type="button" class="copy-reply-btn js-stage-line-reply" data-reply-idx="${idx}">
            ✍️ 填入 LINE
          </button>
        </div>
      </div>
    `).join("");

    insightContainer.innerHTML = `
      <!-- Summary -->
      <div class="insight-section" style="margin-bottom:10px;">
        <div class="insight-section-title">
          <span>📌 對話重點摘要</span>
          <span class="engine-badge">${escapeHtml(insight.engine_used || "local-smart-rules")}</span>
        </div>
        <div class="summary-text">${escapeHtml(summary)}</div>
      </div>

      <!-- Right-Panel 3 Mini-Tabs (No More Endless Vertical Scrolling) -->
      <div class="insight-tabs-bar">
        <button type="button" class="insight-tab-btn ${activeInsightTab === "replies" ? "active" : ""}" data-insight-tab="replies">💡 草稿 (${suggestedReplies.length})</button>
        <button type="button" class="insight-tab-btn ${activeInsightTab === "actions" ? "active" : ""}" data-insight-tab="actions">✅ 待辦 (${pendingActions.length})</button>
        <button type="button" class="insight-tab-btn ${activeInsightTab === "files" ? "active" : ""}" data-insight-tab="files">🛡️ 媒體 (${archivedFiles.length}/${importantFiles.length})</button>
      </div>

      <div class="insight-tab-pane" data-insight-pane="replies" style="display:${activeInsightTab === "replies" ? "block" : "none"};">
        <div class="suggested-reply-cards">${repliesHtml}</div>
      </div>

      <div class="insight-tab-pane" data-insight-pane="actions" style="display:${activeInsightTab === "actions" ? "block" : "none"};">
        <div class="action-items-list">${actionItemsHtml}</div>
      </div>

      <div class="insight-tab-pane" data-insight-pane="files" style="display:${activeInsightTab === "files" ? "block" : "none"};">
        <div class="file-health-list">${filesHtml}</div>
      </div>
    `;

    // Wire mini-tabs
    insightContainer.querySelectorAll(".insight-tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeInsightTab = btn.getAttribute("data-insight-tab") || "replies";
        insightContainer.querySelectorAll(".insight-tab-btn").forEach((b) => {
          b.classList.toggle("active", b.getAttribute("data-insight-tab") === activeInsightTab);
        });
        insightContainer.querySelectorAll(".insight-tab-pane").forEach((p) => {
          p.style.display = p.getAttribute("data-insight-pane") === activeInsightTab ? "block" : "none";
        });
      });
    });

    // Wire reliable Copy Reply & Stage-to-LINE handlers (zero inline-onclick quoting bugs)
    insightContainer.querySelectorAll(".js-copy-reply").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = parseInt(btn.getAttribute("data-reply-idx"), 10);
        const replyObj = suggestedReplies[idx];
        if (replyObj && replyObj.text) {
          window.copySuggestedReply(replyObj.text);
        }
      });
    });
    insightContainer.querySelectorAll(".js-stage-line-reply").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = parseInt(btn.getAttribute("data-reply-idx"), 10);
        const replyObj = suggestedReplies[idx];
        if (replyObj && replyObj.text) {
          openLineReplyModal(replyObj.text);
        }
      });
    });

    // Wire Click-to-Jump from Action Items and Media Status rows
    insightContainer.querySelectorAll(".js-jump-msg").forEach((el) => {
      el.addEventListener("click", (e) => {
        if (e.target.closest(".js-stop-jump") || e.target.closest("input")) return;
        const mid = el.getAttribute("data-msg-id") || "";
        jumpToMessageInChat(mid, el.textContent || "");
      });
    });

    // Wire 1-click Upgrade button in Media Status tab
    const upgBtn = insightContainer.querySelector(".js-insight-upgrade-now");
    if (upgBtn && typeof triggerUpgradeOriginals === "function") {
      upgBtn.addEventListener("click", () => triggerUpgradeOriginals(currentChatId));
    }

    // Wire action item check-off listeners
    insightContainer.querySelectorAll(".action-checkbox").forEach(chk => {
      chk.addEventListener("change", async (e) => {
        const idx = parseInt(e.target.getAttribute("data-idx"), 10);
        const done = e.target.checked;
        try {
          const res = await fetch(`/api/insights/${encodeURIComponent(currentChatId)}/action-status`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action_index: idx, done: done }),
          });
          if (!res.ok) throw new Error("待辦狀態更新失敗");
          const updatedInsight = await res.json();
          renderInsight(updatedInsight);
          fetchStatus();
          showToast(done ? t("actionDone") : t("actionUndone"), done ? "✅" : "⏳");
        } catch (err) {
          showToast("更新失敗: " + err.message, "❌");
        }
      });
    });
  }

  function getCategoryLabel(cat) {
    switch (cat) {
      case "deadline": return "📅 期限交付";
      case "finance": return "💰 款項報價";
      case "question": return "❓ 關鍵提問";
      case "task": return "🔨 任務指派";
      default: return "📌 重點項目";
    }
  }

  // Event Listeners
  // 1. Filter Tabs
  filterTabs.forEach(tab => {
    tab.addEventListener("click", () => {
      filterTabs.forEach(t => t.classList.remove("active"));
      tab.classList.add("active");
      chatFilter = tab.getAttribute("data-filter");
      fetchChats();
    });
  });

  // 2. Chat Search Input
  let chatSearchTimeout = null;
  chatSearchInput.addEventListener("input", (e) => {
    clearTimeout(chatSearchTimeout);
    chatSearchTimeout = setTimeout(() => {
      chatSearchQuery = e.target.value.trim();
      fetchChats();
    }, 200);
  });

  // 3. Global Search Input
  let globalSearchTimeout = null;
  globalSearchInput.addEventListener("input", (e) => {
    const val = e.target.value.trim();
    globalSearchClear.style.display = val ? "block" : "none";
    clearTimeout(globalSearchTimeout);
    globalSearchTimeout = setTimeout(() => {
      globalSearchQuery = val;
      loadCenterContent();
    }, 250);
  });

  globalSearchClear.addEventListener("click", () => {
    globalSearchInput.value = "";
    globalSearchClear.style.display = "none";
    globalSearchQuery = "";
    loadCenterContent();
  });

  centerContent.addEventListener("scroll", loadOlderMessagesIfNearTop, { passive: true });

  // 4. View Tabs
  viewTabs.forEach(tab => {
    tab.addEventListener("click", () => {
      viewTabs.forEach(t => t.classList.remove("active"));
      tab.classList.add("active");
      activeTab = tab.getAttribute("data-tab");
      loadCenterContent();
    });
  });

  // 5. Center Monitoring Toggle
  centerMonitorToggle.addEventListener("change", async (e) => {
    if (!currentChatId) return;
    const isChecked = e.target.checked;
    try {
      const res = await fetch(`/api/chats/${encodeURIComponent(currentChatId)}/monitor`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          monitored: isChecked,
          auto_backup_media: isChecked,
          auto_analyze: isChecked,
        }),
      });
      if (res.ok) {
        showToast(isChecked ? "已開啟自動監控與防過期備份！" : "已關閉監控備份", isChecked ? "🛡️" : "⏸️");
        fetchStatus();
        fetchChats();
        if (isChecked) {
          loadChatInsight(currentChatId);
        }
      }
    } catch (err) {
      showToast("更新監控設定失敗", "❌");
    }
  });

  // 6. Date Filter Buttons
  btnApplyDateFilter.addEventListener("click", () => {
    dateFrom = dateFilterFrom.value;
    dateTo = dateFilterTo.value;
    loadCenterContent();
  });

  btnResetFilter.addEventListener("click", () => {
    dateFilterFrom.value = "";
    dateFilterTo.value = "";
    dateFrom = "";
    dateTo = "";
    loadCenterContent();
  });

  // 7. Seed Demo Data Helper & Button
  async function triggerSeedDemo() {
    if (btnSeedDemo) {
      btnSeedDemo.disabled = true;
      btnSeedDemo.innerHTML = "<span>⏳</span> 載入中...";
    }
    try {
      const res = await fetch("/api/demo/seed", { method: "POST" });
      if (res.ok) {
        if (helpModal) helpModal.style.display = "none";
        showToast("真實範例對話、相片、影片與合約已成功建立！", "✨");
        await fetchStatus();
        await fetchChats();
        if (chatsCache.length > 0) {
          selectChat(chatsCache[0]);
        }
      } else {
        showToast("範例載入失敗", "❌");
      }
    } catch (err) {
      showToast("載入出錯: " + err.message, "❌");
    } finally {
      if (btnSeedDemo) {
        btnSeedDemo.disabled = false;
        btnSeedDemo.innerHTML = `<span class="btn-icon">✨</span> <span id="txtBtnSeedDemo">${t("btnSeedDemo")}</span>`;
      }
    }
  }

  if (btnSeedDemo) {
    btnSeedDemo.addEventListener("click", () => triggerSeedDemo());
  }

  // Manual LINE Sync Button in Top Header with live stopwatch timer
  if (btnManualSync) {
    btnManualSync.addEventListener("click", async () => {
      btnManualSync.disabled = true;
      if (globalSyncBanner) globalSyncBanner.style.setProperty("display", "flex", "important");

      const timer = createProgressTimer((timeStr) => {
        btnManualSync.innerHTML = `<span><span class="spin-icon">⏳</span></span> ${currentLang === "en" ? "Syncing" : "同步中"} (${timeStr})...`;
        if (globalSyncBannerText) {
          globalSyncBannerText.textContent = currentLang === "en"
            ? `Syncing local LINE database & media... Elapsed ${timeStr} (Application is actively working, please wait)`
            : `正在同步本機 LINE 最新對話紀錄與防過期媒體... 已耗時 ${timeStr}（程式持續運作中，請稍候）`;
        }
      });

      try {
        const res = await fetch("/api/sync-mcp", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ days: 0 }),
        });
        const data = await res.json();
        const totalDuration = timer.stop();

        if (res.ok && data.success) {
          const sr = data.sync_result || {};
          if (globalSyncBannerText) {
            globalSyncBannerText.textContent = currentLang === "en"
              ? `✅ Sync complete in ${totalDuration}! (${sr.chats_synced || 0} chats, ${sr.messages_synced || 0} msgs)`
              : `✅ 本機 LINE 同步完成！共耗時 ${totalDuration}（同步 ${sr.chats_synced || 0} 個聊天室、${sr.messages_synced || 0} 則訊息）`;
          }
          if (globalSyncBannerBadge) {
            globalSyncBannerBadge.textContent = currentLang === "en" ? "Finished" : "完成";
            globalSyncBannerBadge.style.background = "var(--accent-green)";
          }
          setTimeout(() => {
            if (globalSyncBanner) globalSyncBanner.style.setProperty("display", "none", "important");
            if (globalSyncBannerBadge) {
              globalSyncBannerBadge.textContent = currentLang === "en" ? "In Progress" : "進行中";
              globalSyncBannerBadge.style.background = "var(--accent-blue)";
            }
          }, 4000);

          showToast(
            `LINE 手動同步完成（耗時 ${totalDuration}）！同步 ${sr.chats_synced || 0} 個聊天室、${sr.messages_synced || 0} 則訊息，歸檔 ${sr.media_archived || 0} 件媒體！`,
            "🔄"
          );
          await fetchStatus();
          await fetchChats();
          if (currentChatId) {
            loadCenterContent();
            loadChatInsight(currentChatId);
          } else if (chatsCache.length > 0) {
            selectChat(chatsCache[0]);
          }
        } else {
          timer.stop();
          if (globalSyncBanner) globalSyncBanner.style.setProperty("display", "none", "important");
          showToast(data.error || "手動同步未完成，請確認本機 LINE 是否已開啟", "⚠️");
        }
      } catch (err) {
        timer.stop();
        if (globalSyncBanner) globalSyncBanner.style.setProperty("display", "none", "important");
        showToast("同步出錯: " + err.message, "❌");
      } finally {
        btnManualSync.disabled = false;
        btnManualSync.innerHTML = `<span class="btn-icon">🔄</span> <span id="txtBtnManualSync">${t("btnManualSync")}</span>`;
      }
    });
  }

  if (btnClearDemo) {
    btnClearDemo.addEventListener("click", async () => {
      btnClearDemo.disabled = true;
      try {
        const res = await fetch("/api/demo/clear", { method: "POST" });
        const data = await res.json();
        if (res.ok && data.success) {
          const cr = data.clear_result || {};
          showToast(`已清除 ${cr.deleted_count || 0} 個測試範例聊天室！`, "🗑️");
          currentChatId = null;
          currentChat = null;
          if (btnExportReport) btnExportReport.disabled = true;
          if (btnOpenInLine) btnOpenInLine.disabled = true;
          if (btnUpgradeOriginals) btnUpgradeOriginals.disabled = true;
          if (btnComposeLineReply) btnComposeLineReply.disabled = true;
          if (btnDeleteChat) btnDeleteChat.disabled = true;
          centerMonitorToggle.disabled = true;
          centerMonitorToggle.checked = false;
          await fetchStatus();
          await fetchChats();
          if (chatsCache.length > 0) {
            selectChat(chatsCache[0]);
          } else {
            activeChatTitle.textContent = t("noChatSelected");
            activeChatSubtitle.textContent = t("noChatSelectedSub");
            loadCenterContent();
            insightContainer.innerHTML = `
              <div class="empty-state">
                <div class="empty-icon">🤖</div>
                <h3>尚無分析資料</h3>
                <p>選擇左側聊天室並開啟監控，AI 將即時提取對話摘要、重要待辦與建議回覆。</p>
              </div>
            `;
          }
        } else {
          showToast("清除範例資料失敗", "❌");
        }
      } catch (err) {
        showToast("清除範例失敗: " + err.message, "❌");
      } finally {
        btnClearDemo.disabled = false;
      }
    });
  }

  if (btnDeleteChat) {
    btnDeleteChat.addEventListener("click", () => {
      if (!currentChatId) return;
      deleteChatById(currentChatId, currentChat ? currentChat.chat_name : currentChatId);
    });
  }

  // About & Update Modal Handlers
  let latestDownloadUrl = "";
  let latestReleasePageUrl = "https://github.com/SanHsien/line-vault/releases";
  let repoHomeUrl = "https://github.com/SanHsien/line-vault";

  async function openSystemBrowser(targetUrl) {
    const url = targetUrl || repoHomeUrl;
    try {
      const res = await fetch("/api/open-url", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
      });
      if (res.ok) {
        showToast(currentLang === "en" ? "Opened in system default browser" : "已使用系統預設瀏覽器開啟 GitHub 網頁", "🌐");
      } else {
        window.open(url, "_blank");
      }
    } catch (e) {
      window.open(url, "_blank");
    }
  }

  if (aboutRepoLink) {
    aboutRepoLink.addEventListener("click", (e) => {
      e.preventDefault();
      openSystemBrowser(repoHomeUrl);
    });
  }


  async function openAboutModal() {
    if (!aboutModal) return;
    if (settingsModal) settingsModal.style.display = "none";
    if (helpModal) helpModal.style.display = "none";
    aboutModal.style.display = "flex";
    try {
      const res = await fetch("/api/about");
      if (res.ok) {
        const info = await res.json();
        if (aboutVersion) aboutVersion.textContent = `v${info.version || ""}`;
        if (aboutAuthor) aboutAuthor.textContent = info.author || "SanHsien";
        if (aboutLicense) aboutLicense.textContent = info.license || "MIT License";
        if (aboutRepoLink) {
          aboutRepoLink.textContent = info.github_repo || "SanHsien/line-vault";
          aboutRepoLink.href = info.github_repo_url || repoHomeUrl;
        }
        repoHomeUrl = info.github_repo_url || repoHomeUrl;
        latestReleasePageUrl = info.github_releases_url || latestReleasePageUrl;
        latestDownloadUrl = info.download_exe_url || "";
      }
    } catch (e) {
      // Keep default values
    }
  }

  if (btnOpenAbout && aboutModal) {
    btnOpenAbout.addEventListener("click", () => openAboutModal());
    if (btnCloseAbout) {
      btnCloseAbout.addEventListener("click", () => {
        aboutModal.style.display = "none";
      });
    }
    aboutModal.addEventListener("click", (e) => {
      if (e.target === aboutModal) {
        aboutModal.style.display = "none";
      }
    });
  }

  if (btnCheckUpdate) {
    btnCheckUpdate.addEventListener("click", async () => {
      btnCheckUpdate.disabled = true;
      btnCheckUpdate.innerHTML = "<span>⏳ 正在檢查 GitHub Releases...</span>";
      if (updateStatusBox) {
        updateStatusBox.textContent = "正在連線至 GitHub 檢查最新版本...";
      }
      try {
        const res = await fetch("/api/check-update");
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        if (data.download_exe_url) latestDownloadUrl = data.download_exe_url;
        if (data.release_url) latestReleasePageUrl = data.release_url;
        if (updateStatusBox) {
          const statusColor = data.has_update ? "var(--accent-amber)" : "var(--accent-green)";
          updateStatusBox.innerHTML = `
            <div style="font-weight:700;color:${statusColor};margin-bottom:4px;">
              ${data.has_update ? "🚀 發現新版本！" : "✅ 目前已是最新版本"}
            </div>
            <div>目前版本：<b>v${escapeHtml(data.current_version || "")}</b> ｜ 最新版本：<b>v${escapeHtml(data.latest_version || data.current_version || "")}</b></div>
            <div style="color:var(--text-muted);margin-top:4px;">${escapeHtml(data.message || (data.has_update ? "請點擊右方綠色按鈕一鍵下載最新版。" : "您的 LINE Vault 處於最新狀態。"))}</div>
          `;
        }
        showToast(data.message || "已完成版本更新檢查", data.has_update ? "🚀" : "✅");
      } catch (err) {
        if (updateStatusBox) {
          updateStatusBox.innerHTML = `
            <div style="font-weight:700;color:var(--accent-amber);margin-bottom:4px;">⚠️ 檢查更新連線逾時</div>
            <div style="color:var(--text-muted);font-size:12px;">無法直接連線至 GitHub API (${escapeHtml(err.message)})。您可以直接至官方 Releases 頁面下載最新版。</div>
          `;
        }
        showToast("檢查更新連線異常: " + err.message, "⚠️");
      } finally {
        btnCheckUpdate.disabled = false;
        btnCheckUpdate.innerHTML = "<span>🔄 檢查更新</span>";
      }
    });
  }

  if (btnDownloadUpdate) {
    btnDownloadUpdate.addEventListener("click", async () => {
      btnDownloadUpdate.disabled = true;
      btnDownloadUpdate.innerHTML = "<span>⏳ 正在下載最新執行檔...</span>";
      try {
        const res = await fetch("/api/download-update", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ download_url: latestDownloadUrl }),
        });
        const data = await res.json();
        if (res.ok && data.success) {
          if (updateStatusBox) {
            updateStatusBox.innerHTML = `
              <div style="font-weight:700;color:var(--accent-green);">✅ 最新版執行檔已下載完成！</div>
              <div style="margin-top:4px;">儲存路徑：<code>${escapeHtml(data.saved_path)}</code> (${formatBytes(data.size_bytes)})</div>
            `;
          }
          showToast(`已下載至 ${data.saved_path}`, "⬇️");
        } else {
          throw new Error(data.error || "下載失敗");
        }
      } catch (err) {
        if (updateStatusBox) {
          updateStatusBox.innerHTML = `
            <div style="font-weight:700;color:var(--accent-red);margin-bottom:4px;">❌ 下載失敗</div>
            <div style="color:var(--text-muted);">${escapeHtml(err.message || "下載失敗")}</div>
          `;
        }
        showToast("一鍵下載失敗: " + err.message, "❌");
      } finally {
        btnDownloadUpdate.disabled = false;
        btnDownloadUpdate.innerHTML = "<span>⬇️ 一鍵下載最新執行檔至 Downloads</span>";
      }
    });
  }

  // 8. Analyze All Button
  btnAnalyzeAll.addEventListener("click", async () => {
    btnAnalyzeAll.disabled = true;
    btnAnalyzeAll.innerHTML = "<span>⏳</span> 分析中...";
    try {
      const res = await fetch("/api/analyze-all", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lang: currentLang }),
      });
      if (res.ok) {
        const data = await res.json();
        showToast(`已完成 ${data.analyzed_count} 個監控聊天室分析！`, "⚡");
        fetchStatus();
        if (currentChatId) {
          loadChatInsight(currentChatId);
        }
      }
    } catch (err) {
      showToast("批次分析失敗", "❌");
    } finally {
      btnAnalyzeAll.disabled = false;
      btnAnalyzeAll.innerHTML = '<span class="btn-icon">⚡</span> 重新分析全部';
    }
  });

  // 9. Single Chat Refresh Analysis Button
  btnRefreshAnalysis.addEventListener("click", async () => {
    if (!currentChatId) return;
    btnRefreshAnalysis.disabled = true;
    try {
      const res = await fetch(`/api/analyze/${encodeURIComponent(currentChatId)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lang: currentLang }),
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.error || "分析失敗");
      }
      const insight = await res.json();
      renderInsight(insight);
      showToast("聊天室 AI 分析已刷新！", "⚡");
    } catch (err) {
      showToast("分析錯誤: " + err.message, "❌");
    } finally {
      btnRefreshAnalysis.disabled = false;
    }
  });

  // 10. Settings & Sync Modal + Help Modal Handlers
  async function refreshWhisperStatusUI() {
    if (!whisperModelStatusText) return;
    try {
      const res = await fetch("/api/whisper/status");
      if (!res.ok) return;
      const ws = await res.json();
      if (selectWhisperModel && ws.selected_model) {
        selectWhisperModel.value = ws.selected_model;
      }
      const cur = (ws.models || []).find(m => m.model_name === ws.selected_model);
      const installedTxt = cur && cur.installed
        ? "✅ 已在本機通過 SHA-256 驗證就緒"
        : "⬇️ 尚未下載（將於首次轉文字或手動點擊下載時自動下載並驗 SHA-256）";
      const ffmpegTxt = ws.ffmpeg_available ? "ffmpeg 已就緒" : "目前無 ffmpeg（WAV 可直接離線轉譯）";
      whisperModelStatusText.innerHTML = `模型目錄：<code>${escapeHtml(ws.models_dir || "")}</code><br>選定模型 <b>${escapeHtml(ws.selected_model || "base")}</b>：${installedTxt} ｜ ${ffmpegTxt}`;
    } catch (e) {
      // Keep default info text
    }
  }

  async function saveSettings(patch) {
    try {
      const res = await fetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      if (res.ok) {
        const updated = await res.json();
        hasGeminiApiKey = Boolean(updated.has_gemini_api_key);
        return updated;
      }
    } catch (e) {
      // Background save silent error handling
    }
    return null;
  }

  async function openSettingsModal() {
    if (!settingsModal) return;
    if (helpModal) helpModal.style.display = "none";
    settingsModal.style.display = "flex";
    inputLineDataDir.value = localStorage.getItem("line_vault_line_data_dir") || "";
    inputTargetChatName.value = localStorage.getItem("line_vault_target_chat") || "";

    try {
      const res = await fetch("/api/status");
      if (res.ok) {
        const data = await res.json();
        hasGeminiApiKey = Boolean(data.has_gemini_api_key);
        settingsVaultDir.textContent = data.vault_dir || "line-vault";
        settingsFts5.textContent = data.fts5_enabled ? "已啟用 (毫秒級搜尋)" : "未支援 (使用 LIKE 模式)";
        const cb = (data.line_desktop && data.line_desktop.client_build) || {};
        if (cb.found) {
          const verLabel = cb.version || cb.file_version || "未知版本";
          const compatNote = cb.verified ? "已驗證相容" : "新版未列白名單，仍可同步";
          settingsLineStatus.textContent = `LINE ${verLabel} (${compatNote})`;
        } else {
          settingsLineStatus.textContent = data.line_detected ? "已偵測到本機 LINE 資料" : "未偵測到 (可手動指定路徑)";
        }
        if (!inputLineDataDir.value && data.line_path) {
          inputLineDataDir.value = data.line_path;
        }
      }
    } catch (e) {
      settingsVaultDir.textContent = "無法取得狀態";
    }

    try {
      const resSet = await fetch("/api/settings");
      if (resSet.ok) {
        const cfg = await resSet.json();
        if (inputMediaStorageDir) inputMediaStorageDir.value = cfg.media_storage_dir || "";
        if (inputLineDownloadDir) inputLineDownloadDir.value = cfg.line_download_dir || "";
        if (selectMediaSubfolderMode) selectMediaSubfolderMode.value = cfg.media_subfolder_mode || "flat";
        if (chkAutoStickers) chkAutoStickers.checked = !!cfg.auto_download_stickers;
        if (chkAutoImages) chkAutoImages.checked = !!cfg.auto_download_images;
        if (chkAutoVideos) chkAutoVideos.checked = !!cfg.auto_download_videos;
        if (chkAutoFiles) chkAutoFiles.checked = !!cfg.auto_download_files;
        const chkObsAutoDownload = document.getElementById("chkObsAutoDownload");
        if (chkObsAutoDownload) chkObsAutoDownload.checked = cfg.obs_auto_download_enabled !== false;
        if (toggleAutoSyncOnStartup) toggleAutoSyncOnStartup.checked = cfg.auto_sync_on_startup !== false;
        if (toggleAutoUpdate) toggleAutoUpdate.checked = !!cfg.auto_update_enabled;
        if (inputAutoUpdateInterval) inputAutoUpdateInterval.value = cfg.auto_update_interval_minutes || 5;

        if (selectWhisperModel) selectWhisperModel.value = cfg.whisper_model_name || "base";
        if (selectLlmMode) selectLlmMode.value = cfg.llm_mode || "local_rules";
        if (inputLlmEndpoint) inputLlmEndpoint.value = cfg.llm_endpoint_url || "http://127.0.0.1:11434/v1";
        if (inputLlmModel) inputLlmModel.value = cfg.llm_model || "";
        if (inputLlmApiKey) {
          inputLlmApiKey.value = "";
          inputLlmApiKey.placeholder = cfg.has_llm_api_key ? "已於本機儲存金鑰（輸入新值即可覆寫）" : "選填・僅存於本機設定";
        }
        if (chkLlmEgressConfirmed) chkLlmEgressConfirmed.checked = !!cfg.llm_egress_confirmed;
        refreshLlmEndpointUI();

        hasGeminiApiKey = Boolean(cfg.has_gemini_api_key);
        if (geminiKeyStatusBadge) {
          geminiKeyStatusBadge.textContent = hasGeminiApiKey ? "已儲存於本機（功能已顯示）" : "尚未設定（功能隱藏中）";
          geminiKeyStatusBadge.className = hasGeminiApiKey ? "tag-green" : "tag-blue";
        }
        if (inputGeminiApiKey) {
          inputGeminiApiKey.value = "";
          inputGeminiApiKey.placeholder = hasGeminiApiKey ? "已於本機儲存金鑰（輸入新值即可覆寫）" : "輸入 Gemini API Key（僅存於本機 settings.json）";
        }
        if (inputGeminiModel) inputGeminiModel.value = cfg.gemini_model || "gemini-2.5-flash";

        if (toggleCloudMirrorEnabled) toggleCloudMirrorEnabled.checked = !!cfg.cloud_mirror_enabled;
        if (selectCloudMirrorMode) selectCloudMirrorMode.value = cfg.cloud_mirror_mode || "webhook";
        if (inputCloudMirrorEndpoint) inputCloudMirrorEndpoint.value = cfg.cloud_mirror_endpoint || "";
        if (inputCloudMirrorRange) inputCloudMirrorRange.value = cfg.cloud_mirror_sheet_range || "LINE_Vault!A1";
        if (inputCloudMirrorToken) {
          inputCloudMirrorToken.value = "";
          inputCloudMirrorToken.placeholder = cfg.has_cloud_mirror_token ? "已於本機儲存 Token（輸入新值即可覆寫）" : "僅存於本機設定";
        }
        if (cloudMirrorStatusBox) {
          const lastSync = cfg.cloud_mirror_last_synced_at ? `｜上次同步：${cfg.cloud_mirror_last_synced_at}` : "";
          cloudMirrorStatusBox.textContent = cfg.cloud_mirror_enabled
            ? `目前狀態：已啟用外送鏡像（模式：${cfg.cloud_mirror_mode || "webhook"}，外送前自動脫敏）${lastSync}`
            : "目前狀態：預設關閉（純本機運作）。";
        }
      }
    } catch (e) {
      // Settings read fallback
    }

    refreshWhisperStatusUI();
  }

  if (chkAutoStickers) chkAutoStickers.addEventListener("change", (e) => saveSettings({ auto_download_stickers: e.target.checked }));
  if (chkAutoImages) chkAutoImages.addEventListener("change", (e) => saveSettings({ auto_download_images: e.target.checked }));
  if (chkAutoVideos) chkAutoVideos.addEventListener("change", (e) => saveSettings({ auto_download_videos: e.target.checked }));
  if (chkAutoFiles) chkAutoFiles.addEventListener("change", (e) => saveSettings({ auto_download_files: e.target.checked }));
  const chkObsAutoDownload = document.getElementById("chkObsAutoDownload");
  if (chkObsAutoDownload) chkObsAutoDownload.addEventListener("change", (e) => saveSettings({ obs_auto_download_enabled: e.target.checked }));
  if (inputMediaStorageDir) inputMediaStorageDir.addEventListener("change", (e) => saveSettings({ media_storage_dir: e.target.value.trim() }));
  if (inputLineDownloadDir) inputLineDownloadDir.addEventListener("change", (e) => saveSettings({ line_download_dir: e.target.value.trim() }));
  if (selectMediaSubfolderMode) {
    selectMediaSubfolderMode.addEventListener("change", async (e) => {
      await saveSettings({ media_subfolder_mode: e.target.value });
      showToast(
        currentLang === "en"
          ? "Subfolder layout saved (existing files stay put unless you click Organize Existing)"
          : "已儲存分層方式（新歸檔即套用；既有檔案保留原位，可按「整理既有檔案」遷移）",
        "🗂️"
      );
    });
  }
  if (btnMigrateMediaLayout) {
    btnMigrateMediaLayout.addEventListener("click", async () => {
      try {
        btnMigrateMediaLayout.disabled = true;
        if (selectMediaSubfolderMode) {
          await saveSettings({ media_subfolder_mode: selectMediaSubfolderMode.value });
        }
        const res = await fetch("/api/settings/migrate-layout", { method: "POST" });
        const data = await res.json();
        if (!res.ok || !data.success) throw new Error(data.error || "遷移失敗");
        const m = data.migration || {};
        showToast(
          currentLang === "en"
            ? `Layout organized (${m.mode}): moved ${m.moved_files || 0} files, ${m.already_aligned || 0} already aligned`
            : `分層整理完成（${m.mode}）：搬移 ${m.moved_files || 0} 個實體檔、更新 ${m.updated_records || 0} 筆紀錄（${m.already_aligned || 0} 筆原已對齊）`,
          "✅"
        );
        if (currentChatId) loadCenterContent();
      } catch (err) {
        showToast("整理既有檔案失敗: " + err.message, "❌");
      } finally {
        btnMigrateMediaLayout.disabled = false;
      }
    });
  }
  if (inputAutoUpdateInterval) inputAutoUpdateInterval.addEventListener("change", (e) => saveSettings({ auto_update_interval_minutes: parseInt(e.target.value, 10) || 5 }));

  // Whisper model selection & SHA-256 verified download
  if (selectWhisperModel) {
    selectWhisperModel.addEventListener("change", async (e) => {
      await saveSettings({ whisper_model_name: e.target.value });
      await refreshWhisperStatusUI();
      showToast(`已切換離線 Whisper 模型為 ${e.target.value}`, "🎙️");
    });
  }
  if (btnDownloadWhisperModel) {
    btnDownloadWhisperModel.addEventListener("click", async () => {
      const modelName = selectWhisperModel ? selectWhisperModel.value : "base";
      btnDownloadWhisperModel.disabled = true;
      btnDownloadWhisperModel.textContent = "⏳ 下載與 SHA-256 驗證中...";
      try {
        await saveSettings({ whisper_model_name: modelName });
        const res = await fetch("/api/whisper/download-model", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ model_name: modelName }),
        });
        const data = await res.json();
        if (!res.ok || !data.success) throw new Error(data.error || "下載失敗");
        await refreshWhisperStatusUI();
        showToast(`Whisper ${modelName} 模型下載並通過 SHA-256 驗證`, "✅");
      } catch (err) {
        showToast("模型下載/驗證失敗: " + err.message, "❌");
      } finally {
        btnDownloadWhisperModel.disabled = false;
        btnDownloadWhisperModel.innerHTML = "<span>⬇️ 下載／校驗模型</span>";
      }
    });
  }

  // Custom LLM endpoint settings
  if (selectLlmMode) selectLlmMode.addEventListener("change", refreshLlmEndpointUI);
  if (inputLlmEndpoint) inputLlmEndpoint.addEventListener("input", refreshLlmEndpointUI);
  if (btnClearLlmKey) {
    btnClearLlmKey.addEventListener("click", async () => {
      await saveSettings({ clear_llm_api_key: true });
      if (inputLlmApiKey) {
        inputLlmApiKey.value = "";
        inputLlmApiKey.placeholder = "選填・僅存於本機設定";
      }
      showToast("已清除本機儲存的自訂 LLM 金鑰", "🗑️");
    });
  }
  if (btnSaveAiLlmSettings) {
    btnSaveAiLlmSettings.addEventListener("click", async () => {
      const patch = {
        llm_mode: selectLlmMode ? selectLlmMode.value : "local_rules",
        llm_endpoint_url: inputLlmEndpoint ? inputLlmEndpoint.value.trim() : "",
        llm_model: inputLlmModel ? inputLlmModel.value.trim() : "",
        llm_egress_confirmed: chkLlmEgressConfirmed ? chkLlmEgressConfirmed.checked : false,
      };
      if (inputLlmApiKey && inputLlmApiKey.value.trim()) {
        patch.llm_api_key = inputLlmApiKey.value.trim();
      }
      const updated = await saveSettings(patch);
      if (updated) {
        if (inputLlmApiKey) {
          inputLlmApiKey.value = "";
          inputLlmApiKey.placeholder = updated.has_llm_api_key ? "已於本機儲存金鑰（輸入新值即可覆寫）" : "選填・僅存於本機設定";
        }
        refreshLlmEndpointUI();
        showToast("已儲存 AI 分析端點設定", "💾");
      }
    });
  }

  // Gemini Vision settings & secret visibility control
  if (btnClearGeminiKey) {
    btnClearGeminiKey.addEventListener("click", async () => {
      const updated = await saveSettings({ clear_gemini_api_key: true });
      if (inputGeminiApiKey) {
        inputGeminiApiKey.value = "";
        inputGeminiApiKey.placeholder = "輸入 Gemini API Key（僅存於本機 settings.json）";
      }
      hasGeminiApiKey = Boolean(updated && updated.has_gemini_api_key);
      if (geminiKeyStatusBadge) {
        geminiKeyStatusBadge.textContent = "尚未設定（功能隱藏中）";
        geminiKeyStatusBadge.className = "tag-blue";
      }
      if (currentChatId) loadCenterContent();
      showToast("已清除本機 Gemini API 金鑰（萃取按鈕已隱藏）", "🗑️");
    });
  }
  if (btnSaveGeminiSettings) {
    btnSaveGeminiSettings.addEventListener("click", async () => {
      const patch = {
        gemini_model: inputGeminiModel ? inputGeminiModel.value.trim() : "gemini-2.5-flash",
      };
      if (inputGeminiApiKey && inputGeminiApiKey.value.trim()) {
        patch.gemini_api_key = inputGeminiApiKey.value.trim();
      }
      const updated = await saveSettings(patch);
      if (updated) {
        hasGeminiApiKey = Boolean(updated.has_gemini_api_key);
        if (geminiKeyStatusBadge) {
          geminiKeyStatusBadge.textContent = hasGeminiApiKey ? "已儲存於本機（功能已顯示）" : "尚未設定（功能隱藏中）";
          geminiKeyStatusBadge.className = hasGeminiApiKey ? "tag-green" : "tag-blue";
        }
        if (inputGeminiApiKey) {
          inputGeminiApiKey.value = "";
          inputGeminiApiKey.placeholder = hasGeminiApiKey ? "已於本機儲存金鑰（輸入新值即可覆寫）" : "輸入 Gemini API Key（僅存於本機 settings.json）";
        }
        if (currentChatId) loadCenterContent();
        showToast("已儲存 Gemini 視覺萃取設定", "💾");
      }
    });
  }

  // Google Drive / Sheets opt-in Cloud Mirror handlers
  async function persistCloudMirrorSettings() {
    const patch = {
      cloud_mirror_enabled: toggleCloudMirrorEnabled ? toggleCloudMirrorEnabled.checked : false,
      cloud_mirror_mode: selectCloudMirrorMode ? selectCloudMirrorMode.value : "webhook",
      cloud_mirror_endpoint: inputCloudMirrorEndpoint ? inputCloudMirrorEndpoint.value.trim() : "",
      cloud_mirror_sheet_range: inputCloudMirrorRange ? inputCloudMirrorRange.value.trim() : "LINE_Vault!A1",
    };
    if (inputCloudMirrorToken && inputCloudMirrorToken.value.trim()) {
      patch.cloud_mirror_token = inputCloudMirrorToken.value.trim();
    }
    const updated = await saveSettings(patch);
    if (updated && inputCloudMirrorToken) {
      inputCloudMirrorToken.value = "";
      inputCloudMirrorToken.placeholder = updated.has_cloud_mirror_token ? "已於本機儲存 Token（輸入新值即可覆寫）" : "僅存於本機設定";
    }
    return updated;
  }

  if (btnClearCloudToken) {
    btnClearCloudToken.addEventListener("click", async () => {
      await saveSettings({ clear_cloud_mirror_token: true });
      if (inputCloudMirrorToken) {
        inputCloudMirrorToken.value = "";
        inputCloudMirrorToken.placeholder = "僅存於本機設定";
      }
      showToast("已清除雲端鏡像 Bearer Token", "🗑️");
    });
  }
  if (btnSaveCloudMirrorSettings) {
    btnSaveCloudMirrorSettings.addEventListener("click", async () => {
      const updated = await persistCloudMirrorSettings();
      if (updated && cloudMirrorStatusBox) {
        cloudMirrorStatusBox.textContent = updated.cloud_mirror_enabled
          ? `已儲存設定（外送鏡像已啟用・外送前自動脫敏）`
          : "已儲存設定（外送鏡像目前維持關閉）。";
      }
      showToast("已儲存雲端鏡像設定", "💾");
    });
  }
  if (btnPreviewCloudMirror) {
    btnPreviewCloudMirror.addEventListener("click", async () => {
      try {
        await persistCloudMirrorSettings();
        const res = await fetch("/api/cloud-mirror/preview", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ chat_id: currentChatId || "" }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "預覽失敗");
        const rc = data.redaction_counts || {};
        if (cloudMirrorStatusBox) {
          cloudMirrorStatusBox.innerHTML = `<b>脫敏預覽：</b>待鏡像 ${data.chat_count || 0} 個聊天室、${data.message_count || 0} 則訊息；已遮罩 <b>${rc.total || 0}</b> 處機敏欄位（身分證 ${rc.tw_id || 0}、手機 ${rc.phone || 0}、Email ${rc.email || 0}、卡號 ${rc.card || 0}、密鑰 ${rc.secret || 0}）。`;
        }
      } catch (err) {
        if (cloudMirrorStatusBox) cloudMirrorStatusBox.textContent = `預覽失敗: ${err.message}`;
      }
    });
  }
  if (btnSyncCloudMirror) {
    btnSyncCloudMirror.addEventListener("click", async () => {
      btnSyncCloudMirror.disabled = true;
      btnSyncCloudMirror.textContent = "⏳ 外送鏡像中...";
      try {
        await persistCloudMirrorSettings();
        const res = await fetch("/api/cloud-mirror/sync", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ chat_id: currentChatId || "" }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "鏡像失敗");
        const rc = data.redaction_counts || {};
        if (cloudMirrorStatusBox) {
          cloudMirrorStatusBox.textContent = `已完成鏡像（${data.mode}）：送出 ${data.messages_mirrored || 0} 則脫敏訊息（共遮罩 ${rc.total || 0} 處機敏欄位），時間 ${data.synced_at || ""}`;
        }
        showToast("已完成脫敏雲端鏡像同步", "☁️");
      } catch (err) {
        if (cloudMirrorStatusBox) cloudMirrorStatusBox.textContent = `外送未執行: ${err.message}`;
        showToast("雲端鏡像失敗: " + err.message, "⚠️");
      } finally {
        btnSyncCloudMirror.disabled = false;
        btnSyncCloudMirror.textContent = "☁️ 立即外送脫敏鏡像";
      }
    });
  }

  // Gemini Confirm Modal Listeners
  if (chkGeminiUploadConsent && btnConfirmGeminiExtract) {
    chkGeminiUploadConsent.addEventListener("change", (e) => {
      btnConfirmGeminiExtract.disabled = !e.target.checked;
    });
  }
  if (btnCloseGeminiModal) btnCloseGeminiModal.addEventListener("click", closeGeminiConfirmModal);
  if (btnCancelGeminiExtract) btnCancelGeminiExtract.addEventListener("click", closeGeminiConfirmModal);
  if (geminiConfirmModal) {
    geminiConfirmModal.addEventListener("click", (e) => {
      if (e.target === geminiConfirmModal) closeGeminiConfirmModal();
    });
  }
  if (btnConfirmGeminiExtract) {
    btnConfirmGeminiExtract.addEventListener("click", async () => {
      if (!pendingGeminiMediaId || !chkGeminiUploadConsent || !chkGeminiUploadConsent.checked) return;
      const targetId = pendingGeminiMediaId;
      btnConfirmGeminiExtract.disabled = true;
      btnConfirmGeminiExtract.textContent = "⏳ 呼叫 Gemini Function Calling...";
      try {
        const res = await fetch(`/api/media/${encodeURIComponent(targetId)}/extract-fields`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            confirmed: true,
            user_note: inputGeminiUserNote ? inputGeminiUserNote.value.trim() : "",
            lang: currentLang,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "萃取失敗");
        closeGeminiConfirmModal();
        showToast("已完成收據／合約結構化欄位萃取", "🧾");
        loadCenterContent();
      } catch (err) {
        showToast("Gemini 萃取失敗: " + err.message, "❌");
      } finally {
        btnConfirmGeminiExtract.disabled = false;
        btnConfirmGeminiExtract.textContent = "確認送出並萃取";
      }
    });
  }

  if (btnPickMediaDir) {
    btnPickMediaDir.addEventListener("click", async () => {
      try {
        btnPickMediaDir.disabled = true;
        const res = await fetch("/api/pick-folder", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ initial_dir: inputMediaStorageDir ? inputMediaStorageDir.value.trim() : "" }),
        });
        const data = await res.json();
        if (data.selected_path && inputMediaStorageDir) {
          inputMediaStorageDir.value = data.selected_path;
          saveSettings({ media_storage_dir: data.selected_path });
          showToast("媒體存放目錄已更新: " + data.selected_path, "📂");
        }
      } catch (err) {
        showToast("無法開啟目錄選擇器: " + err.message, "⚠️");
      } finally {
        btnPickMediaDir.disabled = false;
      }
    });
  }

  if (btnPickDownloadDir) {
    btnPickDownloadDir.addEventListener("click", async () => {
      try {
        btnPickDownloadDir.disabled = true;
        const res = await fetch("/api/pick-folder", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ initial_dir: inputLineDownloadDir ? inputLineDownloadDir.value.trim() : "" }),
        });
        const data = await res.json();
        if (data.selected_path && inputLineDownloadDir) {
          inputLineDownloadDir.value = data.selected_path;
          await saveSettings({ line_download_dir: data.selected_path });
          showToast("已設定 LINE 批次下載監看資料夾: " + data.selected_path, "📥");
        }
      } catch (err) {
        showToast("無法開啟目錄選擇器: " + err.message, "⚠️");
      } finally {
        btnPickDownloadDir.disabled = false;
      }
    });
  }

  if (btnOpenSettings && settingsModal) {
    btnOpenSettings.addEventListener("click", () => openSettingsModal());

    btnCloseSettings.addEventListener("click", () => {
      settingsModal.style.display = "none";
    });

    settingsModal.addEventListener("click", (e) => {
      if (e.target === settingsModal) {
        settingsModal.style.display = "none";
      }
    });
  }

  if (btnOpenHelp && helpModal) {
    btnOpenHelp.addEventListener("click", () => {
      helpModal.style.display = "flex";
    });
    if (btnCloseHelp) {
      btnCloseHelp.addEventListener("click", () => {
        helpModal.style.display = "none";
      });
    }
    helpModal.addEventListener("click", (e) => {
      if (e.target === helpModal) {
        helpModal.style.display = "none";
      }
    });
    if (btnHelpSeedDemo) {
      btnHelpSeedDemo.addEventListener("click", () => triggerSeedDemo());
    }
    if (btnHelpOpenSettings) {
      btnHelpOpenSettings.addEventListener("click", () => openSettingsModal());
    }
  }

  // Sync Built-in Native Engine Button in Modal with live stopwatch timer
  if (btnModalSyncMcp) {
    btnModalSyncMcp.addEventListener("click", async () => {
      btnModalSyncMcp.disabled = true;
      if (syncModalTimerNotice) syncModalTimerNotice.style.display = "block";

      const timer = createProgressTimer((timeStr) => {
        btnModalSyncMcp.innerHTML = `<span>⏳</span> ${currentLang === "en" ? "Syncing" : "內建引擎同步中"} (${timeStr})...`;
        if (syncModalTimerText) {
          syncModalTimerText.textContent = currentLang === "en"
            ? `Elapsed ${timeStr} (Decrypting SQLite database & archiving stickers/media, working steadily...)`
            : `已耗時 ${timeStr}（正在解密本機 LINE 資料庫與永久歸檔貼圖媒體，程式持續運行中，請稍候...）`;
        }
      });

      const chatName = inputTargetChatName.value.trim() || null;
      const cacheDir = inputLineDataDir.value.trim() || null;

      localStorage.setItem("line_vault_line_data_dir", inputLineDataDir.value.trim());
      localStorage.setItem("line_vault_target_chat", inputTargetChatName.value.trim());

      try {
        const res = await fetch("/api/sync-mcp", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            chat_name: chatName,
            days: 0,
            cache_dir: cacheDir,
          }),
        });
        const data = await res.json();
        const totalDuration = timer.stop();

        if (res.ok && data.success) {
          const sr = data.sync_result || {};
          if (syncModalTimerNotice) syncModalTimerNotice.style.display = "none";
          if (settingsModal) settingsModal.style.display = "none";
          showToast(
            `內建引擎同步完成（耗時 ${totalDuration}）！全時間範圍同步 ${sr.chats_synced || 0} 個聊天室、${sr.messages_synced || 0} 則紀錄，永久歸檔 ${sr.media_archived || 0} 件媒體！`,
            "🔐"
          );
          await fetchStatus();
          await fetchChats();
          if (chatsCache.length > 0 && !currentChatId) {
            selectChat(chatsCache[0]);
          } else if (currentChatId) {
            loadCenterContent();
            loadChatInsight(currentChatId);
          }
        } else {
          timer.stop();
          if (syncModalTimerNotice) syncModalTimerNotice.style.display = "none";
          showToast(data.error || "同步失敗，請檢查設定與 LINE 目錄", "❌");
        }
      } catch (err) {
        timer.stop();
        if (syncModalTimerNotice) syncModalTimerNotice.style.display = "none";
        showToast("同步出錯: " + err.message, "❌");
      } finally {
        btnModalSyncMcp.disabled = false;
        btnModalSyncMcp.innerHTML = "<span>🔐 同步 LINE 資料庫與快取 (內建引擎)</span>";
      }
    });
  }

  // Scan Line Cache Button in Modal with live stopwatch timer
  if (btnModalScanLine) {
    btnModalScanLine.addEventListener("click", async () => {
      btnModalScanLine.disabled = true;
      if (syncModalTimerNotice) syncModalTimerNotice.style.display = "block";

      const timer = createProgressTimer((timeStr) => {
        btnModalScanLine.innerHTML = `<span>⏳</span> ${currentLang === "en" ? "Scanning" : "正在掃描快取"} (${timeStr})...`;
        if (syncModalTimerText) {
          syncModalTimerText.textContent = currentLang === "en"
            ? `Elapsed ${timeStr} (Scanning and restoring LINE local cached assets, please wait...)`
            : `已耗時 ${timeStr}（正在掃描與還原 LINE 本機快取媒體檔案，請稍候...）`;
        }
      });

      const cacheDir = inputLineDataDir.value.trim() || "";
      localStorage.setItem("line_vault_line_data_dir", cacheDir);

      try {
        const res = await fetch("/api/scan-line", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ cache_dir: cacheDir }),
        });
        const data = await res.json();
        const totalDuration = timer.stop();

        if (res.ok && data.success) {
          const sr = data.scan_result || {};
          if (syncModalTimerNotice) syncModalTimerNotice.style.display = "none";
          showToast(
            `快取掃描完成（耗時 ${totalDuration}）：檢查 ${sr.files_inspected || 0} 檔、歸檔 ${sr.media_imported || 0} 件媒體！`,
            "🔄"
          );
          await fetchStatus();
          await fetchChats();
          if (chatsCache.length > 0 && !currentChatId) {
            selectChat(chatsCache[0]);
          } else if (currentChatId) {
            loadCenterContent();
          }
        } else {
          timer.stop();
          if (syncModalTimerNotice) syncModalTimerNotice.style.display = "none";
          showToast(data.error || "找不到指定的快取目錄", "⚠️");
        }
      } catch (err) {
        timer.stop();
        if (syncModalTimerNotice) syncModalTimerNotice.style.display = "none";
        showToast("快取掃描出錯: " + err.message, "❌");
      } finally {
        btnModalScanLine.disabled = false;
        btnModalScanLine.innerHTML = "<span>🔄 掃描本機 LINE 快取資料夾</span>";
      }
    });
  }

  // Auto-update UI Timer + live background-sync change watcher
  let autoUpdateIntervalTimer = null;
  let lastKnownSyncFingerprint = "";
  let liveSyncWatcherTimer = null;

  async function refreshUiAfterBackgroundSync() {
    await fetchChats();
    if (currentChatId) {
      await loadCenterContent();
      loadChatInsight(currentChatId);
    }
  }

  function startLiveSyncWatcher() {
    if (liveSyncWatcherTimer) return;
    liveSyncWatcherTimer = setInterval(async () => {
      try {
        const res = await fetch("/api/status");
        if (!res.ok) return;
        const data = await res.json();
        const stats = data.stats || {};
        const syncSeq = (data.startup_sync && data.startup_sync.sync_seq) || 0;
        const fp = `${syncSeq}|${stats.total_chats || 0}|${stats.total_messages || 0}|${stats.total_media || 0}`;
        if (lastKnownSyncFingerprint && fp !== lastKnownSyncFingerprint) {
          lastKnownSyncFingerprint = fp;
          await fetchStatus();
          await refreshUiAfterBackgroundSync();
        } else if (!lastKnownSyncFingerprint) {
          lastKnownSyncFingerprint = fp;
        }
      } catch (_e) {
        // Ignore transient polling errors
      }
    }, 20000);
  }
  startLiveSyncWatcher();

  function updateAutoUpdateSchedule(enabled, intervalMin = 5) {
    if (autoUpdateIntervalTimer) {
      clearInterval(autoUpdateIntervalTimer);
      autoUpdateIntervalTimer = null;
    }
    if (enabled) {
      const ms = Math.max(1, intervalMin) * 60000;
      autoUpdateIntervalTimer = setInterval(async () => {
        try {
          await fetchStatus();
          await refreshUiAfterBackgroundSync();
        } catch (e) {
          // Background UI refresh error recovery
        }
      }, ms);
    }
  }

  if (toggleAutoSyncOnStartup) {
    toggleAutoSyncOnStartup.addEventListener("change", (e) => {
      const isChecked = e.target.checked;
      saveSettings({ auto_sync_on_startup: isChecked });
      showToast(
        isChecked ? "已啟用開啟程式時自動增量同步新訊息" : "已關閉開啟程式時自動同步",
        isChecked ? "🚀" : "⏸️"
      );
    });
  }

  if (toggleAutoUpdate) {
    toggleAutoUpdate.addEventListener("change", (e) => {
      const isChecked = e.target.checked;
      const intervalMin = parseInt(inputAutoUpdateInterval ? inputAutoUpdateInterval.value : "5", 10) || 5;
      saveSettings({ auto_update_enabled: isChecked });
      updateAutoUpdateSchedule(isChecked, intervalMin);
      showToast(isChecked ? `已啟用每 ${intervalMin} 分鐘背景自動更新` : "已關閉背景自動更新", isChecked ? "⏱️" : "⏸️");
    });
  }

  // 11. Theme (System / Light / Dark) & Language Toggle
  let currentThemeMode = localStorage.getItem("line_vault_theme") || "system";
  const systemLightMedia = window.matchMedia ? window.matchMedia("(prefers-color-scheme: light)") : null;

  function applyTheme(mode) {
    currentThemeMode = ["system", "light", "dark"].includes(mode) ? mode : "system";
    localStorage.setItem("line_vault_theme", currentThemeMode);

    let effectiveTheme = currentThemeMode;
    if (currentThemeMode === "system") {
      effectiveTheme = (systemLightMedia && systemLightMedia.matches) ? "light" : "dark";
    }
    document.documentElement.setAttribute("data-theme", effectiveTheme);

    if (themeToggleIcon && themeToggleLabel) {
      if (currentThemeMode === "system") {
        themeToggleIcon.textContent = "🌓";
        themeToggleLabel.textContent = currentLang === "en" ? "System" : "跟隨系統";
      } else if (currentThemeMode === "light") {
        themeToggleIcon.textContent = "☀️";
        themeToggleLabel.textContent = currentLang === "en" ? "Light" : "亮白主題";
      } else {
        themeToggleIcon.textContent = "🌙";
        themeToggleLabel.textContent = currentLang === "en" ? "Dark" : "深色主題";
      }
    }

    themeOptBtns.forEach(btn => {
      if (btn.getAttribute("data-theme-mode") === currentThemeMode) {
        btn.classList.add("active");
      } else {
        btn.classList.remove("active");
      }
    });
  }

  if (systemLightMedia && systemLightMedia.addEventListener) {
    systemLightMedia.addEventListener("change", () => {
      if (currentThemeMode === "system") {
        applyTheme("system");
      }
    });
  }

  if (btnThemeToggle) {
    btnThemeToggle.addEventListener("click", () => {
      const order = ["system", "light", "dark"];
      const nextMode = order[(order.indexOf(currentThemeMode) + 1) % order.length];
      applyTheme(nextMode);
      const labelMap = {
        system: currentLang === "en" ? "Theme: Follow System" : "外觀主題：🌓 跟隨系統",
        light: currentLang === "en" ? "Theme: Light Mode" : "外觀主題：☀️ 亮白主題",
        dark: currentLang === "en" ? "Theme: Dark Mode" : "外觀主題：🌙 深色主題",
      };
      showToast(labelMap[nextMode], nextMode === "light" ? "☀️" : (nextMode === "dark" ? "🌙" : "🌓"));
    });
  }

  themeOptBtns.forEach(btn => {
    btn.addEventListener("click", () => {
      const mode = btn.getAttribute("data-theme-mode") || "system";
      applyTheme(mode);
      const labelMap = {
        system: currentLang === "en" ? "Theme: Follow System" : "外觀主題：🌓 跟隨系統",
        light: currentLang === "en" ? "Theme: Light Mode" : "外觀主題：☀️ 亮白主題",
        dark: currentLang === "en" ? "Theme: Dark Mode" : "外觀主題：🌙 深色主題",
      };
      showToast(labelMap[mode], mode === "light" ? "☀️" : (mode === "dark" ? "🌙" : "🌓"));
    });
  });

  if (btnLangToggle) {
    btnLangToggle.addEventListener("click", () => {
      currentLang = currentLang === "zh-TW" ? "en" : "zh-TW";
      localStorage.setItem("line_vault_lang", currentLang);
      updateLanguageUI();
      applyTheme(currentThemeMode);
      if (currentChatId) {
        loadChatInsight(currentChatId);
      }
      loadCenterContent();
      showToast(currentLang === "en" ? "Switched to English" : "已切換為繁體中文", "🌐");
    });
  }

  // 12. One-Click Chat Report Export Button
  if (btnExportReport) {
    btnExportReport.addEventListener("click", async () => {
      if (!currentChatId) return;
      btnExportReport.disabled = true;
      try {
        const res = await fetch(`/api/export/${encodeURIComponent(currentChatId)}?fmt=markdown`);
        if (!res.ok) throw new Error("匯出報告失敗");
        const blob = await res.blob();
        const disposition = res.headers.get("Content-Disposition") || "";
        let filename = `line_vault_report_${currentChatId}.md`;
        const utf8Match = disposition.match(/filename\*=UTF-8''([^;\s]+)/i);
        const asciiMatch = disposition.match(/filename="?([^";]+)"?/);
        if (utf8Match && utf8Match[1]) {
          try {
            filename = decodeURIComponent(utf8Match[1]);
          } catch (e) {
            filename = utf8Match[1];
          }
        } else if (asciiMatch && asciiMatch[1]) {
          filename = asciiMatch[1];
        }
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        window.URL.revokeObjectURL(url);
        showToast(t("exportSuccess"), "📥");
      } catch (err) {
        showToast("匯出錯誤: " + err.message, "❌");
      } finally {
        btnExportReport.disabled = false;
      }
    });
  }

  // 13. GUI Text Import Handlers
  let selectedImportFileContent = "";
  let selectedImportFileName = "";

  if (btnTriggerFileSelect && inputChatTxtFile) {
    btnTriggerFileSelect.addEventListener("click", () => {
      inputChatTxtFile.click();
    });

    inputChatTxtFile.addEventListener("change", (e) => {
      const file = e.target.files[0];
      if (!file) return;
      selectedImportFileName = file.name;
      const reader = new FileReader();
      reader.onload = (event) => {
        const buffer = event.target.result;
        let decoded = "";
        try {
          const utf8Decoder = new TextDecoder("utf-8", { fatal: true });
          decoded = utf8Decoder.decode(buffer);
        } catch (utf8Err) {
          try {
            const big5Decoder = new TextDecoder("big5");
            decoded = big5Decoder.decode(buffer);
          } catch (fallbackErr) {
            const lenientDecoder = new TextDecoder("utf-8");
            decoded = lenientDecoder.decode(buffer);
          }
        }
        selectedImportFileContent = decoded;
        if (importFileStatus) {
          importFileStatus.textContent = `已選擇: ${file.name} (${formatBytes(file.size)})`;
          importFileStatus.style.color = "var(--accent-green)";
        }
        if (btnImportTxt) btnImportTxt.disabled = false;
      };
      reader.onerror = () => {
        showToast("檔案讀取失敗", "❌");
      };
      reader.readAsArrayBuffer(file);
    });
  }

  if (btnImportTxt) {
    btnImportTxt.addEventListener("click", async () => {
      if (!selectedImportFileContent) {
        showToast("請先選擇要匯入的 .txt 檔案", "⚠️");
        return;
      }
      btnImportTxt.disabled = true;
      if (importTimerNotice) importTimerNotice.style.display = "block";

      const timer = createProgressTimer((timeStr) => {
        btnImportTxt.innerHTML = `<span>⏳ ${currentLang === "en" ? "Importing" : "正在解析並匯入"} (${timeStr})...</span>`;
        if (importTimerText) {
          importTimerText.textContent = currentLang === "en"
            ? `Elapsed ${timeStr} (Parsing messages and running AI analysis, please wait...)`
            : `已耗時 ${timeStr}（正在解析文字對話並執行 AI 智慧分析，程式正常運作中，請稍候...）`;
        }
      });

      const chatName = inputImportChatName ? (inputImportChatName.value.trim() || selectedImportFileName.replace(/\.txt$/i, "")) : selectedImportFileName;
      try {
        const res = await fetch("/api/import-text", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            chat_name: chatName,
            text_content: selectedImportFileContent,
            auto_analyze: true,
          }),
        });
        const data = await res.json();
        const totalDuration = timer.stop();

        if (res.ok && data.success) {
          const ir = data.import_result || {};
          if (importTimerNotice) importTimerNotice.style.display = "none";
          showToast(
            `匯入成功（耗時 ${totalDuration}）！聊天室「${ir.chat_name}」匯入 ${ir.imported_messages} 則對話，AI 已分析！`,
            "📄"
          );
          if (settingsModal) settingsModal.style.display = "none";
          await fetchStatus();
          await fetchChats();
          if (ir.chat_id) {
            const importedChat = chatsCache.find(c => c.chat_id === ir.chat_id);
            if (importedChat) {
              selectChat(importedChat);
            }
          }
        } else {
          timer.stop();
          if (importTimerNotice) importTimerNotice.style.display = "none";
          showToast(data.error || "匯入失敗，請確認檔案格式", "❌");
        }
      } catch (err) {
        timer.stop();
        if (importTimerNotice) importTimerNotice.style.display = "none";
        showToast("匯入錯誤: " + err.message, "❌");
      } finally {
        btnImportTxt.disabled = false;
        btnImportTxt.innerHTML = `<span>${t("txtStartImport")}</span>`;
      }
    });
  }

  // Purge any third-party browser extension DOM nodes appended to body
  function purgeInjectedExtensionNodes() {
    const allowedIds = new Set([
      "settingsModal",
      "helpModal",
      "aboutModal",
      "conceptHelpModal",
      "geminiConfirmModal",
      "lineReplyModal",
      "mediaLightboxModal",
      "singleMsgAiModal",
      "toastContainer",
    ]);
    Array.from(document.body.children).forEach((el) => {
      if (el.tagName === "SCRIPT") return;
      if (el.classList.contains("app-header") || el.classList.contains("main-layout")) return;
      if (allowedIds.has(el.id)) return;
      el.remove();
    });
  }
  purgeInjectedExtensionNodes();
  if (typeof MutationObserver !== "undefined") {
    const extObserver = new MutationObserver(() => purgeInjectedExtensionNodes());
    extObserver.observe(document.body, { childList: true });
  }


  // ==========================================================================
  // Concept / Feature Explanation Tooltip Modals (?)
  // ==========================================================================
  const conceptHelpModal = document.getElementById("conceptHelpModal");
  const conceptModalTitle = document.getElementById("conceptModalTitle");
  const conceptModalBody = document.getElementById("conceptModalBody");
  const btnCloseConceptHelp = document.getElementById("btnCloseConceptHelp");
  const btnConfirmConceptHelp = document.getElementById("btnConfirmConceptHelp");

  const HELP_TOPICS = {
    manual_sync: {
      title_zh: "🔄 手動同步 LINE 訊息",
      title_en: "🔄 Manual LINE Sync",
      badge_zh: "即時雙向比對",
      badge_en: "Instant Local Scan",
      body_zh: `
        <p><b>手動同步會執行以下動作：</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li><b>解密本機 SQLite 資料庫</b>：讀取 Windows 桌面版 LINE 的最新聊天紀錄、成員暱稱與訊息。</li>
          <li><b>自動防過期歸檔</b>：掃描本機快取與暫存，將最新相片、影片、貼圖及檔案解密備份至本地金庫。</li>
          <li><b>AI 智慧重整</b>：更新統計數據、待辦清單與對話摘要。</li>
        </ul>
        <div class="concept-help-tip">💡 建議在重要對話或接收大量檔案後點擊一次，確保所有內容已永久儲存在您的電腦中。</div>
      `,
      body_en: `
        <p><b>Manual Sync performs the following:</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li><b>Decrypts Local SQLite DB</b>: Reads latest chats, member names, and messages from Windows LINE client.</li>
          <li><b>Automatic Anti-Expiration Backup</b>: Scans cache/downloads and archives photos, videos, stickers, and files to your local vault.</li>
          <li><b>AI Insights</b>: Updates action items, metrics, and conversation summaries.</li>
        </ul>
        <div class="concept-help-tip">💡 Tip: Run a manual sync after receiving important photos or files to guarantee permanent local protection.</div>
      `
    },
    cached_pending: {
      title_zh: "⏳ 什麼是「待快取備份」？如何批次補齊高畫質原檔？",
      title_en: "⏳ Pending Original Backup & One-Click Batch Upgrade",
      badge_tone: "amber",
      badge_icon: "⏳",
      badge_zh: "縮圖已永久保存・原檔待補齊",
      badge_en: "Thumbnail Secured・Original Pending",
      body_zh: `
        <p><b>為什麼這筆媒體目前顯示「⏳ 待快取備份」？</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li><b>縮圖已第一時間永久防過期保存</b>：LINE 桌面版預設只自動同步預覽縮圖，本系統已將縮圖解密寫入硬碟，即使超過 LINE 官方 14～30 天期限也不會變灰破圖。</li>
          <li><b>背景全自動打撈升級</b>：每次啟動增量同步與每 5 分鐘背景巡檢時，LINE Vault 都會自動掃描本機雙層加密快取（<code>Cache/.../m/&lt;hex&gt;/</code>）、<code>.edb</code> 已下載路徑與您的 <code>Downloads</code> 資料夾，發現原檔即<b>全自動升級為「🛡️ 已永久防過期備份」</b>（免手動逐張點開）。</li>
          <li><b>未快取原檔的 3 秒整批補齊法</b>：若 LINE 雲端尚未過期，請點下方「<b>💬 在 LINE 開啟此聊天室</b>」→ 點聊天室右上角 <code>≡</code> → <b>「照片・影片」或「檔案」→ 全選 → 下載</b>，存檔後點「<b>⚡ 立即掃描補齊原檔</b>」即可整批自動配對歸檔！</li>
        </ul>
        <div class="concept-help-actions">
          <button type="button" class="btn btn-sm btn-outline" data-concept-action="open-line">💬 在 LINE 開啟此聊天室（全選下載）</button>
          <button type="button" class="btn btn-sm btn-primary" data-concept-action="upgrade-now">⚡ 立即掃描快取與下載資料夾補齊原檔</button>
          <button type="button" class="btn btn-sm btn-outline" data-concept-action="pick-and-upgrade">📂 指定批次下載資料夾補齊...</button>
        </div>
        <div class="concept-help-tip">💡 若訊息已超過 LINE 伺服器保存期限（約 14～30 天）且從未載入過原檔，雲端原檔已由官方清除，但您金庫內的預覽圖仍會永久保留。</div>
      `,
      body_en: `
        <p><b>Why does this item show 'Pending Cache Backup'?</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li><b>Thumbnail Permanently Secured</b>: Desktop LINE only syncs thumbnails by default. LINE Vault has already saved the thumbnail so it will never turn grey after 14-30 days.</li>
          <li><b>Automatic Background Promotion</b>: Every startup and 5-minute sync automatically inspects 2-level E2EE cache buckets (<code>Cache/.../m/&lt;hex&gt;/</code>), <code>.edb</code> local paths, and your <code>Downloads</code> folder to promote originals to <b>'🛡️ Permanently Archived'</b>.</li>
          <li><b>3-Second Batch Download (No One-by-One Clicking)</b>: Click <b>'Open Chat in LINE'</b> below -> top-right menu <code>≡</code> -> <b>Photos/Videos or Files -> Select All -> Download</b>, then click <b>'Scan & Upgrade Originals Now'</b>!</li>
        </ul>
        <div class="concept-help-actions">
          <button type="button" class="btn btn-sm btn-outline" data-concept-action="open-line">💬 Open Chat in LINE (Batch Save)</button>
          <button type="button" class="btn btn-sm btn-primary" data-concept-action="upgrade-now">⚡ Scan Cache & Downloads Now</button>
          <button type="button" class="btn btn-sm btn-outline" data-concept-action="pick-and-upgrade">📂 Choose Batch Download Folder...</button>
        </div>
      `
    },
    archived_media: {
      title_zh: "🛡️ 什麼是「已永久保存」？",
      title_en: "🛡️ What is 'Permanently Archived'?",
      badge_zh: "100% 永久防過期",
      badge_en: "100% Anti-Expiration Safe",
      body_zh: `
        <p><b>此媒體檔案已安全落地儲存：</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li>該照片、影片或檔案已經過解密並完整複製到您的本機資料夾（按聊天室名稱分類）。</li>
          <li><b>即使 LINE 伺服器超過 30 天刪除檔案</b>，或者發送者事後收回/刪除帳號，您電腦硬碟中的檔案依然完整保留。</li>
          <li>隨時可以在「相片牆」、「影片庫」或本地資料夾直接開啟與離線使用。</li>
        </ul>
      `,
      body_en: `
        <p><b>This media file is permanently secured:</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li>The media has been decrypted and stored locally inside your vault directory, sorted by chat name.</li>
          <li><b>Even if LINE servers delete the file after 14-30 days</b>, your local copy remains fully intact and accessible offline.</li>
        </ul>
      `
    },
    auto_download_media: {
      title_zh: "⚙️ 自動下載原檔與媒體機制說明",
      title_en: "⚙️ Automatic Media & Original Download Policy",
      badge_zh: "全自動偵測與歸檔",
      badge_en: "Automated Detection & Storage",
      body_zh: `
        <p><b>各類型媒體的自動下載策略：</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li><b>貼圖 (Stickers)</b>：勾選後由系統直接向官方 CDN 下載原解析度 PNG 透明圖檔，<b>100% 全自動下載</b>。</li>
          <li><b>相片與影片</b>：若本機存有原檔（下載過或本機發送），系統<b>優先自動歸檔完整原檔</b>；若僅有縮圖快取，則自動歸檔縮圖並列為待快取備份。</li>
          <li><b>社群 (OpenChat)</b>：已全面支援自動歸檔社群之所有相片快取與原圖，不受限於加密金鑰。</li>
          <li><b>檔案 (Files)</b>：若您在 LINE 曾另存或開啟過該檔案，系統將自動納入本地金庫備份。</li>
        </ul>
      `,
      body_en: `
        <p><b>Auto-download strategies for each media type:</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li><b>Stickers</b>: 100% automatically downloaded in full resolution from official CDNs.</li>
          <li><b>Photos & Videos</b>: Automatically archives original files if downloaded/cached, otherwise archives thumbnails as safe backup.</li>
          <li><b>OpenChat Communities</b>: Full support for archiving OpenChat media and thumbnails without requiring E2EE keys.</li>
          <li><b>Files</b>: Automatically archives files accessed or saved in LINE.</li>
        </ul>
      `
    },
    media_dir: {
      title_zh: "📂 媒體與貼圖存放根目錄",
      title_en: "📂 Media & Sticker Storage Directory",
      badge_zh: "聊天室名稱自動子目錄",
      badge_en: "Auto-Organized by Chat Name",
      body_zh: `
        <p><b>存放路徑與分類原則：</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li><b>預設路徑</b>：程式所在資料夾下的 <code>line-vault/media</code>。</li>
          <li><b>自動分類</b>：系統會自動抓取真實聊天室名稱（如「里歐酷玩幫」、「家族群」），為每一個聊天室建立獨立的子資料夾。</li>
          <li><b>自訂位置</b>：您可以點擊「選擇資料夾」指定儲存於外接硬碟、OneDrive 或 NAS 路徑。</li>
        </ul>
      `,
      body_en: `
        <p><b>Storage Organization Rules:</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li><b>Default Location</b>: <code>line-vault/media</code> inside the application directory.</li>
          <li><b>Auto-Categorization</b>: Automatically creates subfolders named after each chat (e.g. 'Family Group', 'Leo Deals').</li>
          <li><b>Customization</b>: You can choose an external drive, OneDrive, or NAS path at any time.</li>
        </ul>
      `
    },
    media_subfolder: {
      title_zh: "🗂️ 聊天室媒體子資料夾分層與無損遷移",
      title_en: "🗂️ Media Subfolder Layering & Safe Migration",
      badge_zh: "支援年-月／檔案類型・可重跑遷移",
      badge_en: "Year-Month / File-Type・Idempotent Migration",
      body_zh: `
        <p><b>解決大型群組單一資料夾破千檔案難以瀏覽的問題：</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li><b>預設維持現狀（單層）</b>：維持 <code>聊天室名稱/檔案</code>，完全不變動習慣。</li>
          <li><b>可選分層</b>：可改依 <code>YYYY-MM</code>（年-月）、<code>images / videos / stickers / files</code>（類型）或兩者組合自動分層存放新歸檔媒體。</li>
          <li><b>既有檔案安全原則</b>：切換選單時<b>不會自動搬動既有檔案</b>（舊檔在原位依然正常顯示）；點擊「🗂️ 整理既有檔案」才會執行無損遷移並同步更新資料庫路徑，且支援重複執行。</li>
        </ul>
      `,
      body_en: `
        <p><b>Keep large chat folders easy to browse in File Explorer:</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li><b>Default (Flat)</b>: Keeps <code>ChatName/file</code> unchanged.</li>
          <li><b>Layering Modes</b>: Organize newly archived files under <code>YYYY-MM</code>, <code>images / videos / stickers / files</code>, or both.</li>
          <li><b>Safe Existing Files</b>: Changing the dropdown leaves existing files untouched; click 'Organize Existing' to run an idempotent migration whenever you want.</li>
        </ul>
      `
    },
    sync_engine: {
      title_zh: "🔐 內建 SQLite 引擎同步",
      title_en: "🔐 Built-in SQLite Decryption Engine",
      badge_zh: "高精度對話關聯",
      badge_en: "High-Precision Association",
      body_zh: `
        <p><b>純 Python 內建讀取引擎：</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li>直接以唯讀方式解密 Windows LINE 的 <code>.edb</code> 與 <code>.edb-wal</code> 資料庫。</li>
          <li>能將每一張相片、影片、貼圖與發言者身分、傳送時間、聊天室對話精確關聯，是完整備份的最佳方式。</li>
        </ul>
      `,
      body_en: `
        <p><b>Pure Python Built-in Engine:</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li>Decrypts Windows LINE <code>.edb</code> and WAL databases in memory without external dependencies.</li>
          <li>Precisely associates every photo, video, and sticker with its sender, timestamp, and message context.</li>
        </ul>
      `
    },
    cache_scan: {
      title_zh: "🔄 掃描本機 LINE 快取資料夾",
      title_en: "🔄 Scan Local LINE Cache Directory",
      badge_zh: "快取檔案全盤打撈",
      badge_en: "Deep Cache Recovery",
      body_zh: `
        <p><b>快取目錄深度掃描：</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li>直接掃描 <code>%LOCALAPPDATA%\LINE\Cache</code> 目錄下的所有檔案。</li>
          <li>自動執行單字節 XOR 反混淆解碼，能打撈出即使資料庫已清理、但快取仍殘留的圖片與音訊。</li>
        </ul>
      `,
      body_en: `
        <p><b>Deep Directory Cache Scanning:</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li>Scans all files under <code>%LOCALAPPDATA%\LINE\Cache</code>.</li>
          <li>Applies single-byte XOR deobfuscation to recover orphan images and audio left in the cache.</li>
        </ul>
      `
    },
    import_txt: {
      title_zh: "📄 匯入 LINE 文字對話紀錄 (.txt)",
      title_en: "📄 Import LINE Chat Text Export (.txt)",
      badge_zh: "跨裝置匯入分析",
      badge_en: "Cross-Device Import & Analysis",
      body_zh: `
        <p><b>支援官方聊天紀錄匯出檔：</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li>從 LINE 手機版或電腦版聊天室設定中點選「傳送聊天記錄」，即可取得 <code>.txt</code> 檔案。</li>
          <li>支援全時間無上限訊息解析，自動識別日期、時間、發言人、通話紀錄與附件提示，並生成 AI 智慧摘要。</li>
        </ul>
      `,
      body_en: `
        <p><b>Official LINE Text Export Support:</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li>Export chat history directly from LINE app settings ('Export chat history') to get a <code>.txt</code> file.</li>
          <li>Parses all-time messages without limit, resolving timestamps, senders, and calls with AI summaries.</li>
        </ul>
      `
    },
    auto_update: {
      title_zh: "⏱️ 背景自動更新排程",
      title_en: "⏱️ Background Auto-Update Schedule",
      badge_zh: "無感守護",
      badge_en: "Silent Protection",
      body_zh: `
        <p><b>定時背景同步與防過期保護：</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li>系統會在背景依照您設定的分鐘數間隔（預設 5 分鐘）自動檢查本機 LINE 最新動態。</li>
          <li>新收到的訊息、貼圖與新快取的相片將自動納入金庫，無需手動頻繁點擊同步。</li>
        </ul>
      `,
      body_en: `
        <p><b>Periodic Background Synchronization:</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li>Automatically checks for new LINE messages and media in the background at your set interval (default 5 mins).</li>
          <li>Newly received messages, stickers, and cached photos are automatically secured without manual effort.</li>
        </ul>
      `
    },
    date_filter: {
      title_zh: "📅 時間區間篩選說明",
      title_en: "📅 Date Range Filter Explanation",
      badge_zh: "顯示視圖 Filter",
      badge_en: "Display View Filter Only",
      body_zh: `
        <p><b>全量分析與局部顯示：</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li>此處設定的時間區間<b>僅為中央清單的「顯示 Filter」</b>，讓您專注檢視特定日期的紀錄。</li>
          <li>系統底層的資料庫同步、防過期媒體下載與 AI 分析，均為<b>全時間範圍完整處理，絕不設上限</b>。</li>
        </ul>
      `,
      body_en: `
        <p><b>Full-History Processing vs View Filtering:</b></p>
        <ul style="padding-left:18px;margin:6px 0;">
          <li>The date range here acts purely as a <b>display filter</b> for the view.</li>
          <li>Database synchronization, media archiving, and AI analysis always process <b>all-time history without limits</b>.</li>
        </ul>
      `
    }
  };

  function openConceptHelp(topicKey) {
    if (!conceptHelpModal) return;
    const isEn = (typeof currentLang !== "undefined" && currentLang === "en");
    const topic = HELP_TOPICS[topicKey] || {
      title_zh: "💡 功能說明",
      title_en: "💡 Feature Information",
      badge_zh: "系統說明",
      badge_en: "System Help",
      body_zh: `<p>此功能為 LINE Vault 本地安全歸檔與分析的整合元件，所有操作均在您的 Windows 電腦本地進行，無須上傳外部雲端。</p>`,
      body_en: `<p>This feature operates strictly on your local Windows PC for anti-expiration archiving without cloud reliance.</p>`
    };
    if (conceptModalTitle) {
      conceptModalTitle.textContent = isEn ? (topic.title_en || topic.title_zh) : topic.title_zh;
    }
    if (conceptModalBody) {
      const badgeText = isEn ? (topic.badge_en || topic.badge_zh) : topic.badge_zh;
      const badgeIcon = topic.badge_icon || "📌";
      const badgeClass = topic.badge_tone === "amber" ? "concept-help-badge badge-amber" : "concept-help-badge";
      const htmlBody = isEn ? (topic.body_en || topic.body_zh) : topic.body_zh;
      conceptModalBody.innerHTML = `
        <div class="concept-help-section">
          <div class="${badgeClass}">${escapeHtml(badgeIcon)} ${escapeHtml(badgeText)}</div>
          ${htmlBody}
        </div>
      `;
    }
    conceptHelpModal.style.setProperty("display", "flex", "important");
  }

  function closeConceptHelp() {
    if (conceptHelpModal) conceptHelpModal.style.setProperty("display", "none", "important");
  }

  if (btnCloseConceptHelp) btnCloseConceptHelp.addEventListener("click", closeConceptHelp);
  if (btnConfirmConceptHelp) btnConfirmConceptHelp.addEventListener("click", closeConceptHelp);
  if (conceptHelpModal) {
    conceptHelpModal.addEventListener("click", (e) => {
      if (e.target === conceptHelpModal) closeConceptHelp();
    });
  }

  // Delegate clicks on offline Whisper STT & Gemini extraction buttons inside center pane
  document.addEventListener("click", async (e) => {
    const sttBtn = e.target.closest(".btn-transcribe-audio");
    if (sttBtn) {
      e.preventDefault();
      e.stopPropagation();
      const mediaId = sttBtn.getAttribute("data-media-id");
      if (!mediaId) return;
      sttBtn.disabled = true;
      const origHtml = sttBtn.innerHTML;
      sttBtn.textContent = "⏳ 離線 Whisper 轉譯中...";
      try {
        const res = await fetch(`/api/whisper/transcribe/${encodeURIComponent(mediaId)}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({}),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "語音轉譯失敗");
        showToast(data.cached ? "已載入快取繁中字幕" : "離線語音轉繁中字幕完成", "🎙️");
        loadCenterContent();
      } catch (err) {
        showToast("語音轉文字失敗: " + err.message, "❌");
      } finally {
        sttBtn.disabled = false;
        sttBtn.innerHTML = origHtml;
      }
      return;
    }

    const gemBtn = e.target.closest(".btn-gemini-extract");
    if (gemBtn) {
      e.preventDefault();
      e.stopPropagation();
      const mediaId = gemBtn.getAttribute("data-media-id");
      if (mediaId) openGeminiConfirmModal(mediaId);
    }
  });

  let activeConceptContext = { chatId: "", chatName: "" };

  // Delegate all clicks on .btn-help elements across document
  document.addEventListener("click", (e) => {
    const helpBtn = e.target.closest(".btn-help");
    if (!helpBtn) return;
    e.preventDefault();
    e.stopPropagation();
    const topic = helpBtn.getAttribute("data-help");
    if (topic) {
      activeConceptContext = {
        chatId: helpBtn.getAttribute("data-chat-id") || currentChatId || "",
        chatName: helpBtn.getAttribute("data-chat-name") || (currentChat ? currentChat.chat_name : "") || "",
      };
      openConceptHelp(topic);
    }
  });

  // Initial Load
  // Built-in LINE Desktop Open Chat & Reply Staging / Verified Send
  let activeReplyIdempotencyKey = "";

  function makeReplyIdempotencyKey() {
    return `rv_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
  }

  function syncReplySubmitLabel() {
    if (!btnSubmitLineReply) return;
    btnSubmitLineReply.textContent =
      chkLineReplyAutoSend && chkLineReplyAutoSend.checked
        ? "🚀 送出至 LINE 並驗證本機回執"
        : "✍️ 填入 LINE 輸入框";
  }

  window.openLineReplyModal = function(initialText) {
    if (!currentChatId || !currentChat) {
      showToast("請先選擇左側聊天室", "⚠️");
      return;
    }
    if (!lineReplyModal) return;
    activeReplyIdempotencyKey = makeReplyIdempotencyKey();
    if (lineReplyTargetChatName) lineReplyTargetChatName.textContent = currentChat.chat_name || currentChatId;
    if (inputLineReplyText) inputLineReplyText.value = initialText || "";
    if (chkLineReplyAutoSend) chkLineReplyAutoSend.checked = false;
    syncReplySubmitLabel();
    lineReplyModal.style.display = "flex";
    if (inputLineReplyText) inputLineReplyText.focus();
  };

  if (chkLineReplyAutoSend) {
    chkLineReplyAutoSend.addEventListener("change", syncReplySubmitLabel);
  }
  if (inputLineReplyText) {
    inputLineReplyText.addEventListener("input", () => {
      activeReplyIdempotencyKey = makeReplyIdempotencyKey();
    });
  }
  if (btnComposeLineReply) {
    btnComposeLineReply.addEventListener("click", () => window.openLineReplyModal(""));
  }
  if (btnCloseLineReplyModal) {
    btnCloseLineReplyModal.addEventListener("click", () => {
      if (lineReplyModal) lineReplyModal.style.display = "none";
    });
  }
  if (btnCancelLineReply) {
    btnCancelLineReply.addEventListener("click", () => {
      if (lineReplyModal) lineReplyModal.style.display = "none";
    });
  }
  if (lineReplyModal) {
    lineReplyModal.addEventListener("click", (e) => {
      if (e.target === lineReplyModal) lineReplyModal.style.display = "none";
    });
  }

  const LINE_RETENTION_WINDOW_MS = 30 * 86400 * 1000;

  function isWithinLineRetention(timestampMs) {
    const ts = Number(timestampMs || 0);
    if (!Number.isFinite(ts) || ts <= 0) return false;
    return (Date.now() - ts) <= LINE_RETENTION_WINDOW_MS;
  }

  function formatFetchError(err, fallbackMsg) {
    const raw = err && err.message ? String(err.message) : String(err || fallbackMsg);
    if (/Failed to fetch|NetworkError|Load failed/i.test(raw)) {
      return "與本機背景服務連線中斷，請重新點開一次 LINE-Vault-win64.exe 視窗即可恢復連線";
    }
    return raw;
  }

  let openingLineMediaBusy = false;

  async function openMessageInLineDesktop(messageId, chatId) {
    if (!messageId || openingLineMediaBusy) return;
    openingLineMediaBusy = true;
    showToast("正在喚醒桌面版 LINE 並開啟該筆媒體...", "💬");
    try {
      const res = await fetch("/api/line-desktop/open-message", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message_id: messageId,
          chat_id: chatId || currentChatId || "",
        }),
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "無法在 LINE 開啟該筆媒體");
      }
      if (data.item_clicked) {
        showToast(`已在 LINE 開啟「${data.chat_name}」的該筆媒體，載入後將自動收進金庫永久備份`, "🛡️");
      } else {
        showToast(`已開啟 LINE「${data.chat_name}」（訊息較早，可於視窗內捲動點開後自動收回金庫）`, "💬");
      }
      // Quietly refresh center view after background auto-pickup checks run
      setTimeout(() => {
        fetchStatus();
        loadCenterContent();
      }, 3800);
      setTimeout(() => {
        fetchStatus();
        loadCenterContent();
      }, 10500);
    } catch (err) {
      showToast("開啟 LINE 媒體失敗：" + formatFetchError(err, "無法開啟 LINE"), "⚠️");
    } finally {
      openingLineMediaBusy = false;
    }
  }

  window.lvOpenLineReplyWithText = (txt) => {
    openLineReplyModal(txt || "");
  };

  window.lvRefreshAfterObsDownload = () => {
    fetchStatus();
    loadCenterContent();
  };

  async function downloadOriginalMediaFromObs(messageId, chatId, btnEl) {
    const origText = btnEl && btnEl.tagName === "BUTTON" ? btnEl.textContent : "";
    if (btnEl && btnEl.tagName === "BUTTON") {
      btnEl.disabled = true;
      btnEl.textContent = "⏳ 下載原檔中...";
    }
    try {
      const res = await fetch("/api/media/download-original", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message_id: messageId, chat_id: chatId || currentChatId || "" }),
      });
      const data = await res.json();
      if (res.ok && data.success) {
        showToast("已下載完整原檔並永久歸檔至金庫", "✅");
        await fetchStatus();
        await loadCenterContent();
      } else {
        showToast(data.error || "無法下載原檔", "⚠️");
      }
    } catch (err) {
      showToast("下載原檔失敗：" + formatFetchError(err, "請稍候再試"), "⚠️");
    } finally {
      if (btnEl && btnEl.tagName === "BUTTON" && btnEl.isConnected) {
        btnEl.disabled = false;
        btnEl.textContent = origText;
      }
    }
  }

  document.addEventListener("click", (e) => {
    const dlObsBtn = e.target.closest(".js-download-obs-media");
    if (dlObsBtn) {
      e.preventDefault();
      e.stopPropagation();
      const msgId = dlObsBtn.getAttribute("data-msg-id") || "";
      const cId = dlObsBtn.getAttribute("data-chat-id") || currentChatId || "";
      if (msgId) {
        downloadOriginalMediaFromObs(msgId, cId, dlObsBtn);
      }
      return;
    }
    const openChatBtn = e.target.closest(".js-open-chat-in-line");
    if (openChatBtn) {
      e.preventDefault();
      e.stopPropagation();
      const cId = openChatBtn.getAttribute("data-chat-id") || currentChatId || "";
      if (cId) {
        openChatInLineDesktop(cId, "");
      }
      return;
    }
    const trigger = e.target.closest(".js-open-line-media");
    if (!trigger) return;
    e.preventDefault();
    e.stopPropagation();
    const msgId = trigger.getAttribute("data-msg-id") || "";
    const cId = trigger.getAttribute("data-chat-id") || currentChatId || "";
    if (msgId) {
      openMessageInLineDesktop(msgId, cId);
    }
  });

  async function openChatInLineDesktop(chatId, expectedChatName) {
    const payload = { chat_id: chatId };
    if (expectedChatName && String(expectedChatName).trim()) {
      payload.expected_chat_name = String(expectedChatName).trim();
    }
    const res = await fetch("/api/line-desktop/open-chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (res.ok && data.success) {
      showToast(`已在桌面版 LINE 開啟「${data.chat_name}」`, "💬");
      return true;
    }
    throw new Error(data.error || "無法開啟 LINE 視窗");
  }

  async function runUpgradeOriginals(opts) {
    const options = opts || {};
    const pickFolderFirst = Boolean(options.pickFolderFirst);
    const explicitChatId = String(options.chatId || "");
    const scopeToCurrentChat = Boolean(options.scopeToCurrentChat);
    try {
      if (pickFolderFirst) {
        const resPick = await fetch("/api/pick-folder", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ initial_dir: inputLineDownloadDir ? inputLineDownloadDir.value.trim() : "" }),
        });
        const pickData = await resPick.json();
        if (!pickData.selected_path) {
          showToast("未選擇資料夾，已取消本次指定目錄補齊", "ℹ️");
          return false;
        }
        if (inputLineDownloadDir) inputLineDownloadDir.value = pickData.selected_path;
        await saveSettings({ line_download_dir: pickData.selected_path });
      }

      if (btnUpgradeOriginals) btnUpgradeOriginals.disabled = true;
      const targetChatId = explicitChatId || (scopeToCurrentChat && currentChatId ? currentChatId : "");
      const cacheDir = inputLineDataDir ? inputLineDataDir.value.trim() : "";
      const res = await fetch("/api/upgrade-originals", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          chat_id: targetChatId,
          cache_dir: cacheDir,
        }),
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        throw new Error(data.error || "原檔掃描補齊失敗");
      }
      const upg = data.upgrade || {};
      const total = Number(upg.upgraded_total || 0);
      if (total > 0) {
        showToast(
          `已自動補齊並升級 ${total} 筆完整高畫質原檔（快取 ${upg.from_e2ee_cache || 0}・本機路徑 ${upg.from_edb_path || 0}・下載區 ${upg.from_download_dir || 0}）！`,
          "🛡️"
        );
        await fetchStatus();
        await fetchChats();
        loadCenterContent();
      } else {
        showToast(
          `已完成掃描（檢查 ${upg.inspected_messages || 0} 筆待快取項目），目前本機尚無新落地的原檔；可先在 LINE 聊天室右上角「照片・影片 → 全選下載」後再試。`,
          "ℹ️"
        );
      }
      return true;
    } catch (err) {
      showToast("補齊原檔失敗：" + formatFetchError(err, "原檔掃描失敗"), "❌");
      return false;
    } finally {
      if (btnUpgradeOriginals) btnUpgradeOriginals.disabled = !currentChatId;
    }
  }

  if (btnUpgradeOriginals) {
    btnUpgradeOriginals.addEventListener("click", () => {
      runUpgradeOriginals({ pickFolderFirst: false, scopeToCurrentChat: Boolean(currentChatId) });
    });
  }

  document.addEventListener("click", async (e) => {
    const actionBtn = e.target.closest("[data-concept-action]");
    if (!actionBtn) return;
    e.preventDefault();
    const act = actionBtn.getAttribute("data-concept-action");
    const targetChatId = activeConceptContext.chatId || currentChatId || "";
    const targetChatName = activeConceptContext.chatName || (currentChat ? currentChat.chat_name : "") || "";
    if (act === "open-line") {
      if (!targetChatId) {
        showToast("請先在左側點選一個聊天室，再點擊「在 LINE 開啟此聊天室」", "⚠️");
        return;
      }
      const origLabel = actionBtn.textContent;
      actionBtn.disabled = true;
      actionBtn.textContent = "⏳ 正在喚醒桌面版 LINE...";
      try {
        await openChatInLineDesktop(targetChatId, targetChatName);
        closeConceptHelp();
      } catch (err) {
        showToast("無法開啟 LINE 視窗：" + formatFetchError(err, "開啟失敗"), "⚠️");
      } finally {
        actionBtn.disabled = false;
        actionBtn.textContent = origLabel;
      }
    } else if (act === "upgrade-now") {
      const origLabel = actionBtn.textContent;
      actionBtn.disabled = true;
      actionBtn.textContent = "⏳ 正在掃描快取與下載區...";
      try {
        const ok = await runUpgradeOriginals({
          pickFolderFirst: false,
          chatId: targetChatId,
          scopeToCurrentChat: Boolean(targetChatId),
        });
        if (ok) closeConceptHelp();
      } finally {
        actionBtn.disabled = false;
        actionBtn.textContent = origLabel;
      }
    } else if (act === "pick-and-upgrade") {
      const origLabel = actionBtn.textContent;
      actionBtn.disabled = true;
      actionBtn.textContent = "⏳ 請在彈出視窗選擇資料夾...";
      try {
        const ok = await runUpgradeOriginals({
          pickFolderFirst: true,
          chatId: targetChatId,
          scopeToCurrentChat: Boolean(targetChatId),
        });
        if (ok) closeConceptHelp();
      } finally {
        actionBtn.disabled = false;
        actionBtn.textContent = origLabel;
      }
    }
  });

  if (btnOpenInLine) {
    btnOpenInLine.addEventListener("click", async () => {
      if (!currentChatId || !currentChat) return;
      btnOpenInLine.disabled = true;
      try {
        await openChatInLineDesktop(currentChatId, currentChat.chat_name);
      } catch (err) {
        showToast("連線錯誤：" + formatFetchError(err, "無法開啟 LINE 視窗"), "❌");
      } finally {
        btnOpenInLine.disabled = false;
      }
    });
  }

  if (btnSubmitLineReply) {
    btnSubmitLineReply.addEventListener("click", async () => {
      if (!currentChatId || !currentChat) return;
      const msgText = inputLineReplyText ? inputLineReplyText.value.trim() : "";
      if (!msgText) {
        showToast("請先輸入欲填入的文字內容", "⚠️");
        return;
      }
      const autoSend = Boolean(chkLineReplyAutoSend && chkLineReplyAutoSend.checked);
      btnSubmitLineReply.disabled = true;
      try {
        const res = await fetch("/api/line-desktop/reply", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            chat_id: currentChatId,
            expected_chat_name: currentChat.chat_name,
            message: msgText,
            mode: autoSend ? "send" : "stage",
            confirmed: autoSend,
            idempotency_key: activeReplyIdempotencyKey || makeReplyIdempotencyKey(),
          }),
        });
        const data = await res.json();
        if (res.ok && data.success) {
          if (lineReplyModal) lineReplyModal.style.display = "none";
          if (data.status === "RECORDED_LOCAL") {
            showToast(`已送出至「${data.chat_name}」並通過本機資料庫回執核對`, "✅");
            await fetchChats();
            loadCenterContent();
          } else if (data.status === "SENT_UNCONFIRMED_LOCAL") {
            showToast(`已送出按鍵至「${data.chat_name}」（本機 WAL 尚未寫入回執，請於 LINE 視窗確認）`, "ℹ️");
          } else {
            showToast(`已將草稿填入「${data.chat_name}」的 LINE 輸入框（請至 LINE 按 Enter 送出）`, "✍️");
          }
        } else {
          showToast(data.error || "LINE 桌面操作未完成", "⚠️");
        }
      } catch (err) {
        showToast("LINE 桌面操作失敗: " + err.message, "❌");
      } finally {
        btnSubmitLineReply.disabled = false;
        syncReplySubmitLabel();
      }
    });
  }

  updateLanguageUI();
  applyTheme(currentThemeMode);
  fetchStatus().finally(() => {
    loadCenterContent();
    fetchChats().then(() => {
      // Automatically select the first chat if available
      if (chatsCache.length > 0) {
        selectChat(chatsCache[0]);
      }
    });
    pollStartupSyncStatus(0);
  });
// Heartbeat & graceful window shutdown
  function sendHeartbeat() {
    fetch("/api/heartbeat", { method: "POST" }).catch(() => {});
  }
  sendHeartbeat();
  setInterval(sendHeartbeat, 2500);

  // Resume heartbeat immediately on focus / visibilitychange to prevent sleep timeout
  window.addEventListener("focus", sendHeartbeat);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      sendHeartbeat();
    }
  });

  window.addEventListener("pagehide", () => {
    if (navigator.sendBeacon) {
      navigator.sendBeacon("/api/shutdown");
    } else {
      fetch("/api/shutdown", { method: "POST", keepalive: true }).catch(() => {});
    }
  });
});
