from dama_coach.agent import propose_study_plan


def test_propose_study_plan_schema():
    plan = propose_study_plan("Gobernanza de Datos", 6)
    assert plan.hours_per_week == 6
