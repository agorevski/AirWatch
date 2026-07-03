# OSINT incident response runbook

AirWatch supports situational awareness from public aircraft activity. Use it responsibly and lawfully: rely on public ADS-B/aircraft data, avoid doxxing or tracking individuals, and document uncertainty.

## 1. Triage the alert

Record the alert details:

- Detection type and confidence.
- ICAO, callsign, and registration if present.
- Geofence name and location.
- First/last seen timestamps and duration.
- Metadata such as passes, dwell tier, missing fields, or orbit radius.

Check whether the aircraft is whitelisted or a known benign category.

## 2. Pull aircraft history

CLI, when the database is enabled:

```bash
airwatch -c config.yaml detections --icao a0b999 --limit 20
```

API:

```bash
curl 'http://localhost:8000/detections?icao=a0b999&limit=20'
```

Discord, when slash commands are available:

```text
/aircraft a0b999
/detections type:unknown_aircraft limit:10
```

## 3. Assess confidence

Use detector-specific context:

- `unknown_aircraft`: missing callsign/registration is notable but not inherently malicious.
- `long_dwell`/`hover`: compare duration against thresholds.
- `repeated_passes`: review number of crossings and geofence shape.
- `circular_orbit`/`racetrack`: review pattern quality and whether normal traffic could match.
- `night_activity`: confirm the UTC night window matches the operational context.

Higher confidence means the detector's pattern criteria were stronger; it is not an attribution or intent score.

## 4. Corroborate

- Compare with public flight tracking sources where lawful and allowed.
- Check whether local emergency, news, weather, firefighting, training, or medevac activity explains the track.
- Review map snapshots and geofence coordinates for false positives.
- Confirm provider coverage and data freshness.

## 5. Escalate

Escalate when the alert is relevant to your mission and corroborated:

- Provide concise summary, timestamps, aircraft identifiers, confidence, geofence, and supporting history.
- Include caveats about ADS-B data quality and public-source limitations.
- Avoid personal speculation.

## 6. Document and close

Document:

- Alert ID or copied alert text.
- Queries run (`airwatch detections`, API URLs, Discord commands).
- Assessment and rationale.
- Actions taken and recipients.
- Final disposition: benign, unresolved, escalated, or false positive.

If benign, add the ICAO or registration to `whitelist` and restart AirWatch after change control.
