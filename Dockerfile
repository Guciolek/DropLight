# DropLight engine: audio input -> light show on WLED (DDP).
#   docker build -t droplight .
#   mkdir -p config && sudo chown 1000:1000 config      # the container runs as uid 1000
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

USER droplight
WORKDIR /config
VOLUME /config
EXPOSE 8793

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
  CMD curl -fsS http://127.0.0.1:8793/api/health || exit 1

# HOME=/config keeps the song-scenario cache (~/.cache/droplight) and the Spotify login in the volume,
# so they survive image updates.
ENV HOME=/config
CMD ["python", "-m", "droplight", "--config", "/config/config.json", "--port", "8793"]
