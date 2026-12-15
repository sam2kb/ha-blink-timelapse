FROM ghcr.io/home-assistant/base-python:3.14-alpine3.24

ENV PYTHONUNBUFFERED=1

RUN apk add --no-cache ffmpeg

WORKDIR /app
COPY app/ /app/app/

LABEL \
    org.opencontainers.image.title="Home Assistant App: Blink Time-Lapse" \
    org.opencontainers.image.description="Encode and publish daily Blink camera time-lapse videos from Home Assistant snapshots."

CMD ["/command/with-contenv", "python3", "-m", "app"]
