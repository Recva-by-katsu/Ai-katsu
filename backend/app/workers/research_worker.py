"""Research worker: periodic autonomous learning (isolated, resource-yielding)."""
from __future__ import annotations

import asyncio
import logging

from ..config import get_settings
from ..database import SessionLocal
from ..models import User
from ..services import research as research_svc

settings = get_settings()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("katsu-research")


async def main() -> None:
    logger.info("Research worker started (interval=%sh)", settings.research_interval_hours)
    while True:
        if settings.research_enabled:
            db = SessionLocal()
            try:
                owner = db.query(User).filter(User.role == "super_admin").first() or db.query(User).first()
                if owner:
                    run = await research_svc.run_research(db, owner)
                    logger.info("Research run %s: %s (+%s docs)", run.id, run.status, run.documents_added)
            except Exception as e:  # noqa: BLE001
                logger.exception("Research run failed: %s", e)
            finally:
                db.close()
        await asyncio.sleep(settings.research_interval_hours * 3600)


if __name__ == "__main__":
    asyncio.run(main())
