# Base de Conocimiento DAMA-DMBOK — Gobernanza de Datos

## 1. Definición y propósito

La Gobernanza de Datos es el ejercicio de autoridad, control y toma de decisiones compartida (planificación, supervisión y ejecución) sobre la gestión de los activos de datos. Su objetivo principal es garantizar que los datos se gestionen como un activo estratégico, con reglas claras, trazabilidad y responsabilidad asignada.

## 2. Descentralización y reglas de negocio

En entornos de autoservicio (como Excel o tableros de BI descentralizados), distintas áreas pueden crear indicadores con definiciones propias no gobernadas.

- **Problema:** dos áreas presentan el mismo indicador (por ejemplo, margen o retención) con valores distintos por falta de criterios compartidos.
- **Mitigación organizacional:**
  - Separar la exploración libre de los indicadores **certificados** u oficiales.
  - Apoyarse en definiciones centralizadas (por ejemplo, capas semánticas o catálogos de métricas) y reglas de validación explícitas.
  - Formalizar excepciones y cambios de reglas mediante flujos de aprobación.

## 3. Roles y responsabilidades clave

- **Data Governance Council / Comité:** define políticas generales, prioridades y resolución de conflictos interáreas.
- **Data Owner (Dueño del dato):** referente de negocio responsable de aprobar definiciones, reglas de negocio, clasificación y criterios de calidad de su dominio. No actúa solo como bloqueo, sino como garante de consistencia.
- **Data Steward (Administrador del dato):** ejecuta en el día a día las políticas, documenta metadatos, gestiona incidencias de calidad y coordina linaje.
- **Custodios / Tecnología (IT / Data Engineering):** implementan controles técnicos, accesos, almacenamiento y pipelines alineados con las políticas.

## 4. Actividades centrales del ciclo de gobierno

1. **Definición de políticas y estándares:** alcances, retención, seguridad, privacidad y nomenclatura.
2. **Gestión de metadatos y linaje:** origen, transformaciones y consumo de cada atributo o KPI.
3. **Calidad y reglas de negocio:** criterios de completitud, unicidad, validez y consistencia verificables.
4. **Gestión de accesos y cumplimiento:** principio de mínimo privilegio, auditoría y revisión periódica.
5. **Gestión del cambio (HITL / aprobaciones):** control de versiones de reglas y planes antes de aplicarlos en producción.

## 5. Conexión con evaluación y diagnóstico (uso en el coach)

- **Nivel inicial:** distingue dato vs. información y reconoce la necesidad de un responsable.
- **Nivel intermedio:** diferencia roles (*Data Owner* vs. *Data Steward*), linaje y reglas de negocio en BI descentralizado.
- **Nivel avanzado:** diseña controles de certificación de KPIs, gestión de excepciones y métricas de adopción sin frenar la analítica.
