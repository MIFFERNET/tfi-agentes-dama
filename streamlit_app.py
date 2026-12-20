from __future__ import annotations

import os
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

from dama_coach.agent import run_agent
from dama_coach.gemini_client import GeminiClient
from dama_coach.memory import RunConflictError, StudyPlanStore

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

st.set_page_config(page_title="DAMA Study Coach", page_icon="📚", layout="wide")
st.title("Asistente de estudio DAMA")
st.caption(
    "Un tutor de estudio: recupera materiales, propone preguntas y planes; "
    "la persona decide qué guardar."
)


def _store() -> StudyPlanStore:
    configured_path = Path(os.getenv("STUDY_PROGRESS_PATH", "data/study_progress.sqlite"))
    path = configured_path if configured_path.is_absolute() else ROOT / configured_path
    return StudyPlanStore(path)


def _show_trace(run: dict) -> None:
    with st.expander("Trazabilidad del agente"):
        st.json(run["context"].get("trace", []))
        st.json({"uso_del_modelo": run["context"].get("usage", [])})
        st.caption(
            "Las trazas muestran decisiones y resultados de tools; "
            "no representan una evaluación de conocimiento de la persona."
        )


def _model() -> GeminiClient:
    return GeminiClient()


store = _store()
if "notice" in st.session_state:
    st.success(st.session_state.pop("notice"))

learner_id = st.text_input(
    "Identificador para recuperar tu progreso",
    value=st.session_state.get("learner_id", ""),
    placeholder="Por ejemplo: estudiante-01",
)
st.session_state["learner_id"] = learner_id.strip()

if not os.getenv("GEMINI_API_KEY"):
    st.info("Para usar el agente en vivo, completá GEMINI_API_KEY en .env. No hay fallback silencioso a un modelo simulado.")

with st.expander("1. Iniciar diagnóstico"):
    with st.form("start_diagnosis"):
        topic = "Gobernanza de Datos"
        st.info("Tema de esta versión: Gobernanza de Datos")
        hours_per_week = st.slider("Horas disponibles por semana", 1, 20, 3)
        start = st.form_submit_button("Preparar preguntas")

    if start:
        try:
            request = (
                f"Prepará un diagnóstico inicial sobre {topic}. "
                f"La persona dispone de {hours_per_week} horas por semana."
            )
            result = run_agent(request, _model(), stage="diagnosis")
            source_ids = sorted({
                hit["source_id"]
                for observation in result.observations
                for hit in observation.get("data", {}).get("hits", [])
            })
            run_id = store.create_diagnosis(
                learner_id=learner_id,
                topic=topic,
                hours_per_week=hours_per_week,
                diagnosis_answer=result.answer,
                questions=result.questions,
                source_ids=source_ids,
                observations=result.observations,
                trace=result.trace,
                usage=result.usage,
            )
            st.session_state["notice"] = f"Diagnóstico listo ({run_id}). Respondé las preguntas para continuar."
            st.rerun()
        except Exception as exc:
            st.error(f"No se pudo preparar el diagnóstico: {exc}")

if learner_id:
    st.subheader("2. Responder y continuar")
    diagnosis_runs = store.list_runs(
        learner_id,
        statuses=("awaiting_diagnosis",),
    )
    if not diagnosis_runs:
        st.caption("No hay diagnósticos pendientes para este identificador.")
    for run in diagnosis_runs:
        st.markdown(f"**{run['topic']}** · {run['hours_per_week']} h/semana · `{run['run_id']}`")
        st.write(run["context"]["diagnosis_answer"])
        for source_id in run["context"].get("source_ids", []):
            st.caption(f"Material consultado: {source_id}")
        with st.form(f"answers_{run['run_id']}"):
            answers = {
                question["id"]: st.text_area(
                    question["text"],
                    key=f"{run['run_id']}_{question['id']}",
                )
                for question in run["context"]["questions"]
            }
            continue_run = st.form_submit_button("Generar propuesta de estudio")
        if continue_run:
            try:
                request = (
                    f"Proponé un plan de estudio para {run['topic']}, "
                    f"con {run['hours_per_week']} horas por semana."
                )
                result = run_agent(
                    request,
                    _model(),
                    stage="plan",
                    prior_observations=run["context"]["observations"],
                    diagnostic_answers=answers,
                    expected_topic=run["topic"],
                    expected_hours_per_week=run["hours_per_week"],
                )
                if result.proposal is None:
                    raise RuntimeError("El agente finalizó sin entregar una propuesta de plan.")
                store.set_pending_proposal(
                    run["run_id"],
                    result.proposal,
                    diagnostic_answers=answers,
                    plan_answer=result.answer,
                    trace=result.trace,
                    usage=result.usage,
                )
                st.session_state["notice"] = "La propuesta quedó pendiente de tu aprobación."
                st.rerun()
            except Exception as exc:
                st.error(f"No se pudo generar el plan: {exc}")

    st.subheader("3. Revisar la propuesta (Human-in-the-Loop)")
    pending_runs = store.list_runs(learner_id, statuses=("pending_approval",))
    if not pending_runs:
        st.caption("No hay propuestas pendientes de aprobación.")
    for run in pending_runs:
        proposal = run["proposal"]
        st.markdown(f"**{proposal.topic}** · propuesta v{run['proposal_version']}")
        st.caption(run["context"].get("plan_answer", ""))
        st.write(proposal.diagnostic_summary)
        st.write(proposal.summary)
        for item in proposal.weekly_plan:
            st.markdown(f"- **Semana {item.week}: {item.focus}.** {item.practice}")
        st.caption("Fuentes: " + ", ".join(proposal.source_ids))
        with st.form(f"edit_{run['run_id']}_{run['proposal_version']}"):
            edited_summary = st.text_area(
                "Modificar el objetivo del plan",
                value=proposal.summary,
                key=f"summary_{run['run_id']}_{run['proposal_version']}",
            )
            save_edits = st.form_submit_button("Aplicar cambios para una nueva revisión")
        if save_edits:
            changes = {}
            if edited_summary != proposal.summary:
                changes["summary"] = edited_summary
            if changes:
                try:
                    store.edit_proposal(
                        run["run_id"],
                        expected_version=run["proposal_version"],
                        expected_hash=run["proposal_hash"],
                        changes=changes,
                        actor=learner_id,
                    )
                    st.session_state["notice"] = "Cambios guardados como una nueva versión. Revisala antes de aprobar."
                    st.rerun()
                except (ValueError, RunConflictError) as exc:
                    st.error(f"No se pudieron aplicar los cambios: {exc}")
            else:
                st.info("No se detectaron cambios.")

        approve_col, reject_col = st.columns(2)
        if approve_col.button("Aprobar y guardar", key=f"approve_{run['run_id']}"):
            try:
                store.approve(
                    run["run_id"],
                    expected_version=run["proposal_version"],
                    expected_hash=run["proposal_hash"],
                    actor=learner_id,
                )
                st.session_state["notice"] = "Plan aprobado y guardado. Ya podés registrar tu avance."
                st.rerun()
            except RunConflictError as exc:
                st.error(f"No se pudo aprobar: {exc}")
        if reject_col.button("Rechazar", key=f"reject_{run['run_id']}"):
            try:
                store.reject(
                    run["run_id"],
                    expected_version=run["proposal_version"],
                    expected_hash=run["proposal_hash"],
                    actor=learner_id,
                )
                st.session_state["notice"] = "Propuesta rechazada; no se guardó como plan."
                st.rerun()
            except RunConflictError as exc:
                st.error(f"No se pudo rechazar: {exc}")
        _show_trace(run)

    st.subheader("4. Retomar planes y avances")
    approved_runs = store.list_runs(learner_id, statuses=("approved",))
    if not approved_runs:
        st.caption("Todavía no hay planes aprobados para este identificador.")
    for run in approved_runs:
        proposal = run["proposal"]
        st.markdown(f"**{proposal.topic}** · {run['completed_weeks']}/{proposal.weeks} semanas completadas")
        with st.form(f"progress_{run['run_id']}"):
            completed = st.number_input(
                "Semanas completadas",
                min_value=0,
                max_value=proposal.weeks,
                value=run["completed_weeks"],
                step=1,
                key=f"completed_{run['run_id']}",
            )
            save_progress = st.form_submit_button("Guardar avance")
        if save_progress:
            try:
                store.update_progress(
                    run["run_id"],
                    completed_weeks=int(completed),
                    actor=learner_id,
                )
                st.session_state["notice"] = "Avance guardado para la próxima sesión."
                st.rerun()
            except (ValueError, RunConflictError) as exc:
                st.error(f"No se pudo guardar el avance: {exc}")
        _show_trace(run)
