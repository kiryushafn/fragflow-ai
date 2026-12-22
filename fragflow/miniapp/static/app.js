/* FRAGFLOW AI — Telegram Mini App (vanilla JS, без сборки и внешних зависимостей) */
(() => {
  'use strict';

  // ------------------------------------------------------------------ state
  const state = {
    tg: null,
    initData: '',
    devUser: '',
    user: null,
    displayName: '',
    config: null,
    devMode: false,
    screen: 'boot',
    step: 1,
    options: { game: 'cs2', style: 'clean', duration: 30, format: '16:9' },
    draft: null,
    uploads: [],
    uploadSeq: 0,
    uploadBusy: false,
    musicUpload: null,
    musicBusy: false,
    sendToChat: true,
    job: null,
    cancelRequested: false,
    sendingChat: false,
    pollTimer: null,
    pollToken: 0,
    progressRefs: null,
    lastScrollKey: '',
  };

  const TERMINAL = new Set(['done', 'failed', 'cancelled']);

  // Ролик готов, но бот ещё отправляет его в чат — для пользователя это не финал.
  function isFinalJob(job) {
    if (!job) return false;
    if (job.status === 'done' && job.send_pending) return false;
    return TERMINAL.has(job.status);
  }

  // ------------------------------------------------------------------ helpers
  class ApiError extends Error {
    constructor(message, status = 0) {
      super(message);
      this.name = 'ApiError';
      this.status = status;
    }
  }

  function h(tag, attrs, ...children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [key, value] of Object.entries(attrs)) {
        if (value === null || value === undefined || value === false) continue;
        if (key === 'class') node.className = value;
        else if (key === 'text') node.textContent = value;
        else if (key.startsWith('on') && typeof value === 'function') {
          node.addEventListener(key.slice(2).toLowerCase(), value);
        } else if (value === true) node.setAttribute(key, '');
        else node.setAttribute(key, String(value));
      }
    }
    appendChildren(node, children);
    return node;
  }

  function appendChildren(node, children) {
    for (const child of children.flat(Infinity)) {
      if (child === null || child === undefined || child === false) continue;
      node.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
    }
  }

  function fmtSize(bytes) {
    const n = Number(bytes) || 0;
    if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} МБ`;
    if (n >= 1024) return `${Math.max(1, Math.round(n / 1024))} КБ`;
    return `${n} Б`;
  }

  function fmtDur(seconds) {
    return `${(Number(seconds) || 0).toFixed(1)} c`;
  }

  function clamp01(v) {
    return Math.max(0, Math.min(1, Number(v) || 0));
  }

  function plural(n, one, few, many) {
    const abs = Math.abs(n) % 100;
    const last = abs % 10;
    if (abs > 10 && abs < 20) return many;
    if (last > 1 && last < 5) return few;
    if (last === 1) return one;
    return many;
  }

  function gameLabel(code) {
    const item = (state.config && state.config.games || []).find((g) => g.code === code);
    return item ? item.label : (code || '—');
  }

  function styleLabel(code) {
    const item = (state.config && state.config.styles || []).find((s) => s.code === code);
    return item ? item.label : (code || '—');
  }

  function formatInfo(code) {
    const item = (state.config && state.config.formats || []).find((f) => f.code === code);
    return item || { code: code || '16:9', label: code || '16:9', width: 0, height: 0 };
  }

  function authHeaders() {
    if (state.initData) return { 'X-Telegram-Init-Data': state.initData };
    if (state.devUser) return { 'X-Dev-User-Id': state.devUser };
    return {};
  }

  function authQuery() {
    if (state.initData) return `init_data=${encodeURIComponent(state.initData)}`;
    if (state.devUser) return `dev_user=${encodeURIComponent(state.devUser)}`;
    return '';
  }

  function mediaUrl(jobId) {
    return `/api/jobs/${encodeURIComponent(jobId)}/video?${authQuery()}`;
  }

  async function api(path, opts = {}) {
    const headers = Object.assign({}, opts.headers || {}, authHeaders());
    let body;
    if (opts.form) {
      body = opts.form;
    } else if (opts.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(opts.body);
    }
    let resp;
    try {
      resp = await fetch(path, { method: opts.method || 'GET', headers, body, cache: 'no-store' });
    } catch (err) {
      throw new ApiError('Нет связи с сервером. Проверьте подключение и попробуйте ещё раз.', 0);
    }
    let data = null;
    try {
      data = await resp.json();
    } catch (err) {
      data = null;
    }
    if (!resp.ok || !data || data.ok === false) {
      const message = (data && data.error) || `Ошибка сервера (${resp.status}). Попробуйте ещё раз.`;
      throw new ApiError(message, resp.status);
    }
    return data;
  }

  function uploadWithProgress(path, file, onProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', path);
      for (const [key, value] of Object.entries(authHeaders())) {
        xhr.setRequestHeader(key, value);
      }
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable && event.total > 0) onProgress(event.loaded / event.total);
      };
      xhr.onerror = () => reject(new ApiError('Нет связи с сервером при загрузке файла.', 0));
      xhr.onabort = () => reject(new ApiError('Загрузка отменена.', 0));
      xhr.onload = () => {
        let data = null;
        try {
          data = JSON.parse(xhr.responseText);
        } catch (err) {
          data = null;
        }
        if (xhr.status >= 200 && xhr.status < 300 && data && data.ok) {
          resolve(data);
        } else {
          const message = (data && data.error) || `Не удалось загрузить файл (код ${xhr.status}).`;
          reject(new ApiError(message, xhr.status));
        }
      };
      const form = new FormData();
      form.append('file', file, file.name || 'upload');
      xhr.send(form);
    });
  }

  function showToast(text, type = '') {
    const root = document.getElementById('toast-root');
    if (!root) return;
    while (root.children.length >= 3) root.removeChild(root.firstChild);
    const toast = h('div', { class: `toast ${type}`.trim(), text });
    root.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = '0';
      toast.style.transition = 'opacity 0.25s';
      setTimeout(() => toast.remove(), 280);
    }, 3600);
  }

  // ------------------------------------------------------------------ telegram init
  function initTelegram() {
    const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
    state.tg = tg;
    if (!tg) return;
    try {
      tg.ready();
      tg.expand();
    } catch (err) {
      /* SDK может быть недоступен вне Telegram — не критично */
    }
  }

  function renderBoot() {
    const root = document.getElementById('app');
    root.replaceChildren(
      h('div', { class: 'boot-screen' },
        h('div', { class: 'spinner', 'aria-hidden': 'true' }),
        h('p', { text: 'Загрузка FRAGFLOW AI…' }),
      ),
    );
  }

  function renderFatal(emoji, title, message, retry = false) {
    state.screen = 'fatal';
    const root = document.getElementById('app');
    const box = h('div', { class: 'error-screen' },
      h('div', { class: 'error-emoji', text: emoji }),
      h('h2', { text: title }),
      h('p', { text: message }),
    );
    if (retry) {
      box.appendChild(h('button', { class: 'btn primary', onClick: () => reloadAll() }, 'Повторить'));
    }
    root.replaceChildren(box);
  }

  async function reloadAll() {
    renderBoot();
    try {
      const [cfg, me, active] = await Promise.all([
        api('/api/config'),
        api('/api/me'),
        api('/api/jobs?active=1'),
      ]);
      state.config = cfg;
      state.devMode = !!cfg.dev_mode;
      state.user = me.user || cfg.user || null;
      state.displayName = me.display_name || (state.user && state.user.first_name) || 'Игрок';
      normalizeOptions();
      const activeJob = active.job || me.active_job || null;
      if (activeJob) {
        state.job = activeJob;
        state.screen = 'progress';
        state.step = 1;
        render();
        startPolling();
      } else {
        state.screen = 'setup';
        state.step = 1;
        state.job = null;
        render();
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        renderFatal(
          '🔒',
          'Не удалось войти',
          `${err.message} Закройте и заново откройте мини-приложение из Telegram.`,
        );
      } else {
        renderFatal('⚠️', 'Не удалось загрузить приложение', err.message || 'Неизвестная ошибка', true);
      }
    }
  }

  function normalizeOptions() {
    const cfg = state.config;
    if (!cfg) return;
    if (!cfg.games.some((g) => g.code === state.options.game)) {
      state.options.game = (cfg.games[0] && cfg.games[0].code) || 'cs2';
    }
    if (!cfg.styles.some((s) => s.code === state.options.style)) {
      state.options.style = (cfg.styles[0] && cfg.styles[0].code) || 'clean';
    }
    if (!cfg.durations.includes(state.options.duration)) {
      state.options.duration = cfg.durations.includes(30) ? 30 : cfg.durations[0];
    }
    if (!cfg.formats.some((f) => f.code === state.options.format)) {
      state.options.format = (cfg.formats[0] && cfg.formats[0].code) || '16:9';
    }
  }

  // ------------------------------------------------------------------ common UI
  function renderTopbar() {
    const chipChildren = [h('span', { text: state.displayName || 'Игрок' })];
    if (state.devMode) chipChildren.push(h('span', { class: 'dev-badge', text: 'dev' }));
    return h('header', { class: 'topbar' },
      h('div', { class: 'brand' },
        h('div', { class: 'brand-logo', text: 'FF' }),
        h('div', { class: 'brand-text' },
          h('span', { class: 'brand-name', text: 'FRAGFLOW AI' }),
          h('span', { class: 'brand-sub', text: 'автомонтаж игровых клипов' }),
        ),
      ),
      h('div', { class: 'user-chip', title: state.user ? `id ${state.user.id}` : '' }, chipChildren),
    );
  }

  function footerNote() {
    return h('div', { class: 'footer-note', text: 'FRAGFLOW AI • локальный монтаж • без платных API и облачных нейросетей' });
  }

  const STEP_LABELS = ['Параметры', 'Клипы', 'Музыка', 'Запуск'];

  function stepsIndicator(active) {
    return h('div', { class: 'steps' },
      STEP_LABELS.map((label, idx) => {
        const num = idx + 1;
        const cls = num === active ? 'active' : (num < active ? 'done' : '');
        return h('div', { class: `step-pill ${cls}`.trim() },
          h('span', { class: 'num', text: num < active ? '✓' : String(num) }),
          h('span', { class: 'label', text: label }),
        );
      }),
    );
  }

  function field(label, control, valueText) {
    return h('div', { class: 'field' },
      h('div', { class: 'field-label' },
        h('span', { text: label }),
        valueText ? h('span', { class: 'field-value', text: valueText }) : null,
      ),
      control,
    );
  }

  function chip(label, active, onClick, sub) {
    return h('button', {
      type: 'button',
      class: `chip ${active ? 'active' : ''}`.trim(),
      onClick,
    }, label, sub ? h('small', { text: sub }) : null);
  }

  function render() {
    if (state.screen === 'fatal') return;
    const root = document.getElementById('app');
    let content;
    if (state.screen === 'setup') {
      if (state.step === 1) content = screenParams();
      else if (state.step === 2) content = screenClips();
      else if (state.step === 3) content = screenMusic();
      else content = screenConfirm();
    } else if (state.screen === 'progress') {
      content = screenProgress();
    } else if (state.screen === 'result') {
      content = screenResult();
    } else {
      content = h('div', { class: 'boot-screen' }, h('div', { class: 'spinner' }), h('p', { text: 'Загрузка…' }));
    }
    root.replaceChildren(renderTopbar(), content, footerNote());

    const scrollKey = state.screen === 'setup' ? `setup-${state.step}`
      : state.screen === 'progress' ? 'progress'
      : state.screen === 'result' ? `result-${state.job ? state.job.job_id : ''}`
      : state.screen;
    if (state.lastScrollKey !== scrollKey) {
      state.lastScrollKey = scrollKey;
      window.scrollTo(0, 0);
    }
  }

  // ------------------------------------------------------------------ step 1: parameters
  function screenParams() {
    const cfg = state.config;
    const wrap = h('div', { class: 'screen' });
    wrap.appendChild(stepsIndicator(1));
    wrap.appendChild(h('div', { class: 'hero' },
      h('h1', { text: `Привет, ${state.displayName}!` }),
      h('p', { text: 'Выбери параметры — затем загрузишь клипы и музыку, а я соберу ролик.' }),
    ));
    if (state.devMode) {
      wrap.appendChild(h('div', { class: 'alert warn' },
        h('span', { text: '🧪' }),
        h('span', { text: 'Dev-режим: вход через Telegram отключён (работает только с localhost).' }),
      ));
    }
    const card = h('div', { class: 'card' },
      h('h2', { class: 'card-title', text: 'Параметры монтажа' }),
    );

    const games = h('div', { class: 'chips' },
      cfg.games.map((g) => chip(g.label, state.options.game === g.code, () => {
        state.options.game = g.code;
        render();
      })),
    );
    card.appendChild(field('Игра', games));

    const styles = h('div', { class: 'chips' },
      cfg.styles.map((s) => chip(s.label, state.options.style === s.code, () => {
        state.options.style = s.code;
        render();
      })),
    );
    card.appendChild(field('Стиль', styles));

    const durations = h('div', { class: 'chips' },
      cfg.durations.map((d) => chip(`${d} c`, state.options.duration === d, () => {
        state.options.duration = d;
        render();
      })),
    );
    card.appendChild(field('Длительность ролика', durations));

    const formats = h('div', { class: 'chips' },
      cfg.formats.map((f) => chip(f.code, state.options.format === f.code, () => {
        state.options.format = f.code;
        render();
      }, `${f.width}×${f.height}`)),
    );
    card.appendChild(field('Формат кадра', formats, `${cfg.fps} fps`));

    card.appendChild(h('p', {
      class: 'hint',
      text: 'Стиль пока сохраняется в проекте и таймлайне (визуальные пресеты и speed ramp — позже). '
        + 'Анализ клипов универсальный: пики движения, вспышек и звука — без определения kill/headshot.',
    }));
    wrap.appendChild(card);

    if (state.draft && state.draft.clips.length) {
      wrap.appendChild(h('div', { class: 'alert info' },
        h('span', { text: '📹' }),
        h('span', {
          text: `В черновике уже ${state.draft.clips.length} ${plural(state.draft.clips.length, 'клип', 'клипа', 'клипов')} — они сохранятся.`,
        }),
      ));
    }

    const nextBtn = h('button', { class: 'btn primary block', type: 'button', onClick: goToClips }, 'Далее: клипы →');
    wrap.appendChild(nextBtn);
    return wrap;
  }

  async function goToClips(ev) {
    const btn = ev.currentTarget;
    btn.disabled = true;
    btn.textContent = 'Создаю черновик…';
    try {
      const payload = Object.assign({}, state.options);
      let draft;
      if (state.draft) {
        try {
          const res = await api(`/api/drafts/${encodeURIComponent(state.draft.draft_id)}`, {
            method: 'PATCH', body: payload,
          });
          draft = res.draft;
        } catch (err) {
          if (err.status !== 404) throw err;
          state.draft = null;
        }
      }
      if (!state.draft) {
        const res = await api('/api/drafts', { method: 'POST', body: payload });
        draft = res.draft;
      }
      state.draft = draft;
      state.step = 2;
      render();
    } catch (err) {
      btn.disabled = false;
      btn.textContent = 'Далее: клипы →';
      showToast(err.message, 'error');
    }
  }

  // ------------------------------------------------------------------ step 2: clips
  function screenClips() {
    const limits = state.config.limits;
    const draft = state.draft;
    const clips = draft ? draft.clips : [];
    const wrap = h('div', { class: 'screen' });
    wrap.appendChild(stepsIndicator(2));
    wrap.appendChild(h('div', { class: 'hero' },
      h('h1', { text: 'Клипы' }),
      h('p', {
        text: `До ${limits.max_clips} видео, каждое до ${limits.max_clip_duration_seconds} c и ${limits.max_upload_mb} МБ. `
          + 'Можно выбрать несколько файлов сразу.',
      }),
    ));

    const atLimit = clips.length >= limits.max_clips;
    const input = h('input', {
      type: 'file',
      id: 'clip-input',
      accept: 'video/*,.mp4,.mov,.mkv,.webm,.avi,.m4v',
      multiple: true,
      hidden: true,
      onChange: (ev) => {
        const files = Array.from(ev.target.files || []);
        ev.target.value = '';
        handleClipFiles(files);
      },
    });

    const zone = h('div', {
      class: `upload-zone ${state.uploadBusy || atLimit ? 'busy' : ''}`.trim(),
      role: 'button',
      tabindex: atLimit || state.uploadBusy ? '-1' : '0',
      onClick: () => {
        if (atLimit || state.uploadBusy) return;
        input.click();
      },
      onKeydown: (ev) => {
        if ((ev.key === 'Enter' || ev.key === ' ') && !atLimit && !state.uploadBusy) {
          ev.preventDefault();
          input.click();
        }
      },
      onDragover: (ev) => {
        ev.preventDefault();
        if (!atLimit && !state.uploadBusy) zone.classList.add('dragover');
      },
      onDragleave: () => zone.classList.remove('dragover'),
      onDrop: (ev) => {
        ev.preventDefault();
        zone.classList.remove('dragover');
        if (atLimit || state.uploadBusy) return;
        handleClipFiles(Array.from((ev.dataTransfer && ev.dataTransfer.files) || []));
      },
    },
      h('div', { class: 'upload-icon', text: '🎬' }),
      h('div', { class: 'upload-title', text: atLimit ? 'Достигнут лимит клипов' : 'Выбрать клипы' }),
      h('div', { class: 'upload-sub', text: atLimit ? `Удалите лишние (максимум ${limits.max_clips})` : 'или перетащите файлы сюда • MP4, MOV, MKV, WEBM, AVI' }),
    );
    wrap.appendChild(input);
    wrap.appendChild(zone);

    if (state.uploads.length) {
      wrap.appendChild(h('div', { class: 'uploads' }, state.uploads.map(uploadItemDom)));
    }

    const counter = h('div', { class: 'counter-row' },
      h('div', { class: 'counter' },
        `Клипов: ${clips.length}/${limits.max_clips} `,
        h('span', { text: clips.length ? `• суммарно ${fmtDur(draft.total_duration)}` : '' }),
      ),
      state.uploadBusy ? h('span', { class: 'hint', style: 'margin:0', text: 'Загрузка…' }) : null,
    );
    wrap.appendChild(counter);

    if (clips.length) {
      wrap.appendChild(h('div', { class: 'list' },
        clips.map((clip, index) => h('div', { class: 'item-card' },
          h('div', { class: 'item-icon', text: '🎞' }),
          h('div', { class: 'item-info' },
            h('div', { class: 'item-name', text: clip.name || clip.file, title: clip.name || clip.file }),
            h('div', {
              class: 'item-meta',
              text: `${fmtDur(clip.duration)} • ${clip.width}×${clip.height} • ${fmtSize(clip.size_bytes)}`,
            }),
          ),
          h('button', {
            type: 'button',
            class: 'icon-btn',
            title: 'Удалить клип',
            'aria-label': 'Удалить клип',
            disabled: state.uploadBusy,
            onClick: () => removeClip(index),
          }, '✕'),
        )),
      ));
    } else {
      wrap.appendChild(h('div', { class: 'empty-state', text: 'Клипов пока нет. Добавьте хотя бы один видеофайл.' }));
    }

    wrap.appendChild(h('div', { class: 'actions' },
      h('button', {
        type: 'button',
        class: 'btn ghost',
        disabled: state.uploadBusy,
        onClick: () => {
          if (state.uploadBusy) return;
          state.step = 1;
          render();
        },
      }, '← Назад'),
      h('button', {
        type: 'button',
        class: 'btn primary grow',
        disabled: !clips.length || state.uploadBusy,
        onClick: () => {
          if (!clips.length || state.uploadBusy) return;
          state.step = 3;
          render();
        },
      }, 'Далее: музыка →'),
    ));
    return wrap;
  }

  function uploadItemDom(item) {
    const pct = item.status === 'error' ? 100 : Math.round(clamp01(item.progress) * 100);
    let statusText = 'В очереди';
    if (item.status === 'uploading') statusText = `${pct}%`;
    else if (item.status === 'error') statusText = 'Ошибка';
    const dom = h('div', {
      class: `upload-item ${item.status === 'error' ? 'error' : ''}`.trim(),
      'data-upload-id': item.id,
    },
      h('div', { class: 'upload-head' },
        h('span', { class: 'upload-name', text: item.name }),
        h('span', { class: 'upload-status', text: statusText }),
      ),
      h('div', { class: 'progress-track' },
        h('div', { class: 'progress-fill', style: `width: ${pct}%` }),
      ),
      item.status === 'error' && item.error
        ? h('div', { class: 'hint', style: 'color: var(--danger); margin-top: 6px', text: item.error })
        : null,
    );
    if (item.status === 'error') {
      dom.appendChild(h('div', { style: 'margin-top: 8px; text-align: right' },
        h('button', {
          type: 'button',
          class: 'btn small ghost',
          onClick: () => {
            state.uploads = state.uploads.filter((u) => u.id !== item.id);
            render();
          },
        }, 'Скрыть'),
      ));
    }
    return dom;
  }

  function updateUploadDom(item) {
    const node = document.querySelector(`[data-upload-id="${item.id}"]`);
    if (!node) return;
    const pct = item.status === 'error' ? 100 : Math.round(clamp01(item.progress) * 100);
    const fill = node.querySelector('.progress-fill');
    const status = node.querySelector('.upload-status');
    if (fill) fill.style.width = `${pct}%`;
    if (status) {
      status.textContent = item.status === 'uploading' ? `${pct}%`
        : item.status === 'error' ? 'Ошибка'
        : item.status === 'queued' ? 'В очереди' : 'Готово';
    }
  }

  async function handleClipFiles(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    if (state.uploadBusy) {
      showToast('Дождитесь окончания текущей загрузки.', '');
      return;
    }
    if (!state.draft) {
      showToast('Черновик не найден. Вернитесь на шаг назад.', 'error');
      return;
    }
    const limits = state.config.limits;
    const accepted = [];
    const errors = [];
    let room = limits.max_clips - state.draft.clips.length;
    for (const file of files) {
      const name = file.name || 'файл';
      if (room <= 0) {
        errors.push({ name, error: `Достигнут лимит: ${limits.max_clips} клипов.` });
        continue;
      }
      const extOk = /\.(mp4|mov|mkv|webm|avi|m4v)$/i.test(name);
      const typeOk = (file.type || '').startsWith('video/');
      if (!extOk && !typeOk) {
        errors.push({ name, error: 'Это не видеофайл. Нужен MP4, MOV, MKV, WEBM, AVI или M4V.' });
        continue;
      }
      if (file.size === 0) {
        errors.push({ name, error: 'Файл пустой.' });
        continue;
      }
      if (file.size > limits.max_upload_mb * 1024 * 1024) {
        errors.push({ name, error: `Файл больше лимита ${limits.max_upload_mb} МБ.` });
        continue;
      }
      accepted.push(file);
      room -= 1;
    }
    for (const e of errors) {
      state.uploads.push({
        id: `u${++state.uploadSeq}`, name: e.name, progress: 0, status: 'error', error: e.error,
      });
    }
    if (!accepted.length) {
      render();
      return;
    }

    const items = accepted.map((file) => ({
      id: `u${++state.uploadSeq}`, name: file.name || 'видео', file, progress: 0, status: 'queued', error: '',
    }));
    state.uploads.push(...items);
    state.uploadBusy = true;
    render();

    const onClips = () => state.screen === 'setup' && state.step === 2;
    for (const item of items) {
      if (!state.draft) break;
      item.status = 'uploading';
      item.progress = 0;
      updateUploadDom(item);
      try {
        const res = await uploadWithProgress(
          `/api/drafts/${encodeURIComponent(state.draft.draft_id)}/clips`,
          item.file,
          (frac) => {
            item.progress = frac;
            updateUploadDom(item);
          },
        );
        state.draft = res.draft;
        state.uploads = state.uploads.filter((u) => u.id !== item.id);
        if (onClips()) render();
      } catch (err) {
        item.status = 'error';
        item.error = err.message || 'Не удалось загрузить файл.';
        item.progress = 1;
        if (err.status === 404) {
          state.draft = null;
          state.uploads = [];
          state.uploadBusy = false;
          state.step = 1;
          if (state.screen === 'setup') render();
          showToast('Черновик устарел. Начните заново.', 'error');
          return;
        }
        // Остальные файлы из очереди убираем: повторять ту же ошибку (лимит/конфликт) смысла нет.
        if (err.status === 413 || err.status === 409) {
          const rest = items.slice(items.indexOf(item) + 1);
          for (const other of rest) {
            if (other.status === 'queued') {
              state.uploads = state.uploads.filter((u) => u.id !== other.id);
            }
          }
          updateUploadDom(item);
          break;
        }
        updateUploadDom(item);
      }
    }
    state.uploadBusy = false;
    if (onClips()) render();
  }

  async function removeClip(index) {
    if (!state.draft || state.uploadBusy) return;
    try {
      const res = await api(
        `/api/drafts/${encodeURIComponent(state.draft.draft_id)}/clips/${index}`,
        { method: 'DELETE' },
      );
      state.draft = res.draft;
      render();
    } catch (err) {
      showToast(err.message, 'error');
      if (err.status === 404) {
        state.draft = null;
        state.step = 1;
        render();
      }
    }
  }

  // ------------------------------------------------------------------ step 3: music
  function musicUploadDom() {
    const item = state.musicUpload;
    if (!item) return null;
    const pct = item.status === 'error' ? 100 : Math.round(clamp01(item.progress) * 100);
    const statusText = item.status === 'uploading' ? `${pct}%` : (item.status === 'error' ? 'Ошибка' : 'Готово');
    return h('div', {
      class: `upload-item ${item.status === 'error' ? 'error' : ''}`.trim(),
      'data-music-upload': '1',
    },
      h('div', { class: 'upload-head' },
        h('span', { class: 'upload-name', text: item.name }),
        h('span', { class: 'upload-status', text: statusText }),
      ),
      h('div', { class: 'progress-track' },
        h('div', { class: 'progress-fill', style: `width: ${pct}%` }),
      ),
      item.status === 'error' && item.error
        ? h('div', { class: 'hint', style: 'color: var(--danger); margin-top: 6px', text: item.error })
        : null,
    );
  }

  function updateMusicDom() {
    const item = state.musicUpload;
    const node = document.querySelector('[data-music-upload]');
    if (!item || !node) return;
    const pct = item.status === 'error' ? 100 : Math.round(clamp01(item.progress) * 100);
    const fill = node.querySelector('.progress-fill');
    const status = node.querySelector('.upload-status');
    if (fill) fill.style.width = `${pct}%`;
    if (status) status.textContent = item.status === 'uploading' ? `${pct}%` : (item.status === 'error' ? 'Ошибка' : 'Готово');
  }

  function screenMusic() {
    const limits = state.config.limits;
    const draft = state.draft;
    const wrap = h('div', { class: 'screen' });
    wrap.appendChild(stepsIndicator(3));
    wrap.appendChild(h('div', { class: 'hero' },
      h('h1', { text: 'Музыка' }),
      h('p', { text: 'Добавьте трек — склейки синхронизируются с его ритмом. Шаг необязательный.' }),
    ));

    const input = h('input', {
      type: 'file',
      id: 'music-input',
      accept: 'audio/*,.mp3,.wav,.ogg,.m4a,.flac,.aac,.opus',
      hidden: true,
      onChange: (ev) => {
        const file = ev.target.files && ev.target.files[0];
        ev.target.value = '';
        if (file) handleMusicFile(file);
      },
    });
    wrap.appendChild(input);

    if (draft && draft.music) {
      const music = draft.music;
      wrap.appendChild(h('div', { class: 'item-card' },
        h('div', { class: 'item-icon', text: '🎵' }),
        h('div', { class: 'item-info' },
          h('div', { class: 'item-name', text: music.name, title: music.name }),
          h('div', { class: 'item-meta', text: `${fmtDur(music.duration)} • ${fmtSize(music.size_bytes)}` }),
        ),
        h('button', {
          type: 'button',
          class: 'icon-btn',
          title: 'Удалить музыку',
          'aria-label': 'Удалить музыку',
          disabled: state.musicBusy,
          onClick: removeMusic,
        }, '✕'),
      ));
    } else {
      wrap.appendChild(h('div', { class: 'empty-state', text: 'Музыка не выбрана — ролик соберётся по фиксированной сетке склеек.' }));
    }

    const zone = h('div', {
      class: `upload-zone ${state.musicBusy ? 'busy' : ''}`.trim(),
      role: 'button',
      tabindex: state.musicBusy ? '-1' : '0',
      style: 'margin-top: 10px',
      onClick: () => {
        if (!state.musicBusy) input.click();
      },
      onKeydown: (ev) => {
        if ((ev.key === 'Enter' || ev.key === ' ') && !state.musicBusy) {
          ev.preventDefault();
          input.click();
        }
      },
      onDragover: (ev) => {
        ev.preventDefault();
        if (!state.musicBusy) zone.classList.add('dragover');
      },
      onDragleave: () => zone.classList.remove('dragover'),
      onDrop: (ev) => {
        ev.preventDefault();
        zone.classList.remove('dragover');
        if (state.musicBusy) return;
        const file = ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files[0];
        if (file) handleMusicFile(file);
      },
    },
      h('div', { class: 'upload-icon', text: '🎵' }),
      h('div', { class: 'upload-title', text: draft && draft.music ? 'Заменить музыку' : 'Добавить музыку' }),
      h('div', { class: 'upload-sub', text: `MP3, WAV, OGG, M4A, FLAC • до ${limits.max_upload_mb} МБ` }),
    );
    wrap.appendChild(zone);

    const uploading = musicUploadDom();
    if (uploading) {
      wrap.appendChild(h('div', { class: 'uploads' }, uploading));
    }

    wrap.appendChild(h('p', {
      class: 'hint',
      text: 'Поддерживаются MP3, WAV, OGG, M4A, FLAC, AAC, OPUS. Если трек не подойдёт, приложение покажет причину.',
    }));

    wrap.appendChild(h('div', { class: 'actions' },
      h('button', {
        type: 'button',
        class: 'btn ghost',
        disabled: state.musicBusy,
        onClick: () => {
          if (state.musicBusy) return;
          state.step = 2;
          render();
        },
      }, '← Назад'),
      h('button', {
        type: 'button',
        class: 'btn primary grow',
        disabled: state.musicBusy,
        onClick: () => {
          if (state.musicBusy) return;
          state.step = 4;
          render();
        },
      }, 'Далее: проверка →'),
    ));
    return wrap;
  }

  async function handleMusicFile(file) {
    if (state.musicBusy) return;
    if (!state.draft) {
      showToast('Черновик не найден. Вернитесь на шаг назад.', 'error');
      return;
    }
    const limits = state.config.limits;
    const name = file.name || 'аудио';
    const extOk = /\.(mp3|wav|ogg|m4a|flac|aac|opus|wma)$/i.test(name);
    const typeOk = (file.type || '').startsWith('audio/');
    if (!extOk && !typeOk) {
      showToast('Это не аудиофайл. Нужен MP3, WAV, OGG, M4A или FLAC.', 'error');
      return;
    }
    if (file.size === 0) {
      showToast('Файл пустой.', 'error');
      return;
    }
    if (file.size > limits.max_upload_mb * 1024 * 1024) {
      showToast(`Файл больше лимита ${limits.max_upload_mb} МБ.`, 'error');
      return;
    }
    state.musicBusy = true;
    state.musicUpload = { name, progress: 0, status: 'uploading', error: '' };
    render();
    try {
      const res = await uploadWithProgress(
        `/api/drafts/${encodeURIComponent(state.draft.draft_id)}/music`,
        file,
        (frac) => {
          if (!state.musicUpload) return;
          state.musicUpload.progress = frac;
          updateMusicDom();
        },
      );
      state.draft = res.draft;
      state.musicUpload = null;
      state.musicBusy = false;
      if (state.screen === 'setup' && state.step === 3) render();
      showToast('Музыка добавлена.', 'ok');
    } catch (err) {
      state.musicBusy = false;
      if (err.status === 404) {
        state.draft = null;
        state.musicUpload = null;
        state.step = 1;
        if (state.screen === 'setup') render();
        showToast('Черновик устарел. Начните заново.', 'error');
        return;
      }
      if (state.musicUpload) {
        state.musicUpload.status = 'error';
        state.musicUpload.error = err.message || 'Не удалось загрузить музыку.';
        state.musicUpload.progress = 1;
      }
      const node = document.querySelector('[data-music-upload]');
      if (node) {
        node.classList.add('error');
        const status = node.querySelector('.upload-status');
        const fill = node.querySelector('.progress-fill');
        if (status) status.textContent = 'Ошибка';
        if (fill) fill.style.width = '100%';
        if (state.musicUpload) {
          node.appendChild(h('div', {
            class: 'hint', style: 'color: var(--danger); margin-top: 6px', text: state.musicUpload.error,
          }));
        }
      } else if (state.screen === 'setup' && state.step === 3) {
        render();
      }
      showToast(state.musicUpload ? state.musicUpload.error : (err.message || 'Ошибка загрузки'), 'error');
    }
  }

  async function removeMusic() {
    if (!state.draft || state.musicBusy) return;
    try {
      const res = await api(`/api/drafts/${encodeURIComponent(state.draft.draft_id)}/music`, { method: 'DELETE' });
      state.draft = res.draft;
      render();
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  // ------------------------------------------------------------------ step 4: confirm
  function screenConfirm() {
    const draft = state.draft;
    const cfg = state.config;
    const fmt = formatInfo(draft.format);
    const clips = draft.clips || [];
    const wrap = h('div', { class: 'screen' });
    wrap.appendChild(stepsIndicator(4));
    wrap.appendChild(h('div', { class: 'hero' },
      h('h1', { text: 'Проверьте параметры' }),
      h('p', { text: 'Всё верно — запускайте монтаж. Обычно рендер занимает от нескольких секунд до пары минут.' }),
    ));

    if (clips.length && draft.total_duration < draft.duration) {
      wrap.appendChild(h('div', { class: 'alert warn' },
        h('span', { text: '⚠️' }),
        h('span', {
          text: `Клипов суммарно ${fmtDur(draft.total_duration)} — меньше выбранной цели ${draft.duration} c. `
            + 'Ролик, скорее всего, получится короче.',
        }),
      ));
    }

    const rows = [
      ['Игра', gameLabel(draft.game)],
      ['Стиль', styleLabel(draft.style)],
      ['Длительность', `до ${draft.duration} c`],
      ['Формат', `${fmt.label} • ${fmt.width}×${fmt.height}`],
      ['Частота кадров', `${cfg.fps} fps`],
      ['Клипы', `${clips.length} ${plural(clips.length, 'клип', 'клипа', 'клипов')} • ${fmtDur(draft.total_duration)}`],
      ['Музыка', draft.music ? `${draft.music.name} • ${fmtDur(draft.music.duration)}` : 'без музыки (без beat-sync)'],
    ];
    wrap.appendChild(h('div', { class: 'card' },
      h('h2', { class: 'card-title', text: 'Итог' }),
      h('div', { class: 'summary' }, rows.map(([key, value]) => h('div', { class: 'summary-row' },
        h('span', { class: 'summary-key', text: key }),
        h('span', { class: 'summary-val', text: value }),
      ))),
    ));

    const toggle = h('input', {
      type: 'checkbox',
      checked: !!state.sendToChat,
      onChange: (ev) => {
        state.sendToChat = !!ev.target.checked;
      },
    });
    wrap.appendChild(h('div', { class: 'card' },
      h('label', { class: 'toggle-row' },
        h('div', {},
          h('div', { class: 'toggle-title', text: 'Отправить ролик в чат с ботом' }),
          h('div', {
            class: 'toggle-sub',
            text: 'После рендера бот пришлёт готовое видео в этот чат. Ролик также можно будет посмотреть и скачать здесь.',
          }),
        ),
        h('span', { class: 'switch' }, toggle, h('span', { class: 'switch-ui' })),
      ),
    ));

    wrap.appendChild(h('div', { class: 'card' },
      h('p', { class: 'hint', style: 'margin: 0' },
        'Если клипов или найденных событий не хватит для выбранной длительности, ролик может получиться короче — '
        + 'приложение покажет предупреждение. Монтаж идёт локально на сервере, без облачных нейросетей.',
      ),
    ));

    wrap.appendChild(h('div', { class: 'actions' },
      h('button', {
        type: 'button',
        class: 'btn ghost',
        onClick: () => {
          state.step = 3;
          render();
        },
      }, '← Назад'),
      h('button', {
        type: 'button',
        class: 'btn primary grow',
        onClick: startMontage,
      }, '🚀 Запустить монтаж'),
    ));
    return wrap;
  }

  async function startMontage(ev) {
    if (!state.draft) return;
    const btn = ev.currentTarget;
    btn.disabled = true;
    btn.textContent = 'Запускаю…';
    try {
      const res = await api(`/api/drafts/${encodeURIComponent(state.draft.draft_id)}/start`, {
        method: 'POST',
        body: { send_to_chat: !!state.sendToChat },
      });
      state.job = res.job;
      state.draft = null;
      state.uploads = [];
      state.musicUpload = null;
      state.musicBusy = false;
      state.uploadBusy = false;
      state.cancelRequested = false;
      state.screen = 'progress';
      render();
      startPolling();
    } catch (err) {
      if (err.status === 409) {
        try {
          const active = await api('/api/jobs?active=1');
          if (active.job) {
            state.job = active.job;
            state.cancelRequested = false;
            state.screen = 'progress';
            render();
            startPolling();
            showToast('У вас уже есть активный монтаж — показываю его.', '');
            return;
          }
        } catch (ignored) {
          /* покажем исходную ошибку */
        }
      }
      btn.disabled = false;
      btn.textContent = '🚀 Запустить монтаж';
      showToast(err.message, 'error');
    }
  }

  // ------------------------------------------------------------------ progress
  function statusBadgeText(status) {
    if (status === 'queued') return 'В очереди';
    if (status === 'running') return 'Монтаж';
    if (status === 'done') return 'Готово';
    if (status === 'failed') return 'Ошибка';
    if (status === 'cancelled') return 'Отменено';
    return status || '—';
  }

  function isPendingSend(job) {
    return !!job && job.status === 'done' && !!job.send_pending;
  }

  function screenProgress() {
    const job = state.job;
    const wrap = h('div', { class: 'screen' });
    wrap.appendChild(h('div', { class: 'hero' },
      h('h1', { text: 'Монтаж выполняется' }),
      h('p', { text: 'Можно свернуть Telegram — рендер продолжится, а результат появится здесь и придёт в чат.' }),
    ));

    const badge = h('span', { class: `status-badge ${job.status}`.trim(), text: statusBadgeText(job.status) });
    const pctEl = h('div', { class: 'big-progress-num' });
    const stageEl = h('div', { class: 'big-progress-stage' });
    const fillEl = h('div', { class: `big-progress-fill ${job.status}`.trim() });
    const cancelBtn = h('button', { type: 'button', class: 'btn danger block', onClick: cancelJob }, '❌ Отменить монтаж');

    wrap.appendChild(h('div', { class: 'card' },
      h('div', { class: 'job-head' },
        badge,
        h('span', { class: 'job-id', text: `задача ${job.job_id}` }),
      ),
      pctEl,
      stageEl,
      h('div', { class: 'big-progress-track' }, fillEl),
    ));

    wrap.appendChild(cancelBtn);

    const noteText = job.send_to_chat
      ? 'Готовое видео также придёт в чат с ботом. Отмена остановит рендер; исходные клипы останутся в хранилище.'
      : 'Автоотправка в чат выключена — готовый ролик можно будет посмотреть и скачать здесь.';
    wrap.appendChild(h('p', { class: 'hint', style: 'margin-top: 12px', text: noteText }));

    state.progressRefs = { badge, pctEl, stageEl, fillEl, cancelBtn };
    updateProgressDom(job);
    return wrap;
  }

  function updateProgressDom(job) {
    const refs = state.progressRefs;
    if (!refs || !job) return;
    const pendingSend = isPendingSend(job);
    const pct = pendingSend ? 100 : Math.round(clamp01(job.progress) * 100);
    const badgeClass = pendingSend ? 'running' : job.status;
    refs.badge.textContent = pendingSend ? 'Отправка' : statusBadgeText(job.status);
    refs.badge.className = `status-badge ${badgeClass}`.trim();
    refs.pctEl.replaceChildren(
      document.createTextNode(String(pct)),
      h('small', { text: '%' }),
    );
    let stage = job.stage || '';
    if (job.status === 'queued') stage = stage || 'В очереди';
    if (pendingSend) stage = 'Отправляю ролик в чат…';
    refs.stageEl.textContent = stage;
    refs.fillEl.style.width = `${pct}%`;
    refs.fillEl.className = `big-progress-fill ${badgeClass}`.trim();
    const active = job.status === 'queued' || job.status === 'running';
    if (!active || state.cancelRequested) {
      refs.cancelBtn.disabled = true;
      refs.cancelBtn.textContent = state.cancelRequested && active ? 'Отмена…' : '❌ Отменить монтаж';
    } else {
      refs.cancelBtn.disabled = false;
      refs.cancelBtn.textContent = '❌ Отменить монтаж';
    }
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
    state.pollToken += 1;
  }

  function startPolling() {
    stopPolling();
    const token = state.pollToken;
    pollOnce(token);
  }

  async function pollOnce(token) {
    if (token !== state.pollToken) return;
    if (!state.job || state.screen !== 'progress') return;
    let failed = false;
    try {
      const res = await api(`/api/jobs/${encodeURIComponent(state.job.job_id)}`);
      if (token !== state.pollToken) return;
      applyJob(res.job);
    } catch (err) {
      if (token !== state.pollToken) return;
      if (err.status === 404) {
        stopPolling();
        state.screen = 'setup';
        state.step = 1;
        state.job = null;
        state.draft = null;
        render();
        showToast('Задача не найдена (сервер мог перезапуститься). Начните заново.', 'error');
        return;
      }
      failed = true;
    }
    if (token !== state.pollToken) return;
    if (state.screen === 'progress' && state.job && !isFinalJob(state.job)) {
      state.pollTimer = setTimeout(() => pollOnce(token), failed ? 2000 : 1000);
    }
  }

  function applyJob(job) {
    const prevStatus = state.job ? state.job.status : null;
    state.job = job;
    if (state.screen !== 'progress') return;
    if (isFinalJob(job)) {
      stopPolling();
      state.screen = 'result';
      state.cancelRequested = false;
      state.progressRefs = null;
      render();
      if (job.status === 'done' && prevStatus !== 'done') showToast('Ролик готов!', 'ok');
    } else {
      updateProgressDom(job);
    }
  }

  async function cancelJob() {
    if (!state.job || state.cancelRequested) return;
    state.cancelRequested = true;
    if (state.progressRefs) updateProgressDom(state.job);
    try {
      const res = await api(`/api/jobs/${encodeURIComponent(state.job.job_id)}/cancel`, { method: 'POST' });
      if (res.status === 'cancelled') {
        applyJob(res.job);
        showToast('Монтаж отменён.', '');
      } else if (res.status === 'finished') {
        state.cancelRequested = false;
        applyJob(res.job);
      } else if (res.status === 'cancelling') {
        state.job = res.job || state.job;
        if (state.progressRefs) updateProgressDom(state.job);
        showToast('Останавливаю монтаж…', '');
      }
    } catch (err) {
      state.cancelRequested = false;
      if (state.progressRefs) updateProgressDom(state.job);
      showToast(err.message, 'error');
    }
  }

  // ------------------------------------------------------------------ result
  function sendArea() {
    const job = state.job;
    const box = h('div', { id: 'send-area' });
    if (job.sent_to_chat) {
      box.appendChild(h('div', { class: 'alert ok', style: 'margin-bottom: 10px' },
        h('span', { text: '✅' }),
        h('span', { text: 'Ролик отправлен в чат с ботом.' }),
      ));
      box.appendChild(h('button', {
        type: 'button', id: 'send-chat-btn', class: 'btn secondary small', disabled: state.sendingChat,
        onClick: sendToChat,
      }, state.sendingChat ? 'Отправляю…' : '📤 Отправить ещё раз'));
    } else {
      box.appendChild(h('p', {
        class: 'hint', style: 'margin: 0 0 10px',
        text: job.send_to_chat
          ? 'Бот не смог автоматически отправить ролик в чат. Можно попробовать ещё раз.'
          : 'Автоотправка в чат была выключена — отправьте ролик вручную.',
      }));
      box.appendChild(h('button', {
        type: 'button', id: 'send-chat-btn', class: 'btn secondary block', disabled: state.sendingChat,
        onClick: sendToChat,
      }, state.sendingChat ? 'Отправляю…' : '📤 Отправить в чат'));
    }
    box.appendChild(h('div', { id: 'send-chat-error', class: 'alert error', hidden: true, style: 'margin: 10px 0 0' }));
    return box;
  }

  function screenResult() {
    const job = state.job || {};
    const wrap = h('div', { class: 'screen' });

    if (job.status === 'done') {
      const result = job.result || {};
      wrap.appendChild(h('div', { class: 'hero' },
        h('h1', { text: 'Ролик готов 🎉' }),
        h('p', { text: 'Посмотрите результат, скачайте MP4 или отправьте видео в чат с ботом.' }),
      ));

      const video = h('video', {
        controls: true,
        playsinline: true,
        preload: 'metadata',
        src: mediaUrl(job.job_id),
      });
      wrap.appendChild(h('div', { class: 'video-wrap' }, video));

      const warnings = Array.isArray(result.warnings) ? result.warnings.filter((w) => String(w).trim()) : [];
      const width = result.width || (job.request && job.request.width) || 0;
      const height = result.height || (job.request && job.request.height) || 0;
      const stats = [
        [result.duration ? fmtDur(result.duration) : '—', 'Длительность'],
        [width && height ? `${width}×${height}` : '—', 'Разрешение'],
        [result.fps ? `${result.fps} fps` : '—', 'Кадры'],
        [fmtSize(result.size_bytes || 0), 'Размер'],
        [result.segments ? String(result.segments) : '—', 'Сегментов'],
      ];
      wrap.appendChild(h('div', { class: 'result-stats' },
        stats.map(([val, key]) => h('div', { class: 'stat' },
          h('div', { class: 'stat-val', text: val }),
          h('div', { class: 'stat-key', text: key }),
        )),
      ));

      wrap.appendChild(h('div', { class: 'card' },
        h('div', { class: 'summary' },
          h('div', { class: 'summary-row' },
            h('span', { class: 'summary-key', text: 'Игра / стиль' }),
            h('span', { class: 'summary-val', text: `${gameLabel(result.game || (job.request && job.request.game))} • ${styleLabel(result.style || (job.request && job.request.style))}` }),
          ),
          h('div', { class: 'summary-row' },
            h('span', { class: 'summary-key', text: 'Задача' }),
            h('span', { class: 'summary-val job-id', text: job.job_id }),
          ),
        ),
      ));

      if (warnings.length) {
        wrap.appendChild(h('div', { class: 'card' },
          h('h2', { class: 'card-title', text: 'Предупреждения' }),
          h('ul', { class: 'warnings' }, warnings.map((w) => h('li', { text: String(w) }))),
        ));
      }

      wrap.appendChild(h('div', { class: 'card' }, sendArea()));

      const download = h('a', {
        class: 'btn secondary block',
        href: mediaUrl(job.job_id),
        download: `fragflow_${job.job_id}.mp4`,
      }, '⬇ Скачать MP4');
      wrap.appendChild(h('div', { class: 'actions' },
        h('button', { type: 'button', class: 'btn primary grow', onClick: newProject }, '🔁 Создать ещё'),
      ));
      wrap.appendChild(h('div', { style: 'margin-top: 8px' }, download));
      return wrap;
    }

    if (job.status === 'failed') {
      wrap.appendChild(h('div', { class: 'hero' },
        h('h1', { text: 'Не удалось собрать ролик' }),
        h('p', { text: 'Проверьте клипы и музыку и попробуйте ещё раз.' }),
      ));
      wrap.appendChild(h('div', { class: 'alert error' },
        h('span', { text: '⚠️' }),
        h('span', { text: job.error || 'Неизвестная ошибка рендера.' }),
      ));
      wrap.appendChild(h('p', { class: 'hint', text: `Задача ${job.job_id}` }));
      wrap.appendChild(h('div', { class: 'actions' },
        h('button', { type: 'button', class: 'btn primary block grow', onClick: newProject }, '🔁 Создать ещё'),
      ));
      return wrap;
    }

    // cancelled
    wrap.appendChild(h('div', { class: 'hero' },
      h('h1', { text: 'Монтаж отменён' }),
      h('p', { text: 'Рендер остановлен. Можно сразу собрать новый ролик.' }),
    ));
    wrap.appendChild(h('p', { class: 'hint', text: `Задача ${job.job_id || ''}` }));
    wrap.appendChild(h('div', { class: 'actions' },
      h('button', { type: 'button', class: 'btn primary block grow', onClick: newProject }, '🔁 Создать ещё'),
    ));
    return wrap;
  }

  function updateSentUi() {
    if (!state.job) return;
    const area = document.getElementById('send-area');
    if (area) area.replaceChildren(sendArea());
  }

  async function sendToChat() {
    if (!state.job || state.sendingChat) return;
    state.sendingChat = true;
    const btn = document.getElementById('send-chat-btn');
    if (btn) {
      btn.disabled = true;
      btn.textContent = 'Отправляю…';
    }
    const errorBox = document.getElementById('send-chat-error');
    if (errorBox) errorBox.hidden = true;
    try {
      const res = await api(`/api/jobs/${encodeURIComponent(state.job.job_id)}/send`, { method: 'POST' });
      state.job = res.job || state.job;
      state.job.sent_to_chat = true;
      state.sendingChat = false;
      updateSentUi();
      showToast('Ролик отправлен в чат с ботом.', 'ok');
    } catch (err) {
      state.sendingChat = false;
      if (btn) {
        btn.disabled = false;
        btn.textContent = state.job.sent_to_chat ? '📤 Отправить ещё раз' : '📤 Отправить в чат';
      }
      const box = document.getElementById('send-chat-error');
      if (box) {
        box.hidden = false;
        box.textContent = err.message || 'Не удалось отправить ролик.';
      }
      showToast(err.message || 'Не удалось отправить ролик.', 'error');
    }
  }

  async function newProject() {
    stopPolling();
    const draftId = state.draft && state.draft.draft_id;
    state.job = null;
    state.draft = null;
    state.uploads = [];
    state.uploadBusy = false;
    state.musicUpload = null;
    state.musicBusy = false;
    state.cancelRequested = false;
    state.progressRefs = null;
    state.sendToChat = true;
    state.step = 1;
    state.screen = 'setup';
    render();
    if (draftId) {
      try {
        await api(`/api/drafts/${encodeURIComponent(draftId)}`, { method: 'DELETE' });
      } catch (ignored) {
        /* черновик мог устареть — не критично */
      }
    }
  }

  // ------------------------------------------------------------------ boot
  function boot() {
    initTelegram();
    state.initData = (state.tg && state.tg.initData) || '';
    const params = new URLSearchParams(window.location.search);
    state.devUser = (params.get('dev_user') || '').trim();
    if (!state.initData && !state.devUser) {
      renderFatal(
        '🔒',
        'Откройте приложение через Telegram',
        'Это Telegram Mini App бота @fragflow_ai_bot. Нажмите кнопку «Открыть мини-приложение» в меню бота '
          + 'или отправьте команду /app. Для локальной отладки включите MINIAPP_DEV_MODE=true и добавьте '
          + 'в адрес ?dev_user=1001.',
      );
      return;
    }
    reloadAll();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
