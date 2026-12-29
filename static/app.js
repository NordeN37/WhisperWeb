/* Страница whisper-lab. Ванильный JS без сборки и без внешних зависимостей:
   одна из целей пакета — открыть index.html на любой машине, где поднят
   сервис, и не тащить туда node_modules. */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const state = {
  token: localStorage.getItem('whisper-token') || '',
  jobs: [],
  openId: null,
  result: null,
  segments: [],
  timer: null,
};

// --- транспорт ---

async function api(path, opts = {}) {
  const headers = new Headers(opts.headers || {});
  if (state.token) headers.set('X-Api-Token', state.token);
  const res = await fetch(path, { ...opts, headers });
  if (res.status === 401) {
    $('#token').hidden = false;
    throw new Error('нужен API-токен');
  }
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try { detail = (await res.json()).detail || detail; } catch { /* не JSON */ }
    throw new Error(detail);
  }
  return res.status === 204 ? null : res.json();
}

// Прямые ссылки (звук, скачивание) заголовок не несут — токен уходит в query.
const link = (path) => (state.token ? `${path}${path.includes('?') ? '&' : '?'}token=${encodeURIComponent(state.token)}` : path);

// --- утилиты ---

const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

function hms(sec) {
  sec = Math.max(0, Math.round(sec || 0));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
           : `${m}:${String(s).padStart(2, '0')}`;
}

const mb = (bytes) => `${(bytes / 1048576).toFixed(1)} МБ`;

const STATE_RU = { queued: 'в очереди', running: 'считаю', done: 'готово', error: 'ошибка', canceled: 'отменено' };

// --- состояние движка ---

async function refreshHealth() {
  const dot = $('#dot'), label = $('#engine');
  try {
    const h = await api('/api/health');
    $('#token').hidden = !h.auth;
    $('#limit').textContent = `до ${h.limits.max_upload_mb} МБ на файл`;
    const e = h.engine;
    dot.className = 'dot ' + (e.busy ? 'busy' : e.loaded ? 'ok' : '');
    label.textContent = `${e.model} · ${e.device}/${e.compute_type} · ${e.busy ? 'считает' : e.loaded ? 'в памяти' : 'не загружена'}`;
    $('#warmup').disabled = e.loaded;
  } catch (err) {
    dot.className = 'dot err';
    label.textContent = err.message;
  }
}

// --- очередь ---

function renderJobs() {
  const list = $('#jobs');
  if (!state.jobs.length) {
    list.innerHTML = '<li class="muted pad">Пока пусто.</li>';
    return;
  }
  list.innerHTML = '';
  for (const job of state.jobs) {
    const li = document.createElement('li');
    li.className = 'job' + (job.id === state.openId ? ' active' : '');
    li.dataset.id = job.id;
    const done = job.status === 'done' || job.status === 'canceled';
    const stageText = job.stage === 'diarize' ? 'Разделяю спикеров' : job.stage === 'enhance' ? 'Улучшение речи' : job.stage === 'convert' ? 'Оптимизация аудио (FLAC)' : job.stage === 'transcribe' ? 'Распознаю речь' : '';
    const summary = job.summary
      ? `${job.summary.language || '—'} · ${hms(job.duration)} · ${job.summary.speed}× · ${job.summary.chars} симв.`
      : job.error || (stageText ? `${stageText} · ${Math.round(job.progress*100)}%` : `${mb(job.size)}`);
    li.innerHTML = `
      <span class="name" title="${esc(job.filename)}">${esc(job.filename)}</span>
      <span class="state ${job.status}">${STATE_RU[job.status] || job.status}</span>
      <span class="meta">${esc(summary)}</span>
      ${job.status === 'running' || job.status === 'queued'
        ? `<span class="bar"><i style="width:${Math.round(job.progress * 100)}%"></i></span>` : ''}`;
    const kill = document.createElement('button');
    kill.className = 'kill';
    kill.type = 'button';
    kill.title = done || job.status === 'error' ? 'Удалить' : 'Отменить';
    kill.textContent = '×';
    kill.onclick = async (ev) => {
      ev.stopPropagation();
      try {
        if (job.status === 'running' || job.status === 'queued') await api(`/api/jobs/${job.id}/cancel`, { method: 'POST' });
        else await api(`/api/jobs/${job.id}`, { method: 'DELETE' });
        if (state.openId === job.id) { state.openId = null; clearResult(); }
        await poll();
      } catch (err) { alert(err.message); }
    };
    li.querySelector('.state').after(kill);
    li.onclick = () => openJob(job.id);
    list.appendChild(li);
  }
}

async function poll() {
  try {
    state.jobs = await api('/api/jobs');
    renderJobs();
    // Автоматически открываем расшифровку, как только она досчиталась.
    const fresh = state.jobs.find((j) => j.id === state.openId);
    if (fresh && fresh.status !== 'running' && fresh.status !== 'queued' && !state.result) await openJob(fresh.id);
    if (!state.openId) {
      const first = state.jobs.find((j) => j.status === 'done');
      if (first) await openJob(first.id);
    }
  } catch { /* сеть моргнула — попробуем на следующем тике */ }
  await refreshHealth();
  schedule();
}

function schedule() {
  clearTimeout(state.timer);
  const active = state.jobs.some((j) => j.status === 'running' || j.status === 'queued');
  state.timer = setTimeout(poll, active ? 1200 : 8000);
}

// --- отправка ---

async function upload(files) {
  for (const file of files) {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('language', $('#language').value);
    fd.append('task', $('#task').value);
    fd.append('beam_size', $('#beam').value);
    fd.append('vad', $('#vad').checked);
    fd.append('word_timestamps', $('#words').checked);
    fd.append('initial_prompt', $('#prompt').value);
    fd.append('hotwords', $('#hotwords').value);
    fd.append('diarize', $('#diarize').checked);
    fd.append('enhance', $('#enhance').checked);
    fd.append('num_speakers', $('#num-speakers').value || '0');
    try {
      const job = await api('/api/jobs', { method: 'POST', body: fd });
      state.openId = job.id;
      state.result = null;
    } catch (err) {
      alert(`${file.name}: ${err.message}`);
    }
  }
  await poll();
}

// --- результат ---

function clearResult() {
  state.result = null;
  state.segments = [];
  $('#result').innerHTML = '<div class="empty muted"><p>Здесь появится расшифровка.</p></div>';
}

async function openJob(id) {
  state.openId = id;
  const job = await api(`/api/jobs/${id}?full=true`);
  renderJobs();

  if (job.status === 'error') {
    $('#result').innerHTML = `<div class="err-box">${esc(job.error || 'неизвестная ошибка')}</div>`;
    return;
  }
  if (!job.result) {
    const pct = Math.round(job.progress * 100);
    $('#result').innerHTML = `<div class="empty muted"><p>${STATE_RU[job.status]}… ${job.stage === 'enhance' ? 'подавляю шум и выравниваю громкость' : job.stage === 'convert' ? 'выделяю звук и сжимаю без потерь' : job.stage === 'diarize' ? `разделяю говорящих · ${pct}%` : `${pct}%`}</p></div>`;
    return;
  }

  state.result = job.result;
  const node = $('#tpl-result').content.cloneNode(true);
  $('.fname', node).textContent = job.filename;
  const r = job.result;
  $('.stats', node).textContent =
    `${r.language} (${Math.round(r.language_probability * 100)}%) · ${hms(r.duration)} · ${r.speed}× реального времени · ${r.segments.length} реплик`;

  if (job.optimized_size) {
    $('.stats', node).textContent += ` · ${mb(job.size)} → ${mb(job.optimized_size)} (FLAC)`;
    const stored = job.optimized_size + (job.original_audio_size || 0);
    if (job.original_audio_size) $('.stats', node).textContent += ` · обе версии: ${mb(stored)}`;
    if (job.size > stored) $('.stats', node).textContent += ` · экономия ${Math.round(100*(1-stored/job.size))}%`;
  }

  const player = $('.player', node);
  if (job.has_audio) player.src = link(`/api/jobs/${id}/audio`);
  else player.remove();
  if (job.enhancement_warning) $('.enhancement-warning', node).textContent = job.enhancement_warning;
  if (job.has_audio && job.original_audio_size) {
    $('.stats', node).textContent += ' · речь улучшена';
    const variant = $('.audio-variant', node);
    variant.hidden = false;
    $('select', variant).onchange = (event) => {
      const position = player.currentTime;
      const playing = !player.paused;
      player.addEventListener('loadedmetadata', () => {
        player.currentTime = Math.min(position, player.duration);
        if (playing) player.play().catch(() => {});
      }, {once: true});
      player.src = link(`/api/jobs/${id}/audio?variant=${event.target.value}`);
    };
  }

  $$('.downloads a', node).forEach((a) => { a.dataset.job = id; });
  $('.copy', node).onclick = async (ev) => {
    const res = await fetch(link(`/api/jobs/${id}/download?format=txt&inline=true`));
    await navigator.clipboard.writeText(await res.text());
    ev.target.textContent = 'Скопировано';
    setTimeout(() => { ev.target.textContent = 'Скопировать текст'; }, 1500);
  };
  $('.maxline', node).oninput = (ev) => setDownloadLinks(id, ev.target.value);
  $('.search', node).oninput = (ev) => filterSegments(ev.target.value);

  if (r.diarization_status === 'error') $('.speaker-warning',node).textContent = `Текст готов, но разделение спикеров не удалось: ${r.diarization_error || 'неизвестная ошибка'}`;
  if (r.speaker_labels) {
    $('.stats', node).textContent += ` · ${r.speaker_count || 0} спикеров`;
    const editor = $('.speaker-editor', node);
    const title = document.createElement('strong'); title.textContent='Имена спикеров'; editor.append(title);
    const fields = document.createElement('div'); fields.className='speaker-fields'; editor.append(fields);
    const inputMap = {};
    for (const [key,name] of Object.entries(r.speaker_labels)) {
      if (key === 'UNKNOWN') continue;
      const label = document.createElement('label'); label.textContent=key;
      const inp = document.createElement('input'); inp.type='text'; inp.maxLength=60; inp.value=name; inputMap[key]=inp;
      label.append(inp); fields.append(label);
    }
    if (Object.keys(inputMap).length) {
      const save = document.createElement('button'); save.type='button'; save.className='btn'; save.textContent='Сохранить имена';
      save.onclick=async()=>{try{ const names=Object.fromEntries(Object.entries(inputMap).map(([k,v])=>[k,v.value])); await api(`/api/jobs/${id}/speakers`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify(names)}); await openJob(id); }catch(err){alert(err.message);}};
      editor.append(save);
    }
  }
  const ol = $('.segments', node);
  ol.innerHTML = r.segments.map((s) => {
    const suspect = s.no_speech_prob > 0.6;
    return `<li class="seg${suspect ? ' suspect' : ''}" data-start="${s.start}" data-end="${s.end}"
      ${suspect ? 'title="Высокая вероятность тишины — возможна галлюцинация"' : ''}>
      <time>${hms(s.start)}</time><div>${s.speaker ? `<span class="speaker-tag">${esc(r.speaker_labels?.[s.speaker] || s.speaker)}</span>` : ""}<span class="txt">${esc(s.text.trim())}</span></div></li>`;
  }).join('');

  $('#result').replaceChildren(node);
  state.segments = $$('#result .seg');
  if (r.speaker_labels) {
    state.segments.forEach((li,index)=>{
      const seg=r.segments[index],tag=$('.speaker-tag',li); if(!tag) return;
      const select=document.createElement('select');select.className='speaker-select';select.title='Исправить спикера этой реплики';
      for(const [key,name] of Object.entries(r.speaker_labels)) { const o=document.createElement('option');o.value=key;o.textContent=name;select.append(o); }
      select.value=seg.speaker;
      select.onchange=async()=>{const previous=seg.speaker;try{ await api(`/api/jobs/${id}/segments/${seg.id}/speaker`,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({speaker:select.value})});seg.speaker=select.value; }catch(err){select.value=previous;alert(err.message);}};
      tag.replaceWith(select);
    });
  }
  bindPlayer();
  setDownloadLinks(id, $('#result .maxline').value);
}

function setDownloadLinks(id, maxLine) {
  $$('#result .downloads a').forEach((a) => {
    const fmt = a.dataset.fmt;
    const extra = fmt === 'srt' || fmt === 'vtt' ? `&max_line=${maxLine}` : '';
    a.href = link(`/api/jobs/${id}/download?format=${fmt}${extra}`);
  });
}

function bindPlayer() {
  const player = $('#result .player');
  state.segments.forEach((li) => {
    li.querySelector('time').onclick = () => {
      if (!player) return;
      player.currentTime = parseFloat(li.dataset.start);
      player.play();
    };
  });
  if (!player) return;
  player.ontimeupdate = () => {
    const t = player.currentTime;
    for (const li of state.segments) {
      const on = t >= parseFloat(li.dataset.start) && t < parseFloat(li.dataset.end);
      if (on !== li.classList.contains('playing')) {
        li.classList.toggle('playing', on);
        if (on) li.scrollIntoView({ block: 'nearest' });
      }
    }
  };
}

function filterSegments(query) {
  const q = query.trim().toLowerCase();
  for (const li of state.segments) {
    const txt = li.querySelector('.txt');
    const raw = txt.textContent;
    if (!q) { li.classList.remove('hidden'); txt.innerHTML = esc(raw); continue; }
    const hit = raw.toLowerCase().includes(q);
    li.classList.toggle('hidden', !hit);
    txt.innerHTML = hit
      ? esc(raw).replace(new RegExp(`(${q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')})`, 'gi'), '<mark>$1</mark>')
      : esc(raw);
  }
}

// --- события ---

function init() {
  const fileInput = $('#file'), drop = $('#drop');
  drop.onclick = () => fileInput.click();
  drop.onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fileInput.click(); } };
  fileInput.onchange = () => { upload([...fileInput.files]); fileInput.value = ''; };

  ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => {
    e.preventDefault(); drop.classList.add('over');
  }));
  ['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, () => drop.classList.remove('over')));
  drop.addEventListener('drop', (e) => { e.preventDefault(); upload([...e.dataTransfer.files]); });
  // Мимо зоны — браузер иначе просто откроет файл и потеряет страницу.
  window.addEventListener('dragover', (e) => e.preventDefault());
  window.addEventListener('drop', (e) => e.preventDefault());

  const token = $('#token');
  token.value = state.token;
  token.onchange = () => {
    state.token = token.value.trim();
    localStorage.setItem('whisper-token', state.token);
    poll();
  };

  $('#warmup').onclick = async (ev) => {
    ev.target.disabled = true;
    ev.target.textContent = 'Гружу…';
    try { await api('/api/model/load', { method: 'POST' }); }
    catch (err) { alert(err.message); }
    ev.target.textContent = 'Прогреть модель';
    refreshHealth();
  };
  $('#refresh').onclick = poll;

  // Turbo дистиллировали только под расшифровку — переводит он плохо, и об этом
  // честнее предупредить до запуска часовой лекции, а не после.
  const taskHint = () => {
    const turbo = $('#engine').textContent.includes('turbo');
    $('#task-hint').textContent =
      $('#task').value === 'translate' && turbo
        ? 'У turbo перевод слабый — для него нужна WHISPER_MODEL=large-v3'
        : '';
  };
  $('#task').addEventListener('change', taskHint);
  setTimeout(taskHint, 800);

  // Настройки формы переживают перезагрузку — их каждый раз переставлять тошно.
  ['language', 'task', 'beam', 'prompt', 'hotwords'].forEach((id) => {
    const el = $('#' + id);
    const saved = localStorage.getItem('whisper-' + id);
    if (saved !== null) el.value = saved;
    el.addEventListener('change', () => localStorage.setItem('whisper-' + id, el.value));
  });

  poll();
}

init();
