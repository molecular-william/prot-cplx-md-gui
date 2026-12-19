/* Complex MD dashboard — no build step, no third-party JavaScript. */
(() => {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  function append(node, children) {
    for (const child of children.flat(Infinity)) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === 'class') node.className = value;
      else if (key === 'text') node.textContent = value;
      else if (['checked', 'disabled', 'selected', 'hidden', 'value'].includes(key)) node[key] = value;
      else if (key === 'dataset') Object.assign(node.dataset, value);
      else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2).toLowerCase(), value);
      else node.setAttribute(key, value);
    }
    return append(node, children);
  }

  function svgEl(tag, attrs = {}, ...children) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === 'text') node.textContent = value;
      else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2).toLowerCase(), value);
      else node.setAttribute(key, value);
    }
    return append(node, children);
  }

  async function api(path, options = {}) {
    const { json, ...rest } = options;
    const headers = new Headers(rest.headers || {});
    if (json !== undefined) {
      headers.set('Content-Type', 'application/json');
      rest.body = JSON.stringify(json);
    }
    let response;
    try {
      response = await fetch(path, { ...rest, headers });
    } catch (error) {
      throw new Error('Could not reach the local dashboard service.');
    }
    const text = await response.text();
    let data = text;
    try { data = text ? JSON.parse(text) : null; } catch (error) { /* plain text */ }
    if (!response.ok) {
      let message = '';
      if (data && typeof data === 'object' && typeof data.error === 'string') message = data.error;
      else if (typeof data === 'string') message = data.trim().slice(0, 800);
      throw new Error(message || `Request failed (HTTP ${response.status}).`);
    }
    return data;
  }

  function showNotice(message) {
    const node = $('#global-notice');
    if (!node) return;
    node.textContent = message || '';
    node.hidden = !message;
    node.className = 'notice error';
  }

  function hideNotice() {
    const node = $('#global-notice');
    if (node) node.hidden = true;
  }

  function setConnection(text, ok) {
    const node = $('#connection');
    if (!node) return;
    node.textContent = text;
    node.className = `connection ${ok ? 'ok' : 'bad'}`;
  }

  function formatDate(value) {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '—';
    return date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  }

  function formatDuration(start, end) {
    if (!start) return '—';
    const begin = new Date(start).getTime();
    if (Number.isNaN(begin)) return '—';
    const finish = end ? new Date(end).getTime() : Date.now();
    const seconds = Math.max(0, Math.floor((finish - begin) / 1000));
    if (seconds < 60) return `${seconds}s`;
    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return `${minutes}m ${seconds % 60}s`;
    const hours = Math.floor(minutes / 60);
    return `${hours}h ${minutes % 60}m`;
  }

  function fmt(value, digits = 2) {
    if (value === null || value === undefined || !Number.isFinite(Number(value))) return '—';
    return Number(value).toFixed(digits);
  }

  function pct(value, digits = 0) {
    if (value === null || value === undefined || !Number.isFinite(Number(value))) return '—';
    return `${(Number(value) * 100).toFixed(digits)}%`;
  }

  function titleStatus(status) {
    return ({ queued: 'Queued', running: 'Running', completed: 'Completed', failed: 'Failed', cancelled: 'Cancelled' })[status] || status;
  }

  function statusPill(status) {
    return el('span', { class: `pill ${status}`, text: titleStatus(status) });
  }

  function stageStatusWord(status) {
    return ({ completed: 'done', running: 'running', failed: 'failed', cancelled: 'cancelled', pending: 'waiting' })[status] || status || 'waiting';
  }

  function stageRail(run, withStatus = false) {
    const list = el('ol', { class: 'stage-rail' });
    for (const stage of run.stages || []) {
      const item = el('li', { class: stage.status || 'pending' }, el('strong', { text: stage.label || stage.name }));
      if (withStatus) item.append(el('small', { text: stageStatusWord(stage.status) }));
      list.append(item);
    }
    return list;
  }

  function readinessRow(name, ok, value, detail = '') {
    return el('div', { class: `readiness-row ${ok ? 'ok' : 'missing'}`, title: detail || value || '' },
      el('span', {}, el('span', { class: 'dot', 'aria-hidden': 'true' }), name),
      el('span', { class: 'value', text: value || (ok ? 'ready' : 'missing') }));
  }

  function renderReadiness(container, report) {
    if (!container) return;
    container.replaceChildren();
    const tools = report.tools || {};
    const toolRow = (name, key) => {
      const tool = tools[key] || {};
      const value = tool.available ? (tool.version || 'available') : 'missing';
      return readinessRow(name, tool.available, value, tool.detail || tool.path || '');
    };
    container.append(toolRow('GROMACS', 'gromacs'));
    container.append(toolRow('martinize2', 'martinize2'));
    container.append(toolRow('insane', 'insane'));
    const missing = report.forcefield?.missing || [];
    container.append(readinessRow('Martini 3 force field', missing.length === 0,
      missing.length ? `missing ${missing.length}` : 'bundled', (report.forcefield?.path || '')));
    container.append(readinessRow('Python libraries', Boolean(report.python_packages_ok),
      report.python_packages_ok ? 'all available' : 'missing',
      (report.python_packages || []).map((row) => `${row.name} ${row.available ? (row.version || 'yes') : 'missing'}`).join(', ')));
    const gpus = report.gpus || [];
    container.append(readinessRow('GPU', gpus.length > 0,
      gpus.length ? `${gpus.length} device${gpus.length === 1 ? '' : 's'}` : 'CPU only',
      gpus.map((gpu) => `${gpu.index}: ${gpu.name}, ${gpu.free_mib} MiB free`).join('; ')));
  }

  function populateGpuSelect(report) {
    const select = $('#gpu-select');
    if (!select) return;
    select.replaceChildren();
    select.append(el('option', { value: '', text: 'Auto — most free GPU' }));
    select.append(el('option', { value: '-1', text: 'CPU only (slower)' }));
    for (const gpu of report.gpus || []) {
      select.append(el('option', { value: String(gpu.index), text: `${gpu.index} · ${gpu.name} · ${gpu.free_mib} MiB free` }));
    }
  }

  // ----------------------------------------------------------------------------------------------------------
  // Runs list
  // ----------------------------------------------------------------------------------------------------------

  function currentStage(run) {
    return (run.stages || []).find((stage) => stage.status === 'running');
  }

  function runOutcome(run) {
    const summary = run.result_summary;
    if (run.status === 'completed') {
      if (!summary) return [el('span', { text: 'Completed. Open the run for its results.' })];
      if (!summary.predicted_interfaces) {
        return [
          el('strong', { text: 'No predicted interface contacts' }),
          el('span', { text: ' · the starting model has no inter-chain residue contacts below 0.6 nm, so there is no interface to validate.' }),
        ];
      }
      const parts = [];
      parts.push(el('strong', { text: `${summary.retained} of ${summary.predicted_interfaces} predicted interface${summary.predicted_interfaces === 1 ? '' : 's'} retained` }));
      parts.push(el('span', { text: ` · mean contact retention ${pct(summary.mean_native_contact_retention)} · ${summary.hotspot_residues} candidate hotspot residue${summary.hotspot_residues === 1 ? '' : 's'}` }));
      if (summary.mixed || summary.lost) parts.push(el('span', { text: ` · ${summary.mixed} mixed, ${summary.lost} lost` }));
      return parts;
    }
    if (run.status === 'running') {
      const stage = currentStage(run);
      return [el('span', { text: `Running ${stage ? stage.label : 'the pipeline'} · ${formatDuration(run.started_at)} elapsed` })];
    }
    if (run.status === 'queued') {
      return [el('span', { text: 'Waiting for the worker. Runs execute one at a time.' })];
    }
    if (run.status === 'failed') {
      const failed = (run.stages || []).find((stage) => stage.status === 'failed');
      const text = run.error ? String(run.error).split('\n')[0] : 'No error message was recorded.';
      return [el('strong', { text: `Stopped at ${failed ? failed.label : 'a stage'}` }), el('span', { text: ` — ${text.slice(0, 220)}` })];
    }
    return [el('span', { text: 'Cancelled before completion. Open the run to retry it.' })];
  }

  function runRow(run) {
    const chainIds = (run.input?.chains || []).map((chain) => chain.id).join(', ') || '—';
    const membrane = (run.input?.membrane_chains || []).join(', ') || '—';
    const meta = [
      `Created ${formatDate(run.created_at)}`,
      `Chains ${chainIds}`,
      `Membrane ${membrane}`,
      `${run.settings?.production_ns ?? '—'} ns production`,
    ];
    const main = el('div', { class: 'run-main' },
      el('h3', {}, el('a', { href: `/runs/${run.id}`, text: run.name })),
      el('div', { class: 'run-meta' }, meta.map((item) => el('span', { text: item }))));
    const result = el('div', { class: 'run-result' }, runOutcome(run));
    const actions = el('div', { class: 'run-row-actions' },
      statusPill(run.status),
      el('a', { class: 'button secondary small-button', href: `/runs/${run.id}`, text: 'Open run' }));
    return el('article', { class: 'run-row' }, main, result, actions);
  }

  function renderRuns(runs) {
    const list = $('#runs-list');
    const count = $('#runs-count');
    list.replaceChildren();
    count.textContent = runs.length ? `${runs.length} run${runs.length === 1 ? '' : 's'}` : '';
    const active = runs.find((run) => run.status === 'running') || runs.find((run) => run.status === 'queued');
    const now = $('#running-now');
    if (active) {
      now.hidden = false;
      const title = el('h2', {}, el('a', { href: `/runs/${active.id}`, text: active.name }));
      now.replaceChildren(
        el('div', { class: 'running-now-top' },
          el('div', {},
            el('span', { class: 'eyebrow', text: active.status === 'running' ? 'RUNNING NOW' : 'QUEUED' }),
            title,
            el('div', { class: 'running-now-meta', text: `${formatDate(active.created_at)} · ${active.settings?.production_ns ?? '—'} ns production · ${formatDuration(active.started_at)} elapsed` })),
          el('a', { class: 'button secondary small-button', href: `/runs/${active.id}`, text: 'Open run' })),
        stageRail(active, true));
    } else {
      now.hidden = true;
      now.replaceChildren();
    }
    if (!runs.length) {
      list.append(el('div', { class: 'empty-call' },
        el('h3', { text: 'No runs yet' }),
        el('p', { text: 'Start by uploading a predicted complex. The bundled glycophorin A example lets you try the pipeline immediately.' }),
        el('a', { class: 'button primary', href: '/new', text: 'New run' })));
      return;
    }
    for (const run of runs) list.append(runRow(run));
  }

  function initRuns() {
    const state = { runs: [], timer: null, loading: false, readinessLoaded: false };

    async function loadReadiness() {
      try {
        const report = await api('/api/readiness');
        state.readinessLoaded = true;
        const banner = $('#readiness-banner');
        if (!report.ready) {
          banner.hidden = false;
          banner.replaceChildren(
            el('strong', { text: 'Simulation tools are not ready. ' }),
            document.createTextNode(report.issue || 'At least one required tool is missing.'),
            document.createTextNode(' '),
            el('a', { href: '/methods', text: 'See Methods' }));
        } else {
          banner.hidden = true;
          banner.replaceChildren();
        }
      } catch (error) {
        const banner = $('#readiness-banner');
        banner.hidden = false;
        banner.textContent = `Could not check tool readiness: ${error.message}`;
      }
    }

    async function load() {
      if (state.loading) return;
      state.loading = true;
      clearTimeout(state.timer);
      try {
        const data = await api('/api/runs');
        state.runs = data.runs || [];
        renderRuns(state.runs);
        setConnection('Connected', true);
        hideNotice();
        const active = state.runs.some((run) => run.status === 'queued' || run.status === 'running');
        state.timer = setTimeout(load, active ? 2500 : 8000);
      } catch (error) {
        setConnection('Disconnected', false);
        showNotice(error.message);
        state.timer = setTimeout(load, 6000);
      } finally {
        state.loading = false;
      }
    }

    loadReadiness();
    load();
  }

  // ----------------------------------------------------------------------------------------------------------
  // New run
  // ----------------------------------------------------------------------------------------------------------

  function initNew() {
    const state = { inspection: null, readiness: null, inspecting: false, busy: false, autoName: '', nameTouched: false };
    const fileInput = $('#structure-file');
    const exampleButton = $('#example-button');
    const createButton = $('#create-run');
    const createStatus = $('#create-status');
    const inspectStatus = $('#inspect-status');
    const inspectError = $('#inspect-error');
    const runName = $('#run-name');

    function setInspectStatus(message) {
      if (!inspectStatus) return;
      inspectStatus.hidden = !message;
      inspectStatus.textContent = message || '';
    }

    function setInspectError(message) {
      inspectError.hidden = !message;
      inspectError.textContent = message || '';
    }

    function setCreateStatus(message) {
      createStatus.hidden = !message;
      createStatus.textContent = message || '';
    }

    function selectedMembrane() {
      return $$('input[name="membrane-chain"]:checked').map((input) => input.value);
    }

    function updateCreateButton() {
      const selected = selectedMembrane().length;
      const ready = Boolean(state.readiness && state.readiness.ready);
      createButton.disabled = !(state.inspection && ready && !state.busy && !state.inspecting && selected > 0);
      const chainError = $('#chain-error');
      if (chainError) {
        chainError.hidden = !(state.inspection && selected === 0);
        chainError.textContent = 'Choose at least one chain to embed in the membrane.';
      }
    }

    function renderChainOptions(result) {
      const list = $('#chain-list');
      list.replaceChildren();
      for (const chain of result.chains) {
        const checked = (result.defaults?.membrane_chains || []).includes(chain.id);
        const checkbox = el('input', { type: 'checkbox', name: 'membrane-chain', value: chain.id, checked });
        if (chain.original_id && chain.original_id !== chain.id) {
          checkbox.setAttribute('aria-label', `Chain ${chain.id}, input chain ${chain.original_id}`);
        } else {
          checkbox.setAttribute('aria-label', `Chain ${chain.id}`);
        }
        const facts = [];
        facts.push(el('span', { text: `${chain.n_residues} residues` }));
        facts.push(el('span', { class: chain.tm_like ? 'tm-yes' : '', text: chain.tm_like ? 'possible membrane helix' : 'no long hydrophobic stretch' }));
        if (chain.tm_score !== null && chain.tm_score !== undefined) facts.push(el('span', { text: `hydrophobic-window score ${chain.tm_score}` }));
        if (chain.mean_bfactor !== null && chain.mean_bfactor !== undefined) facts.push(el('span', { text: `mean B-factor ${chain.mean_bfactor}` }));
        const sequence = chain.sequence || '';
        const preview = sequence.length > 90 ? `${sequence.slice(0, 90)}…` : sequence;
        const input = el('label', { class: `chain-option${checked ? ' checked' : ''}` },
          checkbox,
          el('div', {},
            el('strong', { text: `Chain ${chain.id}${chain.original_id && chain.original_id !== chain.id ? ` (input ID ${chain.original_id})` : ''}` }),
            el('div', { class: 'chain-facts' }, facts),
            el('span', { class: 'chain-seq', title: sequence, text: preview })));
        checkbox.addEventListener('change', () => {
          input.classList.toggle('checked', checkbox.checked);
          updateCreateButton();
        });
        list.append(input);
      }
    }

    function renderWarnings(warnings) {
      const box = $('#structure-warnings');
      box.replaceChildren();
      if (!warnings || !warnings.length) {
        box.hidden = true;
        return;
      }
      box.hidden = false;
      box.append(el('strong', { text: 'Read this before running:' }), el('ul', {}, warnings.map((warning) => el('li', { text: warning }))));
    }

    function applyDefaults(result) {
      const defaults = result.defaults || {};
      const autoName = (result.filename || 'complex').replace(/^.*[\\/]/, '').replace(/\.[^.]+$/, '') || 'complex';
      state.autoName = autoName;
      if (!state.nameTouched) runName.value = autoName;
      $('#orientation').value = defaults.orientation || 'auto';
      $('#production-ns').value = defaults.production_ns ?? 100;
      $('#equilibration-ns').value = defaults.equilibration_ns ?? 1;
      $('#temperature-k').value = defaults.temperature_K ?? 310;
      $('#salt-molar').value = defaults.salt_molar ?? 0.15;
      $('#box-xy-nm').value = defaults.box_xy_nm ?? 9;
      $('#box-z-nm').value = defaults.box_z_nm ?? 12;
      const gpuSelect = $('#gpu-select');
      const wantedGpu = defaults.gpu_id === null || defaults.gpu_id === undefined ? '' : String(defaults.gpu_id);
      gpuSelect.value = [...gpuSelect.options].some((option) => option.value === wantedGpu) ? wantedGpu : '';
    }

    function applyInspection(result) {
      state.inspection = result;
      state.nameTouched = false;
      $('#inspection').hidden = false;
      $('#step-settings').hidden = false;
      $('#create-actions').hidden = false;
      $('#structure-name').textContent = result.filename || 'complex.pdb';
      const modelNote = result.models_in_file > 1 ? `first of ${result.models_in_file} models used` : 'single model';
      $('#structure-facts').textContent = `${result.total_residues} residues · ${result.n_chains} chains · ${modelNote}`;
      $('#structure-chains-pill').textContent = `${result.n_chains} chains`;
      renderWarnings(result.warnings);
      renderChainOptions(result);
      applyDefaults(result);
      setInspectError('');
      updateCreateButton();
    }

    async function runInspection(loader, label) {
      if (state.inspecting) return;
      state.inspecting = true;
      updateCreateButton();
      setInspectError('');
      setInspectStatus(label);
      try {
        const result = await loader();
        applyInspection(result);
        hideNotice();
      } catch (error) {
        setInspectError(error.message);
      } finally {
        state.inspecting = false;
        setInspectStatus('');
        updateCreateButton();
      }
    }

    async function loadReadiness() {
      try {
        const report = await api('/api/readiness');
        state.readiness = report;
        setConnection('Connected', true);
        renderReadiness($('#readiness-list'), report);
        populateGpuSelect(report);
        $('#readiness-message').textContent = report.ready
          ? (report.gpus?.length ? 'All required tools are ready.' : 'All required tools are ready. No GPU was detected, so runs will use the CPU.')
          : (report.issue || 'At least one required tool is missing.');
        updateCreateButton();
      } catch (error) {
        state.readiness = null;
        setConnection('Disconnected', false);
        $('#readiness-list').replaceChildren(el('p', { class: 'banner error', text: error.message }));
        $('#readiness-message').textContent = 'The tools could not be checked.';
        updateCreateButton();
      }
    }

    fileInput.addEventListener('change', (event) => {
      const file = event.target.files && event.target.files[0];
      if (!file) return;
      const form = new FormData();
      form.append('structure', file);
      event.target.value = '';
      runInspection(() => api('/api/structures/inspect', { method: 'POST', body: form }), `Reading ${file.name}…`);
    });

    exampleButton.addEventListener('click', () => {
      runInspection(() => api('/api/structures/example', { method: 'POST' }), 'Reading the bundled example…');
    });

    runName.addEventListener('input', () => {
      state.nameTouched = runName.value.trim() !== state.autoName;
    });

    createButton.addEventListener('click', async () => {
      if (state.busy || !state.inspection) return;
      hideNotice();
      const membrane = selectedMembrane();
      if (!membrane.length) {
        updateCreateButton();
        return;
      }
      const name = runName.value.trim();
      if (!name) {
        showNotice('Give the run a short name.');
        runName.focus();
        return;
      }
      const numericFields = [
        ['production-ns', 'Production length'], ['equilibration-ns', 'Equilibration'],
        ['temperature-k', 'Temperature'], ['salt-molar', 'Salt concentration'],
        ['box-xy-nm', 'Box width/depth'], ['box-z-nm', 'Box height'],
      ];
      for (const [id, label] of numericFields) {
        const input = $(`#${id}`);
        if (!input.value || !input.checkValidity()) {
          showNotice(`${label} is outside its allowed range.`);
          input.focus();
          return;
        }
      }
      const gpuValue = $('#gpu-select').value;
      const settings = {
        lipid: 'POPC',
        orientation: $('#orientation').value,
        production_ns: Number($('#production-ns').value),
        equilibration_ns: Number($('#equilibration-ns').value),
        temperature_K: Number($('#temperature-k').value),
        salt_molar: Number($('#salt-molar').value),
        box_xy_nm: Number($('#box-xy-nm').value),
        box_z_nm: Number($('#box-z-nm').value),
        gpu_id: gpuValue === '' ? null : Number(gpuValue),
      };
      const payload = {
        draft_id: state.inspection.draft_id,
        name,
        membrane_chains: membrane,
        settings,
      };
      state.busy = true;
      updateCreateButton();
      createButton.disabled = true;
      setCreateStatus('Creating the run and sending it to the queue…');
      try {
        const data = await api('/api/runs', { method: 'POST', json: payload });
        setCreateStatus('Run created. Opening it…');
        window.location.href = `/runs/${data.run.id}`;
      } catch (error) {
        state.busy = false;
        setCreateStatus('');
        updateCreateButton();
        showNotice(error.message);
      }
    });

    loadReadiness();
    updateCreateButton();
  }

  // ----------------------------------------------------------------------------------------------------------
  // Charts
  // ----------------------------------------------------------------------------------------------------------

  function formatTick(value) {
    const absolute = Math.abs(value);
    if (absolute >= 1000) return value.toExponential(1);
    if (absolute >= 100) return Math.round(value).toString();
    if (absolute >= 10) return value.toFixed(1);
    if (absolute >= 1) return value.toFixed(1);
    if (absolute === 0) return '0';
    return value.toFixed(2);
  }

  function lineChart({ title, xLabel, yLabel, series, xMin = null, xMax = null, yMin = null, yMax = null, width = 560, height = 218 }) {
    const all = [];
    for (const s of series) {
      for (const point of s.points || []) {
        if (point && Number.isFinite(point.x) && Number.isFinite(point.y)) all.push(point);
      }
    }
    if (!all.length) return el('p', { class: 'chart-empty muted small', text: 'No data to plot.' });

    let xLow = xMin === null ? Math.min(...all.map((point) => point.x)) : xMin;
    let xHigh = xMax === null ? Math.max(...all.map((point) => point.x)) : xMax;
    if (xLow === xHigh) { xHigh = xLow + 1; }
    let yLow = yMin === null ? Math.min(...all.map((point) => point.y)) : yMin;
    let yHigh = yMax === null ? Math.max(...all.map((point) => point.y)) : yMax;
    if (yLow === yHigh) {
      if (yMin === null && yMax === null) { yLow -= 1; yHigh += 1; }
      else { yHigh = yLow + 1; }
    }
    if (yMin === null && yMax === null) {
      const pad = (yHigh - yLow) * 0.08;
      yLow -= pad;
      yHigh += pad;
    }

    const padding = { left: 58, right: 14, top: 34, bottom: 36 };
    const plotWidth = width - padding.left - padding.right;
    const plotHeight = height - padding.top - padding.bottom;
    const x = (value) => padding.left + ((value - xLow) / (xHigh - xLow)) * plotWidth;
    const y = (value) => padding.top + (1 - (value - yLow) / (yHigh - yLow)) * plotHeight;

    const chart = svgEl('svg', {
      viewBox: `0 0 ${width} ${height}`, class: 'chart', role: 'img', 'aria-label': title || 'Line chart',
    });
    chart.append(svgEl('title', { text: title || 'Line chart' }));
    if (title) chart.append(svgEl('text', { class: 'chart-title', x: padding.left, y: 15, text: title }));

    for (let index = 0; index <= 4; index += 1) {
      const value = yLow + ((yHigh - yLow) * index) / 4;
      const position = y(value);
      chart.append(svgEl('line', { class: 'grid', x1: padding.left, x2: width - padding.right, y1: position, y2: position }));
      chart.append(svgEl('text', { x: padding.left - 7, y: position + 3, 'text-anchor': 'end', text: formatTick(value) }));
    }
    for (let index = 0; index <= 4; index += 1) {
      const value = xLow + ((xHigh - xLow) * index) / 4;
      const position = x(value);
      chart.append(svgEl('line', { class: 'baseline', x1: position, x2: position, y1: padding.top + plotHeight, y2: padding.top + plotHeight + 4 }));
      chart.append(svgEl('text', { x: position, y: height - 15, 'text-anchor': 'middle', text: formatTick(value) }));
    }
    chart.append(svgEl('line', { class: 'baseline', x1: padding.left, x2: width - padding.right, y1: padding.top + plotHeight, y2: padding.top + plotHeight }));
    chart.append(svgEl('text', { class: 'axis-label', x: width / 2, y: height - 2, 'text-anchor': 'middle', text: xLabel || '' }));
    chart.append(svgEl('text', {
      class: 'axis-label', x: 12, y: padding.top + plotHeight / 2,
      transform: `rotate(-90 12 ${padding.top + plotHeight / 2})`, 'text-anchor': 'middle', text: yLabel || '',
    }));

    for (const item of series) {
      const points = (item.points || []).filter((point) => point && Number.isFinite(point.x) && Number.isFinite(point.y));
      if (!points.length) continue;
      if (points.length === 1) {
        chart.append(svgEl('circle', { cx: x(points[0].x), cy: y(points[0].y), r: 2.6, class: item.className || 'series-total' }));
        continue;
      }
      const path = points.map((point, index) => `${index === 0 ? 'M' : 'L'}${x(point.x).toFixed(2)},${y(point.y).toFixed(2)}`).join(' ');
      chart.append(svgEl('path', { class: item.className || 'series-total', d: path }));
    }
    return chart;
  }

  function contactMap(pair) {
    const pairs = (pair.observed_contact_pairs || []).filter((entry) => entry && (entry.frequency > 0 || entry.native));
    if (!pairs.length) {
      return { node: el('p', { class: 'chart-empty muted small', text: 'No inter-chain residue contacts were observed for this pair.' }), truncated: false };
    }

    function axis(side, limit = 70) {
      const totals = new Map();
      const meta = new Map();
      for (const entry of pairs) {
        const id = entry[side];
        totals.set(id, (totals.get(id) || 0) + (entry.frequency || 0));
        if (!meta.has(id)) {
          meta.set(id, { id, label: entry[`${side}_label`], resname: entry[`${side}_resname`] });
        }
      }
      let ids;
      let truncated = false;
      if (totals.size > limit) {
        truncated = true;
        ids = [...totals.entries()].sort((left, right) => right[1] - left[1]).slice(0, limit).map(([id]) => id).sort((left, right) => left - right);
      } else {
        ids = [...meta.keys()].sort((left, right) => left - right);
      }
      return { residues: ids.map((id) => meta.get(id)), truncated };
    }

    const aAxis = axis('a');
    const bAxis = axis('b');
    const truncated = aAxis.truncated || bAxis.truncated;
    const cell = 14;
    const left = 78;
    const top = 76;
    const width = left + bAxis.residues.length * cell + 14;
    const height = top + aAxis.residues.length * cell + 14;
    const map = svgEl('svg', {
      viewBox: `0 0 ${width} ${height}`, class: 'contact-map', role: 'img',
      'aria-label': `Residue contact map for chains ${pair.chain_a} and ${pair.chain_b}`,
    });
    map.append(svgEl('title', { text: `Contact map, chains ${pair.chain_a} and ${pair.chain_b}` }));
    map.append(svgEl('text', { class: 'map-note', x: 4, y: 12, text: `Chain ${pair.chain_b} residue →` }));

    // Empty cells make the grid readable even where no contact was seen.
    for (let row = 0; row < aAxis.residues.length; row += 1) {
      for (let column = 0; column < bAxis.residues.length; column += 1) {
        map.append(svgEl('rect', {
          x: left + column * cell, y: top + row * cell, width: cell - 1, height: cell - 1,
          class: 'empty-cell',
        }));
      }
    }

    const byPair = new Map();
    for (const entry of pairs) byPair.set(`${entry.a}|${entry.b}`, entry);
    for (const residue of bAxis.residues) {
      const column = bAxis.residues.indexOf(residue);
      const px = left + column * cell + cell * 0.72;
      const py = top - 5;
      map.append(svgEl('text', {
        x: px, y: py, 'text-anchor': 'start', transform: `rotate(-55 ${px} ${py})`, text: residue.label,
      }));
    }
    for (const residue of aAxis.residues) {
      const row = aAxis.residues.indexOf(residue);
      map.append(svgEl('text', {
        x: left - 5, y: top + row * cell + cell * 0.72, 'text-anchor': 'end', text: residue.label,
      }));
    }
    for (const first of aAxis.residues) {
      for (const second of bAxis.residues) {
        const entry = byPair.get(`${first.id}|${second.id}`);
        if (!entry) continue;
        const row = aAxis.residues.indexOf(first);
        const column = bAxis.residues.indexOf(second);
        const frequency = Math.max(0, Math.min(1, entry.frequency || 0));
        const cellNode = svgEl('rect', {
          x: left + column * cell, y: top + row * cell, width: cell - 1, height: cell - 1,
          class: entry.native ? 'heat-cell native' : 'heat-cell',
          style: `--freq: ${frequency}`,
        });
        const predicted = entry.native ? 'predicted contact' : 'not predicted';
        cellNode.append(svgEl('title', {
          text: `${entry.a_label} ${entry.a_resname} — ${entry.b_label} ${entry.b_resname}: ${pct(entry.frequency)} of frames · ${predicted}`,
        }));
        map.append(cellNode);
      }
    }
    return { node: map, truncated };
  }

  // ----------------------------------------------------------------------------------------------------------
  // Run view
  // ----------------------------------------------------------------------------------------------------------

  function initRun(runId) {
    const state = {
      run: null, results: null, timer: null, loading: false, logReady: false,
      lastStatus: null, renderedResultsFor: null,
    };
    const errorBox = $('#run-error');
    const progressNode = $('#run-progress');
    const progressCopy = $('#run-progress-copy');
    const resultsRoot = $('#run-results');

    function showRunError(message, warn = false) {
      errorBox.hidden = !message;
      errorBox.className = `banner ${warn ? 'warn' : 'error'}`;
      errorBox.textContent = message || '';
    }

    function renderHeader(run) {
      $('#run-title').textContent = run.name;
      const chains = (run.input?.chains || []).map((chain) => chain.id).join(', ') || '—';
      const membrane = (run.input?.membrane_chains || []).join(', ') || '—';
      $('#run-lede').textContent = `Chains ${chains} · membrane-embedded ${membrane} · ${run.settings?.production_ns ?? '—'} ns production · created ${formatDate(run.created_at)}`;
      const pill = $('#run-status');
      pill.className = `pill ${run.status}`;
      pill.textContent = titleStatus(run.status);
      const cancel = $('#cancel-run');
      const retry = $('#retry-run');
      cancel.hidden = !(run.status === 'queued' || run.status === 'running');
      retry.hidden = !(run.status === 'failed' || run.status === 'cancelled');
    }

    function renderProgress(run) {
      $('#stage-rail').replaceChildren(...stageRail(run, true).childNodes);
      const stages = run.stages || [];
      const done = stages.filter((stage) => stage.status === 'completed').length;
      const running = stages.find((stage) => stage.status === 'running');
      if (run.status === 'completed') {
        progressNode.textContent = `${done} of ${stages.length} stages complete`;
        progressCopy.textContent = 'All stages finished. The results are below.';
      } else if (run.status === 'running') {
        progressNode.textContent = running ? `Stage ${done + 1} of ${stages.length}: ${running.label}` : `${done} of ${stages.length} stages complete`;
        progressCopy.textContent = `Elapsed ${formatDuration(run.started_at)}. The page refreshes every 2 seconds.`;
      } else if (run.status === 'queued') {
        progressNode.textContent = 'Queued';
        progressCopy.textContent = 'Waiting for the single worker; queued runs start one at a time.';
      } else if (run.status === 'failed') {
        const failed = stages.find((stage) => stage.status === 'failed');
        progressNode.textContent = `Stopped at ${failed ? failed.label : 'a stage'}`;
        progressCopy.textContent = 'Read the error above, then open the stage logs below. A retry resumes from the first unfinished stage.';
      } else if (run.status === 'cancelled') {
        progressNode.textContent = 'Cancelled';
        progressCopy.textContent = 'Completed stages were kept. Retry resumes from the first unfinished stage.';
      } else {
        progressNode.textContent = '';
        progressCopy.textContent = '';
      }
    }

    function renderErrorState(run) {
      if (run.status === 'failed') {
        showRunError(run.error ? `The run failed:\n${run.error}` : 'The run failed without an error message.');
      } else if (run.status === 'cancelled') {
        showRunError('This run was cancelled before it finished. Retry resumes from the first unfinished stage.', true);
      } else {
        showRunError('');
      }
    }

    function summaryCard(label, value, detail, extraClass = '') {
      return el('div', { class: `summary-card ${extraClass}` },
        el('span', { class: 'label', text: label }),
        el('span', { class: 'value', text: value }),
        el('span', { class: 'detail', text: detail }));
    }

    function stabilityBadge(pair) {
      const lookup = { retained: ['retained', 'retained'], mixed: ['mixed', 'mixed'], lost: ['lost', 'lost'] };
      const entry = lookup[pair.stability] || ['nopred', 'no predicted interface'];
      return el('span', { class: `stability ${entry[0]}`, text: entry[1] });
    }

    function pairLabel(pair) {
      return `${pair.chain_a}–${pair.chain_b}`;
    }

    function lineChartBlock(title, chart, note) {
      return el('div', { class: 'pair-block' },
        el('h3', { text: title }),
        el('div', { class: 'chart-wrap' }, chart),
        ...(note ? [el('p', { class: 'chart-note', text: note })] : []));
    }

    function updatePairView(pair) {
      if (!pair) return;
      const retentionBox = $('#retention-chart');
      const energyBox = $('#energy-chart');
      const mapBox = $('#contact-map-wrap');
      if (retentionBox) {
        retentionBox.replaceChildren();
        if (!pair.retention_timeseries) {
          retentionBox.append(el('p', { class: 'chart-empty muted small', text: 'No predicted residue contacts for this pair, so there is no predicted interface to retain.' }));
        } else {
          const times = (state.results.trajectory_time_ps || []).map((value) => value / 1000);
          const points = times.map((value, index) => ({ x: value, y: pair.retention_timeseries[index] })).filter((point) => point.y !== null && point.y !== undefined);
          retentionBox.append(lineChart({
            title: `Predicted contacts retained · chains ${pairLabel(pair)}`,
            xLabel: 'time (ns)', yLabel: 'fraction retained', series: [{ className: 'series-total', points }],
            yMin: 0, yMax: 1,
          }));
        }
      }
      if (energyBox) {
        energyBox.replaceChildren();
        if (!pair.energy) {
          energyBox.append(el('p', { class: 'chart-empty muted small', text: 'No energy rerun data for this pair.' }));
        } else {
          const times = pair.energy.time_ps || [];
          const makeSeries = (values, className) => ({
            className,
            points: times.map((value, index) => ({ x: value / 1000, y: values[index] })).filter((point) => Number.isFinite(point.y)),
          });
          energyBox.append(lineChart({
            title: `Interaction energy · chains ${pairLabel(pair)}`,
            xLabel: 'time (ns)', yLabel: 'kJ/mol',
            series: [
              makeSeries(pair.energy.total_timeseries, 'series-total'),
              makeSeries(pair.energy.lj_timeseries, 'series-lj'),
              makeSeries(pair.energy.coul_timeseries, 'series-coul'),
            ],
          }));
        }
      }
      if (mapBox) {
        mapBox.replaceChildren();
        const result = contactMap(pair);
        mapBox.append(result.node);
        if (result.truncated) {
          mapBox.append(el('p', { class: 'chart-note', text: 'Only the 70 most frequently contacting residues on each side are shown.' }));
        }
      }
      const note = $('#pair-energy-note');
      if (note) {
        note.textContent = pair.energy
          ? `Mean ${fmt(pair.energy.mean_total_kj_mol, 2)} ± ${fmt(pair.energy.sem_total_kj_mol, 2)} kJ/mol (LJ ${fmt(pair.energy.mean_lj_kj_mol, 1)}, Coulomb ${fmt(pair.energy.mean_coul_kj_mol, 1)}); negative means attractive.`
          : '';
      }
    }

    function renderInterfacePanel(run, results) {
      const pairs = results.pairs || [];
      const table = el('table', { class: 'data-table' });
      table.append(el('thead', {}, el('tr', {},
        ['Chain pair', 'Predicted contacts', 'Mean retention', 'Final retention', 'Stability', 'Interaction energy (kJ/mol)', 'LJ / Coulomb mean'].map((label) =>
          el('th', { scope: 'col', text: label })))));
      const body = el('tbody');
      for (const pair of pairs) {
        const energy = pair.energy;
        body.append(el('tr', {},
          el('td', {}, el('strong', { text: pairLabel(pair) })),
          el('td', { class: 'num', text: String(pair.native_contacts ?? '—') }),
          el('td', { class: 'num', text: pair.native_contacts > 0 ? pct(pair.mean_retention) : '—' }),
          el('td', { class: 'num', text: pair.native_contacts > 0 ? pct(pair.final_retention) : '—' }),
          el('td', {}, stabilityBadge(pair)),
          el('td', { class: 'num', text: energy ? `${fmt(energy.mean_total_kj_mol, 2)} ± ${fmt(energy.sem_total_kj_mol, 2)}` : '—' }),
          el('td', { class: 'num', text: energy ? `${fmt(energy.mean_lj_kj_mol, 1)} / ${fmt(energy.mean_coul_kj_mol, 1)}` : '—' })));
      }
      table.append(body);

      const sortedPairs = [...pairs].sort((left, right) => {
        const leftNative = left.native_contacts > 0 ? 0 : 1;
        const rightNative = right.native_contacts > 0 ? 0 : 1;
        return leftNative - rightNative || pairLabel(left).localeCompare(pairLabel(right));
      });
      const select = el('select', { id: 'pair-select', 'aria-label': 'Chain pair to inspect' });
      for (const pair of sortedPairs) {
        select.append(el('option', { value: `${pair.chain_a}|${pair.chain_b}`, text: `${pairLabel(pair)}${pair.native_contacts > 0 ? '' : ' (no predicted interface)'}` }));
      }
      const inspector = el('div', {},
        el('div', { class: 'hotspot-tools', style: 'margin-top: 22px;' },
          el('div', {},
            el('h3', { text: 'Look at one chain pair' }),
            el('p', { class: 'chart-note', text: 'Retention compares each production frame with the starting coarse-grained structure. The contact map shows residue-level contacts observed in the trajectory.' })),
          select),
        el('div', { class: 'pair-inspector' },
          el('div', { class: 'pair-block' },
            el('h3', { text: 'Predicted contacts retained' }),
            el('div', { id: 'retention-chart' }),
            el('p', { class: 'chart-note', text: '1.0 means every predicted residue-residue contact is present in that frame.' })),
          el('div', { class: 'pair-block' },
            el('h3', { text: 'Interaction energy' }),
            el('div', { id: 'energy-chart' }),
            el('div', { class: 'legend-row' },
              el('span', {}, el('span', { class: 'legend-swatch', 'aria-hidden': 'true' }), 'LJ + Coulomb'),
              el('span', {}, el('span', { class: 'legend-swatch lj', 'aria-hidden': 'true' }), 'LJ only'),
              el('span', {}, el('span', { class: 'legend-swatch coul', 'aria-hidden': 'true' }), 'Coulomb only')),
            el('p', { class: 'chart-note', id: 'pair-energy-note' }))),
        el('h3', { class: 'contact-map-title', text: 'Residue contact map' }),
        el('div', { class: 'contact-map-wrap', id: 'contact-map-wrap' }),
        el('p', { class: 'chart-note', text: 'Colour is the fraction of production frames in contact. An outline marks a contact present in the starting model (predicted contact).' }));

      const panel = el('section', { class: 'panel' },
        el('span', { class: 'eyebrow', text: 'PAIR BY PAIR' }),
        el('h2', { text: 'Interface stability and interaction energy' }),
        el('p', { class: 'muted small' }, 'A pair with zero predicted contacts was not an interface in the starting model; its energy is shown for completeness and is not a validation result.'),
        el('div', { class: 'data-table-wrap' }, table),
        inspector);
      select.addEventListener('change', () => {
        const [a, b] = select.value.split('|');
        updatePairView((results.pairs || []).find((pair) => pair.chain_a === a && pair.chain_b === b));
      });
      requestAnimationFrame(() => {
        const selected = sortedPairs[0];
        if (!selected) return;
        select.value = `${selected.chain_a}|${selected.chain_b}`;
        updatePairView(selected);
      });
      return panel;
    }

    function renderHotspotsPanel(run, results) {
      const rows = results.residues || [];
      const panel = el('section', { class: 'panel' },
        el('span', { class: 'eyebrow', text: 'WHERE THE INTERFACE LIVES' }),
        el('h2', { text: 'Key residues' }),
        el('p', { class: 'muted small hotspot-note' }, 'Ranked by candidate hotspot score: contact frequency × mean number of partner residues. Residues that belonged to the predicted interface stay in the list even if all their contacts were lost. Open a row to see its partner residues.'));
      if (!rows.length) {
        panel.append(el('p', { class: 'muted small', text: 'No inter-chain residue contacts were observed during production.' }));
        return panel;
      }
      const search = el('input', { type: 'search', id: 'hotspot-search', placeholder: 'Filter by residue, chain or residue name', 'aria-label': 'Filter key residues' });
      const toolbar = el('div', { class: 'hotspot-tools' }, search, el('span', { class: 'small muted', text: `${rows.length} residue rows across all chain pairs` }));
      const table = el('table', { class: 'data-table' });
      table.append(el('thead', {}, el('tr', {},
        ['Residue', 'Partner chain', 'Contact frequency', 'Native contact frequency', 'Mean partner residues', 'Candidate score', 'Partner residues'].map((label) =>
          el('th', { scope: 'col', text: label })))));
      const body = el('tbody');
      for (const row of rows) {
        const partners = row.partners || [];
        const details = el('details', { class: 'partner-details' },
          el('summary', { text: `${partners.length} partner${partners.length === 1 ? '' : 's'}` }),
          partners.length ? el('ul', {}, partners.map((partner) =>
            el('li', { text: `${partner.label} ${partner.resname} · ${pct(partner.frequency)}${partner.native ? ' · predicted' : ''}` }))) : el('span', { class: 'muted small', text: 'none in contact' }));
        const residueCell = el('td', {},
          el('strong', { text: row.label }), ' ',
          el('span', { class: 'muted', text: row.resname }), ' ',
          row.native_contact_frequency !== null && row.native_contact_frequency !== undefined ? el('span', { class: 'tag', text: 'predicted' }) : null);
        const rowNode = el('tr', { dataset: { search: `${row.label} ${row.resname} ${row.chain} ${row.partner_chain}`.toLowerCase() } },
          residueCell,
          el('td', { text: row.partner_chain }),
          el('td', { class: 'num', text: pct(row.contact_frequency) }),
          el('td', { class: 'num', text: row.native_contact_frequency === null || row.native_contact_frequency === undefined ? '—' : pct(row.native_contact_frequency) }),
          el('td', { class: 'num', text: fmt(row.mean_partner_residues, 1) }),
          el('td', { class: 'num', text: fmt(row.hotspot_score, 2) }),
          el('td', {}, details));
        body.append(rowNode);
      }
      table.append(body);
      search.addEventListener('input', () => {
        const needle = search.value.trim().toLowerCase();
        for (const rowNode of $$('tbody tr', table)) {
          rowNode.hidden = Boolean(needle) && !rowNode.dataset.search.includes(needle);
        }
      });
      panel.append(toolbar, el('div', { class: 'data-table-wrap' }, table));
      return panel;
    }

    function protocolValue(value, suffix = '') {
      if (value === null || value === undefined || value === '') return '—';
      return `${value}${suffix}`;
    }

    function renderProtocolPanel(run, results) {
      const settings = run.settings || {};
      const protocol = results.protocol || {};
      const entries = [
        ['Force field', results.forcefield || 'Martini 3'],
        ['Membrane', `${settings.lipid || 'POPC'} bilayer`],
        ['Simulation box', `${protocolValue(settings.box_xy_nm)} × ${protocolValue(settings.box_xy_nm)} × ${protocolValue(settings.box_z_nm)} nm`],
        ['Temperature', protocolValue(settings.temperature_K, ' K')],
        ['Salt', protocolValue(settings.salt_molar, ' M')],
        ['Equilibration', protocolValue(settings.equilibration_ns, ' ns')],
        ['Production', protocolValue(settings.production_ns, ' ns')],
        ['Integration step', protocolValue(protocol.dt_fs, ' fs')],
        ['Trajectory frames', protocolValue(results.frames)],
        ['Contact cutoff', protocolValue(results.cutoff_nm, ' nm')],
        ['Orientation', settings.orientation === 'keep' ? 'Input orientation kept' : 'Auto-oriented'],
        ['Pressure coupling', protocolValue(protocol.pressure_coupling)],
        ['Electrostatics', protocolValue(protocol.electrostatics)],
        ['Replicates', protocolValue(protocol.replicas)],
        ['Random seed', protocolValue(run.seed)],
        ['Compute', run.resolved_gpu_id !== null && run.resolved_gpu_id !== undefined ? (run.resolved_gpu_id >= 0 ? `GPU ${run.resolved_gpu_id}` : 'CPU') : '—'],
      ];
      const grid = el('dl', { class: 'protocol-grid' });
      for (const [label, value] of entries) {
        grid.append(el('div', {}, el('dt', { text: label }), el('dd', { text: value })));
      }
      const downloadRow = el('div', { class: 'download-row' },
        el('a', { class: 'button ghost small-button', href: `/api/runs/${run.id}/download/summary`, text: 'Summary JSON' }),
        el('a', { class: 'button ghost small-button', href: `/api/runs/${run.id}/download/interfaces`, text: 'Interfaces CSV' }),
        el('a', { class: 'button ghost small-button', href: `/api/runs/${run.id}/download/hotspots`, text: 'Hotspots CSV' }));

      const commandsDetails = el('details', { class: 'provenance' }, el('summary', { text: 'Commands and tool versions' }));
      const versions = run.tool_versions || {};
      const commandList = el('div', { class: 'command-list' });
      commandList.append(el('h4', { text: 'Tool versions' }));
      for (const [name, version] of Object.entries(versions)) {
        commandList.append(el('div', { text: `${name}: ${version || 'not recorded'}` }));
      }
      for (const stage of run.stages || []) {
        if (!stage.commands || !stage.commands.length) continue;
        commandList.append(el('h4', { text: stage.label }));
        for (const command of stage.commands) {
          commandList.append(el('pre', { text: `$ ${command.command.join(' ')}\n[exit ${command.exit_code ?? '?'}]` }));
        }
      }
      commandsDetails.append(commandList);

      return el('section', { class: 'panel' },
        el('span', { class: 'eyebrow', text: 'PROTOCOL AND DATA' }),
        el('h2', { text: 'What was run' }),
        grid,
        downloadRow,
        commandsDetails);
    }

    function renderResults(run) {
      const results = state.results;
      resultsRoot.replaceChildren();
      if (!results) {
        resultsRoot.hidden = false;
        resultsRoot.append(el('section', { class: 'panel' },
          el('h2', { text: 'Results are not available' }),
          el('p', { class: 'muted' }, 'The run completed, but its analysis summary could not be read. Open the stage logs and check the analysis stage.')));
        resultsRoot.append(renderNoResultsPanel());
        return;
      }
      resultsRoot.hidden = false;
      const verdict = results.verdict || {};
      const pairs = results.pairs || [];
      const predictedPairs = pairs.filter((pair) => pair.native_contacts > 0 && pair.energy);
      const energyPool = predictedPairs.length ? predictedPairs : pairs.filter((pair) => pair.energy);
      const best = energyPool.length
        ? energyPool.reduce((lowest, pair) => (pair.energy.mean_total_kj_mol < lowest.energy.mean_total_kj_mol ? pair : lowest), energyPool[0])
        : null;
      const bestCard = best
        ? summaryCard('Most attractive chain pair', `${fmt(best.energy.mean_total_kj_mol, 1)} kJ/mol`,
          `${pairLabel(best)}${best.native_contacts > 0 ? ' · predicted interface' : ' · no predicted interface'}`, 'accent')
        : summaryCard('Most attractive chain pair', '—', 'No pair energy was computed');

      resultsRoot.append(el('div', { class: 'note-strip' },
        'These are simulation stability signals from one coarse-grained trajectory, not binding measurements. ',
        el('a', { href: '/methods', text: 'Read what the numbers mean' }), '.'));

      resultsRoot.append(el('div', { class: 'summary-grid' },
        summaryCard('Predicted interfaces', String(verdict.predicted_interfaces ?? 0),
          `${verdict.retained ?? 0} retained · ${verdict.mixed ?? 0} mixed · ${verdict.lost ?? 0} lost`, 'accent'),
        summaryCard('Mean contact retention', pct(verdict.mean_native_contact_retention),
          'Mean over predicted chain pairs'),
        summaryCard('Candidate hotspot residues', String(verdict.hotspot_residues ?? 0),
          'Residues in at least one predicted interface'),
        bestCard));

      resultsRoot.append(renderInterfacePanel(run, results));
      resultsRoot.append(renderHotspotsPanel(run, results));
      resultsRoot.append(renderProtocolPanel(run, results));
    }

    function renderNoResultsPanel() {
      return el('section', { class: 'panel' },
        el('h2', { text: 'What to check' }),
        el('p', { class: 'muted' }, 'The stage logs below record every command and its exit status.'));
    }

    function setupLogs(run) {
      const select = $('#log-stage');
      if (!state.logReady) {
        const options = (run.stages || []).map((stage) => el('option', { value: stage.name, text: stage.label || stage.name }));
        select.replaceChildren(...options);
        state.logReady = true;
        const failed = (run.stages || []).find((stage) => stage.status === 'failed' || stage.status === 'cancelled');
        if (failed) select.value = failed.name;
        else if (run.status === 'completed') select.value = 'analyse';
        else {
          const active = (run.stages || []).find((stage) => stage.status === 'running')
            || (run.stages || []).find((stage) => stage.status === 'pending')
            || (run.stages || [])[0];
          if (active) select.value = active.name;
        }
        loadLog();
      } else if (run.status === 'failed' && state.lastStatus !== 'failed') {
        const failed = (run.stages || []).find((stage) => stage.status === 'failed');
        if (failed) select.value = failed.name;
        loadLog();
      }
    }

    async function loadLog() {
      const select = $('#log-stage');
      const content = $('#log-content');
      if (!select.value) return;
      const stage = (state.run?.stages || []).find((item) => item.name === select.value);
      if (!stage || stage.status === 'pending') {
        content.textContent = 'This stage has not started yet.';
        return;
      }
      content.textContent = 'Loading…';
      try {
        const text = await api(`/api/runs/${runId}/log/${select.value}`);
        content.textContent = text || '(empty log)';
      } catch (error) {
        content.textContent = error.message;
      }
    }

    async function load() {
      if (state.loading) return;
      state.loading = true;
      clearTimeout(state.timer);
      try {
        const data = await api(`/api/runs/${runId}`);
        const run = data.run;
        state.run = run;
        state.results = run.results || null;
        hideNotice();
        setConnection('Connected', true);
        renderHeader(run);
        renderProgress(run);
        renderErrorState(run);
        setupLogs(run);
        if (run.status === 'completed') {
          const signature = run.finished_at || 'completed';
          if (state.renderedResultsFor !== signature) {
            renderResults(run);
            state.renderedResultsFor = signature;
          }
        } else {
          state.renderedResultsFor = null;
          resultsRoot.hidden = true;
          resultsRoot.replaceChildren();
        }
        state.lastStatus = run.status;
        if (run.status === 'queued' || run.status === 'running') {
          state.timer = setTimeout(load, 2000);
        }
      } catch (error) {
        setConnection('Disconnected', false);
        showNotice(error.message);
        showRunError(error.message);
        state.timer = setTimeout(load, 5000);
      } finally {
        state.loading = false;
      }
    }

    $('#cancel-run').addEventListener('click', async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      try {
        await api(`/api/runs/${runId}/cancel`, { method: 'POST' });
        await load();
      } catch (error) {
        showNotice(error.message);
      } finally {
        button.disabled = false;
      }
    });

    $('#retry-run').addEventListener('click', async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      try {
        await api(`/api/runs/${runId}/retry`, { method: 'POST' });
        state.renderedResultsFor = null;
        state.lastStatus = null;
        await load();
        showNotice('The run is queued again.');
      } catch (error) {
        showNotice(error.message);
      } finally {
        button.disabled = false;
      }
    });

    $('#log-stage').addEventListener('change', loadLog);
    $('#refresh-log').addEventListener('click', loadLog);
    load();
  }

  // ----------------------------------------------------------------------------------------------------------
  // Methods page
  // ----------------------------------------------------------------------------------------------------------

  function initMethods() {
    (async () => {
      try {
        const report = await api('/api/readiness');
        renderReadiness($('#methods-readiness-list'), report);
        setConnection('Connected', true);
      } catch (error) {
        $('#methods-readiness-list').replaceChildren(el('p', { class: 'banner error', text: error.message }));
        setConnection('Disconnected', false);
      }
    })();
  }

  // ----------------------------------------------------------------------------------------------------------
  // Boot
  // ----------------------------------------------------------------------------------------------------------

  document.addEventListener('DOMContentLoaded', () => {
    const page = document.body.dataset.page;
    if (page === 'runs') initRuns();
    else if (page === 'new') initNew();
    else if (page === 'methods') initMethods();
    else if (page === 'run') {
      const runId = document.body.dataset.runId;
      if (runId) initRun(runId);
    }
  });
})();
