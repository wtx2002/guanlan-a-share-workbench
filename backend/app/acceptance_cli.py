"""Acceptance summary command.

Usage (from backend/):
  python -m app.acceptance_cli [--date 2026-12-04] [--db PATH]

Prints the full-day intraday acceptance summary JSON for the date
from recorded collector_rounds. Run after the close (15:02 grace
included) on a day the collector actually ran all sessions; a date
with no recorded rounds reports insufficient_data, never a pass.
"""
import argparse
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from . import config, database
from .services import acceptance


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="观澜完整交易日盘中验收汇总")
    parser.add_argument("--date", default=datetime.now(
        ZoneInfo("Asia/Shanghai")).date().isoformat())
    parser.add_argument("--db", default=config.DB_PATH)
    args = parser.parse_args(argv)
    database.init_db(args.db)
    print(json.dumps(acceptance.summarize(args.date),
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
