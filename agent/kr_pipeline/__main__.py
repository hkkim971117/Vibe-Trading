"""Command line: ``python -m kr_pipeline`` (run from the ``agent/`` directory).

Examples::

    # live data (needs pykrx, KRX_ID/KRX_PW; OPENDART_API_KEY optional)
    python -m kr_pipeline --as-of 2026-12-14 --out reports/kr

    # rerun an earlier day offline from its saved snapshot
    python -m kr_pipeline --snapshot reports/kr/snapshot_2026-12-14 --out reports/kr

The command screens and writes a report. It never places orders.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import pandas as pd

from kr_pipeline import sources
from kr_pipeline.pipeline import PipelineConfig, run_pipeline, write_report
from kr_pipeline.snapshot import load_snapshot, save_snapshot


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="kr_pipeline", description="KRX daily screening funnel (no orders).")
    src = p.add_mutually_exclusive_group()
    src.add_argument("--as-of", help="decision date YYYY-MM-DD (default: today)")
    src.add_argument("--snapshot", help="load a saved snapshot directory instead of fetching")
    p.add_argument("--out", default="reports/kr", help="report directory (default: reports/kr)")
    p.add_argument("--cache-dir", default=None, help="pykrx cache (default: <out>/cache)")
    p.add_argument("--no-save-snapshot", action="store_true", help="do not keep the fetched snapshot")
    p.add_argument("--gate-mode", choices=["annotate", "block"], default="annotate")
    p.add_argument("--flow-mode", choices=["either", "both"], default="either")
    p.add_argument("--flow-min-days", type=int, default=None, help="default 4 (either) / 3 (both)")
    p.add_argument("--vcp-min", type=float, default=60.0)
    p.add_argument("--min-rr", type=float, default=1.5)
    p.add_argument("--top-n", type=int, default=5)
    p.add_argument(
        "--telegram",
        action="store_true",
        help="send the summary and HTML to Telegram (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID)",
    )
    p.add_argument(
        "--max-price",
        type=float,
        default=None,
        help="skip shares whose entry price is above this, KRW (small accounts)",
    )
    p.add_argument("--min-avg-value", type=float, default=1_000_000_000.0, help="20-day avg 거래대금 floor, KRW")
    return p


def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv  # noqa: PLC0415
    except ImportError:
        return
    load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    out = Path(args.out)

    _load_dotenv()
    if args.snapshot:
        snapshot = load_snapshot(args.snapshot)
    else:
        as_of = pd.Timestamp(args.as_of) if args.as_of else pd.Timestamp.now(tz="Asia/Seoul").tz_localize(None)
        try:
            source = sources.PykrxSource(cache_dir=Path(args.cache_dir) if args.cache_dir else out / "cache")
        except ImportError as exc:
            print(f"error: pykrx is not installed ({exc}). Run: pip install pykrx", file=sys.stderr)
            return 2
        try:
            snapshot = source.build_snapshot(as_of, dart_key=os.environ.get("OPENDART_API_KEY") or None)
        except sources.SourceError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if not args.no_save_snapshot:
            save_snapshot(snapshot, out / f"snapshot_{snapshot.as_of:%Y-%m-%d}")

    min_days = args.flow_min_days if args.flow_min_days is not None else (3 if args.flow_mode == "both" else 4)
    config = PipelineConfig(
        gate_mode=args.gate_mode,
        flow_mode=args.flow_mode,
        flow_min_days=min_days,
        vcp_min_score=args.vcp_min,
        min_net_rr=args.min_rr,
        top_n=args.top_n,
        min_avg_value=args.min_avg_value,
        max_price=args.max_price or None,
    )
    result = run_pipeline(snapshot, config)
    paths = write_report(result, out)
    counts = " -> ".join(str(s["count"]) for s in result["stages"])
    print(f"{result['as_of']}: {counts} | approved={result['approval']['approved']} | orders_sent=0")
    print(paths["markdown"])
    print(paths["html"])
    if args.telegram:
        from kr_pipeline import notify  # noqa: PLC0415

        token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
        if not (token and chat):
            print("error: --telegram needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID", file=sys.stderr)
            return 1
        try:
            notify.send_telegram(token, chat, result, paths["html"])
        except notify.NotifyError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print("telegram: sent")
    return 0


if __name__ == "__main__":
    sys.exit(main())
