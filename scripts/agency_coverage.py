"""Measure the last 48 closed UTC slots from decrypted review packets."""

import json
import sys
from collections import Counter
from datetime import datetime, timezone


def coverage(packets, now):
    end = int(now.timestamp()) // 1800
    counts = Counter()
    for packet in packets:
        observed = datetime.fromisoformat(packet["observed_at"])
        slot = packet["slot"]
        if (
            observed.tzinfo is None
            or type(slot) is not int
            or slot != int(observed.timestamp()) // 1800
        ):
            raise ValueError("Invalid observation time")
        if end - 48 <= slot < end:
            counts[slot] += 1
    return dict(
        expected=48,
        observed=len(counts),
        duplicates=sum(counts.values()) - len(counts),
        missing_utc=[
            datetime.fromtimestamp(s * 1800, timezone.utc).isoformat()
            for s in range(end - 48, end)
            if not counts[s]
        ],
    )


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("Supply a JSON array of decrypted review packets on stdin")
    result = coverage(json.load(sys.stdin), datetime.now(timezone.utc))
    print(json.dumps(result, indent=2))
    sys.exit(int(bool(result["missing_utc"] or result["duplicates"])))
