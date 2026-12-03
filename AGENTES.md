# AGENTES.md: ControlBot

> **Antes de trabajar, lee y aplica [PLAN-AGENTES.md](https://github.com/pl0n3r/factory/blob/main/PLAN-AGENTES.md)**. Si contradice este archivo, gana el plan.

## Contrato técnico

- **Stack:** PHP 8.5 + MariaDB, desplegable en Hostinger shared hosting (sin procesos Node permanentes ni WebSockets; tareas periódicas por cron).
- **Separación:** app, base de datos y deploy propios; nunca comparte código ni base con Condor.
- **Seguridad:** acceso solo del dueño (passkey o contraseña + 2FA TOTP), CSRF, rate limiting y sesiones cortas; la API del puente solo acepta llaves por perfil emparejadas y revocables.
- **Nunca** se guardan ni escriben contraseñas de ChatGPT, ni se resuelven captchas o verificaciones; el login de cada cuenta lo hace el dueño.
- Los tokens de GitHub y Sentry viven solo en el `.env` del servidor.
- Bitácora de toda acción del dueño y de los agentes.
- **Decisiones del dueño:** `decisiones.yml` es normativo (D-054 a D-059); no se revierte.
- **Factory v1:** CI, coordinación `/tomar`, criterios de aceptación, roles, etiquetas, releases, política, privacidad, deploy y observación se consumen desde `pl0n3r/factory/.github/workflows/...@v1`.
- **Privacidad:** alias de cuentas, estados de agentes, bitácora y, opcionalmente, respuestas de chats se declaran en `datos.yml`. Los datos del responsable permanecen `[COMPLETAR POR EL DUEÑO]` durante construcción.
- **Producción:** deploy y observación permanecen fail-closed hasta que un Issue explícito configure dominio, secretos y adapters; un merge de gobernanza no equivale a go-live.
- **AutoFactory:** es el puente externo estable del navegador. No se modifica desde trabajo ordinario de ControlBot mientras siga estable; solo se abre/toma trabajo allí cuando una integración concreta de ControlBot lo requiera.

## Orden vigente del dueño

1. #2 — adopción del kit Factory v1.
2. #3 — aprobaciones con un clic.
3. #4 — centro de decisiones.
4. Dashboard básico siguiendo la dirección visual de #18.
5. Después, Issues restantes por prioridad y dependencias.

<!-- factory-principios-sync:start -->
## Principios de construcción de la fábrica

> Guía declarativa derivada de Factory #1082. Prevalecen el núcleo v1, `PLAN-AGENTES.md`, las reglas locales más estrictas y las puertas de autoridad vigentes. Esta plantilla no otorga permisos de ejecución ni certifica su propagación a consumidores.

### Regla 0 — paralelismo seguro y demostrable

Maximizar paralelismo seguro: descomponer en hojas con dependencias reales y claims de archivos concretos. La Coordinación debe comprobar reservas V3, rutas disjuntas, dependencias y SHA; una lease ajena mantiene exclusividad. Un diff momentáneo, una promesa de editar otro hunk o un snapshot incompleto no autorizan claims solapados.

### Principio 1 — cola saludable sin fabricar trabajo

Si la cola de los siete repositorios no tiene hojas `estado: disponible`, inventariar bloqueos y aplicar la escalera de despacho: nunca crear readiness ficticio, reservas ficticias ni `NO_WORK` sin evidencia global. Mantener distintos `disponible`, `reservado`, `bloqueado`, `planificado`, `en revisión` y `requiere recuperación`, y conservar causas y condiciones de salida verificables.

### Principio 2 — hojas pequeñas, acotadas y reversibles

Dividir los épicos en hojas por archivo con AC ejecutables, bajo riesgo y reversión explícita. Preparar módulos puros build-ahead y fakes deterministas cuando un gate real impida avanzar; un fake no demuestra producción, accesos, cifrado real ni operación de un proveedor.

### Principio 3 — arbitraje por archivo y colisiones verdaderas

Declarar claims exactos por archivo, nunca dar por libre un directorio o un archivo por observar solo parte del diff. `README.md`, `config/version.php`, `package.json`, `package-lock.json` y demás lockfiles son colisiones reales hasta demostrar una integración serializada con autorización. Ante diff incompleto, SHA cambiado, leases desconocidas o conflicto: UNKNOWN y fallar cerrado; ni los hunks disjuntos habilitan escrituras paralelas en un mismo archivo.

### Principio 4 — estados, gates y evidencia terminal

`planificado` no equivale a `bloqueado`, una puerta humana no es un bloqueo técnico y `available` no equivale automáticamente a ready. `UNKNOWN` nunca es `GREEN`; un PR abierto o un workflow `success` no demuestran agentes activos ni disponibilidad de producción. Verificar CI exact-HEAD y la evidencia terminal de gates operativos, incluida `VALIDATED_IN_PRODUCTION` cuando el protocolo D-043 la exige.

### Principio 5 — autonomía de construcción, no autoridad de producción

En fase `construccion`, el agente titular implementa y **fusiona por squash su propio PR** cuando esté listo, sin aprobación independiente ni segunda cuenta, solo si el PR no es `DRAFT`, conserva la reserva V3 y claims legítimos, el `HEAD exacto` y `main` están reconciliados, todos los checks obligatorios están terminales verdes y no existen `CHANGES_REQUESTED` ni hilos bloqueantes. La puerta `freeze` de Factory#921, los gates operativos Factory#912/D-043/D-059, las protecciones de rama y cualquier estado `UNKNOWN` prevalecen sobre el verde parcial; un bloqueo exige motivo concreto y no una prohibición genérica de merge. En fase `live` no se fusiona automáticamente. La preparación por sí sola no autoriza merges, activación, go-live ni publicación automática; el squash solo se ejecuta tras verificar todos los requisitos de D-069. Esta regla también aplica a PRs de código de release/seguridad/política en construcción, pero no abre la puerta de publicación ni mueve `Factory@v1`.

Las puertas humanas para gasto/dinero, nuevas credenciales o secretos, datos reales de clientes, proveedores/condiciones legales, privacidad vigente, borrados irreversibles, publicación de releases y salida a live permanecen vigentes. No usar `--admin`, saltar tests ni deducir producción verde de un merge.

### Principio 6 — contrato canónico antes de reservar

Antes de `/tomar`, definir `### Contexto`, `### Alcance`, `### Fuera de alcance`, `### Criterios de aceptación` y `### Contrato ejecutable`, con `[AC-NN]`, pruebas o checks ejecutables y marcador `factory-acceptance` coherente. Un `factory-plan-task` declara owner, roles, paths exactos y `depends_on`; no se escribe código antes de recibir UUID V3 y rama canónica de Coordinación.

### Principio 7 — presupuesto de API compartido

Los agentes comparten presupuesto GitHub y deben usar lecturas acotadas, snapshots frescos y evitar polling de CI. Consultar `rate_limit`: con menos del 20 % disponible, aplazar sondeos prescindibles y no suponer que las 5.000 solicitudes/hora siguen libres. El presupuesto desconocido nunca se interpreta como permiso de gasto o lectura ilimitada.

### Principio 8 — verificar código y evidencia antes de declarar brechas

Antes de reabrir, duplicar, liberar o cerrar trabajo, leer `main` exacto, criterios, paths, PRs integrados y carreras; si el contrato ya está satisfecho, reconciliarlo sin fabricar tareas. No inventar `APPROVED`, HEALTH, porcentajes de utilización, backup restaurado, READY ni go-live: ante prueba ausente o contradictoria, UNKNOWN y fail-closed.

### Límite explícito del template

Este texto no sincroniza ni modifica consumidores, no constituye aprobación humana o revisión independiente y no activa el orquestador. Ningún cambio queda listo para merge sin checks terminales verdes del HEAD exacto, reserva V3, protección de rama y autoridad comprobadas; en `construccion` no se exige revisión independiente ni segunda cuenta según D-069. Release, `Factory@v1`, despliegue y live conservan sus puertas propias. Se prohíben acceso a datos reales, gasto, compra, credenciales, permisos nuevos y borrados irreversibles sin su puerta legítima.
<!-- factory-principios-sync:end -->
