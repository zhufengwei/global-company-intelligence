from typing import Literal

from pydantic import BaseModel, Field


class ReviewDecisionRequest(BaseModel):
    reviewer: str = Field(min_length=1, max_length=200)
    decision: Literal["accepted", "rejected", "needs_more_evidence"]
    rationale: str = Field(min_length=1, max_length=4000)
    before_value: dict | None = None
    after_value: dict | None = None



class CollectionJobCreateRequest(BaseModel):
    source_code: str = Field(min_length=1, max_length=80)
    parameters: dict = Field(default_factory=dict)
    priority: int = Field(default=100, ge=0, le=1000)
