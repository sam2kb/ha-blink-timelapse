# Blink Time-Lapse

## Capture

Add Blink camera entity IDs to **Blink camera entities** in the order you want them captured. An empty list turns scheduled capture off. Pause any separate schedule that triggers the same cameras.

During a capture round the app skips unavailable cameras, requests a still, and saves it without recompressing the JPEG. It waits five seconds before saving each still and thirty seconds between camera requests. If a round is still running when the next one is due, the app skips that interval.

Two consecutive missed captures for a camera raise a Home Assistant notification. The app retries failed rounds on schedule and dismisses the alert after recovery. Check the app log if Home Assistant is unreachable.

Start with about one minute per active camera. Set 10 minutes for 10 cameras, for example. The 30-second stagger and five-second still delay leave part of that minute for the camera and Blink service to respond. Increase the interval if rounds skip, requests fail, or you want longer battery life. This is a scheduling guideline. [Home Assistant's Blink integration](https://www.home-assistant.io/integrations/blink/#configuration)

New stills use `/media/blink_timelapse/frames/<camera>/YYYYMMDD_<epoch>.jpg`. The folder name is the entity ID without `camera.`.

## Video and storage

The worker processes dates before today in Home Assistant's timezone and catches up on missed days. It validates the codec, video dimensions, frame count, and duration before accepting an encode. Days below the minimum keep their frames for a future scan.

- **Local** keeps MP4s at `/media/blink_timelapse/out/YYYY-MM-DD_<camera>.mp4`.
- **Mount** publishes to `/media/<mount>/blink_timelapse/<camera>/YYYY-MM-DD.mp4`. Configure the share in **Settings > System > Storage** using **Media**. The app keeps the local MP4 until it verifies the published copy. It retries outages and keeps both copies if an existing destination video differs.

H.265 is the default. It uses the `hvc1` MP4 tag and requires an HEVC-capable player. Choose H.264 for broader playback support. The app keeps the camera resolution by default. Lower CRF values retain more detail and usually produce larger files.

Existing valid videos are kept when you change the codec, width cap, or CRF. The new settings apply on the next encode.

## Video retention

The app keeps the latest 30 days with a finished video for each camera. Saving and verifying the 31st daily video removes the oldest in that camera's output. In mount mode, rotation waits for a verified copy on the share. Set **Daily videos to keep per camera** to 0 for unlimited retention. JPEGs and preview clips have separate retention rules.

## Frame cleanup

**Delete frames after verified video** is on by default. It removes only the JPEGs used in the video, after the local MP4 or published copy passes verification. Frames from incomplete days, failed encodes, or failed publishes stay available for retry.

## Settings

| Setting | Default | Purpose |
|---|---|---|
| Blink camera entities | Empty | Camera entities in capture order |
| Capture interval | 10 minutes | Time between rounds. Start with about one minute per active camera. |
| Video destination | Local | Keep videos in Home Assistant Media, or select mount for network storage |
| Media mount name | Blank | Required only in mount mode. Use the name configured in Home Assistant Storage. |
| Playback speed | 10 fps | Number of snapshots shown per second |
| Minimum frames | 12 | Smallest full-day frame count to encode |
| Maximum video width | 0 | Keep native resolution, or set a limit up to 3840. Odd limits round down to an even width, with a minimum of 16 pixels. |
| Video codec | H.265 | Choose H.264 for broader playback support. |
| Video quality (CRF) | 14 | Lower values retain more detail |
| Daily videos to keep per camera | 30 | Number of saved daily videos per camera. Use 0 for unlimited retention. |
| Delete frames after verified video | On | Remove source JPEGs used in a verified video |
| Scan interval | 5 minutes | Check for finished days and retry failures |
| Encode timeout | 120 seconds | Time allowed for one camera-day encode |
| Log level | Info | Amount of detail shown in the log |

Restart the app after saving changes. Its progress state is stored under `/data`. For capture and encode status, open the app's **Log** tab.

## Permissions

The app needs read and write access to Home Assistant Media. It uses the Home Assistant API to request stills, look up the timezone and camera status, and create persistent notifications. Blink credentials remain in the integration.
