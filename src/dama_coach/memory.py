from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from .schemas import DiagnosticQuestion, StudyPlanProposal


class RunConflictError(RuntimeError):
    """La ejecución cambió de estado o versión desde que se leyó."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash(value: Any) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _sanitize(value: Any) -> Any:
    secret_markers = ("api_key", "apikey", "secret", "token", "password", "credential")
    if isinstance(value, dict):
        return {
            key: "***REDACTED***"
            if any(marker in str(key).casefold() for marker in secret_markers)
            else _sanitize(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_sanitize(item) for item in value]
    return value


class StudyPlanStore:
    """SQLite para estado durable, HITL, avance y trazabilidad del estudio."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS study_runs (
                    run_id TEXT PRIMARY KEY,
                    learner_id TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    hours_per_week INTEGER NOT NULL,
                    status TEXT NOT NULL CHECK (
                        status IN ('awaiting_diagnosis', 'pending_approval', 'approved', 'rejected')
                    ),
                    context_json TEXT NOT NULL,
                    proposal_json TEXT,
                    proposal_version INTEGER NOT NULL DEFAULT 0,
                    proposal_hash TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS approved_plans (
                    plan_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL UNIQUE REFERENCES study_runs(run_id),
                    learner_id TEXT NOT NULL,
                    proposal_json TEXT NOT NULL,
                    completed_weeks INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS run_events (
                    event_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES study_runs(run_id),
                    event_type TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_study_runs_learner_status
                    ON study_runs (learner_id, status, updated_at);
                CREATE INDEX IF NOT EXISTS idx_run_events
                    ON run_events (run_id, created_at);
                """
            )

    @contextmanager
    def _connection(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _event(
        conn: sqlite3.Connection,
        run_id: str,
        event_type: str,
        actor: str,
        payload: dict[str, Any],
    ) -> None:
        conn.execute(
            """
            INSERT INTO run_events (event_id, run_id, event_type, actor, payload_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("evt_" + uuid4().hex, run_id, event_type, actor, _json(_sanitize(payload)), _now()),
        )

    def create_diagnosis(
        self,
        *,
        learner_id: str,
        topic: str,
        hours_per_week: int,
        diagnosis_answer: str,
        questions: list[DiagnosticQuestion],
        source_ids: list[str],
        observations: list[dict[str, Any]],
        trace: list[dict[str, Any]],
        usage: list[dict[str, Any]],
    ) -> str:
        learner = learner_id.strip()
        if not learner:
            raise ValueError("El identificador de estudiante es obligatorio")
        if not 1 <= hours_per_week <= 40:
            raise ValueError("Las horas por semana deben estar entre 1 y 40")
        if not questions:
            raise ValueError("Se requiere al menos una pregunta de diagnóstico")

        run_id = "run_" + uuid4().hex[:16]
        now = _now()
        context = {
            "diagnosis_answer": diagnosis_answer,
            "questions": [question.model_dump() for question in questions],
            "source_ids": source_ids,
            "observations": observations,
            "trace": trace,
            "usage": usage,
        }
        with self._connection() as conn:
            conn.execute(
                """
                INSERT INTO study_runs (
                    run_id, learner_id, topic, hours_per_week, status,
                    context_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'awaiting_diagnosis', ?, ?, ?)
                """,
                (run_id, learner, topic, hours_per_week, _json(_sanitize(context)), now, now),
            )
            self._event(
                conn,
                run_id,
                "diagnosis_questions_prepared",
                "agent",
                {"question_count": len(questions), "source_ids": source_ids, "trace": trace},
            )
        return run_id

    def set_pending_proposal(
        self,
        run_id: str,
        proposal: StudyPlanProposal,
        *,
        diagnostic_answers: dict[str, str],
        plan_answer: str,
        trace: list[dict[str, Any]],
        usage: list[dict[str, Any]],
        actor: str = "agent",
    ) -> dict[str, Any]:
        proposal_data = proposal.model_dump(mode="json")
        proposal_json = _json(proposal_data)
        proposal_hash = _hash(proposal_data)
        with self._connection() as conn:
            row = conn.execute(
                "SELECT status, context_json FROM study_runs WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"No existe la ejecución {run_id}")
            if row["status"] != "awaiting_diagnosis":
                raise RunConflictError(f"No se puede proponer un plan desde {row['status']}")
            context = json.loads(row["context_json"])
            context["diagnostic_answers"] = diagnostic_answers
            context["plan_answer"] = plan_answer
            context["trace"] = context.get("trace", []) + trace
            context["usage"] = context.get("usage", []) + usage
            conn.execute(
                """
                UPDATE study_runs
                SET status='pending_approval', context_json=?, proposal_json=?,
                    proposal_version=1, proposal_hash=?, updated_at=?
                WHERE run_id=? AND status='awaiting_diagnosis'
                """,
                (_json(_sanitize(context)), proposal_json, proposal_hash, _now(), run_id),
            )
            self._event(
                conn,
                run_id,
                "approval_requested",
                actor,
                {"proposal_version": 1, "proposal_hash": proposal_hash, "trace": trace},
            )
        return self.get_run(run_id)

    def get_run(self, run_id: str) -> dict[str, Any]:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM study_runs WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"No existe la ejecución {run_id}")
            result = dict(row)
            result["context"] = json.loads(result.pop("context_json"))
            result["proposal"] = (
                StudyPlanProposal.model_validate_json(result["proposal_json"])
                if result["proposal_json"]
                else None
            )
            if result["status"] == "approved":
                plan = conn.execute(
                    "SELECT plan_id, completed_weeks FROM approved_plans WHERE run_id=?",
                    (run_id,),
                ).fetchone()
                result["plan_id"] = plan["plan_id"]
                result["completed_weeks"] = plan["completed_weeks"]
            return result

    def list_runs(
        self,
        learner_id: str,
        *,
        statuses: tuple[str, ...],
    ) -> list[dict[str, Any]]:
        if not statuses:
            return []
        placeholders = ",".join("?" for _ in statuses)
        with self._connection() as conn:
            rows = conn.execute(
                f"""
                SELECT run_id FROM study_runs
                WHERE learner_id=? AND status IN ({placeholders})
                ORDER BY updated_at DESC
                """,
                (learner_id.strip(), *statuses),
            ).fetchall()
        return [self.get_run(row["run_id"]) for row in rows]

    def supersede_duplicate_diagnoses(self, learner_id: str) -> int:
        learner = learner_id.strip()
        if not learner:
            return 0

        superseded: list[tuple[str, str, str]] = []
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT run_id, topic FROM study_runs
                WHERE learner_id=? AND status='awaiting_diagnosis'
                ORDER BY created_at DESC, run_id DESC
                """,
                (learner,),
            ).fetchall()
            latest_by_topic: dict[str, str] = {}
            for row in rows:
                topic_key = row["topic"].strip().casefold()
                kept_run_id = latest_by_topic.setdefault(topic_key, row["run_id"])
                if kept_run_id != row["run_id"]:
                    superseded.append((row["run_id"], kept_run_id, row["topic"]))

            now = _now()
            closed_count = 0
            for run_id, kept_run_id, topic in superseded:
                result = conn.execute(
                    """
                    UPDATE study_runs SET status='rejected', updated_at=?
                    WHERE run_id=? AND learner_id=? AND status='awaiting_diagnosis'
                    """,
                    (now, run_id, learner),
                )
                if result.rowcount:
                    self._event(
                        conn,
                        run_id,
                        "duplicate_diagnosis_superseded",
                        "system",
                        {"kept_run_id": kept_run_id, "topic": topic},
                    )
                    closed_count += 1
        return closed_count

    def edit_proposal(
        self,
        run_id: str,
        *,
        expected_version: int,
        expected_hash: str,
        changes: dict[str, Any],
        actor: str,
    ) -> dict[str, Any]:
        editable_fields = {"summary"}
        if not changes or set(changes) - editable_fields:
            raise ValueError("Solo se puede modificar el objetivo del plan")
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM study_runs WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"No existe la ejecución {run_id}")
            if (
                row["status"] != "pending_approval"
                or row["proposal_version"] != expected_version
                or row["proposal_hash"] != expected_hash
            ):
                raise RunConflictError("La propuesta cambió o ya no espera aprobación")

            proposal_data = json.loads(row["proposal_json"])
            proposal_data.update(changes)
            proposal = StudyPlanProposal.model_validate(proposal_data)
            new_data = proposal.model_dump(mode="json")
            new_hash = _hash(new_data)
            new_version = expected_version + 1
            updated = conn.execute(
                """
                UPDATE study_runs
                SET proposal_json=?, proposal_version=?, proposal_hash=?, updated_at=?
                WHERE run_id=? AND status='pending_approval'
                    AND proposal_version=? AND proposal_hash=?
                """,
                (
                    _json(new_data),
                    new_version,
                    new_hash,
                    _now(),
                    run_id,
                    expected_version,
                    expected_hash,
                ),
            )
            if updated.rowcount != 1:
                raise RunConflictError("La propuesta cambió durante la edición")
            self._event(
                conn,
                run_id,
                "proposal_edited",
                actor,
                {
                    "proposal_version": new_version,
                    "proposal_hash": new_hash,
                    "changed_fields": sorted(changes),
                },
            )
        return self.get_run(run_id)

    def revise_pending_proposal(
        self,
        run_id: str,
        proposal: StudyPlanProposal,
        *,
        expected_version: int,
        expected_hash: str,
        plan_answer: str,
        observations: list[dict[str, Any]],
        trace: list[dict[str, Any]],
        usage: list[dict[str, Any]],
        actor: str,
    ) -> dict[str, Any]:
        proposal_data = proposal.model_dump(mode="json")
        proposal_json = _json(proposal_data)
        proposal_hash = _hash(proposal_data)
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM study_runs WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"No existe la ejecución {run_id}")
            if (
                row["status"] != "pending_approval"
                or row["proposal_version"] != expected_version
                or row["proposal_hash"] != expected_hash
            ):
                raise RunConflictError("La propuesta cambió o ya no espera aprobación")

            context = json.loads(row["context_json"])
            context["plan_answer"] = plan_answer
            context["observations"] = observations
            context["trace"] = context.get("trace", []) + trace
            context["usage"] = context.get("usage", []) + usage
            new_version = expected_version + 1
            updated = conn.execute(
                """
                UPDATE study_runs
                SET context_json=?, proposal_json=?, proposal_version=?,
                    proposal_hash=?, updated_at=?
                WHERE run_id=? AND status='pending_approval'
                    AND proposal_version=? AND proposal_hash=?
                """,
                (
                    _json(_sanitize(context)),
                    proposal_json,
                    new_version,
                    proposal_hash,
                    _now(),
                    run_id,
                    expected_version,
                    expected_hash,
                ),
            )
            if updated.rowcount != 1:
                raise RunConflictError("La propuesta cambió durante la revisión")
            self._event(
                conn,
                run_id,
                "proposal_revised",
                actor,
                {
                    "proposal_version": new_version,
                    "proposal_hash": proposal_hash,
                    "weeks": proposal.weeks,
                    "trace": trace,
                },
            )
        return self.get_run(run_id)

    def approve(
        self,
        run_id: str,
        *,
        expected_version: int,
        expected_hash: str,
        actor: str,
    ) -> dict[str, Any]:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM study_runs WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"No existe la ejecución {run_id}")
            if row["status"] == "approved":
                if (
                    row["proposal_version"] == expected_version
                    and row["proposal_hash"] == expected_hash
                ):
                    return self.get_run(run_id)
                raise RunConflictError("La aprobación no coincide con la versión guardada")
            if (
                row["status"] != "pending_approval"
                or row["proposal_version"] != expected_version
                or row["proposal_hash"] != expected_hash
            ):
                raise RunConflictError("La aprobación no coincide con la propuesta vigente")

            proposal_data = json.loads(row["proposal_json"])
            plan_id = "plan_" + uuid4().hex[:16]
            now = _now()
            conn.execute(
                """
                INSERT INTO approved_plans (
                    plan_id, run_id, learner_id, proposal_json, completed_weeks, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 0, ?, ?)
                """,
                (plan_id, run_id, row["learner_id"], _json(proposal_data), now, now),
            )
            conn.execute(
                """
                UPDATE study_runs SET status='approved', updated_at=?
                WHERE run_id=? AND status='pending_approval'
                    AND proposal_version=? AND proposal_hash=?
                """,
                (now, run_id, expected_version, expected_hash),
            )
            self._event(
                conn,
                run_id,
                "human_approved",
                actor,
                {"proposal_version": expected_version, "proposal_hash": expected_hash, "plan_id": plan_id},
            )
        return self.get_run(run_id)

    def reject(
        self,
        run_id: str,
        *,
        expected_version: int,
        expected_hash: str,
        actor: str,
        comment: str = "",
    ) -> dict[str, Any]:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT status, proposal_version, proposal_hash FROM study_runs WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"No existe la ejecución {run_id}")
            if (
                row["status"] != "pending_approval"
                or row["proposal_version"] != expected_version
                or row["proposal_hash"] != expected_hash
            ):
                raise RunConflictError("El rechazo no coincide con la propuesta vigente")
            conn.execute(
                "UPDATE study_runs SET status='rejected', updated_at=? WHERE run_id=?",
                (_now(), run_id),
            )
            self._event(
                conn,
                run_id,
                "human_rejected",
                actor,
                {"proposal_version": expected_version, "proposal_hash": expected_hash, "comment": comment},
            )
        return self.get_run(run_id)

    def update_progress(
        self,
        run_id: str,
        *,
        completed_weeks: int,
        actor: str,
    ) -> dict[str, Any]:
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT r.status, p.proposal_json, p.completed_weeks
                FROM study_runs r JOIN approved_plans p ON p.run_id=r.run_id
                WHERE r.run_id=?
                """,
                (run_id,),
            ).fetchone()
            if row is None or row["status"] != "approved":
                raise RunConflictError("Solo se puede actualizar el avance de un plan aprobado")
            weeks = json.loads(row["proposal_json"])["weeks"]
            if not 0 <= completed_weeks <= weeks:
                raise ValueError(f"El avance debe estar entre 0 y {weeks} semanas")
            conn.execute(
                "UPDATE approved_plans SET completed_weeks=?, updated_at=? WHERE run_id=?",
                (completed_weeks, _now(), run_id),
            )
            self._event(
                conn,
                run_id,
                "progress_updated",
                actor,
                {"completed_weeks": completed_weeks, "previous_completed_weeks": row["completed_weeks"]},
            )
        return self.get_run(run_id)

    def get_events(self, run_id: str) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT event_id, event_type, actor, payload_json, created_at
                FROM run_events WHERE run_id=? ORDER BY created_at, event_id
                """,
                (run_id,),
            ).fetchall()
        return [
            {
                **dict(row),
                "payload": json.loads(row["payload_json"]),
            }
            for row in rows
        ]
