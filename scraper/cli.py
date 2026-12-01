from __future__ import annotations

import argparse
import asyncio
import json

from . import db
from .agencies import extract_agency_from_local_pdf, fetch_agency
from .sscasn import fetch_all_agencies, persist_official_fetches, sync_sscasn
from .store import init_storage


async def refresh_all_async() -> None:
    outcomes = await fetch_all_agencies(fetch_agency)
    updated = {aid: result for aid, result in outcomes.items() if not isinstance(result, Exception)}
    if updated:
        await asyncio.to_thread(persist_official_fetches, updated)
    for aid, outcome in outcomes.items():
        if isinstance(outcome, Exception):
            print(f"[WARN] {aid:14s} | {outcome}")
        else:
            print(f"[OK] {aid:16s} | status={outcome['status']:9s} | formasi={len(outcome['formations'])}")

    print("\n--- Menjalankan sinkronisasi SSCASN ---")
    result = await sync_sscasn(max_cache_age=3600)
    report = result["report"]
    print(f"[SSCASN] state={report['sscasnState']} | matched={report['matchedAgencies']} | rows={report['totalSscasnRows']}")
    for warning in report["warnings"]:
        print("  WARN:", warning)


async def _run_cli(args: argparse.Namespace) -> None:
    if args.cmd == "refresh-all":
        await refresh_all_async()
    elif args.cmd == "fetch":
        res = await fetch_agency(args.agency_id)
        await asyncio.to_thread(persist_official_fetches, {args.agency_id: res})
        print(
            json.dumps(
                {
                    "status": res["status"],
                    "quota": res["agency"].get("quota"),
                    "count": len(res["formations"]),
                    "message": res["message"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    elif args.cmd == "sync":
        out = await sync_sscasn(max_cache_age=60)
        print(json.dumps(out["report"], ensure_ascii=False, indent=2))
    elif args.cmd == "ingest-pdf":
        res = await asyncio.to_thread(
            extract_agency_from_local_pdf,
            args.agency_id,
            args.pdf_path,
            source_url=args.source_url,
        )
        await asyncio.to_thread(persist_official_fetches, {args.agency_id: res})
        print(
            json.dumps(
                {
                    "status": res["status"],
                    "quota": res["agency"].get("quota"),
                    "count": len(res["formations"]),
                    "message": res["message"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Scrapling & httpx Async CLI for Formasi CPNS 2026")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("refresh-all", help="Fetch all verified agencies and run SSCASN sync")
    fetch_p = sub.add_parser("fetch", help="Fetch a single agency")
    fetch_p.add_argument("agency_id")
    sub.add_parser("sync", help="Run live SSCASN sync")
    ingest_p = sub.add_parser("ingest-pdf", help="Extract and upsert a locally downloaded official agency PDF")
    ingest_p.add_argument("agency_id")
    ingest_p.add_argument("pdf_path")
    ingest_p.add_argument("--source-url", default=None, help="Canonical official source URL of the PDF")

    args = parser.parse_args()
    init_storage()
    try:
        asyncio.run(_run_cli(args))
    finally:
        db.close_pool()


if __name__ == "__main__":
    main()
