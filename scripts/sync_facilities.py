"""Synchronize the local Indonesian healthcare facility snapshot for Medika."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    import httpx  # noqa: F401
except ImportError:
    pkg_dir = subprocess.check_output([sys.executable, str(ROOT / "scripts/bootstrap_runtime.py")], text=True).strip()
    if pkg_dir and pkg_dir not in sys.path:
        sys.path.insert(0, pkg_dir)

from medika.config import Settings
from medika.directory import DEFAULT_SYNC_SOURCES, LocalFacilityCache, parse_facility_payload


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--min-records", type=int, default=500, help="Minimum records required before replacing cache")
    parser.add_argument("--timeout", type=float, default=20.0, help="HTTP timeout per source in seconds")
    parser.add_argument("--dry-run", action="store_true", help="Fetch and validate without updating the local cache")
    args = parser.parse_args()

    settings = Settings.load()
    settings.prepare()
    urls = settings.facility_sync_urls or DEFAULT_SYNC_SOURCES
    cache = LocalFacilityCache(settings.runtime, ttl_days=settings.directory_ttl_days)

    if args.dry_run:
        import httpx

        collected = []
        used = []
        for url in urls:
            try:
                with httpx.Client(timeout=args.timeout, follow_redirects=True, trust_env=False) as client:
                    resp = client.get(url, headers={"User-Agent": "MedikaDirectorySync/1.0"})
                    resp.raise_for_status()
                parsed = parse_facility_payload(resp.text, source_name="kemkes_auto_sync")
                if parsed:
                    collected.extend(parsed)
                    used.append(url)
                    if len(collected) >= args.min_records:
                        break
            except Exception as exc:
                print(f"Warn: {url}: {type(exc).__name__}", file=sys.stderr)
        print(json.dumps({
            "dry_run": True,
            "record_count": len(collected),
            "meets_minimum": len(collected) >= args.min_records,
            "sources_used": used,
        }, ensure_ascii=False, indent=2))
        return

    summary = cache.sync_snapshot(urls, min_records=args.min_records, timeout=args.timeout)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
