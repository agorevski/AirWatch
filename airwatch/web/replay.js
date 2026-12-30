(() => {
  'use strict';

  let map, panel, layers, request, frame, refresh;
  let resume; // A live refresh that came due while the page was hidden.
  let replayTimer, lastBroadcast = -Infinity;
  function broadcast(time) {
    clearTimeout(replayTimer);
    const delay = 200 - (performance.now() - lastBroadcast);
    if (time !== null && delay > 0) {
      replayTimer = setTimeout(() => broadcast(time), Math.ceil(delay));
      return;
    }
    lastBroadcast = time === null ? -Infinity : performance.now();
    document.dispatchEvent(new CustomEvent('airwatch:replay', { detail: time }));
  }
  const $ = selector => panel.querySelector(selector);
  const clock = ms => new Date(ms).toISOString().slice(11, 19);
  const colors = ['#36dfb4', '#42bfff', '#ad91ff', '#ff89bb'];
  const altitudeColor = feet => feet == null ? '#98a5b7'
    : colors[feet < 3000 ? 0 : feet < 10000 ? 1 : feet < 25000 ? 2 : 3];

  function stop() {
    cancelAnimationFrame(frame);
    clearTimeout(refresh);
    frame = refresh = resume = null;
  }

  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) resume?.();
  });

  function close() {
    stop();
    if (!panel.hidden) broadcast(null);
    request?.abort();
    request = null;
    layers.clearLayers();
    panel.hidden = true;
    panel.replaceChildren();
  }

  window.initReplay = leafletMap => {
    if (map) {
      close();
      layers.remove();
      map.off('unload', close);
    }
    map = leafletMap;
    panel = document.getElementById('replay');
    layers = L.layerGroup().addTo(map);
    map.on('unload', close);
  };

  window.showTrack = (icao, end = null) => {
    close();
    if (!icao) return;
    map.closePopup();
    panel.innerHTML = `
      <div class="rp-row">
        <strong></strong>
        <select aria-label="Track duration" id="rp-duration">
          <option value="15">15 min</option><option value="60" selected>1 hour</option>
          <option value="360">6 hours</option><option value="1440">24 hours</option>
        </select>
        <button id="rp-live">Latest</button>
        <button id="rp-close" aria-label="Close replay">×</button>
      </div>
      <form class="rp-row">
        <label for="rp-end">End UTC</label>
        <input id="rp-end" type="datetime-local" step="1" required aria-label="End time in UTC">
        <button>Load</button>
      </form>
      <div role="status"></div>
      <div id="rp-body"></div>`;
    panel.hidden = false;
    $('strong').textContent = icao.toUpperCase();
    $('#rp-close').onclick = close;
    $('#rp-live').onclick = () => load(null);
    $('#rp-duration').onchange = () => load(end);
    $('form').onsubmit = event => {
      event.preventDefault();
      load($('#rp-end').value + 'Z');
    };

    async function load(until, updating = false) {
      stop();
      request?.abort();
      const controller = request = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 15000);
      end = until;
      const status = $('[role=status]');
      if (!updating) {
        if ($('#rp-play')) broadcast(null);
        layers.clearLayers();
        $('#rp-body').replaceChildren();
        status.textContent = 'Loading flight history…';
      }
      const params = new URLSearchParams({ minutes: $('#rp-duration').value });
      if (end) params.set('end', end);
      try {
        const response = await fetch('/api/tracks/' + encodeURIComponent(icao) + '?' + params,
          { signal: controller.signal, cache: 'no-store' });
        if (!response.ok) throw new Error();
        const data = await response.json();
        if (controller !== request) return;
        if (!updating || (document.activeElement !== $('#rp-end') && !$('#rp-end').dataset.edited)) {
          const input = $('#rp-end');
          input.value = new Date(Math.ceil(Date.parse(data.end) / 1000) * 1000).toISOString().slice(0, 19);
          delete input.dataset.edited;
          input.oninput = () => { input.dataset.edited = 'true'; };
        }
        layers.clearLayers();
        $('#rp-body').replaceChildren();
        status.textContent = data.partial ? 'Some history is unavailable. ' : '';
        if (data.points.length) {
          render(data, !updating);
        } else {
          if (updating) broadcast(null);
          status.textContent += 'No positions in this window. Try another time or a longer duration.';
        }
      } catch {
        if (controller !== request) return;
        status.textContent = updating ? 'Update failed · showing previous positions'
          : 'Could not load history. Check the time and try again.';
      } finally {
        clearTimeout(timeout);
      }
      if (!end && request === controller) {
        const update = () => load(null, true);
        refresh = setTimeout(() => {
          if (document.hidden) resume = update;
          else update();
        }, 15000);
      }
    }
    return load(end);
  };

  function render(data, fit) {
    const points = data.points.map(p => ({
      ...p, time: Date.parse(p.timestamp), pos: [p.latitude, p.longitude]
    }));
    const first = points[0].time;
    const last = points.at(-1).time;
    const duration = last - first;
    const fraction = time => duration ? (time - first) / duration : 1;
    const connected = (a, b) => b.time - a.time <= 180000 &&
      Math.abs(b.longitude - a.longitude) < 180;

    // Batch runs of the same colour rather than creating one Leaflet layer per sample.
    const paths = new Map();
    let run, previousColor;
    points.forEach((point, i) => {
      const previous = points[i - 1];
      const color = altitudeColor(point.altitude_ft);
      if (previous && connected(previous, point)) {
        if (!run || previousColor !== color) {
          run = [previous.pos];
          if (!paths.has(color)) paths.set(color, []);
          paths.get(color).push(run);
        }
        run.push(point.pos);
      } else {
        run = null;
        L.circleMarker(point.pos, { color, radius: 3, interactive: false }).addTo(layers);
      }
      previousColor = color;
    });
    for (const [color, segments] of paths) {
      L.polyline(segments, { color, weight: 4, opacity: .95, interactive: false }).addTo(layers);
    }

    $('#rp-body').innerHTML = `
      <div class="rp-scale" aria-label="Trail altitude in feet">
        <span>&lt;3k ft</span><span>3–10k</span><span>10–25k</span><span>25k+</span>
      </div>
      <div class="rp-plot">
        <div><output id="rp-alt"></output><svg aria-label="Altitude history"></svg></div>
        <div><output id="rp-speed"></output><svg aria-label="Ground speed history"></svg></div>
        <i></i>
      </div>
      <details id="rp-list" hidden><summary>Jump to detection</summary></details>
      <div class="rp-controls">
      <div class="rp-row rp-times"><span></span><output id="rp-time"></output><span></span></div>
      <div class="rp-row">
        <button id="rp-play">Play</button>
        <div class="rp-rail">
          <input type="range" min="0" step="1" aria-label="Replay timeline">
          <div id="rp-events"></div>
        </div>
        <select aria-label="Replay speed" id="rp-rate">
          <option>1×</option><option>5×</option><option selected>30×</option>
          <option>120×</option><option>600×</option>
        </select>
      </div></div>`;
    $('.rp-times span').textContent = clock(first);
    $('.rp-times span:last-child').textContent = clock(last);
    const play = $('#rp-play');
    const slider = $('.rp-rail input');
    slider.max = duration;
    slider.disabled = play.disabled = !duration;
    const cursor = L.circleMarker(points.at(-1).pos, {
      color: 'white', weight: 3, radius: 8, fillOpacity: 1, interactive: false
    }).addTo(layers);

    function chart(svg, key) {
      const values = points.map(p => p[key]).filter(Number.isFinite);
      if (!values.length) return;
      const low = Math.min(...values);
      const range = Math.max(...values) - low;
      let d = '';
      points.forEach((point, i) => {
        if (point[key] == null) return;
        const previous = points[i - 1];
        const join = previous && previous[key] != null && connected(previous, point);
        const x = fraction(point.time) * 500;
        const y = range ? 32 - 30 * (point[key] - low) / range : 17;
        d += (join ? 'L' : 'M') + x.toFixed(2) + ' ' + y.toFixed(2) + 'h0.1';
      });
      svg.setAttribute('viewBox', '0 0 500 34');
      svg.setAttribute('preserveAspectRatio', 'none');
      const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      path.setAttribute('d', d);
      svg.append(path);
    }
    chart($('.rp-plot svg'), 'altitude_ft');
    chart($('.rp-plot div:last-of-type svg'), 'ground_speed_kt');

    function seek(offset) {
      slider.value = offset;
      const time = first + Number(slider.value);
      broadcast(time);
      slider.setAttribute('aria-valuetext', clock(time) + ' UTC');
      $('.rp-plot i').style.left = fraction(time) * 100 + '%';
      let lo = 0, hi = points.length;
      while (lo + 1 < hi) {
        const mid = (lo + hi) >> 1;
        if (points[mid].time <= time) lo = mid;
        else hi = mid;
      }
      const a = points[lo], b = points[hi];
      const gap = time !== a.time && b && !connected(a, b);
      const ratio = b && !gap ? (time - a.time) / (b.time - a.time) : 0;
      const value = key => {
        if (gap || a[key] == null || (ratio && b[key] == null)) return null;
        return ratio ? a[key] + ratio * (b[key] - a[key]) : a[key];
      };
      const fmt = n => n == null ? '—' : Math.round(n).toLocaleString();
      $('#rp-alt').textContent = fmt(value('altitude_ft')) + ' ft';
      $('#rp-speed').textContent = fmt(value('ground_speed_kt')) + ' kt';
      $('#rp-time').textContent = clock(time) + (gap ? ' · gap' : ' UTC');
      if (gap) layers.removeLayer(cursor);
      else {
        if (!layers.hasLayer(cursor)) layers.addLayer(cursor);
        cursor.setLatLng([value('latitude'), value('longitude')]);
        cursor.setStyle({ fillColor: altitudeColor(value('altitude_ft')) }).bringToFront();
      }
    }

    function pause() {
      // Freeze a live snapshot as soon as the user interacts with playback.
      request?.abort();
      request = null;
      stop();
      play.textContent = 'Play';
    }
    play.onclick = () => {
      const playing = frame != null;
      pause();
      if (playing) return;
      if (Number(slider.value) === duration) seek(0);
      play.textContent = 'Pause';
      let previous = performance.now();
      function tick(now) {
        const delta = Math.max(0, now - previous) * parseInt($('#rp-rate').value, 10);
        previous = now;
        seek(Math.min(duration, Number(slider.value) + delta));
        if (Number(slider.value) >= duration) pause();
        else frame = requestAnimationFrame(tick);
      }
      frame = requestAnimationFrame(tick);
    };
    slider.oninput = () => { pause(); seek(Number(slider.value)); };
    $('.rp-plot').onclick = event => {
      const rect = event.currentTarget.getBoundingClientRect();
      pause();
      seek((event.clientX - rect.left) / rect.width * duration);
    };
    for (const event of data.detections) {
      const time = Date.parse(event.last_seen);
      const label = event.type.replaceAll('_', ' ') + ' · ' + clock(time) + ' UTC';
      if (time < first || time > last) continue;
      const jump = () => { pause(); seek(time - first); };
      const marker = document.createElement('button');
      marker.title = label;
      marker.setAttribute('aria-label', label);
      marker.style.left = fraction(time) * 100 + '%';
      marker.onclick = jump;
      $('#rp-events').append(marker);
      const list = $('#rp-list');
      list.hidden = false;
      const item = document.createElement('button');
      item.textContent = label;
      item.onclick = () => {
        jump();
        list.open = false;
        list.querySelector('summary').focus();
      };
      list.append(item);
      if (event.lat != null && event.lon != null) {
        const tooltip = document.createElement('span');
        tooltip.textContent = label;
        L.circleMarker([event.lat, event.lon], {
          radius: 6, color: '#482d08', fillColor: '#ffc35c', fillOpacity: 1, weight: 2
        }).bindTooltip(tooltip).on('click', jump).addTo(layers);
      }
    }
    seek(duration);
    if (fit) {
      map.fitBounds(points.map(p => p.pos), {
        maxZoom: 13, animate: false, paddingTopLeft: [32, 32],
        paddingBottomRight: [32, panel.offsetHeight + 32]
      });
    }
  }
})();
