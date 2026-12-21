"""AirWatch command-line interface.

Subcommands::

    airwatch run        # live monitoring loop (provider from config)
    airwatch simulate   # run the full pipeline locally over synthetic data
    airwatch detections # query stored detections
    airwatch geofences  # list configured geofences
    airwatch version

The CLI is designed so that ``simulate`` (and ``run`` with the default config)
work with **no Discord bot and no external services**: a mock provider feeds an
in-memory track store and alerts print to the console.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import math
import os
import sys
from pathlib import Path

import yaml

from . import __version__
from .config import AirWatchConfig, ConfigError, config_from_dict, load_config

DEFAULT_CONFIG_CANDIDATES = ("config.yaml", "config.example.yaml")


class _ConfigLoadError(Exception):
    """Expected configuration load failure suitable for CLI display."""


def _load_error(path: str, error: Exception) -> _ConfigLoadError:
    if isinstance(error, ConfigError):
        detail = str(error)
    elif isinstance(error, yaml.YAMLError):
        mark = getattr(error, "problem_mark", None)
        detail = (
            f"invalid YAML at line {mark.line + 1}, column {mark.column + 1}"
            if mark is not None
            else "invalid YAML"
        )
    elif isinstance(error, FileNotFoundError):
        detail = "file not found"
    elif isinstance(error, PermissionError):
        detail = "file is not readable (permission denied)"
    elif isinstance(error, UnicodeError):
        detail = "file is not valid UTF-8"
    else:
        detail = "could not read file"
    return _ConfigLoadError(f"cannot load config {path!r}: {detail}")


def _load_file(path: str) -> AirWatchConfig:
    try:
        return load_config(path)
    except (ConfigError, yaml.YAMLError, OSError, UnicodeError) as error:
        raise _load_error(path, error) from error


def _load(path: str | None) -> AirWatchConfig:
    if path:
        return _load_file(path)
    for candidate in DEFAULT_CONFIG_CANDIDATES:
        if os.path.exists(candidate):
            logging.getLogger("airwatch.cli").info("using config %s", candidate)
            return _load_file(candidate)
    # Fall back to an all-defaults config (mock provider, console notifier).
    return config_from_dict({"provider": {"type": "mock"}, "notifier": "console"})


def _setup_logging(verbosity: int) -> None:
    level = logging.WARNING
    if verbosity == 1:
        level = logging.INFO
    elif verbosity >= 2:
        level = logging.DEBUG
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


# --------------------------------------------------------------------------- run
async def _cmd_run(args: argparse.Namespace) -> int:
    from .builder import build_engine

    config = _load(args.config)
    engine = await build_engine(
        config,
        notifier_kind=args.notifier,
        store_backend=args.store,
        use_maps=not args.no_maps,
    )

    api_task = None
    if not args.no_api:
        api_task = asyncio.ensure_future(_serve_api(config, engine))

    map_task = None
    if config.map.enabled and not args.no_webmap:
        root = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state") / "airwatch"
        mode = "simulation" if config.provider.type == "mock" else "live"
        try:
            from .history import History

            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            engine.history = History(root / f"{mode}-history.sqlite3")
        except Exception:
            logging.getLogger("airwatch.cli").warning("flight history unavailable", exc_info=True)
        try:
            from .web.insights import Insights

            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            engine.insights = Insights(
                root / f"{mode}.sqlite3", poll_seconds=config.provider.poll_interval_seconds
            )
        except Exception:
            logging.getLogger("airwatch.cli").warning("map analytics unavailable", exc_info=True)
        map_task = asyncio.ensure_future(_serve_map(config, engine))

    # Start the Discord bot (slash commands) if the notifier is Discord-backed.
    # This is a no-op for the console/null notifiers used in local testing.
    if hasattr(engine.notifier, "start"):
        try:
            await engine.notifier.start()
        except Exception:
            logging.getLogger("airwatch.cli").warning("Discord bot failed to start", exc_info=True)

    loop = asyncio.get_running_loop()
    try:
        import signal

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, engine.stop)
            except NotImplementedError:
                pass  # Windows / restricted env
    except Exception:
        pass

    try:
        await engine.run_forever()
    finally:
        for task in (api_task, map_task):
            if task is not None:
                task.cancel()
        await engine.close()
    return 0


async def _serve_api(config: AirWatchConfig, engine) -> None:
    try:
        import uvicorn

        from .api import create_app

        app = create_app(repository=engine.repository, config=config)
        server = uvicorn.Server(
            uvicorn.Config(app, host=config.api_host, port=config.api_port, log_level="warning")
        )
        await server.serve()
    except asyncio.CancelledError:
        raise
    except Exception:
        logging.getLogger("airwatch.cli").warning("REST API failed to start", exc_info=True)


async def _serve_map(config: AirWatchConfig, engine) -> None:
    try:
        from .web import BindHostResolutionError, create_map_app, resolve_bind_host

        try:
            host = resolve_bind_host(config.map.host, config.map.interface)
        except BindHostResolutionError as error:
            logging.getLogger("airwatch.cli").warning("map UI not started: %s", error)
            return

        import uvicorn

        app = create_map_app(engine, config)
        logging.getLogger("airwatch.cli").info(
            "map UI listening on http://%s:%d", host, config.map.port
        )
        server = uvicorn.Server(
            uvicorn.Config(app, host=host, port=config.map.port, log_level="warning")
        )
        await server.serve()
    except asyncio.CancelledError:
        raise
    except Exception:
        logging.getLogger("airwatch.cli").warning("map UI failed to start", exc_info=True)


# ---------------------------------------------------------------------- simulate
async def _cmd_simulate(args: argparse.Namespace) -> int:
    """Run the pipeline locally for a fixed number of cycles and print results."""
    from .builder import build_engine

    config = _load(args.config)
    if args.synthetic or config.provider.type.strip().lower() != "mock":
        config.provider.options["scenario"] = "synthetic"
    config.provider.type = "mock"
    config.database.enabled = False
    config.enrichment.pop("opensky", None)

    engine = await build_engine(
        config,
        notifier_kind="console",
        store_backend="memory",
        use_maps=not args.no_maps,
        use_basemap=False,
    )

    total = 0
    print(f"\n=== AirWatch simulate: {args.cycles} cycles, "
          f"{len(engine.detectors)} detectors, {len(engine.geofences)} geofences ===\n")
    try:
        for i in range(args.cycles):
            detections = await engine.process_once()
            total += len(detections)
            if args.verbose:
                print(f"[cycle {i + 1}] {len(detections)} detection(s)")
            if args.delay:
                await asyncio.sleep(args.delay)
    finally:
        await engine.close()

    print(f"\n=== simulate complete: {total} detection(s) over {args.cycles} cycles ===")
    return 0


# -------------------------------------------------------------------- detections
async def _cmd_detections(args: argparse.Namespace) -> int:
    config = _load(args.config)
    if not config.database.enabled or not config.database.dsn:
        print("No database configured (database.enabled=false). "
              "Run `airwatch simulate` to see live detections in the console.")
        return 0
    from .db.repository import Repository

    repo = await Repository.create(config.database.dsn)
    try:
        rows = await repo.get_detections(limit=args.limit, detection_type=args.type, icao=args.icao)
        if not rows:
            print("No detections found.")
        for r in rows:
            print(f"[{r.get('last_seen')}] {r.get('detection_type'):16} "
                  f"{r.get('aircraft_icao')} conf={r.get('confidence')}% "
                  f"@ {r.get('geofence_name')}")
    finally:
        await repo.close()
    return 0


# --------------------------------------------------------------------- geofences
async def _cmd_geofences(args: argparse.Namespace) -> int:
    config = _load(args.config)
    if not config.geofences:
        print("No geofences configured.")
        return 0
    for g in config.geofences:
        if g.kind == "radius":
            print(f"- {g.name:20} radius {g.radius_miles} mi @ ({g.center_lat}, {g.center_lon})")
        else:
            print(f"- {g.name:20} polygon ({len(g.polygon)} vertices)")
    return 0


def _positive_integer(value: str) -> int:
    try:
        result = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be an integer of at least 1") from error
    if result < 1:
        raise argparse.ArgumentTypeError("must be an integer of at least 1")
    return result


def _nonnegative_finite_float(value: str) -> float:
    try:
        result = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a finite nonnegative number") from error
    if result < 0 or not math.isfinite(result):
        raise argparse.ArgumentTypeError("must be a finite nonnegative number")
    return result


def _detection_limit(value: str) -> int:
    result = _positive_integer(value)
    if result > 1000:
        raise argparse.ArgumentTypeError("must be an integer between 1 and 1000")
    return result


def _build_parser() -> argparse.ArgumentParser:
    # Shared options usable both before AND after the subcommand
    # (e.g. `airwatch -v run` and `airwatch run -v` both work). SUPPRESS keeps
    # the subparser copy from clobbering a value given at the top level.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-c", "--config", default=argparse.SUPPRESS, help="path to config.yaml")
    common.add_argument("-v", "--verbose", action="count", default=argparse.SUPPRESS,
                        help="-v info, -vv debug")

    p = argparse.ArgumentParser(
        prog="airwatch", description=__doc__.split("\n")[0], parents=[common]
    )
    sub = p.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run the live monitoring loop", parents=[common])
    run.add_argument("--notifier", choices=["console", "discord", "null"], default=None,
                     help="override notifier (default: from config; console if no Discord token)")
    run.add_argument("--store", choices=["memory", "redis"], default=None,
                     help="override track store backend")
    run.add_argument("--no-api", action="store_true", help="do not start the REST API")
    run.add_argument("--no-webmap", action="store_true",
                     help="do not start the interactive map web UI")
    run.add_argument("--no-maps", action="store_true", help="disable map snapshot rendering")
    run.set_defaults(func=_cmd_run)

    sim = sub.add_parser("simulate", help="run the pipeline locally over synthetic data",
                         parents=[common])
    sim.add_argument("--cycles", type=_positive_integer, default=60,
                     help="number of poll cycles to run (at least 1)")
    sim.add_argument("--delay", type=_nonnegative_finite_float, default=0.0,
                     help="seconds to sleep between cycles (finite and nonnegative)")
    sim.add_argument("--synthetic", action="store_true", help="force the synthetic mock provider")
    sim.add_argument("--no-maps", action="store_true", help="disable map snapshot rendering")
    sim.set_defaults(func=_cmd_simulate)

    det = sub.add_parser("detections", help="query stored detections", parents=[common])
    det.add_argument("--type", help="filter by detection type")
    det.add_argument("--icao", help="filter by aircraft ICAO hex")
    det.add_argument("--limit", type=_detection_limit, default=50)
    det.set_defaults(func=_cmd_detections)

    gf = sub.add_parser("geofences", help="list configured geofences", parents=[common])
    gf.set_defaults(func=_cmd_geofences)

    ver = sub.add_parser("version", help="print version", parents=[common])
    ver.set_defaults(func=None)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    # `common` uses SUPPRESS, so the attributes may be absent; normalize them.
    if not hasattr(args, "config"):
        args.config = None
    args.verbose = getattr(args, "verbose", 0) or 0
    _setup_logging(args.verbose)

    if args.command == "version":
        print(f"airwatch {__version__}")
        return 0

    try:
        return asyncio.run(args.func(args))
    except _ConfigLoadError as error:
        print(f"airwatch: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
