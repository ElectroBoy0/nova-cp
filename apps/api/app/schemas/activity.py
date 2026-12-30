from datetime import date

from pydantic import BaseModel


class ProblemRef(BaseModel):
    name: str
    platform: str = "codeforces"
    contest_id: int | None
    contest_code: str | None = None
    index: str
    rating: int | None

class DayActivity(BaseModel):
    date: date
    solved_count: int
    max_rating: int | None
    problems: list[ProblemRef]

class ActivitySummary(BaseModel):
    current_streak: int
    longest_streak: int
    total_solved: int
    active_days: int

class ActivityHeatmapResponse(BaseModel):
    days: dict[str, DayActivity]  # Keyed by YYYY-MM-DD
    summary: ActivitySummary
