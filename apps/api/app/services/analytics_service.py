import logging
from collections import defaultdict
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.analytics import UserAnalytics
from app.models.daily_mission import DailyMission
from app.models.problem import Problem
from app.models.submission import Submission
from app.models.user import User

logger = logging.getLogger(__name__)


class AnalyticsService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def generate_analytics(self, user_id: str, rated_contest_count: int | None = None) -> None:
        """
        Calculates user analytics based on submissions and updates the database.
        """
        logger.info("Generating analytics for user %s", user_id)

        # 1. Fetch user to get timezone & linked handles
        user_query = (
            select(User)
            .options(selectinload(User.cf_handle), selectinload(User.atcoder_handle))
            .where(User.id == user_id)
        )
        user = (await self.db.execute(user_query)).scalar_one_or_none()
        if not user:
            logger.info("User %s not found. Skipping analytics generation.", user_id)
            return

        try:
            user_tz = ZoneInfo(user.timezone)
        except ZoneInfoNotFoundError:
            user_tz = ZoneInfo("UTC")

        # 2. Fetch all submissions for the user
        stmt = select(Submission).where(Submission.user_id == user_id).order_by(Submission.creation_time.asc())
        result = await self.db.execute(stmt)
        submissions = list(result.scalars().all())

        if not submissions:
            logger.info("No submissions found for user %s. Skipping analytics generation.", user_id)
            return

        solved_problems = set()
        solved_problem_ratings: dict[str, int | None] = {}
        contests_participated = set()
        topic_stats = defaultdict(lambda: {"solved": 0, "attempts": 0})
        verdict_stats: dict[str, int] = defaultdict(int)

        # For streak calculation
        active_days = set()

        for sub in submissions:
            is_ac = sub.verdict == "OK"
            verdict_stats[sub.verdict] += 1

            if is_ac:
                if sub.platform_problem_id:
                    problem_key = sub.platform_problem_id
                elif sub.contest_id is not None:
                    problem_key = f"{sub.platform}:{sub.contest_id}_{sub.problem_index}"
                elif sub.contest_code:
                    problem_key = f"{sub.platform}:{sub.contest_code}_{sub.problem_index}"
                else:
                    problem_key = f"{sub.platform}:{sub.problem_name}"
                solved_problems.add(problem_key)
                if problem_key not in solved_problem_ratings or (solved_problem_ratings[problem_key] is None and sub.problem_rating is not None):
                    solved_problem_ratings[problem_key] = sub.problem_rating

                # Active days are only when a problem is solved
                created_at = sub.creation_time
                if created_at.tzinfo is None:
                    created_at = created_at.replace(tzinfo=UTC)
                local_time = created_at.astimezone(user_tz)
                active_days.add(local_time.date())

            if sub.contest_id is not None:
                contests_participated.add(f"{sub.platform}:{sub.contest_id}")
            elif sub.contest_code:
                contests_participated.add(f"{sub.platform}:{sub.contest_code}")

            for tag in sub.tags or []:
                topic_stats[tag]["attempts"] += 1
                if is_ac:
                    topic_stats[tag]["solved"] += 1

        # Calculate rating distribution for distinct solved problems
        rating_distribution: dict[str, int] = defaultdict(int)
        for _, rating in solved_problem_ratings.items():
            if rating is not None and rating > 0:
                rating_distribution[str(rating)] += 1
            else:
                rating_distribution["Unrated"] += 1

        # 3. Calculate streak
        current_streak = 0
        max_streak = 0

        if active_days:
            sorted_days = sorted(active_days)
            current_streak = 1
            max_streak = 1
            streak_counter = 1

            for i in range(1, len(sorted_days)):
                diff = (sorted_days[i] - sorted_days[i-1]).days
                if diff == 1:
                    streak_counter += 1
                    max_streak = max(max_streak, streak_counter)
                elif diff > 1:
                    streak_counter = 1

            # If the last active day was more than 1 day ago, current streak is 0
            today = datetime.now(user_tz).date()
            current_streak = 0 if (today - sorted_days[-1]).days > 1 else streak_counter

        # 4. Check Daily Mission Completion
        today = datetime.now(user_tz).date()
        mission_query = select(DailyMission).where(
            DailyMission.user_id == user_id,
            DailyMission.mission_date == today,
        )
        daily_mission = (await self.db.execute(mission_query)).scalar_one_or_none()

        if daily_mission and not daily_mission.is_completed:
            # Look up problem by ID to match across Codeforces and AtCoder submissions
            prob_query = select(Problem).where(Problem.id == daily_mission.problem_id)
            mission_problem = (await self.db.execute(prob_query)).scalar_one_or_none()

            if mission_problem:
                match_filters = []
                if mission_problem.platform_problem_id:
                    match_filters.append(Submission.platform_problem_id == mission_problem.platform_problem_id)
                if mission_problem.contest_id is not None:
                    match_filters.append(
                        and_(
                            Submission.contest_id == mission_problem.contest_id,
                            Submission.problem_index == mission_problem.index,
                        )
                    )
                if mission_problem.contest_code:
                    match_filters.append(
                        and_(
                            Submission.contest_code == mission_problem.contest_code,
                            Submission.problem_index == mission_problem.index,
                        )
                    )
                if match_filters:
                    mission_prob_query = select(Submission).where(
                        Submission.user_id == user_id,
                        Submission.verdict == "OK",
                        or_(*match_filters),
                    )
                    mission_sub = (await self.db.execute(mission_prob_query)).first()
                    if mission_sub:
                        daily_mission.is_completed = True

        # 5. Topic Mastery & Recommendation
        # Find weakest topic (most attempts but lowest solve rate)
        # We'll just sort by solve rate ascending, minimum 5 attempts
        weakest_topic = None
        lowest_rate = 1.0

        for topic, stats in topic_stats.items():
            if stats["attempts"] >= 5:
                rate = stats["solved"] / stats["attempts"]
                if rate < lowest_rate:
                    lowest_rate = rate
                    weakest_topic = topic

        recommended_problem = None
        if weakest_topic:
            # We would ideally query a problem bank here.
            # For now, we'll mock a recommendation based on the weakest topic.
            recommended_problem = {
                "name": f"Practice {weakest_topic.title()}",
                "contestId": 1000,
                "index": "A",
                "rating": 1200,
                "topic": weakest_topic
            }

        # 6. Upsert UserAnalytics
        stmt = select(UserAnalytics).where(UserAnalytics.user_id == user_id)
        result = await self.db.execute(stmt)
        analytics = result.scalar_one_or_none()

        cf_hist_count = (
            len(user.cf_handle.rating_history)
            if user.cf_handle and isinstance(user.cf_handle.rating_history, list)
            else 0
        )
        ac_hist_count = (
            len(user.atcoder_handle.rating_history)
            if user.atcoder_handle and isinstance(user.atcoder_handle.rating_history, list)
            else 0
        )
        combined_hist_count = cf_hist_count + ac_hist_count
        final_contest_count = (
            rated_contest_count
            if rated_contest_count is not None
            else (combined_hist_count if combined_hist_count > 0 else len(contests_participated))
        )

        if analytics is None:
            analytics = UserAnalytics(
                user_id=user_id,
                total_solved=len(solved_problems),
                contest_count=final_contest_count,
                current_streak_days=current_streak,
                max_streak_days=max_streak,
                topic_mastery=dict(topic_stats),
                rating_distribution=dict(rating_distribution),
                verdict_distribution=dict(verdict_stats),
                recommended_problem=recommended_problem
            )
            self.db.add(analytics)
        else:
            analytics.total_solved = len(solved_problems)
            analytics.contest_count = final_contest_count
            analytics.current_streak_days = current_streak
            analytics.max_streak_days = max_streak
            analytics.topic_mastery = dict(topic_stats)
            analytics.rating_distribution = dict(rating_distribution)
            analytics.verdict_distribution = dict(verdict_stats)
            analytics.recommended_problem = recommended_problem

        await self.db.commit()
        logger.info("Analytics generated for user %s", user_id)
