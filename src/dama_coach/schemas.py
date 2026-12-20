from pydantic import BaseModel, Field


class StudyPlanProposal(BaseModel):
    topic: str = Field(min_length=2)
    hours_per_week: int = Field(ge=1, le=40)
    summary: str = Field(min_length=5)
