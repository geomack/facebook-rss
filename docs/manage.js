'use strict';

/* Pure helpers, also unit-tested under Node. */
const FB_HOSTS = ['facebook.com', 'www.facebook.com', 'm.facebook.com', 'web.facebook.com', 'mbasic.facebook.com'];
const FB_RESERVED = ['groups', 'watch', 'reel', 'reels', 'photo', 'photos', 'share', 'login', 'events',
  'marketplace', 'gaming', 'help', 'settings', 'bookmarks', 'feed', 'friends', 'notifications',
  'messages', 'stories', 'story', 'permalink.php', 'profile.php', 'people', 'pages', 'hashtag'];
const FB_SUBPAGES = ['posts', 'videos', 'reel', 'reels', 'photo', 'photos', 'permalink', 'about', 'live', 'events'];

function detectSource(raw) {
  const value = String(raw || '').trim();
  if (!value) return { error: 'Вставь ссылку на страницу Facebook или канал Telegram.' };

  const tgAt = value.match(/^@([A-Za-z0-9_]{5,32})$/);
  if (tgAt) return { feed: 'telegram', source: tgAt[1].toLowerCase(), label: 'Telegram · @' + tgAt[1].toLowerCase() };

  let url;
  try {
    url = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(value) ? value : 'https://' + value);
  } catch (e) {
    return { error: 'Не похоже на ссылку. Вставь адрес страницы целиком.' };
  }
  const host = url.hostname.toLowerCase();
  const parts = url.pathname.split('/').filter(Boolean);

  if (host === 't.me' || host === 'telegram.me' || host === 'www.t.me') {
    const seg = parts[0] === 's' ? parts.slice(1) : parts;
    if (seg.length && /^[A-Za-z0-9_]{5,32}$/.test(seg[0]) &&
        (seg.length === 1 || (seg.length === 2 && /^\d+$/.test(seg[1])))) {
      const username = seg[0].toLowerCase();
      return { feed: 'telegram', source: username, label: 'Telegram · @' + username };
    }
    return { error: 'Нужна ссылка на публичный канал Telegram или его @username.' };
  }

  if (FB_HOSTS.includes(host)) {
    if (parts[0] === 'profile.php') {
      const id = url.searchParams.get('id');
      if (id && /^\d+$/.test(id)) {
        const source = 'https://www.facebook.com/profile.php?id=' + id;
        return { feed: 'facebook', source, label: 'Facebook · профиль ' + id };
      }
      return { error: 'В ссылке на профиль нет числового id.' };
    }
    const vanity = parts[0] || '';
    if (!/^[A-Za-z0-9._-]+$/.test(vanity) || FB_RESERVED.includes(vanity.toLowerCase())) {
      return { error: 'Нужна прямая ссылка на страницу или профиль Facebook, не на пост, группу или ленту.' };
    }
    if (parts.length > 1 && !FB_SUBPAGES.includes(parts[1].toLowerCase())) {
      return { error: 'Нужна прямая ссылка на страницу или профиль Facebook.' };
    }
    const source = 'https://www.facebook.com/' + vanity.toLowerCase();
    return { feed: 'facebook', source, label: 'Facebook · ' + vanity.toLowerCase() };
  }

  return { error: 'Это не Facebook и не Telegram. Вставь ссылку на публичную страницу Facebook или канал Telegram.' };
}

function verdictFor(row) {
  if (!row) return { ok: false, text: 'Источник добавлен, но в отчёте сборки его пока нет. Обнови страницу через минуту.' };
  if (row.error === 'FACEBOOK_LOGIN_REQUIRED') {
    return { ok: false, text: '«' + row.name + '»: Facebook не отдаёт этот профиль анонимному сборщику, стена входа. ' +
      'Постов в RSS не будет. Источник отключится сам после повторных попыток, или отключи его кнопкой в таблице.' };
  }
  if (row.error) {
    return { ok: false, text: '«' + row.name + '»: не удалось прочитать источник в этой сборке. ' +
      'Он остался включённым, следующая сборка попробует снова.' };
  }
  if (row.in_feed > 0) {
    return { ok: true, text: '«' + row.name + '» работает: в этой сборке найдено постов ' + row.found +
      ', в RSS сейчас ' + row.in_feed + '. Новые посты будут появляться сами.' };
  }
  if (row.found > 0) {
    return { ok: false, text: '«' + row.name + '»: страница открывается, но подходящих текстовых постов сборщик не нашёл. ' +
      'Так бывает у профилей с картинками без подписей. Источник остался включённым.' };
  }
  return { ok: false, text: '«' + row.name + '»: страница открылась, но постов сборщик не увидел. Источник остался включённым.' };
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { detectSource, verdictFor };
}

if (typeof document !== 'undefined') {
  const api = 'https://api.github.com/repos/geomack/facebook-rss';
  const byId = id => document.getElementById(id);
  const progress = byId('progress');
  const verdict = byId('verdict');
  const addForm = byId('add');
  const sourceField = byId('source');
  const detected = byId('detected');
  const table = byId('sources');
  const tokenField = byId('token');
  const tokenState = byId('token-state');
  const TOKEN_KEY = 'facebookRssGithubToken';
  const errorLabels = {
    FACEBOOK_LOGIN_REQUIRED: 'Facebook не отдаёт профиль анонимно',
    FACEBOOK_PAGE_UNAVAILABLE: 'Facebook не открыл страницу',
    TELEGRAM_FETCH_FAILED: 'Telegram не открыл канал',
    SOURCE_FETCH_FAILED: 'Ошибка чтения источника'
  };
  let busy = false;
  let sources = [];
  let highlightSource = '';
  let showDisabled = false;
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

  function sourceStatus(row) {
    if (row.auto_disabled) return 'Отключён автоматически: Facebook не отдаёт профиль';
    if (!row.enabled) return 'Отключён';
    if (row.error) return errorLabels[row.error] || 'Ошибка чтения источника';
    if (!row.checked) return 'Нет результата';
    if (row.found === 0) return 'Посты не найдены';
    if (row.selected === 0 || row.in_feed === 0) return 'Нет подходящих текстовых постов';
    if (row.new || row.updated) return 'Работает, есть изменения';
    return 'Работает, без изменений';
  }

  function render() {
    table.replaceChildren();
    const disabledCount = sources.filter(row => !row.enabled).length;
    byId('toggle-disabled').textContent = showDisabled
      ? 'Скрыть отключённые (' + disabledCount + ')'
      : 'Показать отключённые (' + disabledCount + ')';
    for (const row of sources) {
      if (!row.enabled && !showDisabled) continue;
      const tr = table.insertRow();
      if (highlightSource && row.source === highlightSource) tr.className = 'highlight';
      const label = tr.insertCell();
      const title = document.createElement('strong');
      title.textContent = row.name;
      const address = document.createElement('small');
      address.textContent = (row.feed === 'facebook' ? 'Facebook · ' : 'Telegram · @') + row.source;
      label.append(title, document.createElement('br'), address);
      if (row.feed_file) {
        const ownFeed = document.createElement('a');
        ownFeed.href = row.feed_file;
        ownFeed.textContent = 'RSS только этого источника';
        label.append(document.createElement('br'), ownFeed);
      }
      if (row.latest) {
        const url = new URL(row.latest.url);
        if (url.protocol === 'https:' && ['t.me', 'www.facebook.com'].includes(url.hostname)) {
          const latest = document.createElement('a');
          latest.href = url.href;
          latest.textContent = row.latest.title;
          latest.target = '_blank';
          latest.rel = 'noopener noreferrer';
          const date = document.createElement('small');
          date.textContent = new Date(row.latest.date).toLocaleString('ru-RU');
          label.append(document.createElement('br'), latest, document.createElement('br'), date);
        }
      }
      const state = tr.insertCell();
      state.textContent = sourceStatus(row);
      state.className = row.error || row.auto_disabled ? 'status-error' : row.checked && row.enabled ? 'status-ok' : '';
      for (const value of [row.found, row.new, row.updated, row.in_feed]) {
        tr.insertCell().textContent = row.checked || value ? String(value) : '—';
      }
      const button = document.createElement('button');
      button.textContent = row.enabled ? 'Отключить' : 'Включить';
      button.disabled = busy;
      button.addEventListener('click', () => run({
        action: row.enabled ? 'remove' : 'add', feed: row.feed, source: row.source
      }));
      tr.insertCell().append(button);
    }
  }

  async function report() {
    const response = await fetch('sources.json?check=' + Date.now(), { cache: 'no-store' });
    if (!response.ok) throw new Error('Отчёт ещё не опубликован.');
    const data = await response.json();
    sources = data.sources;
    byId('last').textContent = 'Последняя опубликованная сборка • ' +
      new Date(data.built_at).toLocaleString('ru-RU') +
      ' • источников включено: ' + sources.filter(row => row.enabled).length;
    render();
    return data;
  }

  async function github(path, token, body) {
    const response = await fetch(api + path, {
      method: body ? 'POST' : 'GET',
      cache: 'no-store',
      headers: {
        Accept: 'application/vnd.github+json',
        Authorization: 'Bearer ' + token,
        'X-GitHub-Api-Version': '2026-03-10',
        ...(body && { 'Content-Type': 'application/json' })
      },
      ...(body && { body: JSON.stringify(body) })
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error('GitHub ' + response.status + ': ' + (error.message || 'ошибка запроса'));
    }
    return response.status === 204 ? {} : response.json();
  }

  function showVerdict(result) {
    verdict.textContent = result.text;
    verdict.className = result.ok ? 'verdict-ok' : 'verdict-bad';
    verdict.hidden = false;
  }

  async function run(inputs, addedSource) {
    if (busy) return false;
    const token = tokenField.value.trim();
    if (!token) {
      byId('access').open = true;
      tokenField.focus();
      progress.textContent = 'Один раз вставь токен GitHub, дальше он сохранится на этом устройстве.';
      return false;
    }
    busy = true;
    byId('refresh').disabled = addForm.querySelector('button').disabled = true;
    render();
    const startedAt = Date.now();
    const elapsed = () => Math.floor((Date.now() - startedAt) / 1000);
    const say = text => {
      progress.textContent = text + ' Прошло ' + elapsed() + ' с.';
      addForm.querySelector('button').textContent = 'Работаю… ' + elapsed() + ' с';
    };
    let runId;
    try {
      // Builds run strictly one at a time and GitHub cancels a queued run
      // when a newer one queues behind the same group, so a cancelled add
      // is re-dispatched automatically instead of dying silently.
      for (let attempt = 1; attempt <= 4; attempt++) {
        say(attempt === 1 ? 'Запускаю сборку…' :
          'Предыдущий запуск вытеснила другая сборка, запускаю снова, попытка ' + attempt + '…');
        const started = await github('/actions/workflows/rss.yml/dispatches', token, {
          ref: 'main', inputs, return_run_details: true
        });
        runId = started.workflow_run_id;
        if (!runId) throw new Error('GitHub принял запуск, но не вернул его номер. Обнови страницу через пару минут.');
        const expires = Date.now() + 15 * 60 * 1000;
        let cancelled = false;
        while (Date.now() < expires) {
          await delay(5000);
          // The source may already be published by a parallel build; that
          // is success even if this exact run has not finished.
          const published = await report().catch(() => null);
          const row = addedSource && sources.find(r => r.source === addedSource);
          if (row && row.checked && published &&
              new Date(published.built_at).getTime() >= startedAt - 120000) {
            progress.textContent = 'Готово за ' + elapsed() + ' с. RSS опубликован.';
            highlightSource = addedSource;
            render();
            showVerdict(verdictFor(row));
            const rowEl = table.querySelector('.highlight');
            if (rowEl) rowEl.scrollIntoView({ block: 'center', behavior: 'smooth' });
            return true;
          }
          const data = await github('/actions/runs/' + runId, token);
          if (data.status !== 'completed') {
            say(data.status === 'in_progress'
              ? 'Проверяю источники и собираю RSS…'
              : 'Сборка в очереди за другой сборкой, это нормально…');
            continue;
          }
          if (data.conclusion === 'cancelled') { cancelled = true; break; }
          if (data.conclusion !== 'success') throw new Error(
            'Сборка завершилась с ошибкой (' + data.conclusion + ').');
          say('Сборка готова, жду публикации RSS…');
          const after = await report().catch(() => null);
          if (after && Number(after.run_id) === Number(runId)) {
            progress.textContent = 'Готово за ' + elapsed() + ' с. RSS опубликован.';
            if (addedSource) {
              highlightSource = addedSource;
              render();
              showVerdict(verdictFor(sources.find(r => r.source === addedSource)));
            }
            return true;
          }
        }
        if (!cancelled) break;
      }
      const row = addedSource && sources.find(r => r.source === addedSource);
      if (row) {
        showVerdict(verdictFor(row));
        progress.textContent = 'Источник в таблице ниже, вердикт выше. Сборка заняла дольше обычного.';
        return true;
      }
      throw new Error('Сборка заняла дольше 15 минут. Источник мог добавиться, обнови страницу и посмотри таблицу.');
    } catch (error) {
      progress.textContent = error.message;
      if (runId) {
        const link = document.createElement('a');
        link.href = 'https://github.com/geomack/facebook-rss/actions/runs/' + runId;
        link.textContent = 'Открыть запуск';
        progress.append(' ', link);
      }
      return false;
    } finally {
      busy = false;
      byId('refresh').disabled = addForm.querySelector('button').disabled = false;
      addForm.querySelector('button').textContent = 'Добавить и проверить';
      render();
    }
  }

  function refreshDetected() {
    const value = sourceField.value.trim();
    if (!value) { detected.textContent = ''; return null; }
    const result = detectSource(value);
    detected.textContent = result.error || ('Определил: ' + result.label);
    detected.className = result.error ? 'status-error' : 'status-ok';
    return result;
  }

  sourceField.addEventListener('input', refreshDetected);
  addForm.addEventListener('submit', async event => {
    event.preventDefault();
    const result = refreshDetected();
    if (!result || result.error) { sourceField.focus(); return; }
    const name = addForm.elements.name.value.trim();
    verdict.hidden = true;
    if (await run({ action: 'add', feed: result.feed, source: result.source, name }, result.source)) {
      sourceField.value = '';
      addForm.elements.name.value = '';
      detected.textContent = '';
    }
  });
  byId('refresh').addEventListener('click', () => run({ action: 'refresh' }));
  byId('toggle-disabled').addEventListener('click', () => {
    showDisabled = !showDisabled;
    render();
  });

  /* Token: saved on this device only, sent only to api.github.com. */
  function refreshTokenState() {
    const saved = Boolean(localStorage.getItem(TOKEN_KEY));
    tokenState.textContent = saved
      ? 'Токен сохранён на этом устройстве. Вводить его снова не надо.'
      : 'Токен пока не сохранён. Вставь его один раз, он останется на этом устройстве.';
    byId('forget-token').hidden = !saved;
  }
  const savedToken = localStorage.getItem(TOKEN_KEY);
  if (savedToken) tokenField.value = savedToken;
  tokenField.addEventListener('change', () => {
    const value = tokenField.value.trim();
    if (value) localStorage.setItem(TOKEN_KEY, value);
    refreshTokenState();
  });
  byId('forget-token').addEventListener('click', () => {
    localStorage.removeItem(TOKEN_KEY);
    tokenField.value = '';
    refreshTokenState();
  });
  refreshTokenState();

  /* Bookmarklet: open this page prefilled with the Facebook page being viewed. */
  const bookmarklet = byId('bookmarklet');
  if (bookmarklet) {
    bookmarklet.href = "javascript:void(window.open('https://geomack.github.io/facebook-rss/manage.html?source='+" +
      "encodeURIComponent(location.href),'_blank'))";
  }

  /* Prefill from ?source=, used by the bookmarklet. */
  const prefill = new URLSearchParams(location.search).get('source');
  if (prefill) {
    sourceField.value = prefill;
    refreshDetected();
    sourceField.focus();
  }

  function refreshReport() {
    if (!busy) report().catch(error => { byId('last').textContent = error.message; });
  }
  refreshReport();
  setInterval(refreshReport, 20000);
}
