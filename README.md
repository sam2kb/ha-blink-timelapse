# Blink Time-Lapse

![Blink Time-Lapse](blink_timelapse/logo.png)

A Home Assistant app that captures stills from Blink cameras and turns each completed local day into one MP4 per camera.

[![Add Blink Time-Lapse to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fsam2kb%2Fha-blink-timelapse)

## Install

1. Set up the [Blink integration](https://www.home-assistant.io/integrations/blink/) and note your camera entity IDs.
2. Click the button above, confirm **Add**, then install **Blink Time-Lapse** from the app store. Supervisor builds the app for amd64 or aarch64.
3. Under **Configuration**, add your Blink camera entities and choose **local** output for playback in Home Assistant Media. Select **mount** to publish to a Home Assistant Media share.
4. Start the app. Disable any automation that already triggers the same cameras to avoid duplicate requests.

New snapshots appear in `/media/blink_timelapse/frames/<camera>`. After midnight in your Home Assistant timezone, the app processes completed days. Local videos appear under **Media > My media > blink_timelapse > out**.

The app keeps the camera's resolution by default. Choose H.264 for broad playback support or H.265 for more efficient compression on compatible devices. The app keeps the latest 30 daily videos per camera by default. **Delete frames after verified video** frees space by removing JPEGs once the MP4 has been checked.

Read the [app documentation](blink_timelapse/DOCS.md) for storage, quality, cleanup, and recovery settings.

## Development

Install FFmpeg and dependencies from `tests/requirements.txt`. Run `python -m unittest discover -s tests -v`. Build a local image with `docker build -t blink-timelapse:dev blink_timelapse`.
