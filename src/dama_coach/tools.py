from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field, ValidationError

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_KB_PATH = ROOT / "data" / "dama_kb.md"
_STOP_WORDS = {
    "and", "are", "for", "from", "how", "the", "what", "with",
    "como", "con", "cual", "cuales", "de", "del", "el", "en", "es",
    "la", "las", "los", "que", "qué", "una", "un", "por",
}
_TOKEN_ALIASES = {
    "data": "datos",
    "governance": "gobernanza",
}


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchMaterialArgs(ToolInput):
    query: str = Field(min_length=2, max_length=300)
    limit: int = Field(default=3, ge=1, le=5)


class DiagnosticQuestionsArgs(ToolInput):
    topic: str = Field(min_length=2, max_length=120)


def _normalize(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _tokens(value: str) -> set[str]:
    tokens = set()
    for token in re.findall(r"\w+", _normalize(value)):
        token = _TOKEN_ALIASES.get(token, token)
        if len(token) > 2 and token not in _STOP_WORDS:
            tokens.add(token)
    return tokens


def _knowledge_sections(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"No se encontró la base de conocimiento: {path}")

    sections: list[dict[str, str]] = []
    title = "Introducción"
    content: list[str] = []
    document_title: str | None = None

    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# ") and not sections and not content:
            document_title = line[2:].strip()
            continue
        if line.startswith("## "):
            section_content = "\n".join(content).strip()
            if section_content:
                sections.append({"title": title, "content": section_content})
            title = line[3:].strip()
            content = [document_title] if document_title and not sections else []
        else:
            content.append(line)

    if content:
        sections.append({"title": title, "content": "\n".join(content).strip()})

    return [section for section in sections if section["content"]]


def search_material(
    query: str,
    *,
    kb_path: Path = DEFAULT_KB_PATH,
    limit: int = 3,
) -> dict[str, Any]:
    args = SearchMaterialArgs(query=query, limit=limit)
    query_tokens = _tokens(args.query)
    ranked: list[dict[str, Any]] = []

    for section in _knowledge_sections(kb_path):
        section_tokens = _tokens(section["title"] + " " + section["content"])
        overlap = len(query_tokens & section_tokens)
        if overlap == 0:
            continue
        normalized_title = re.sub(r"[^a-z0-9]+", "-", _normalize(section["title"])).strip("-")
        ranked.append({
            "source_id": f"dama_kb.md#{normalized_title}",
            "title": section["title"],
            "excerpt": section["content"][:900],
            "relevance": round(overlap / max(len(query_tokens), 1), 3),
        })

    ranked.sort(key=lambda hit: (-hit["relevance"], hit["title"]))
    return {"query": args.query, "hits": ranked[:args.limit]}


_DIAGNOSTIC_QUESTIONS = {
    "gobernanza": [
        {"id": "governance-purpose", "text": "¿Qué problema de negocio debería resolver una iniciativa de gobernanza de datos?"},
        {"id": "governance-roles", "text": "¿Cómo diferenciarías las responsabilidades de un Data Owner y un Data Steward?"},
        {"id": "governance-policy", "text": "¿Qué política o decisión concreta ayudaría a mejorar el uso confiable de los datos?"},
    ],
}


def get_diagnostic_questions(topic: str) -> dict[str, Any]:
    args = DiagnosticQuestionsArgs(topic=topic)
    normalized_topic = _normalize(args.topic)
    matched = next(
        (key for key in _DIAGNOSTIC_QUESTIONS if key in normalized_topic),
        None,
    )
    if matched is None:
        raise ValueError("Tema fuera del alcance inicial. Usá Gobernanza de Datos.")
    return {
        "topic": args.topic,
        "questions": _DIAGNOSTIC_QUESTIONS[matched],
    }


TOOL_DESCRIPTIONS = {
    "search_material": {
        "description": "Recupera fragmentos relevantes de la base de conocimiento DAMA local.",
        "arguments": SearchMaterialArgs.model_json_schema(),
    },
    "get_diagnostic_questions": {
        "description": "Devuelve preguntas de diagnóstico del tema DAMA elegido.",
        "arguments": DiagnosticQuestionsArgs.model_json_schema(),
    },
}


def execute_tool(
    name: str,
    arguments: dict[str, Any],
    *,
    kb_path: Path = DEFAULT_KB_PATH,
) -> dict[str, Any]:
    handlers: dict[str, tuple[type[BaseModel], Callable[..., Any]]] = {
        "search_material": (
            SearchMaterialArgs,
            lambda **values: search_material(kb_path=kb_path, **values),
        ),
        "get_diagnostic_questions": (
            DiagnosticQuestionsArgs,
            get_diagnostic_questions,
        ),
    }
    if name not in handlers:
        return {"ok": False, "error": f"Tool no permitida: {name}"}

    input_model, handler = handlers[name]
    try:
        validated = input_model.model_validate(arguments)
        result = handler(**validated.model_dump())
    except (ValidationError, OSError, ValueError, KeyError) as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "data": result}
