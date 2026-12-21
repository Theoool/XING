"""Offline evaluation for the intent router.

Reads agent queries from ``query_records`` and compares the stored router label
(``plan.intent``) with the current classifier. No writes, no model calls.
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter, defaultdict

from sqlalchemy import select

from xing.db.session import SessionLocal
from xing.models.query_record import QueryRecord
from xing.services.agent_router import classify


async def main() -> None:
    async with SessionLocal() as session:
        rows = (
            (
                await session.execute(
                    select(QueryRecord)
                    .where(
                        QueryRecord.origin_type == "AGENT",
                    )
                    .order_by(QueryRecord.created_at.desc())
                    .limit(500)
                )
            )
            .scalars()
            .all()
        )

    if not rows:
        print("no agent query_records yet; run a few agent conversations first")
        return

    total = 0
    correct = 0
    confusion: dict[str, Counter[str]] = defaultdict(Counter)
    for row in rows:
        expected = (row.plan or {}).get("intent")
        if not expected:
            continue
        predicted = classify(row.intent_text).intent
        total += 1
        correct += int(predicted == expected)
        confusion[str(expected)][predicted] += 1

    report = {
        "samples": total,
        "accuracy": round(correct / total, 4) if total else None,
        "confusion": {key: dict(value) for key, value in confusion.items()},
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
