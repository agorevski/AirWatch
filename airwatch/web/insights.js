(() => {
  'use strict';

  function node(tag, label) {
    const el = document.createElement(tag);
    el.textContent = label;
    return el;
  }

  const pad = n => String(n).padStart(2, '0');
  const utc = seconds => new Date(seconds * 1000).toISOString();

  window.initInsights = map => {
    const root = document.getElementById('insights');
    root.innerHTML = `
      <div class="row"><h2>Today · UTC</h2><button id="ins-refresh">Refresh</button></div>
      <p role="status" id="ins-status">Loading history…</p>
      <div id="ins-data" hidden>
        <div id="ins-totals"></div>
        <p id="ins-narrative"></p>
        <p id="ins-baseline"></p>
        <h2>Traffic patterns</h2>
        <div class="ins-controls">
          <button id="ins-heat" aria-pressed="false">Heatmap</button>
          <button id="ins-routes" aria-pressed="false">Route clusters</button>
        </div>
        <p id="ins-caption"></p>
        <h2>Distinct aircraft</h2>
        <div class="ins-controls" id="ins-range">
          <button data-range="hourly" aria-pressed="true">Hourly</button>
          <button data-range="daily" aria-pressed="false">Daily</button>
          <button data-range="weekly" aria-pressed="false">Weekly</button>
        </div>
        <div id="ins-chart"></div>
        <p id="ins-value"></p>
        <p>Last 24 hours, 7 days or 4 rolling weeks. Final period in progress. Gaps mean no coverage.</p>
        <h2>Geofences today</h2><div id="ins-zones"></div>
        <h2>Detector hits today</h2><div id="ins-detections"></div>
        <h2>First seen today</h2><div id="ins-first_seen"></div>
        <h2>Frequent visitors · 28 days</h2><div id="ins-frequent"></div>
        <h2>Recurring arrivals · 28 days</h2><div id="ins-recurring"></div>
        <p>Visits restart after 30 minutes away. Recurring arrivals share a UTC hour on
          multiple days. Visitor lists show up to six ICAOs from local history.</p>
      </div>`;
    const get = id => root.querySelector('#ins-' + id);
    const layers = L.layerGroup().addTo(map);
    let snapshot, request, timer;
    let range = 'hourly';

    function trend() {
      const bins = snapshot[range];
      const max = Math.max(1, ...bins.map(b => b.count || 0));
      get('chart').replaceChildren(...bins.map(({start, count, coverage}) => {
        const date = utc(start);
        let label = date.slice(5, 10);
        if (range === 'hourly') label += ' ' + date.slice(11, 16);
        if (range === 'weekly') label += ' – ' + utc(start + 6 * 86400).slice(5, 10);
        label += ' UTC · ' + (count === null ? 'No coverage' : count + ' aircraft');
        if (coverage != null) label += ' · ' + Math.round(coverage * 100) + '% poll coverage';
        const bar = document.createElement('button');
        bar.classList.toggle('ins-partial', coverage != null && coverage < 0.8);
        bar.title = label;
        bar.setAttribute('aria-label', label);
        bar.style.setProperty('--height', count === null ? '0%' : Math.max(3, count / max * 100) + '%');
        bar.onclick = bar.onfocus = bar.onmouseenter = () => { get('value').textContent = label; };
        return bar;
      }));
      get('value').textContent = get('chart').lastChild.title;
    }

    function overlay() {
      layers.clearLayers();
      if (root.hidden || !snapshot) return;
      const enabled = name => get(name).getAttribute('aria-pressed') === 'true';
      if (enabled('heat')) {
        for (const cell of snapshot.heat) {
          const intensity = Math.sqrt(cell.count / snapshot.heat[0].count);
          L.circle([cell.lat, cell.lon], {
            radius: 1350, stroke: false, fillOpacity: 0.22 + 0.48 * intensity,
            fillColor: 'hsl(' + Math.round(210 * (1 - intensity)) + ',95%,50%)',
          }).bindTooltip(cell.count + ' observations').addTo(layers);
        }
      }
      if (enabled('routes')) {
        for (const r of snapshot.routes) {
          L.polyline([[r.y, r.x], [r.lat, r.lon]], {
            color: '#8135db', weight: 2 + 6 * r.days / snapshot.routes[0].days,
          }).bindTooltip(r.aircraft + ' aircraft · ' + r.days + ' days · ' + r.count +
            ' crossings · ' + r.y + ', ' + r.x + ' → ' + r.lat + ', ' + r.lon)
            .addTo(layers);
        }
      }
    }

    function render(data) {
      snapshot = data;
      get('data').hidden = false;
      get('status').textContent = 'Updated ' + utc(data.now).slice(11, 19) + ' · 28-day local history';
      get('totals').replaceChildren(...['aircraft', 'new', 'hits'].map(key => {
        const tile = node('div', key);
        tile.prepend(node('strong', data.today[key]));
        return tile;
      }));
      const b = data.baseline;
      const current = data.hourly.at(-1).count;
      get('narrative').textContent = data.narrative;
      get('baseline').classList.toggle('ins-warning', b.unusual);
      const detail = b.hours < 3
        ? 'Learning the baseline · ' + b.hours + '/3 comparable days.'
        : (b.unusual ? 'Unusual activity · ' : '') + (current ?? 'No coverage') +
          ' this hour vs ' + b.mean + ' at the same point in the hour (' +
          b.hours + ' days · ' + b.comparison + ').';
      get('baseline').textContent = detail + ' ' + Math.round(b.coverage * 100) +
        '% hour coverage · ' + b.confidence + ' confidence.' +
        (b.stale ? ' Waiting for a recent poll.' :
          b.confidence === 'low' ? ' Comparisons need 5 minutes, 80% coverage and 3 comparable days.' : '');
      get('heat').disabled = !data.heat.length;
      get('routes').disabled = !data.routes.length;
      get('caption').textContent = (data.heat.length
        ? 'Blue → red: fewer → more observations in today’s busiest 0.02° cells. '
        : 'Waiting for positions. ') + (data.routes.length
          ? 'Thicker purple lines mark routes observed on more days over the past 28 days.'
          : 'Routes need 2 distinct aircraft and 2 days in the same direction over 28 days.');
      overlay();
      trend();
      function list(key, empty, describe) {
        const entries = data[key].map(item => {
          const row = document.createElement('div');
          row.className = 'row';
          const [label, detail] = describe(item);
          row.append(node('span', label), node('strong', detail));
          return row;
        });
        get(key).replaceChildren(...(entries.length ? entries : [node('p', empty)]));
      }
      list('zones', 'No activity in monitored areas.', z =>
        [z.name, z.aircraft + ' aircraft · ' + z.hits + ' hits']);
      list('detections', 'No detections today.', d => [d.kind.replaceAll('_', ' '), d.hits]);
      list('first_seen', 'No new visitors today.', v => [v.icao, utc(v.seen).slice(11, 16)]);
      list('frequent', 'No repeat visitors yet.', v => [v.icao, v.visits + ' visits · ' + v.days + 'd']);
      list('recurring', 'No repeated time slots yet.', v =>
        [v.icao, pad(v.slot) + ':00 UTC · ' + v.days + 'd']);
    }

    async function refresh() {
      if (request || root.hidden || document.hidden) return;
      const controller = new AbortController();
      request = controller;
      get('refresh').disabled = true;
      const timeout = setTimeout(() => controller.abort(), 12000);
      try {
        const response = await fetch('/api/insights', {signal: controller.signal, cache: 'no-store'});
        if (!response.ok) throw new Error();
        const data = await response.json();
        if (!data.enabled) {
          get('status').textContent = 'Local history is disabled.';
          get('data').hidden = true;
          snapshot = null;
          layers.clearLayers();
        } else render(data);
      } catch {
        get('status').textContent = snapshot ? 'Refresh failed · showing last update.' : 'History unavailable. Try refresh.';
      } finally {
        clearTimeout(timeout);
        request = null;
        get('refresh').disabled = false;
      }
    }

    get('refresh').onclick = refresh;
    for (const button of get('range').children) {
      button.onclick = () => {
        range = button.dataset.range;
        for (const other of get('range').children) other.setAttribute('aria-pressed', other === button);
        trend();
      };
    }
    for (const id of ['heat', 'routes']) {
      const button = get(id);
      button.onclick = () => {
        button.setAttribute('aria-pressed', button.getAttribute('aria-pressed') !== 'true');
        overlay();
      };
    }
    function toggle() {
      clearInterval(timer);
      overlay();
      if (root.hidden) return;
      refresh();
      timer = setInterval(refresh, 60000);
    }
    const observer = new MutationObserver(toggle);
    observer.observe(root, {attributes: true, attributeFilter: ['hidden']});
    map.on('unload', () => {
      observer.disconnect();
      request?.abort();
      clearInterval(timer);
    });
    toggle();
  };
})();
