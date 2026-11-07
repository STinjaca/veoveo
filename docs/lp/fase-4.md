# Fase 4: el juego sin robot (`game_manager` y juez)

## Qué resuelve

La fase 4 deja el juego completo corriendo sin robot ni nube: la máquina de estados finitos (FSM, *finite state machine*) de la sesión, el juez de intentos, las plantillas de planes, el catálogo, la elección de proveedores y los nodos que los conectan con ROS 2 (*Robot Operating System 2*). El robot se reemplaza por `fake_renderer` y la visión por un `vision_node` con proveedor mock.

Los requisitos funcionales (RF) y no funcionales (RNF) son los de `docs/diseno.md` § Requisitos.

| Requisito | Qué cubre esta fase |
|---|---|
| RF2 | Elección al azar de un objeto visible no usado; reserva si no se ve ninguno |
| RF3 | Plan del coro con sus dos esperas |
| RF4, RF5 | Tres pistas por ronda; en Visión, las pistas 1 y 2 vienen del proveedor y pasan por el filtro |
| RF6 | Hasta tres intentos por pista, con la lista de rotación de puestos |
| RF7 | Juez: comandos, exacto contra todo el catálogo, similitud y modelo de lenguaje grande (LLM, *large language model*) |
| RF8 | Revelar por acierto, rendición, 9 fallos o 3,5 minutos |
| RF9 | Orden de condiciones de `session.yaml` y ronda de práctica |
| RF10, RF11 | Lado del gestor de los comandos de la consola (la consola es la fase 6) |
| RF12 | Eventos con los campos comunes en `/veoveo/events` |
| RNF2 | La visión solo se pide en Barrido y Elección |
| RNF3 | `modelos.provider: mock` juega sin red; el juez sigue sin LLM |

Cubre todos los estados de la ronda: Barrido, Elección, Coro, Pista k, Espera intento, Juicio, Revelar y Retiro, más Fin de sesión.

## Decisiones de implementación

El comportamiento y los contratos de esta fase están en el diseño; aquí no se repiten:

- Reglas de la ronda y casos borde: `docs/diseno.md` § `game_manager` › Juez de intentos y Casos borde.
- Tiempo activo, pausa, `plan_done` esperado, `say` bloqueante, barrido orquestado por el nodo, arranque con `start` y `genai` sin implementar: § `game_manager` › Tiempos y planes.
- Interfaces (`/veoveo/mic_event`, cierre de turno en `/veoveo/turn`, `retirado` y `start` en `/veoveo/control`): § Interfaces.
- Validación del catálogo, `rol` y artículo: § `catalog.yaml`.
- Eventos y métodos del veredicto: § Registro de datos.

Las decisiones que siguen son solo de implementación:

| Decisión | Por qué |
|---|---|
| La máquina de estados (`SessionFSM`) es Python puro: cada entrada (`start`, `barrido_listo`, `plan_done`, `asr`, `unmute`, `tick`, `control`) devuelve una lista de efectos (`Plan`, `Barrer`, `PedirPistas`, `AbrirTurno`, `CerrarTurno`, `Evento`, `Alerta`) que ejecuta el nodo | Se prueba completa sin ROS; el nodo solo traduce mensajes |
| El reloj se inyecta (`clock`) y el tiempo activo se calcula restando las pausas acumuladas; no hay temporizadores por estado | Con un reloj falso se prueban los 30 s y los 3,5 min sin `sleep`, y la pausa no obliga a reprogramar nada |
| En pausa, `_salida` retiene en un buffer todos los efectos menos eventos y alertas, y `resume` los suelta | Implementa "en pausa no sale ningún plan nuevo" en un solo punto |
| Cada plan lleva un id (`r<ronda>-p<n>`) y la máquina de estados guarda solo el id que espera; los planes de repetir y corregir no lo cambian | Un `plan_done` viejo se descarta comparando ids |
| Antes de aplicar un veredicto se guarda una copia profunda de la ronda y del índice de rotación | Corregir antes de Revelar es restaurar la copia y aplicar el veredicto correcto |
| La similitud compara ventanas del intento del mismo número de palabras que cada término | "es la tasa grande" encuentra "taza" sin que las otras palabras bajen el puntaje |
| El `rng` de la elección se inyecta (`seed` en el nodo) | Elección reproducible en tests y en la prueba de cierre |
| Las alertas de configuración (calibración faltante o no calibrada) se emiten al iniciar la sesión, no al construir el nodo | Al construir el nodo nadie está suscrito a `/veoveo/events` todavía |
| `vision_node` mínimo: solo el servicio `Detect` sobre el proveedor de la fábrica, sin cámara | La prueba de cierre usa la arquitectura real; la cámara y `genai` son la fase 2 |

### Eventos propios de esta fase

Además de los campos comunes (`ts`, `sesion`, `ronda`, `condicion`, `estado`, `tipo`):

| `tipo` | Campos propios |
|---|---|
| `ronda_saltada` | `objeto` (id), `intentos` (intentos juzgados antes de saltar), `pistas` (k de la última pista dicha, 0 si no se dijo ninguna), `ms_desde_pista1` (null si no se llegó a la Pista 1) |
| `alerta` | `mensaje` (texto para el operador). Se emite si el barrido no ve ningún objeto disponible (se usa la reserva) y, al iniciar la sesión, si falta `calibration.yaml` o tiene `calibrado: false` |

## Recorrido por el código

Conviene leerlo de adentro hacia afuera: primero el juez, que es una función pura; luego la máquina de estados, que lo usa; después los planes y los proveedores, y al final el nodo que lo conecta todo.

### El juez

> Desde la fase 4b el juez es LLM-first: el modelo de lenguaje grande decide y el juez determinista de esta sección corre en paralelo, como medida de acuerdo y como respaldo. El código de comandos, coincidencia exacta y similitud se movió a `core/determinista.py`; el capítulo de la fase 4b cuenta el flujo nuevo.

Antes de comparar, el intento y los términos del catálogo pasan por la misma normalización. Las muletillas se quitan como secuencias de palabras, no como subcadenas, para no romper palabras como "elefante":

<<<veoveo/veoveo/core/text.py#normalize>>>

El veredicto lleva lo que necesita el evento `veredicto` y la corrección posterior:

<<<veoveo/veoveo/core/judge.py#verdict>>>

Primero se buscan los comandos de rendición. Si aparecen, no se llama a nada más:

<<<veoveo/veoveo/core/determinista.py#comandos>>>

La coincidencia exacta se busca contra **todo** el catálogo, como secuencia de palabras. Si se nombran varios objetos, gana el que termina más tarde en la frase:

<<<veoveo/veoveo/core/determinista.py#exacto>>>

La similitud compara ventanas del intento del mismo largo que cada término, para que "es la tasa grande" encuentre "taza" sin que las demás palabras bajen el puntaje:

<<<veoveo/veoveo/core/text.py#levenshtein>>>

<<<veoveo/veoveo/core/determinista.py#similitud>>>

En la fase 4, el LLM era el último recurso y cualquier error suyo contaba como fallo. La fase 4b invirtió el orden (ver su capítulo).

### El catálogo

La validación corre al cargar. Si `catalog.yaml` rompe una regla, el nodo no arranca:

<<<veoveo/veoveo/core/catalog.py#validacion>>>

### La máquina de estados

Todo el tiempo de la ronda se mide en tiempo activo:

<<<veoveo/veoveo/core/fsm.py#tiempo-activo>>>

Y la pausa retiene los efectos que no son registro:

<<<veoveo/veoveo/core/fsm.py#pausa-salida>>>

En Elección se une lo visto en las tres zonas, se excluyen los usados y se sortea con el `rng` inyectado. La práctica usa siempre su objeto; si no hay candidatos, se usa la reserva y se alerta:

<<<veoveo/veoveo/core/fsm.py#eleccion>>>

Las pistas de visión que nombran un objeto del catálogo se descartan y se usa la ficha:

<<<veoveo/veoveo/core/fsm.py#filtro-pistas>>>

La ronda avanza con los `plan_done`. Solo cuenta el plan que la máquina de estados está esperando:

<<<veoveo/veoveo/core/fsm.py#plan-done>>>

Cuando llega una transcripción, se registra el intento (sin texto si el puesto es sin registro), se juzga y se guarda una copia de la ronda antes de aplicar el veredicto, para poder corregirlo:

<<<veoveo/veoveo/core/fsm.py#asr>>>

Aplicar un veredicto concentra las reglas de la ronda: acierto y rendición revelan; un fallo suma, y según el tiempo, los 9 fallos y los intentos de la pista decide entre revelar, dar la pista siguiente o pasar al siguiente puesto:

<<<veoveo/veoveo/core/fsm.py#aplicar>>>

Los vencimientos se revisan en `tick`, que el nodo llama a 10 Hz. Si el tiempo se acaba con un intento en curso, se espera su transcripción:

<<<veoveo/veoveo/core/fsm.py#tick>>>

Corregir un veredicto antes de Revelar restaura la copia y aplica el veredicto correcto. Después de Revelar, solo se registra y el robot pide perdón:

<<<veoveo/veoveo/core/fsm.py#corregir>>>

Saltar ronda va a Retiro sin revelar y deja la ronda registrada:

<<<veoveo/veoveo/core/fsm.py#skip>>>

### Los planes

Cada `Plan` de la máquina de estados se convierte en el plan JSON (*JavaScript Object Notation*) de Peña. Revelar es la plantilla más completa: frase según el motivo, mirar el objeto, señalarlo y los LED (diodos de los ojos) en verde si acertaron:

<<<veoveo/veoveo/core/plans.py#plan-revelar>>>

El brazo sale del signo de `y` en el marco del torso:

<<<veoveo/veoveo/core/plans.py#point-at>>>

### Los proveedores

<<<veoveo/veoveo/core/providers.py#make-providers>>>

### El nodo

El `game_manager` ejecuta los efectos y publica el estado después de cada entrada:

<<<veoveo/veoveo/nodes/game_manager.py#gm-run>>>

El barrido avanza con los `plan_done` de sus propios planes `look_at`; la detección de cada zona se lanza apenas termina de mirarla, sin esperar a las demás:

<<<veoveo/veoveo/nodes/game_manager.py#gm-barrido>>>

## Cómo se prueba

`make test` corre 122 tests de `pytest` en el host, sin ROS. `make ros-test` los corre también con colcon en el contenedor aislado.

| Archivo | Tests | Qué cubre |
|---|---|---|
| `test_judge.py` | 39 | Normalización, comandos, exacto contra otro objeto, último mencionado, similitud y umbral, LLM (null, acierto, id inválido, excepción) y casos con el catálogo real |
| `test_fsm.py` | 38 | Todos los estados, 3 × 3 y 9 fallos, rotación de puestos, `start`, 30 s sin unmute, 3,5 min (con intento en curso, durante un plan, desde la Pista 1), pausa, rendición, correcciones, elección, reserva, práctica, Visión, veto, sin registro, repetir, saltar y terminar |
| `test_plans.py` | 18 | Cada plantilla, brazo según `y`, objeto sin calibrar, artículos y una sesión completa de la máquina de estados a planes |
| `test_catalog.py` | 11 | Las cuatro reglas (casos que fallan) y el catálogo real |
| `test_factory.py`, `test_providers.py` | 13 | Fábrica de proveedores y mocks |
| `test_calibration.py` | 3 | Calibración de ejemplo marcada y coherente con `mock_vision.yaml` |

Los tests de la máquina de estados se comprobaron rompiendo el código a propósito (sin pausa, error de uno en los intentos, unmute que no cancela la espera): cada cambio hace fallar al menos un test.

La **prueba de cierre** es `make cierre-fase4`. Lanza el juego en el contenedor con la configuración real (30 s y 3,5 min), juega la práctica y las 8 rondas con este guion, guarda `/veoveo/events` en `logs/cierre-fase4.jsonl` y verifica lo que quedó en el archivo:

<<<scripts/cierre_fase4.py#guion>>>

La verificación revisa los campos comunes y el `ts` de cada evento, la condición de cada ronda, tres `barrido_zona` y una `eleccion` por ronda, el `revelar` esperado de cada ronda (motivo, acierto, pistas e intentos), el `timeout`, la ronda saltada, el veto, la corrección del operador, la pausa, que no se repitan objetos ni se use la reserva, la alerta de calibración al iniciar, el offset `-05:00` de los `ts` y que los puestos sin registro no guarden texto. Pasa con distintas semillas, y alterar el archivo JSONL (*JSON Lines*, un evento por línea), por ejemplo quitando el `timeout`, cambiar un conteo o quitar un campo común) la hace fallar.

**Lo que no cubre:**

- Tiempos reales del robot: `fake_renderer` estima la duración y en la prueba corre en modo inmediato.
- Los 3,5 min de punta a punta: están probados en la máquina de estados con reloj falso, no en la prueba de cierre.
- `repeat` y `no_record` solo se prueban en la máquina de estados; el vencimiento de `Detect` en el nodo no se prueba. (`fix_transcript` entró a la prueba de cierre en la fase 7a.)
- No hay tests unitarios de los nodos; se prueban a través de la prueba de cierre.
- RNF1 (latencia de mute a voz): necesita el micrófono real (fase 5).

## Estado

**Funciona:** el juego completo sin robot, con proveedor mock, de la práctica al fin de sesión, en el entorno aislado (`make cierre-fase4`).

**Falta en otras fases:**

- Fase 2: cámara en `vision_node` y proveedor `genai`.
- Fase 3: `look_at`, `wait` y `plan_done` en el renderer real.
- Fase 5: `mic_client`. Requisitos que deja esta fase:
  - Publicar `{turn_id, evento: "unmute"}` en `/veoveo/mic_event` al empezar a grabar; sin eso, cada turno vence a los 30 s.
  - Publicar `/veoveo/asr` con el mismo `turn_id` del turno abierto; otro `turn_id` se ignora.
  - Al recibir `{turn_id, cerrar: true}` en `/veoveo/turn`, descartar lo que esté grabando de ese turno y no publicar su `asr`.
- Fase 6: consola, que inicia la sesión con `{cmd: start}`.
- Fase 7a: `event_logger`; mientras tanto, la prueba de cierre escribe su propio JSONL.

**Queda para Orion:**

- Calibrar `calibration.yaml` en el salón (hoy dice `calibrado: false`).
- Correr el bringup de SinfonIA dentro del proyecto `veoveo` (mismo `ROS_DOMAIN_ID=17` y misma red).

**Riesgos abiertos:**

- Si `say` no bloquea, `plan_done` llega antes de tiempo y se pisan las frases (checklist del lab, punto 1).
- La heurística del artículo falla con nombres como "mapa"; el campo `articulo` lo corrige.
- El umbral de similitud (0,8) está sin calibrar.
