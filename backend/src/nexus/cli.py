"""Command-line interface: ``nexus serve | worker | migrate | ingest | demo | users``."""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import os
import secrets
import sys
import threading
from typing import Any

from nexus.config import Settings, get_settings
from nexus.core.logging import configure_logging
from nexus.core.timeutil import iso, now_ms, to_ms

log = logging.getLogger("nexus.cli")

# Real demo universe: Binance USD-M perpetuals with long public history.
DEMO_REAL = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "ADAUSDT",
    "AVAXUSDT",
    "LINKUSDT",
    "LTCUSDT",
    "DOTUSDT",
    "TRXUSDT",
)


def _services(settings: Settings) -> Any:
    from nexus.services import Services

    return Services.create(settings)


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from nexus.api.app import create_app

    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    uvicorn.run(
        create_app(settings),
        host=args.host,
        port=args.port,
        log_config=None,
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1"),
    )
    return 0


def cmd_worker(args: argparse.Namespace) -> int:
    from nexus.jobs.worker import Worker

    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    services = _services(settings)
    stop = threading.Event()
    try:
        Worker(services).run_forever(stop, settings.worker_poll_interval_s)
    except KeyboardInterrupt:
        stop.set()
    finally:
        services.close()
    return 0


def cmd_migrate(args: argparse.Namespace) -> int:
    from nexus.db.migrate import upgrade

    upgrade(get_settings().database_url, args.revision)
    print(f"database migrated to {args.revision}")
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    from nexus.data.ingest import build_provider, ingest

    settings = get_settings()
    configure_logging(settings.log_level, json_output=False)
    services = _services(settings)
    try:
        provider = build_provider(args.provider, services)
        for symbol in args.symbols:
            res = ingest(
                services,
                provider,
                symbol,
                args.resolution,
                to_ms(args.start),
                to_ms(args.end),
                kind=args.kind,
            )
            print(json.dumps({"symbol": symbol, **{k: v for k, v in res.items() if k != "snapshot"}}, default=str))
    finally:
        services.close()
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    """Seed a ready-to-explore workspace: synthetic universe, optional real data, users, events."""
    from nexus.control.users import create_user, user_count
    from nexus.core.security import Role
    from nexus.data.ingest import build_provider, ingest
    from nexus.data.providers.synthetic import SYNTH_END, SYNTH_START, UNIVERSE

    settings = get_settings()
    configure_logging(settings.log_level, json_output=False)
    services = _services(settings)
    try:
        synth = build_provider("synthetic", services)
        for asset in UNIVERSE:
            for kind in ("ohlcv", "funding"):
                ingest(services, synth, asset.symbol, "1h", SYNTH_START, SYNTH_END, kind=kind)
            print(f"synthetic {asset.symbol}: ingested {iso(SYNTH_START)} → {iso(SYNTH_END)}")
        if args.real:
            binance = build_provider("binance_um", services)
            start = to_ms(args.real_start)
            end = to_ms(args.real_end) if args.real_end else last_complete_month_end_ms()
            for symbol in args.symbols or DEMO_REAL:
                try:
                    res = ingest(services, binance, symbol, "1h", start, end)
                    ingest(services, binance, symbol, "1h", start, end, kind="funding")
                    print(
                        f"binance_um {symbol}: {res['rows_written']} bars, "
                        f"{res['checksums_verified']}/{res['sources']} archives SHA-256 verified"
                    )
                except Exception as exc:  # report and continue with the next symbol
                    print(f"binance_um {symbol}: FAILED {exc}", file=sys.stderr)
        try:
            from nexus.events.seed import seed_events

            n = seed_events(services)
            print(f"documented events seeded: {n}")
        except ModuleNotFoundError:
            pass
        with services.db.session() as s:
            if user_count(s) == 0 and not getattr(args, "no_users", False):
                admin_pw = os.environ.get("NEXUS_DEMO_ADMIN_PASSWORD") or secrets.token_urlsafe(12)
                demo_pw = os.environ.get("NEXUS_DEMO_PASSWORD") or secrets.token_urlsafe(12)
                create_user(s, "admin@nexus.local", admin_pw, display_name="Admin", role=Role.ADMIN)
                create_user(s, "researcher@nexus.local", demo_pw, display_name="Researcher", role=Role.RESEARCHER)
                print("users created (passwords shown once):")
                print(f"  admin@nexus.local       {admin_pw}")
                print(f"  researcher@nexus.local  {demo_pw}")
    finally:
        services.close()
    return 0


def cmd_policy_robustness(args: argparse.Namespace) -> int:
    from nexus.risk.policy_study import run_study

    report = run_study(reps=args.reps, n_paths=args.paths)
    for c in report["cells"]:
        print(
            f"win {c['win_rate']:.2f} · {c['history_trades']:>3} trades: policy {c['policy']:.3f} "
            f"fixed {c['best_fixed']:.3f} gain {c['gain']:+.3f} "
            f"(policy >= fixed in {c['share_policy_at_least_fixed']:.0%})"
        )
    if args.out:
        from pathlib import Path

        Path(args.out).write_text(json.dumps(report, indent=1))
    return 0


def cmd_users(args: argparse.Namespace) -> int:
    from nexus.control.users import create_user
    from nexus.core.security import Role

    services = _services(get_settings())
    try:
        password = os.environ.get("NEXUS_NEW_USER_PASSWORD") or getpass.getpass("password (≥ 10 chars): ")
        with services.db.session() as s:
            user = create_user(s, args.email, password, role=Role(args.role))
            print(f"created {user.email} ({user.role}) id={user.id}")
    finally:
        services.close()
    return 0


def cmd_calibrate_breach(args: argparse.Namespace) -> int:
    import json
    import sys
    from pathlib import Path

    from nexus.core.timeutil import to_ms
    from nexus.risk.breach import Model
    from nexus.risk.breach_calibration import run_study

    out = run_study(
        args.symbols,
        to_ms(args.start),
        to_ms(args.end),
        situations=args.situations,
        seed=args.seed,
        model=Model(n_paths=args.paths),
        workers=args.workers,
        cache_dir=args.cache,
        progress=lambda i, n: print(f"{i}/{n}", file=sys.stderr, flush=True),
    )
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=1))
    s = out["scores"]["copilot"]
    print(f"{out['situations']} situations, {out['breaches']} breaches")
    print(f"Brier {s['brier']}, ECE {s['ece']}, AUC {s['auc']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="nexus", description="Pajoru research platform")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("serve", help="run the API server")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.set_defaults(fn=cmd_serve)

    w = sub.add_parser("worker", help="run a background job worker")
    w.set_defaults(fn=cmd_worker)

    m = sub.add_parser("migrate", help="apply database migrations")
    m.add_argument("--revision", default="head")
    m.set_defaults(fn=cmd_migrate)

    i = sub.add_parser("ingest", help="ingest market data")
    i.add_argument("provider", choices=["synthetic", "binance_um", "hyperliquid"])
    i.add_argument("symbols", nargs="+")
    i.add_argument("--resolution", default="1h")
    i.add_argument("--start", required=True)
    i.add_argument("--end", required=True)
    i.add_argument("--kind", default="ohlcv", choices=["ohlcv", "funding"])
    i.set_defaults(fn=cmd_ingest)

    d = sub.add_parser("demo", help="seed a demo workspace")
    d.add_argument("--real", action="store_true", help="also download real Binance USD-M data (SHA-256 verified)")
    d.add_argument("--real-start", default="2022-01-01")
    d.add_argument(
        "--real-end", default=None, help="default: last hour of the last complete UTC month (latest monthly archive)"
    )
    d.add_argument("--symbols", nargs="*")
    d.add_argument(
        "--no-users", action="store_true", help="create no demo accounts (public deployments: nothing printed)"
    )
    d.set_defaults(fn=cmd_demo)

    c = sub.add_parser("calibrate-breach", help="calibration study of the Risk Copilot's breach engine")
    c.add_argument("--symbols", nargs="+", default=["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "BNBUSDT"])
    c.add_argument("--start", default="2025-05-01")
    c.add_argument("--end", default="2026-10-31T23:59:00Z")
    c.add_argument("--situations", type=int, default=2000)
    c.add_argument("--paths", type=int, default=1500)
    c.add_argument("--seed", type=int, default=7)
    c.add_argument("--workers", type=int, default=1)
    c.add_argument("--cache", default=None, help="directory for downloaded minute data (.npz)")
    c.add_argument("--out", required=True)
    c.set_defaults(fn=cmd_calibrate_breach)

    pr = sub.add_parser("policy-robustness", help="risk policy vs fixed risk when the edge is estimated")
    pr.add_argument("--reps", type=int, default=20)
    pr.add_argument("--paths", type=int, default=4000)
    pr.add_argument("--out", default=None, help="write the report as JSON here")
    pr.set_defaults(fn=cmd_policy_robustness)
    u = sub.add_parser("users", help="create a user")
    u.add_argument("email")
    u.add_argument("--role", default="researcher", choices=["viewer", "researcher", "admin"])
    u.set_defaults(fn=cmd_users)
    return p


def last_complete_month_end_ms(now: int | None = None) -> int:
    """Last hourly bar of the previous UTC month: Binance publishes monthly archives after the month ends."""
    from datetime import UTC, datetime

    t = datetime.fromtimestamp((now if now is not None else now_ms()) / 1000, tz=UTC)
    first_of_month = datetime(t.year, t.month, 1, tzinfo=UTC)
    return int(first_of_month.timestamp() * 1000) - 3_600_000


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result: int = args.fn(args)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
