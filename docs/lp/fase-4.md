# Fase 4: el juego sin robot (`game_manager` y juez)

## Qué resuelve

La fase 4 deja el juego completo corriendo sin robot ni nube: la máquina de estados de la sesión, el juez de intentos, las plantillas de planes, el catálogo, la elección de proveedores y los nodos que los conectan con ROS 2. El robot se reemplaza por `fake_renderer` y la visión por un `vision_node` con proveedor mock.

| Requisito | Qué cubre esta fase |
|---|---|
| RF2 | Elección al azar de un objeto visible no usado; reserva si no se ve ninguno |
| RF3 | Plan del coro con sus dos esperas |
| RF4, RF5 | Tres pistas por ronda; en Visión, las pistas 1 y 2 vienen del proveedor y pasan por el filtro |
| RF6 | Hasta tres intentos por pista, con la lista de rotación de puestos |
| RF7 | Juez: comandos, exacto contra todo el catálogo, similitud y LLM |
| RF8 | Revelar por acierto, rendición, 9 fallos o 3,5 minutos |
| RF9 | Orden de condiciones de `session.yaml` y ronda de práctica |
| RF10, RF11 | Lado del gestor de los comandos de la consola (la consola es la fase 6) |
| RF12 | Eventos con los campos comunes en `/veoveo/events` |
| RNF2 | La visión solo se pide en Barrido y Elección |
| RNF3 | `modelos.provider: mock` juega sin red; el juez sigue sin LLM |

Cubre todos los estados de la ronda: Barrido, Elección, Coro, Pista k, Espera intento, Juicio, Revelar y Retiro, más Fin de sesión.

## Decisiones y desviaciones respecto al diseño

Las decisiones que el diseño ya recoge (método `comando` y `timeout`, `/veoveo/mic_event`, comando `retirado`, `rol` en el catálogo y los casos borde) no se repiten aquí. Quedan estas:

| Decisión | Por qué |
|---|---|
| La FSM es Python puro que recibe entradas y devuelve efectos (`Plan`, `Barrer`, `PedirPistas`, `AbrirTurno`, `CerrarTurno`, `Evento`, `Alerta`) | Se prueba completa sin ROS y con reloj falso. El nodo solo traduce |
| Los relojes de la ronda se miden en tiempo activo (reloj menos pausas) | La pausa detiene los 3,5 min y los 30 s sin tener que reprogramar temporizadores |
| En pausa la FSM retiene los efectos (menos eventos y alertas) y los suelta al reanudar | Si un plan termina en pausa, el siguiente no sale hasta reanudar |
| Los 30 s sin unmute cuentan desde que se abre el turno, es decir, después de anunciar el puesto | El anuncio no le resta tiempo al estudiante |
| Solo avanza el `plan_done` del plan esperado; las repeticiones y correcciones no avanzan | Un `plan_done` viejo (por ejemplo, tras corregir un veredicto) no mueve la ronda |
| El barrido lo orquesta el nodo (un plan `look_at` por zona y luego `Detect`), no la FSM | Mezcla planes y servicios; la FSM recibe el resultado unido con `barrido_listo` |
| Saltar ronda emite el evento `ronda_saltada` (objeto, intentos, pistas, ms) | El diseño dice "registra la ronda como saltada" pero no nombra el evento. **Falta en la tabla de eventos del diseño** |
| Las alertas se publican como evento `alerta` | Quedan en el registro. **Falta en la tabla de eventos** |
| `CerrarTurno` publica `{turn_id, cerrar: true}` en `/veoveo/turn` | El diseño no define cómo cerrar un turno abierto (timeout, rendición, salto) |
| El catálogo valida al cargar: iniciales únicas, términos únicos, ningún color igual a un nombre y colores únicos entre los de juego | Errores del catálogo que confundirían al juez o a las pistas se detectan antes de la sesión |
| Artículo el/la deducido del nombre, con `articulo` opcional en el catálogo | Las frases de Revelar suenan naturales sin pedir un campo más en cada objeto |
| `say` siempre con `async: false` | `plan_done` debe llegar cuando el robot terminó de hablar |
| `vision_node` mínimo (solo mock, sin cámara), adelantado de la fase 2 | Mantiene la arquitectura real (servicio `Detect`) en la prueba de cierre |
| `modelos.provider: genai` falla de forma explícita hasta la fase 2 | Una sesión nunca debe usar el mock sin darse cuenta |
| La sesión arranca sola (`autostart`, con `autostart_delay_s`) | El diseño no tiene un comando de inicio. **Pendiente para la consola (fase 6)** |

## Recorrido por el código

Conviene leerlo de adentro hacia afuera: primero el juez, que es una función pura; luego la FSM, que lo usa; después los planes y los proveedores, y al final el nodo que lo conecta todo.

### El juez

Antes de comparar, el intento y los términos del catálogo pasan por la misma normalización. Las muletillas se quitan como secuencias de palabras, no como subcadenas, para no romper palabras como "elefante":

<<<veoveo/veoveo/core/text.py#normalize>>>

El veredicto lleva lo que necesita el evento `veredicto` y la corrección posterior:

<<<veoveo/veoveo/core/judge.py#verdict>>>

Primero se buscan los comandos de rendición. Si aparecen, no se llama a nada más:

<<<veoveo/veoveo/core/judge.py#comandos>>>

La coincidencia exacta se busca contra **todo** el catálogo, como secuencia de palabras. Si se nombran varios objetos, gana el que termina más tarde en la frase:

<<<veoveo/veoveo/core/judge.py#exacto>>>

La similitud compara ventanas del intento del mismo largo que cada término, para que "es la tasa grande" encuentre "taza" sin que las demás palabras bajen el puntaje:

<<<veoveo/veoveo/core/text.py#levenshtein>>>

<<<veoveo/veoveo/core/judge.py#similitud>>>

El LLM es el último recurso. Cualquier error suyo cuenta como fallo, y el juego sigue:

<<<veoveo/veoveo/core/judge.py#llm>>>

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

La ronda avanza con los `plan_done`. Solo cuenta el plan que la FSM está esperando:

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

Cada `Plan` de la FSM se convierte en el JSON de Peña. Revelar es la plantilla más completa: frase según el motivo, mirar el objeto, señalarlo y LEDs verdes si acertaron:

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

`make test` corre 121 tests de `pytest` en el host, sin ROS. `make ros-test` los corre también con colcon en el contenedor aislado.

| Archivo | Tests | Qué cubre |
|---|---|---|
| `test_judge.py` | 39 | Normalización, comandos, exacto contra otro objeto, último mencionado, similitud y umbral, LLM (null, acierto, id inválido, excepción) y casos con el catálogo real |
| `test_fsm.py` | 37 | Todos los estados, 3 × 3 y 9 fallos, rotación de puestos, 30 s sin unmute, 3,5 min (con intento en curso, durante un plan, desde la Pista 1), pausa, rendición, correcciones, elección, reserva, práctica, Visión, veto, sin registro, repetir, saltar y terminar |
| `test_plans.py` | 18 | Cada plantilla, brazo según `y`, objeto sin calibrar, artículos y una sesión completa FSM → planes |
| `test_catalog.py` | 11 | Las cuatro reglas (casos que fallan) y el catálogo real |
| `test_factory.py`, `test_providers.py` | 13 | Fábrica de proveedores y mocks |
| `test_calibration.py` | 3 | Calibración de ejemplo marcada y coherente con `mock_vision.yaml` |

Los tests de la FSM se comprobaron rompiendo el código a propósito (sin pausa, error de uno en los intentos, unmute que no cancela la espera): cada cambio hace fallar al menos un test.

La **prueba de cierre** es `make cierre-fase4`. Lanza el juego en el contenedor con la configuración real (30 s y 3,5 min), juega la práctica y las 8 rondas con este guion, guarda `/veoveo/events` en `logs/cierre-fase4.jsonl` y verifica lo que quedó en el archivo:

<<<scripts/cierre_fase4.py#guion>>>

La verificación revisa los campos comunes y el `ts` de cada evento, la condición de cada ronda, tres `barrido_zona` y una `eleccion` por ronda, el `revelar` esperado de cada ronda (motivo, acierto, pistas e intentos), el `timeout`, la ronda saltada, el veto, la corrección del operador, la pausa, que no se repitan objetos y que los puestos sin registro no guarden texto. Pasa con distintas semillas, y alterar el JSONL (quitar el `timeout`, cambiar un conteo o quitar un campo común) la hace fallar.

**Lo que no cubre:**

- Tiempos reales del robot: `fake_renderer` estima la duración y en la prueba corre en modo inmediato.
- Los 3,5 min de punta a punta: están probados en la FSM con reloj falso, no en la prueba de cierre.
- `repeat`, `fix_transcript`, `no_record` y el vencimiento de `Detect` solo se prueban en la FSM o no se prueban (el vencimiento de `Detect` en el nodo).
- No hay tests unitarios de los nodos; se prueban a través de la prueba de cierre.
- RNF1 (latencia de mute a voz): necesita el micrófono real (fase 5).

## Estado

**Funciona:** el juego completo sin robot, con proveedor mock, de la práctica al fin de sesión, en el entorno aislado (`make cierre-fase4`).

**Falta en otras fases:**

- Fase 2: cámara en `vision_node` y proveedor `genai`.
- Fase 3: `look_at`, `wait` y `plan_done` en el renderer real.
- Fase 5: `mic_client`, que debe publicar `/veoveo/mic_event` y `/veoveo/asr` y respetar el cierre de turno.
- Fase 6: consola, incluido un comando para iniciar la sesión.
- Fase 7a: `event_logger`; mientras tanto, la prueba de cierre escribe su propio JSONL.

**Queda para Orion:**

- Calibrar `calibration.yaml` en el salón (hoy dice `calibrado: false`).
- Correr el bringup de SinfonIA dentro del proyecto `veoveo` (mismo `ROS_DOMAIN_ID=17` y misma red).

**Riesgos abiertos:**

- Si `say` no bloquea, `plan_done` llega antes de tiempo y se pisan las frases (checklist del lab, punto 1).
- La heurística del artículo falla con nombres como "mapa"; el campo `articulo` lo corrige.
- El umbral de similitud (0,8) está sin calibrar.
- El contenedor escribe los `ts` en UTC; el análisis debe tenerlo en cuenta o fijar la zona horaria del contenedor.
