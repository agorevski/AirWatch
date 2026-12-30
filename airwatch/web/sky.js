(() => {
  'use strict';

  const byId = id => document.getElementById(id);
  const address = id => '/api/sky/' + encodeURIComponent(id);
  const display = (n, unit) => n == null ? '—' : Math.round(n).toLocaleString() + unit;
  const iso = seconds => new Date(Math.ceil(seconds * 1000)).toISOString();
  const clock = date => new Date(date).toISOString().slice(0, 19).replace('T', ' ');
  let map, root, tab, request, profile, following, reference;
  let state = {aircraft: [], geofences: []};
  let saved = new Map(), storageOK = true;
  let query = '', offset = 0;

  function node(tag, value, className) {
    const el = document.createElement(tag);
    if (value != null) el.textContent = value;
    if (className) el.className = className;
    return el;
  }

  function button(label, action) {
    const el = node('button', label);
    el.type = 'button';
    el.onclick = action;
    return el;
  }

  function pair(label, value) {
    const row = node('div', null, 'row');
    row.append(node('span', label), node('strong', value ?? '—'));
    return row;
  }

  function storageKey() {
    return 'airwatch.sky.v1.' + (state.mode || 'live');
  }

  function loadSaved() {
    try {
      saved = new Map(JSON.parse(localStorage.getItem(storageKey()) || '[]'));
      storageOK = true;
    } catch {
      saved = new Map();
      storageOK = false;
    }
  }

  function save() {
    const note = byId('sky-note').value;
    const favorite = byId('sky-favorite').getAttribute('aria-pressed') === 'true';
    if (favorite || note) saved.set(profile, {favorite, note});
    else saved.delete(profile);
    try {
      localStorage.setItem(storageKey(), JSON.stringify([...saved]));
      storageOK = true;
    } catch {
      storageOK = false;
    }
    storageStatus();
  }

  function storageStatus() {
    byId('sky-storage').textContent = storageOK
      ? 'Favorites and notes stay in this browser.'
      : 'Browser storage unavailable. Changes last only until reload.';
  }

  async function load(url, target, render) {
    request?.abort();
    const controller = request = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15000);
    target.textContent = 'Loading…';
    try {
      const response = await fetch(url, {signal: controller.signal, cache: 'no-store'});
      if (!response.ok) throw new Error();
      const result = await response.json();
      if (request !== controller) return;
      target.replaceChildren();
      render(result);
    } catch {
      if (request !== controller) return;
      target.replaceChildren(node('p', 'History unavailable.'),
        button('Retry', () => load(url, target, render)));
    } finally {
      clearTimeout(timeout);
    }
  }

  function replay(end) {
    stopFollow();
    window.leaveRadar?.();
    if (map.getContainer().clientHeight < 500 && !byId('panel').hidden) byId('toggle').click();
    window.showTrack(profile, end == null ? null : iso(end));
  }

  function stopFollow() {
    following = null;
    if (profile) updateLive();
  }

  function locationText(ac) {
    const origin = state.geofences.find(f => f.center);
    const {lat, lon} = origin?.center || reference;
    const nm = map.distance([lat, lon], [ac.lat, ac.lon]) / 1852;
    const rad = Math.PI / 180;
    const delta = (ac.lon - lon) * rad;
    const y = Math.sin(delta) * Math.cos(ac.lat * rad);
    const x = Math.cos(lat * rad) * Math.sin(ac.lat * rad)
      - Math.sin(lat * rad) * Math.cos(ac.lat * rad) * Math.cos(delta);
    const bearing = (Math.round(Math.atan2(y, x) / rad) + 360) % 360;
    return nm.toFixed(1) + ' NM' + (nm ? ' · ' + bearing + '° true' : '')
      + ' from ' + (origin?.name || 'initial map center');
  }

  function updateLive() {
    const ac = state.aircraft.find(a => a.icao === profile);
    const follow = byId('sky-follow');
    if (!ac || state.feed_status !== 'live' || !byId('replay')?.hidden || map.getContainer().inert) following = null;
    follow.disabled = !ac || state.feed_status !== 'live';
    follow.setAttribute('aria-pressed', !!following);
    follow.textContent = following ? 'Stop following' : 'Follow';
    const live = byId('sky-live');
    if (!ac) {
      live.textContent = 'Not in current traffic.';
      return;
    }
    if (following) map.panTo([ac.lat, ac.lon], {animate: false});
    live.replaceChildren(
      node('strong', [ac.callsign, ac.registration, ac.aircraft_type].filter(Boolean).join(' · ')),
      node('p', locationText(ac)),
      pair('Altitude', display(ac.altitude_ft, ' ft')),
      pair('Ground speed', display(ac.ground_speed_kt, ' kt')),
      pair('Heading', display(ac.heading, '°')),
      pair('Vertical rate', display(ac.vertical_rate, ' ft/min')),
      pair('Position', ac.lat.toFixed(4) + ', ' + ac.lon.toFixed(4)),
      pair('Inside', ac.geofences?.join(', ') || '—'),
      pair('Feed', (ac.source || 'Unknown') + ' · ' + state.feed_status),
      pair(ac.ingested_at || state.mode === 'simulation' ? 'Observed UTC' : 'Received UTC (fix age unknown)', clock(ac.timestamp))
    );
    if (ac.ingested_at) live.append(pair('Received UTC', clock(ac.ingested_at)));
  }

  function details(data) {
    const box = byId('sky-details');
    if (data.photo) {
      const figure = node('figure');
      const photo = node('img');
      photo.alt = data.registration || profile.toUpperCase();
      photo.onerror = () => figure.remove();
      photo.src = address(profile) + '/photo';
      figure.append(photo, node('figcaption', data.photo.credit + ' · ' + data.photo.license));
      box.append(figure);
    }
    box.append(pair('Registration', data.registration), pair('Model / type', data.model),
      pair('Last callsign', data.callsign));
    if (data.manufacturer) box.append(pair('Manufacturer', data.manufacturer));
    const year = Number(data.year);
    const current = new Date().getUTCFullYear();
    if (Number.isInteger(year) && year >= 1903 && year <= current) {
      box.append(pair('Built', year + ' · about ' + (current - year) + ' years old'));
    }
    for (const key of ['country', 'operator']) {
      const label = key === 'country' ? 'Registration country' : 'Operator';
      box.append(pair(label + (data.inferred.includes(key) ? ' (estimated)' : ''), data[key]));
    }
    if (data.categories.length) box.append(pair('Possible roles', data.categories.join(', ')));
    const t = data.totals;
    if (data.partial) box.append(node('p', 'Some profile data is unavailable.'));
    if (!t?.days) {
      box.append(node('p', t ? 'No retained observations.' : 'No archived history available.'));
      return;
    }
    box.append(node('h2', 'Observation history · UTC'), pair('First seen', clock(iso(t.first_seen))),
      pair('Last seen', clock(iso(t.last_seen))), pair('Days seen', t.days),
      pair('Observations', t.samples.toLocaleString()), pair('Lowest', display(t.low, ' ft')),
      pair('Highest', display(t.high, ' ft')), pair('Fastest', display(t.speed, ' kt')));
    if (data.detections.length) box.append(node('h2', 'Recent detections · UTC'));
    for (const event of data.detections) {
      box.append(button(clock(iso(event.last_seen)) + ' · ' + event.detection_type + ' · '
        + event.confidence + '%', () => replay(event.last_seen)));
    }
    box.append(node('h2', 'Replay recent days'), node('p', 'Last observed hour for each UTC day.'));
    for (const day of data.daily) {
      box.append(button(day.day + ' · ' + day.samples.toLocaleString() + ' observations',
        () => replay(day.last_seen)));
    }
  }

  window.showProfile = icao => {
    if (!root || !icao) return;
    profile = icao.toLowerCase();
    if (root.hidden || byId('panel').hidden) tab.click();
    following = null;
    const center = map.getCenter();
    reference = {lat: center.lat, lon: center.lng};
    root.innerHTML = `
      <div class="row"><button id="sky-back">‹ Collection</button><h2></h2></div>
      <div class="sky-actions"><button id="sky-favorite">★ Favorite</button>
        <button id="sky-follow">Follow</button><button id="sky-replay">Replay</button></div>
      <div id="sky-live"></div>
      <label>Notes<textarea rows="2" maxlength="2000" id="sky-note"></textarea></label>
      <p id="sky-storage" role="status"></p>
      <div id="sky-details"></div>`;
    root.scrollTop = 0;
    root.querySelector('h2').textContent = profile.toUpperCase();
    byId('sky-back').onclick = home;
    byId('sky-replay').onclick = () => replay();
    byId('sky-follow').onclick = () => {
      if (!following) window.leaveRadar?.();
      if (!following && !byId('replay').hidden) byId('rp-close').click();
      following = following ? null : profile;
      map.closePopup();
      updateLive();
    };
    const favorite = byId('sky-favorite');
    favorite.setAttribute('aria-pressed', !!saved.get(profile)?.favorite);
    favorite.onclick = () => {
      favorite.setAttribute('aria-pressed', favorite.getAttribute('aria-pressed') !== 'true');
      save();
    };
    byId('sky-note').value = saved.get(profile)?.note || '';
    byId('sky-note').oninput = save;
    storageStatus();
    updateLive();
    load(address(profile), byId('sky-details'), details);
    byId('sky-back').focus({preventScroll: true});
  };

  function collection(data) {
    const box = byId('sky-collection');
    if (!data.enabled) {
      box.append(node('p', 'History is disabled. Open a profile from Traffic to save it here.'));
      return;
    }
    box.append(node('h2', data.total.toLocaleString() + ' aircraft in retained history'));
    if (!data.total) {
      box.append(node('p', 'Waiting for the first archived observation.'));
      return;
    }
    box.append(node('p', 'Counts use unique ICAO addresses and latest identities. Countries and '
      + 'operators may be estimated from registrations and callsigns. Times are UTC.'));
    const search = node('form');
    const field = node('input');
    field.type = 'search';
    field.maxLength = 80;
    field.placeholder = 'ICAO, callsign, registration, model…';
    field.setAttribute('aria-label', 'Search collection');
    field.value = query;
    search.append(field, node('button', 'Find'));
    search.onsubmit = event => {
      event.preventDefault();
      query = field.value.trim();
      page(0);
    };
    box.append(search);
    if (query) box.append(button('Clear search · ' + data.matches + ' results', () => {
      query = '';
      page(0);
    }));
    const aircraft = node('details');
    aircraft.open = !!query || !!offset;
    aircraft.append(node('summary', 'Browse aircraft · ' + data.matches.toLocaleString()));
    for (const ac of data.aircraft) {
      const entry = button([ac.registration, ac.callsign, ac.icao.toUpperCase()].filter(Boolean).join(' · '),
        () => window.showProfile(ac.icao));
      entry.append(node('small', (ac.model || 'Unknown model') + ' · ' + ac.days
        + ' days · ' + clock(iso(ac.last_seen))));
      aircraft.append(entry);
    }
    const nav = node('div', null, 'sky-actions');
    if (offset) nav.append(button('Previous', () => page(Math.max(offset - 30, 0))));
    if (offset + data.aircraft.length < data.matches) nav.append(button('Next', () => page(offset + 30)));
    aircraft.append(nav);
    box.append(aircraft, node('h2', 'Personal records'));
    for (const [key, label, unit] of [['altitude', 'Highest', ' ft'], ['speed', 'Fastest', ' kt'],
      ['days', 'Most days', ''], ['samples', 'Most observations', '']]) {
      const r = data.records[key];
      if (r) box.append(button(label + ' · ' + display(r.value, unit) + ' · ' + r.icao.toUpperCase(),
        () => window.showProfile(r.icao)));
    }
    box.append(node('h2', 'Collection breakdown'));
    for (const [key, group] of Object.entries(data.stats)) {
      const section = node('details');
      section.append(node('summary', key[0].toUpperCase() + key.slice(1) + ' · ' + group.unique + ' known'));
      for (const [name, count] of group.top) section.append(pair(name, count));
      if (group.unknown) section.append(pair('Unknown', group.unknown));
      box.append(section);
    }
    box.append(node('h2', 'Daily summaries · UTC'));
    for (const day of data.daily) {
      const section = node('details');
      section.append(node('summary', day.day + ' · ' + day.aircraft + ' aircraft'),
        pair('Observations', day.samples.toLocaleString()), pair('Highest', display(day.altitude, ' ft')),
        pair('Fastest', display(day.speed, ' kt')));
      box.append(section);
    }
  }

  function page(start) {
    offset = start;
    root.scrollTop = 0;
    load('/api/sky?' + new URLSearchParams({q: query, offset}), byId('sky-collection'), collection);
  }

  function home() {
    profile = following = null;
    root.innerHTML = '<h2>Favorites &amp; notes</h2><div id="sky-saved"></div><div id="sky-collection"></div>';
    const list = byId('sky-saved');
    for (const [id, entry] of saved) {
      const item = button((entry.favorite ? '★ ' : '') + id.toUpperCase(), () => window.showProfile(id));
      if (entry.note) item.append(node('small', entry.note));
      list.append(item);
    }
    if (!saved.size) list.append(node('p', 'Open an aircraft profile to add a favorite or note.'));
    page(offset);
  }

  window.initSky = leafletMap => {
    map = leafletMap;
    root = byId('sky');
    tab = document.querySelector('button[aria-controls="sky"]');
    tab.addEventListener('click', () => { if (!profile) home(); });
    map.on('dragstart', stopFollow);
    byId('fit').addEventListener('click', stopFollow);
    loadSaved();
  };

  window.updateSky = data => {
    const changed = state.mode !== data.mode;
    state = data;
    if (changed) {
      loadSaved();
      if (profile) window.showProfile(profile);
      else if (!root.hidden) home();
    } else if (profile) updateLive();
  };
})();
