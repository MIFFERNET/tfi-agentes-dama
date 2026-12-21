# Asistente de estudio DAMA

Prototipo de Trabajo Final Integrador para preparar un tema acotado de la certificación DAMA. Fecha de entrega acordada con el docente: **21 de diciembre de 2026**.

## 1. Nombre del proyecto

**Asistente de estudio DAMA (DAMA Study Coach).**

## 2. Integrantes

- María Laura Iffernet
- Lorena Iffernet

## 3. Problema

Quien estudia para una certificación necesita convertir materiales dispersos en un recorrido de estudio acotado, detectar qué conceptos necesita reforzar y recuperar el avance sin rehacer el diagnóstico en cada sesión.

## 4. Usuario / destinatario

Personas que preparan contenidos introductorios de DAMA y quieren organizar su estudio con orientación y seguimiento. El prototipo no es un examen oficial ni certifica que alguien esté listo para aprobar.

## 5. Descripción

El recorrido principal es:

1. La persona indica cuántas horas semanales puede dedicar a Gobernanza de Datos.
2. Durante el diagnóstico, el agente decide el orden de las tools y recupera materiales y preguntas antes de finalizar. Si intenta terminar antes, el runtime le pide completar lo que falta.
3. La persona responde las preguntas; el agente presenta un diagnóstico breve, una recomendación y un plan semanal fundamentado en los materiales consultados.
4. El plan queda pendiente. La persona puede modificar el objetivo, aprobarlo o rechazarlo.
5. Solo después de aprobarlo se guarda como plan activo. El diagnóstico y la recomendación son orientativos; una vez aprobado, el plan no se modifica. El avance se conserva en SQLite y puede retomarse usando el mismo identificador de estudiante.

## 6. Arquitectura

El proyecto utiliza un agente único con un ciclo acotado **decidir → actuar → observar**. El modelo propone acciones en JSON; el runtime valida el esquema, restringe la selección a las tools registradas y conserva la traza.

```mermaid
flowchart TD
    U[Persona usuaria] --> UI[Interfaz Streamlit]
    UI --> A[Agente de estudio]
    S[Skill exam-coach] --> A
    A -->|decide| R[Runtime: valida decisión y límites]
    R --> T1[Tool: buscar material]
    R --> T2[Tool: preguntas diagnósticas]
    T1 --> KB[Base DAMA local]
    T2 --> A
    KB --> A
    A -->|propuesta versionada| H[Revisión humana: editar, aprobar o rechazar]
    H -->|aprobar| DB[(SQLite: planes y avance)]
    H -->|rechazar| E[Event log]
    R --> E
    DB --> UI
    L[Google Gemini API] <--> A
```

La skill está en `skills/exam-coach/SKILL.md` y se carga para las decisiones del agente. Las tools y sus entradas están validadas con Pydantic. El estado de la ejecución, las propuestas pendientes, las decisiones humanas, los planes aprobados y el avance se guardan en SQLite. El modelo externo se usa para la selección dinámica de tools y la generación de respuestas y planes; la base de conocimiento se mantiene en `data/dama_kb.md`, relativo a la raíz del repositorio.

## 7. Decisiones técnicas

- **Agente único:** el alcance inicial se limita a Gobernanza de Datos; un sistema multiagente no agrega valor demostrado para este flujo.
- **Modelo:** Gemini mediante `google-genai`, configurable con `GEMINI_MODEL`. Se registra modelo, latencia y tokens de entrada/salida por llamada. Si falta la clave o falla el proveedor, la aplicación muestra el error; no cambia silenciosamente a un modelo simulado.
- **Tools:** `search_material` recupera secciones por coincidencia léxica de la base local y `get_diagnostic_questions` entrega preguntas para el tema. El agente puede elegir el orden dinámicamente, pero el runtime requiere ambas antes de aceptar el diagnóstico y registra cada decisión/resultado.
- **RAG:** no se incorpora un vector store. Para esta base pequeña y curada, la búsqueda léxica es suficiente y más sencilla de evaluar; se limita a coincidencia de términos.
- **Persistencia:** SQLite, con separación entre propuesta pendiente y plan aprobado.
- **Human-in-the-Loop:** cada propuesta tiene versión y hash. Editar el objetivo crea una versión nueva que requiere aprobación; aprobar una versión obsoleta se rechaza. Rechazar no crea un plan activo.
- **Diagnóstico:** el agente entrega un resumen de hasta 45 palabras y una recomendación breve basada en las respuestas. Ambos se muestran antes y después de aprobar el plan; no alteran las semanas aprobadas.
- **Evaluación:** tests de tools, ciclo del agente y estados HITL; dataset de casos y evaluación de contrato offline. La evaluación offline usa decisiones de modelo simuladas y no mide la calidad de Gemini en vivo.

## 8. Instalación

Requisitos: Python 3.10 o posterior.

```bash
git clone https://github.com/MIFFERNET/tfi-agentes-dama.git
cd tfi-agentes-dama
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

En Windows, activar el entorno con `.venv\Scripts\activate`.

El agente es autónomo en este repositorio: el código está en `src/`, el conocimiento en `data/` y las dependencias se instalan en `.venv`. `mi-proyecto` es solo material de referencia y no es una dependencia de ejecución.

## 9. Configuración

Editar `.env` y completar:

```dotenv
GEMINI_API_KEY=tu_clave
GEMINI_MODEL=gemini-2.5-flash
STUDY_PROGRESS_PATH=data/study_progress.sqlite
```

No versionar `.env` ni incluir claves, tokens o credenciales reales en el repositorio. La clave es necesaria para el uso en vivo del agente; los tests no hacen llamadas externas.

## 10. Ejecución

Desde la raíz del repositorio y con el entorno virtual activado:

```bash
PYTHONPATH=src streamlit run streamlit_app.py
```

La aplicación queda disponible en la URL local que informa Streamlit. El archivo SQLite se crea en `data/study_progress.sqlite` por defecto.

## 11. Uso

1. Ingresar un nombre o identificador estable para recuperar el progreso. Si ya hay un plan aprobado, se muestra al ingresar; los diagnósticos pendientes quedan contraídos para no volver a presentar las preguntas de inmediato.
2. Indicar las horas semanales disponibles y preparar el diagnóstico del tema habilitado.
3. Responder las preguntas que propone el agente.
4. Revisar el diagnóstico breve y la recomendación, además de la propuesta semanal. Antes de aprobar, se puede cambiar la duración o pedir otros ajustes, que generan una nueva versión.
5. Aprobar la versión revisada para guardarla, o rechazarla. El plan aprobado permite actualizar las semanas completadas en sesiones posteriores.

Ejemplo reproducible: iniciar con 3 horas semanales; explicar que la gobernanza alinea decisiones y responsabilidades; diferenciar que el Data Owner aprueba definiciones y reglas, mientras el Data Steward mantiene metadatos y calidad; y proponer un flujo para aprobar cambios de reglas de negocio. Revisar el diagnóstico y el plan semanal, aprobarlo y registrar una semana completada.

La sección **Trazabilidad del agente** muestra decisiones, tools y resultados persistidos para cada recorrido.
La detección de diagnósticos duplicados se aplica al identificador de estudiante activo: si tiene varios diagnósticos pendientes del mismo tema, puede conservar el más reciente; los anteriores se cierran sin borrar su trazabilidad. El identificador organiza el progreso, pero no es una cuenta autenticada.

## 12. Evaluación

Ejecutar pruebas:

```bash
PYTHONPATH=src python -m pytest -q
```

Ejecutar la evaluación offline reproducible:

```bash
PYTHONPATH=src python evals/run_evals.py
```

Los casos están en `evals/dataset.jsonl` y los resultados ejecutados en `evals/results.json`. La última ejecución registrada completó 3/3 casos simulados, seleccionó el 100% de las tools esperadas y tuvo 7 llamadas sin errores. La simulación comprueba el contrato del runtime, la validación de fuentes, el guardado por aprobación y el registro de trazas; no mide la calidad de Gemini en vivo ni la preparación real para un examen.

## 13. Limitaciones

- El alcance temático se limita a Gobernanza de Datos; no cubre el resto de DAMA-DMBOK ni otras certificaciones.
- La planificación se organiza por semanas; no genera cronogramas detallados día por día.
- La búsqueda es léxica y la base incluida es un resumen didáctico propio; no reemplaza DAMA-DMBOK ni los materiales oficiales.
- El diagnóstico es orientativo. Las respuestas se envían a Gemini al generar el plan y quedan guardadas en SQLite local junto con el estado del recorrido.
- La aplicación no tiene autenticación multiusuario; el identificador de estudiante no es un mecanismo de seguridad.
- La persistencia es local al entorno donde se ejecuta. No hay despliegue público, video de demo ni evaluación automatizada en vivo contra Gemini.
- La calidad del contenido generado requiere revisión humana. La aprobación guarda un plan de estudio, no otorga aprobación académica ni certificación.
