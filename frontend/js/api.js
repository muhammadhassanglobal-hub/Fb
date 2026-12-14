/**
 * ES6 Fetch API Client communicating with the Python FastAPI Backend.
 */
export const ApiClient = {
  baseUrl: (localStorage.getItem('fb_agent_api_base') || window.FB_AGENT_API_BASE || '').replace(/\/+$/, ''),

  showToast(message, tone = 'info') {
    const stack = document.getElementById('toastStack');
    if (!stack) return;
    const el = document.createElement('div');
    el.className = 'toast';
    const colors = { info: '#38bdf8', success: '#10b981', warn: '#f59e0b', error: '#f43f5e' };
    el.style.borderLeftColor = colors[tone] || colors.info;
    el.textContent = message;
    stack.appendChild(el);
    setTimeout(() => el.remove(), 4200);
  },

  async request(path, options = {}) {
    const url = `${this.baseUrl}${path}`;
    const headers = { ...(options.headers || {}) };
    if (!(options.body instanceof FormData) && !headers['Content-Type']) {
      headers['Content-Type'] = 'application/json';
    }
    const response = await fetch(url, { ...options, headers });
    if (!response.ok) {
      let detail = `HTTP ${response.status}`;
      try {
        const errJson = await response.json();
        detail = errJson.detail || JSON.stringify(errJson);
      } catch (_e) {
        detail = await response.text();
      }
      throw new Error(detail);
    }
    return response.json();
  },

  getOverviewKpis() {
    return this.request('/api/intelligence/overview-kpis');
  },

  getSettings() {
    return this.request('/api/settings');
  },

  updateSettings(payload) {
    return this.request('/api/settings', { method: 'PUT', body: JSON.stringify(payload) });
  },

  saveApiKeys(payload) {
    return this.request('/api/settings/api-keys', { method: 'POST', body: JSON.stringify(payload) });
  },

  testLlmConnection(provider) {
    return this.request('/api/settings/test-llm', { method: 'POST', body: JSON.stringify({ provider }) });
  },

  getAccounts() {
    return this.request('/api/accounts');
  },

  createAccount(payload) {
    return this.request('/api/accounts', { method: 'POST', body: JSON.stringify(payload) });
  },

  importCookies(accountId, cookiesArray) {
    return this.request(`/api/accounts/${accountId}/cookies`, {
      method: 'POST',
      body: JSON.stringify({ cookies: cookiesArray }),
    });
  },

  triggerManualLogin(accountId) {
    return this.request(`/api/accounts/${accountId}/manual-login`, { method: 'POST' });
  },

  checkAccountHealth(accountId) {
    return this.request(`/api/accounts/${accountId}/health-check`, { method: 'POST' });
  },

  deleteAccount(accountId) {
    return this.request(`/api/accounts/${accountId}`, { method: 'DELETE' });
  },

  uploadProductVision(formData) {
    return this.request('/api/products/upload', { method: 'POST', body: formData });
  },

  createAutoCampaign(formData) {
    return this.request('/api/products/auto-campaign', { method: 'POST', body: formData });
  },

  expandStateCities(state, count) {
    return this.request(`/api/products/expand-cities?state=${encodeURIComponent(state)}&count=${count}`);
  },

  bulkImportCsv(formData) {
    return this.request('/api/products/import/csv', { method: 'POST', body: formData });
  },

  syncShopify(formData) {
    return this.request('/api/products/import/shopify', { method: 'POST', body: formData });
  },

  syncWooCommerce(formData) {
    return this.request('/api/products/import/woocommerce', { method: 'POST', body: formData });
  },

  getListings(statusFilter = '') {
    const q = statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : '';
    return this.request(`/api/listings${q}`);
  },

  approveListing(listingId, payload) {
    return this.request(`/api/listings/${listingId}/approve`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  approveAllListings() {
    return this.request('/api/listings/approve-all', { method: 'POST' });
  },

  publishListingNow(listingId) {
    return this.request(`/api/listings/${listingId}/publish-now`, { method: 'POST' });
  },

  renewOrRelist(listingId) {
    return this.request(`/api/listings/${listingId}/renew-relist`, { method: 'POST' });
  },

  deleteListing(listingId) {
    return this.request(`/api/listings/${listingId}`, { method: 'DELETE' });
  },

  getDailyChecklist() {
    return this.request('/api/scheduler/checklist');
  },

  runCronJobNow(jobId) {
    return this.request(`/api/scheduler/run/${jobId}`, { method: 'POST' });
  },

  scanCompetitors(query, city, targetPrice) {
    const params = new URLSearchParams({
      query,
      city,
      target_price: String(targetPrice || 0),
    });
    return this.request(`/api/intelligence/scan?${params.toString()}`);
  },

  getTrendingReport() {
    return this.request('/api/intelligence/trending');
  },

  getInquiries(seriousOnly = false) {
    return this.request(`/api/inquiries?serious_only=${seriousOnly}`);
  },

  pollMessengerNow() {
    return this.request('/api/inquiries/poll-now', { method: 'POST' });
  },

  simulateMessengerReply(payload) {
    return this.request('/api/inquiries/simulate-reply', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },
};
