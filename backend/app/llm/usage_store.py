"""Persists daily LLM usage so the spend cap survives restarts and spans instances.

The tracker stays in memory (budget checks run before every LLM call and must be cheap);
this module pushes what it recorded since the last sync and reads back the day's totals.
"""

import asyncio
import logging

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import LLMUsage
from app.db.session import get_sessionmaker
from app.llm.chat import ModelUsage, UsageTracker, usage_tracker

logger = logging.getLogger(__name__)
_sync_lock = asyncio.Lock()


async def sync_usage(tracker: UsageTracker = usage_tracker) -> None:
    """Never raises: failing to save usage must not fail a request.

    On failure the unsaved usage goes back to the tracker and is retried next time.
    """
    async with _sync_lock:
        tracker.reset_if_new_day()
        pending = tracker.take_pending()
        try:
            async with get_sessionmaker()() as session, session.begin():
                # Sorted so concurrent instances lock rows in the same order.
                for (day, model), usage in sorted(pending.items()):
                    statement = insert(LLMUsage).values(day=day, model=model, **vars(usage))
                    await session.execute(
                        statement.on_conflict_do_update(
                            index_elements=[LLMUsage.day, LLMUsage.model],
                            set_={
                                "calls": LLMUsage.calls + statement.excluded.calls,
                                "input_tokens": LLMUsage.input_tokens
                                + statement.excluded.input_tokens,
                                "output_tokens": LLMUsage.output_tokens
                                + statement.excluded.output_tokens,
                            },
                        )
                    )
                day = tracker.day
                rows = await session.scalars(select(LLMUsage).where(LLMUsage.day == day))
                totals = {
                    row.model: ModelUsage(row.calls, row.input_tokens, row.output_tokens)
                    for row in rows
                }
        except Exception:
            tracker.restore_pending(pending)
            logger.exception("Could not sync LLM usage; will retry after the next request")
        else:
            tracker.load(day, totals)
