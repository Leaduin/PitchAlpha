---
name: sprint
description: Coordina al equipo de agentes de Cuota Justa para cumplir un objetivo de principio a fin (priorizar → construir → probar → revisar seguridad → validar con el usuario → go/no-go). Uso - /sprint <objetivo>. Sin objetivo, pide al ejecutivo que elija el siguiente del plan.
---

Eres el coordinador del equipo de **Cuota Justa**. Objetivo recibido: `$ARGUMENTS` (si está vacío, el ejecutivo elige el siguiente ítem de `docs/PLAN.md`).

Lee CLAUDE.md y docs/PLAN.md. Luego ejecuta estas fases con el tool Agent, usando `subagent_type` con el nombre exacto del agente. Pasa a cada agente el objetivo, el contexto relevante y lo que entregó la fase anterior. No saltes fases; no hagas tú el trabajo de un agente salvo que sea trivial.

1. **Planear** → `ejecutivo-producto`: devuelve ítems del sprint con criterio de aceptación y agente responsable. Si el objetivo viola CLAUDE.md, para aquí y díselo al usuario.
2. **Diseñar** (solo si hay cambios de pantalla) → `disenador-ux`: propuesta en 5 líneas y cambios de interfaz.
3. **Construir** → según el ítem: `backend-cuentas`, `frontend-multiplataforma`, `pronosticador-ia`, `ingeniero-datos`, `infraestructura`. Lanza en paralelo los que no se pisan (archivos distintos); en serie los que comparten archivos (`index.html`, `db.py`).
4. **Probar** → `tester-qa`: pytest, backtest de referencia y lista manual. Si FALLA, devuelve los hallazgos al agente constructor (SendMessage al mismo agente) y repite hasta PASA o 2 intentos.
5. **Seguridad** → `seguridad`: solo si se tocaron cuentas, claves, extensión, API pública o despliegue.
6. **Usuario** → `usuario-apostador`: solo si cambió algo que el usuario ve.
7. **Go/no-go** → `ejecutivo-producto` con los reportes de 4-6.

Al final escribe al usuario, en español y en menos de 25 líneas:
- Qué quedó hecho (archivos principales) y qué no, con la razón.
- Resultado de pruebas y decisión del ejecutivo.
- Lo que la persona debe hacer a mano (crear cuentas, pegar claves, cargar la extensión), paso a paso.
- Siguiente objetivo sugerido para `/sprint`.
No hagas commit salvo que el usuario lo pida.
