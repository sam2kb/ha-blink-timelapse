# AGENTS.md

## Releases and deployment

- Check the current Git state, the remote default branch, and the latest
  published release. Preserve unrelated changes. Read the local
  `.codex/HANDOFF.md` and `.codex/RELEASING.md` when available.
- Keep the version in `blink_timelapse/config.yaml`,
  `blink_timelapse/app/__init__.py`, the changelog, and the Git tag in sync.
  Keep an empty **Unreleased** section at the top of the changelog.
- Run the Python test suite with FFmpeg and ffprobe available. Build the image
  for amd64 and aarch64 before releasing. For changes to encoding or storage,
  smoke-test local output and a disposable Media mount.
- Stage intended files only. Verify the exact published commit, annotated
  tag, and release status. Keep validation logs and deployment details in the
  private handoff. Use the Humanizer skill for public release prose.
- Treat publishing and live installation as separate operations. After an
  authorized upgrade, check the installed app version, running state, and
  application logs. Preserve the existing app instance, options, and data.
