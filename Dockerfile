# DropLight engine: audio input -> light show on WLED (DDP).
#   docker build -t droplight .
#   (the program runs as uid 1000; the config folder permissions are fixed automatically)
#   docker run -d --name droplight --network host --device /dev/snd --group-add audio \
#              -v "$PWD/config:/config" --restart unless-stopped droplight
# or simply: docker compose up -d
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# portaudio + alsa: sound input; ffmpeg: decoding songs for scenarios;
# libchromaprint-tools (fpcalc): recognition by sound through AcoustID;
# build-essential: fallback for platforms without prebuilt wheels (e.g. 32-bit ARM).
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        portaudio19-dev libasound2 libasound2-plugins alsa-utils ffmpeg libchromaprint-tools \
        build-essential curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY droplight ./droplight
# The recognition extras are optional: when they cannot be installed on this platform the image
# still works (recognition by sound is then shown as unavailable in the panel).
RUN (pip install ".[scenario,recognition]" \
     || (echo "!! optional recognition extras failed - installing without them" && pip install ".[scenario]")) \
 && rm -rf /src

RUN useradd --system --create-home --home-dir /home/droplight --uid 1000 --groups audio droplight \
 && mkdir -p /config \
 && chown droplight:droplight /config

COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod 755 /usr/local/bin/docker-entrypoint.sh
# The entrypoint starts as root only to fix /config and sound-device permissions, then drops to uid 1000.
WORKDIR /config
VOLUME /config
EXPOSE 8793

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
  CMD curl -fsS http://127.0.0.1:8793/api/health || exit 1

# HOME=/config keeps the song-scenario cache (~/.cache/droplight) and the Spotify login in the volume,
# so they survive image updates.
ENV HOME=/config
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["python", "-m", "droplight", "--config", "/config/config.json", "--port", "8793"]
