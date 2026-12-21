from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DiagnosticQuestion(StrictModel):
    id: str = Field(min_length=1)
    text: str = Field(min_length=10)


class WeeklyStudyItem(StrictModel):
    week: int = Field(ge=1, le=12)
    focus: str = Field(min_length=3)
    practice: str = Field(min_length=5)


class StudyPlanProposal(StrictModel):
    topic: str = Field(min_length=2)
    hours_per_week: int = Field(ge=1, le=40)
    weeks: int = Field(ge=1, le=12)
    diagnostic_level: Literal["inicial", "intermedio", "avanzado"]
    diagnostic_summary: str = Field(min_length=10)
    diagnostic_recommendation: str | None = Field(default=None, min_length=10, max_length=500)
    summary: str = Field(min_length=10)
    weekly_plan: list[WeeklyStudyItem] = Field(min_length=1, max_length=12)
    source_ids: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_weekly_plan(self) -> StudyPlanProposal:
        week_numbers = [item.week for item in self.weekly_plan]
        if week_numbers != list(range(1, self.weeks + 1)):
            raise ValueError("weekly_plan debe incluir exactamente las semanas indicadas, en orden")
        return self


class AgentDecision(StrictModel):
    action: Literal["tool", "final"]
    tool_name: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    result_kind: Literal["diagnosis", "plan"] | None = None
    questions: list[DiagnosticQuestion] = Field(default_factory=list)
    plan: StudyPlanProposal | None = None
    final_answer: str | None = None

    @model_validator(mode="after")
    def validate_decision_shape(self) -> AgentDecision:
        if self.action == "tool" and not self.tool_name:
            raise ValueError("Una decisión tool requiere tool_name")
        if self.action == "final" and self.result_kind is None:
            raise ValueError("Una decisión final requiere result_kind")
        return self
