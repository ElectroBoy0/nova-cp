from __future__ import annotations

import asyncio
import logging
import math
import time
from datetime import UTC, datetime
from typing import Any

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.services.rate_limiter import RateLimiter

logger = logging.getLogger(__name__)

_AC_CACHE: dict[str, tuple[Any, float]] = {}
_CACHE_TTL_SECONDS = 60.0

_AC_VERDICT_MAP: dict[str, str] = {
    "AC": "OK",
    "WA": "WRONG_ANSWER",
    "TLE": "TIME_LIMIT_EXCEEDED",
    "MLE": "MEMORY_LIMIT_EXCEEDED",
    "RE": "RUNTIME_ERROR",
    "CE": "COMPILATION_ERROR",
    "OLE": "OUTPUT_LIMIT_EXCEEDED",
    "QLE": "QUERY_LIMIT_EXCEEDED",
    "IE": "INTERNAL_ERROR",
    "WJ": "TESTING",
    "WR": "TESTING",
}


def calibrate_atcoder_difficulty(raw_difficulty: int | float | None) -> int | None:
    """
    Calibrate Kenkoooo difficulty values to strictly positive integers.
    Below 400, Kenkoooo uses a logistic transform that can be negative;
    map via `400 / exp((400 - d) / 400)` matching Kenkoooo's positive scale.
    """
    if raw_difficulty is None:
        return None
    d = float(raw_difficulty)
    if d < 400.0:
        return max(1, round(400.0 / math.exp((400.0 - d) / 400.0)))
    return int(round(d))


def atcoder_rank_from_rating(rating: int | None) -> str | None:
    """Map numeric AtCoder rating to official AtCoder color tier."""
    if rating is None:
        return None
    if rating < 400:
        return "gray"
    if rating < 800:
        return "brown"
    if rating < 1200:
        return "green"
    if rating < 1600:
        return "cyan"
    if rating < 2000:
        return "blue"
    if rating < 2400:
        return "yellow"
    if rating < 2800:
        return "orange"
    return "red"


def normalize_atcoder_verdict(result: str | None) -> str:
    """Normalize AtCoder verdict codes ('AC', 'WA', 'TLE', ...) to canonical verdicts."""
    if not result:
        return "UNKNOWN"
    code = result.strip().upper()
    return _AC_VERDICT_MAP.get(code, code)


def parse_atcoder_problem_id(problem_id: str) -> tuple[str, str] | None:
    """
    Extract (contest_code, problem_index) from an AtCoder problem ID.
    Examples: 'abc350_d' -> ('abc350', 'D'), 'AC_arc180_a' -> ('arc180', 'A').
    Rejects Codeforces identifiers like 'CF_2041_G'.
    """
    cleaned = problem_id.strip()
    if cleaned.lower().startswith("cf_"):
        return None
    if cleaned.lower().startswith("ac_"):
        cleaned = cleaned[3:]
    if "_" not in cleaned:
        return None
    contest_part, index_part = cleaned.rsplit("_", 1)
    if not contest_part or not index_part or not any(c.isalpha() for c in contest_part):
        return None
    return contest_part.lower(), index_part.upper()


class AtCoderService:
    """
    Async client for AtCoder problems, difficulties, submissions (via Kenkoooo API),
    and user contest rating history (via atcoder.jp).
    """

    KENKOOOO_RESOURCES_URL = "https://kenkoooo.com/atcoder/resources"
    KENKOOOO_API_URL = "https://kenkoooo.com/atcoder/atcoder-api/v3"
    ATCODER_BASE_URL = "https://atcoder.jp"

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client
        self._owns_client = client is None

    async def __aenter__(self) -> AtCoderService:
        if self._owns_client and self._client is None:
            self._client = httpx.AsyncClient(
                timeout=30.0,
                follow_redirects=True,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                    ),
                    "Accept-Encoding": "gzip, deflate",
                },
            )
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("AtCoderService must be used inside an async context manager.")
        return self._client

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        retry=retry_if_exception_type((httpx.RequestError, httpx.HTTPStatusError)),
        reraise=True,
    )
    async def _make_request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            await RateLimiter.wait_for_token("atcoder", req_per_second=1.0, timeout=15.0)
        except Exception:
            # Keep functioning cleanly if Redis rate limiter is unavailable
            await asyncio.sleep(0.25)

        response = await self.client.request(method, url, **kwargs)
        if response.status_code == 429 or response.status_code >= 500:
            logger.warning("AtCoder upstream %s for %s, retrying...", response.status_code, url)
            response.raise_for_status()
        return response

    async def verify_handle_exists(self, handle: str) -> bool:
        """
        Verify whether an AtCoder handle exists on atcoder.jp, falling back to
        Kenkoooo submissions if atcoder.jp blocks/rate-limits the profile page.
        """
        clean = handle.strip()
        if not clean:
            return False

        profile_url = f"{self.ATCODER_BASE_URL}/users/{clean}"
        try:
            resp = await self._make_request("GET", profile_url)
            if resp.status_code == 200:
                return True
            if resp.status_code == 404:
                return False
        except Exception as e:
            logger.debug("AtCoder profile page check fallback for %s: %s", clean, e)

        # Fallback: check Kenkoooo submissions or rating history
        try:
            hist = await self.fetch_rating_history(clean)
            if hist:
                return True
        except Exception:
            pass

        try:
            subs = await self.fetch_user_submissions(clean, from_second=0, max_pages=1)
            return len(subs) > 0
        except Exception:
            return False

    async def fetch_problems_with_models(self) -> list[dict[str, Any]]:
        """
        Fetch all AtCoder problems and their estimated difficulty models from Kenkoooo.
        Returns normalized dicts ready for ProblemService upsert.
        """
        problems_url = f"{self.KENKOOOO_RESOURCES_URL}/problems.json"
        models_url = f"{self.KENKOOOO_RESOURCES_URL}/problem-models.json"

        problems_resp = await self._make_request("GET", problems_url)
        problems_resp.raise_for_status()
        raw_problems = problems_resp.json()

        models_map: dict[str, dict[str, Any]] = {}
        try:
            models_resp = await self._make_request("GET", models_url)
            if models_resp.status_code == 200:
                parsed_models = models_resp.json()
                if isinstance(parsed_models, dict):
                    models_map = parsed_models
        except Exception as e:
            logger.warning("Failed to fetch Kenkoooo problem-models.json (non-fatal): %s", e)

        normalized: list[dict[str, Any]] = []
        if not isinstance(raw_problems, list):
            return normalized

        for item in raw_problems:
            if not isinstance(item, dict):
                continue
            ac_id = str(item.get("id") or "").strip()
            contest_code = str(item.get("contest_id") or "").strip().lower()
            raw_index = str(item.get("problem_index") or "").strip()
            name = str(item.get("name") or item.get("title") or ac_id).strip()

            if not ac_id or not contest_code:
                continue

            if not raw_index and "_" in ac_id:
                raw_index = ac_id.rsplit("_", 1)[-1]
            index = raw_index.upper()[:20] if raw_index else "?"

            model_info = models_map.get(ac_id) or {}
            raw_diff = model_info.get("difficulty")
            calibrated_rating = calibrate_atcoder_difficulty(raw_diff)

            # Infer concise contest-series tag (abc/arc/agc) when helpful
            tags: list[str] = []
            for prefix in ("abc", "arc", "agc", "ahc"):
                if contest_code.startswith(prefix):
                    tags.append(prefix)
                    break

            normalized.append(
                {
                    "platform": "atcoder",
                    "platform_problem_id": f"AC_{ac_id}",
                    "contest_id": None,
                    "contest_code": contest_code,
                    "index": index,
                    "name": name[:255],
                    "rating": calibrated_rating,
                    "tags": tags,
                    "url": f"{self.ATCODER_BASE_URL}/contests/{contest_code}/tasks/{ac_id}",
                    "solved_count": None,
                }
            )

        return normalized

    async def fetch_user_submissions(
        self,
        handle: str,
        from_second: int = 0,
        max_pages: int = 40,
    ) -> list[dict[str, Any]]:
        """
        Fetch user submissions incrementally from Kenkoooo v3 API (max 500 per page).
        """
        clean = handle.strip()
        if not clean:
            return []

        all_subs: list[dict[str, Any]] = []
        seen_ids: set[int] = set()
        cursor = max(0, int(from_second))

        for _ in range(max_pages):
            url = f"{self.KENKOOOO_API_URL}/user/submissions"
            resp = await self._make_request(
                "GET",
                url,
                params={"user": clean, "from_second": cursor},
            )
            if resp.status_code == 404:
                break
            resp.raise_for_status()
            batch = resp.json()
            if not isinstance(batch, list) or len(batch) == 0:
                break

            max_epoch = cursor
            new_in_batch = 0
            for sub in batch:
                if not isinstance(sub, dict):
                    continue
                sub_id = sub.get("id")
                if sub_id is None or sub_id in seen_ids:
                    continue
                seen_ids.add(sub_id)
                all_subs.append(sub)
                new_in_batch += 1
                epoch = int(sub.get("epoch_second") or 0)
                if epoch > max_epoch:
                    max_epoch = epoch

            if len(batch) < 500 or new_in_batch == 0:
                break

            # Advance cursor past the highest timestamp seen to guarantee progress
            cursor = max_epoch + 1 if max_epoch >= cursor else cursor + 1

        return all_subs

    async def fetch_rating_history(
        self, handle: str, force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """
        Fetch rated contest history from atcoder.jp/users/<handle>/history/json.
        Returns normalized contest history entries ordered chronologically.
        """
        clean = handle.strip()
        if not clean:
            return []

        cache_key = f"ac_history_{clean.lower()}"
        now = time.time()
        if force_refresh:
            _AC_CACHE.pop(cache_key, None)
        else:
            cached = _AC_CACHE.get(cache_key)
            if cached and (now - cached[1]) < _CACHE_TTL_SECONDS:
                return cached[0]

        url = f"{self.ATCODER_BASE_URL}/users/{clean}/history/json"
        try:
            resp = await self._make_request("GET", url)
            if resp.status_code == 404:
                return []
            resp.raise_for_status()
            raw_hist = resp.json()
            if not isinstance(raw_hist, list):
                return []

            extracted: list[dict[str, Any]] = []
            for r in raw_hist:
                if not isinstance(r, dict) or not r.get("IsRated"):
                    continue
                end_time_str = r.get("EndTime")
                epoch_ts: int | None = None
                if isinstance(end_time_str, str) and end_time_str:
                    try:
                        dt = datetime.fromisoformat(end_time_str)
                        epoch_ts = int(dt.astimezone(UTC).timestamp())
                    except ValueError:
                        epoch_ts = None

                contest_screen = str(r.get("ContestScreenName") or "")
                contest_code = contest_screen.split(".")[0] if contest_screen else None
                extracted.append(
                    {
                        "contest_code": contest_code,
                        "contest_name": r.get("ContestNameEn") or r.get("ContestName"),
                        "old_rating": r.get("OldRating"),
                        "new_rating": r.get("NewRating"),
                        "rank": r.get("Place"),
                        "performance": r.get("Performance"),
                        "time": epoch_ts,
                    }
                )

            _AC_CACHE[cache_key] = (extracted, now)
            return extracted
        except Exception as e:
            logger.warning("Failed to fetch AtCoder rating history for %s: %s", clean, e)
            cached = _AC_CACHE.get(cache_key)
            if not force_refresh and cached:
                return cached[0]
            return []
