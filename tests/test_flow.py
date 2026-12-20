import json
from pathlib import Path

import pytest

from dama_coach.agent import AgentProtocolError, run_agent
from dama_coach.memory import RunConflictError, StudyPlanStore
from dama_coach.schemas import (
    DiagnosticQuestion,
    StudyPlanProposal,
    WeeklyStudyItem,
)
from dama_coach.tools import get_diagnostic_questions, search_material

KB_PATH = Path(__file__).resolve().parents[1] / "data" / "dama_kb.md"
SKILL_PATH = Path(__file__).resolve().parents[1] / "skills" / "exam-coach" / "SKILL.md"
GOVERNANCE_SOURCE_ID = search_material(
    "Gobernanza de Datos",
    kb_path=KB_PATH,
)["hits"][0]["source_id"]


class ScriptedModel:
    def __init__(self, decisions):
        self.decisions = list(decisions)

    def generate_json(self, prompt, *, system_instruction):
        assert prompt
        assert system_instruction
        if not self.decisions:
            raise AssertionError("El agente hizo más llamadas al modelo de las esperadas")
        return json.dumps(self.decisions.pop(0), ensure_ascii=False)


def _diagnosis_decisions(topic):
    question_data = get_diagnostic_questions(topic)["questions"]
    search_query = "Gobernanza de Datos" if "Gobernanza" in topic else topic
    return [
        {"action": "tool", "tool_name": "search_material", "arguments": {"query": search_query}},
        {"action": "tool", "tool_name": "get_diagnostic_questions", "arguments": {"topic": topic}},
        {
            "action": "final",
            "result_kind": "diagnosis",
            "questions": question_data,
            "final_answer": "Respondé con tus propias palabras; las respuestas orientan el plan.",
        },
    ]


def _plan_decisions(topic):
    query = "Gobernanza de Datos" if "Gobernanza" in topic else topic
    hit = search_material(query, kb_path=KB_PATH)["hits"][0]
    return [
        {"action": "tool", "tool_name": "search_material", "arguments": {"query": query}},
        {
            "action": "final",
            "result_kind": "plan",
            "final_answer": "Plan inicial sujeto a tu revisión.",
            "plan": {
                "topic": topic,
                "hours_per_week": 3,
                "weeks": 2,
                "diagnostic_level": "intermedio",
                "diagnostic_summary": "Explica conceptos básicos y conviene practicar su aplicación.",
                "summary": "Aplicar los conceptos del tema a situaciones de negocio.",
                "weekly_plan": [
                    {"week": 1, "focus": "Conceptos y roles", "practice": "Mapear roles y decisiones en un caso."},
                    {"week": 2, "focus": "Aplicación", "practice": "Proponer una política y una métrica de seguimiento."},
                ],
                "source_ids": [hit["source_id"]],
            },
        },
    ]


def test_material_and_diagnostic_tools_return_validated_domain_results():
    material = search_material("gobernanza responsabilidades", kb_path=KB_PATH)
    english_query = search_material("What is Data Governance in DAMA?", kb_path=KB_PATH)
    questions = get_diagnostic_questions("Gobernanza de Datos")

    assert material["hits"][0]["title"] == "3. Roles y responsabilidades clave"
    assert english_query["hits"][0]["title"] == "1. Definición y propósito"
    assert len(questions["questions"]) == 3
    from dama_coach.tools import execute_tool

    invalid = execute_tool("search_material", {"query": "x"}, kb_path=KB_PATH)
    extra_argument = execute_tool(
        "search_material",
        {"query": "gobernanza", "unexpected": True},
        kb_path=KB_PATH,
    )
    assert invalid["ok"] is False
    assert extra_argument["ok"] is False
    with pytest.raises(ValueError, match="fuera del alcance"):
        get_diagnostic_questions("Calidad de Datos")


def test_agent_selects_tools_and_validates_retrieved_evidence():
    topic = "Gobernanza de Datos"
    diagnosis = run_agent(
        f"Diagnosticar {topic}",
        ScriptedModel(_diagnosis_decisions(topic)),
        stage="diagnosis",
        kb_path=KB_PATH,
        skill_path=SKILL_PATH,
    )
    plan_decisions = _plan_decisions(topic)
    expected_source_ids = plan_decisions[-1]["plan"]["source_ids"]
    plan = run_agent(
        f"Proponer un plan de estudio para {topic}",
        ScriptedModel(plan_decisions),
        stage="plan",
        prior_observations=diagnosis.observations,
        diagnostic_answers={"governance-purpose": "Alinear decisiones y responsabilidades."},
        expected_topic=topic,
        expected_hours_per_week=3,
        kb_path=KB_PATH,
        skill_path=SKILL_PATH,
    )

    selected_tools = {
        event["tool"]
        for result in (diagnosis, plan)
        for event in result.trace
        if event["event"] == "observation"
    }
    assert selected_tools == {"search_material", "get_diagnostic_questions"}
    assert plan.proposal is not None
    assert plan.proposal.source_ids == expected_source_ids


def test_agent_accepts_tool_decision_wrapped_in_tool_key():
    topic = "Gobernanza de Datos"
    decisions = _diagnosis_decisions(topic)
    decisions[0] = {"tool": decisions[0]}

    result = run_agent(
        f"Diagnosticar {topic}",
        ScriptedModel(decisions),
        stage="diagnosis",
        kb_path=KB_PATH,
        skill_path=SKILL_PATH,
    )

    assert result.questions
    assert result.trace[0]["decision"]["tool_name"] == "search_material"


def test_diagnosis_recovers_when_agent_finalizes_before_searching():
    topic = "Gobernanza de Datos"
    questions = get_diagnostic_questions(topic)["questions"]
    decisions = [
        {"action": "tool", "tool_name": "get_diagnostic_questions", "arguments": {"topic": topic}},
        {
            "action": "final",
            "result_kind": "diagnosis",
            "questions": questions,
            "final_answer": "Contestá estas preguntas para orientar el plan.",
        },
        {"action": "tool", "tool_name": "search_material", "arguments": {"query": topic}},
        {
            "action": "final",
            "result_kind": "diagnosis",
            "questions": questions,
            "final_answer": "Contestá estas preguntas para orientar el plan.",
        },
    ]

    result = run_agent(
        f"Diagnosticar {topic}",
        ScriptedModel(decisions),
        stage="diagnosis",
        kb_path=KB_PATH,
        skill_path=SKILL_PATH,
    )

    assert result.questions
    guard = next(event for event in result.trace if event["event"] == "guard")
    assert "search_material" in guard["error"]
    assert result.observations[-1]["tool"] == "search_material"
    assert result.observations[-1]["data"]["hits"]


def test_tool_failure_is_visible_and_agent_can_recover():
    topic = "Gobernanza de Datos"
    decisions = [
        {"action": "tool", "tool_name": "search_material", "arguments": {"query": "x"}},
        {"action": "tool", "tool_name": "search_material", "arguments": {"query": "gobernanza de datos"}},
        {"action": "tool", "tool_name": "get_diagnostic_questions", "arguments": {"topic": topic}},
        {
            "action": "final",
            "result_kind": "diagnosis",
            "questions": get_diagnostic_questions(topic)["questions"],
            "final_answer": "Contestá estas preguntas para orientar el plan.",
        },
    ]
    result = run_agent(
        "Quiero estudiar Gobernanza de Datos",
        ScriptedModel(decisions),
        stage="diagnosis",
        kb_path=KB_PATH,
        skill_path=SKILL_PATH,
    )

    assert result.trace[1]["observation"]["ok"] is False
    assert result.trace[1]["observation"]["error"]
    assert result.questions


def test_agent_rejects_sources_it_did_not_retrieve():
    topic = "Gobernanza de Datos"
    diagnosis = run_agent(
        f"Diagnosticar {topic}",
        ScriptedModel(_diagnosis_decisions(topic)),
        stage="diagnosis",
        kb_path=KB_PATH,
        skill_path=SKILL_PATH,
    )
    decisions = _plan_decisions(topic)
    decisions[-1]["plan"]["source_ids"] = ["invented-source"]

    with pytest.raises(AgentProtocolError, match="fuentes"):
        run_agent(
            f"Proponer un plan de estudio para {topic}",
            ScriptedModel(decisions),
            stage="plan",
            prior_observations=diagnosis.observations,
            diagnostic_answers={"governance-purpose": "Alinear decisiones."},
            expected_topic=topic,
            expected_hours_per_week=3,
            kb_path=KB_PATH,
            skill_path=SKILL_PATH,
        )


def test_agent_rejects_plan_that_changes_requested_hours():
    topic = "Gobernanza de Datos"
    diagnosis = run_agent(
        f"Diagnosticar {topic}",
        ScriptedModel(_diagnosis_decisions(topic)),
        stage="diagnosis",
        kb_path=KB_PATH,
        skill_path=SKILL_PATH,
    )

    with pytest.raises(AgentProtocolError, match="horas semanales"):
        run_agent(
            f"Proponer un plan de estudio para {topic}",
            ScriptedModel(_plan_decisions(topic)),
            stage="plan",
            prior_observations=diagnosis.observations,
            diagnostic_answers={"governance-purpose": "Alinear decisiones."},
            expected_topic=topic,
            expected_hours_per_week=4,
            kb_path=KB_PATH,
            skill_path=SKILL_PATH,
        )


def test_hitl_edit_requires_new_approval_and_persists_progress(tmp_path):
    store = StudyPlanStore(tmp_path / "study.sqlite")
    diagnosis = run_agent(
        "Diagnosticar Gobernanza de Datos",
        ScriptedModel(_diagnosis_decisions("Gobernanza de Datos")),
        stage="diagnosis",
        kb_path=KB_PATH,
        skill_path=SKILL_PATH,
    )
    run_id = store.create_diagnosis(
        learner_id="alumna-1",
        topic="Gobernanza de Datos",
        hours_per_week=3,
        diagnosis_answer=diagnosis.answer,
        questions=diagnosis.questions,
        source_ids=[GOVERNANCE_SOURCE_ID],
        observations=diagnosis.observations,
        trace=diagnosis.trace,
        usage=diagnosis.usage,
    )
    proposal = StudyPlanProposal(
        topic="Gobernanza de Datos",
        hours_per_week=3,
        weeks=2,
        diagnostic_level="intermedio",
        diagnostic_summary="Comprende roles y necesita reforzar la aplicación.",
        summary="Aplicar gobernanza de datos a un caso realista.",
        weekly_plan=[
            WeeklyStudyItem(week=1, focus="Roles", practice="Definir responsables en un caso."),
            WeeklyStudyItem(week=2, focus="Políticas", practice="Diseñar una política medible."),
        ],
        source_ids=[GOVERNANCE_SOURCE_ID],
    )
    pending = store.set_pending_proposal(
        run_id,
        proposal,
        diagnostic_answers={"governance-purpose": "Alinear las decisiones."},
        plan_answer="Plan sujeto a aprobación.",
        trace=[],
        usage=[],
    )

    edited = store.edit_proposal(
        run_id,
        expected_version=pending["proposal_version"],
        expected_hash=pending["proposal_hash"],
        changes={"summary": "Aplicar gobernanza de datos a un caso de una organización."},
        actor="alumna-1",
    )
    with pytest.raises(RunConflictError):
        store.approve(
            run_id,
            expected_version=pending["proposal_version"],
            expected_hash=pending["proposal_hash"],
            actor="alumna-1",
        )

    approved = store.approve(
        run_id,
        expected_version=edited["proposal_version"],
        expected_hash=edited["proposal_hash"],
        actor="alumna-1",
    )
    repeated = store.approve(
        run_id,
        expected_version=edited["proposal_version"],
        expected_hash=edited["proposal_hash"],
        actor="alumna-1",
    )
    updated = store.update_progress(run_id, completed_weeks=1, actor="alumna-1")

    assert approved["status"] == "approved"
    assert approved["proposal"].hours_per_week == 3
    assert repeated["plan_id"] == approved["plan_id"]
    assert updated["completed_weeks"] == 1
    assert updated["context"]["diagnosis_answer"] == diagnosis.answer
    assert updated["context"]["diagnostic_answers"]["governance-purpose"]
    assert updated["context"]["plan_answer"] == "Plan sujeto a aprobación."
    assert [event["event_type"] for event in store.get_events(run_id)] == [
        "diagnosis_questions_prepared",
        "approval_requested",
        "proposal_edited",
        "human_approved",
        "progress_updated",
    ]


def test_rejected_plan_is_not_persisted(tmp_path):
    store = StudyPlanStore(tmp_path / "study.sqlite")
    diagnosis = run_agent(
        "Diagnosticar Gobernanza de Datos",
        ScriptedModel(_diagnosis_decisions("Gobernanza de Datos")),
        stage="diagnosis",
        kb_path=KB_PATH,
        skill_path=SKILL_PATH,
    )
    run_id = store.create_diagnosis(
        learner_id="alumna-2",
        topic="Gobernanza de Datos",
        hours_per_week=2,
        diagnosis_answer=diagnosis.answer,
        questions=diagnosis.questions,
        source_ids=[GOVERNANCE_SOURCE_ID],
        observations=diagnosis.observations,
        trace=diagnosis.trace,
        usage=[],
    )
    proposal = StudyPlanProposal(
        topic="Gobernanza de Datos",
        hours_per_week=2,
        weeks=1,
        diagnostic_level="inicial",
        diagnostic_summary="Necesita comenzar por conceptos y ejemplos.",
        summary="Construir una comprensión inicial de gobernanza de datos.",
        weekly_plan=[
            WeeklyStudyItem(week=1, focus="Roles y políticas", practice="Clasificar responsabilidades en un caso.")
        ],
        source_ids=[GOVERNANCE_SOURCE_ID],
    )
    pending = store.set_pending_proposal(
        run_id,
        proposal,
        diagnostic_answers={"governance-purpose": "No estoy segura."},
        plan_answer="Plan sujeto a aprobación.",
        trace=[],
        usage=[],
    )

    rejected = store.reject(
        run_id,
        expected_version=pending["proposal_version"],
        expected_hash=pending["proposal_hash"],
        actor="alumna-2",
    )

    assert rejected["status"] == "rejected"
    with pytest.raises(RunConflictError):
        store.update_progress(run_id, completed_weeks=0, actor="alumna-2")
