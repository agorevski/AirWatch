(() => {
  'use strict';

  const $ = id => document.getElementById(id);
  const {position} = window.airwatchFeed;
  let refreshMs = 5000;
  let lastSuccessfulUpdate = null;
  let snapshot;
  let receivedAt;

  function element(tag, value, className) {
    const node = document.createElement(tag);
    node.textContent = value ?? '';
    if (className) node.className = className;
    return node;
  }

  function action(label, callback) {
    const button = element('button', label);
    button.onclick = callback;
    return button;
  }

  function storageUnavailable() {
    $('storage').textContent = 'Browser storage unavailable. Changes last until reload.';
  }

  const storageKey = 'airwatch.dashboard.v1';
  let prefs = {};
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey));
    if (saved && typeof saved === 'object' && !Array.isArray(saved)) prefs = saved;
  } catch {
    storageUnavailable();
  }

  function save() {
    try {
      localStorage.setItem(storageKey, JSON.stringify(prefs));
    } catch {
      storageUnavailable();
    }
  }

  const systemDark = matchMedia('(prefers-color-scheme: dark)');
  const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)');
  function theme() {
    document.documentElement.dataset.theme = $('theme').value === 'auto'
      ? (systemDark.matches ? 'dark' : 'light') : $('theme').value;
  }
  systemDark.addEventListener('change', theme);
  $('theme').value = ['light', 'dark'].includes(prefs.theme) ? prefs.theme : 'auto';
  theme();
  $('guide').open = prefs.guide !== false;
  $('guide').ontoggle = () => { prefs.guide = $('guide').open; save(); };
  $('labels').checked = !!prefs.labels;
  $('estimate').checked = prefs.estimate !== false;
  $('sounds').checked = !!prefs.sounds;
  $('shortcuts').checked = prefs.shortcuts !== false;
  const filters = ['kind', 'altitude', 'speed'];
  for (const id of filters) {
    $(id).value = prefs[id] || '';
    if ($(id).selectedIndex < 0) $(id).selectedIndex = 0;
  }
  $('panel').hidden = !!prefs.collapsed;
  $('toggle').setAttribute('aria-expanded', !$('panel').hidden);

  const map = L.map('map').setView([47.6, -122.3], 10);
  const baseTileLayer = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 18,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
  }).addTo(map);
  new ResizeObserver(() => map.invalidateSize()).observe($('map'));
  const geofenceLayer = L.featureGroup().addTo(map);
  const markers = new Map();
  const credit = 'Aircraft: <a href="https://adsb.fi/">adsb.fi</a>';
  let fenceKey;
  let fitted = false;

  function fit() {
    const bounds = geofenceLayer.getBounds();
    if (!bounds.isValid()) markers.forEach(m => bounds.extend(m.getLatLng()));
    if (bounds.isValid()) {
      map.fitBounds(bounds, {padding: [24, 24], maxZoom: 13, animate: false});
      fitted = true;
    }
  }
  $('fit').onclick = fit;

  function panel(open, persist = true) {
    $('panel').hidden = !open;
    $('toggle').setAttribute('aria-expanded', open);
    map.invalidateSize();
    if (persist) {
      prefs.collapsed = !open;
      save();
    }
  }
  $('toggle').onclick = () => panel($('panel').hidden);
  const tabs = [...document.querySelectorAll('#panel nav button')];
  function showTrack(icao, end) {
    window.leaveRadar();
    if (map.getContainer().clientHeight < 500) panel(false, false);
    window.showTrack(icao, end);
  }
  for (const tab of tabs) {
    tab.onclick = () => {
      panel(true);
      for (const other of tabs) {
        other.setAttribute('aria-pressed', other === tab);
        $(other.getAttribute('aria-controls')).hidden = other !== tab;
      }
    };
  }
  document.addEventListener('keydown', event => {
    if (!$('shortcuts').checked || event.altKey || event.ctrlKey || event.metaKey ||
        event.defaultPrevented || event.repeat || event.target.isContentEditable ||
        event.target.closest('input, textarea, select, [role="slider"]')) return;
    const key = event.key.toLowerCase();
    if (key === '/') {
      event.preventDefault();
      tabs[1].click();
      $('search').focus();
    } else if (key === 'b') $('toggle').click();
    else if (key === 'f') fit();
    else if (/^[1-6]$/.test(key)) tabs[Number(key) - 1]?.click();
    else if (key === 'escape' && !document.querySelector('.leaflet-popup')) panel(false);
  });

  function drawGeofences(geofences) {
    const key = JSON.stringify(geofences);
    if (fenceKey === key) return;
    fenceKey = key;
    geofenceLayer.clearLayers();
    $('fence').replaceChildren(new Option('All areas', ''));
    const style = {color: '#2386c8', weight: 2, fillOpacity: .07, dashArray: '6 5'};
    for (const gf of geofences) {
      const layer = gf.kind === 'radius'
        ? L.circle([gf.center.lat, gf.center.lon], {...style, radius: gf.radius_miles * 1609.34})
        : L.polygon(gf.polygon, style);
      layer.addTo(geofenceLayer).bindTooltip(element('span', gf.name));
      $('fence').add(new Option(gf.name, gf.name));
    }
    $('fence').value = prefs.fence || '';
    if ($('fence').selectedIndex < 0) $('fence').selectedIndex = 0;
  }

  const silhouettes = {
    Jet: 'M16 1Q19 3 19 12L31 20V23L19 19V26L23 29V31L16 29L9 31V29L13 26V19L1 23V20L13 12Q13 3 16 1Z',
    Helicopter: 'M13 7Q16 1 19 7L21 10L28 3L30 5L22 14L30 22L28 24L20 17L18 20V27H22V30H10V27H14V20L12 17L4 24L2 22L10 14L2 5L4 3L11 10Z',
    Propeller: 'M10 2H22V5H19V9L31 10V15H19L18 25L23 26V29H9V26L14 25L13 15H1V10L13 9V5H10Z',
    Other: 'M16 2L29 29L16 22L3 29Z'
  };
  function kind(ac) {
    const type = (ac.aircraft_type || '').toUpperCase();
    if (/^(H60|H64|H1[346]|EC|AS3|AS5|B0|B4[01]|R[246][246]|S76|S92|UH|A1[039]|MD5)/.test(type)) return 'Helicopter';
    if (/^(A[23]|B7|E[127]|CRJ|LJ|C[567]|GLF|FA[0-9]|F1[568])/.test(type)) return 'Jet';
    if (/^(C[12]|BE|PC|PA|SR|DH|AT|DA|TBM)/.test(type)) return 'Propeller';
    return 'Other';
  }

  const label = ac => ac.callsign || ac.registration || ac.icao;
  const fmt = (v, units) => v == null ? '—' : Math.round(v).toLocaleString() + units;
  const metrics = ac => [fmt(ac.altitude_ft, ' ft'), fmt(ac.ground_speed_kt, ' kt'),
    fmt(ac.heading, '°')].join(' · ');
  const observed = iso => new Date(iso).toLocaleTimeString();
  function age(iso) {
    // Use server time at receipt to tolerate a skewed client clock.
    return Math.max(0, Math.floor((lastSuccessfulUpdate.getTime() - Date.parse(iso)
      + performance.now() - receivedAt) / 1000));
  }
  const elapsed = seconds => seconds < 60 ? seconds + 's' : Math.floor(seconds / 60) + 'm';

  function estimating() {
    return snapshot?.mode === 'live' && snapshot.feed_status === 'live' &&
      !$('health').dataset.disconnected && $('estimate').checked;
  }

  function animatePositions() {
    if (!snapshot || document.hidden) return;
    const now = estimating() ? lastSuccessfulUpdate.getTime() + performance.now() - receivedAt : null;
    const positions = new Map();
    for (const [icao, marker] of markers) {
      const ac = marker.fix;
      const point = now === null ? ac : window.projectFix(ac, now);
      const estimated = point !== ac;
      if (estimated) positions.set(icao, point);
      if (estimated || marker.estimated) {
        cancelAnimationFrame(marker.frame);
        marker.setLatLng([point.lat, point.lon]);
      }
      if (marker.estimated !== estimated) {
        marker.estimated = estimated;
        marker.getElement().classList.toggle('estimated', estimated);
        marker.estimateLabel.hidden = !estimated;
      }
    }
    window.positionRadar(positions);
  }

  function move(marker, ac) {
    const from = marker.getLatLng();
    const target = [ac.lat, ac.lon];
    if (marker.target?.equals(target)) return;
    marker.target = L.latLng(target);
    cancelAnimationFrame(marker.frame);
    if (reduceMotion.matches || Math.abs(from.lng - ac.lon) > 180 ||
        map.latLngToContainerPoint(from).distanceTo(map.latLngToContainerPoint(target)) > 300) {
      marker.setLatLng(target);
      return;
    }
    const start = performance.now();
    function step(now) {
      const t = Math.min(1, Math.max(0, now - start) / Math.min(refreshMs * .8, 1800));
      marker.setLatLng([from.lat + (ac.lat - from.lat) * t, from.lng + (ac.lon - from.lng) * t]);
      if (t < 1) marker.frame = requestAnimationFrame(step);
    }
    marker.frame = requestAnimationFrame(step);
  }

  function select(icao) {
    const marker = markers.get(icao);
    showTrack(icao, null);
    if (marker) {
      map.setView(marker.getLatLng(), Math.max(11, map.getZoom()), {animate: false});
      marker.openPopup();
    }
  }

  function updateMarker(ac, detected) {
    let marker = markers.get(ac.icao);
    const category = kind(ac);
    if (!marker) {
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      svg.setAttribute('viewBox', '0 0 32 32');
      svg.append(document.createElementNS(svg.namespaceURI, 'path'));
      const icon = L.divIcon({className: 'plane', html: svg, iconSize: [32, 32], popupAnchor: [0, -14]});
      marker = L.marker([ac.lat, ac.lon], {icon, riseOnHover: true}).addTo(map);
      marker.target = marker.getLatLng();
      marker.popupBody = element('div');
      marker.estimateLabel = element('div', 'Estimated position · constant speed and track', 'meta');
      marker.estimateLabel.hidden = true;
      marker.bindPopup(marker.popupBody, {maxWidth: 235});
      marker.on('click keypress', event => {
        if (event.type === 'click' || event.originalEvent.key === 'Enter') select(ac.icao);
      });
      markers.set(ac.icao, marker);
    } else {
      move(marker, ac);
    }
    marker.fix = ac;
    const icon = marker.getElement();
    icon.querySelector('path').setAttribute('d', silhouettes[category]);
    icon.firstChild.style.transform = 'rotate(' + (ac.heading ?? 0) + 'deg)';
    icon.setAttribute('aria-label', label(ac) + ', ' + category);
    icon.classList.toggle('inside', !!ac.geofences.length);
    icon.classList.toggle('detected', detected);
    icon.classList.toggle('old', ac.ingested_at == null || age(ac.timestamp) > 60);
    if (marker.getTooltip()?.options.permanent !== $('labels').checked) {
      marker.unbindTooltip().bindTooltip(element('span'), {direction: 'top', permanent: $('labels').checked});
    }
    marker.getTooltip().getContent().textContent = label(ac);
    marker.popupBody.replaceChildren(
      element('strong', label(ac)),
      marker.estimateLabel,
      element('div', 'ICAO: ' + ac.icao + ' · Reg: ' + (ac.registration || '—')),
      element('div', category + ' · Type: ' + (ac.aircraft_type || '—')),
      element('div', metrics(ac)),
      element('div', ac.geofences.join(', ') || 'Outside geofences'),
      element('div', ac.ingested_at == null
        ? 'Position age unknown · Received ' + observed(ac.timestamp)
        : 'Seen ' + observed(ac.timestamp), 'meta'),
      action('Profile', () => window.showProfile(ac.icao))
    );
    if (marker.isPopupOpen()) marker.getPopup().update();
  }

  const flightRows = new Map();
  function drawAircraft() {
    if (!snapshot) return;
    const query = $('search').value.trim().toLowerCase();
    const area = $('fence').value;
    const category = $('kind').value;
    const altitude = $('altitude').value;
    const speed = $('speed').value;
    const detected = new Set(snapshot.detections.map(d => d.icao));
    const visible = new Set();
    const filtered = [];
    for (const ac of snapshot.aircraft) {
      const ft = ac.altitude_ft, kt = ac.ground_speed_kt;
      if (altitude && (!Number.isFinite(ft) ||
          altitude !== (ft < 5000 ? 'low' : ft < 20000 ? 'mid' : 'high'))) continue;
      if (speed && (!Number.isFinite(kt) ||
          speed !== (kt < 100 ? 'slow' : kt < 250 ? 'cruise' : 'fast'))) continue;
      if (area && !ac.geofences.includes(area) || category && category !== kind(ac) ||
          ![ac.callsign, ac.icao, ac.registration, ac.aircraft_type].join(' ').toLowerCase().includes(query)) continue;
      visible.add(ac.icao);
      filtered.push(ac);
      updateMarker(ac, detected.has(ac.icao));
      if (!flightRows.has(ac.icao)) {
        const row = action('', () => select(ac.icao));
        $('flights').append(row);
        flightRows.set(ac.icao, row);
      }
      flightRows.get(ac.icao).replaceChildren(
        element('strong', label(ac) + ' · ' + (ac.aircraft_type || kind(ac))),
        element('span', ac.icao + ' · ' + metrics(ac), 'meta'),
        element('span', (ac.geofences.join(', ') || 'Outside geofences') +
          (ac.ingested_at == null ? ' · Position age unknown · Received ' : ' · Seen ') +
          elapsed(age(ac.timestamp)) + ' ago', 'meta')
      );
    }
    for (const [icao, marker] of markers) {
      if (visible.has(icao)) continue;
      cancelAnimationFrame(marker.frame);
      marker.remove();
      markers.delete(icao);
      flightRows.get(icao).remove();
      flightRows.delete(icao);
    }
    const count = visible.size === snapshot.aircraft.length ? visible.size : visible.size + '/' + snapshot.aircraft.length;
    $('ac-count').textContent = count;
    $('results').textContent = count + ' shown on map';
    window.updateRadar({...snapshot, aircraft: filtered});
    animatePositions();
  }
  $('search').oninput = drawAircraft;
  $('reset').onclick = () => {
    $('search').value = '';
    for (const id of [...filters, 'fence']) $(id).value = prefs[id] = '';
    save();
    drawAircraft();
  };

  let audio;
  function enableAudio() {
    try {
      audio ??= new AudioContext();
      audio.resume().catch(() => { $('sound-status').textContent = 'Audio blocked by browser.'; });
      $('sound-status').textContent = '';
    } catch {
      $('sound-status').textContent = 'Audio unavailable in this browser.';
    }
  }
  if ($('sounds').checked) {
    $('sound-status').textContent = 'Interact with the page to activate audio.';
    document.addEventListener('click', () => { if ($('sounds').checked) enableAudio(); }, {once: true});
  }
  function chime() {
    if (!$('sounds').checked || audio?.state !== 'running') return;
    const tone = audio.createOscillator();
    const gain = audio.createGain();
    gain.gain.setValueAtTime(.08, audio.currentTime);
    gain.gain.exponentialRampToValueAtTime(.001, audio.currentTime + .3);
    tone.frequency.value = 740;
    tone.connect(gain).connect(audio.destination);
    tone.start();
    tone.stop(audio.currentTime + .31);
  }
  for (const id of [...filters, 'fence', 'theme', 'sounds', 'labels', 'shortcuts', 'estimate']) {
    $(id).onchange = () => {
      prefs[id] = $(id).type === 'checkbox' ? $(id).checked : $(id).value;
      save();
      if (id === 'theme') theme();
      if (id === 'estimate') animatePositions();
      if (id === 'sounds' && prefs.sounds) enableAudio();
      if ([...filters, 'fence', 'labels'].includes(id)) drawAircraft();
    };
  }

  const cards = new Map();
  const detectionKey = d => JSON.stringify([d.icao, d.type, d.geofence, d.last_seen]);
  function card(d, key) {
    const item = element('article', '', 'det');
    const heading = element('div', '', 'row');
    heading.append(element('h3', d.type.replaceAll('_', ' ')), element('span', d.confidence + '%', 'score'));
    const details = element('details');
    details.append(element('summary', 'Details & feedback'), element('strong', d.title),
      element('p', d.summary || 'No additional details available.'),
      element('p', 'ICAO: ' + d.icao + ' · ' + new Date(d.last_seen).toLocaleString(), 'meta'));
    if (position(d.lat, d.lon)) details.append(element('p', d.lat.toFixed(4) + ', ' + d.lon.toFixed(4), 'meta'));
    const controls = element('div', '', 'row');
    const locate = action('Locate', () => {
      window.leaveRadar();
      if (position(d.lat, d.lon)) {
        map.setView([d.lat, d.lon], Math.max(11, map.getZoom()), {animate: false});
        L.popup({maxWidth: 220}).setLatLng([d.lat, d.lon])
          .setContent(element('strong', label(d) + ' · ' + observed(d.last_seen))).openOn(map);
      } else {
        $('reset').click();
        select(d.icao);
      }
    });
    controls.append(locate, action('Replay', () => showTrack(d.icao, d.last_seen)),
      action('Profile', () => window.showProfile(d.icao)));
    const feedback = element('div', '', 'row');
    function displayVote() {
      for (const button of feedback.children) {
        button.setAttribute('aria-pressed', prefs.feedback?.[key] === button.textContent);
      }
    }
    for (const vote of ['Useful', 'False positive']) {
      feedback.append(action(vote, () => {
        const votes = {...prefs.feedback};
        if (votes[key] === vote) delete votes[key];
        else votes[key] = vote;
        prefs.feedback = Object.fromEntries(Object.entries(votes).slice(-200));
        save();
        displayVote();
      }));
    }
    displayVote();
    details.append(element('p', 'Your feedback · stored locally', 'meta'), feedback);
    item.append(heading, element('p', label(d) + ' · ' + (d.geofence || 'No geofence') +
      ' · ' + observed(d.last_seen), 'meta'), controls, details);
    return item;
  }

  function drawDetections(detections) {
    const keys = new Set(detections.map(detectionKey));
    for (const [key, item] of cards) {
      if (!keys.has(key)) {
        item.remove();
        cards.delete(key);
      }
    }
    if (!keys.size) {
      $('dets').textContent = 'No recent detections. Select Traffic to explore flights.';
    } else {
      if (!cards.size) $('dets').replaceChildren();
      let added = false;
      for (const d of [...detections].reverse()) {
        const key = detectionKey(d);
        if (cards.has(key)) continue;
        const item = card(d, key);
        cards.set(key, item);
        $('dets').prepend(item);
        added = true;
      }
      if (added && snapshot) {
        chime();
        document.dispatchEvent(new Event('airwatch:detection'));
      }
    }
    $('det-count').textContent = keys.size;
  }

  function freshness() {
    if (!snapshot || $('health').dataset.disconnected) return;
    $('updated').textContent = snapshot.last_poll ? elapsed(age(snapshot.last_poll)) + ' ago' : 'No polls yet';
  }

  function render(data) {
    refreshMs = Math.max(1000, data.refresh_seconds * 1000);
    drawGeofences(data.geofences);
    drawDetections(data.detections);
    lastSuccessfulUpdate = new Date(data.now);
    receivedAt = performance.now();
    if (data.adsb_fi && !snapshot?.adsb_fi) map.attributionControl.addAttribution(credit);
    snapshot = data;
    delete $('health').dataset.disconnected;
    drawAircraft();
    if (!fitted) fit();
    $('mode').hidden = false;
    $('mode').textContent = data.mode;
    $('mode').classList.toggle('live', data.mode === 'live');
    $('guide').hidden = data.mode !== 'simulation';
    $('health').dataset.feed = data.feed_status;
    $('health').textContent = data.feed_status === 'live' ? 'Healthy' : data.feed_status;
    $('feed').textContent = 'Source: ' + (data.active_source || '—') + ' · ' +
      data.geofences.length + ' geofences · Poll every ' + data.poll_seconds + 's · Refresh every ' +
      data.refresh_seconds + 's · Last poll: ' + (data.last_poll ? new Date(data.last_poll).toLocaleString() : 'none') +
      ' · Poll latency: ' + fmt(data.poll_latency_ms, ' ms') +
      ' · Availability: ' + (data.availability_pct == null ? '—' : data.availability_pct.toFixed(1) + '%');
    freshness();
    window.updateSky(data);
    window.updateWeather(data);
  }

  function disconnected(status) {
    $('health').dataset.feed = 'error';
    $('health').dataset.disconnected = 'true';
    animatePositions();
    $('health').textContent = 'Offline';
    const last = lastSuccessfulUpdate
      ? `; last update ${lastSuccessfulUpdate.toLocaleTimeString()}` : '';
    $('updated').textContent = status + last + ' — retrying…';
  }

  window.initReplay(map);
  window.initInsights(map);
  window.initSky(map);
  window.initWeather(map);
  window.initRadar(map, baseTileLayer);
  let lastFrame = 0;
  function animate(now) {
    if (now - lastFrame >= (reduceMotion.matches ? 1000 : 150)) {
      lastFrame = now;
      if (estimating()) animatePositions();
    }
    requestAnimationFrame(animate);
  }
  requestAnimationFrame(animate);
  setInterval(freshness, 1000);
  window.airwatchFeed.start(render, disconnected);
})();
