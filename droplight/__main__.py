"""CLI: ``python -m droplight [--config PATH] [--port N]``."""
from __future__ import annotations

import argparse
import logging
import os

from . import __version__
from . import config as cfgmod


def main(argv=None):
    ap = argparse.ArgumentParser(prog="droplight", description="DropLight engine (audio -> WLED light show)")
    ap.add_argument("--config", default=os.environ.get("DROPLIGHT_CONFIG", str(cfgmod.DEFAULT_CONFIG_PATH)),
                    help="config JSON (created with defaults when missing)")
    ap.add_argument("--port", type=int, default=None, help="HTTP port (default: api.port from config, 8793)")
    ap.add_argument("--host", default="0.0.0.0", help="listen address")
    ap.add_argument("--no-audio", action="store_true", help="do not open the audio input")
    ap.add_argument("--log-level", default="INFO")
    ap.add_argument("--version", action="version", version=f"droplight {__version__}")
    args = ap.parse_args(argv)

    logging.basicConfig(level=args.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("droplight")
    path = os.path.expanduser(args.config)
    existed = os.path.exists(path)
    cfg = cfgmod.load(path, create=True)
    if not existed:
        log.info("created default config %s", path)

    from .api import run
    from .engine import Engine
    engine = Engine(cfg, config_path=path)
    engine.start(audio=not args.no_audio)
    port = args.port or int(cfg["api"]["port"])
    log.info("DropLight %s: %d LEDs, layout %s, http://%s:%d/", __version__, engine.geo.n,
             cfg["layout"]["type"], args.host, port)
    run(engine, host=args.host, port=port)


if __name__ == "__main__":
    main()
