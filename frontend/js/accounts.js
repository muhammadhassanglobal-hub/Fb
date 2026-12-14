import { ApiClient } from './api.js';

export async function renderAccountsManager() {
  const container = document.getElementById('accountsGridContainer');
  if (!container) return;

  try {
    const accounts = await ApiClient.getAccounts();
    if (!accounts.length) {
      container.innerHTML = `<div class="card"><p style="color:#94a3b8;">Abhi koi Facebook seller account add nahi kiya gaya. Upar form se pehla isolated profile add karein.</p></div>`;
      return;
    }

    container.innerHTML = accounts
      .map((acc) => {
        const pct = Math.min(100, Math.round((acc.posts_today / Math.max(1, acc.daily_post_limit)) * 100));
        const badgeCls =
          acc.health_status === 'HEALTHY'
            ? 'badge-healthy'
            : acc.health_status === 'PAUSED_CHECKPOINT'
              ? 'badge-error'
              : 'badge-pending';

        return `
        <div class="card" style="display:flex;flex-direction:column;gap:0.85rem;">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;">
            <div>
              <div style="font-weight:700;font-size:1rem;">${acc.account_name}</div>
              <div style="font-size:0.78rem;color:#94a3b8;">${acc.fb_identifier} • ${acc.default_city}</div>
            </div>
            <span class="badge ${badgeCls}">${acc.health_status}</span>
          </div>

          <div>
            <div style="display:flex;justify-content:space-between;font-size:0.76rem;margin-bottom:0.3rem;">
              <span>Daily Anti-Ban Rate Limit (${acc.account_age_tier})</span>
              <strong>${acc.posts_today} / ${acc.daily_post_limit} posts</strong>
            </div>
            <div class="progress-track">
              <div class="progress-fill" style="width:${pct}%;"></div>
            </div>
          </div>

          <div style="font-size:0.74rem;color:#64748b;">
            Profile: <code>${acc.profile_dir}</code><br/>
            Proxy: ${acc.proxy_url ? acc.proxy_url : 'Local Residential IP'}
          </div>

          <div style="display:flex;flex-wrap:wrap;gap:0.45rem;">
            <button class="btn btn-primary" data-action="login" data-id="${acc.id}">Manual Browser Login</button>
            <button class="btn btn-ghost" data-action="cookies" data-id="${acc.id}">Import Cookies</button>
            <button class="btn btn-ghost" data-action="health" data-id="${acc.id}">Check Health</button>
            <button class="btn btn-danger" data-action="delete" data-id="${acc.id}">Remove</button>
          </div>
        </div>`;
      })
      .join('');
  } catch (err) {
    ApiClient.showToast(`Accounts load failed: ${err.message}`, 'error');
  }
}

export function bindAccountsEvents(onRefresh) {
  const createForm = document.getElementById('addAccountForm');
  if (createForm) {
    createForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const payload = {
        account_name: document.getElementById('accName').value,
        fb_identifier: document.getElementById('accIdentifier').value,
        default_city: document.getElementById('accCity').value,
        account_age_tier: document.getElementById('accTier').value,
        daily_post_limit: Number(document.getElementById('accLimit').value || 15),
        proxy_url: document.getElementById('accProxy').value || null,
        custom_profile_dir: document.getElementById('accProfileDir').value || null,
      };
      try {
        await ApiClient.createAccount(payload);
        createForm.reset();
        ApiClient.showToast('Isolated seller profile created!', 'success');
        await renderAccountsManager();
        onRefresh();
      } catch (err) {
        ApiClient.showToast(err.message, 'error');
      }
    });
  }

  const grid = document.getElementById('accountsGridContainer');
  const cookieModal = document.getElementById('cookieImportModal');
  let activeCookieAccountId = null;

  if (grid) {
    grid.addEventListener('click', async (e) => {
      const btn = e.target.closest('button[data-action]');
      if (!btn) return;
      const id = Number(btn.dataset.id);
      const action = btn.dataset.action;

      try {
        if (action === 'login') {
          const res = await ApiClient.triggerManualLogin(id);
          ApiClient.showToast(res.message, 'info');
        } else if (action === 'health') {
          ApiClient.showToast('Running Playwright session check...', 'info');
          const res = await ApiClient.checkAccountHealth(id);
          ApiClient.showToast(`Status: ${res.health_status}`, 'success');
          await renderAccountsManager();
        } else if (action === 'cookies') {
          activeCookieAccountId = id;
          if (cookieModal) cookieModal.classList.add('open');
        } else if (action === 'delete') {
          await ApiClient.deleteAccount(id);
          ApiClient.showToast('Account removed.', 'warn');
          await renderAccountsManager();
          onRefresh();
        }
      } catch (err) {
        ApiClient.showToast(err.message, 'error');
      }
    });
  }

  const saveCookiesBtn = document.getElementById('saveCookiesJsonBtn');
  if (saveCookiesBtn) {
    saveCookiesBtn.addEventListener('click', async () => {
      if (!activeCookieAccountId) return;
      try {
        const raw = document.getElementById('cookieJsonTextarea').value;
        const parsed = JSON.parse(raw);
        const res = await ApiClient.importCookies(activeCookieAccountId, parsed);
        ApiClient.showToast(`Imported ${res.cookies_imported} cookies (${res.health_status})`, 'success');
        cookieModal.classList.remove('open');
        await renderAccountsManager();
        onRefresh();
      } catch (err) {
        ApiClient.showToast(`Invalid cookie JSON: ${err.message}`, 'error');
      }
    });
  }
}
