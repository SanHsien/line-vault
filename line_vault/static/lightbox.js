/* LINE Vault — Modular In-App Photo Lightbox Controller */
(function initLineVaultLightbox() {
  "use strict";

  let items = [];
  let currentIdx = -1;
  let zoomed = false;

  function ensureModal() {
    let modal = document.getElementById("mediaLightboxModal");
    if (modal) return modal;
    modal = document.createElement("div");
    modal.id = "mediaLightboxModal";
    modal.className = "modal-overlay lv-lightbox-overlay";
    modal.style.display = "none";
    modal.innerHTML = `
      <div class="lv-lightbox-toolbar">
        <div class="lv-lightbox-title-wrap">
          <span id="lvLightboxCounter" class="lv-lightbox-counter">1 / 1</span>
          <span id="lvLightboxTitle" class="lv-lightbox-title"></span>
        </div>
        <div class="lv-lightbox-actions">
          <button type="button" id="lvLightboxDownloadOrig" class="btn btn-sm btn-accent" style="display:none;">⬇️ 下載高畫質原圖</button>
          <a id="lvLightboxSaveLink" href="#" download class="btn btn-sm btn-outline">💾 另存圖片</a>
          <button type="button" id="lvLightboxZoomBtn" class="btn btn-sm btn-outline" title="切換縮放">🔍 縮放</button>
          <button type="button" id="lvLightboxCloseBtn" class="btn btn-sm btn-outline" title="關閉 (Esc)">✕</button>
        </div>
      </div>
      <button type="button" id="lvLightboxPrev" class="lv-lightbox-nav lv-lightbox-prev" aria-label="上一張">‹</button>
      <div class="lv-lightbox-stage" id="lvLightboxStage">
        <img id="lvLightboxImg" class="lv-lightbox-img" src="" alt="預覽" />
      </div>
      <button type="button" id="lvLightboxNext" class="lv-lightbox-nav lv-lightbox-next" aria-label="下一張">›</button>
    `;
    document.body.appendChild(modal);

    document.getElementById("lvLightboxCloseBtn").addEventListener("click", closeLightbox);
    document.getElementById("lvLightboxPrev").addEventListener("click", () => stepLightbox(-1));
    document.getElementById("lvLightboxNext").addEventListener("click", () => stepLightbox(1));
    document.getElementById("lvLightboxZoomBtn").addEventListener("click", toggleZoom);
    document.getElementById("lvLightboxImg").addEventListener("click", (e) => {
      e.stopPropagation();
      toggleZoom();
    });
    document.getElementById("lvLightboxStage").addEventListener("click", (e) => {
      if (e.target && e.target.id === "lvLightboxStage") closeLightbox();
    });

    document.getElementById("lvLightboxDownloadOrig").addEventListener("click", async () => {
      const it = items[currentIdx];
      if (!it || !it.msgId) return;
      const btn = document.getElementById("lvLightboxDownloadOrig");
      btn.disabled = true;
      btn.textContent = "⏳ 下載原圖中...";
      try {
        const res = await fetch("/api/media/download-original", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message_id: it.msgId }),
        });
        const data = await res.json();
        if (res.ok && data.success && data.media && data.media.media_id) {
          const newUrl = `/api/media/file/${data.media.media_id}`;
          it.src = newUrl;
          it.msgId = "";
          renderCurrent();
          if (typeof window.lvRefreshAfterObsDownload === "function") {
            window.lvRefreshAfterObsDownload();
          }
        } else {
          btn.textContent = data.error || "下載失敗";
          setTimeout(() => { btn.disabled = false; btn.textContent = "⬇️ 下載高畫質原圖"; }, 2200);
          return;
        }
      } catch (_err) {
        btn.textContent = "下載失敗";
        setTimeout(() => { btn.disabled = false; btn.textContent = "⬇️ 下載高畫質原圖"; }, 2200);
        return;
      }
      btn.disabled = false;
    });

    return modal;
  }

  function toggleZoom() {
    zoomed = !zoomed;
    const img = document.getElementById("lvLightboxImg");
    if (img) img.classList.toggle("zoomed", zoomed);
  }

  function renderCurrent() {
    const it = items[currentIdx];
    if (!it) return;
    zoomed = false;
    const img = document.getElementById("lvLightboxImg");
    const counter = document.getElementById("lvLightboxCounter");
    const title = document.getElementById("lvLightboxTitle");
    const saveLink = document.getElementById("lvLightboxSaveLink");
    const dlOrigBtn = document.getElementById("lvLightboxDownloadOrig");
    const prevBtn = document.getElementById("lvLightboxPrev");
    const nextBtn = document.getElementById("lvLightboxNext");

    img.classList.remove("zoomed");
    img.src = it.src;
    img.alt = it.alt || "相片";
    counter.textContent = `${currentIdx + 1} / ${items.length}`;
    title.textContent = it.alt || "";
    saveLink.href = it.src;
    saveLink.setAttribute("download", it.alt || "photo.jpg");

    if (it.msgId) {
      dlOrigBtn.style.display = "inline-flex";
      dlOrigBtn.disabled = false;
      dlOrigBtn.textContent = "⬇️ 下載高畫質原圖";
    } else {
      dlOrigBtn.style.display = "none";
    }
    prevBtn.style.visibility = items.length > 1 ? "visible" : "hidden";
    nextBtn.style.visibility = items.length > 1 ? "visible" : "hidden";
  }

  function stepLightbox(delta) {
    if (items.length <= 1) return;
    currentIdx = (currentIdx + delta + items.length) % items.length;
    renderCurrent();
  }

  function closeLightbox() {
    const modal = document.getElementById("mediaLightboxModal");
    if (modal) modal.style.display = "none";
    currentIdx = -1;
    zoomed = false;
  }

  function collectVisiblePhotoLinks() {
    const anchors = Array.from(
      document.querySelectorAll('.media-preview-box a[href^="/api/media/file/"]:not(.video-thumb-overlay-wrap), .media-card-thumb a[href^="/api/media/file/"]')
    );
    return anchors.map((a) => {
      const img = a.querySelector("img");
      const container = a.closest(".message-bubble, .media-card");
      const obsBtn = container ? container.querySelector(".js-download-obs-media") : null;
      return {
        el: a,
        src: a.getAttribute("href") || "",
        alt: img ? (img.getAttribute("alt") || "相片") : "相片",
        msgId: obsBtn ? (obsBtn.getAttribute("data-msg-id") || "") : "",
      };
    }).filter((x) => Boolean(x.src));
  }

  document.addEventListener("click", (e) => {
    const link = e.target.closest('.media-preview-box a[href^="/api/media/file/"]:not(.video-thumb-overlay-wrap), .media-card-thumb a[href^="/api/media/file/"]');
    if (!link) return;
    if (e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    e.stopPropagation();

    items = collectVisiblePhotoLinks();
    currentIdx = items.findIndex((it) => it.el === link);
    if (currentIdx < 0) {
      items = [{ el: link, src: link.getAttribute("href") || "", alt: "相片", msgId: "" }];
      currentIdx = 0;
    }
    const modal = ensureModal();
    modal.style.display = "flex";
    renderCurrent();
  });

  document.addEventListener("keydown", (e) => {
    const modal = document.getElementById("mediaLightboxModal");
    if (!modal || modal.style.display === "none") return;
    if (e.key === "Escape") closeLightbox();
    else if (e.key === "ArrowLeft") stepLightbox(-1);
    else if (e.key === "ArrowRight") stepLightbox(1);
  });

  window.LineVaultLightbox = { close: closeLightbox };
})();
