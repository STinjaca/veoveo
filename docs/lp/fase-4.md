# Fase 4: el juego sin robot (`game_manager`)

## Qué resuelve

La fase 4 cubre el juego completo sin robot ni nube: la máquina de estados finitos (FSM, *finite state machine*) de la sesión, las plantillas de planes, el catálogo, la elección de proveedores y los nodos que los conectan con ROS 2 (*Robot Operating System 2*). El robot se reemplaza por `fake_renderer` y la visión por un `vision_node` con proveedor mock. El juez de intentos, la resiliencia ante fallas de red y la expresividad del robot están en el capítulo de la fase 4b.

Los requisitos funcionales (RF) y no funcionales (RNF) son los de `docs/diseno.md` § Requisitos.

| Requisito | Qué cubre esta fase |
|---|---|
| RF2 | Elección al azar de un objeto visible no usado; reserva si no se ve ninguno |
| RF3 | Plan del coro con sus dos esperas |
| RF4 | Tres pistas por ronda, dichas mirando a la clase (de dónde sale cada pista: capítulo de la fase 4c) |
| RF6 | Hasta tres intentos por pista, con la lista de rotación de puestos |
| RF7 | Juicio de cada intento dentro de la ronda (el juez, en el capítulo de la fase 4b) |
| RF8 | Revelar por acierto, rendición, 9 fallos o 3,5 minutos |
| RF9 | Ronda de práctica y 8 rondas de la sesión (el modo: capítulo de la fase 4c) |
| RF10, RF11 | Lado del gestor de los comandos de la consola (la consola es la fase 6) |
| RF12 | Eventos con los campos comunes en `/veoveo/events` |
| RNF2 | La visión solo se pide en Barrido y Elección |
| RNF3 | `modelos.provider: mock` juega sin red ni credenciales |

Cubre todos los estados de la ronda: Barrido, Elección, Coro, Pista k, Espera intento, Juicio, Revelar y Retiro, más Fin de sesión.

## Decisiones de implementación

El comportamiento y los contratos de esta fase están en el diseño; aquí no se repiten:

- Reglas de la ronda y casos borde: `docs/diseno.md` § Flujo de una ronda y § `game_manager` › Casos borde.
- Tiempo activo, pausa, `plan_done` esperado, `say` bloqueante, barrido orquestado por el nodo y arranque con `start`: § `game_manager` › Tiempos y planes.
- Interfaces (`/veoveo/mic_event`, cierre de turno en `/veoveo/turn`, `retirado` y `start` en `/veoveo/control`): § Interfaces.
- Validación del catálogo, `rol` y artículo: § `catalog.yaml`.
- Eventos y métodos del veredicto: § Registro de datos.

Las decisiones que siguen son solo de implementación:

| Decisión | Por qué |
|---|---|
| La máquina de estados (`SessionFSM`) es Python puro: cada entrada (`start`, `barrido_listo`, `pistas_listas`, `plan_done`, `unmute`, `mute`, `asr_recibida`, `juicio_listo`, `pista2_lista`, `tick`, `control`) devuelve una lista de efectos (`Plan`, `Barrer`, `PedirPistas`, `GenerarPista2`, `Juzgar`, `AbrirTurno`, `CerrarTurno`, `Evento`, `Alerta`) que ejecuta el nodo | Se prueba completa sin ROS; el nodo solo traduce mensajes |
| El reloj se inyecta (`clock`) y el tiempo activo se calcula restando las pausas acumuladas; no hay temporizadores por estado | Con un reloj falso se prueban los 30 s y los 3,5 min sin `sleep`, y la pausa no obliga a reprogramar nada |
| En pausa, `_salida` retiene en un buffer todos los efectos menos eventos y alertas, y `resume` los suelta | Implementa "en pausa no sale ningún plan nuevo" en un solo punto |
| Cada plan lleva un id (`r<ronda>-p<n>`) y la máquina de estados guarda solo el id que espera; los planes de repetir y corregir no lo cambian | Un `plan_done` viejo se descarta comparando ids |
| Antes de aplicar un veredicto se guarda una copia profunda de la ronda y del índice de rotación | Corregir antes de Revelar es restaurar la copia y aplicar el veredicto correcto |
| El `rng` de la elección se inyecta (`seed` en el nodo) | Elección reproducible en tests y en la prueba de cierre |
| Las alertas de configuración (calibración faltante, no calibrada, incompleta o con valores fuera de rango) se emiten al iniciar la sesión, no al construir el nodo | Al construir el nodo nadie está suscrito a `/veoveo/events` |
| Los turnos por nombre viven en un módulo aparte (`core/participantes.py`) que la máquina de estados consulta en dos puntos: quién sigue (`_siguiente_seat`) y si es sin registro (`_es_sin_registro`) | El resto de la ronda no cambia: `seat` sigue siendo un número (el id del participante), así que juez, eventos y consola funcionan igual en los dos modos |
| El nombre no lo pone la máquina de estados sino `plans.py`, al armar el plan JSON: la frase elegida conserva el marcador `{nombre}` y el plan solo trae `participante` (el id) | Ni el LLM ni los eventos ven nunca un nombre; la frase registrada es la misma plantilla para todos |
| El orden del modo nombres usa su propio generador (`rng_participantes`, derivado de `seed`) | Agregar el modo no cambia la elección de objetos de una semilla dada, y el orden de los turnos es reproducible |
| La elección pide `Detect` al `vision_node` real, con el proveedor de la fábrica | La prueba de cierre usa la arquitectura real; con `provider: mock` el nodo ignora la cámara (la cámara y `genai` están en `docs/lp/fase-2.md`) |

### Eventos propios de esta fase

Además de los campos comunes (`ts`, `sesion`, `curso`, `ronda`, `modo`, `estado`, `tipo`):

| `tipo` | Campos propios |
|---|---|
| `ronda_saltada` | `objeto` (id), `intentos` (intentos juzgados antes de saltar), `pistas` (k de la última pista dicha, 0 si no se dijo ninguna), `ms_desde_pista1` (null si no se llegó a la Pista 1) |
| `participantes` | Modo nombres. `accion` (`inicio`, `agregar`, `editar` o `quitar`) e `id`; en `inicio`, `turnos`, `ids` y `sin_registro` (ids); en `editar`, `campos` (qué cambió, sin los valores de texto), `sin_registro` y `ausente`. Nunca lleva nombres ni pronunciaciones |
| `turno` | Además de `seat`, `turn_id` y `sin_registro`: `turnos` (`puestos` o `nombres`) y, en modo nombres, `vuelta`. En modo nombres `seat` es el id del participante |
| `alerta` | `mensaje` (texto para el operador). Se emite si el barrido no ve ningún objeto disponible (se usa la reserva) y, al iniciar la sesión, si falta `calibration.yaml`, tiene `calibrado: false`, dice `calibrado: true` pero está incompleto o tiene valores inválidos |

## Recorrido por el código

Conviene leerlo de adentro hacia afuera: primero el catálogo y la máquina de estados, que son Python puro; después los planes y los proveedores, y al final el nodo que lo conecta todo.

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

Solo cuentan los objetos que hay hoy en el salón (`objetos` de `session.yaml`; vacío = todo el catálogo). Lo que la visión vea de otros no se elige, el respaldo por calibración y la reserva solo valen si están hoy, y sin la reserva se elige uno de los de hoy sin verlo, con alerta. Si el objeto de práctica no está, la sesión empieza sin ronda de práctica:

<<<veoveo/veoveo/core/fsm.py#objetos-hoy-eleccion>>>

Las pistas dependen del modo de la sesión y de las fallas; se describen en el capítulo de la fase 4c.

La ronda avanza con los `plan_done`. Solo cuenta el plan que la máquina de estados está esperando:

<<<veoveo/veoveo/core/fsm.py#plan-done>>>

Cuando llega una transcripción, se registra el intento (sin texto si el puesto es sin registro) y se pide el juicio, que corre fuera de la máquina de estados (capítulo de la fase 4c). Cuando llega el veredicto, se guarda una copia de la ronda antes de aplicarlo, para poder corregirlo.

Aplicar un veredicto concentra las reglas de la ronda: acierto y rendición revelan; un fallo suma, y según el tiempo, los 9 fallos y los intentos de la pista decide entre revelar, dar la pista siguiente o pasar al siguiente puesto:

<<<veoveo/veoveo/core/fsm.py#aplicar>>>

Los vencimientos se revisan en `tick`, que el nodo llama a 10 Hz. Si el tiempo se acaba con un intento en curso, se espera su transcripción:

<<<veoveo/veoveo/core/fsm.py#tick>>>

Corregir un veredicto antes de Revelar restaura la copia y aplica el veredicto correcto. Después de Revelar, solo se registra y el robot pide perdón:

<<<veoveo/veoveo/core/fsm.py#corregir>>>

Saltar ronda va a Retiro sin revelar y deja la ronda registrada:

<<<veoveo/veoveo/core/fsm.py#skip>>>

### Otra sesión sin reiniciar el game_manager

Fin de sesión no tiene salida por `start`: un `start` en ese estado no hace nada y le dice al operador que use Nueva sesión. El comando `nueva_sesion`, que solo se acepta en Fin de sesión, vuelve a Inicio. El id de la sesión pasa a `<sesion>-2`, `<sesion>-3`, y así sucesivamente, y como el `event_logger` escribe un archivo por id, cada sesión queda en su propio JSONL. El evento `control` del comando queda en la sesión que termina. El robot sigue sentado hasta el próximo `start`, que lo pone de pie y, en el nodo, hace otra vez el preflight:

<<<veoveo/veoveo/core/fsm.py#nueva-sesion>>>

Todo lo que vive una sesión se inicializa en un solo método, que usan el constructor y `nueva_sesion`. Lo que no está ahí se conserva: el catálogo, el juez, las reacciones y los generadores al azar, y también los contadores de planes, turnos y pistas 2. Que estos sigan creciendo garantiza que un `plan_done`, un `asr` o una pista 2 de la sesión anterior que llegue tarde no coincida con nada de la nueva:

<<<veoveo/veoveo/core/fsm.py#reiniciar-sesion>>>

El nodo pone en cero lo suyo: la latencia pendiente y el barrido. También vuelve a emitir las alertas de configuración en el primer `start` y repone la precarga de participantes, que el `start` en modo nombres consume:

<<<veoveo/veoveo/nodes/game_manager.py#gm-nueva-sesion>>>

### Turnos por puesto o por nombre

El operador elige el modo en `start`. Por puestos (el de siempre, y el que se usa si `start` no trae `args`), el robot llama "Puesto 3" y la rotación recorre 1..`n_puestos` sin cortar entre rondas. Por nombres, `start` trae la lista; la máquina de estados la valida completa antes de cambiar nada, y si no sirve no inicia y alerta con el motivo (posiciones e ids, nunca nombres):

<<<veoveo/veoveo/core/fsm.py#start-turnos>>>

La lista y su rotación están en `core/participantes.py`. Cada participante recibe un id que no se reutiliza, aunque se quite a alguien o dos personas se llamen igual. En cada vuelta pasa cada presente una vez, en orden al azar; la vuelta cruza las rondas, la de práctica incluida, así que nadie repite antes de que todos hayan pasado, y quien cerró una vuelta no abre la siguiente. Un intento ambiguo repite a la misma persona sin gastar su vuelta, y corregir un veredicto restaura la rotación junto con la ronda (`rotacion` y `restaurar`):

<<<veoveo/veoveo/core/participantes.py#participantes>>>

La máquina de estados solo pregunta quién sigue y si es sin registro. La semántica de sin registro es la misma en los dos modos: el intento nunca va al LLM (`Juzgar.solo_local`) y su texto no se guarda:

<<<veoveo/veoveo/core/fsm.py#turnos-nombres>>>

La lista se edita durante la sesión con el comando `participantes`. Un cambio vale desde el próximo turno: quien tiene el turno lo conserva aunque lo marquen ausente o lo quiten. La edición no deja la sesión sin nadie presente:

<<<veoveo/veoveo/core/fsm.py#cmd-participantes>>>

El nombre se pone en la frase en `plans.py`, después de los filtros de pistas y reacciones. El `game_manager` le pasa al `PlanBuilder` una función que busca la pronunciación (o, si no hay, el nombre) en la lista en memoria de la máquina de estados:

<<<veoveo/veoveo/core/plans.py#anuncio-nombre>>>

Al acertar, el robot felicita por el nombre ("¡Muy bien, Ana!"): el nombre va antes de la puntuación final de la reacción:

<<<veoveo/veoveo/core/plans.py#nombre-en-frase>>>

Los nombres solo viajan en memoria: en `start` y `participantes` (`/veoveo/control`), en `/veoveo/state` (la lista, quién tiene el turno y quién ya participó) y en `/veoveo/turn` (para el celular). El `event_logger` solo se suscribe a `/veoveo/events`. Ni el log de ROS del `game_manager` (un JSON inválido en `/veoveo/control` no se copia) ni el del renderer (una acción que falla se registra sin su `text`) los escriben. La precarga opcional es un archivo local, `config/participantes.local.yaml`, ignorado por git (formato en `participantes.example.yaml`); viaja en `/veoveo/state` solo mientras la sesión no inicia:

<<<veoveo/veoveo/core/fsm.py#snapshot-participantes>>>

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

La calibración del salón no va al repo, que es público: `make calibrar` la escribe en `calibration.local.yaml`, ignorado por git, y el `calibration.yaml` del repo queda como ejemplo. El `game_manager` elige el archivo así, y avisa al operador si cae al ejemplo:

<<<veoveo/veoveo/core/calibracion.py#resolver-calibracion>>>

La calibración se carga con la misma función que usa el script `calibrar` para validar lo que escribe en el laboratorio. Nunca detiene el juego: lo que falte deja los planes sin `look_at` ni `point_at` (RNF3), y los problemas salen como alertas. Está completa con las tres zonas de `fsm.ZONAS`, la pose de la clase y, para cada objeto de hoy (`objetos` de `session.yaml`; vacío = todo el catálogo), su zona, su pose y su punto; los ángulos se revisan contra los límites articulares de la cabeza del NAO V6:

<<<veoveo/veoveo/core/calibracion.py#cargar-calibracion>>>

## Cómo se prueba

`make test` corre los tests de `pytest` en el host, sin ROS; `make ros-test` los corre con colcon en el contenedor aislado. Los que cubren esta fase:

| Archivo | Qué cubre |
|---|---|
| `test_fsm.py` | Todos los estados, 3 × 3 y 9 fallos, rotación de puestos, `start`, 30 s sin unmute, 3,5 min (con intento en curso, durante un plan, desde la Pista 1), pausa, rendición, correcciones, elección, reserva, práctica, veto, sin registro, repetir, saltar y terminar |
| `test_participantes.py` | La lista: ids estables y no reutilizados, edición y sus rechazos sin nombres, ausentes, vueltas al azar reproducibles, restaurar la rotación y la precarga |
| `test_participantes_fsm.py` | El modo nombres en la máquina de estados: `start` con y sin lista, vueltas que cruzan la práctica, ambiguo, sin registro, felicitación y corrección, edición en caliente y, sobre todo, una sesión completa en la que ningún evento ni alerta contiene un nombre o una pronunciación (y los planes sí) |
| `test_plans.py` | Cada plantilla, brazo según `y`, objeto sin calibrar, artículos y una sesión completa de la máquina de estados a planes |
| `test_catalog.py` | Las cuatro reglas (casos que fallan), la comparación de colores sin género y el catálogo real |
| `test_factory.py`, `test_providers.py` | Fábrica de proveedores y mocks |
| `test_calibration.py` | Calibración de ejemplo marcada y coherente con `mock_vision.yaml` |
| `test_calibracion.py` | El cargador (completa, incompleta, valores fuera de rango) y la sesión de `calibrar` con un operador y una cabeza falsos: empujones con límites, salir a mitad, omitir, `--continuar` y `--solo` |

Los tests de la máquina de estados se comprobaron rompiendo el código a propósito (sin pausa, error de uno en los intentos, unmute que no cancela la espera): cada cambio hace fallar al menos un test.

La **prueba de cierre** es `make cierre-fase4`. Lanza el juego en el contenedor con la configuración real (30 s y 3,5 min) y juega dos sesiones completas, una en modo llm y otra en modo guion, cada una con la práctica y las 8 rondas. Inicia cada sesión con `{cmd: start}`, como el operador, cuando el `game_manager` y el `event_logger` ya están conectados. Guarda `/veoveo/events` en `logs/cierre-fase4-llm.jsonl` y `logs/cierre-fase4-guion.jsonl` y verifica lo que quedó en cada archivo. Este es el guion de las dos sesiones:

<<<scripts/cierre_fase4.py#guion>>>

La verificación revisa los campos comunes y el `ts` de cada evento, el modo y el curso de la sesión, tres `barrido_zona` y una `eleccion` por ronda, el `revelar` esperado de cada ronda (motivo, acierto, pistas e intentos), el `timeout`, la ronda saltada, el veto, la corrección del operador, la pausa, que no se repitan objetos ni se use la reserva, la alerta de calibración al iniciar, el offset `-05:00` de los `ts` y que los puestos sin registro no guarden texto. Las verificaciones de ambigüedad y de rondas degradadas se describen en el capítulo de la fase 4b, y las de cada modo en el de la fase 4c. La prueba pasa con distintas semillas, y falla si se altera el archivo JSONL (*JSON Lines*, un evento por línea): por ejemplo, si se quita el `timeout`, se cambia un conteo o se quita un campo común.

**Lo que no cubre:**

- Tiempos reales del robot: `fake_renderer` estima la duración y en la prueba corre en modo inmediato.
- Los 3,5 min de punta a punta: están probados en la máquina de estados con reloj falso, no en la prueba de cierre.
- El modo nombres no está en la prueba de cierre: se prueba en la máquina de estados, en los planes y en la consola con un estado simulado.
- `repeat` y `no_record` solo se prueban en la máquina de estados; el vencimiento de `Detect` en el nodo no se prueba.
- No hay tests unitarios de los nodos; se prueban a través de la prueba de cierre.
- RNF1 (latencia de mute a voz): necesita el micrófono real (fase 5).

## Estado

**Funciona:** el juego completo sin robot, con proveedor mock, de la práctica al fin de sesión, en el entorno aislado (`make cierre-fase4`).

**Falta en otras fases:**

- Fase 5: `mic_client`, con los requisitos de `docs/lp/fase-4b.md` § Requisitos para el `mic_client`.
- Fase 6: consola, que inicia la sesión con `{cmd: start}`.

**Queda para Orion:**

- Calibrar el salón con `make calibrar`, que escribe `calibration.local.yaml` (ignorado por git); la prueba sin robot es `make cierre-calibracion`.
- Probar contra Orion el bringup de SinfonIA dentro del proyecto `veoveo` (`make bringup`, `make bringup-check`; guía en `docs/bringup.md`).

**Riesgos abiertos:**

- Si `say` no bloquea, `plan_done` llega antes de tiempo y se pisan las frases (checklist del lab, punto 1).
- La heurística del artículo falla con nombres como "mapa"; el campo `articulo` lo corrige.
- Modo nombres: falta oír en Orion cómo pronuncia el TTS los nombres (para eso está `pronunciacion`) y cómo suena el vocativo con las reacciones del LLM.
