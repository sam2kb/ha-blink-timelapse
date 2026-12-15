# Changelog

## Unreleased

## 1.0.1 (2026-12-15)

- Alert after two consecutive missed capture rounds and retry unexpected capture failures.
- Retry partial-day alerts after the camera or Home Assistant becomes available.
- Skip repeat checks of verified videos. Recheck files that change and rebuild damaged copies when source frames are available.
- Accept all video widths supported by the configuration UI.
- Use a rounded pill-shaped logo on the app page.

## 1.0.0

- Capture Blink snapshots through Home Assistant and organize them by camera.
- Produce daily MP4s at native resolution. H.265 is the default, with H.264 available for wider playback support.
- Keep the latest 30 daily videos per camera and remove source JPEGs after video verification.
- Save videos in Home Assistant Media by default. Network publishing is available for any configured Media share.
