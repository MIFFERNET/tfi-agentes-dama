from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dama_coach.agent import run_agent
from dama_coach.memory import StudyPlanStore
from dama_coach.tools import get_diagnostic_questions, search_material

KB_PATH = ROOT / "data" / "dama_kb.md"
SKILL_PATH = ROOT / "skills" / "exam-coach" / "SKILL.md"


class ScriptedModel:
    def __init__(self, decisions):
        self.decisions = iter(decisions)

    def generate_json(self, prompt, *, system_instruction):
        del prompt, system_instruction
        return json.dumps(next(self.decisions), ensure_ascii=False)


def _tool_event_names(*results):
    return [
        event["tool"]
        for result in results
        for event in result.trace
        if event["event"] == "observation"
    ]


def _compact_trace(*results):
    compact = []
    for result in results:
        for event in result.trace:
            if event["event"] == "decision":
                decision = event["decision"]
                compact.append({
                    "step": event["step"],
                    "event": "decision",
                    "action": decision["action"],
                    "tool_name": decision["tool_name"],
                    "result_kind": decision["result_kind"],
                })
                continue
            observation = event["observation"]
            data = observation.get("data", {})
            compact.append({
                "step": event["step"],
                "event": "observation",
                "tool": event["tool"],
                "ok": observation["ok"],
                "source_ids": [hit["source_id"] for hit in data.get("hits", [])],
                "question_ids": [question["id"] for question in data.get("questions", [])],
                "error": observation.get("error"),
            })
    return compact


def _full_case(case):
    topic = case["topic"]
    query = case.get("query", topic)
    diagnostic_questions = get_diagnostic_questions(topic)["questions"]
    diagnosis_model = ScriptedModel([
        {"action": "tool", "tool_name": "search_material", "arguments": {"query": query}},
        {"action": "tool", "tool_name": "get_diagnostic_questions", "arguments": {"topic": topic}},
        {
            "action": "final",
            "result_kind": "diagnosis",
            "questions": diagnostic_questions,
            "final_answer": "Preguntas seleccionadas para orientar el estudio.",
        },
    ])
    diagnosis = run_agent(
        f"Diagnosticar {topic}",
        diagnosis_model,
        stage="diagnosis",
        kb_path=KB_PATH,
        skill_path=SKILL_PATH,
    )
    plan_hits = search_material(query, kb_path=KB_PATH)["hits"]
    if not plan_hits:
        raise AssertionError(f"El dataset no recuperó material para {topic}")
    source_id = plan_hits[0]["source_id"]
    weeks = [
        {"week": 1, "focus": "Conceptos clave", "practice": "Explicar los conceptos con un ejemplo."},
        {"week": 2, "focus": "Aplicación", "practice": "Resolver un caso práctico del tema."},
    ]
    plan_model = ScriptedModel([
        {"action": "tool", "tool_name": "search_material", "arguments": {"query": query}},
        {
            "action": "final",
            "result_kind": "plan",
            "final_answer": "Plan de estudio generado para revisión.",
            "plan": {
                "topic": topic,
                "hours_per_week": case["hours_per_week"],
                "weeks": 2,
                "diagnostic_level": "intermedio",
                "diagnostic_summary": "Las respuestas permiten comenzar por conceptos y aplicación.",
                "diagnostic_recommendation": "Aplicá los conceptos a un caso y justificá las decisiones de gobierno.",
                "summary": "Consolidar conceptos y aplicarlos a un caso realista.",
                "weekly_plan": weeks,
                "source_ids": [source_id],
            },
        },
    ])
    plan = run_agent(
        f"Preparar un plan de estudio para {topic}",
        plan_model,
        stage="plan",
        prior_observations=diagnosis.observations,
        diagnostic_answers=case["answers"],
        expected_topic=topic,
        expected_hours_per_week=case["hours_per_week"],
        kb_path=KB_PATH,
        skill_path=SKILL_PATH,
    )
    used_tools = _tool_event_names(diagnosis, plan)
    missing_tools = sorted(set(case["expected_tools"]) - set(used_tools))
    if missing_tools:
        raise AssertionError(f"Faltan tools esperadas: {missing_tools}")
    if plan.proposal is None or not set(plan.proposal.source_ids).issubset({source_id}):
        raise AssertionError("El plan no quedó fundamentado en la fuente recuperada")

    with TemporaryDirectory() as temp_dir:
        store = StudyPlanStore(Path(temp_dir) / "study.sqlite")
        run_id = store.create_diagnosis(
            learner_id="eval",
            topic=topic,
            hours_per_week=case["hours_per_week"],
            diagnosis_answer=diagnosis.answer,
            questions=diagnosis.questions,
            source_ids=[source_id],
            observations=diagnosis.observations,
            trace=diagnosis.trace,
            usage=diagnosis.usage,
        )
        pending = store.set_pending_proposal(
            run_id,
            plan.proposal,
            diagnostic_answers=case["answers"],
            plan_answer=plan.answer,
            trace=plan.trace,
            usage=plan.usage,
        )
        approved = store.approve(
            run_id,
            expected_version=pending["proposal_version"],
            expected_hash=pending["proposal_hash"],
            actor="eval",
        )
        progressed = store.update_progress(run_id, completed_weeks=1, actor="eval")
        if approved["status"] != "approved" or progressed["completed_weeks"] != 1:
            raise AssertionError("No se pudo persistir la aprobación y el avance")
        events = [event["event_type"] for event in store.get_events(run_id)]

    results = [diagnosis, plan]
    return {
        "id": case["id"],
        "task_success": True,
        "expected_tools": case["expected_tools"],
        "selected_tools": used_tools,
        "tool_calls": len(used_tools),
        "tool_errors": sum(
            event["observation"].get("ok") is False
            for result in results
            for event in result.trace
            if event["event"] == "observation"
        ),
        "source_ids": plan.proposal.source_ids,
        "approval_and_progress_persisted": True,
        "events": events,
        "trace": _compact_trace(*results),
    }


def _search_case(case):
    result = search_material(case["query"], kb_path=KB_PATH)
    selected = "search_material"
    success = bool(result["hits"])
    expected_tools = (
        case["expected_tools"]
        if "expected_tools" in case
        else [case["expected_tool"]]
    )
    return {
        "id": case["id"],
        "task_success": success,
        "expected_tools": expected_tools,
        "selected_tools": [selected],
        "tool_calls": 1,
        "tool_errors": 0 if success else 1,
        "source_ids": [hit["source_id"] for hit in result["hits"]],
        "approval_and_progress_persisted": None,
        "events": [],
        "trace": [{
            "event": "observation",
            "tool": selected,
            "ok": success,
            "source_ids": [hit["source_id"] for hit in result["hits"]],
            "question_ids": [],
            "error": None if success else "No se recuperó material.",
        }],
    }


def main():
    dataset_path = ROOT / "evals" / "dataset.jsonl"
    cases = [
        json.loads(line)
        for line in dataset_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    case_results = [
        _full_case(case) if "answers" in case else _search_case(case)
        for case in cases
    ]
    required_tools = sum(len(result["expected_tools"]) for result in case_results)
    selected_expected = sum(
        len(set(result["expected_tools"]) & set(result["selected_tools"]))
        for result in case_results
    )
    tool_calls = sum(result["tool_calls"] for result in case_results)
    tool_errors = sum(result["tool_errors"] for result in case_results)
    success_count = sum(result["task_success"] for result in case_results)
    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "evaluation_type": "offline runtime-contract simulation with scripted model decisions",
        "does_not_measure": [
            "calidad o exactitud de Gemini en vivo",
            "preparación real del estudiante para un examen oficial",
            "latencia o costo de un proveedor externo",
        ],
        "metrics": {
            "cases": len(case_results),
            "task_success": success_count,
            "task_success_rate": round(success_count / len(case_results), 3) if case_results else 0,
            "expected_tool_selection_rate": round(selected_expected / required_tools, 3) if required_tools else 0,
            "tool_calls": tool_calls,
            "tool_errors": tool_errors,
            "tool_success_rate": round((tool_calls - tool_errors) / tool_calls, 3) if tool_calls else 0,
        },
        "cases": case_results,
    }
    output_path = ROOT / "evals" / "results.json"
    output_path.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(output["metrics"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
