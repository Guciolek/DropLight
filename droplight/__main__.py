"""CLI: ``python -m droplight [--config PATH] [--port N]``."""
from __future__ import annotations

import argparse
import atexit
import logging
import logging.handlers
import os
import queue

from . import __version__
from . import config as cfgmod


def _setup_logging(level):
    """Log through a queue: a slow log target (journal, SD card) must not hold up the audio and light threads."""
    out = logging.StreamHandler()
    out.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    q = queue.SimpleQueue()
    root = logging.getLogger()                  # not basicConfig: it would format every line twice
    root.setLevel(level.upper())
    root.addHandler(logging.handlers.QueueHandler(q))
    listener = logging.handlers.QueueListener(q, out)
    listener.start()
    atexit.register(listener.stop)
    for name in ("httpx", "httpx2"):            # one line per HTTP request of the model download check
        logging.getLogger(name).setLevel(logging.WARNING)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="droplight", description="DropLight engine (audio -> WLED light show)")
    ap.add_argument("--config", default=os.environ.get("DROPLIGHT_CONFIG", str(cfgmod.DEFAULT_CONFIG_PATH)),
                    help="config JSON (created with defaults when missing)")
    ap.add_argument("--port", type=int, default=None, help="HTTP port (default: api.port from config, 8793)")
    ap.add_argument("--host", default="0.0.0.0", help="listen address")
    ap.add_argument("--no-audio", action="store_true", help="do not open the audio input")
    ap.add_argument("--log-level", default="INFO")
    ap.add_argument("--check-model", action="store_true",
                    help="check the AI model, download it when it is missing or damaged, and exit")
    ap.add_argument("--version", action="version", version=f"droplight {__version__}")
    args = ap.parse_args(argv)

    if args.check_model:
        from .model_store import check
        raise SystemExit(check())
    _setup_logging(args.log_level)
    log = logging.getLogger("droplight")
    path = os.path.expanduser(args.config)
    existed = os.path.exists(path)
    cfg = cfgmod.load(path, create=True)
    if not existed:
        log.info("created default config %s", path)

    from .api import run
    from .engine import Engine
    from .runtime import tune_process
    engine = Engine(cfg, config_path=path)
    tune_process()
    engine.start(audio=not args.no_audio)
    port = args.port or int(cfg["api"]["port"])
    log.info("DropLight %s: %d LEDs, layout %s, http://%s:%d/", __version__, engine.geo.n,
             cfg["layout"]["type"], args.host, port)
    run(engine, host=args.host, port=port)


if __name__ == "__main__":
    main()
