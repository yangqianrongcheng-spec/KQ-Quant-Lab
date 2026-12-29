"""Register a future research holdout, with an exclusive write to preserve the first decision."""
import argparse
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=date.fromisoformat)
    parser.add_argument("end", type=date.fromisoformat)
    args = parser.parse_args()
    now = datetime.now(timezone(timedelta(hours=8)))
    if args.start <= now.date() or args.end < args.start:
        parser.error("开始日须晚于北京时间今天，且不晚于截止日")
    home = Path(os.environ.get("WORKBENCH_HOME", ROOT)).expanduser().resolve()
    path = home / "local/final-holdout-reservation.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    record = dict(start=args.start.isoformat(), end=args.end.isoformat(), registered_at=now.isoformat(),
                  timezone="Asia/Shanghai", status="reserved", min_valid_signal_days=120, min_stocks_per_signal_day=100)
    try:
        with path.open("x", encoding="utf-8") as out:
            json.dump(record, out, ensure_ascii=False, indent=2)
            out.write("\n")
    except FileExistsError:
        parser.error(f"工作目录已有保护记录 {path}")
    print(path)


if __name__ == "__main__":
    main()
