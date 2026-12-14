import { ApiClient } from './api.js';

export async function renderDailyChecklist() {
  const container = document.getElementById('dailyCronChecklist');
  if (!container) return;

  try {
    const data = await ApiClient.getDailyChecklist();
    container.innerHTML = (data.daily_tasks || [])
      .map((task) => {
        const done = task.completed_today;
        return `
        <div class="cron-card">
          <div>
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:0.4rem;">
              <span style="font-weight:800;color:#38bdf8;">${task.time_label}</span>
              <span class="badge ${done ? 'badge-healthy' : 'badge-pending'}">
                ${done ? 'COMPLETED TODAY' : task.status}
              </span>
            </div>
            <div style="font-weight:600;font-size:0.9rem;margin-bottom:0.35rem;">${task.title}</div>
            <div style="font-size:0.77rem;color:#94a3b8;">${task.summary}</div>
          </div>
          <button class="btn btn-ghost" data-run-job="${task.job_id}">Run Task Now</button>
        </div>`;
      })
      .join('');
  } catch (err) {
    ApiClient.showToast(`Scheduler load error: ${err.message}`, 'error');
  }
}

export async function renderInquiriesAndLeads() {
  const tbody = document.getElementById('inquiriesTableBody');
  if (!tbody) return;
  try {
    const rows = await ApiClient.getInquiries(false);
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="6" style="color:#64748b;">No buyer inquiries recorded yet.</td></tr>`;
      return;
    }
    tbody.innerHTML = rows
      .map(
        (r) => `
      <tr>
        <td><strong>${r.buyer_name}</strong></td>
        <td>${r.last_buyer_message}</td>
        <td><span class="badge ${r.is_serious_lead ? 'badge-healthy' : 'badge-queued'}">${r.detected_intent}</span></td>
        <td>${r.extracted_phone || '—'}</td>
        <td>${r.extracted_address || '—'}</td>
        <td style="font-size:0.78rem;color:#94a3b8;">${r.auto_reply_text || '—'}</td>
      </tr>`
      )
      .join('');
  } catch (_e) {
    // ignore
  }
}

export function bindSchedulerAndIntelEvents(onRefresh) {
  const checklistEl = document.getElementById('dailyCronChecklist');
  if (checklistEl) {
    checklistEl.addEventListener('click', async (e) => {
      const btn = e.target.closest('button[data-run-job]');
      if (!btn) return;
      const jobId = btn.dataset.runJob;
      btn.disabled = true;
      btn.textContent = 'Running...';
      try {
        const res = await ApiClient.runCronJobNow(jobId);
        ApiClient.showToast(res.summary || `Completed ${jobId}`, 'success');
        await renderDailyChecklist();
        onRefresh();
      } catch (err) {
        ApiClient.showToast(err.message, 'error');
      } finally {
        btn.disabled = false;
        btn.textContent = 'Run Task Now';
      }
    });
  }

  // Competitor Pricing Scanner
  const scanForm = document.getElementById('competitorScanForm');
  const scanOut = document.getElementById('competitorScanOutput');
  if (scanForm && scanOut) {
    scanForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const q = document.getElementById('scanQuery').value;
      const city = document.getElementById('scanCity').value;
      const price = document.getElementById('scanTargetPrice').value;
      scanOut.innerHTML = '<p style="color:#94a3b8;">Scanning active Facebook Marketplace competitors...</p>';
      try {
        const res = await ApiClient.scanCompetitors(q, city, price);
        const p = res.pricing_intelligence;
        scanOut.innerHTML = `
          <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:0.75rem;margin-top:0.75rem;">
            <div class="cron-card"><span>Quick-Sale Price</span><strong>${p.currency} ${p.quick_sale_price}</strong></div>
            <div class="cron-card"><span>Recommended Competitive</span><strong style="color:#10b981;">${p.currency} ${p.recommended_competitive_price}</strong></div>
            <div class="cron-card"><span>Market Median</span><strong>${p.currency} ${p.market_median}</strong></div>
          </div>
          <p style="font-size:0.82rem;color:#94a3b8;margin-top:0.65rem;">${p.strategy_note}</p>
        `;
      } catch (err) {
        scanOut.innerHTML = `<p style="color:#fb7185;">${err.message}</p>`;
      }
    });
  }

  // Messenger Negotiation Guardrail Simulator
  const simForm = document.getElementById('messengerSimForm');
  const simOut = document.getElementById('messengerSimOutput');
  if (simForm && simOut) {
    simForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        const res = await ApiClient.simulateMessengerReply({
          buyer_name: document.getElementById('simBuyerName').value,
          buyer_message: document.getElementById('simBuyerMsg').value,
          product_title: document.getElementById('simProdTitle').value,
          listed_price: Number(document.getElementById('simListedPrice').value),
          min_price: Number(document.getElementById('simMinPrice').value),
        });
        simOut.innerHTML = `
          <div class="cron-card" style="margin-top:0.75rem;">
            <div style="font-size:0.76rem;color:#38bdf8;">
              Intent: ${res.intent} | Serious Lead: ${res.is_serious_lead ? 'YES' : 'No'} | Phone: ${res.extracted_phone || 'None'}
            </div>
            <div style="font-size:0.88rem;color:#f1f5f9;"><strong>AI Auto-Reply:</strong> ${res.reply_text}</div>
          </div>
        `;
      } catch (err) {
        ApiClient.showToast(err.message, 'error');
      }
    });
  }
}
