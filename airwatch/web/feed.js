(() => {
  'use strict';

  const REQUEST_TIMEOUT_MS = 10000;
  class InvalidResponseError extends Error {}
  class HttpResponseError extends Error {
    constructor(status) {
      super('HTTP ' + status);
      this.status = status;
    }
  }
  const position = (lat, lon) => Number.isFinite(lat) && Math.abs(lat) <= 90 &&
    Number.isFinite(lon) && Math.abs(lon) <= 180;
  const validDate = value => typeof value === 'string' && Number.isFinite(Date.parse(value));
  function validateState(data) {
    if (!data || !Array.isArray(data.geofences) || !Array.isArray(data.aircraft) ||
        !Array.isArray(data.detections) || !Number.isInteger(data.refresh_seconds) ||
        data.refresh_seconds <= 0 || typeof data.now !== 'string' || Number.isNaN(Date.parse(data.now)) ||
        !['simulation', 'live'].includes(data.mode) ||
        !['waiting', 'live', 'stale', 'error'].includes(data.feed_status) ||
        !(data.last_poll === null || validDate(data.last_poll)) ||
        (data.poll_latency_ms != null && !Number.isFinite(data.poll_latency_ms)) ||
        (data.availability_pct != null && !Number.isFinite(data.availability_pct)) ||
        !data.aircraft.every(ac => ac && typeof ac.icao === 'string' && position(ac.lat, ac.lon) &&
          validDate(ac.timestamp) && Array.isArray(ac.geofences) &&
          (ac.aircraft_type == null || typeof ac.aircraft_type === 'string')) ||
        !data.detections.every(d => d && typeof d.type === 'string' &&
          typeof d.icao === 'string' && validDate(d.last_seen)) ||
        !data.geofences.every(g => g && (g.kind === 'radius'
          ? position(g.center?.lat, g.center?.lon) && Number.isFinite(g.radius_miles)
          : Array.isArray(g.polygon) && g.polygon.length >= 3 &&
            g.polygon.every(p => Array.isArray(p) && position(p[0], p[1]))))) {
      throw new InvalidResponseError();
    }
    return data;
  }

  function failureText(error) {
    let status = 'disconnected';
    if (error instanceof InvalidResponseError) {
      status = 'invalid response';
    } else if (error?.name === 'AbortError') {
      status = 'disconnected (request timed out)';
    } else if (error instanceof HttpResponseError) {
      status = `disconnected (HTTP ${error.status})`;
    }
    return status;
  }

  window.airwatchFeed = {position, start};

  function start(render, failed) {
    let refreshMs = 5000;
    let source, watchdog;

    function receive(decoded) {
      const data = validateState(decoded);
      refreshMs = data.refresh_seconds * 1000;
      render(data);
    }

    async function tick() {
      const controller = new AbortController();
      const requestTimeout = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
      try {
        const res = await fetch('/api/state', {cache: 'no-store', signal: controller.signal});
        if (!res.ok) throw new HttpResponseError(res.status);
        let decoded;
        try {
          decoded = await res.json();
        } catch (error) {
          if (error.name === 'AbortError') throw error;
          throw new InvalidResponseError();
        }
        receive(decoded);
      } catch (error) {
        failed(failureText(error));
      } finally {
        clearTimeout(requestTimeout);
        setTimeout(tick, refreshMs);
      }
    }

    function fallback(error) {
      if (!source) return;
      source.close();
      source = null;
      clearTimeout(watchdog);
      failed(failureText(error));
      tick();
    }

    function armTimeout(delay) {
      clearTimeout(watchdog);
      watchdog = setTimeout(fallback, delay);
    }

    if (!window.EventSource) return tick();
    try {
      source = new EventSource('/api/stream');
    } catch {
      return tick();
    }
    armTimeout(REQUEST_TIMEOUT_MS);
    source.onerror = fallback;
    source.onmessage = event => {
      if (!source) return;
      try {
        receive(JSON.parse(event.data));
        armTimeout(refreshMs * 2 + REQUEST_TIMEOUT_MS);
      } catch (error) {
        fallback(error instanceof SyntaxError ? new InvalidResponseError() : error);
      }
    };
    source.addEventListener('heartbeat', () => {
      if (source) armTimeout(refreshMs * 2 + REQUEST_TIMEOUT_MS);
    });
  }
})();
