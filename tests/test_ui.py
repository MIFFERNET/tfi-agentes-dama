import json
from pathlib import Path

from streamlit.testing.v1 import AppTest

from dama_coach.gemini_client import GeminiClient
from dama_coach.memory import StudyPlanStore
from dama_coach.schemas import (
    DiagnosticQuestion,
    StudyPlanProposal,
    WeeklyStudyItem,
)
from dama_coach.tools import get_diagnostic_questions

ROOT = Path(__file__).resolve().parents[1]


def _seed_pending_plan(database_path, learner_id, weeks=4):
    store = StudyPlanStore(database_path)
    topic = "Gobernanza de Datos"
    source_id = "dama_kb.md#1-definicion-y-proposito"
    questions = [
        DiagnosticQuestion.model_validate(question)
        for question in get_diagnostic_questions(topic)["questions"]
    ]
    observations = [
        {
            "tool": "search_material",
            "ok": True,
            "data": {"hits": [{"source_id": source_id}]},
        },
        {
            "tool": "get_diagnostic_questions",
            "ok": True,
            "data": {"questions": [question.model_dump() for question in questions]},
        },
    ]
    run_id = store.create_diagnosis(
        learner_id=learner_id,
        topic=topic,
        hours_per_week=3,
        diagnosis_answer="Respondé estas preguntas para orientar el plan.",
        questions=questions,
        source_ids=[source_id],
        observations=observations,
        trace=[],
        usage=[],
    )
    proposal = StudyPlanProposal(
        topic=topic,
        hours_per_week=3,
        weeks=weeks,
        diagnostic_level="inicial",
        diagnostic_summary="Necesita comenzar por conceptos y ejemplos.",
        diagnostic_recommendation="Practicá identificando responsables y decisiones en un caso real.",
        summary="Construir una comprensión inicial de gobernanza de datos.",
        weekly_plan=[
            WeeklyStudyItem(
                week=week,
                focus=f"Foco {week}",
                practice=f"Práctica para la semana {week}.",
            )
            for week in range(1, weeks + 1)
        ],
        source_ids=[source_id],
    )
    store.set_pending_proposal(
        run_id,
        proposal,
        diagnostic_answers={"governance-purpose": "No sé."},
        plan_answer="Plan inicial.",
        trace=[],
        usage=[],
    )
    return store, run_id, source_id


def test_ui_requests_name_and_hours_and_cleans_duplicate_diagnoses(tmp_path, monkeypatch):
    database_path = tmp_path / "study.sqlite"
    monkeypatch.setenv("STUDY_PROGRESS_PATH", str(database_path))
    store = StudyPlanStore(database_path)
    questions = [
        DiagnosticQuestion.model_validate(question)
        for question in get_diagnostic_questions("Gobernanza de Datos")["questions"]
    ]

    for _ in range(2):
        store.create_diagnosis(
            learner_id="estudiante-01",
            topic="Gobernanza de Datos",
            hours_per_week=3,
            diagnosis_answer="Respondé estas preguntas para orientar el plan.",
            questions=questions,
            source_ids=["dama_kb.md#1-definicion-y-proposito"],
            observations=[],
            trace=[],
            usage=[],
        )

    app = AppTest.from_file(str(ROOT / "streamlit_app.py"))
    app.session_state["learner_id"] = "estudiante-01"
    app.run()

    assert not app.exception
    assert any("nombre o identificador" in item.label for item in app.text_input)
    assert any("horas semanales" in item.label for item in app.slider)
    assert not any(
        "Esta base local tiene un diagnóstico pendiente" in item.value
        for item in app.warning
    )
    assert any(
        "identificador «estudiante-01»" in item.value
        for item in app.warning
    )
    assert not app.text_area
    assert any(
        button.label == "Conservar el diagnóstico más reciente"
        for button in app.button
    )
    assert next(
        button for button in app.button if button.label == "Preparar preguntas"
    ).disabled

    cleanup_index = next(
        index
        for index, button in enumerate(app.button)
        if button.label == "Conservar el diagnóstico más reciente"
    )
    app.button[cleanup_index].click().run()

    pending = store.list_runs(
        "estudiante-01",
        statuses=("awaiting_diagnosis",),
    )
    assert not app.exception
    assert len(pending) == 1
    assert len(app.text_area) == len(questions)


def test_ui_duplicate_diagnoses_are_scoped_to_the_active_learner(
    tmp_path, monkeypatch
):
    database_path = tmp_path / "study.sqlite"
    monkeypatch.setenv("STUDY_PROGRESS_PATH", str(database_path))
    store = StudyPlanStore(database_path)
    questions = [
        DiagnosticQuestion.model_validate(question)
        for question in get_diagnostic_questions("Gobernanza de Datos")["questions"]
    ]

    for _ in range(2):
        store.create_diagnosis(
            learner_id="AA",
            topic="Gobernanza de Datos",
            hours_per_week=3,
            diagnosis_answer="Respondé estas preguntas para orientar el plan.",
            questions=questions,
            source_ids=["dama_kb.md#1-definicion-y-proposito"],
            observations=[],
            trace=[],
            usage=[],
        )

    app = AppTest.from_file(str(ROOT / "streamlit_app.py"))
    app.session_state["learner_id"] = "AB"
    app.run()

    assert not app.exception
    assert not any(
        "diagnósticos pendientes duplicados" in item.value
        for item in app.warning
    )
    assert not any(
        button.label == "Conservar el diagnóstico más reciente"
        for button in app.button
    )
    prepare_button = next(
        button for button in app.button if button.label == "Preparar preguntas"
    )
    assert not prepare_button.disabled


def test_ui_shows_approved_plan_and_collapses_pending_diagnosis(tmp_path, monkeypatch):
    database_path = tmp_path / "study.sqlite"
    monkeypatch.setenv("STUDY_PROGRESS_PATH", str(database_path))
    store = StudyPlanStore(database_path)
    learner_id = "Lau"
    questions = [
        DiagnosticQuestion.model_validate(question)
        for question in get_diagnostic_questions("Gobernanza de Datos")["questions"]
    ]

    def create_diagnosis():
        return store.create_diagnosis(
            learner_id=learner_id,
            topic="Gobernanza de Datos",
            hours_per_week=3,
            diagnosis_answer="Respondé estas preguntas para orientar el plan.",
            questions=questions,
            source_ids=["dama_kb.md#1-definicion-y-proposito"],
            observations=[],
            trace=[],
            usage=[],
        )

    approved_run_id = create_diagnosis()
    proposal = StudyPlanProposal(
        topic="Gobernanza de Datos",
        hours_per_week=3,
        weeks=1,
        diagnostic_level="intermedio",
        diagnostic_summary="Comprende los conceptos básicos del tema.",
        diagnostic_recommendation="Aplicá los roles a un caso y explicá quién responde por cada decisión.",
        summary="Aplicar los conceptos de gobernanza a un caso real.",
        weekly_plan=[
            WeeklyStudyItem(
                week=1,
                focus="Roles de gobierno",
                practice="Asignar responsables a un caso de negocio.",
            )
        ],
        source_ids=["dama_kb.md#1-definicion-y-proposito"],
    )
    pending = store.set_pending_proposal(
        approved_run_id,
        proposal,
        diagnostic_answers={"governance-purpose": "Alinear decisiones de datos."},
        plan_answer="Propuesta de estudio.",
        trace=[],
        usage=[],
    )
    store.approve(
        approved_run_id,
        expected_version=pending["proposal_version"],
        expected_hash=pending["proposal_hash"],
        actor=learner_id,
    )
    create_diagnosis()

    app = AppTest.from_file(str(ROOT / "streamlit_app.py"))
    app.session_state["learner_id"] = learner_id
    app.run()

    assert not app.exception
    assert any("Tu plan de estudio aprobado" in item.value for item in app.subheader)
    assert any(proposal.summary in item.value for item in app.markdown)
    assert any("Diagnóstico orientativo · Intermedio" in item.value for item in app.markdown)
    assert any(proposal.diagnostic_recommendation in item.value for item in app.markdown)
    assert any(
        "Semana 1: Roles de gobierno" in item.value
        for item in app.markdown
    )
    pending_expander = next(
        item
        for item in app.expander
        if item.label.startswith("Continuar diagnóstico pendiente")
    )
    assert not pending_expander.proto.expanded
    assert not any(
        item.label == "Generar nueva versión para revisar"
        for item in app.button
    )


def test_ui_asks_for_duration_when_revising_pending_proposal(tmp_path, monkeypatch):
    database_path = tmp_path / "study.sqlite"
    monkeypatch.setenv("STUDY_PROGRESS_PATH", str(database_path))
    store = StudyPlanStore(database_path)
    learner_id = "Tomas"
    questions = [
        DiagnosticQuestion.model_validate(question)
        for question in get_diagnostic_questions("Gobernanza de Datos")["questions"]
    ]
    run_id = store.create_diagnosis(
        learner_id=learner_id,
        topic="Gobernanza de Datos",
        hours_per_week=3,
        diagnosis_answer="Respondé estas preguntas para orientar el plan.",
        questions=questions,
        source_ids=["dama_kb.md#1-definicion-y-proposito"],
        observations=[],
        trace=[],
        usage=[],
    )
    proposal = StudyPlanProposal(
        topic="Gobernanza de Datos",
        hours_per_week=3,
        weeks=4,
        diagnostic_level="inicial",
        diagnostic_summary="Necesita comenzar por conceptos y ejemplos.",
        diagnostic_recommendation="Practicá identificando responsables y decisiones en un caso real.",
        summary="Construir una comprensión inicial de gobernanza de datos.",
        weekly_plan=[
            WeeklyStudyItem(week=week, focus=f"Foco {week}", practice=f"Práctica para la semana {week}.")
            for week in range(1, 5)
        ],
        source_ids=["dama_kb.md#1-definicion-y-proposito"],
    )
    store.set_pending_proposal(
        run_id,
        proposal,
        diagnostic_answers={"governance-purpose": "No sé."},
        plan_answer="Plan inicial.",
        trace=[],
        usage=[],
    )

    app = AppTest.from_file(str(ROOT / "streamlit_app.py"))
    app.session_state["learner_id"] = learner_id
    app.run()

    assert not app.exception
    assert any(
        item.label == "¿En cuántas semanas querés completar el plan?"
        and item.value == 4
        for item in app.number_input
    )
    assert any(item.label == "¿Qué más querés ajustar?" for item in app.text_area)
    assert any(
        item.label == "Generar nueva versión para revisar"
        for item in app.button
    )
    assert any("Diagnóstico orientativo · Inicial" in item.value for item in app.markdown)
    assert any("Recomendación del agente" in item.value for item in app.markdown)


def test_ui_approval_callback_refreshes_the_page_without_forced_rerun(
    tmp_path, monkeypatch
):
    database_path = tmp_path / "study.sqlite"
    monkeypatch.setenv("STUDY_PROGRESS_PATH", str(database_path))
    store, run_id, _ = _seed_pending_plan(database_path, "Tomas")

    app = AppTest.from_file(str(ROOT / "streamlit_app.py"))
    app.session_state["learner_id"] = "Tomas"
    app.run()
    next(
        item for item in app.button if item.label == "Aprobar y guardar"
    ).click().run()

    approved = store.get_run(run_id)
    assert not app.exception
    assert approved["status"] == "approved"
    assert any("Tu plan de estudio aprobado" in item.value for item in app.subheader)
    assert any("Plan aprobado y guardado" in item.value for item in app.success)
    assert any("Semana 1: Foco 1" in item.value for item in app.markdown)

    next(
        item for item in app.number_input if item.label == "Semanas completadas"
    ).set_value(1)
    next(
        item for item in app.form_submit_button if item.label == "Guardar avance"
    ).click().run()

    updated = store.get_run(run_id)
    assert not app.exception
    assert updated["completed_weeks"] == 1
    assert sum("1/4 semanas completadas" in item.value for item in app.markdown) == 2


def test_ui_rejection_callback_refreshes_the_page_without_forced_rerun(
    tmp_path, monkeypatch
):
    database_path = tmp_path / "study.sqlite"
    monkeypatch.setenv("STUDY_PROGRESS_PATH", str(database_path))
    store, run_id, _ = _seed_pending_plan(database_path, "Tomas")

    app = AppTest.from_file(str(ROOT / "streamlit_app.py"))
    app.session_state["learner_id"] = "Tomas"
    app.run()
    next(item for item in app.button if item.label == "Rechazar").click().run()

    rejected = store.get_run(run_id)
    assert not app.exception
    assert rejected["status"] == "rejected"
    assert any("Propuesta rechazada" in item.value for item in app.success)
    assert any(
        "No hay propuestas pendientes de aprobación." in item.value
        for item in app.caption
    )


def test_ui_progress_form_saves_and_refreshes_the_approved_plan(
    tmp_path, monkeypatch
):
    database_path = tmp_path / "study.sqlite"
    monkeypatch.setenv("STUDY_PROGRESS_PATH", str(database_path))
    store, run_id, _ = _seed_pending_plan(database_path, "Tomas")
    pending = store.get_run(run_id)
    store.approve(
        run_id,
        expected_version=pending["proposal_version"],
        expected_hash=pending["proposal_hash"],
        actor="Tomas",
    )

    app = AppTest.from_file(str(ROOT / "streamlit_app.py"))
    app.session_state["learner_id"] = "Tomas"
    app.run()
    next(
        item for item in app.number_input if item.label == "Semanas completadas"
    ).set_value(2)
    next(
        item for item in app.form_submit_button if item.label == "Guardar avance"
    ).click().run()

    updated = store.get_run(run_id)
    assert not app.exception
    assert updated["completed_weeks"] == 2
    assert any("Avance guardado" in item.value for item in app.success)
    assert any("2/4 semanas completadas" in item.value for item in app.markdown)


def test_ui_replans_two_week_plan_and_refreshes_revision_form(tmp_path, monkeypatch):
    database_path = tmp_path / "study.sqlite"
    monkeypatch.setenv("STUDY_PROGRESS_PATH", str(database_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    store = StudyPlanStore(database_path)
    learner_id = "Tomas"
    topic = "Gobernanza de Datos"
    source_id = "dama_kb.md#1-definicion-y-proposito"
    questions = [
        DiagnosticQuestion.model_validate(question)
        for question in get_diagnostic_questions(topic)["questions"]
    ]
    observations = [
        {
            "tool": "search_material",
            "ok": True,
            "data": {"hits": [{"source_id": source_id}]},
        },
        {
            "tool": "get_diagnostic_questions",
            "ok": True,
            "data": {"questions": [question.model_dump() for question in questions]},
        },
    ]
    run_id = store.create_diagnosis(
        learner_id=learner_id,
        topic=topic,
        hours_per_week=3,
        diagnosis_answer="Respondé estas preguntas para orientar el plan.",
        questions=questions,
        source_ids=[source_id],
        observations=observations,
        trace=[],
        usage=[],
    )
    initial_plan = StudyPlanProposal(
        topic=topic,
        hours_per_week=3,
        weeks=4,
        diagnostic_level="inicial",
        diagnostic_summary="Necesita comenzar por conceptos y ejemplos.",
        summary="Construir una comprensión inicial de gobernanza de datos.",
        weekly_plan=[
            WeeklyStudyItem(week=week, focus=f"Foco {week}", practice=f"Práctica para la semana {week}.")
            for week in range(1, 5)
        ],
        source_ids=[source_id],
    )
    store.set_pending_proposal(
        run_id,
        initial_plan,
        diagnostic_answers={"governance-purpose": "No sé."},
        plan_answer="Plan inicial.",
        trace=[],
        usage=[],
    )

    def generate_revised_plan(self, prompt, *, system_instruction):
        request = json.loads(prompt)
        assert request["expected_weeks"] == 2
        return json.dumps({
            "action": "final",
            "result_kind": "plan",
            "final_answer": "Plan revisado para dos semanas.",
            "plan": {
                "topic": topic,
                "hours_per_week": 3,
                "weeks": 2,
                "diagnostic_level": "inicial",
                "diagnostic_summary": "Necesita comenzar por conceptos y ejemplos.",
                "diagnostic_recommendation": "Practicá identificando responsables en un caso de negocio.",
                "summary": "Plan de 2 semanas para aplicar conceptos y roles.",
                "weekly_plan": [
                    {"week": 1, "focus": "Conceptos", "practice": "Definir un caso."},
                    {"week": 2, "focus": "Roles", "practice": "Asignar responsables."},
                ],
                "source_ids": [source_id],
            },
        })

    monkeypatch.setattr(GeminiClient, "generate_json", generate_revised_plan)
    app = AppTest.from_file(str(ROOT / "streamlit_app.py"))
    app.session_state["learner_id"] = learner_id
    app.run()

    duration_input = next(
        item
        for item in app.number_input
        if item.label == "¿En cuántas semanas querés completar el plan?"
    )
    duration_input.set_value(2)
    next(
        item for item in app.text_area if item.label == "¿Qué más querés ajustar?"
    ).set_value("Priorizá conceptos y roles.")
    next(
        item
        for item in app.form_submit_button
        if item.label == "Generar nueva versión para revisar"
    ).click().run()

    updated = store.get_run(run_id)
    assert not app.exception
    assert updated["status"] == "pending_approval"
    assert updated["proposal_version"] == 2
    assert updated["proposal"].weeks == 2
    assert len(updated["proposal"].weekly_plan) == 2
    assert updated["proposal"].summary == "Plan de 2 semanas para aplicar conceptos y roles."
    assert app.session_state[f"weeks_{run_id}"] == 2
    assert app.session_state[f"summary_{run_id}"] == updated["proposal"].summary
    assert app.session_state[f"revision_{run_id}"] == ""
    assert any("propuesta v2" in item.value for item in app.markdown)
    assert any("Semana 2: Roles" in item.value for item in app.markdown)
    assert any("Se generó la propuesta v2" in item.value for item in app.success)

def test_ui_declines_daily_schedule_without_changing_proposal(tmp_path, monkeypatch):
    database_path = tmp_path / "study.sqlite"
    monkeypatch.setenv("STUDY_PROGRESS_PATH", str(database_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    store, run_id, _ = _seed_pending_plan(database_path, "Tomas")

    def unexpected_model_call(self, prompt, *, system_instruction):
        raise AssertionError("Daily requests should be rejected before calling the model")

    monkeypatch.setattr(GeminiClient, "generate_json", unexpected_model_call)
    app = AppTest.from_file(str(ROOT / "streamlit_app.py"))
    app.session_state["learner_id"] = "Tomas"
    app.run()
    next(
        item for item in app.text_area if item.label == "¿Qué más querés ajustar?"
    ).set_value("Armame el plan día por día")
    next(
        item
        for item in app.form_submit_button
        if item.label == "Generar nueva versión para revisar"
    ).click().run()

    current = store.get_run(run_id)
    assert not app.exception
    assert any("no día por día" in item.value for item in app.info)
    assert current["proposal_version"] == 1
    assert current["proposal"].weeks == 4
    assert not app.error


def test_ui_shows_friendly_message_for_invalid_agent_plan_schema(tmp_path, monkeypatch):
    database_path = tmp_path / "study.sqlite"
    monkeypatch.setenv("STUDY_PROGRESS_PATH", str(database_path))
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    store, run_id, source_id = _seed_pending_plan(database_path, "Tomas")

    def return_daily_schema(self, prompt, *, system_instruction):
        return json.dumps({
            "action": "final",
            "result_kind": "plan",
            "final_answer": "Plan detallado.",
            "plan": {
                "topic": "Gobernanza de Datos",
                "hours_per_week": 3,
                "weeks": 3,
                "diagnostic_level": "inicial",
                "diagnostic_summary": "Necesita comenzar por conceptos y ejemplos.",
                "diagnostic_recommendation": "Practicá identificando responsables en un caso de negocio.",
                "summary": "Construir una comprensión inicial de gobernanza de datos.",
                "weekly_plan": [
                    {
                        "week": week,
                        "focus": f"Foco {week}",
                        "daily_schedule": {"dia_1": "Actividad diaria"},
                    }
                    for week in range(1, 4)
                ],
                "source_ids": [source_id],
            },
        })

    monkeypatch.setattr(GeminiClient, "generate_json", return_daily_schema)
    app = AppTest.from_file(str(ROOT / "streamlit_app.py"))
    app.session_state["learner_id"] = "Tomas"
    app.run()
    next(
        item
        for item in app.number_input
        if item.label == "¿En cuántas semanas querés completar el plan?"
    ).set_value(3)
    next(
        item for item in app.text_area if item.label == "¿Qué más querés ajustar?"
    ).set_value("Priorizá los conceptos fundamentales")
    next(
        item
        for item in app.form_submit_button
        if item.label == "Generar nueva versión para revisar"
    ).click().run()

    current = store.get_run(run_id)
    assert not app.exception
    assert any(
        "No pude generar una versión compatible con el formato semanal"
        in item.value
        for item in app.error
    )
    assert not any("validation errors" in item.value for item in app.error)
    assert current["proposal_version"] == 1
    assert current["proposal"].weeks == 4
