# Haneka Agent

[English](README.md) · [中文](README.zh-CN.md) · Español · [اردو](README.ur-pk.md)

**Una distribución de [Hermes Agent](https://github.com/NousResearch/hermes-agent) (Nous Research) enfocada en la fiabilidad de agentes de larga duración.**

Haneka no cambia el comportamiento del núcleo upstream y solo añade capacidades puramente aditivas — tablas nuevas, claves de configuración nuevas, endpoints nuevos, sin reinterpretar nunca la semántica de upstream. El lema en una frase: _funciona durante días sin romperse; si se rompe, se recupera sin repetir efectos secundarios._

| Capacidad                | Módulo                                              | Qué te da                                                                                                                                                                                                       |
| ------------------------ | --------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Libro de efectos         | `agent/effect_ledger.py`                            | Registro persistente a nivel de herramienta: los efectos externos ya ejecutados son consultables y reproducibles de forma idempotente — la recuperación nunca cobra ni envía dos veces                          |
| Escrituras por paso      | `hermes_state_step_writes.py`                       | Idempotencia de escritura a nivel de tarea (tabla aditiva): una escritura lógica recuperada tras un fallo nunca se duplica                                                                                      |
| Lease de cron            | `cron/job_lease.py`                                 | Tabla aditiva `job_leases` + sello `lease_fence`: las ejecuciones cron perdidas las recupera el titular del lease en lugar de duplicarse                                                                        |
| Política de reanudación  | `cron/resume_policy.py`, `agent/resume_compat.py`   | Clasificador `resume_hint` para ejecuciones perdidas; las reanudaciones con provenance drift del recibo se rechazan de plano                                                                                    |
| Retención de replays     | `agent/replay_cleanup.py` + config                  | Retención opcional del archivo de replays; hook de limpieza post-compaction de ejemplo en [`docs/hooks/`](docs/hooks/README.md); las sesiones terminadas quedan fijadas y el historial archivado nunca se borra |
| Observabilidad del libro | `hermes_cli/web_routers/effect_ledger.py` + desktop | Endpoint de estadísticas de solo lectura y tarjeta de escritorio de solo lectura                                                                                                                                |

Todo lo demás es Haneka Agent upstream, sin cambios: el bucle de aprendizaje (habilidades creadas desde la experiencia y mejoradas durante el uso, búsqueda FTS5 de sesiones), memoria persistente y modelado del usuario, la pasarela de mensajería (Telegram, Discord, Slack, WhatsApp, Signal, Email) junto con la TUI completa, el planificador cron integrado, subagentes aislados y scripts de herramientas por RPC, y enrutamiento de modelos sin ataduras.

## Instalación

Haneka se instala desde este repositorio. (El one-liner de upstream instala Haneka Agent upstream, no Haneka.)

```bash
# clona este repositorio y luego:
git checkout v0.4.2   # primera versión de Haneka publicada como tag v0.4.N
uv sync --group dev           # requiere uv; Python 3.11–3.14
```

El punto de entrada de la CLI conserva el nombre de comando de upstream `hermes` (identificador interno, sin cambios):

```bash
hermes              # CLI interactiva — inicia una conversación
hermes model        # Elige tu proveedor y modelo LLM
hermes tools        # Configura qué herramientas están habilitadas
hermes gateway      # Pasarela de mensajería (Telegram, Discord, etc.)
hermes desktop      # Construye y lanza la app de escritorio (variante Haneka)
hermes setup        # Asistente de configuración completo
hermes doctor       # Diagnostica cualquier problema
```

## Versiones y sincronización con upstream

Haneka conserva el mecanismo de versionado por git tags de upstream en lugar de inventar uno propio. Las versiones de Haneka se etiquetan `v0.4.N` (cortadas desde la rama de instantánea `desktop`). El diff completo contra upstream por lotes, los comandos de construcción/pruebas y los fallos de pruebas preexistentes (no introducidos por Haneka) están documentados en [HANEKA.md](HANEKA.md).

## Documentación

- [HANEKA.md](HANEKA.md) — qué añade Haneka, el diff por lotes contra upstream, versionado, estado de pruebas
- [docs/hooks/](docs/hooks/README.md) — hooks de shell de ejemplo incluidos en la distribución
- [CONTRIBUTING.md](CONTRIBUTING.md) — guía de desarrollo y contribución (guía de upstream; aplica al núcleo compartido)
- [SECURITY.md](SECURITY.md) — modelo de confianza y reporte de vulnerabilidades
- Documentación de referencia de upstream: [hermes-agent.nousresearch.com/docs](https://hermes-agent.nousresearch.com/docs/) — el comportamiento del núcleo no cambia, así que los docs de upstream aplican tal cual

## Migración desde OpenClaw, Claude Code, Codex CLI o Cursor

`hermes setup` puede importar tu configuración, memorias y habilidades de esos agentes (y, desde OpenClaw, claves API si lo pides). En cualquier momento tras instalar:

```bash
hermes plugins install agent-importers          # una vez por perfil
hermes import-agent openclaw                    # migración interactiva (preset completo)
hermes import-agent openclaw --dry-run          # vista previa de qué se migraría
hermes import-agent openclaw --migrate-secrets  # incluye claves API permitidas
hermes import-agent claude-code                 # o codex / cursor
```

## Contribuir

Las contribuciones son bienvenidas — consulta [CONTRIBUTING.md](CONTRIBUTING.md) para la configuración de desarrollo, el estilo de código y el proceso de PR. Las notas de diseño específicas de Haneka están en [HANEKA.md](HANEKA.md).

## Licencia

MIT — ver [LICENSE](LICENSE) (Copyright (c) 2025 Nous Research).

Construido sobre el [proyecto Hermes](https://github.com/NousResearch/hermes-agent) bajo licencia MIT, de Nous Research.
