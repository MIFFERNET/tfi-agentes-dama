from .schemas import StudyPlanProposal


def propose_study_plan(topic: str, hours_per_week: int) -> StudyPlanProposal:
    return StudyPlanProposal(
        topic=topic,
        hours_per_week=hours_per_week,
        summary="Propuesta pendiente de aprobación HITL.",
    )
