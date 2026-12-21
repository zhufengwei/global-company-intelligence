from typing import Literal

from pydantic import BaseModel, Field


class ReviewDecisionRequest(BaseModel):
    reviewer: str = Field(min_length=1, max_length=200)
    decision: Literal["accepted", "rejected", "needs_more_evidence"]
    rationale: str = Field(min_length=1, max_length=4000)
    before_value: dict | None = None
    after_value: dict | None = None
