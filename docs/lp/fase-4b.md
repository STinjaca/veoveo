# Fase 4b: juez LLM-first, resiliencia y expresividad

## Qué resuelve

La fase 4b cambia tres cosas del juego que dejó la fase 4:

- **El juez:** ahora decide un modelo de lenguaje grande (LLM, *large language model*), que entiende negaciones, descripciones y dudas.
- **La red:** el sistema depende de internet, pero una falla de red nunca detiene la ronda.
- **El robot:** gana expresividad (gestos, ojos, respiración y reacciones habladas) sin contaminar el estudio.

Los requisitos funcionales (RF) y no funcionales (RNF) son los de `docs/diseno.md` § Requisitos.

| Requisito | Qué cubre esta fase |
|---|---|
| RF7 | Juez LLM-first: comandos deterministas, luego el LLM; el juez determinista en paralelo |
| RNF1 | La reacción sale en la misma llamada del juez; el robot "piensa" mientras tanto |
| RNF3 | LLM caído: decide el determinista y la reacción sale del banco. Visión caída: elección por calibración y pistas de ficha. Todo queda degradado, marcado y alertado |

El contrato está en el diseño; aquí no se repite:

- Flujo del juez, `juez.llm_timeout_s` y casos borde (ambiguo): `docs/diseno.md` § `game_manager` › Juez de intentos y Casos borde.
- Expresividad, filtro de reacciones y banco de frases: § `game_manager` › Expresividad del robot.
- Prompt del juez: § Prompts › Juez. Eventos `juez_llm`, `reaccion` y `latencia`: § Registro de datos.
- `/veoveo/mic_event` con `unmute` y `mute`: § Interfaces.

## Decisiones de implementación

| Decisión | Por qué |
|---|---|
| El juez determinista (comandos, exacto y similitud) se separó en `core/determinista.py` | Lo usan el juez (en paralelo y como respaldo) y el mock del LLM, que lo simula |
| El LLM corre en un hilo (`ThreadPoolExecutor`) mientras se calcula el determinista; se espera `juez.llm_timeout_s` | El respaldo queda listo sin sumar latencia. Una llamada vencida sigue en su hilo hasta terminar y se descarta |
| La llamada al juez bloquea el callback del nodo hasta `llm_timeout_s` (2 s) | Mantiene la máquina de estados de un solo hilo. Mientras tanto el robot ya está "pensando" (plan de `mute`) |
| Una respuesta del LLM con un id fuera del catálogo o sin la forma JSON pedida cuenta como falla del LLM | El respaldo es el mismo para la red caída y para una respuesta inservible |
| Sin coincidencia exacta ni por similitud, el respaldo da `fallo` con método `determinista` | El diseño no tenía un método para ese caso (va en la lista de cambios) |
| `MockJudgeLLM` decide con el determinista, marca `ambiguo` si se nombra exactamente más de un objeto y reacciona con el banco; inyecta fallas `error` y `lento` | Tests y cierres funcionan sin red y ejercitan el respaldo |
| Las fallas del mock se cambian en caliente con parámetros: `mock_llm_falla` (`game_manager`) y `mock_falla` (`vision_node`) | La prueba de cierre degrada rondas concretas sin reiniciar nada. Solo aplican con `provider: mock` |
| Si la visión falla en una zona, se suman como candidatos los objetos que la calibración ubica en esa zona | Elección por calibración aunque falle solo parte del barrido; `eleccion.metodo` lo registra |
| Una alerta por tipo de degradación (`llm`, `vision`) y por ronda | El operador se entera sin que lo inunden |
| Corregir un veredicto no borra la marca de ronda degradada | La copia de la ronda es anterior al juicio degradado |
| El filtro de reacciones incluye género y número de colores, nombres y formas, y letras en "la letra T", "con la T" o una mayúscula suelta (menos Y, O, A y E) | El LLM no repite el catálogo literal; "o" y "e" son conjunciones en español |
| El banco tiene su propia semilla (`semilla_frases`), registrada en `preflight` y en cada `reaccion` del banco; el mock del LLM usa otra | Sesión reproducible sin que el mock altere la secuencia de frases del juego |
| Cada frase del robot es un evento `reaccion` con `momento`, también el coro, el anuncio y la espera | El registro permite reconstruir todo lo que dijo el robot |
| Acciones nuevas y abstractas en los planes: `breathing`, `eyes_spin` y gestos con `play_animation` | `plans.py` no depende de SinfonIA; el renderer las traduce en la fase 3 |
| La vida autónoma se implementa como respiración (`breathing`), no con `set_autonomous_state` | En SinfonIA, apagar la vida autónoma tarda más de 2 s y vuelve a Stand, y encenderla activa el modo `interactive`, que gira la cabeza hacia la gente |
| El plan de barrido (`mirar`) se arma en `plans.py` | Las reglas de expresividad se prueban sobre todos los planes, barrido incluido |

### Interfaz de SinfonIA para la fase 3

El renderer usará estas interfaces del bringup (`namespace: nao`):

| Acción del plan | Interfaz | Tipo | Nodo |
|---|---|---|---|
| `breathing {enabled}` | servicio `/nao/toggle_breathing` | `naoqi_utilities_msgs/srv/SetBreathing` (`joint_group: "Body"`, `enabled`) | `naoqi_manipulation` (ALMotion.setBreathEnabled; solo en Stand) |
| `set_leds {color}` | tópico `/nao/set_leds` | `naoqi_utilities_msgs/msg/LedParameters` (`name: "FaceLeds"`, `red`, `green`, `blue` 0–255, `duration`) | `naoqi_miscellaneous` (ALLeds.fadeRGB) |
| `eyes_spin {color, s}` | tópico `/nao/set_leds`, una secuencia sobre los segmentos de los ojos | `LedParameters` | No hay interfaz de giro; el renderer la arma |
| Vida autónoma completa (no se usa) | servicio `/nao/set_autonomous_state` | `std_srvs/srv/SetBool` | `naoqi_miscellaneous` (ALAutonomousLife) |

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

El veredicto ahora puede ser `ambiguo` y lleva las marcas de degradación. El juicio completo trae además la frase del LLM y los campos del evento `juez_llm`:

<<<veoveo/veoveo/core/judge.py#verdict>>>

Los comandos se resuelven antes que nada, sin LLM:

<<<veoveo/veoveo/core/determinista.py#comandos>>>

El LLM corre en otro hilo mientras se calcula el determinista:

<<<veoveo/veoveo/core/judge.py#llm-paralelo>>>

Si el LLM falló, venció o respondió algo inservible, decide el determinista:

<<<veoveo/veoveo/core/judge.py#respaldo>>>

La interfaz del LLM pide el objeto escondido, además del intento, porque el prompt lo necesita para reaccionar:

<<<veoveo/veoveo/core/judge_llm.py#judge-llm>>>

El mock la cumple sin red:

<<<veoveo/veoveo/core/judge_llm.py#mock-resolve>>>

### Reacciones

La frase del LLM pasa por el filtro; si se descarta, o si no hay frase, sale del banco:

<<<veoveo/veoveo/core/reacciones.py#reacciones-para>>>

<<<veoveo/veoveo/core/reacciones.py#filtro-reacciones>>>

La máquina de estados registra cada frase como evento:

<<<veoveo/veoveo/core/fsm.py#reaccion>>>

### Resiliencia

Cada degradación marca la ronda y alerta una vez:

<<<veoveo/veoveo/core/fsm.py#degradar>>>

Antes de iniciar, el `game_manager` verifica la conexión y lo registra; con el mock la verificación se omite:

<<<veoveo/veoveo/nodes/game_manager.py#preflight>>>

### Intento ambiguo

<<<veoveo/veoveo/core/fsm.py#ambiguo>>>

### Expresividad

El `unmute` pone al robot a escuchar y el `mute` lo pone a pensar mientras llegan la transcripción y el juez:

<<<veoveo/veoveo/core/fsm.py#mic-unmute>>>

<<<veoveo/veoveo/core/fsm.py#mic-mute>>>

<<<veoveo/veoveo/core/plans.py#plan-escuchando>>>

<<<veoveo/veoveo/core/plans.py#plan-pensando>>>

## Cómo se prueba

`make test` corre 192 tests de `pytest` en el host. Los nuevos o reescritos en esta fase:

| Archivo | Tests | Qué cubre |
|---|---|---|
| `test_judge.py` | 48 | Comandos sin LLM, el LLM decide (incluida la negación), determinista registrado, respaldo por error, timeout, id inválido y JSON inválido, y el mock |
| `test_fsm.py` | 55 | Además de lo de la fase 4: resiliencia (LLM y visión), ambiguo, reacciones (LLM, filtrada, banco, timeout) y `juez_llm` al corregir una transcripción |
| `test_reacciones.py` | 22 | Filtro (nombres, sinónimos, colores con género y número, formas, materiales, letras, largo), todo el banco pasa el filtro, semilla reproducible |
| `test_expresividad.py` | 6 | Las dos reglas del diseño sobre sesiones completas en V y F, barrido incluido |

Las dos reglas de expresividad se verifican sobre todos los planes. Para la primera se compara la forma de los planes sin el texto; el test también exige que lo dicho sí cambie entre V y F, para que la comparación tenga sentido:

<<<veoveo/test/test_expresividad.py#regla-vf>>>

Para la segunda, ningún plan anterior a Revelar puede señalar ni mirar la pose calibrada del objeto:

<<<veoveo/test/test_expresividad.py#regla-mirada>>>

La primera regla se validó metiendo a propósito una animación que dependía del texto de la pista, y el test falló. Antes de forzar pistas de visión distintas de la ficha, esa mutación pasaba sin detectarse.

Las **pruebas de cierre** (`make cierre-fase4` y `make cierre-fase7a`) juegan ahora:

- **Intentos:** cada uno con `unmute`, `mute` y `asr`.
- **Ronda 1:** un intento ambiguo.
- **Ronda 2:** el LLM caído.
- **Ronda 4:** la visión caída.

Verifican además el preflight omitido, un `juez_llm` por intento juzgado y que solo las rondas 2 y 4 queden degradadas. Pasan con distintas semillas, y alterar el JSONL en los casos nuevos las hace fallar.

**Lo que no cubre:**

- El proveedor `genai` (fase 2): no hay pruebas contra Gemini real ni de su latencia.
- La medición de `latencia`: el `game_manager` aún no la emite, porque el renderer no reporta el inicio del habla (va en la lista de cambios al diseño).
- La interfaz real de SinfonIA: los nombres de las animaciones y el giro de ojos se verifican en Orion (fase 3).

## Estado

**Funciona:** juez LLM-first con respaldo, resiliencia de punta a punta con fallas inyectadas, ambiguos, reacciones filtradas y expresividad en los planes, todo sin red.

**Falta:**

- Proveedor `genai` y validar el prompt del juez con Gemini (fase 2).
- Renderer: `breathing`, `eyes_spin`, gestos y el aviso de inicio de habla para `latencia` (fase 3).
- `mic_client` (fase 5), con los requisitos de abajo.

**Riesgos abiertos:**

- Con Gemini real, 2 s de `llm_timeout_s` puede quedarse corto y degradar muchas rondas. Hay que medirlo.
- El callback bloqueado hasta 2 s retrasa el `tick` y los demás mensajes del nodo durante el juicio.
- El filtro de letras puede dejar pasar una letra en minúscula suelta ("piensa en la t") o bloquear una mayúscula al inicio de una frase.

## Requisitos para el `mic_client` (fase 5)

El `mic_client` todavía no existe. Desde esta fase, el `game_manager` depende de que cumpla estos requisitos:

1. Al empezar a grabar, publicar `{turn_id, evento: "unmute"}` en `/veoveo/mic_event`. Sin ese aviso, cada turno vence a los 30 s y cuenta como intento fallido.
2. Al terminar de grabar, publicar `{turn_id, evento: "mute"}` en `/veoveo/mic_event` **antes de transcribir**. Con ese aviso el robot pasa a "pensando" (ojos girando y una frase corta) mientras llegan la transcripción y el juez. Además, el `game_manager` mide la `latencia` (RNF1) desde la llegada de este mensaje, con el reloj del contenedor.
3. Publicar `/veoveo/asr` con el mismo `turn_id` del turno abierto; un `turn_id` distinto se ignora.
4. Al recibir `{turn_id, cerrar: true}` en `/veoveo/turn`, descartar lo que esté grabando de ese turno y no publicar ni su `mute` ni su `asr`.
