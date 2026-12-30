import logging
import re
from typing import Any

from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.problem import Problem
from app.services.atcoder_service import AtCoderService
from app.services.codeforces_service import CodeforcesService

logger = logging.getLogger(__name__)

class ProblemService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _upsert_problem_batches(
        self,
        rows: list[dict[str, Any]],
        update_fields: tuple[str, ...],
        batch_size: int = 500,
    ) -> int:
        if not rows:
            return 0

        is_sqlite = settings.DATABASE_URL.startswith("sqlite")
        insert_fn = sqlite_insert if is_sqlite else pg_insert
        upserted = 0

        for i in range(0, len(rows), batch_size):
            batch = rows[i:i + batch_size]
            stmt = insert_fn(Problem).values(batch)
            set_dict = {field: getattr(stmt.excluded, field) for field in update_fields}
            stmt = stmt.on_conflict_do_update(
                index_elements=["platform_problem_id"],
                set_=set_dict,
            )
            await self.db.execute(stmt)
            await self.db.commit()
            upserted += len(batch)

        return upserted

    async def sync_all_problems(self) -> dict[str, Any]:
        """
        Fetches the complete problemset from Codeforces and upserts it into the DB.
        """
        logger.info("Starting global problem sync from Codeforces")
        try:
            async with CodeforcesService() as cf:
                cf_problems = await cf.fetch_problemset()

            if not cf_problems:
                logger.warning("No problems returned from Codeforces API")
                return {"status": "error", "message": "Failed to fetch problems from CF"}

            values = []
            for p in cf_problems:
                contest_id = p.get("contestId")
                index = p.get("index")
                if not contest_id or not index:
                    continue

                platform_id = f"CF_{contest_id}_{index}"
                url = f"https://codeforces.com/contest/{contest_id}/problem/{index}"

                values.append({
                    "platform": "codeforces",
                    "platform_problem_id": platform_id,
                    "contest_id": contest_id,
                    "contest_code": str(contest_id),
                    "index": index,
                    "name": p.get("name", "Unknown"),
                    "rating": p.get("rating"),
                    "tags": p.get("tags", []),
                    "url": url,
                    "solved_count": p.get("solvedCount", 0),
                })

            upserted = await self._upsert_problem_batches(
                values,
                update_fields=("name", "rating", "tags", "url", "solved_count", "contest_code"),
            )

            logger.info("Successfully synced %d Codeforces problems", upserted)
            return {"status": "success", "synced_count": upserted}

        except Exception as e:
            logger.exception("Error syncing Codeforces problems: %s", e)
            await self.db.rollback()
            return {"status": "error", "message": str(e)}

    async def sync_atcoder_problems(self) -> dict[str, Any]:
        """
        Fetches all AtCoder problems + Kenkoooo difficulty models and upserts them into the DB.
        """
        logger.info("Starting global problem sync from AtCoder (Kenkoooo)")
        try:
            async with AtCoderService() as ac:
                ac_problems = await ac.fetch_problems_with_models()

            if not ac_problems:
                logger.warning("No problems returned from Kenkoooo API")
                return {"status": "error", "message": "Failed to fetch problems from AtCoder"}

            upserted = await self._upsert_problem_batches(
                ac_problems,
                update_fields=("contest_code", "index", "name", "rating", "tags", "url"),
            )

            logger.info("Successfully synced %d AtCoder problems", upserted)
            return {"status": "success", "synced_count": upserted}

        except Exception as e:
            logger.exception("Error syncing AtCoder problems: %s", e)
            await self.db.rollback()
            return {"status": "error", "message": str(e)}

    async def get_problems(
        self,
        platform: str | None = None,
        min_rating: int | None = None,
        max_rating: int | None = None,
        tags: list[str] | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0
    ) -> tuple[list[Problem], int]:
        """
        Query problems with various filters.
        Returns (problems_list, total_count).
        """
        query = select(Problem)

        # Apply filters
        if platform:
            query = query.where(Problem.platform == platform)
        if min_rating is not None:
            query = query.where(Problem.rating >= min_rating)
        if max_rating is not None:
            query = query.where(Problem.rating <= max_rating)
        if tags:
            # PostgreSQL JSONB contains operator ?& (has all keys)
            query = query.where(Problem.tags.contains(tags))
        if search:
            query = query.where(Problem.name.ilike(f"%{search}%"))

        # Get total count
        from sqlalchemy import func
        count_query = select(func.count()).select_from(query.subquery())
        total_count_result = await self.db.execute(count_query)
        total_count = total_count_result.scalar_one_or_none() or 0

        # Apply sorting and pagination (nullslast keeps AtCoder contest_id=None after numbered CF contests or alongside contest_code)
        query = query.order_by(
            Problem.contest_id.desc().nullslast(),
            Problem.contest_code.desc().nullslast(),
            Problem.index.asc(),
        )
        query = query.limit(limit).offset(offset)

        result = await self.db.execute(query)
        problems = list(result.scalars().all())

        return problems, total_count

    async def search_problems(
        self,
        query: str = "",
        limit: int = 20,
        offset: int = 0,
        user_id: str | None = None,
        platform: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """
        Fast search across problems by Problem ID (e.g. 2041G, abc350_d), title, tags, and rating.
        Annotates each result with the user's solved/attempted status if user_id is provided.
        """
        from app.models.submission import Submission

        clean_q = query.strip()
        stmt = select(Problem)
        if platform and platform != "all":
            stmt = stmt.where(Problem.platform == platform)

        if clean_q:
            # 1. Check for exact CF Problem ID pattern (e.g., "2041G", "2041 g", "1705B", "CF_2041_G")
            id_match = re.match(r"^(?:cf[_\-\s]*)?(\d+)\s*[-_]?\s*([a-zA-Z]\d*)$", clean_q, re.IGNORECASE)

            # 2. Check for AtCoder Problem ID pattern (e.g., "abc350_d", "abc350d", "ac_abc350_d", "typical90_a")
            ac_match = re.match(
                r"^(?:ac[_\-\s]*)?([a-z]{2,5}\d{1,4})[_\-\s]*([a-z]\d*)$",
                clean_q,
                re.IGNORECASE,
            ) or re.match(
                r"^(?:ac[_\-\s]*)?([a-z0-9]+)_([a-z0-9]+)$",
                clean_q,
                re.IGNORECASE,
            )

            # 3. Check for pure number query (could be contest ID or rating, e.g. "2041" or "1600")
            num_match = re.match(r"^(\d+)$", clean_q)

            conditions = []

            if id_match:
                cid = int(id_match.group(1))
                pidx = id_match.group(2).upper()
                conditions.append(
                    and_(
                        Problem.contest_id == cid,
                        func.upper(Problem.index) == pidx
                    )
                )

            if ac_match:
                ac_code = ac_match.group(1).lower()
                ac_idx = ac_match.group(2).upper()
                conditions.append(
                    and_(
                        Problem.platform == "atcoder",
                        Problem.contest_code == ac_code,
                        func.upper(Problem.index) == ac_idx,
                    )
                )

            # Multi-token matching (e.g., "dp 1600", "tree 1400", "greedy easy")
            tokens = clean_q.split()
            if len(tokens) > 1:
                token_conditions = []
                for token in tokens:
                    if token.isdigit() and 800 <= int(token) <= 3500 and int(token) % 100 == 0:
                        token_conditions.append(
                            or_(
                                Problem.rating == int(token),
                                Problem.contest_id == int(token),
                                Problem.name.ilike(f"%{token}%")
                            )
                        )
                    else:
                        token_conditions.append(
                            or_(
                                Problem.name.ilike(f"%{token}%"),
                                cast(Problem.tags, String).ilike(f"%{token}%"),
                                Problem.contest_code.ilike(f"%{token}%"),
                                func.lower(Problem.index) == token.lower()
                            )
                        )
                conditions.append(and_(*token_conditions))

            # General text search (name, tags, contest_code, platform_problem_id)
            general_or = [
                Problem.name.ilike(f"%{clean_q}%"),
                cast(Problem.tags, String).ilike(f"%{clean_q}%"),
                Problem.contest_code.ilike(f"%{clean_q}%"),
                Problem.platform_problem_id.ilike(f"%{clean_q}%"),
            ]

            if num_match:
                val = int(num_match.group(1))
                general_or.append(Problem.contest_id == val)
                if 400 <= val <= 4000:
                    general_or.append(Problem.rating == val)

            conditions.append(or_(*general_or))

            stmt = stmt.where(or_(*conditions))

        # Count total
        count_stmt = select(func.count()).select_from(stmt.subquery())
        total = (await self.db.execute(count_stmt)).scalar_one_or_none() or 0

        # Order by contest ID desc (or contest_code desc for non-numeric), then index
        stmt = stmt.order_by(
            Problem.contest_id.desc().nullslast(),
            Problem.contest_code.desc().nullslast(),
            Problem.index.asc(),
        )
        stmt = stmt.limit(limit).offset(offset)

        problems = list((await self.db.execute(stmt)).scalars().all())

        # If user_id is provided, check user's submission status across platforms
        user_status_map: dict[str, str] = {}
        if user_id and problems:
            platform_ids = [p.platform_problem_id for p in problems if p.platform_problem_id]
            cf_keys = [(p.contest_id, p.index) for p in problems if p.contest_id is not None]
            ac_keys = [
                (p.contest_code, p.index)
                for p in problems
                if p.platform == "atcoder" and p.contest_code
            ]
            match_clauses = []
            if platform_ids:
                match_clauses.append(Submission.platform_problem_id.in_(platform_ids))
            if cf_keys:
                match_clauses.extend(
                    and_(
                        Submission.platform == "codeforces",
                        Submission.contest_id == cid,
                        Submission.problem_index == pidx,
                    )
                    for cid, pidx in cf_keys
                )
            if ac_keys:
                match_clauses.extend(
                    and_(
                        Submission.platform == "atcoder",
                        Submission.contest_code == ccode,
                        Submission.problem_index == pidx,
                    )
                    for ccode, pidx in ac_keys
                )

            if match_clauses:
                sub_stmt = select(
                    Submission.platform,
                    Submission.platform_problem_id,
                    Submission.contest_id,
                    Submission.contest_code,
                    Submission.problem_index,
                    Submission.verdict,
                ).where(
                    Submission.user_id == user_id,
                    or_(*match_clauses),
                )
                sub_res = await self.db.execute(sub_stmt)
                for row in sub_res.all():
                    candidate_keys: list[str] = []
                    if row.platform_problem_id:
                        candidate_keys.append(row.platform_problem_id)
                    if row.contest_id is not None:
                        candidate_keys.append(f"{row.platform}:{row.contest_id}_{row.problem_index}")
                    if row.contest_code:
                        candidate_keys.append(f"{row.platform}:{row.contest_code}_{row.problem_index}")
                    for key in candidate_keys:
                        if row.verdict == "OK":
                            user_status_map[key] = "solved"
                        elif key not in user_status_map:
                            user_status_map[key] = "attempted"

        results = []
        for p in problems:
            if user_id:
                status = (
                    user_status_map.get(p.platform_problem_id)
                    or (
                        user_status_map.get(f"{p.platform}:{p.contest_id}_{p.index}")
                        if p.contest_id is not None
                        else None
                    )
                    or (
                        user_status_map.get(f"{p.platform}:{p.contest_code}_{p.index}")
                        if p.contest_code
                        else None
                    )
                    or "unattempted"
                )
            else:
                status = None

            if p.contest_id is not None:
                prob_display_id = f"{p.contest_id}{p.index}"
            elif p.platform == "atcoder" and p.platform_problem_id and p.platform_problem_id.startswith("AC_"):
                prob_display_id = p.platform_problem_id[3:]
            elif p.contest_code:
                prob_display_id = f"{p.contest_code}_{p.index.lower()}"
            else:
                prob_display_id = p.index

            results.append({
                "id": prob_display_id,
                "problem_id": str(p.id),
                "platform": p.platform,
                "platform_problem_id": p.platform_problem_id,
                "contest_id": p.contest_id,
                "contest_code": p.contest_code,
                "index": p.index,
                "name": p.name,
                "title": p.name,
                "rating": p.rating,
                "tags": p.tags or [],
                "url": p.url,
                "solved_count": p.solved_count,
                "status": status,
            })

        return results, total
