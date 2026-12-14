import { ApiClient } from './api.js';
import { LiveLogStream } from './ws_logs.js';
import { initUploaderModule } from './uploader.js';
import { renderAccountsManager, bindAccountsEvents } from './accounts.js';
import {
  renderDailyChecklist,
  renderInquiriesAndLeads,
  bindSchedulerAndIntelEvents,
} from './scheduler_ui.js';

let currentStatusFilter = '';
let activeEditListing = null;

async function refreshKpisAndSettings() {
  try {
    const [kpis, settings] = await Promise.all([
      ApiClient.getOverviewKpis(),
      ApiClient.getSettings(),
    ]);

    document.getElementById('kpiActiveListings').textContent = kpis.listings_active;
    document.getElementById('kpiPendingApprovals').textContent = kpis.listings_pending_approval;
    document.getElementById('kpiTotalViews').textContent = `${kpis.total_views.toLocaleString()} / ${kpis.total_saves}`;
    document.getElementById('kpiDailyQuota').textContent = `${kpis.daily_posts_used} / ${kpis.daily_posts_limit}`;
    document.getElementById('kpiSeriousLeads').textContent = kpis.serious_buyer_leads;
    document.getElementById('navPendingBadge').textContent = kpis.listings_pending_approval;

    const btnApproval = document.getElementById('modeApprovalBtn');
    const btnAutopilot = document.getElementById('modeAutopilotBtn');
    if (settings.agent_mode === 'AUTOPILOT') {
      btnAutopilot.className = 'active-autopilot';
      btnApproval.className = '';
    } else {
      btnApproval.className = 'active-approval';
      btnAutopilot.className = '';
    }

    const llmSelect = document.getElementById('llmProviderSelect');
    if (llmSelect) llmSelect.value = settings.primary_llm_provider;
    const keyStatusEl = document.getElementById('apiKeyStatusSummary');
    if (keyStatusEl) {
      keyStatusEl.innerHTML =
        `OpenRouter: <strong>${settings.openrouter_configured ? settings.openrouter_masked : 'Not Set'}</strong> • ` +
        `Gemini: <strong>${settings.gemini_configured ? settings.gemini_masked : 'Not Set'}</strong> • ` +
        `OpenAI: <strong>${settings.openai_configured ? settings.openai_masked : 'Not Set'}</strong>`;
    }
    const orTextInp = document.getElementById('inputOpenRouterTextModel');
    if (orTextInp && settings.openrouter_text_model) orTextInp.value = settings.openrouter_text_model;
    const orVisInp = document.getElementById('inputOpenRouterVisionModel');
    if (orVisInp && settings.openrouter_vision_model) orVisInp.value = settings.openrouter_vision_model;
    const srvInp = document.getElementById('inputBackendServerUrl');
    if (srvInp) srvInp.value = localStorage.getItem('fb_agent_api_base') || '';
    const ollamaInp = document.getElementById('inputOllamaUrl');
    if (ollamaInp && settings.ollama_base_url) ollamaInp.value = settings.ollama_base_url;
  } catch (_e) {
    // gracefully handled if server starting
  }
}

async function renderListingsTable() {
  const tbody = document.getElementById('listingsTableBody');
  if (!tbody) return;

  try {
    const items = await ApiClient.getListings(currentStatusFilter);
    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="7" style="color:#64748b;">No listings found for selected filter.</td></tr>`;
      return;
    }

    tbody.innerHTML = items
      .map((item) => {
        const stClass =
          item.status === 'ACTIVE'
            ? 'badge-active'
            : item.status === 'PENDING_APPROVAL'
              ? 'badge-pending'
              : item.status === 'FAILED'
                ? 'badge-error'
                : 'badge-queued';

        const hashTag =
          item.image_hashes && item.image_hashes.length
            ? `dHash Δ=${item.image_hashes[0].dhash_hamming_distance}`
            : 'EXIF Clean';

        return `
        <tr>
          <td>
            <div style="font-weight:600;">${item.final_title}</div>
            <div style="font-size:0.74rem;color:#64748b;">${item.fb_category} • ${hashTag}</div>
          </td>
          <td>${item.target_city} (${item.radius_km}km)</td>
          <td><strong>PKR ${Number(item.listed_price).toLocaleString()}</strong></td>
          <td>${item.account_name}</td>
          <td><span class="badge ${stClass}">${item.status}</span></td>
          <td>${item.views_count} views • ${item.saves_count} saves</td>
          <td>
            <div style="display:flex;gap:0.35rem;flex-wrap:wrap;">
              ${
                item.status === 'PENDING_APPROVAL'
                  ? `<button class="btn btn-amber" data-list-action="review" data-id="${item.id}">Review & Approve</button>`
                  : ''
              }
              <button class="btn btn-primary" data-list-action="publish" data-id="${item.id}">Publish</button>
              <button class="btn btn-ghost" data-list-action="renew" data-id="${item.id}">Renew/Relist</button>
              <button class="btn btn-danger" data-list-action="delete" data-id="${item.id}">Del</button>
            </div>
          </td>
        </tr>`;
      })
      .join('');

    window.__cachedListings = items;
  } catch (err) {
    ApiClient.showToast(`Listings load error: ${err.message}`, 'error');
  }
}

async function refreshAllDashboardData() {
  await Promise.all([
    refreshKpisAndSettings(),
    renderListingsTable(),
    renderDailyChecklist(),
    renderAccountsManager(),
    renderInquiriesAndLeads(),
  ]);
}

document.addEventListener('DOMContentLoaded', () => {
  // Navigation Tabs
  document.querySelectorAll('.nav-btn[data-target]').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.nav-btn').forEach((b) => b.classList.remove('active'));
      document.querySelectorAll('.view-section').forEach((s) => s.classList.remove('active'));
      btn.classList.add('active');
      const section = document.getElementById(btn.dataset.target);
      if (section) section.classList.add('active');
    });
  });

  // Live WebSocket Terminal
  const logStream = new LiveLogStream('wsTerminalOutput', 'wsConnectionBadge');
  logStream.connect();

  document.getElementById('pauseLogsBtn')?.addEventListener('click', (e) => {
    const paused = logStream.togglePause();
    e.target.textContent = paused ? 'Resume Logs' : 'Pause Logs';
  });
  document.getElementById('clearLogsBtn')?.addEventListener('click', () => logStream.clear());
  document.getElementById('logLevelSelect')?.addEventListener('change', (e) => {
    logStream.setFilter(e.target.value);
  });

  // Safety Mode Toggle (Approval vs Auto-Pilot) & Non-Claude LLM Selector
  const updateMode = async (newMode) => {
    const llm = document.getElementById('llmProviderSelect').value;
    await ApiClient.updateSettings({ agent_mode: newMode, primary_llm_provider: llm });
    ApiClient.showToast(`Switched to ${newMode} Mode (${llm.toUpperCase()}).`, 'success');
    await refreshKpisAndSettings();
  };

  document.getElementById('modeApprovalBtn')?.addEventListener('click', () => updateMode('APPROVAL'));
  document.getElementById('modeAutopilotBtn')?.addEventListener('click', () => updateMode('AUTOPILOT'));
  document.getElementById('llmProviderSelect')?.addEventListener('change', async (e) => {
    const isAuto = document.getElementById('modeAutopilotBtn').classList.contains('active-autopilot');
    await ApiClient.updateSettings({
      agent_mode: isAuto ? 'AUTOPILOT' : 'APPROVAL',
      primary_llm_provider: e.target.value,
    });
    ApiClient.showToast(`Primary AI Brain switched to ${e.target.value.toUpperCase()}`, 'info');
  });

  // Listing status filter & actions
  document.getElementById('listingStatusFilter')?.addEventListener('change', (e) => {
    currentStatusFilter = e.target.value;
    renderListingsTable();
  });

  document.getElementById('approveAllBtn')?.addEventListener('click', async () => {
    const res = await ApiClient.approveAllListings();
    ApiClient.showToast(`Approved ${res.approved_count} drafts!`, 'success');
    refreshAllDashboardData();
  });

  const approvalModal = document.getElementById('approvalPreviewModal');
  document.getElementById('listingsTableBody')?.addEventListener('click', async (e) => {
    const btn = e.target.closest('button[data-list-action]');
    if (!btn) return;
    const id = Number(btn.dataset.id);
    const action = btn.dataset.listAction;

    try {
      if (action === 'review') {
        const item = (window.__cachedListings || []).find((x) => x.id === id);
        if (!item) return;
        activeEditListing = item;
        document.getElementById('editDraftTitle').value = item.final_title;
        document.getElementById('editDraftPrice').value = item.listed_price;
        document.getElementById('editDraftCity').value = item.target_city;
        document.getElementById('editDraftDesc').value = item.final_description;
        approvalModal.classList.add('open');
      } else if (action === 'publish') {
        ApiClient.showToast(`Launching Playwright Stealth Publisher for #${id}...`, 'info');
        const res = await ApiClient.publishListingNow(id);
        ApiClient.showToast(res.success ? 'Published Live!' : res.reason, res.success ? 'success' : 'warn');
        refreshAllDashboardData();
      } else if (action === 'renew') {
        const res = await ApiClient.renewOrRelist(id);
        ApiClient.showToast(res.action || res.reason || 'Processed', 'info');
        refreshAllDashboardData();
      } else if (action === 'delete') {
        await ApiClient.deleteListing(id);
        ApiClient.showToast(`Deleted listing #${id}`, 'warn');
        refreshAllDashboardData();
      }
    } catch (err) {
      ApiClient.showToast(err.message, 'error');
    }
  });

  document.getElementById('confirmApproveDraftBtn')?.addEventListener('click', async () => {
    if (!activeEditListing) return;
    await ApiClient.approveListing(activeEditListing.id, {
      final_title: document.getElementById('editDraftTitle').value,
      listed_price: Number(document.getElementById('editDraftPrice').value),
      target_city: document.getElementById('editDraftCity').value,
      final_description: document.getElementById('editDraftDesc').value,
      publish_immediately: false,
    });
    approvalModal.classList.remove('open');
    ApiClient.showToast('Draft approved and added to publishing queue!', 'success');
    refreshAllDashboardData();
  });

  document.querySelectorAll('[data-close-modal]').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.modal-backdrop').forEach((m) => m.classList.remove('open'));
    });
  });


  // API Keys Modal & Live Connection Tester
  const apiModal = document.getElementById('apiKeysModal');
  document.getElementById('openApiKeysModalBtn')?.addEventListener('click', async () => {
    await refreshKpisAndSettings();
    apiModal?.classList.add('open');
  });

  document.getElementById('saveApiKeysBtn')?.addEventListener('click', async () => {
    try {
      const srvUrl = (document.getElementById('inputBackendServerUrl')?.value || '').trim().replace(/\/+$/, '');
      if (srvUrl) {
        localStorage.setItem('fb_agent_api_base', srvUrl);
        ApiClient.baseUrl = srvUrl;
      } else {
        localStorage.removeItem('fb_agent_api_base');
        ApiClient.baseUrl = window.FB_AGENT_API_BASE || '';
      }
      const payload = {
        openrouter_api_key: document.getElementById('inputOpenRouterKey').value.trim() || null,
        openrouter_text_model: document.getElementById('inputOpenRouterTextModel').value.trim() || null,
        openrouter_vision_model: document.getElementById('inputOpenRouterVisionModel').value.trim() || null,
        gemini_api_key: document.getElementById('inputGeminiKey').value.trim() || null,
        openai_api_key: document.getElementById('inputOpenAiKey').value.trim() || null,
        ollama_base_url: document.getElementById('inputOllamaUrl').value.trim() || null,
      };
      await ApiClient.saveApiKeys(payload);
      document.getElementById('inputOpenRouterKey').value = '';
      document.getElementById('inputGeminiKey').value = '';
      document.getElementById('inputOpenAiKey').value = '';
      ApiClient.showToast('API keys saved & activated live!', 'success');
      await refreshKpisAndSettings();
    } catch (err) {
      ApiClient.showToast(err.message, 'error');
    }
  });

  const runLlmTest = async (provider) => {
    const out = document.getElementById('apiTestResultBox');
    if (out) out.textContent = `Testing ${provider.toUpperCase()} connection...`;
    try {
      const res = await ApiClient.testLlmConnection(provider);
      if (out) {
        out.innerHTML = res.ok
          ? `<span style="color:#34d399;">[PASS] ${provider.toUpperCase()} connected (${res.latency_ms} ms)</span>`
          : `<span style="color:#fb7185;">[FAIL] ${provider.toUpperCase()}: ${res.error}</span>`;
      }
    } catch (err) {
      if (out) out.innerHTML = `<span style="color:#fb7185;">${err.message}</span>`;
    }
  };
  document.getElementById('testOpenRouterBtn')?.addEventListener('click', () => runLlmTest('openrouter'));
  document.getElementById('testGeminiBtn')?.addEventListener('click', () => runLlmTest('gemini'));
  document.getElementById('testOpenAiBtn')?.addEventListener('click', () => runLlmTest('openai'));
  document.getElementById('testOllamaBtn')?.addEventListener('click', () => runLlmTest('ollama'));

  // Initialize sub-modules
  initUploaderModule(refreshAllDashboardData);
  bindAccountsEvents(refreshAllDashboardData);
  bindSchedulerAndIntelEvents(refreshAllDashboardData);

  // Register Service Worker for Android/Desktop PWA
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  }

  refreshAllDashboardData();
});
