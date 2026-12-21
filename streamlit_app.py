from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

from dama_coach.agent import AgentProtocolError, run_agent
from dama_coach.gemini_client import GeminiClient
from dama_coach.memory import RunConflictError, StudyPlanStore
from dama_coach.schemas import StudyPlanProposal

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


def _show_diagnostic(proposal: StudyPlanProposal) -> None:
    st.markdown(
        f"**Diagnóstico orientativo · {proposal.diagnostic_level.capitalize()}**"
    )
    st.write(proposal.diagnostic_summary)
    if proposal.diagnostic_recommendation:
        st.markdown("**Recomendación del agente**")
        st.write(proposal.diagnostic_recommendation)
    st.caption(
        "Es una orientación basada en tus respuestas, no una calificación oficial. "
        "Una vez aprobado, el plan permanece sin cambios."
    )


def _requests_daily_schedule(value: str) -> bool:
    normalized = unicodedata.normalize("NFKD", value.casefold())
    normalized = "".join(
        char for char in normalized if not unicodedata.combining(char)
    )
    words = re.findall(r"\w+", normalized)
    normalized_words = " ".join(words)
    tokens = set(words)
    daily_terms = {
        "diario",
        "diaria",
        "diarios",
        "diarias",
        "diariamente",
        "daily",
    }
    daily_phrases = {
        "dia por dia",
        "dia a dia",
        "por dia",
        "cada dia",
        "day by day",
        "day to day",
        "every day",
    }
    return bool(tokens & daily_terms) or any(
        phrase in normalized_words for phrase in daily_phrases
    )


def _approve_proposal(
    run_id: str,
    expected_version: int,
    expected_hash: str,
    actor: str,
) -> None:
    try:
        _store().approve(
            run_id,
            expected_version=expected_version,
            expected_hash=expected_hash,
            actor=actor,
        )
        st.session_state["notice"] = (
            "Plan aprobado y guardado. Ya podés registrar tu avance."
        )
    except RunConflictError as exc:
        st.session_state["error_notice"] = f"No se pudo aprobar: {exc}"


def _reject_proposal(
    run_id: str,
    expected_version: int,
    expected_hash: str,
    actor: str,
) -> None:
    try:
        _store().reject(
            run_id,
            expected_version=expected_version,
            expected_hash=expected_hash,
            actor=actor,
        )
        st.session_state["notice"] = (
            "Propuesta rechazada; no se guardó como plan."
        )
    except RunConflictError as exc:
        st.session_state["error_notice"] = f"No se pudo rechazar: {exc}"


store = _store()
if "notice" in st.session_state:
    st.success(st.session_state.pop("notice"))
if "error_notice" in st.session_state:
    st.error(st.session_state.pop("error_notice"))

learner_id = st.text_input(
    "Tu nombre o identificador para recuperar tu progreso",
    value=st.session_state.get("learner_id", ""),
    placeholder="Por ejemplo: estudiante-01",
).strip()
st.session_state["learner_id"] = learner_id

approved_runs = (
    store.list_runs(learner_id, statuses=("approved",))
    if learner_id
    else []
)
if approved_runs:
    st.subheader("Tu plan de estudio aprobado")
    for run in approved_runs:
        proposal = run["proposal"]
        st.markdown(
            f"**{proposal.topic}** · {proposal.hours_per_week} h/semana · "
            f"{run['completed_weeks']}/{proposal.weeks} semanas completadas"
        )
        _show_diagnostic(proposal)
        st.write(proposal.summary)
        for item in proposal.weekly_plan:
            st.markdown(f"- **Semana {item.week}: {item.focus}.** {item.practice}")
        st.caption("Fuentes: " + ", ".join(proposal.source_ids))

topic = "Gobernanza de Datos"
pending_diagnosis_runs = (
    store.list_runs(learner_id, statuses=("awaiting_diagnosis",))
    if learner_id
    else []
)
pending_topic_counts: dict[str, int] = {}
for run in pending_diagnosis_runs:
    topic_key = run["topic"].strip().casefold()
    pending_topic_counts[topic_key] = pending_topic_counts.get(topic_key, 0) + 1
duplicate_topics = {
    topic_key for topic_key, count in pending_topic_counts.items() if count > 1
}
if duplicate_topics:
    duplicate_topic_names = sorted({
        run["topic"].strip()
        for run in pending_diagnosis_runs
        if run["topic"].strip().casefold() in duplicate_topics
    })
    st.warning(
        f"El identificador «{learner_id}» tiene diagnósticos pendientes duplicados "
        f"para {', '.join(duplicate_topic_names)}. Si elegís conservar, se mantendrá "
        "el más reciente por tema."
    )
    if st.button(
        "Conservar el diagnóstico más reciente",
        key=f"supersede_duplicate_diagnoses_{learner_id}",
    ):
        closed_count = store.supersede_duplicate_diagnoses(learner_id)
        st.session_state["notice"] = (
            f"Se cerraron {closed_count} diagnósticos duplicados sin borrar su trazabilidad."
        )
        st.rerun()

if not os.getenv("GEMINI_API_KEY"):
    st.info("Para usar el agente en vivo, completá GEMINI_API_KEY en .env. No hay fallback silencioso a un modelo simulado.")

with st.expander("1. Iniciar diagnóstico"):
    pending_for_topic = any(
        run["topic"].strip().casefold() == topic.casefold()
        for run in pending_diagnosis_runs
    )
    if not learner_id:
        st.caption("Ingresá tu nombre o identificador para iniciar el diagnóstico.")
    elif pending_for_topic:
        st.info("Ya hay un diagnóstico pendiente para este tema. Respondé esas preguntas antes de iniciar otro.")

    with st.form("start_diagnosis"):
        st.info("Tema de esta versión: Gobernanza de Datos")
        hours_per_week = st.slider(
            "¿Cuántas horas semanales podés dedicar al estudio?",
            1,
            20,
            3,
        )
        start = st.form_submit_button(
            "Preparar preguntas",
            disabled=not learner_id or pending_for_topic,
        )

    if start:
        latest_pending = store.list_runs(
            learner_id,
            statuses=("awaiting_diagnosis",),
        )
        if any(run["topic"].strip().casefold() == topic.casefold() for run in latest_pending):
            st.info("Ya hay un diagnóstico pendiente para este tema. Respondé esas preguntas antes de iniciar otro.")
        else:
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
    diagnosis_runs = [
        run
        for run in pending_diagnosis_runs
        if run["topic"].strip().casefold() not in duplicate_topics
    ]
    if not diagnosis_runs:
        st.caption("No hay diagnósticos pendientes para este identificador.")
    for run in diagnosis_runs:
        with st.expander(
            f"Continuar diagnóstico pendiente · {run['topic']} · {run['run_id']}",
            expanded=not approved_runs,
        ):
            st.markdown(f"**{run['topic']}** · {run['hours_per_week']} h/semana")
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
        weeks_key = f"weeks_{run['run_id']}"
        summary_key = f"summary_{run['run_id']}"
        revision_key = f"revision_{run['run_id']}"
        reset_revision_key = f"reset_revision_{run['run_id']}"
        if st.session_state.pop(reset_revision_key, False):
            st.session_state[weeks_key] = proposal.weeks
            st.session_state[summary_key] = proposal.summary
            st.session_state[revision_key] = ""
        with st.form(f"revise_{run['run_id']}"):
            requested_weeks = st.number_input(
                "¿En cuántas semanas querés completar el plan?",
                min_value=1,
                max_value=12,
                value=proposal.weeks,
                step=1,
                key=weeks_key,
            )
            edited_summary = st.text_area(
                "Objetivo del plan (no indiques acá la duración)",
                value=proposal.summary,
                key=summary_key,
            )
            revision_request = st.text_area(
                "¿Qué más querés ajustar?",
                placeholder="Por ejemplo: tengo solo 3 semanas y quiero priorizar roles y políticas.",
                key=revision_key,
            )
            revise_plan = st.form_submit_button("Generar nueva versión para revisar")
        if revise_plan:
            if _requests_daily_schedule(revision_request):
                st.info(
                    "Por ahora puedo organizar el plan por semanas, no día por día. "
                    "No generé una nueva versión; la propuesta actual sigue intacta. "
                    "Podés pedirme cambios de duración, objetivo o prioridades semanales."
                )
            elif len(edited_summary.strip()) < 10:
                st.error("El objetivo del plan debe tener al menos 10 caracteres.")
            elif (
                requested_weeks == proposal.weeks
                and edited_summary.strip() == proposal.summary
                and not revision_request.strip()
            ):
                st.info("Indicá una duración nueva o describí qué querés ajustar.")
            else:
                try:
                    duration_request = (
                        f"Reorganizá el plan actual para que dure exactamente "
                        f"{int(requested_weeks)} semanas. Conservá sus objetivos "
                        "esenciales y distribuí las actividades en esas semanas. "
                        f"Actualizá también el campo summary para que refleje "
                        f"exactamente {int(requested_weeks)} semanas; no conserves "
                        "una duración anterior."
                    )
                    request = (
                        f"Revisá esta propuesta de estudio: {proposal.model_dump_json()}. "
                        f"Usá este objetivo: {edited_summary.strip()}. "
                        f"{duration_request} "
                        f"Otros ajustes solicitados: {revision_request.strip() or 'Ninguno.'}"
                    )
                    result = run_agent(
                        request,
                        _model(),
                        stage="plan",
                        prior_observations=run["context"]["observations"],
                        diagnostic_answers=run["context"].get("diagnostic_answers", {}),
                        expected_topic=proposal.topic,
                        expected_hours_per_week=proposal.hours_per_week,
                        expected_weeks=int(requested_weeks),
                    )
                    if result.proposal is None:
                        raise RuntimeError("El agente finalizó sin entregar una propuesta revisada.")
                    revised_proposal = StudyPlanProposal.model_validate({
                        **result.proposal.model_dump(mode="json"),
                    })
                    revised = store.revise_pending_proposal(
                        run["run_id"],
                        revised_proposal,
                        expected_version=run["proposal_version"],
                        expected_hash=run["proposal_hash"],
                        plan_answer=result.answer,
                        observations=result.observations,
                        trace=result.trace,
                        usage=result.usage,
                        actor=learner_id,
                    )
                    st.session_state["notice"] = (
                        f"Se generó la propuesta v{revised['proposal_version']}. "
                        "Revisala antes de aprobar."
                    )
                    st.session_state[reset_revision_key] = True
                    st.rerun()
                except AgentProtocolError:
                    st.error(
                        "No pude generar una versión compatible con el formato semanal. "
                        "La propuesta actual sigue guardada; probá con un pedido semanal."
                    )
                except Exception as exc:
                    st.error(f"No se pudo generar la nueva versión: {exc}")

        st.markdown(f"**{proposal.topic}** · propuesta v{run['proposal_version']}")
        st.caption(run["context"].get("plan_answer", ""))
        _show_diagnostic(proposal)
        st.write(proposal.summary)
        for item in proposal.weekly_plan:
            st.markdown(f"- **Semana {item.week}: {item.focus}.** {item.practice}")
        st.caption("Fuentes: " + ", ".join(proposal.source_ids))

        approve_col, reject_col = st.columns(2)
        approve_col.button(
            "Aprobar y guardar",
            key=f"approve_{run['run_id']}",
            on_click=_approve_proposal,
            args=(
                run["run_id"],
                run["proposal_version"],
                run["proposal_hash"],
                learner_id,
            ),
        )
        reject_col.button(
            "Rechazar",
            key=f"reject_{run['run_id']}",
            on_click=_reject_proposal,
            args=(
                run["run_id"],
                run["proposal_version"],
                run["proposal_hash"],
                learner_id,
            ),
        )
        _show_trace(run)

    st.subheader("4. Retomar planes y avances")
    if not approved_runs:
        st.caption("Todavía no hay datos de avance para este identificador.")
    for run in approved_runs:
        proposal = run["proposal"]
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
            except (ValueError, RunConflictError) as exc:
                st.error(f"No se pudo guardar el avance: {exc}")
            else:
                st.session_state["notice"] = "Avance guardado para la próxima sesión."
                st.rerun()
        st.markdown(
            f"**{proposal.topic}** · "
            f"{run['completed_weeks']}/{proposal.weeks} semanas completadas"
        )
        _show_trace(run)
