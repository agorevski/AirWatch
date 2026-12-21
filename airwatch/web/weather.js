(() => {
  'use strict';

  const $ = id => document.getElementById('wx-' + id);
  const stamp = ms => new Date(ms).toISOString().slice(5, 16).replace('T', ' ') + ' UTC';
  const rad = Math.PI / 180;
  const day = 86400000;

  // NOAA fractional-year approximation. Use the solar date at the selected longitude.
  function sunlight(ms, lat, lon) {
    const date = new Date(ms + lon * day / 360);
    const year = date.getUTCFullYear();
    const midnight = Date.UTC(year, date.getUTCMonth(), date.getUTCDate());
    const start = Date.UTC(year, 0, 1);
    const angle = 2 * Math.PI * (midnight - start) / (Date.UTC(year + 1, 0, 1) - start);
    const c = n => Math.cos(n * angle), s = n => Math.sin(n * angle);
    const equation = 229.18 * (0.000075 + 0.001868*c(1) - 0.032077*s(1)
      - 0.014615*c(2) - 0.040849*s(2));
    const decl = 0.006918 - 0.399912*c(1) + 0.070257*s(1) - 0.006758*c(2)
      + 0.000907*s(2) - 0.002697*c(3) + 0.00148*s(3);
    const noon = midnight + (720 - 4*lon - equation) * 60000;
    const cosHour = (Math.cos(90.833*rad) - Math.sin(lat*rad)*Math.sin(decl))
      / (Math.cos(lat*rad)*Math.cos(decl));
    const half = Math.acos(Math.max(-1, Math.min(1, cosHour))) * day / (2*Math.PI);
    const light = Math.abs(ms - noon) <= half;
    const label = cosHour <= -1 ? 'Polar day' : cosHour >= 1 ? 'Polar night'
      : (light ? 'Day' : 'Night') + ' · Sunrise ' + stamp(noon-half) + ' · Sunset ' + stamp(noon+half);
    return {label, decl, sunLon: lon + (noon - ms) * 360 / day};
  }

  window.initWeather = map => {
    const root = document.getElementById('weather');
    root.innerHTML = `
      <div class="row"><h2>Aviation weather</h2><button id="wx-search">Use map center</button></div>
      <p id="wx-location"></p>
      <label><input type="checkbox" id="wx-night"> Shade night on map</label>
      <p id="wx-sun"></p>
      <h2>Precipitation</h2>
      <label><input type="checkbox" id="wx-radar"> Radar overlay</label>
      <div class="row">
        <input type="range" min="0" max="0" value="0" id="wx-frame" aria-label="Radar time" disabled>
        <button id="wx-latest" disabled>Latest</button>
      </div>
      <p id="wx-time" role="status"></p>
      <p>Radar by <a href="https://www.rainviewer.com/">RainViewer</a> · Coverage varies.
        Replay follows available frames only.</p>
      <h2>Nearby airports · Live</h2>
      <label><input type="checkbox" id="wx-airports" checked> Show reporting stations</label>
      <p id="wx-status" role="status">Loading observations…</p>
      <div id="wx-list"></div>
      <p>METAR and TAF via <a href="https://aviationweather.gov/">NOAA Aviation Weather Center</a>.
      Current reports, even during replay. Not for flight planning.</p>`;

    const airports = L.layerGroup().addTo(map);
    let lat, lon, frames = [], replay = null, manual = null, active = false;
    let tiles, path, tileError, shadow, lastMinute, controller, refreshAt = 0;

    function drawSun(force = false) {
      const ms = replay ?? Date.now();
      const minute = Math.floor(ms / 60000);
      if (!force && minute === lastMinute) return;
      lastMinute = minute;
      const {label, decl, sunLon} = sunlight(ms, lat, lon);
      $('sun').textContent = (replay === null ? '' : 'Replay · ') + label;
      shadow?.remove();
      if (!$('night').checked) return;
      const pole = decl >= 0 ? -86 : 86;
      const points = [[pole, -540]];
      for (let x = -540; x <= 540; x++) {
        const y = Math.atan(-Math.cos((x - sunLon)*rad) / (Math.tan(decl) || 1e-9)) / rad;
        points.push([y, x]);
      }
      points.push([pole, 540]);
      shadow = L.polygon(points, {
        interactive: false, stroke: false, fillColor: '#061534', fillOpacity: 0.36,
      }).addTo(map).bringToBack();
    }

    function drawRadar() {
      let frame = frames.find(f => f.time === manual) ?? frames.at(-1);
      if (replay !== null) {
        frame = frames.filter(f => f.time * 1000 <= replay).at(-1);
        if (frame && replay - frame.time * 1000 >= 600000) frame = null;
      }
      $('frame').disabled = $('latest').disabled = replay !== null || !frames.length;
      $('frame').max = Math.max(0, frames.length - 1);
      $('frame').value = Math.max(0, frames.indexOf(frame));
      const next = $('radar').checked ? frame?.path : undefined;
      if (path !== next) tileError = false;
      const prefix = tileError ? 'Radar tiles unavailable · ' : replay !== null ? 'Replay · ' : '';
      $('time').textContent = frame ? prefix + stamp(frame.time * 1000)
        : frames.length ? 'No radar frame for this replay time.' : 'Radar unavailable.';
      if (path === next) return;
      tiles?.remove();
      path = next;
      if (!path) return;
      tiles = L.tileLayer('https://tilecache.rainviewer.com' + path + '/256/{z}/{x}/{y}/2/1_1.png', {
        opacity: 0.65, maxNativeZoom: 7, maxZoom: 22, zIndex: 250,
        attribution: 'Radar © <a href="https://www.rainviewer.com/">RainViewer</a>',
      }).on('tileerror', () => {
        if (path === next) {
          tileError = true;
          drawRadar();
        }
      }).addTo(map);
    }

    function node(tag, label) {
      const el = document.createElement(tag);
      el.textContent = label;
      return el;
    }

    function showStations(stations) {
      airports.clearLayers();
      $('list').replaceChildren();
      $('status').textContent = !stations ? 'Weather service unavailable. Retrying automatically.'
        : stations.length ? 'Nearest reports within 60 mi · Distances approximate'
        : 'No reporting stations within 60 mi.';
      for (const station of stations || []) {
        const {icaoId, name, fltCat, wdir, wspd, wgst, visib, obsTime, miles} = station;
        const title = [icaoId, fltCat, miles + ' mi'].filter(Boolean).join(' · ');
        const dir = typeof wdir === 'number' ? wdir + '°' : wdir ?? '—';
        const wind = wspd == null ? '—' : wspd === 0 ? 'Calm'
          : dir + ' ' + wspd + (wgst != null ? ' G' + wgst : '') + ' kt';
        const report = document.createElement('div');
        report.append(node('strong', name || icaoId), node('p', stamp(obsTime * 1000)),
          node('p', 'Wind ' + wind + ' · Visibility ' + (visib != null ? visib + ' SM' : '—')),
          node('p', 'Clouds ' + (station.layers || station.cover || '—')));
        const position = [station.lat, station.lon];
        const marker = L.circleMarker(position, {radius: 7, color: '#005d68', weight: 2,
          fillColor: '#9df8fa', fillOpacity: 0.95}).bindTooltip(node('span', title))
          .bindPopup(report.cloneNode(true)).addTo(airports);
        const locate = node('button', 'Locate ' + icaoId);
        locate.onclick = () => {
          $('airports').checked = true;
          airports.addTo(map);
          map.panTo(position);
          marker.openPopup();
        };
        const card = document.createElement('details');
        card.open = !$('list').childElementCount;
        card.append(node('summary', title), report, locate,
          node('p', 'METAR · ' + (station.rawOb || 'Unavailable')),
          node('p', 'TAF · ' + (station.rawTaf || 'Unavailable')));
        $('list').append(card);
      }
    }

    async function load() {
      active = true;
      refreshAt = Date.now() + 300000;
      controller?.abort();
      const request = controller = new AbortController();
      const timer = setTimeout(() => request.abort(), 18000);
      $('location').textContent = 'Center · ' + lat + ', ' + lon;
      drawSun(true);
      let result;
      try {
        const response = await fetch('/api/weather?lat=' + lat + '&lon=' + lon, {signal: request.signal});
        if (response.ok) result = await response.json();
      } catch {
        // Keep local sunlight calculations available offline.
      } finally {
        clearTimeout(timer);
      }
      if (controller !== request) return;
      if (!result?.stations || !result?.frames) refreshAt = Date.now() + 60000;
      showStations(result?.stations);
      frames = result?.frames || [];
      drawRadar();
    }

    function center(point) {
      lat = Number(point.lat.toFixed(3));
      lon = Number(point.lng.toFixed(3));
    }
    center(map.getCenter().wrap());
    $('search').onclick = () => {
      center(map.getCenter().wrap());
      showStations([]);
      $('status').textContent = 'Loading observations…';
      load();
    };
    $('night').onchange = () => drawSun(true);
    $('airports').onchange = () => $('airports').checked ? airports.addTo(map) : airports.remove();
    $('radar').onchange = drawRadar;
    $('frame').oninput = () => {
      manual = frames[Number($('frame').value)].time;
      $('radar').checked = true;
      drawRadar();
    };
    $('latest').onclick = () => { manual = null; drawRadar(); };
    document.addEventListener('airwatch:replay', event => {
      replay = event.detail;
      if (active) {
        drawSun();
        drawRadar();
      }
    });
    new MutationObserver(() => {
      if (!root.hidden && Date.now() >= refreshAt) load();
    }).observe(root, {attributes: true, attributeFilter: ['hidden']});
    window.updateWeather = data => {
      if (!active) {
        const home = data.geofences?.[0]?.center;
        center(home ? L.latLng(home.lat, home.lon) : map.getCenter().wrap());
        if (!root.hidden) load();
      } else {
        drawSun();
        if (Date.now() >= refreshAt) load();
      }
    };
  };
})();
