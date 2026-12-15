# Fase 4b: juez con LLM, resiliencia y expresividad

## Qué resuelve

La fase 4b cubre tres piezas del juego:

- **El juez de intentos:** una comparación local (comandos, coincidencia exacta y similitud) y un LLM, que entiende descripciones y dudas. La comparación local decide cuando encuentra un solo candidato y el intento no tiene negaciones; si no, decide el LLM y la comparación local queda como su respaldo. La regla de cuándo decide cada uno está en `docs/lp/fase-4e.md`; este capítulo cubre las piezas.
- **La resiliencia:** el sistema depende de internet, pero una falla de red nunca detiene la ronda.
- **La expresividad:** gestos, ojos, respiración y reacciones habladas, sin contaminar el estudio.

Los requisitos funcionales (RF) y no funcionales (RNF) son los de `docs/diseno.md` § Requisitos.

| Requisito | Qué cubre esta fase |
|---|---|
| RF7 | Juicio de cada intento: comandos deterministas, comparación local y LLM, con la comparación local como respaldo |
| RNF1 | La reacción sale en la misma llamada del juez; el robot "piensa" mientras tanto |
| RNF3 | LLM caído: decide el determinista y, en modo llm, la reacción sale del banco. Visión caída: elección por calibración y pista 1 de la ficha. Todo queda degradado, marcado y alertado |

El contrato está en el diseño; aquí no se repite:

- Flujo del juez, `juez.llm_timeout_s` y casos borde (ambiguo): `docs/diseno.md` § `game_manager` › Juez de intentos y Casos borde.
- Expresividad, filtro de reacciones y banco de frases: § `game_manager` › Expresividad del robot.
- Prompt del juez: § Prompts › Juez. Eventos `juez_llm`, `reaccion` y `latencia`: § Registro de datos.
- `/veoveo/mic_event` con `unmute` y `mute`: § Interfaces.

## Decisiones de implementación

| Decisión | Por qué |
|---|---|
| El juez determinista (comandos, exacto y similitud) vive en `core/determinista.py`, aparte del juez | Lo usan el juez (comparación local y respaldo) y el mock del LLM, que lo simula |
| El intento y los términos del catálogo pasan por la misma normalización; las muletillas se quitan como secuencias de palabras, no como subcadenas | Las dos partes se comparan igual, y palabras como "elefante" no se rompen al quitar "el" |
| La similitud compara ventanas del intento del mismo número de palabras que cada término | "es la tasa grande" encuentra "taza" sin que las otras palabras bajen el puntaje |
| Si el determinista encuentra varios objetos exactos, gana el que termina más tarde en la frase, y la lista queda en `mencionados` | Como respaldo, "la taza, no, la pelota" es pelota; el mock usa la lista para simular un ambiguo |
| El LLM corre en un hilo (`ThreadPoolExecutor`) y se espera `juez.llm_timeout_s` | El plazo se cumple aunque la llamada se cuelgue. Una llamada vencida sigue en su hilo hasta terminar y se descarta |
| El juez se llama fuera de la máquina de estados: `asr_recibida` emite `Juzgar` y el nodo devuelve el resultado con `juicio_listo` (capítulo de la fase 4c) | El juicio no bloquea el nodo, y la máquina de estados sigue pura |
| Una respuesta del LLM con un id fuera del catálogo o sin la forma JSON pedida cuenta como falla del LLM | El respaldo es el mismo para la red caída y para una respuesta inservible |
| Sin coincidencia exacta ni por similitud, el respaldo da `fallo` con método `determinista` | En el registro se distingue un fallo sin ninguna coincidencia de uno por coincidencia exacta o por similitud |
| `MockJudgeLLM` decide con el determinista, marca `ambiguo` si se nombra exactamente más de un objeto y reacciona con el banco; inyecta fallas `error` y `lento` | Tests y cierres funcionan sin red y ejercitan el respaldo |
| Las fallas del mock se cambian en caliente con parámetros: `mock_llm_falla` (`game_manager`) y `mock_falla` (`vision_node`) | La prueba de cierre degrada rondas concretas sin reiniciar nada. Solo aplican con `provider: mock` |
| Si la visión falla en una zona, se suman como candidatos los objetos que la calibración ubica en esa zona | Elección por calibración aunque falle solo parte del barrido; `eleccion.metodo` lo registra |
| Una alerta por tipo de degradación (`llm`, `vision`) y por ronda | El operador se entera sin que lo inunden |
| Corregir un veredicto no borra la marca de ronda degradada | La copia de la ronda es anterior al juicio degradado |
| El filtro de reacciones incluye género y número de colores, nombres y formas, y letras en "la letra T", "con la T" o una mayúscula suelta (menos Y, O, A y E) | El LLM no repite el catálogo literal; "o" y "e" son conjunciones en español |
| El banco tiene su propia semilla (`semilla_frases`), registrada en `preflight` y en cada `reaccion` del banco; el mock del LLM usa otra | Sesión reproducible sin que el mock altere la secuencia de frases del juego |
| `config/frases.yaml` tiene una sección `guion` (una frase fija por momento) y una `banco` (varias); cómo arma sus frases cada modo se describe en el capítulo de la fase 4c | Las frases del respaldo y del modo guion viven en un solo archivo y pasan por el mismo filtro |
| Cada frase del robot es un evento `reaccion` con `momento`, también el coro, el anuncio y la espera | El registro permite reconstruir todo lo que dijo el robot |
| Acciones nuevas y abstractas en los planes: `breathing`, `eyes_spin` y gestos con `play_animation` por nombre lógico (`coro`, `anuncio`, `acierto`) | `plans.py` no depende de SinfonIA; el `behavior_renderer` las traduce (capítulo de la fase 3) |
| La vida autónoma se implementa como respiración (`breathing`), no con `set_autonomous_state` | En SinfonIA, apagar la vida autónoma tarda más de 2 s y vuelve a Stand, y encenderla activa el modo `interactive`, que gira la cabeza hacia la gente |
| El plan de barrido (`mirar`) se arma en `plans.py` | Las reglas de expresividad se prueban sobre todos los planes, barrido incluido |

### Interfaces de SinfonIA

Las acciones de expresividad las ejecuta el `behavior_renderer` con las interfaces del bringup bajo `/nao`; la tabla completa está en `docs/lp/fase-3.md` § Interfaces de SinfonIA. La vida autónoma completa (`/nao/set_autonomous_state`, `std_srvs/srv/SetBool`, ALAutonomousLife) no se usa.

### Eventos propios de esta fase

| `tipo` | Campos propios |
|---|---|
| `preflight` | `provider`, `resultado` (`ok`, `fallo` u `omitido`), `semilla_frases`, `juez_llm {ok, detalle}`, `vision {ok, detalle}` |
| `reaccion` | además del diseño: `momento`, `degradado`; si es del banco, `semilla`, `indice` y `motivo_filtro` |
| `juez_llm` | además del diseño: `degradado`, `error`; `corrige_turno` si viene de una corrección de transcripción |
| `veredicto` | además del diseño: `degradado`, `revision` |
| `barrido_zona`, `pista_generada` | `degradado`; `barrido_zona` también `error` |
| `eleccion` | `metodo` (`vision`, `calibracion`, `reserva` o `practica`) y `degradado` |
| `revelar`, `ronda_saltada` | `degradada` |

## Recorrido por el código

### El juez

Antes de comparar, el intento y los términos del catálogo pasan por la misma normalización:

<<<veoveo/veoveo/core/text.py#normalize>>>

El veredicto puede ser `ambiguo` y lleva las marcas de degradación. El juicio completo trae además la frase del LLM y los campos del evento `juez_llm`:

<<<veoveo/veoveo/core/judge.py#verdict>>>

Los comandos se resuelven antes que nada, sin LLM:

<<<veoveo/veoveo/core/determinista.py#comandos>>>

El determinista busca la coincidencia exacta contra todo el catálogo y, si no la hay, la similitud por ventanas:

<<<veoveo/veoveo/core/determinista.py#exacto>>>

<<<veoveo/veoveo/core/text.py#levenshtein>>>

<<<veoveo/veoveo/core/determinista.py#similitud>>>

Cuando la comparación local no decide, el LLM corre en otro hilo con el plazo `juez.llm_timeout_s`:

<<<veoveo/veoveo/core/judge.py#llm-paralelo>>>

Si el LLM falló, venció o respondió algo inservible, decide la comparación local:

<<<veoveo/veoveo/core/judge.py#respaldo>>>

La interfaz del LLM pide el objeto escondido, además del intento, porque el prompt lo necesita para reaccionar:

<<<veoveo/veoveo/core/judge_llm.py#judge-llm>>>

El mock la cumple sin red:

<<<veoveo/veoveo/core/judge_llm.py#mock-resolve>>>

### Reacciones

En modo llm, la frase del juez pasa por este filtro; si se descarta, o si no hay frase, sale del banco (cómo se elige la frase en cada modo: capítulo de la fase 4c):

<<<veoveo/veoveo/core/reacciones.py#filtro-reacciones>>>

La máquina de estados registra cada frase como evento:

<<<veoveo/veoveo/core/fsm.py#reaccion>>>

### Resiliencia

Cada degradación marca la ronda y alerta una vez:

<<<veoveo/veoveo/core/fsm.py#degradar>>>

Antes de iniciar, el `game_manager` verifica la conexión y lo registra; con el mock la verificación se omite:

<<<veoveo/veoveo/nodes/game_manager.py#preflight>>>

#### Disyuntor

El respaldo evita que la ronda se detenga, pero no que espere. Sin red, cada llamada al LLM gasta el plazo completo (`juez.llm_timeout_s`) antes de caer al respaldo, y con eso, por sí sola, rompe los 3 s del mute a la voz (requisito no funcional RNF1). El disyuntor (*circuit breaker*) corta esa espera: cuenta las fallas de conexión seguidas y, con `modelos.disyuntor.fallas`, se abre. Abierto, las llamadas fallan al instante y el llamador usa el respaldo, con `degradado: true` como cualquier falla del LLM. Cada `modelos.disyuntor.reintentar_s` prueba la conexión en segundo plano con la llamada mínima del preflight; si responde, se cierra y el juego vuelve solo al LLM:

<<<veoveo/veoveo/core/disyuntor.py#disyuntor>>>

Vive en `ClienteGemini` (`docs/lp/fase-2.md`), que es la ruta común de `genai` y `openai`. Hay uno por proceso: el `game_manager` comparte el suyo entre el juez y la pista 2, y el `vision_node` tiene el propio. Solo cuentan como falla un plazo vencido, un error de red, un 503 o 504 y un 429 sin respaldo. Una respuesta que llegó, aunque venga bloqueada o vacía, prueba que hay conexión y cuenta como éxito. Un 4xx de configuración no cuenta ni en un sentido ni en el otro. El nodo convierte los cambios en alertas, porque llegan desde hilos de red, y en cada tick le da al disyuntor la ocasión de probar aunque nadie esté llamando al LLM. `/veoveo/state` lleva `llm {abierto, desde_s, error}`:

<<<veoveo/veoveo/nodes/game_manager.py#gm-disyuntor>>>

### Intento ambiguo

<<<veoveo/veoveo/core/fsm.py#ambiguo>>>

### Expresividad

El `unmute` pone al robot a escuchar y el `mute` lo pone a pensar mientras llegan la transcripción y el juez:

<<<veoveo/veoveo/core/fsm.py#mic-unmute>>>

<<<veoveo/veoveo/core/fsm.py#mic-mute>>>

<<<veoveo/veoveo/core/plans.py#plan-escuchando>>>

<<<veoveo/veoveo/core/plans.py#plan-pensando>>>

## Cómo se prueba

`make test` corre los tests de `pytest` en el host. Los que cubren esta fase:

| Archivo | Qué cubre |
|---|---|
| `test_judge.py` | Normalización, comandos sin LLM, el LLM decide lo que la comparación local no encuentra, determinista registrado (exacto, similitud, último mencionado), respaldo por error, timeout, id inválido y JSON inválido, y el mock con el catálogo real |
| `test_fsm.py` | Resiliencia (LLM y visión), ambiguo, reacciones (LLM, filtrada, banco, timeout) y `juez_llm` al corregir una transcripción |
| `test_reacciones.py` | Filtro (nombres, sinónimos, colores con género y número, formas, materiales, letras, largo), todo el banco pasa el filtro, semilla reproducible |
| `test_expresividad.py` | Las dos reglas del diseño sobre sesiones completas en modo llm y en modo guion, barrido incluido |

Las dos reglas de expresividad se verifican sobre todos los planes. Para la primera se compara la forma de los planes sin el texto de `say`; el test también exige que lo dicho sí cambie entre los dos modos, para que la comparación tenga sentido:

<<<veoveo/test/test_expresividad.py#regla-vf>>>

Para la segunda, ningún plan anterior a Revelar puede señalar ni mirar la pose calibrada del objeto:

<<<veoveo/test/test_expresividad.py#regla-mirada>>>

El test de la primera regla detecta una expresividad que dependa de quién redacta las frases: con un gesto que solo acompaña a las pistas del LLM, falla. Por eso la sesión en modo llm usa pistas del LLM distintas de la ficha, y en modo guion un fallo nombra un objeto del mismo color, para que salga la plantilla del guion inteligente.

Las **pruebas de cierre** (`make cierre-fase4` y `make cierre-fase7a`) juegan una sesión en modo llm y una en modo guion. En las dos:

- Cada intento llega con `unmute`, `mute` y `asr`.
- Hay un intento ambiguo, una ronda con el juez LLM caído y una con la visión caída.

Verifican además el preflight omitido, un `juez_llm` por cada intento que fue al LLM y que solo queden degradadas las rondas con fallas inyectadas. Pasan con distintas semillas, y alterar el JSONL en estos casos las hace fallar.

**Lo que no cubre:**

- Gemini real: estos tests usan el mock del juez. Las pruebas reales y la latencia están en `docs/lp/fase-2.md`.
- La interfaz real de SinfonIA: los nombres de las animaciones y el giro de ojos se verifican en Orion (`docs/lp/fase-3.md` § Estado).

## Estado

**Funciona:** juez con LLM y respaldo local, resiliencia de punta a punta con fallas inyectadas, ambiguos, reacciones filtradas y expresividad en los planes, todo sin red.

**Falta:**

- `mic_client` (fase 5), con los requisitos de abajo.

**Riesgos abiertos:**

- Con Gemini real, 2 s de `llm_timeout_s` puede quedarse corto y degradar muchas rondas. Hay que medirlo.
- El filtro de letras puede dejar pasar una letra en minúscula suelta ("piensa en la t") o bloquear una mayúscula al inicio de una frase.

## Requisitos para el `mic_client` (fase 5)

El `game_manager` depende de que el `mic_client` (fase 5) cumpla estos requisitos:

1. Al empezar a grabar, publicar `{turn_id, evento: "unmute"}` en `/veoveo/mic_event`. Sin ese aviso, cada turno vence a los 30 s y cuenta como intento fallido.
2. Al terminar de grabar, publicar `{turn_id, evento: "mute"}` en `/veoveo/mic_event` **antes de transcribir**. Con ese aviso el robot pasa a "pensando" (ojos girando y una frase corta) mientras llegan la transcripción y el juez. Además, el `game_manager` mide la `latencia` (RNF1) desde la llegada de este mensaje, con el reloj del contenedor.
3. Publicar `/veoveo/asr` con el mismo `turn_id` del turno abierto; un `turn_id` distinto se ignora.
4. Al recibir `{turn_id, cerrar: true}` en `/veoveo/turn`, descartar lo que esté grabando de ese turno y no publicar ni su `mute` ni su `asr`.
