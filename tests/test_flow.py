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
        self.prompts = []

    def generate_json(self, prompt, *, system_instruction):
        assert prompt
        assert system_instruction
        if not self.decisions:
            raise AssertionError("El agente hizo más llamadas al modelo de las esperadas")
        self.prompts.append(prompt)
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
                "diagnostic_recommendation": "Aplicá los roles de gobierno a un caso real y justificá cada responsabilidad.",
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
    assert plan.proposal.diagnostic_recommendation
    assert len(plan.proposal.diagnostic_summary.split()) <= 45


def test_agent_requires_brief_diagnosis_and_recommendation():
    topic = "Gobernanza de Datos"
    diagnosis = run_agent(
        f"Diagnosticar {topic}",
        ScriptedModel(_diagnosis_decisions(topic)),
        stage="diagnosis",
        kb_path=KB_PATH,
        skill_path=SKILL_PATH,
    )
    diagnostic_answers = {"governance-purpose": "Alinear decisiones y responsabilidades."}

    missing_recommendation = _plan_decisions(topic)
    missing_recommendation[-1]["plan"].pop("diagnostic_recommendation")
    with pytest.raises(AgentProtocolError, match="recomendación"):
        run_agent(
            f"Proponer un plan de estudio para {topic}",
            ScriptedModel(missing_recommendation),
            stage="plan",
            prior_observations=diagnosis.observations,
            diagnostic_answers=diagnostic_answers,
            expected_topic=topic,
            expected_hours_per_week=3,
            kb_path=KB_PATH,
            skill_path=SKILL_PATH,
        )

    long_diagnosis = _plan_decisions(topic)
    long_diagnosis[-1]["plan"]["diagnostic_summary"] = " ".join(
        ["diagnostico"] * 46
    )
    with pytest.raises(AgentProtocolError, match="máximo 45 palabras"):
        run_agent(
            f"Proponer un plan de estudio para {topic}",
            ScriptedModel(long_diagnosis),
            stage="plan",
            prior_observations=diagnosis.observations,
            diagnostic_answers=diagnostic_answers,
            expected_topic=topic,
            expected_hours_per_week=3,
            kb_path=KB_PATH,
            skill_path=SKILL_PATH,
        )

    long_recommendation = _plan_decisions(topic)
    long_recommendation[-1]["plan"]["diagnostic_recommendation"] = " ".join(
        ["claro"] * 46
    )
    with pytest.raises(AgentProtocolError, match="recomendación debe ser breve"):
        run_agent(
            f"Proponer un plan de estudio para {topic}",
            ScriptedModel(long_recommendation),
            stage="plan",
            prior_observations=diagnosis.observations,
            diagnostic_answers=diagnostic_answers,
            expected_topic=topic,
            expected_hours_per_week=3,
            kb_path=KB_PATH,
            skill_path=SKILL_PATH,
        )


def test_agent_recovers_when_model_returns_a_compound_diagnostic_level():
    topic = "Gobernanza de Datos"
    diagnosis = run_agent(
        f"Diagnosticar {topic}",
        ScriptedModel(_diagnosis_decisions(topic)),
        stage="diagnosis",
        kb_path=KB_PATH,
        skill_path=SKILL_PATH,
    )
    invalid_decisions = _plan_decisions(topic)
    invalid_decisions[-1]["plan"]["diagnostic_level"] = "intermedio-bajo"
    valid_plan = _plan_decisions(topic)[-1]
    model = ScriptedModel([
        invalid_decisions[0],
        invalid_decisions[-1],
        valid_plan,
    ])

    result = run_agent(
        f"Proponer un plan de estudio para {topic}",
        model,
        stage="plan",
        prior_observations=diagnosis.observations,
        diagnostic_answers={"governance-purpose": "Alinear decisiones y responsabilidades."},
        expected_topic=topic,
        expected_hours_per_week=3,
        kb_path=KB_PATH,
        skill_path=SKILL_PATH,
    )

    assert result.proposal is not None
    assert result.proposal.diagnostic_level == "intermedio"
    assert any(event["event"] == "guard" for event in result.trace)
    retry_prompt = json.loads(model.prompts[-1])
    feedback = retry_prompt["observations"][-1]["error"]
    assert "intermedio-bajo" in feedback
    assert "'inicial', 'intermedio' y 'avanzado'" in feedback
    assert not model.decisions


def test_legacy_plan_without_recommendation_remains_readable():
    legacy_data = {
        "topic": "Gobernanza de Datos",
        "hours_per_week": 3,
        "weeks": 1,
        "diagnostic_level": "inicial",
        "diagnostic_summary": "Necesita practicar los conceptos fundamentales.",
        "summary": "Comprender los fundamentos de gobernanza.",
        "weekly_plan": [
            {"week": 1, "focus": "Conceptos", "practice": "Explicar un caso de negocio."}
        ],
        "source_ids": [GOVERNANCE_SOURCE_ID],
    }

    proposal = StudyPlanProposal.model_validate(legacy_data)

    assert proposal.diagnostic_recommendation is None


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


def test_agent_enforces_requested_plan_duration():
    topic = "Gobernanza de Datos"
    prior_observations = [
        {
            "tool": "search_material",
            "ok": True,
            "data": search_material(topic, kb_path=KB_PATH),
        },
        {
            "tool": "get_diagnostic_questions",
            "ok": True,
            "data": get_diagnostic_questions(topic),
        },
    ]
    decisions = _plan_decisions(topic)
    decisions[-1]["plan"]["weeks"] = 3
    decisions[-1]["plan"]["weekly_plan"].append({
        "week": 3,
        "focus": "Seguimiento",
        "practice": "Definir cómo medir la adopción de la política.",
    })
    revised = run_agent(
        "Revisar el plan para que dure exactamente 3 semanas.",
        ScriptedModel(decisions),
        stage="plan",
        prior_observations=prior_observations,
        diagnostic_answers={"governance-purpose": "Alinear decisiones."},
        expected_topic=topic,
        expected_hours_per_week=3,
        expected_weeks=3,
        kb_path=KB_PATH,
        skill_path=SKILL_PATH,
    )
    assert revised.proposal is not None
    assert revised.proposal.weeks == 3
    assert len(revised.proposal.weekly_plan) == 3

    with pytest.raises(AgentProtocolError, match="semanas solicitada"):
        run_agent(
            "Revisar el plan para que dure exactamente 3 semanas.",
            ScriptedModel(_plan_decisions(topic)),
            stage="plan",
            prior_observations=prior_observations,
            diagnostic_answers={"governance-purpose": "Alinear decisiones."},
            expected_topic=topic,
            expected_hours_per_week=3,
            expected_weeks=3,
            kb_path=KB_PATH,
            skill_path=SKILL_PATH,
        )


def test_store_keeps_newest_pending_diagnosis_per_topic(tmp_path):
    store = StudyPlanStore(tmp_path / "study.sqlite")
    question = DiagnosticQuestion(
        id="governance-purpose",
        text="¿Qué problema de negocio debería resolver una iniciativa de gobernanza de datos?",
    )

    def create_run(topic):
        return store.create_diagnosis(
            learner_id="alumna-duplicada",
            topic=topic,
            hours_per_week=3,
            diagnosis_answer="Respondé estas preguntas para orientar el plan.",
            questions=[question],
            source_ids=[GOVERNANCE_SOURCE_ID],
            observations=[],
            trace=[],
            usage=[],
        )

    older_run = create_run("Gobernanza de Datos")
    newer_run = create_run("Gobernanza de Datos")
    other_topic_run = create_run("Calidad de Datos")
    duplicate_runs = [
        store.get_run(older_run),
        store.get_run(newer_run),
    ]
    expected_kept = max(
        duplicate_runs,
        key=lambda run: (run["created_at"], run["run_id"]),
    )
    expected_closed = older_run if expected_kept["run_id"] == newer_run else newer_run

    assert store.supersede_duplicate_diagnoses("alumna-duplicada") == 1

    pending = store.list_runs(
        "alumna-duplicada",
        statuses=("awaiting_diagnosis",),
    )
    closed = store.get_run(expected_closed)
    closed_events = store.get_events(expected_closed)

    assert {run["run_id"] for run in pending} == {
        expected_kept["run_id"],
        other_topic_run,
    }
    assert closed["status"] == "rejected"
    assert closed["context"]["questions"] == [question.model_dump()]
    assert closed_events[-1]["event_type"] == "duplicate_diagnosis_superseded"
    assert closed_events[-1]["payload"]["kept_run_id"] == expected_kept["run_id"]
    assert store.supersede_duplicate_diagnoses("alumna-duplicada") == 0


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
    with pytest.raises(RunConflictError):
        store.edit_proposal(
            run_id,
            expected_version=approved["proposal_version"],
            expected_hash=approved["proposal_hash"],
            changes={"summary": "Cambiar el plan luego de haberlo aprobado."},
            actor="alumna-1",
        )
    with pytest.raises(RunConflictError):
        store.revise_pending_proposal(
            run_id,
            proposal,
            expected_version=approved["proposal_version"],
            expected_hash=approved["proposal_hash"],
            plan_answer="Intento de revisión posterior.",
            observations=[],
            trace=[],
            usage=[],
            actor="alumna-1",
        )
    unchanged = store.get_run(run_id)
    updated = store.update_progress(run_id, completed_weeks=1, actor="alumna-1")

    assert approved["status"] == "approved"
    assert approved["proposal"].hours_per_week == 3
    assert repeated["plan_id"] == approved["plan_id"]
    assert unchanged["proposal"] == approved["proposal"]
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


def test_revised_proposal_persists_new_duration_and_trace(tmp_path):
    store = StudyPlanStore(tmp_path / "study.sqlite")
    question = DiagnosticQuestion(
        id="governance-purpose",
        text="¿Qué problema de negocio debería resolver una iniciativa de gobernanza de datos?",
    )
    run_id = store.create_diagnosis(
        learner_id="alumna-revision",
        topic="Gobernanza de Datos",
        hours_per_week=3,
        diagnosis_answer="Respondé estas preguntas para orientar el plan.",
        questions=[question],
        source_ids=[GOVERNANCE_SOURCE_ID],
        observations=[],
        trace=[],
        usage=[],
    )
    original = StudyPlanProposal(
        topic="Gobernanza de Datos",
        hours_per_week=3,
        weeks=2,
        diagnostic_level="inicial",
        diagnostic_summary="Necesita comenzar por conceptos y ejemplos.",
        summary="Construir una comprensión inicial de gobernanza de datos.",
        weekly_plan=[
            WeeklyStudyItem(week=1, focus="Conceptos", practice="Definir un caso."),
            WeeklyStudyItem(week=2, focus="Roles", practice="Asignar responsables."),
        ],
        source_ids=[GOVERNANCE_SOURCE_ID],
    )
    pending = store.set_pending_proposal(
        run_id,
        original,
        diagnostic_answers={"governance-purpose": "No sé."},
        plan_answer="Plan inicial.",
        trace=[{"event": "initial_plan"}],
        usage=[{"model": "test-model"}],
    )
    revised = StudyPlanProposal(
        topic="Gobernanza de Datos",
        hours_per_week=3,
        weeks=3,
        diagnostic_level="inicial",
        diagnostic_summary="Necesita comenzar por conceptos y ejemplos.",
        summary="Construir una comprensión inicial de gobernanza de datos.",
        weekly_plan=[
            WeeklyStudyItem(week=1, focus="Conceptos", practice="Definir un caso."),
            WeeklyStudyItem(week=2, focus="Roles", practice="Asignar responsables."),
            WeeklyStudyItem(week=3, focus="Políticas", practice="Proponer una política."),
        ],
        source_ids=[GOVERNANCE_SOURCE_ID],
    )

    updated = store.revise_pending_proposal(
        run_id,
        revised,
        expected_version=pending["proposal_version"],
        expected_hash=pending["proposal_hash"],
        plan_answer="Plan revisado para tres semanas.",
        observations=[{"tool": "search_material", "ok": True, "data": {"hits": []}}],
        trace=[{"event": "revised_plan"}],
        usage=[{"model": "test-model"}],
        actor="alumna-revision",
    )

    assert updated["status"] == "pending_approval"
    assert updated["proposal_version"] == 2
    assert updated["proposal"].weeks == 3
    assert len(updated["proposal"].weekly_plan) == 3
    assert updated["context"]["plan_answer"] == "Plan revisado para tres semanas."
    assert [entry["event"] for entry in updated["context"]["trace"]] == [
        "initial_plan",
        "revised_plan",
    ]
    assert [event["event_type"] for event in store.get_events(run_id)] == [
        "diagnosis_questions_prepared",
        "approval_requested",
        "proposal_revised",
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
