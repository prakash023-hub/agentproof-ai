from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AnalysisRequest(StrictModel):
    expected_text: str = Field(min_length=1, max_length=500)


class AgentRequest(StrictModel):
    mode: Literal["deterministic", "gemini"] = "deterministic"
    send_evidence_to_model: bool = False


class PlanRequest(StrictModel):
    start_sec: FiniteFloat = Field(ge=0)
    end_sec: FiniteFloat = Field(gt=0)


class ApprovalRequest(StrictModel):
    reviewer: str = Field(min_length=2, max_length=160)
    confirmation: Literal["APPROVE"]
    reviewed_preview: Literal[True]


class ReviewRequest(StrictModel):
    report: dict


class Decision(StrictModel):
    finding_id: str
    action: Literal["propose_caption_overlay", "manual_review"]
    reason: str = Field(min_length=1, max_length=1500)


class Advice(StrictModel):
    decisions: list[Decision]


class Judge(StrictModel):
    decision: Literal["needs_review", "hold"]
    issues: list[str] = Field(max_length=20)
