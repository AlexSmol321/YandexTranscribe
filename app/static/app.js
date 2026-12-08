/* Транскрибация — интерфейс без внешних зависимостей */
(function () {
  "use strict";

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const csrf = ($('meta[name="csrf"]') || {}).content || "";

  // ------------------------------------------------------------ markdown
  function escapeHtml(text) {
    return String(text).replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[ch]));
  }

  function inline(text) {
    return text
      .replace(/`([^`\n]+)`/g, "<code>$1</code>")
      .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[\s(«"])\*([^*\n]+)\*(?=[\s).,;:!?»"]|$)/g, "$1<em>$2</em>")
      .replace(/~~([^~]+)~~/g, "<del>$1</del>");
  }

  function renderMarkdown(source) {
    const lines = escapeHtml(source || "").replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let paragraph = [];
    let listType = null;
    let inCode = false;
    let codeLines = [];

    const flushParagraph = () => {
      if (paragraph.length) {
        out.push("<p>" + inline(paragraph.join(" ")) + "</p>");
        paragraph = [];
      }
    };
    const closeList = () => {
      if (listType) {
        out.push("</" + listType + ">");
        listType = null;
      }
    };
    const openList = (type) => {
      flushParagraph();
      if (listType !== type) {
        closeList();
        out.push("<" + type + ">");
        listType = type;
      }
    };

    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];
      const trimmed = line.trim();

      if (inCode) {
        if (/^```/.test(trimmed)) {
          out.push("<pre><code>" + codeLines.join("\n") + "</code></pre>");
          codeLines = [];
          inCode = false;
        } else {
          codeLines.push(line);
        }
        continue;
      }
      if (/^```/.test(trimmed)) {
        flushParagraph();
        closeList();
        inCode = true;
        codeLines = [];
        continue;
      }
      if (!trimmed) {
        flushParagraph();
        closeList();
        continue;
      }
      if (/^([-*_])\1{2,}$/.test(trimmed)) {
        flushParagraph();
        closeList();
        out.push("<hr>");
        continue;
      }
      const heading = trimmed.match(/^(#{1,4})\s+(.*)$/);
      if (heading) {
        flushParagraph();
        closeList();
        const level = Math.min(4, heading[1].length + 1);
        out.push("<h" + level + ">" + inline(heading[2]) + "</h" + level + ">");
        continue;
      }
      if (/^>\s?/.test(trimmed)) {
        flushParagraph();
        closeList();
        out.push("<blockquote>" + inline(trimmed.replace(/^>\s?/, "")) + "</blockquote>");
        continue;
      }
      // таблица
      if (/^\|.*\|$/.test(trimmed) && i + 1 < lines.length && /^\|?[\s:|-]+\|[\s:|-]*$/.test(lines[i + 1].trim())) {
        flushParagraph();
        closeList();
        const headers = trimmed.slice(1, -1).split("|").map((c) => c.trim());
        i += 2;
        const rows = [];
        while (i < lines.length && /^\|.*\|$/.test(lines[i].trim())) {
          rows.push(lines[i].trim().slice(1, -1).split("|").map((c) => c.trim()));
          i += 1;
        }
        i -= 1;
        out.push("<table><thead><tr>" + headers.map((h) => "<th>" + inline(h) + "</th>").join("") + "</tr></thead><tbody>");
        rows.forEach((row) => {
          out.push("<tr>" + headers.map((_, idx) => "<td>" + inline(row[idx] || "") + "</td>").join("") + "</tr>");
        });
        out.push("</tbody></table>");
        continue;
      }
      const bullet = trimmed.match(/^[-*+]\s+(.*)$/);
      if (bullet) {
        openList("ul");
        out.push("<li>" + inline(bullet[1]) + "</li>");
        continue;
      }
      const numbered = trimmed.match(/^\d+[.)]\s+(.*)$/);
      if (numbered) {
        openList("ol");
        out.push("<li>" + inline(numbered[1]) + "</li>");
        continue;
      }
      if (listType) closeList();
      paragraph.push(trimmed);
    }
    if (inCode) out.push("<pre><code>" + codeLines.join("\n") + "</code></pre>");
    flushParagraph();
    closeList();
    return out.join("\n");
  }

  function renderAllMarkdown() {
    $$(".md-source").forEach((el) => {
      if (el.dataset.rendered === "1") return;
      const text = el.textContent || "";
      el.innerHTML = renderMarkdown(text);
      el.dataset.rendered = "1";
    });
  }

  // ------------------------------------------------------------ общее
  function flash(message, kind) {
    let el = $(".flash");
    if (!el) {
      el = document.createElement("div");
      el.className = "flash";
      const main = $(".container") || document.body;
      main.insertBefore(el, main.firstChild);
    }
    el.className = "flash flash-" + (kind || "err");
    el.innerHTML = "";
    const span = document.createElement("span");
    span.textContent = message;
    const close = document.createElement("button");
    close.type = "button";
    close.className = "flash-close";
    close.setAttribute("aria-label", "Закрыть");
    close.textContent = "×";
    close.addEventListener("click", () => el.remove());
    el.append(span, close);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  $$(".flash-close").forEach((btn) => btn.addEventListener("click", () => btn.closest(".flash").remove()));
  if ($(".flash-ok")) {
    setTimeout(() => {
      const el = $(".flash-ok");
      if (el) el.style.display = "none";
    }, 6000);
  }

  $$("[data-toggle-password]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = btn.parentElement.querySelector("input");
      if (!input) return;
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.setAttribute("aria-label", show ? "Скрыть" : "Показать");
    });
  });

  $$("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (!window.confirm(form.dataset.confirm || "Вы уверены?")) event.preventDefault();
    });
  });

  function setBusy(button, busy, text) {
    if (!button) return;
    if (busy) {
      button.dataset.original = button.textContent;
      button.disabled = true;
      if (text) button.textContent = text;
    } else {
      button.disabled = false;
      if (button.dataset.original) button.textContent = button.dataset.original;
    }
  }

  // ------------------------------------------------------------ загрузка
  const form = $("#upload-form");
  if (form) {
    const input = $("#file-input");
    const dropzone = $("#dropzone");
    const submit = $("#upload-submit");
    const title = $("#drop-title");
    const sub = $("#drop-sub");
    const progress = $("#upload-progress");
    const bar = $("#upload-bar");
    const status = $("#upload-status");
    const percent = $("#upload-percent");
    const maxMb = Number(form.dataset.maxMb || 500);
    const defaultTitle = title.textContent;
    const defaultSub = sub.textContent;
    let file = null;

    const human = (bytes) => {
      if (bytes < 1024 * 1024) return Math.max(1, Math.round(bytes / 1024)) + " КБ";
      return (bytes / 1024 / 1024).toFixed(1) + " МБ";
    };

    const pick = () => input.click();
    $("#pick-file").addEventListener("click", (event) => { event.stopPropagation(); pick(); });
    dropzone.addEventListener("click", pick);
    dropzone.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") { event.preventDefault(); pick(); }
    });

    const choose = (candidate) => {
      if (!candidate) return;
      if (candidate.size > maxMb * 1024 * 1024) {
        flash("Файл больше " + maxMb + " МБ. Загрузите запись меньшего размера.");
        return;
      }
      file = candidate;
      title.textContent = candidate.name;
      sub.textContent = human(candidate.size) + " · " + (candidate.type || "аудио/видео");
      dropzone.classList.add("has-file");
      submit.disabled = false;
    };

    input.addEventListener("change", () => choose(input.files[0]));
    dropzone.addEventListener("dragover", (event) => {
      event.preventDefault();
      dropzone.classList.add("dragover");
    });
    dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
    dropzone.addEventListener("drop", (event) => {
      event.preventDefault();
      dropzone.classList.remove("dragover");
      if (event.dataTransfer.files && event.dataTransfer.files[0]) {
        input.files = event.dataTransfer.files;
        choose(event.dataTransfer.files[0]);
      }
    });

    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (!file) return;
      const data = new FormData(form);
      if (!data.get("file") || !data.get("file").size) data.set("file", file, file.name);
      const xhr = new XMLHttpRequest();
      xhr.open("POST", form.action, true);
      xhr.setRequestHeader("X-Requested-With", "XMLHttpRequest");
      xhr.setRequestHeader("X-CSRF-Token", csrf);
      submit.disabled = true;
      progress.hidden = false;
      status.textContent = "Загрузка…";
      percent.textContent = "0%";
      bar.style.width = "0%";

      xhr.upload.addEventListener("progress", (e) => {
        if (!e.lengthComputable) return;
        const value = Math.min(100, Math.round((e.loaded / e.total) * 100));
        bar.style.width = value + "%";
        percent.textContent = value + "%";
        if (value >= 100) status.textContent = "Файл загружен, ставим в очередь…";
      });
      xhr.addEventListener("load", () => {
        let payload = {};
        try { payload = JSON.parse(xhr.responseText); } catch (err) { payload = {}; }
        if (xhr.status === 201 && payload.job_id) {
          bar.style.width = "100%";
          status.textContent = "Готово, открываем…";
          window.location.href = "/jobs/" + payload.job_id;
          return;
        }
        submit.disabled = false;
        progress.hidden = true;
        title.textContent = defaultTitle;
        sub.textContent = defaultSub;
        dropzone.classList.remove("has-file");
        file = null;
        flash(payload.error || "Не удалось загрузить файл (" + xhr.status + ")");
      });
      xhr.addEventListener("error", () => {
        submit.disabled = false;
        progress.hidden = true;
        flash("Сеть недоступна — файл не загружен");
      });
      xhr.send(data);
    });
  }

  // ------------------------------------------------------------ статус задачи
  const jobId = document.body.dataset.jobId;
  const jobStatus = document.body.dataset.jobStatus;
  if (jobId && (jobStatus === "queued" || jobStatus === "processing")) {
    const stage = $("#progress-stage");
    const value = $("#progress-value");
    const bar = $("#job-bar");
    if (bar) bar.classList.add("animated");
    const poll = async () => {
      try {
        const response = await fetch("/api/jobs/" + jobId + "/status", { headers: { Accept: "application/json" } });
        if (!response.ok) return;
        const data = await response.json();
        if (stage) stage.textContent = data.stage || "Обработка";
        if (value) value.textContent = data.progress + "%";
        if (bar) bar.style.width = data.progress + "%";
        if (data.status === "done" || data.status === "error") {
          window.location.reload();
          return;
        }
      } catch (err) { /* повторим на следующем шаге */ }
      setTimeout(poll, 2500);
    };
    setTimeout(poll, 2000);
  }

  // ------------------------------------------------------------ расшифровка
  const copyBtn = $("[data-copy-target]");
  if (copyBtn) {
    copyBtn.addEventListener("click", async () => {
      const target = $(copyBtn.dataset.copyTarget);
      if (!target) return;
      try {
        await navigator.clipboard.writeText(target.innerText);
        const old = copyBtn.textContent;
        copyBtn.textContent = "Скопировано";
        setTimeout(() => { copyBtn.textContent = old; }, 1600);
      } catch (err) {
        flash("Браузер не разрешил копирование");
      }
    });
  }

  const audioPlayer = $("#job-audio");
  const transcriptBox = $("#transcript-text");
  const sentences = transcriptBox ? $$(".sentence", transcriptBox) : [];
  if (audioPlayer && sentences.length) {
    let activeSentence = null;

    sentences.forEach((sentence) => {
      sentence.tabIndex = 0;
      sentence.setAttribute("role", "button");
      const seek = () => {
        const start = parseFloat(sentence.dataset.start || "0");
        if (!Number.isFinite(start)) return;
        if (!audioPlayer.paused && Math.abs(audioPlayer.currentTime - start) < 1.5) {
          audioPlayer.pause();
          return;
        }
        audioPlayer.currentTime = start;
        audioPlayer.play().catch(() => {});
      };
      sentence.addEventListener("click", seek);
      sentence.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          seek();
        }
      });
    });

    const highlight = () => {
      const moment = audioPlayer.currentTime;
      let current = null;
      for (const sentence of sentences) {
        const start = parseFloat(sentence.dataset.start || "0");
        const end = parseFloat(sentence.dataset.end || "0");
        if (moment >= start && moment < end) {
          current = sentence;
          break;
        }
      }
      if (current === activeSentence) return;
      if (activeSentence) activeSentence.classList.remove("active");
      activeSentence = current;
      if (activeSentence) {
        activeSentence.classList.add("active");
        if (!audioPlayer.paused) {
          activeSentence.scrollIntoView({ block: "nearest", behavior: "smooth" });
        }
      }
    };

    audioPlayer.addEventListener("timeupdate", highlight);
    audioPlayer.addEventListener("seeked", highlight);
    audioPlayer.addEventListener("ended", () => {
      if (activeSentence) activeSentence.classList.remove("active");
      activeSentence = null;
    });
  }

  const timeBtn = $("[data-toggle-time]");
  if (timeBtn && transcriptBox) {
    timeBtn.addEventListener("click", () => {
      const shown = transcriptBox.classList.toggle("show-time");
      timeBtn.textContent = shown ? "Скрыть время" : "Время";
    });
  }

  // ------------------------------------------------------------ ИИ
  const aiResult = $("#ai-result");
  const aiBody = $("#ai-result-body");
  const aiLabel = $("#ai-result-label");
  const aiSpinner = $("#ai-spinner");
  const aiHistory = $("#ai-history");

  async function askAi(action, prompt, label) {
    if (!jobId || !aiBody) return;
    aiResult.hidden = false;
    aiLabel.textContent = label;
    aiBody.hidden = true;
    aiBody.innerHTML = "";
    aiSpinner.hidden = false;
    $$(".ai-action, #ai-custom-submit").forEach((b) => { b.disabled = true; });
    try {
      const response = await fetch("/api/jobs/" + jobId + "/ai", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
        body: JSON.stringify({ action: action, prompt: prompt || "" }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || "Ошибка запроса (" + response.status + ")");
      const money = Number(data.cost_rub || 0).toLocaleString("ru-RU", {
        minimumFractionDigits: 4, maximumFractionDigits: 4,
      });
      aiLabel.textContent = data.cost_rub ? label + " · " + money + " ₽" : label;
      aiBody.textContent = data.content;
      aiBody.dataset.rendered = "";
      renderAllMarkdown();
      aiBody.hidden = false;
      addHistory(data, label, prompt);
    } catch (err) {
      aiBody.textContent = err.message;
      aiBody.dataset.rendered = "1";
      aiBody.hidden = false;
    } finally {
      aiSpinner.hidden = true;
      $$(".ai-action, #ai-custom-submit").forEach((b) => { b.disabled = false; });
    }
  }

  function addHistory(data, label, prompt) {
    if (!aiHistory) return;
    const empty = aiHistory.querySelector(".empty-inline");
    if (empty) empty.remove();
    const article = document.createElement("article");
    article.className = "ai-run";
    const head = document.createElement("div");
    head.className = "ai-run-head";
    const name = document.createElement("span");
    name.className = "ai-run-label";
    name.textContent = label;
    const meta = document.createElement("span");
    meta.className = "muted";
    meta.textContent = data.model + " · только что";
    head.append(name, meta);
    article.appendChild(head);
    if (prompt) {
      const question = document.createElement("p");
      question.className = "ai-run-prompt";
      question.textContent = "«" + prompt + "»";
      article.appendChild(question);
    }
    const body = document.createElement("div");
    body.className = "prose";
    body.innerHTML = renderMarkdown(data.content);
    article.appendChild(body);
    const first = aiHistory.querySelector(".ai-run");
    if (first) aiHistory.insertBefore(article, first);
    else aiHistory.appendChild(article);
  }

  $$(".ai-action").forEach((button) => {
    button.addEventListener("click", () => {
      const action = button.dataset.action;
      askAi(action, "", button.textContent.trim());
    });
  });

  const customForm = $("#ai-custom-form");
  if (customForm) {
    customForm.addEventListener("submit", (event) => {
      event.preventDefault();
      const prompt = $("#ai-prompt").value.trim();
      if (!prompt) { flash("Введите вопрос по расшифровке"); return; }
      askAi("custom", prompt, "Ответ на вопрос");
    });
  }

  // ------------------------------------------------------------ настройки
  $$("[data-test]").forEach((button) => {
    button.addEventListener("click", async () => {
      const kind = button.dataset.test;
      const formEl = $(button.dataset.form);
      const output = $("#test-" + kind);
      const body = {};
      if (formEl) {
        new FormData(formEl).forEach((value, key) => {
          if (key !== "csrf" && key !== "clear_key" && key !== "thinking") body[key] = value;
        });
      }
      output.hidden = false;
      output.className = "test-result loading";
      output.textContent = "Проверяем…";
      button.disabled = true;
      try {
        const response = await fetch("/api/settings/test/" + kind, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
          body: JSON.stringify(body),
        });
        const data = await response.json().catch(() => ({}));
        output.className = "test-result " + (data.ok ? "ok" : "fail");
        output.textContent = data.message || "Нет ответа";
        output.title = data.message || "";
      } catch (err) {
        output.className = "test-result fail";
        output.textContent = "Сеть недоступна";
      } finally {
        button.disabled = false;
      }
    });
  });



  // ------------------------------------------------------------ вкладки настроек
  const settingsTabs = $$("[data-settings-tab]");
  if (settingsTabs.length) {
    const settingsSections = $$("[data-settings-section]");
    const sectionTitle = $("#settings-section-title");
    const sectionDesc = $("#settings-section-desc");
    const hashMap = {
      yandex: "speech", offline: "speech",
      "yandex-ai": "ai", deepseek: "ai", "local-ai": "ai",
      users: "users", pricing: "pricing",
      windows: "system", system: "system",
    };
    const show = (name, scrollTarget) => {
      const button = settingsTabs.find((item) => item.dataset.settingsTab === name) || settingsTabs[0];
      settingsTabs.forEach((item) => {
        const active = item === button;
        item.classList.toggle("active", active);
        item.setAttribute("aria-selected", active ? "true" : "false");
      });
      settingsSections.forEach((section) => {
        section.hidden = section.dataset.settingsSection !== button.dataset.settingsTab;
      });
      if (sectionTitle) sectionTitle.textContent = button.dataset.title || button.textContent.trim();
      if (sectionDesc) sectionDesc.textContent = button.dataset.desc || "";
      if (scrollTarget) {
        setTimeout(() => {
          const target = document.getElementById(scrollTarget);
          if (target) target.scrollIntoView({ block: "start", behavior: "smooth" });
        }, 100);
      }
    };

    const params = new URLSearchParams(window.location.search);
    const hash = window.location.hash.replace("#", "");
    let initial = params.get("tab") || (hash ? hashMap[hash] : "");
    if (!settingsTabs.some((item) => item.dataset.settingsTab === initial)) initial = "speech";
    show(initial, hash || null);

    settingsTabs.forEach((button) => {
      button.addEventListener("click", () => {
        show(button.dataset.settingsTab, null);
        window.history.replaceState(null, "", "?tab=" + button.dataset.settingsTab);
      });
    });
  }

  // ------------------------------------------------------------ офлайн-модель
  const offlineBox = $("#offline-box");
  if (offlineBox) {
    const offlineBar = $("#offline-bar");
    const offlineText = $("#offline-text");
    const offlinePct = $("#offline-pct");
    const offlineButton = $("[data-offline-download]");

    const renderOffline = (state) => {
      if (!state) return;
      const percent = Number(state.percent || 0);
      if (offlineBar) offlineBar.style.width = percent + "%";
      if (offlinePct) offlinePct.textContent = percent + "%";
      if (offlineText) {
        if (state.state === "downloading") {
          const done = Math.round((state.received || 0) / 1048576);
          const total = Math.round((state.total || 0) / 1048576);
          offlineText.textContent = "Загрузка модели " + state.model + "… " + done + " из " + total + " МБ";
        } else if (state.state === "error") {
          offlineText.textContent = state.error || "Ошибка загрузки";
        } else if (state.state === "ready") {
          offlineText.textContent = "Модель " + state.model + " скачана и включена";
        } else if (state.installed && state.installed.length) {
          offlineText.textContent = "Скачаны: " + state.installed.join(", ");
        } else {
          offlineText.textContent = "Модель ещё не скачана";
        }
      }
      if (offlineButton) offlineButton.disabled = state.state === "downloading" || !state.binary;
    };

    const pollOffline = async () => {
      try {
        const response = await fetch("/api/offline/status", { headers: { Accept: "application/json" } });
        if (!response.ok) return;
        const state = await response.json();
        renderOffline(state);
        if (state.state === "downloading") setTimeout(pollOffline, 1200);
        else if (state.state === "ready") setTimeout(() => window.location.reload(), 700);
      } catch (err) {
        setTimeout(pollOffline, 2000);
      }
    };

    if (offlineBox.dataset.state === "downloading") pollOffline();

    if (offlineButton) {
      offlineButton.addEventListener("click", async () => {
        const select = $("#offline-model");
        const model = select ? select.value : "";
        offlineButton.disabled = true;
        if (offlineText) offlineText.textContent = "Начинаем загрузку…";
        try {
          const response = await fetch("/api/offline/download", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
            body: JSON.stringify({ model }),
          });
          const state = await response.json().catch(() => ({}));
          if (!response.ok) throw new Error(state.error || "Не удалось начать загрузку");
          renderOffline(state);
          pollOffline();
        } catch (err) {
          if (offlineText) offlineText.textContent = err.message;
          offlineButton.disabled = false;
        }
      });
    }
  }


  // ------------------------------------------------------------ локальный ИИ
  const localAiBox = $("#local-ai-box");
  if (localAiBox) {
    const localAiBar = $("#local-ai-bar");
    const localAiText = $("#local-ai-text");
    const localAiPct = $("#local-ai-pct");
    const localAiButton = $("[data-local-ai-download]");

    const renderLocalAi = (state) => {
      if (!state) return;
      const percent = Number(state.percent || 0);
      if (localAiBar) localAiBar.style.width = percent + "%";
      if (localAiPct) localAiPct.textContent = percent + "%";
      if (localAiText) {
        if (state.state === "downloading") {
          const what = state.phase === "engine" ? "движок llama.cpp" : "модель " + state.model;
          const done = Math.round((state.received || 0) / 1048576);
          const total = Math.round((state.total || 0) / 1048576);
          localAiText.textContent = "Скачиваем " + what + "… " + done + " из " + total + " МБ";
        } else if (state.state === "starting") {
          localAiText.textContent = "Запускаем локальный ИИ…";
        } else if (state.state === "error") {
          localAiText.textContent = state.error || "Ошибка настройки";
        } else if (state.state === "ready" || state.configured) {
          localAiText.textContent = "Локальный ИИ подключён" + (state.installed ? " · " + state.installed.join(", ") : "");
        } else if (state.installed && state.installed.length) {
          localAiText.textContent = "Скачаны: " + state.installed.join(", ");
        } else {
          localAiText.textContent = "Движок и модель ещё не скачаны";
        }
      }
      const busy = state.state === "downloading" || state.state === "starting";
      if (localAiButton) localAiButton.disabled = busy;
    };

    const pollLocalAi = async () => {
      try {
        const response = await fetch("/api/local-ai/status", { headers: { Accept: "application/json" } });
        if (!response.ok) return;
        const state = await response.json();
        renderLocalAi(state);
        if (state.state === "downloading" || state.state === "starting") setTimeout(pollLocalAi, 1500);
        else if (state.state === "ready") setTimeout(() => window.location.reload(), 800);
      } catch (err) {
        setTimeout(pollLocalAi, 2500);
      }
    };

    if (localAiBox.dataset.state === "downloading" || localAiBox.dataset.state === "starting") pollLocalAi();

    if (localAiButton) {
      localAiButton.addEventListener("click", async () => {
        const select = $("#local-ai-model");
        const model = select ? select.value : "";
        localAiButton.disabled = true;
        if (localAiText) localAiText.textContent = "Начинаем настройку…";
        try {
          const response = await fetch("/api/local-ai/download", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
            body: JSON.stringify({ model }),
          });
          const state = await response.json().catch(() => ({}));
          if (!response.ok) throw new Error(state.error || "Не удалось начать настройку");
          renderLocalAi(state);
          pollLocalAi();
        } catch (err) {
          if (localAiText) localAiText.textContent = err.message;
          localAiButton.disabled = false;
        }
      });
    }
  }

  renderAllMarkdown();
})();
