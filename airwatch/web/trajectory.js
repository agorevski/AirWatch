// Project the original fix, never a previous estimate. Track is degrees true, speed is knots.
window.projectFix = (ac, now) => {
  const seconds = (now - Date.parse(ac.timestamp)) / 1000;
  const speed = ac.ground_speed_kt;
  const track = ac.heading;
  if (!ac.ingested_at || !(seconds > 0 && seconds <= 10) ||
      !Number.isFinite(speed) || speed <= 0 || speed > 1500 ||
      !Number.isFinite(track) || track < 0 || track > 360) return ac;
  const rad = Math.PI / 180;
  const distance = speed * 1852 * seconds / (3600 * 6371000);
  const phi = ac.lat * rad;
  const sinLat = Math.sin(phi) * Math.cos(distance) +
    Math.cos(phi) * Math.sin(distance) * Math.cos(track * rad);
  const lat = Math.asin(Math.max(-1, Math.min(1, sinLat)));
  const delta = Math.atan2(Math.sin(track * rad) * Math.sin(distance) * Math.cos(phi),
    Math.cos(distance) - Math.sin(phi) * Math.sin(lat));
  return {lat: lat / rad, lon: (ac.lon + delta / rad + 540) % 360 - 180};
};
