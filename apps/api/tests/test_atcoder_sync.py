from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.analytics import UserAnalytics
from app.models.problem import Problem
from app.models.submission import Submission
from app.models.user import AtCoderHandle, CFHandle, User
from app.services.analytics_service import AnalyticsService
from app.services.atcoder_service import (
    atcoder_rank_from_rating,
    calibrate_atcoder_difficulty,
    normalize_atcoder_verdict,
    parse_atcoder_problem_id,
)
from app.services.problem_service import ProblemService
from app.services.sync_service import SyncService
from app.services.upsolve_service import UpsolveService
from app.services.user_service import UserService


def test_atcoder_helpers_calibration_and_parsing():
    assert calibrate_atcoder_difficulty(None) is None
    assert calibrate_atcoder_difficulty(1600) == 1600
    low = calibrate_atcoder_difficulty(-400)
    assert low is not None and low > 0

    assert atcoder_rank_from_rating(None) is None
    assert atcoder_rank_from_rating(399) == "gray"
    assert atcoder_rank_from_rating(800) == "green"
    assert atcoder_rank_from_rating(2000) == "yellow"
    assert atcoder_rank_from_rating(2950) == "red"

    assert normalize_atcoder_verdict("AC") == "OK"
    assert normalize_atcoder_verdict("wa") == "WRONG_ANSWER"
    assert normalize_atcoder_verdict("TLE") == "TIME_LIMIT_EXCEEDED"
    assert normalize_atcoder_verdict(None) == "UNKNOWN"

    assert parse_atcoder_problem_id("abc350_d") == ("abc350", "D")
    assert parse_atcoder_problem_id("AC_arc180_b") == ("arc180", "B")
    assert parse_atcoder_problem_id("typical90_a") == ("typical90", "A")
    assert parse_atcoder_problem_id("CF_2041_G") is None
    assert parse_atcoder_problem_id("1696B") is None


@pytest.mark.asyncio
async def test_sync_atcoder_problems_and_search(
    client: AsyncClient,
    db_session: AsyncSession,
    internal_headers: dict[str, str],
):
    mock_problems = [
        {
            "platform": "atcoder",
            "platform_problem_id": "AC_abc350_a",
            "contest_id": None,
            "contest_code": "abc350",
            "index": "A",
            "name": "Past ABCs",
            "rating": 55,
            "tags": ["abc"],
            "url": "https://atcoder.jp/contests/abc350/tasks/abc350_a",
            "solved_count": None,
        },
        {
            "platform": "atcoder",
            "platform_problem_id": "AC_abc350_d",
            "contest_id": None,
            "contest_code": "abc350",
            "index": "D",
            "name": "New Friends",
            "rating": 920,
            "tags": ["abc"],
            "url": "https://atcoder.jp/contests/abc350/tasks/abc350_d",
            "solved_count": None,
        },
    ]
    cf_problem = Problem(
        platform="codeforces",
        platform_problem_id="CF_2041_G",
        contest_id=2041,
        contest_code="2041",
        index="G",
        name="Summmon",
        rating=2400,
        tags=["binary search"],
        url="https://codeforces.com/contest/2041/problem/G",
        solved_count=1200,
    )
    db_session.add(cf_problem)
    await db_session.commit()

    with patch(
        "app.services.atcoder_service.AtCoderService.fetch_problems_with_models",
        new_callable=AsyncMock,
        return_value=mock_problems,
    ):
        sync_res = await client.post("/api/v1/problems/sync/atcoder", headers=internal_headers)
        assert sync_res.status_code == 202
        assert sync_res.json()["synced_count"] == 2

    # Filter list endpoint by platform
    list_res = await client.get("/api/v1/problems?platform=atcoder")
    assert list_res.status_code == 200
    items = list_res.json()["items"]
    assert len(items) == 2
    assert all(p["platform"] == "atcoder" for p in items)

    # Search by AtCoder ID pattern + platform filter
    search_res = await client.get("/api/v1/problems/search?q=abc350_d&platform=atcoder")
    assert search_res.status_code == 200
    results = search_res.json()["results"]
    assert len(results) >= 1
    assert results[0]["id"] == "abc350_d"
    assert results[0]["contest_code"] == "abc350"

    # Direct lookup by AtCoder code
    direct_res = await client.get("/api/v1/problems/abc350_d")
    assert direct_res.status_code == 200
    assert direct_res.json()["platform"] == "atcoder"
    assert direct_res.json()["name"] == "New Friends"


@pytest.mark.asyncio
async def test_atcoder_link_sync_and_cross_platform_isolation(
    client: AsyncClient,
    db_session: AsyncSession,
    internal_headers: dict[str, str],
):
    user = User(
        id="user-ac-iso-1",
        email="ac_iso@example.com",
        name="MultiPlatformUser",
        provider="github",
        provider_account_id="gh-ac-iso-1",
        onboarding_completed=True,
    )
    cf_handle = CFHandle(
        user_id=user.id,
        handle="cf_coder",
        rating=1500,
        max_rating=1550,
        rank="specialist",
        max_rank="specialist",
        rating_history=[{"contest_id": 1900, "new_rating": 1500}],
        sync_status="completed",
    )
    ac_problem = Problem(
        platform="atcoder",
        platform_problem_id="AC_abc350_d",
        contest_id=None,
        contest_code="abc350",
        index="D",
        name="New Friends",
        rating=920,
        tags=["abc"],
        url="https://atcoder.jp/contests/abc350/tasks/abc350_d",
    )
    db_session.add_all([user, cf_handle, ac_problem])
    await db_session.commit()

    # Seed 1 Codeforces submission
    sync_service = SyncService(db_session)
    await sync_service._upsert_submissions(
        user.id,
        [
            {
                "id": 990001,
                "contestId": 1900,
                "creationTimeSeconds": int(datetime(2026, 8, 1, tzinfo=UTC).timestamp()),
                "verdict": "OK",
                "passedTestCount": 10,
                "timeConsumedMillis": 45,
                "memoryConsumedBytes": 1024,
                "problem": {"index": "A", "name": "CF Warmup", "rating": 900, "tags": ["math"]},
            }
        ],
    )

    mock_ac_history = [
        {
            "contest_code": "abc350",
            "contest_name": "AtCoder Beginner Contest 350",
            "old_rating": 0,
            "new_rating": 850,
            "rank": 1200,
            "performance": 1100,
            "time": int(datetime(2026, 8, 2, tzinfo=UTC).timestamp()),
        }
    ]
    mock_ac_subs = [
        {
            "id": 990001,  # Identical numeric ID to CF submission — must NOT collide!
            "epoch_second": int(datetime(2026, 8, 2, tzinfo=UTC).timestamp()),
            "problem_id": "abc350_d",
            "contest_id": "abc350",
            "user_id": "tourist",
            "language": "C++ 20",
            "point": 400.0,
            "length": 512,
            "result": "AC",
            "execution_time": 32,
        }
    ]

    with (
        patch(
            "app.services.atcoder_service.AtCoderService.verify_handle_exists",
            new_callable=AsyncMock,
            return_value=True,
        ),
        patch(
            "app.services.atcoder_service.AtCoderService.fetch_rating_history",
            new_callable=AsyncMock,
            return_value=mock_ac_history,
        ),
        patch(
            "app.services.atcoder_service.AtCoderService.fetch_user_submissions",
            new_callable=AsyncMock,
            return_value=mock_ac_subs,
        ),
    ):
        link_res = await client.post(
            f"/api/v1/users/{user.id}/atcoder-handle",
            json={"handle": "ac_hero"},
            headers=internal_headers,
        )
        assert link_res.status_code == 200
        body = link_res.json()
        assert body["atcoder_handle"]["handle"] == "ac_hero"
        assert body["atcoder_handle"]["rating"] == 850
        assert body["atcoder_handle"]["rank"] == "green"

        await sync_service.run_atcoder_sync(user.id, "ac_hero", is_manual=False)

    # Re-running CF sync must NOT wipe AtCoder submissions
    await sync_service._upsert_submissions(
        user.id,
        [
            {
                "id": 990001,
                "contestId": 1900,
                "creationTimeSeconds": int(datetime(2026, 8, 1, tzinfo=UTC).timestamp()),
                "verdict": "OK",
                "passedTestCount": 10,
                "timeConsumedMillis": 45,
                "memoryConsumedBytes": 1024,
                "problem": {"index": "A", "name": "CF Warmup", "rating": 900, "tags": ["math"]},
            }
        ],
    )

    all_subs = (
        (await db_session.execute(select(Submission).where(Submission.user_id == user.id)))
        .scalars()
        .all()
    )
    assert len(all_subs) == 2
    assert {s.platform for s in all_subs} == {"codeforces", "atcoder"}

    ac_sub = next(s for s in all_subs if s.platform == "atcoder")
    assert ac_sub.problem_name == "New Friends"
    assert ac_sub.problem_rating == 920
    assert ac_sub.verdict == "OK"
    assert ac_sub.contest_code == "abc350"

    # Analytics combines CF + AtCoder solved & rated contest counts cleanly
    analytics = (
        await db_session.execute(select(UserAnalytics).where(UserAnalytics.user_id == user.id))
    ).scalar_one()
    assert analytics.total_solved == 2
    assert analytics.contest_count == 2  # 1 CF + 1 AtCoder rated contest

    # CF UpsolveService must ignore AtCoder submissions without casting errors
    upsolve_res = await UpsolveService(db_session).generate_upsolve_queue(user.id)
    assert upsolve_res["status"] == "success"

    # Search status marks both CF and AtCoder problems as solved
    search_res = await ProblemService(db_session).search_problems(query="abc350_d", user_id=user.id)
    assert search_res[0][0]["status"] == "solved"

    # Check AtCoder cursor was updated
    ac_row = (
        await db_session.execute(select(AtCoderHandle).where(AtCoderHandle.user_id == user.id))
    ).scalar_one()
    assert ac_row.last_submission_epoch == int(datetime(2026, 8, 2, tzinfo=UTC).timestamp())
    assert ac_row.sync_status == "completed"

    # Delinking CF keeps AtCoder handle & AtCoder submission intact
    user_service = UserService(db_session)
    updated_user = await user_service.delink_cf_handle(user.id)
    assert updated_user.cf_handle is None
    assert updated_user.atcoder_handle is not None
    assert updated_user.onboarding_completed is True

    remaining_subs = (
        (await db_session.execute(select(Submission).where(Submission.user_id == user.id)))
        .scalars()
        .all()
    )
    assert len(remaining_subs) == 1
    assert remaining_subs[0].platform == "atcoder"

    # Delinking AtCoder via HTTP removes remaining AtCoder handle & data cleanly
    delink_res = await client.delete(
        f"/api/v1/users/{user.id}/atcoder-handle",
        headers=internal_headers,
    )
    assert delink_res.status_code == 200
    assert delink_res.json()["atcoder_handle"] is None
    assert delink_res.json()["onboarding_completed"] is False

    # Re-run generate_analytics when 0 submissions exist should not raise
    await AnalyticsService(db_session).generate_analytics(user.id)
