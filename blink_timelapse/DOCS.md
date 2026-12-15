# Blink Time-Lapse

## Capture

Add Blink camera entity IDs to **Blink camera entities** in the order you want them captured. An empty list lets the app process snapshots prepared elsewhere. Pause any separate schedule that triggers the same cameras.

During a capture round the app skips unavailable cameras, requests a still, and saves it without recompressing the JPEG. It waits five seconds before saving each still and thirty seconds between camera requests. If a round is still running when the next one is due, the app skips that interval.

New stills use `/media/blink_timelapse/frames/<camera>/YYYYMMDD_<epoch>.jpg`. The folder name is the entity ID without `camera.`. Existing flat files named `YYYYMMDD_<camera>_<epoch>.jpg` are also recognized.

## Video and storage

The worker processes dates before today in Home Assistant's timezone and catches up on missed days. It validates the codec, video dimensions, frame count, and duration before accepting an encode. Days below the minimum keep their frames for a future scan.

- **Local** keeps MP4s at `/media/blink_timelapse/out/YYYY-MM-DD_<camera>.mp4`.
- **Mount** publishes to `/media/<mount>/blink_timelapse/<camera>/YYYY-MM-DD.mp4`. Configure the share in **Settings > System > Storage** using **Media**. The app keeps the local MP4 until it verifies the published copy. It retries outages and keeps both copies if an existing destination video differs.

H.264 plays on a wider range of Home Assistant clients. H.265 uses the `hvc1` MP4 tag. The browser or device must support HEVC. The default settings retain native resolution and favor image detail over file size. Lower CRF values retain more detail and usually produce larger files. MJPEG or PNG source files supplied by another tool should be converted to JPEG before placing them in the capture folder.

Existing valid videos are kept when you change the codec, width cap, or CRF. The new settings apply on the next encode.

## Video retention

The app keeps the latest 30 days with a finished video for each camera. Saving and verifying the 31st daily video removes the oldest in that camera's output. In mount mode, rotation waits for a verified copy on the share. Set **Daily videos to keep per camera** to 0 for unlimited retention. JPEGs and preview clips have separate retention rules.

## Frame cleanup

**Delete frames after verified video** removes JPEGs from a known encode after the local MP4 passes verification, or after the verified publish in mount mode. Frames added or replaced after encoding are kept. This option is off by default.

The legacy **Prune older published frames** option only applies in mount mode. It uses **Frame retention days** and checks that the remote video still matches the recorded publication. Immediate cleanup takes precedence when enabled. Corrupt or incomplete days keep their frames.

## Settings

| Setting | Default | Purpose |
|---|---|---|
| Blink camera entities | Empty | Camera entities in capture order |
| Capture interval | 10 minutes | Time between capture rounds |
| Video destination | Mount | Keep videos locally or publish to a Media share |
| Media mount name | `truenas` | Name configured in Home Assistant Storage |
| Playback speed | 10 fps | Number of snapshots shown per second |
| Minimum frames | 12 | Smallest full-day frame count to encode |
| Maximum video width | 0 | Keep native resolution, or set an even width limit from 16 to 3840 |
| Video codec | H.264 | H.264 or H.265 |
| Video quality (CRF) | 14 | Lower values retain more detail |
| Daily videos to keep per camera | 30 | Number of saved daily videos per camera. Use 0 for unlimited retention. |
| Delete frames after verified video | Off | Remove source JPEGs used in a verified video |
| Prune older published frames | Off | Apply the mount-only retention policy |
| Frame retention days | 7 | Age threshold for legacy mount pruning |
| Scan interval | 5 minutes | Check for finished days and retry failures |
| Encode timeout | 120 seconds | Time allowed for one camera-day encode |
| Log level | Info | Amount of detail shown in the log |

Restart the app after saving changes. Its progress state is stored under `/data`. For capture and encode status, open the app's **Log** tab.

## Permissions

The app needs read and write access to Home Assistant Media. It uses the Home Assistant API to request stills, look up the timezone and camera status, and create persistent notifications. Blink credentials remain in the integration.
