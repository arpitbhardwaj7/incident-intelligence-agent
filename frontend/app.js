'use strict';

// ── State ──────────────────────────────────────────────────────────────────
let currentSessionId = null;
let currentState     = null;
let pollTimer        = null;
let activeTab        = 'rootCause';
let logStartTime     = null;
let lastLoggedAgent  = null;

const AGENTS = ['triage', 'historian', 'runbook', 'diagnostician', 'recommender'];
const AGENT_LABEL = {
  triage: 'Triage', historian: 'Historian', runbook: 'Runbook',
  diagnostician: 'Diagnostician', recommender: 'Recommender',
};
// ── Boot ───────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  checkHealth();
  loadHistory();
  bindEvents();
  initParticleNetwork();
  setInterval(checkHealth, 30_000);
});

// ── Health ─────────────────────────────────────────────────────────────────
async function checkHealth() {
  const dot  = document.getElementById('healthDot');
  const text = document.getElementById('healthText');
  try {
    const data = await apiFetch('/api/health');
    dot.className = 'health-dot online';
    const total = Object.values(data.indexed_documents || {}).reduce((a, b) => a + b, 0);
    text.textContent = total > 0 ? `${total} docs indexed` : 'online (no data)';
    updateMetricsFromHealth(data);
  } catch {
    dot.className = 'health-dot offline';
    text.textContent = 'backend offline';
  }
}

// ── Metrics ────────────────────────────────────────────────────────────────
function animateCounter(id, targetValue) {
  const el = document.getElementById(id);
  if (!el) return;
  const current = parseInt(el.textContent, 10) || 0;
  if (current === targetValue) return;
  el.classList.remove('flash');
  void el.offsetWidth;
  el.classList.add('flash');
  const started = performance.now();
  const duration = 600;
  function step(now) {
    const t    = Math.min((now - started) / duration, 1);
    const ease = 1 - Math.pow(1 - t, 3);
    el.textContent = Math.round(current + (targetValue - current) * ease);
    if (t < 1) requestAnimationFrame(step);
  }
  requestAnimationFrame(step);
}

function updateMetricsFromHealth(data) {
  const docs = data.indexed_documents || {};
  if (docs.runbooks    != null) animateCounter('mRunbooks',    docs.runbooks);
  if (docs.postmortems != null) animateCounter('mPostmortems', docs.postmortems);
  if (docs.alerts      != null) animateCounter('mAlerts',      docs.alerts);
}

function updateMetricsFromSessions(sessions) {
  animateCounter('mSessions', sessions.length);
  const scored = sessions.filter(s => s.confidence_score != null);
  if (scored.length > 0) {
    const avg = scored.reduce((a, s) => a + s.confidence_score, 0) / scored.length;
    document.getElementById('mConfidence').textContent = Math.round(avg * 100) + '%';
  }
}

// ── Particle Network ───────────────────────────────────────────────────────
let particleNodes  = [];
let pipelineActive = false;
let activeNodeIdx  = -1;
let particleTick   = 0;

function initParticleNetwork() {
  const canvas = document.getElementById('particleCanvas');
  if (!canvas) return;
  const header = canvas.parentElement;
  const ctx    = canvas.getContext('2d');

  function resize() {
    canvas.width  = header.offsetWidth;
    canvas.height = header.offsetHeight;
  }
  resize();
  new ResizeObserver(resize).observe(header);

  particleNodes = Array.from({ length: 22 }, () => ({
    x:  Math.random() * header.offsetWidth,
    y:  Math.random() * header.offsetHeight,
    vx: (Math.random() - 0.5) * 0.24,
    vy: (Math.random() - 0.5) * 0.24,
  }));

  function draw() {
    particleTick++;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    const baseOpacity = pipelineActive ? 0.55 : 0.18;

    particleNodes.forEach(n => {
      n.x += n.vx;
      n.y += n.vy;
      if (n.x < 0 || n.x > canvas.width)  n.vx *= -1;
      if (n.y < 0 || n.y > canvas.height) n.vy *= -1;
    });

    for (let i = 0; i < particleNodes.length; i++) {
      for (let j = i + 1; j < particleNodes.length; j++) {
        const dx   = particleNodes[i].x - particleNodes[j].x;
        const dy   = particleNodes[i].y - particleNodes[j].y;
        const dist = Math.sqrt(dx * dx + dy * dy);
        if (dist < 130) {
          ctx.beginPath();
          ctx.moveTo(particleNodes[i].x, particleNodes[i].y);
          ctx.lineTo(particleNodes[j].x, particleNodes[j].y);
          ctx.strokeStyle = `rgba(88,166,255,${(1 - dist / 130) * baseOpacity})`;
          ctx.lineWidth = 0.8;
          ctx.stroke();
        }
      }
    }

    particleNodes.forEach((n, idx) => {
      const isActive = pipelineActive && idx === activeNodeIdx;
      const pulse    = isActive ? 2 + Math.sin(particleTick * 0.08) * 1.5 : 1.5;
      ctx.beginPath();
      ctx.arc(n.x, n.y, pulse, 0, Math.PI * 2);
      ctx.fillStyle   = isActive ? '#d29922' : '#58a6ff';
      ctx.globalAlpha = isActive ? 1 : (pipelineActive ? 0.8 : 0.45);
      ctx.fill();
      ctx.globalAlpha = 1;
    });

    requestAnimationFrame(draw);
  }
  draw();
}

function setParticleActive(active) {
  pipelineActive = active;
  if (!active) activeNodeIdx = -1;
}

function setActiveNode(idx) {
  activeNodeIdx = idx;
}

// ── Event bindings ─────────────────────────────────────────────────────────
function bindEvents() {
  document.getElementById('analyzeBtn').addEventListener('click', submitAlert);

  document.getElementById('alertInput').addEventListener('keydown', e => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) submitAlert();
  });

  document.getElementById('tabBar').addEventListener('click', e => {
    const tab = e.target.closest('.tab');
    if (tab) switchTab(tab.dataset.tab);
  });

  document.querySelectorAll('.example-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.getElementById('alertInput').value = btn.dataset.alert;
      document.getElementById('alertInput').focus();
    });
  });
}

// ── Submit ─────────────────────────────────────────────────────────────────
async function submitAlert() {
  const text = document.getElementById('alertInput').value.trim();
  if (!text) return;

  stopPolling();
  resetUI();

  const btn = document.getElementById('analyzeBtn');
  btn.disabled    = true;
  btn.textContent = 'Analysing…';

  try {
    const data = await apiFetch('/api/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ alert_text: text }),
    });

    currentSessionId = data.session_id;
    document.getElementById('sessionLabel').textContent =
      `session: ${data.session_id.slice(0, 8)}…`;

    showStepper();
    setStepperState('triage', 'running');
    setParticleActive(true);


    logStartTime = Date.now();
    document.getElementById('terminalLog').classList.remove('hidden');
    appendLog('system', 'pipeline started — awaiting triage');

    startPolling();
  } catch (err) {
    btn.disabled    = false;
    btn.textContent = 'Analyse';
    console.error('Submit failed:', err);
  }
}

// ── Polling ────────────────────────────────────────────────────────────────
function startPolling() {
  stopPolling();
  pollTimer = setInterval(pollStatus, 1500);
}

function stopPolling() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
}

const LOG_MSG = {
  historian:    'querying postmortem knowledge base (top-5 RRF)',
  runbook:      'fetching runbook procedures (BM25 + vector fusion)',
  diagnostician:'computing root cause confidence score',
  recommender:  'generating cited remediation plan',
};

async function pollStatus() {
  if (!currentSessionId) return;
  try {
    const status = await apiFetch(`/api/sessions/${currentSessionId}/status`);
    setStepperState(status.current_agent, status.pipeline_status);
    setActiveNode(AGENTS.indexOf(status.current_agent));

    if (status.severity) updateTriageBadge(status.severity);

    if (status.current_agent !== lastLoggedAgent) {
      if (lastLoggedAgent === 'triage' && status.service) {
        appendLog('triage_agent',
          `classified service=${status.service} severity=${status.severity} category=${status.root_cause_category}`);
      }
      const msg = LOG_MSG[status.current_agent];
      if (msg) appendLog(status.current_agent + '_agent', msg);
      lastLoggedAgent = status.current_agent;
    }

    if (status.pipeline_status === 'complete') {
      stopPolling();
      await fetchAndRenderResult();
      await loadHistory();
      resetBtn();
    } else if (status.pipeline_status === 'error') {
      stopPolling();
      appendLog('error', status.error || 'unknown error', 'log-err');
      resetBtn();
      console.error('Pipeline error:', status.error);
    }
  } catch (err) {
    console.error('Poll error:', err);
  }
}

async function fetchAndRenderResult() {
  currentState = await apiFetch(`/api/sessions/${currentSessionId}/result`);
  setStepperState('complete', 'complete');
  const conf = currentState.confidence_score || 0;
  appendLog('system', `pipeline complete — confidence=${Math.round(conf * 100)}%`);
  setParticleActive(false);
  renderResults(currentState);
}

// ── Stepper ────────────────────────────────────────────────────────────────
function showStepper() {
  const card    = document.getElementById('pipelineCard');
  const stepper = document.getElementById('stepper');
  card.classList.remove('hidden');
  stepper.innerHTML = AGENTS.map(a => `
    <div class="step" id="step-${a}">
      <span class="step-icon pending" id="icon-${a}">◦</span>
      <span class="step-label">${AGENT_LABEL[a]}</span>
      <span class="step-badges" id="badges-${a}"></span>
    </div>`).join('');
}

function setStepperState(currentAgent, pipelineStatus) {
  const isComplete = pipelineStatus === 'complete';
  const currentIdx = AGENTS.indexOf(currentAgent);

  AGENTS.forEach((agent, idx) => {
    const icon = document.getElementById(`icon-${agent}`);
    const step = document.getElementById(`step-${agent}`);
    if (!icon || !step) return;

    if (isComplete || idx < currentIdx) {
      icon.className   = 'step-icon done';
      icon.textContent = '✓';
      step.classList.add('done');
      step.classList.remove('active');
    } else if (agent === currentAgent && !isComplete) {
      icon.className   = 'step-icon running';
      icon.textContent = '⟳';
      step.classList.add('active');
      step.classList.remove('done');
    } else {
      icon.className   = 'step-icon pending';
      icon.textContent = '◦';
      step.classList.remove('done', 'active');
    }
  });

}

function updateTriageBadge(severity) {
  const el = document.getElementById('badges-triage');
  if (el) el.innerHTML = severityBadge(severity);
}

// ── Terminal Log ───────────────────────────────────────────────────────────
function appendLog(agentName, message, cls = 'log-ok') {
  const body = document.getElementById('terminalBody');
  if (!body) return;
  const elapsed = logStartTime ? Math.floor((Date.now() - logStartTime) / 1000) : 0;
  const mm   = String(Math.floor(elapsed / 60)).padStart(2, '0');
  const ss   = String(elapsed % 60).padStart(2, '0');
  const line = document.createElement('div');
  line.className = 'log-line';
  line.innerHTML =
    `<span class="log-ts">[${mm}:${ss}]</span> ` +
    `<span class="log-agent">${esc(agentName)}:</span> ` +
    `<span class="${cls}">${esc(message)}</span>`;
  body.appendChild(line);
  body.scrollTop = body.scrollHeight;
}

// ── Results ────────────────────────────────────────────────────────────────
function renderResults(state) {
  const card = document.getElementById('resultsCard');
  card.classList.remove('hidden');
  activeTab = 'rootCause';
  setActiveTab('rootCause');
  renderTab(activeTab);
  setupResolveBtn(state);

  if (state.confidence_label) {
    const el = document.getElementById('badges-recommender');
    if (el) el.innerHTML = confidenceBadge(state.confidence_label, state.confidence_score);
  }
  updateTriageBadge(state.severity);
  animateConfidenceGauge();
}

function switchTab(name) {
  activeTab = name;
  setActiveTab(name);
  renderTab(name);
  if (name === 'rootCause' && currentState) animateConfidenceGauge();
}

function setActiveTab(name) {
  document.querySelectorAll('.tab').forEach(t =>
    t.classList.toggle('active', t.dataset.tab === name));
}

function renderTab(name) {
  const el = document.getElementById('tabContent');
  if (!currentState) { el.innerHTML = ''; return; }
  switch (name) {
    case 'rootCause':   el.innerHTML = tmplRootCause(currentState);   break;
    case 'remediation': el.innerHTML = tmplRemediation(currentState); break;
    case 'incidents':   el.innerHTML = tmplIncidents(currentState);   break;
    case 'postmortem':  el.innerHTML = tmplPostmortem(currentState);  break;
  }
}

// ── Templates ──────────────────────────────────────────────────────────────
function tmplRootCause(s) {
  const conf = s.confidence_label || 'Medium';
  return `
    <div class="result-meta">
      <span class="meta-item">Service: <strong>${esc(s.service || '—')}</strong></span>
      <span class="meta-item">Severity: ${severityBadge(s.severity)}</span>
      <span class="meta-item">Category: <code>${esc(s.root_cause_category || '—')}</code></span>
      <span class="meta-item" style="display:flex;align-items:center;gap:6px;">
        Confidence:
        <span id="confGauge" data-score="${s.confidence_score || 0}">
          <svg viewBox="0 0 50 50" width="46" height="46" style="transform:rotate(-90deg);display:block;">
            <circle class="gauge-track" cx="25" cy="25" r="18"/>
            <circle class="gauge-arc gauge-${conf.toLowerCase()}" cx="25" cy="25" r="18"
              stroke-dasharray="113.1" stroke-dashoffset="113.1" id="gaugeArc"/>
            <text id="gaugeText" class="gauge-text" x="25" y="30" text-anchor="middle">0%</text>
          </svg>
        </span>
      </span>
    </div>
    ${s.triage_summary ? `<div class="triage-summary">${esc(s.triage_summary)}</div>` : ''}
    <div class="explanation">${esc(s.root_cause_explanation || 'Analysis pending…')}</div>`;
}

function tmplRemediation(s) {
  const plan = s.remediation_plan || [];
  if (!plan.length) return emptyState('No remediation plan generated.');
  return `<div class="timeline-plan">${plan.map((step, idx) => `
    <div class="timeline-step" style="animation-delay:${idx * 70}ms">
      <div class="timeline-node">
        <div class="timeline-circle">${step.step_number}</div>
        <div class="timeline-line"></div>
      </div>
      <div class="timeline-content">
        <div class="timeline-action">${esc(step.action || '')}</div>
        <div class="step-citation">
          ${citationBadge(step.citation_type)}
          <span class="citation-ref">${esc(step.citation_ref || '')}</span>
        </div>
      </div>
    </div>`).join('')}</div>`;
}

function tmplIncidents(s) {
  if (s.historian_skipped) return emptyState('Historian skipped — severity P3/P4 does not warrant historical lookup.');
  const inc = s.historical_incidents || [];
  if (!inc.length) return emptyState('No similar incidents found in the knowledge base.');
  return `<div class="incidents-list">${inc.map(i => `
    <div class="incident-card">
      <div class="incident-header">
        <strong>${esc(i.company || 'Unknown')}</strong>
        ${i.url ? `<a href="${esc(i.url)}" target="_blank" rel="noopener" class="incident-link">↗ Source</a>` : ''}
        <span class="rrf-score">score: ${(i.rrf_score || 0).toFixed(3)}</span>
      </div>
      <div class="incident-desc">${esc(i.description || '')}</div>
      <div class="incident-text">${esc((i.text || '').slice(0, 350))}…</div>
    </div>`).join('')}</div>`;
}

function tmplPostmortem(s) {
  if (!s.postmortem_draft) {
    return emptyState('Post-mortem not yet generated. Click "Mark Resolved" to trigger generation.');
  }
  const html = s.postmortem_draft
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/^## (.+)$/gm, '</p><h3>$1</h3><p>')
    .replace(/^- (.+)$/gm, '</p><li>$1</li><p>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/`([^`]+)`/g, '<code>$1</code>');
  return `<div class="postmortem-content"><p>${html}</p></div>`;
}

// ── Confidence Gauge ───────────────────────────────────────────────────────
function animateConfidenceGauge() {
  const arc   = document.getElementById('gaugeArc');
  const txt   = document.getElementById('gaugeText');
  const gauge = document.getElementById('confGauge');
  if (!arc || !gauge) return;
  const score        = parseFloat(gauge.dataset.score) || 0;
  const circ         = 113.1;
  const targetOffset = circ * (1 - score);
  const targetPct    = Math.round(score * 100);
  let start = null;
  function step(ts) {
    if (!start) start = ts;
    const t    = Math.min((ts - start) / 900, 1);
    const ease = 1 - Math.pow(1 - t, 3);
    arc.style.strokeDashoffset = circ - ease * (circ - targetOffset);
    txt.textContent = Math.round(ease * targetPct) + '%';
    if (t < 1) requestAnimationFrame(step);
  }
  requestAnimationFrame(step);
}

// ── Resolve button ─────────────────────────────────────────────────────────
function setupResolveBtn(state) {
  const btn = document.getElementById('resolveBtn');
  if (!currentSessionId) { btn.disabled = true; return; }

  if (state.postmortem_draft) {
    btn.textContent = 'Post-Mortem Generated ✓';
    btn.disabled    = true;
    return;
  }

  btn.disabled    = false;
  btn.textContent = 'Mark Resolved → Generate Post-Mortem';

  btn.onclick = async () => {
    btn.disabled    = true;
    btn.textContent = 'Generating post-mortem…';
    try {
      await apiFetch(`/api/sessions/${currentSessionId}/resolve`, { method: 'POST' });
      const poll = setInterval(async () => {
        const updated = await apiFetch(`/api/sessions/${currentSessionId}/result`);
        if (updated.postmortem_draft) {
          clearInterval(poll);
          currentState    = updated;
          btn.textContent = 'Post-Mortem Generated ✓';
          switchTab('postmortem');
          await loadHistory();
        }
      }, 2000);
    } catch {
      btn.disabled    = false;
      btn.textContent = 'Mark Resolved → Generate Post-Mortem';
    }
  };
}

// ── History ────────────────────────────────────────────────────────────────
async function loadHistory() {
  try {
    const sessions = await apiFetch('/api/sessions');
    renderHistory(sessions);
  } catch { /* ignore */ }
}

function renderHistory(sessions) {
  updateMetricsFromSessions(sessions);
  const el = document.getElementById('historyList');
  if (!sessions.length) {
    el.innerHTML = '<p class="empty-state">No sessions yet.</p>';
    return;
  }
  el.innerHTML = `
    <table class="history-table">
      <thead>
        <tr><th>Service</th><th>Sev</th><th>Category</th><th>Conf</th><th>Status</th></tr>
      </thead>
      <tbody>
        ${sessions.map(s => `
          <tr class="history-row" data-id="${s.session_id}" title="${esc(s.alert_text || '')}">
            <td>${esc(s.service || '—')}</td>
            <td>${severityBadge(s.severity)}</td>
            <td class="category-cell">${esc(s.root_cause_category || '—')}</td>
            <td>${s.confidence_score != null ? (s.confidence_score * 100).toFixed(0) + '%' : '—'}</td>
            <td>${statusPill(s.pipeline_status)}</td>
          </tr>`).join('')}
      </tbody>
    </table>`;
  el.querySelectorAll('.history-row').forEach(row =>
    row.addEventListener('click', () => loadSession(row.dataset.id)));
}

async function loadSession(sessionId) {
  try {
    const state = await apiFetch(`/api/sessions/${sessionId}`);
    currentSessionId = sessionId;
    currentState     = state;

    document.getElementById('alertInput').value = state.alert_text || '';
    document.getElementById('sessionLabel').textContent = `session: ${sessionId.slice(0, 8)}…`;

    showStepper();
    setStepperState('complete', state.pipeline_status);
    renderResults(state);
    stopPolling();
    resetBtn();
  } catch (err) {
    console.error('Load session error:', err);
  }
}

// ── Helpers ────────────────────────────────────────────────────────────────
function esc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function emptyState(msg) {
  return `<p class="empty-state">${esc(msg)}</p>`;
}

function severityBadge(sev) {
  if (!sev) return '—';
  return `<span class="severity-badge sev-${sev}">${esc(sev)}</span>`;
}

function confidenceBadge(label, score) {
  const pct = score != null ? ` (${(score * 100).toFixed(0)}%)` : '';
  return `<span class="confidence-badge ${(label || 'medium').toLowerCase()}">${esc(label)}${pct}</span>`;
}

function citationBadge(type) {
  const t = (type || 'HEURISTIC').toLowerCase();
  return `<span class="citation-badge badge-${t}">${esc(type || 'HEURISTIC')}</span>`;
}

function statusPill(status) {
  return `<span class="status-pill status-${status || 'running'}">${esc(status || '—')}</span>`;
}

function resetUI() {
  currentSessionId = null;
  currentState     = null;
  logStartTime     = null;
  lastLoggedAgent  = null;
  document.getElementById('sessionLabel').textContent = '';
  document.getElementById('resultsCard').classList.add('hidden');
  document.getElementById('pipelineCard').classList.add('hidden');
  const termLog  = document.getElementById('terminalLog');
  const termBody = document.getElementById('terminalBody');
  if (termLog)  termLog.classList.add('hidden');
  if (termBody) termBody.innerHTML = '';
}

function resetBtn() {
  const btn = document.getElementById('analyzeBtn');
  btn.disabled    = false;
  btn.textContent = 'Analyse';
}

async function apiFetch(url, opts = {}) {
  const resp = await fetch(url, opts);
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`${resp.status}: ${text}`);
  }
  return resp.json();
}
