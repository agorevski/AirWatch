(() => {
  'use strict';

  const $ = id => document.getElementById(id);
  const radians = Math.PI / 180;
  const palette = ['#53edbc', '#62c8ff', '#bfabff', '#ff97b9'];
  const color = ft => Number.isFinite(ft)
    ? palette[ft < 3000 ? 0 : ft < 10000 ? 1 : ft < 25000 ? 2 : 3] : '#c5ced7';

  function project(origin, point, scale) {
    const lat = point.lat * radians, ref = origin.lat * radians;
    const delta = (point.lon - origin.lng) * radians;
    const bearing = Math.atan2(Math.sin(delta) * Math.cos(lat),
      Math.cos(ref) * Math.sin(lat) - Math.sin(ref) * Math.cos(lat) * Math.cos(delta));
    const distance = origin.distanceTo([point.lat, point.lon]) / 1852;
    return {
      x: distance * scale * Math.sin(bearing),
      y: -distance * scale * Math.cos(bearing),
      distance
    };
  }

  function grid() {
    const ctx = $('radar-grid').getContext('2d');
    const size = $('radar-face').clientWidth;
    const ratio = window.devicePixelRatio || 1;
    ctx.canvas.width = ctx.canvas.height = Math.round(size * ratio);
    ctx.scale(ratio, ratio);
    ctx.translate(size / 2, size / 2);
    const radius = size / 2 - 19;
    ctx.strokeStyle = '#40877e88';
    ctx.fillStyle = '#96cfc8';
    ctx.font = '11px ui-monospace, monospace';
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'center';
    for (let i = 1; i <= 4; i++) {
      ctx.beginPath();
      ctx.arc(0, 0, radius * i / 4, 0, 2 * Math.PI);
      ctx.stroke();
      if (size > 310 || i % 2 === 0) {
        ctx.fillText(Number($('radar-range').value) * i / 4, 12, -radius * i / 4 + 8);
      }
    }
    for (let i = 0; i < 72; i++) {
      ctx.beginPath();
      ctx.moveTo(0, -radius);
      ctx.lineTo(0, i % 9 === 0 ? 0 : -radius + (i % 3 ? 4 : 9));
      ctx.stroke();
      ctx.rotate(5 * radians);
    }
    ctx.font = 'bold 13px ui-monospace, monospace';
    ['N', 'E', 'S', 'W'].forEach((label, i) => {
      ctx.fillText(label, Math.sin(i * Math.PI / 2) * (radius + 11),
        -Math.cos(i * Math.PI / 2) * (radius + 11));
    });
    ctx.fillRect(-2, -2, 4, 4);
    ctx.beginPath();
    ctx.arc(0, 0, radius, 0, 2 * Math.PI);
    ctx.clip();
    return ctx;
  }

  window.initRadar = (map, baseLayer) => {
    const main = document.querySelector('main');
    const satellite = L.tileLayer(
      'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', {
        maxZoom: 18,
        attribution: 'Imagery © <a href="https://www.arcgis.com/home/item.html?id=10df2279f9684e4a9f6a7f08febac2a9">Esri</a>, Maxar, Earthstar Geographics & GIS User Community'
      });
    main.insertAdjacentHTML('beforeend', `
      <div id="radar-modes" role="group" aria-label="Map view">
        <button aria-pressed="true">Map</button><button aria-pressed="false">Satellite</button>
        <button aria-pressed="false">Radar</button><button aria-pressed="false">Heatmap</button>
      </div>
      <section id="radar" aria-label="Aircraft radar" hidden>
        <div id="radar-info">
          <strong id="radar-count"></strong>
          <span id="radar-origin" title="Centered on the map"></span>
        </div>
        <div id="radar-space">
          <div id="radar-face">
            <canvas id="radar-grid" aria-hidden="true"></canvas>
            <div id="radar-beam" hidden></div>
            <div id="radar-targets"></div>
          </div>
        </div>
        <div id="radar-controls">
          <label>Range <select id="radar-range">
            <option value="5">5 NM</option><option value="10">10 NM</option>
            <option value="25">25 NM</option><option value="50" selected>50 NM</option>
            <option value="100">100 NM</option><option value="200">200 NM</option>
          </select></label>
          <label title="Decorative sweep only; positions update with the feed">
            <input type="checkbox" id="radar-sweep"> Sweep
          </label>
          <div id="radar-key" aria-label="Altitude in feet">
            ${['<3k', '3–10k', '10–25k', '25k+ ft'].map((label, i) =>
              `<span style="color:${palette[i]}">${label}</span>`).join('')}
          </div>
        </div>
      </section>`);

    const radar = $('radar'), modes = $('radar-modes'), face = $('radar-face');
    const tracks = new Map(), targets = new Map();
    let aircraft = [];
    let positions = new Map();

    function draw() {
      if (radar.hidden || face.clientWidth < 40) return;
      const origin = map.getCenter();
      const range = Number($('radar-range').value);
      const radius = face.clientWidth / 2 - 19;
      const scale = radius / range;
      const ctx = grid();
      const visible = new Set();
      const occupied = [];
      for (const ac of aircraft) {
        const {x, y, distance} = project(origin, positions.get(ac.icao) || ac, scale);
        if (distance > range) continue;
        visible.add(ac.icao);
        const tint = color(ac.altitude_ft);
        ctx.strokeStyle = tint;
        ctx.lineWidth = 2;
        let previous;
        const trail = tracks.get(ac.icao);
        trail.forEach((point, i) => {
          const p = project(origin, point, scale);
          if (previous) {
            ctx.globalAlpha = i / trail.length;
            ctx.beginPath();
            ctx.moveTo(previous.x, previous.y);
            ctx.lineTo(p.x, p.y);
            ctx.stroke();
          }
          previous = p;
        });
        let target = targets.get(ac.icao);
        if (!target) {
          target = document.createElement('button');
          target.innerHTML = '<i aria-hidden="true"></i><span></span>';
          target.onclick = () => window.showProfile(ac.icao);
          $('radar-targets').append(target);
          targets.set(ac.icao, target);
        }
        const name = ac.callsign?.trim() || ac.registration || ac.icao.toUpperCase();
        const altitude = Number.isFinite(ac.altitude_ft) ? Math.round(ac.altitude_ft) + ' ft' : '—';
        target.classList.toggle('estimated', positions.has(ac.icao));
        target.title = name + ' · ' + altitude + ' · ' + distance.toFixed(1) + ' NM' +
          (positions.has(ac.icao) ? ' · Estimated position' : '');
        target.setAttribute('aria-label', target.title);
        target.style.color = tint;
        target.style.transform = `translate(${x}px,${y}px)`;
        target.firstChild.style.transform = `rotate(${ac.heading || 0}deg)`;
        target.firstChild.classList.toggle('unknown', !Number.isFinite(ac.heading));
        target.lastChild.textContent = name + '\n' + altitude;
        target.classList.toggle('left', x > 0);
        const labelX = x + (x > 0 ? -52 : 52);
        const overlap = occupied.some(p => Math.abs(p.x - labelX) < 80 && Math.abs(p.y - y) < 31);
        target.classList.toggle('compact', overlap || radius < 85);
        if (!overlap) occupied.push({x: labelX, y});
      }
      for (const [icao, target] of targets) {
        if (!visible.has(icao)) {
          target.remove();
          targets.delete(icao);
        }
      }
      $('radar-count').textContent = visible.size + ' / ' + aircraft.length + ' in range';
      $('radar-origin').textContent = origin.lat.toFixed(3) + '°, ' + origin.wrap().lng.toFixed(3) + '°';
    }

    window.positionRadar = next => {
      const changed = next.size || positions.size;
      positions = next;
      if (changed) draw();
    };

    window.updateRadar = data => {
      aircraft = data.aircraft;
      const active = new Set();
      for (const ac of aircraft) {
        active.add(ac.icao);
        const trail = tracks.get(ac.icao) || [];
        const last = trail.at(-1);
        if (!last || last.lat !== ac.lat || last.lon !== ac.lon) {
          trail.push({lat: ac.lat, lon: ac.lon});
          if (trail.length > 24) trail.shift();
        }
        tracks.set(ac.icao, trail);
      }
      for (const icao of tracks.keys()) if (!active.has(icao)) tracks.delete(icao);
      draw();
    };

    function sync() {
      const heat = !$('insights')?.hidden && $('ins-heat')?.getAttribute('aria-pressed') === 'true';
      const current = !radar.hidden ? 'Radar' : heat ? 'Heatmap' : map.hasLayer(satellite) ? 'Satellite' : 'Map';
      for (const button of modes.children) button.setAttribute('aria-pressed', button.textContent === current);
    }

    window.leaveRadar = () => {
      radar.hidden = true;
      map.getContainer().inert = false;
      sync();
    };
    modes.onclick = event => {
      const button = event.target.closest('button');
      if (!button) return;
      const mode = button.textContent;
      const heat = $('ins-heat');
      if (mode === 'Heatmap') $('insights-tab').click();
      if (heat && (heat.getAttribute('aria-pressed') === 'true') !== (mode === 'Heatmap')) heat.click();
      if (mode === 'Radar') {
        $('rp-close')?.click();
        if (main.clientHeight < 275 && !$('panel').hidden) $('toggle').click();
        map.closePopup();
        map.getContainer().inert = true;
        radar.hidden = false;
        draw();
      } else {
        window.leaveRadar();
        const imagery = mode === 'Satellite';
        map.getContainer().classList.toggle('satellite', imagery);
        map.removeLayer(imagery ? baseLayer : satellite);
        (imagery ? satellite : baseLayer).addTo(map);
      }
      sync();
    };
    $('radar-range').onchange = draw;
    $('radar-sweep').onchange = event => { $('radar-beam').hidden = !event.target.checked; };
    const resize = new ResizeObserver(draw);
    resize.observe(face);
    const insights = new MutationObserver(() => {
      if (!$('insights').hidden && $('ins-heat')?.getAttribute('aria-pressed') === 'true') {
        window.leaveRadar();
      } else sync();
    });
    if ($('insights')) {
      insights.observe($('insights'), {subtree: true, attributes: true, attributeFilter: ['aria-pressed', 'hidden']});
    }
    map.on('moveend', draw);
    map.on('unload', () => {
      map.off('moveend', draw);
      resize.disconnect();
      insights.disconnect();
    });
  };
})();
