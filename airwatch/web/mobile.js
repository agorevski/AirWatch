(() => {
  'use strict';

  if (window.isSecureContext && 'serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js').catch(error => {
      console.warn('AirWatch offline screen unavailable', error);
    });
  }

  const panel = document.getElementById('panel');
  const nav = panel.querySelector('nav');
  const header = document.querySelector('header');
  const toggle = document.getElementById('toggle');
  const settings = document.getElementById('settings');
  const feedback = document.createElement('p');
  feedback.setAttribute('role', 'status');
  settings.append(feedback);

  if (typeof navigator.vibrate === 'function') {
    const label = document.createElement('label');
    const haptics = document.createElement('input');
    haptics.type = 'checkbox';
    haptics.id = 'haptics';
    label.append(haptics, ' Vibrate for new detections');
    document.getElementById('sounds').closest('label').after(label);
    const key = 'airwatch.haptics';
    try {
      haptics.checked = localStorage.getItem(key) === 'true';
    } catch { /* Session only. */ }
    haptics.onchange = () => {
      navigator.vibrate(haptics.checked ? 40 : 0);
      try {
        localStorage.setItem(key, String(haptics.checked));
      } catch {
        feedback.textContent = 'Vibration preference applies until reload.';
      }
    };
    document.addEventListener('airwatch:detection', () => {
      if (haptics.checked && !document.hidden) navigator.vibrate([70, 60, 70]);
    });
  }

  if (document.fullscreenEnabled) {
    const button = document.createElement('button');
    button.id = 'fullscreen';
    button.innerHTML = `<svg width="20" height="20" viewBox="0 0 20 20" fill="none"
      stroke="currentColor" stroke-width="1.8" aria-hidden="true">
      <path d="M2 7V2h5m6 0h5v5m0 6v5h-5m-6 0H2v-5"/></svg>`;
    toggle.before(button);
    function sync() {
      button.title = document.fullscreenElement ? 'Exit fullscreen' : 'Enter fullscreen';
      button.setAttribute('aria-label', button.title);
    }
    sync();
    document.addEventListener('fullscreenchange', sync);
    button.onclick = async () => {
      try {
        if (document.fullscreenElement) await document.exitFullscreen();
        else await document.documentElement.requestFullscreen();
      } catch {
        button.title = 'Fullscreen unavailable';
        button.setAttribute('aria-label', button.title);
      }
    };
  }

  const grip = document.createElement('div');
  grip.id = 'panel-grip';
  grip.tabIndex = 0;
  grip.setAttribute('role', 'slider');
  grip.setAttribute('aria-label', 'Dashboard height');
  grip.setAttribute('aria-orientation', 'vertical');
  grip.setAttribute('aria-valuemin', '1');
  grip.setAttribute('aria-valuemax', '3');
  grip.title = 'Drag, tap or use arrow keys to resize dashboard';
  nav.before(grip);

  const stops = [.30, .48, .83];
  const names = ['Compact', 'Half', 'Expanded'];
  let index = 1;
  let drag;
  const available = () => document.body.clientHeight - header.offsetHeight -
    parseFloat(getComputedStyle(document.body).paddingBottom);
  function snap(next) {
    index = Math.max(0, Math.min(stops.length - 1, next));
    panel.style.setProperty('--sheet-height', Math.round(stops[index] * available()) + 'px');
    grip.setAttribute('aria-valuenow', index + 1);
    grip.setAttribute('aria-valuetext', names[index]);
  }
  function layout() {
    drag = null;
    snap(index);
    nav.querySelector('[aria-pressed=true]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }
  const observer = new ResizeObserver(layout);
  observer.observe(document.body);
  observer.observe(header);
  layout();
  nav.addEventListener('click', event => {
    event.target.closest('button')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  });
  grip.onkeydown = event => {
    const next = { ArrowUp: index + 1, ArrowRight: index + 1, ArrowDown: index - 1,
      ArrowLeft: index - 1, Home: 0, End: 2, Enter: (index + 1) % 3, ' ': (index + 1) % 3 };
    if (!Object.hasOwn(next, event.key)) return;
    event.preventDefault();
    snap(next[event.key]);
  };
  grip.onclick = event => {
    if (event.detail === 0) snap((index + 1) % 3);
  };
  grip.onpointerdown = event => {
    if (!event.isPrimary || event.button !== 0) return;
    grip.setPointerCapture(event.pointerId);
    drag = { id: event.pointerId, y: event.clientY, height: panel.offsetHeight };
  };
  grip.onpointermove = event => {
    if (drag?.id !== event.pointerId) return;
    const height = drag.height + drag.y - event.clientY;
    const space = available();
    const bounded = Math.max(space * stops[0], Math.min(space * stops.at(-1), height));
    panel.style.setProperty('--sheet-height', bounded + 'px');
  };
  grip.onpointerup = event => {
    if (drag?.id !== event.pointerId) return;
    const delta = drag.y - event.clientY;
    const fraction = (drag.height + delta) / available();
    drag = null;
    const closest = stops.reduce((best, stop, i) =>
      Math.abs(stop - fraction) < Math.abs(stops[best] - fraction) ? i : best, 0);
    snap(Math.abs(delta) < 5 ? (index + 1) % 3 : closest);
  };
  grip.onlostpointercapture = () => {
    if (drag) snap(index);
    drag = null;
  };
})();
