import logging
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.problem import Problem
from app.models.submission import Submission
from app.models.user import AtCoderHandle, CFHandle
from app.services.analytics_service import AnalyticsService
from app.services.atcoder_service import (
    AtCoderService,
    atcoder_rank_from_rating,
    normalize_atcoder_verdict,
    parse_atcoder_problem_id,
)
from app.services.codeforces_service import CodeforcesService
from app.services.upsolve_service import UpsolveService

logger = logging.getLogger(__name__)


class SyncService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def run_full_sync(self, user_id: str, handle: str, is_manual: bool = False) -> None:
        """
        Runs the full synchronization pipeline for a user:
        1. Fetch raw submissions from Codeforces.
        2. Upsert submissions to the database.
        3. Generate analytics.
        4. Update CFHandle sync status.
        """
        logger.info("Starting full sync for user %s (handle: %s, is_manual: %s)", user_id, handle, is_manual)

        # Mark as syncing
        await self._update_sync_status(user_id, "syncing")

        try:
            rated_contest_count = 0
            async with CodeforcesService() as cf_service:
                submissions_data = await cf_service.fetch_user_submissions(handle)

                if submissions_data:
                    await self._upsert_submissions(user_id, submissions_data)

                # Fetch rating history to get accurate rated contest count
                extracted_rating_history = []
                try:
                    rating_history = await cf_service.fetch_rating_history(handle)
                    rated_contest_count = len(rating_history)
                    extracted_rating_history = [
                        {
                            "contest_id": r.get("contestId"),
                            "contest_name": r.get("contestName"),
                            "old_rating": r.get("oldRating"),
                            "new_rating": r.get("newRating"),
                            "rank": r.get("rank"),
                            "time": r.get("ratingUpdateTimeSeconds"),
                        }
                        for r in rating_history if "newRating" in r
                    ]
                except Exception as e:
                    logger.warning("Failed to fetch rating history for %s: %s", handle, e)

            ac_handle_row = (
                await self.db.execute(select(AtCoderHandle).where(AtCoderHandle.user_id == user_id))
            ).scalar_one_or_none()
            ac_rated_count = (
                len(ac_handle_row.rating_history)
                if ac_handle_row and isinstance(ac_handle_row.rating_history, list)
                else 0
            )

            analytics_service = AnalyticsService(self.db)
            await analytics_service.generate_analytics(
                user_id,
                rated_contest_count=rated_contest_count + ac_rated_count,
            )

            upsolve_service = UpsolveService(self.db)
            await upsolve_service.generate_upsolve_queue(user_id)
            await upsolve_service.refresh_solved_status(user_id)

            await self._update_sync_status(user_id, "completed", rating_history=extracted_rating_history if extracted_rating_history else None)
            logger.info("Successfully completed full sync for user %s", user_id)

            from app.redis import CacheKey, redis_client
            await redis_client.delete(
                CacheKey.user_profile(user_id),
                CacheKey.user_activity(user_id),
            )

            # Only notify on manual sync requests (e.g. Settings -> Sync Now or initial link)
            if is_manual:
                from app.services.notification_service import NotificationService
                notif_service = NotificationService(self.db)
                await notif_service.create_notification(
                    user_id=user_id,
                    type="sync_status",
                    title="Codeforces Sync Complete",
                    message=f"Submissions and rating history for '{handle}' have been updated.",
                    link="/dashboard",
                )

        except Exception as e:
            logger.exception("Full sync failed for user %s", user_id)
            await self._update_sync_status(user_id, "failed", error=str(e))
            try:
                from app.services.notification_service import NotificationService
                notif_service = NotificationService(self.db)
                await notif_service.create_notification(
                    user_id=user_id,
                    type="sync_status",
                    title="Codeforces Sync Failed",
                    message=f"Could not sync with handle '{handle}'.",
                    link="/settings",
                )
            except Exception:
                pass

    async def _update_sync_status(self, user_id: str, status: str, error: str | None = None, rating_history: list | None = None) -> None:
        values = {
            "sync_status": status,
            "last_synced_at": datetime.now(UTC),
            "sync_error": error,
        }
        if rating_history is not None:
            values["rating_history"] = rating_history

        stmt = (
            update(CFHandle)
            .where(CFHandle.user_id == user_id)
            .values(**values)
        )
        await self.db.execute(stmt)
        await self.db.commit()

    async def _upsert_submissions(self, user_id: str, raw_submissions: list[dict]) -> None:
        import uuid

        from app.config import settings

        is_sqlite = settings.DATABASE_URL.startswith("sqlite")

        rows = []
        now = datetime.now(UTC)

        # Delete stale Codeforces submissions not present in the fetched list
        from sqlalchemy import delete
        fetched_cf_submission_ids = [raw["id"] for raw in raw_submissions if "id" in raw]
        if fetched_cf_submission_ids:
            # Delete any CF submission for this user that isn't in the newly fetched IDs.
            delete_stmt = delete(Submission).where(
                Submission.user_id == user_id,
                Submission.platform == "codeforces",
                Submission.cf_submission_id.notin_(fetched_cf_submission_ids),
            )
            await self.db.execute(delete_stmt)
            await self.db.commit()
        else:
            # If they have 0 CF submissions, wipe only CF submissions for this user
            delete_stmt = delete(Submission).where(
                Submission.user_id == user_id,
                Submission.platform == "codeforces",
            )
            await self.db.execute(delete_stmt)
            await self.db.commit()

        for raw in raw_submissions:
            try:
                problem = raw.get("problem", {})

                creation_unix = raw.get("creationTimeSeconds", 0)
                creation_time = datetime.fromtimestamp(creation_unix, tz=UTC)
                contest_id = raw.get("contestId")
                problem_index = problem.get("index", "?")
                platform_problem_id = (
                    f"CF_{contest_id}_{problem_index}" if contest_id is not None else None
                )

                rows.append({
                    "id": str(uuid.uuid4()),
                    "user_id": user_id,
                    "platform": "codeforces",
                    "external_submission_id": str(raw["id"]),
                    "cf_submission_id": raw["id"],
                    "contest_id": contest_id,
                    "contest_code": str(contest_id) if contest_id is not None else None,
                    "problem_index": problem_index,
                    "platform_problem_id": platform_problem_id,
                    "problem_name": problem.get("name", "Unknown Problem"),
                    "problem_rating": problem.get("rating"),
                    "tags": problem.get("tags", []),
                    "verdict": raw.get("verdict", "UNKNOWN"),
                    "passed_test_count": raw.get("passedTestCount", 0),
                    "time_consumed_millis": raw.get("timeConsumedMillis", 0),
                    "memory_consumed_bytes": raw.get("memoryConsumedBytes", 0),
                    "creation_time": creation_time,
                    "created_at": now,
                    "updated_at": now,
                })
            except Exception as e:
                logger.warning("Skipping malformed submission %s: %s", raw.get("id"), e)

        if not rows:
            return

        # Upsert in chunks to avoid blowing up memory or query length limits
        chunk_size = 1000
        for i in range(0, len(rows), chunk_size):
            chunk = rows[i:i + chunk_size]

            if is_sqlite:
                stmt = sqlite_insert(Submission).values(chunk)
                stmt = stmt.on_conflict_do_update(
                    index_elements=["cf_submission_id"],
                    set_={
                        "platform": stmt.excluded.platform,
                        "external_submission_id": stmt.excluded.external_submission_id,
                        "contest_code": stmt.excluded.contest_code,
                        "platform_problem_id": stmt.excluded.platform_problem_id,
                        "verdict": stmt.excluded.verdict,
                        "passed_test_count": stmt.excluded.passed_test_count,
                        "time_consumed_millis": stmt.excluded.time_consumed_millis,
                        "memory_consumed_bytes": stmt.excluded.memory_consumed_bytes,
                        "updated_at": now,
                    },
                )
            else:
                stmt = pg_insert(Submission).values(chunk)
                stmt = stmt.on_conflict_do_update(
                    index_elements=["cf_submission_id"],
                    set_={
                        "platform": stmt.excluded.platform,
                        "external_submission_id": stmt.excluded.external_submission_id,
                        "contest_code": stmt.excluded.contest_code,
                        "platform_problem_id": stmt.excluded.platform_problem_id,
                        "verdict": stmt.excluded.verdict,
                        "passed_test_count": stmt.excluded.passed_test_count,
                        "time_consumed_millis": stmt.excluded.time_consumed_millis,
                        "memory_consumed_bytes": stmt.excluded.memory_consumed_bytes,
                        "updated_at": now,
                    },
                )
            await self.db.execute(stmt)

        await self.db.commit()
        logger.info("Upserted %d submissions for user %s", len(rows), user_id)

    async def run_atcoder_sync(self, user_id: str, handle: str, is_manual: bool = False) -> None:
        """
        Incrementally synchronize a user's AtCoder submissions and rating history.
        """
        logger.info("Starting AtCoder sync for user %s (handle: %s, is_manual: %s)", user_id, handle, is_manual)
        await self._update_atcoder_sync_status(user_id, "syncing")

        try:
            ac_row = (
                await self.db.execute(select(AtCoderHandle).where(AtCoderHandle.user_id == user_id))
            ).scalar_one_or_none()
            last_epoch = ac_row.last_submission_epoch if ac_row and ac_row.last_submission_epoch else 0

            extracted_rating_history: list[dict] = []
            max_epoch = last_epoch

            async with AtCoderService() as ac_service:
                submissions_data = await ac_service.fetch_user_submissions(
                    handle,
                    from_second=max(0, last_epoch),
                )
                if submissions_data:
                    for raw in submissions_data:
                        epoch = int(raw.get("epoch_second") or 0)
                        if epoch > max_epoch:
                            max_epoch = epoch
                    await self._upsert_atcoder_submissions(user_id, submissions_data)

                extracted_rating_history = await ac_service.fetch_rating_history(
                    handle,
                    force_refresh=is_manual,
                )

            current_rating: int | None = ac_row.rating if ac_row else None
            max_rating: int | None = ac_row.max_rating if ac_row else None
            if extracted_rating_history:
                rated_values = [
                    r.get("new_rating")
                    for r in extracted_rating_history
                    if isinstance(r.get("new_rating"), int)
                ]
                if rated_values:
                    current_rating = rated_values[-1]
                    max_rating = max(rated_values)
            rank = atcoder_rank_from_rating(current_rating) if current_rating is not None else (ac_row.rank if ac_row else None)

            cf_handle_row = (
                await self.db.execute(select(CFHandle).where(CFHandle.user_id == user_id))
            ).scalar_one_or_none()
            cf_rated_count = (
                len(cf_handle_row.rating_history)
                if cf_handle_row and isinstance(cf_handle_row.rating_history, list)
                else 0
            )
            ac_rated_count = (
                len(extracted_rating_history)
                if extracted_rating_history
                else (
                    len(ac_row.rating_history)
                    if ac_row and isinstance(ac_row.rating_history, list)
                    else 0
                )
            )

            await self._update_atcoder_sync_status(
                user_id,
                "completed",
                rating_history=extracted_rating_history if extracted_rating_history else None,
                last_submission_epoch=max_epoch,
                rating=current_rating,
                max_rating=max_rating,
                rank=rank,
            )

            analytics_service = AnalyticsService(self.db)
            await analytics_service.generate_analytics(
                user_id,
                rated_contest_count=cf_rated_count + ac_rated_count,
            )

            from app.redis import CacheKey, redis_client
            await redis_client.delete(
                CacheKey.user_profile(user_id),
                CacheKey.user_activity(user_id),
                CacheKey.atcoder_sync_status(user_id),
            )

            if is_manual:
                from app.services.notification_service import NotificationService
                notif_service = NotificationService(self.db)
                await notif_service.create_notification(
                    user_id=user_id,
                    type="sync_status",
                    title="AtCoder Sync Complete",
                    message=f"Submissions and rating history for '{handle}' have been updated.",
                    link="/dashboard",
                )
        except Exception as e:
            logger.exception("AtCoder sync failed for user %s", user_id)
            await self._update_atcoder_sync_status(user_id, "failed", error=str(e))
            try:
                from app.services.notification_service import NotificationService
                notif_service = NotificationService(self.db)
                await notif_service.create_notification(
                    user_id=user_id,
                    type="sync_status",
                    title="AtCoder Sync Failed",
                    message=f"Could not sync with AtCoder handle '{handle}'.",
                    link="/settings",
                )
            except Exception:
                pass

    async def _update_atcoder_sync_status(
        self,
        user_id: str,
        status: str,
        error: str | None = None,
        rating_history: list | None = None,
        last_submission_epoch: int | None = None,
        rating: int | None = None,
        max_rating: int | None = None,
        rank: str | None = None,
    ) -> None:
        values: dict = {
            "sync_status": status,
            "last_synced_at": datetime.now(UTC),
            "sync_error": error,
        }
        if rating_history is not None:
            values["rating_history"] = rating_history
        if last_submission_epoch is not None:
            values["last_submission_epoch"] = last_submission_epoch
        if rating is not None:
            values["rating"] = rating
        if max_rating is not None:
            values["max_rating"] = max_rating
        if rank is not None:
            values["rank"] = rank

        stmt = (
            update(AtCoderHandle)
            .where(AtCoderHandle.user_id == user_id)
            .values(**values)
        )
        await self.db.execute(stmt)
        await self.db.commit()

    async def _upsert_atcoder_submissions(self, user_id: str, raw_submissions: list[dict]) -> None:
        import uuid

        from app.config import settings

        is_sqlite = settings.DATABASE_URL.startswith("sqlite")
        now = datetime.now(UTC)

        # Look up problem metadata (name, calibrated rating, tags) in chunks
        candidate_pids = sorted(
            {
                f"AC_{str(raw.get('problem_id')).strip()}"
                for raw in raw_submissions
                if raw.get("problem_id")
            }
        )
        problem_meta_map: dict[str, dict] = {}
        for i in range(0, len(candidate_pids), 500):
            batch_pids = candidate_pids[i:i + 500]
            res = await self.db.execute(
                select(Problem).where(Problem.platform_problem_id.in_(batch_pids))
            )
            for prob in res.scalars().all():
                problem_meta_map[prob.platform_problem_id] = {
                    "name": prob.name,
                    "rating": prob.rating,
                    "tags": prob.tags or [],
                }

        rows = []
        for raw in raw_submissions:
            try:
                raw_sub_id = raw.get("id")
                raw_prob_id = str(raw.get("problem_id") or "").strip()
                if raw_sub_id is None or not raw_prob_id:
                    continue

                contest_code = str(raw.get("contest_id") or "").strip().lower() or None
                parsed = parse_atcoder_problem_id(raw_prob_id)
                if parsed:
                    if not contest_code:
                        contest_code = parsed[0]
                    problem_index = parsed[1]
                else:
                    problem_index = (
                        raw_prob_id.rsplit("_", 1)[-1].upper()
                        if "_" in raw_prob_id
                        else "?"
                    )

                platform_prob_id = f"AC_{raw_prob_id}"
                meta = problem_meta_map.get(platform_prob_id)
                fallback_tags: list[str] = []
                if contest_code:
                    for prefix in ("abc", "arc", "agc", "ahc"):
                        if contest_code.startswith(prefix):
                            fallback_tags.append(prefix)
                            break

                epoch = int(raw.get("epoch_second") or 0)
                exec_time = raw.get("execution_time")
                rows.append({
                    "id": str(uuid.uuid4()),
                    "user_id": user_id,
                    "platform": "atcoder",
                    "external_submission_id": str(raw_sub_id),
                    "cf_submission_id": None,
                    "contest_id": None,
                    "contest_code": contest_code,
                    "problem_index": problem_index[:20],
                    "platform_problem_id": platform_prob_id,
                    "problem_name": meta["name"] if meta else raw_prob_id,
                    "problem_rating": meta["rating"] if meta else None,
                    "tags": meta["tags"] if meta else fallback_tags,
                    "verdict": normalize_atcoder_verdict(raw.get("result")),
                    "passed_test_count": 0,
                    "time_consumed_millis": int(exec_time) if isinstance(exec_time, (int, float)) else 0,
                    "memory_consumed_bytes": 0,
                    "creation_time": datetime.fromtimestamp(epoch, tz=UTC),
                    "created_at": now,
                    "updated_at": now,
                })
            except Exception as e:
                logger.warning("Skipping malformed AtCoder submission %s: %s", raw.get("id"), e)

        if not rows:
            return

        insert_fn = sqlite_insert if is_sqlite else pg_insert
        chunk_size = 500
        for i in range(0, len(rows), chunk_size):
            chunk = rows[i:i + chunk_size]
            stmt = insert_fn(Submission).values(chunk)
            stmt = stmt.on_conflict_do_update(
                index_elements=["platform", "external_submission_id"],
                set_={
                    "problem_name": stmt.excluded.problem_name,
                    "problem_rating": stmt.excluded.problem_rating,
                    "tags": stmt.excluded.tags,
                    "verdict": stmt.excluded.verdict,
                    "time_consumed_millis": stmt.excluded.time_consumed_millis,
                    "updated_at": now,
                },
            )
            await self.db.execute(stmt)

        await self.db.commit()
        logger.info("Upserted %d AtCoder submissions for user %s", len(rows), user_id)
