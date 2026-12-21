# Arquitectura y flujo de control

## Componentes

```mermaid
flowchart LR
    learner[Estudiante] --> ui[Streamlit]
    ui -->|tema y disponibilidad| agent[Agente de estudio]
    skill[Skill exam-coach] --> agent
    agent -->|decisión estructurada| runtime[Runtime y validación Pydantic]
    runtime --> search[search_material]
    runtime --> questions[get_diagnostic_questions]
    search --> kb[(data/dama_kb.md)]
    questions --> agent
    kb --> agent
    agent -->|preguntas| ui
    ui -->|respuestas| agent
    agent -->|propuesta + fuentes| runtime
    runtime -->|diagnóstico breve + recomendación| ui
    runtime -->|propuesta pendiente| sqlite[(SQLite)]
    ui -->|editar / aprobar / rechazar| human[Human-in-the-Loop]
    human -->|aprobar versión vigente| sqlite
    human -->|rechazar| log[Event log]
    runtime --> log
    agent <-->|API externa| gemini[Google Gemini]
    sqlite -->|plan y avance| ui
```

## Límites de confianza

- Gemini propone una acción JSON; no ejecuta Python ni accede directamente a SQLite o archivos.
- El runtime acepta únicamente las tools registradas, valida argumentos y registra observaciones. Una respuesta mal formada termina con un error visible.
- La búsqueda solo usa la base de conocimiento incluida. Las fuentes que cita el plan deben ser identificadores devueltos por esa tool.
- La propuesta se persiste como pendiente, separada del plan aprobado. Una edición cambia su versión y su hash; se exige aprobación explícita de esa versión.
- El diagnóstico es breve y la recomendación orientativa. Tras la aprobación, el plan y sus semanas permanecen sin cambios; solo se actualiza el avance.
- El rechazo y las aprobaciones quedan en el historial de eventos. El progreso solo puede cambiar para planes aprobados.

## Estados principales

```text
awaiting_diagnosis
  └─ respuestas + plan validado → pending_approval
       ├─ edición → pending_approval (versión nueva)
       ├─ aprobación de versión/hash vigentes → approved
       └─ rechazo → rejected
approved
  └─ actualización de avance → approved
```

La skill, la memoria persistente y el estado de ejecución son conceptos separados: la skill contiene procedimiento reutilizable; SQLite conserva propuestas, decisiones y avance; la traza registra lo ocurrido en cada recorrido.
