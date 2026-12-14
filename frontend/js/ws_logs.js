/**
 * Live WebSocket Telemetry Streamer (/ws/logs) for Playwright & APScheduler events.
 */
export class LiveLogStream {
  constructor(containerId, statusBadgeId) {
    this.container = document.getElementById(containerId);
    this.statusBadge = document.getElementById(statusBadgeId);
    this.paused = false;
    this.levelFilter = 'ALL';
    this.socket = null;
    this.entries = [];
  }

  connect() {
    const savedBase = (localStorage.getItem('fb_agent_api_base') || window.FB_AGENT_API_BASE || '').trim().replace(/\/+$/, '');
    let wsUrl = '';
    if (savedBase) {
      wsUrl = savedBase.replace(/^https:/i, 'wss:').replace(/^http:/i, 'ws:') + '/ws/logs';
    } else if (window.location.host) {
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      wsUrl = `${proto}//${window.location.host}/ws/logs`;
    } else {
      return;
    }

    try {
      this.socket = new WebSocket(wsUrl);
      this.socket.onopen = () => {
        if (this.statusBadge) {
          this.statusBadge.textContent = 'WS LIVE';
          this.statusBadge.className = 'badge badge-healthy';
        }
      };

      this.socket.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data);
          if (data.level === 'PING') return;
          this.appendEntry(data);
        } catch (_err) {
          // ignore malformed packet
        }
      };

      this.socket.onclose = () => {
        if (this.statusBadge) {
          this.statusBadge.textContent = 'RECONNECTING...';
          this.statusBadge.className = 'badge badge-pending';
        }
        setTimeout(() => this.connect(), 3500);
      };
    } catch (_e) {
      // Fallback handled gracefully when opened offline
    }
  }

  appendEntry(entry) {
    this.entries.push(entry);
    if (this.entries.length > 300) this.entries.shift();
    if (!this.paused) {
      this.render();
    }
  }

  setFilter(level) {
    this.levelFilter = level;
    this.render();
  }

  togglePause() {
    this.paused = !this.paused;
    if (!this.paused) this.render();
    return this.paused;
  }

  clear() {
    this.entries = [];
    this.render();
  }

  render() {
    if (!this.container) return;
    const filtered = this.entries.filter(
      (item) => this.levelFilter === 'ALL' || item.level === this.levelFilter
    );
    this.container.innerHTML = filtered
      .map((item) => {
        const timeStr = item.timestamp
          ? new Date(item.timestamp).toLocaleTimeString()
          : new Date().toLocaleTimeString();
        const safeMsg = String(item.message || '')
          .replace(/&/g, '&amp;')
          .replace(/</g, '&lt;')
          .replace(/>/g, '&gt;');
        return `<div class="log-line">
          <span class="log-ts">[${timeStr}]</span>
          <span class="log-mod">[${item.module || 'AGENT'}]</span>
          <span class="log-${item.level || 'INFO'}">${safeMsg}</span>
        </div>`;
      })
      .join('');
    this.container.scrollTop = this.container.scrollHeight;
  }
}
