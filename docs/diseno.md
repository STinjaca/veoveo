# Diseño del sistema: Veo veo con NAO V6

Oct 21, 2026 · @Santi

## Resumen

El sistema del Veo veo es una máquina de estados determinista que controla las rondas del juego. Usa la nube solo en cuatro puntos: visión, juez de intentos, pista 2 y reacciones del robot. La voz a texto corre con Whisper en el Mac. Se monta sobre el stack que ya funciona: Mac → Docker → ROS 2 Jazzy → `naoqi_bringup2_SinfonIA` → NAOqi en Orion, con los tópicos bajo `/nao`.

De los dos proyectos de grado se toma lo siguiente:

| Proyecto | Qué se reutiliza | Qué se cambia |
| --- | --- | --- |
| Peña (2026), modelo afectivo | El `behavior_renderer` con plan JSON (`say`, `set_leds`, `point_at`, `go_to_posture`, `play_animation`). El `context_node` (frame de `/camera/front/image_raw` → modelo visual). La función `transcribe` del `speech_2_text_node` | El LLM ya no genera el plan: lo arma el gestor del juego con reglas fijas. El disparo por toques en la cabeza se reemplaza por mute y unmute desde la app del micrófono en un celular. Se agrega la acción `look_at` para la cabeza |
| Murillo (2026), asistente con herramientas | El cliente de Vertex AI y Gemini, con su configuración de credenciales. El patrón de componente Python dentro de un nodo, sin crear un nodo ROS 2 por cada función, para no sumar latencia | No hay agente libre con *tool calling*: el protocolo del juego debe ser fijo para el estudio. Se usa un modelo Flash, como el propio Murillo recomienda para bajar la latencia. Las credenciales salen de las variables de entorno del SDK google-genai, con la versión fija en veoveo/requirements-genai.txt |

La decisión central es que **toda la visión ocurre durante el barrido**, antes del coro. Cuando empiezan las pistas, el objeto ya está elegido y descrito. En línea solo se transcribe y se juzga cada intento y se genera la pista 2 a partir de esa descripción y de los intentos fallidos, sin volver a la cámara.

## Estudio

**Pregunta.** ¿Es viable un juego grupal de Veo veo en el que un NAO V6 genera sus pistas y sus reacciones con un LLM al llevarlo del laboratorio a un salón de adolescentes, y cómo lo percibe la clase?

Es un estudio de factibilidad y descriptivo con un solo sistema, el del LLM, sin condición de comparación. Con dos o tres cursos no se pueden contrastar condiciones, así que el objetivo es saber si el sistema aguanta un salón real, cómo lo percibe la clase y qué falla, con criterios fijados antes del piloto. Lo que salga decide si vale la pena un estudio comparativo después. La evidencia reciente indica que el LLM mejora la percepción del robot pero no necesariamente el desempeño en tareas simples (Schreiter et al., 2025). El sustento está en el [estado del arte](https://claude.ai/artifact/BD3kJr65QJR1AoihDCt1mr).

|  | Sistema (LLM) | Respaldo si falla (degradado) |
| --- | --- | --- |
| Pista 1 | Generada por el LLM a partir de la imagen del objeto | Color de la ficha |
| Pista 2 | Generada por el LLM con los rasgos del objeto y los intentos fallidos | El atributo de la ficha que más descarta los intentos fallidos (regla del guion) |
| Pista 3 | Letra inicial, de la ficha | Igual |
| Reacción a cada intento | Frase del LLM, en la misma llamada del juez | Banco de frases |
| Juez de intentos | LLM, con juez determinista en paralelo | Juez determinista, con el veredicto marcado para revisión del operador |
| Cuerpo, LEDs y gestos | Fijos | Iguales |

Cuando el LLM no responde a tiempo o la visión falla, el sistema usa el respaldo de la última columna. Esas rondas llevan degradado: true y se reportan aparte, como incidentes de viabilidad. No son una condición del estudio.

**Preguntas de investigación.**

- PI1 (viabilidad técnica): ¿completa el sistema las rondas dentro de los umbrales fijados? Se mide con la latencia de mute a respuesta, la proporción de rondas sin modo degradado, las intervenciones del operador por ronda (veredictos corregidos y pistas vetadas), el error de transcripción y el acuerdo entre el juez LLM y el determinista.
- PI2 (percepción): ¿cómo percibe la clase al robot? RoSAS-SF (calidez, competencia, incomodidad) y disfrute, de 1 a 5. Se reporta la distribución, sin contrastes.
- PI3 (juego): ¿cómo se juega? Intentos y pistas hasta adivinar, tiempo y razonamiento del grupo (repetición de objetos ya descartados y coherencia de los intentos con las pistas). Descriptivo, sin línea base.
- PI4 (qué falla): ¿qué falla y por qué? Alertas del registro, notas del observador y pistas vetadas o filtradas, agrupadas en una lista de incidentes.

**Criterios de viabilidad (propuestos, por confirmar antes del piloto).** Mediana de mute a respuesta menor de 3 s (RNF1); al menos 80 % de las rondas sin modo degradado; en promedio no más de una intervención del operador por ronda; y no más de 10 % de las pistas generadas vetadas o filtradas. El cumplimiento se reporta por criterio, sin un veredicto global.

**Diseño.** Un solo sistema en todas las sesiones: una ronda de práctica y ocho rondas de juego, con un cuestionario al final. Al menos 2 cursos, con el mismo tallerista, el mismo set de objetos y el mismo protocolo, sin asignación a condiciones ni efecto de orden. El análisis es descriptivo: medianas, rangos y proporciones con su intervalo de confianza, por curso y en conjunto. Sin comparación, nada de lo que se observe puede atribuirse al LLM. Lo que salga define qué comparar, si algo, en un estudio posterior.

## Cambios aprobados pendientes de integrar (18 nov. 2026)

Vienen de la revisión de la propuesta a CREA. Cuando se implementen, se pasan a las secciones correspondientes y esta sección se borra.

**1. Juez híbrido (fase 4e).** El orden en cada intento pasa a ser:

1. Comandos deterministas (“nos rendimos”), como hoy.
2. Comparación local: coincidencia exacta o similitud por encima de `juez.similitud_umbral` contra nombres y sinónimos. Si hay **un solo** candidato, decide la comparación local y la reacción sale del banco (`config/frases.yaml`).
3. Si no hay candidato o hay varios, decide `JudgeLLM`, que redacta la reacción en la misma llamada, como hoy.
4. El evento `veredicto` lleva `via: local | llm`. El respaldo por `juez.llm_timeout_s` no cambia.

El juez sigue siendo automático: “híbrido” no añade intervención humana, solo evita llamar a la nube cuando no hace falta.

**2. Puestos sin registro (fase 4e).** Siempre comparación local y reacciones del banco. Nunca se llama a `JudgeLLM` ni se envía su texto a la nube, aunque haya red. Si la comparación local no decide, el intento cuenta como fallido con `via: local` y `revision: true`.

**3. Pista 1 antes del coro (fase 4e).** La pista 1 ya se genera en el barrido. Se publica en la consola del operador apenas existe, con el botón Vetar habilitado durante el coro. Si se veta antes de decirla, se usa la ficha. La pista 2 sigue siendo vetable en cuanto aparece en la consola.

**4. Filtro de tono (fase 4e).** Las reacciones del LLM pasan, además del filtro de nombres y atributos, por una lista de palabras prohibidas en `config/filtros.yaml` y por los filtros de seguridad del proveedor. Si alguno se activa, se usa el banco y se registra `motivo_filtro: tono`. El prompt del juez agrega: “nunca te burles ni comentes al estudiante”.

**5. Postura y temperatura (fase 4e).** El `game_manager` envía `go_to_posture(Sit)` al terminar la última ronda y `Stand` al iniciar la siguiente sesión. Un evento `temperatura` por ronda registra la temperatura máxima de las articulaciones de las piernas, y hay una alerta al operador sobre un umbral configurable. El tópico de temperaturas de `naoqi_bringup2_SinfonIA` está **por verificar** en Orion.

**6. Micrófono como app web (fase 5b).** Reemplaza al micrófono de mano y a la detección de mute:

- Es una página servida junto a la consola, que se abre en un celular o tableta que rota entre los estudiantes. Tiene un botón grande de “mantener presionado para hablar”.
- Al presionar se publica `mic_event: unmute` y al soltar, `mute`. Graba con `getUserMedia` y envía el audio del intento al `mic_client`, que pasa a ser un servicio que recibe audio, transcribe con Whisper y publica `/veoveo/asr` como hoy.
- `getUserMedia` en un celular exige HTTPS, así que la página se sirve con un certificado local en la red del router propio.
- La página muestra el puesto actual y el estado (“tu turno”, “escuchando”, “el robot está pensando”).
- Los modos por ceros y manual se conservan solo como respaldo con un micrófono físico.

**7. Diferencias reportadas por Claude Code (fases 4d, 5 y 6), a pasar a sus secciones.**

- `/veoveo/turn` lleva `sin_registro`, y el `mic_client` no usa `hints[]`: arma el `initial_prompt` desde `catalog.yaml` (nombres, sinónimos y frases para rendirse).
- `mic_manual` acepta `turn_id` nulo y se aplica al turno abierto. Existe `--umbral-ceros` (por defecto 0). Si Whisper falla, se publica texto vacío para no colgar el turno.
- `/veoveo/state` lleva `modo`, `ultimo_juicio`, `pistas` y `sin_registro`. El evento `veredicto` lleva `turn_id` y `objeto`.
- Un `session.yaml` con `condicion` no carga. `modelos.stt` tiene la forma `<backend>-<modelo>`, y fuera de Apple Silicon pasa a `faster-base`.
- Si la visión cae, no se llama a `ClueLLM` y la pista 2 sale de la regla con `degradado: true`.
- La consola habilita Vetar cuando hay una pista con `fuente: llm`. Solo se puede corregir el último veredicto, y cada comando de control tiene sus argumentos (están en `docs/lp/fase-6.md`).

**8. Muletilla por latencia (fase 4e).** Si pasan 2 s desde el `mute` sin que el robot empiece a hablar, el `game_manager` envía una muletilla corta de la sección `muletillas` de `config/frases.yaml` (por ejemplo, “mmm, déjame pensar”), sin interrumpir los LEDs de pensando. Se dice una sola vez por turno y se registra un evento `muletilla` con los ms transcurridos. La latencia se reporta frente a 2 s (preferencia de los usuarios, Shiwa et al., 2008) y frente al criterio de 3 s del equipo.

**9. Cambios de la fase 2 (proveedor genai), a pasar a sus secciones.**

- `session.yaml` tiene un modelo por interfaz (`modelos.vision`, `pista1`, `pista2`, `juez`) y `modelos.razonamiento` por interfaz. Valores actuales: visión `gemini-3.8-flash`, juez y pista 2 `gemini-3.5-flash-lite`. La regla “genai falla mientras no esté implementado” pasa a ser “falla si falta un modelo o una credencial”.
- `juez.llm_timeout_s` vale también para la visión; el plazo lo aplica el cliente, porque la API no acepta plazos menores de 10 s, y los reintentos por 503/504 caben dentro de él.
- Las credenciales salen de las variables del SDK `google-genai` (versión fija en `veoveo/requirements-genai.txt`), no del cliente de Murillo.
- El prompt de detección se versiona como `deteccion-v1`. `barrido_zona` lleva `modelo` y `version_prompt`. El `preflight` hace llamadas reales y agrega el campo `pista2`.
- `vision_node` tiene los parámetros `camera_topic` y `frame_max_edad_s` (2 s).
- **Riesgo medido:** en el nivel gratuito de AI Studio, la mediana fue de 3,4 a 3,6 s en la pista 2 y de 4,3 a 5,7 s en el juez, con un p95 de hasta 9 s y sin errores 503 ni 504. Con un plazo de 2 s, la mayoría de las llamadas cayeron al respaldo. Además, `gemini-3.8-flash` permite 20 llamadas al día en ese nivel, lo que no alcanza para una sesión. Hay que medir de nuevo en Vertex AI antes de fijar el plazo.

## Requisitos

Los requisitos salen de la Actividad 3 de la propuesta a CREA.

### Funcionales

| ID | Requisito |
| --- | --- |
| RF1 | Al inicio de cada ronda, el robot hace el mismo barrido de cabeza por tres zonas (izquierda, centro, derecha), sin importar dónde esté el objeto |
| RF2 | Un modelo de visión identifica cuáles de los 10 objetos de juego ve y dónde están; el sistema elige al azar uno visible y no usado |
| RF3 | El robot dirige el coro: dice “Veo, veo”, espera la respuesta de la clase, dice “Una cosita” y vuelve a esperar. Esas respuestas no pasan por el micrófono |
| RF4 | El robot da hasta tres pistas mirando a la clase: una sobre la apariencia del objeto, una que descarta lo que la clase ya dijo y la letra inicial |
| RF5 | La pista 1 se genera con el LLM a partir de la imagen del objeto y la pista 2 a partir de su descripción y de los intentos fallidos. Si el LLM falla, la pista 1 sale de la ficha y la pista 2 de la regla del guion. La pista 3 (letra inicial) siempre sale de la ficha |
| RF6 | Después de cada pista hay hasta tres intentos. Cada intento lo hace un estudiante con la app del micrófono en un celular (mantener presionado para hablar: unmute y mute), en el orden de la lista de rotación |
| RF7 | Cada intento lo juzga un juez híbrido: una comparación local (coincidencia exacta y similitud) decide cuando hay un solo candidato sin negación y, si no, decide un LLM limitado a los objetos del catálogo, con la comparación local como respaldo |
| RF8 | Si aciertan, se rinden, fallan nueve veces o pasan 3,5 minutos, el robot nombra el objeto, gira la cabeza hacia él y lo señala con el brazo del lado correspondiente |
| RF9 | Cada sesión tiene una ronda de práctica, que no cuenta, y 8 rondas de juego. El modo (llm o guion) es configurable; guion es solo para desarrollo sin red y no forma parte del estudio |
| RF10 | Consola del tallerista: Pausar/Reanudar, Repetir, Saltar y Terminar |
| RF11 | Consola del operador: corregir la transcripción, corregir el veredicto, vetar una pista generada falsa y marcar puestos sin registro |
| RF12 | Cada evento del juego se registra con marca de tiempo para el análisis |

### No funcionales

| ID | Requisito |
| --- | --- |
| RNF1 | Menos de 3 s desde el mute hasta que el robot empieza a responder un intento |
| RNF2 | Ningún llamado a visión durante las pistas y los intentos |
| RNF3 | El sistema depende de internet (visión, juez, pista 2 y reacciones), pero es resiliente: una falla de red no detiene la ronda. Si el LLM no responde a tiempo, decide el juez determinista, la reacción sale del banco de frases y la pista 2 sale de la regla del guion. Si la visión falla en el barrido, el objeto se elige con la calibración y las pistas salen del catálogo; si falla una sola zona, se suman como candidatos los objetos que la calibración ubica en esa zona. Cada evento producido así lleva degradado: true, la ronda queda marcada y el operador ve una alerta. Antes de iniciar, la sesión verifica la conexión y avisa si falla; el operador decide si arranca. La transcripción es local |
| RNF4 | Las imágenes no se guardan después de la sesión; solo se guarda la lista de detecciones. El audio se guarda solo con consentimiento |
| RNF5 | El robot no camina: está en postura Stand sobre la mesa y solo mueve la cabeza y los brazos |
| RNF6 | Funciona en el Mac de desarrollo (Docker) y en el portátil Ubuntu del laboratorio sin cambiar código |

## Arquitectura

El micrófono y la consola corren en el Mac, fuera de Docker, y entran a ROS 2 por `rosbridge_server`. Así el audio no tiene que cruzar el NAT de Docker, que ya bloqueó el audio del driver, y el host no depende de que DDS descubra los nodos del contenedor (por confirmar en tu Mac). Los demás nodos corren en el contenedor junto al bringup de SinfonIA.

&#91;embedded content: arquitectura · 6 nodos ROS 2, 2 clientes en el host, 2 servicios en la nube\]

El `game_manager` es el único nodo nuevo con lógica de juego. Los demás se adaptan del código de Peña o son piezas de infraestructura. El juez de intentos se implementa como un módulo Python dentro del `game_manager`, igual que Murillo integró su agente dentro de un nodo existente, para no sumar un salto de mensajería en la ruta crítica.

| Componente | Dónde corre | Origen | Responsabilidad |
| --- | --- | --- | --- |
| `mic_client` | Mac | Función `transcribe` de Peña | Recibe el audio de la app del micrófono entre unmute y mute, lo transcribe con Whisper local y publica el texto |
| Consola web | Mac (navegador) | Patrón del Web Remote Controller de SinfonIA | Botones del tallerista y del operador |
| `rosbridge_server` | Docker | Stack de SinfonIA | Puente WebSocket entre el host y ROS 2 |
| `game_manager` | Docker | Nuevo | Máquina de estados, catálogo, lista de rotación, condiciones, juez y temporizadores |
| `vision_node` | Docker | `context_node` de Peña | Detecta los objetos del catálogo en cada frame del barrido y genera las pistas de visión |
| `behavior_renderer` | Docker | Peña, ampliado | Ejecuta el plan JSON en NAOqi; nueva acción `look_at` |
| `event_logger` | Docker | Nuevo | Escribe cada evento en un archivo JSONL por sesión |
| `naoqi_bringup2_SinfonIA` | Docker | Stack actual | Driver y utilidades: cámara, voz, cabeza, LEDs, `point_at` |

## Flujo de una ronda

El `game_manager` implementa la ronda como una máquina de estados explícita. Todo el trabajo de visión queda en Barrido y Elección, antes del coro.

&#91;embedded content: máquina de estados de una ronda · 8 estados, 2 lazos\]

“Fin” agrupa las tres salidas sin acierto: nueve intentos fallidos, “nos rendimos” o 3,5 minutos. En todas, el robot pasa a Revelar.

| Estado | Entra cuando | Qué hace | Sale a |
| --- | --- | --- | --- |
| Barrido | Inicio de ronda | `look_at` izquierda → centro → derecha → centro, siempre igual. En cada pose pide un frame al `vision_node` | Elección, cuando hay detecciones de las 3 zonas |
| Elección | Barrido completo | Une las detecciones, elige al azar un objeto visible no usado y prepara las pistas según la condición: en Guion las lee de la ficha; en LLM pide al vision\_node la descripción del objeto y la pista 1 | Coro. Si no ve ningún objeto: alerta al operador y usa el de reserva |
| Coro | Elección lista | Dice “Veo, veo”, espera 2 s, dice “Una cosita” y espera 2 s | Pista 1 |
| Pista k | Coro, o 3 intentos fallidos con k < 3 | Dice la pista k mirando a la clase | Espera intento |
| Espera intento | Pista dicha, o intento fallido con intentos restantes | Anuncia el puesto que sigue y espera el texto del `mic_client` | Juicio. Sin unmute en 30 s: cuenta como intento fallido |
| Juicio | Llegó la transcripción | Revisa comandos; luego compara localmente y, si hay un solo candidato sin negación, decide esa comparación; si no, el LLM decide qué objeto se nombró, con la comparación local como respaldo | Revelar si acierta o se rinden; si no, Espera intento o Pista k + 1 |
| Revelar | Acierto o fin de ronda | Dice “¡Sí, era el …!” o “Era el …”, `look_at` al objeto, `point_at` con el brazo del lado correspondiente y LEDs verdes si acertaron | Retiro |
| Retiro | Revelar terminó | Marca el objeto como usado y espera la confirmación del observador de que lo retiró (comando retirado desde la consola) | Barrido de la siguiente ronda, o Fin de sesión |

El temporizador de 3,5 minutos arranca con la Pista 1 y se detiene durante la pausa. “Nos rendimos” se detecta en el Juicio, como una frase más del catálogo de comandos.

## Diseño de cada nodo

Como en Peña, los tópicos llevan JSON dentro de `std_msgs/String`, para iterar rápido sin recompilar interfaces. La única interfaz propia es el servicio de visión, porque tiene petición y respuesta. Todo vive bajo el namespace `/veoveo`.

### Interfaces

| Nombre | Tipo | De → a | Contenido |
| --- | --- | --- | --- |
| `/veoveo/turn` | tópico | `game_manager` → `mic_client` | `{turn_id, seat,` sin\_registro}: abre un turno de escucha. El mic\_client no usa hints\[\]: arma el initial\_prompt desde catalog.yaml. {turn\_id, cerrar: true} cierra un turno abierto (timeout, rendición o salto) y mic\_client debe descartar lo que esté grabando |
| `/veoveo/asr` | tópico | `mic_client` → `game_manager` | `{turn_id, seat, text, t_unmute, t_mute, stt_ms}` |
| /veoveo/mic\_event | tópico | mic\_client → game\_manager | {turn\_id, evento: "unmute" \| "mute"}: avisa que empezó o terminó un intento, antes de transcribir; sin este aviso no se puede medir el límite de 30 s sin unmute |
| `/veoveo/mic_manual` | tópico | consola del operador → mic\_client | `{turn_id, accion}`: marca el inicio y el fin del intento en modo manual, cuando el micrófono no entrega ceros al silenciarlo; turn\_id puede ser nulo y se aplica al turno abierto |
| `/veoveo/detect` | servicio `veoveo_interfaces/Detect` | `game_manager` → `vision_node` | Pide: `zone`, `catalog_ids[]`, `target_id` (vacío = solo detectar). Responde: `ok`, `detections_json`, `clues_json`, `error` |
| `/veoveo/plan` | tópico | `game_manager` → `behavior_renderer` | Plan JSON en el formato de Peña: `{meta:{plan_id}, actions:[…]}` |
| `/veoveo/plan_done` | tópico | `behavior_renderer` → `game_manager` | `{plan_id, ok, ms}`: el gestor espera este mensaje antes de pasar de estado |
| `/veoveo/control` | tópico | consola → `game_manager` | `{cmd, args}`: `pause`, `resume`, `repeat`, `skip`, `end`, `fix_transcript`, `fix_verdict`, `veto_clue`, `no_record`, retirado, start (inicia la sesión desde la consola); los argumentos de cada comando están en docs/lp/fase-6.md |
| `/veoveo/state` | tópico, QoS *transient local* | `game_manager` → consola | Estado, ronda, condición, pista k, intentos, puesto actual, modo, pistas, ultimo\_juicio y sin\_registro. El objeto elegido solo lo ve la vista del operador |
| `/veoveo/events` | tópico | todos → `event_logger` | Un evento por mensaje (ver Registro de datos) |
| /veoveo/plan\_progress | tópico | behavior\_renderer → game\_manager | {plan\_id, evento: "habla\_inicio"}: avisa cuándo empieza a hablar el robot, para medir la latencia |

### `game_manager` (nuevo)

Implementa la máquina de estados con un temporizador de ROS 2 de 10 Hz que revisa los vencimientos. Lee tres archivos al arrancar: `catalog.yaml`, `calibration.yaml` y `session.yaml`.

**Juez de intentos.** El juez es híbrido y automático: decide la comparación local cuando hay un solo candidato y, si no, decide el LLM, que entiende negaciones, descripciones y dudas (“no es la taza”, “el que sirve para tomar café”). El estudio evalúa el uso de modelos de lenguaje en la interacción; “híbrido” no añade intervención humana, solo evita llamar a la nube cuando no hace falta. La reproducibilidad se garantiza con el registro: modelo, versión del prompt, temperatura, respuesta cruda, latencia y veredicto determinista de cada intento.

1. Normaliza el texto: minúsculas, sin tildes y sin muletillas (“es”, “el”, “la”, “un”, “una”, “creo que”).
2. Si contiene “nos rendimos” o una variante del catálogo de comandos, pasa a Revelar sin llamar al LLM. El veredicto se registra con método `comando`.
3. Compara localmente: coincidencia exacta o similitud de cadenas por encima de juez.similitud\_umbral contra nombres y sinónimos. Si hay un solo candidato y el intento no contiene “no”, “ni” ni “tampoco” (como palabras completas, en el texto normalizado), decide la comparación local, la reacción sale del banco de frases y el veredicto lleva via: local. Si no hay candidato, hay varios o hay una negación, llama a Gemini Flash con temperatura 0 y salida JSON `{"objeto": <id o null>, "ambiguo": true|false, "reaccion": <frase>}`, restringida a los ids del catálogo. Una sola llamada da el veredicto y la frase que dirá el robot, así que la reacción no suma latencia.
4. En paralelo calcula el veredicto determinista: coincidencia exacta contra todo el catálogo y similitud de cadenas (Levenshtein normalizado). Cuando decide el LLM, el determinista no decide: queda en el registro para medir el acuerdo con el LLM, y es el respaldo si el LLM no responde dentro de `juez.llm_timeout_s`. En ese caso el veredicto se marca para revisión del operador (via: local, revision: true) y la reacción sale del banco de frases. Si el intento tiene una negación, el respaldo nunca lo cuenta como acierto: da fallo sin objeto, para revisión. Lo mismo ocurre si el filtro de seguridad del proveedor bloquea la llamada; por falla de red la ronda queda degradada y por bloqueo no.
5. Si el LLM marca el intento como ambiguo (nombra dos objetos o duda), no cuenta como intento: la reacción pide decir un solo objeto y el mismo puesto repite.

Si el operador corrige un veredicto, el robot dice “Perdón, me equivoqué” y la ronda continúa desde el estado correcto.

**Casos borde.**

- Si pasan 30 s sin unmute, el intento cuenta como fallido con método `timeout`.
- Si el tiempo de la ronda se acaba con un intento en curso (ya hubo unmute), se espera esa transcripción y se juzga antes de revelar. Si nadie habló, se revela de inmediato.
- Corregir un veredicto antes de Revelar retoma la ronda desde el estado correcto. Después de Revelar, solo se registra y el robot pide perdón; la ronda no se reanuda.
- Saltar ronda va a Retiro sin revelar el objeto, lo da por usado y registra la ronda como saltada.
- Si el intento nombra varios objetos, decide el LLM; si es ambiguo, el mismo puesto repite sin gastar intento.

* Un `mute` que llega después del resultado de su transcripción (`asr`) se ignora.

- Puesto sin registro: decide siempre la comparación local y las reacciones salen del banco; nunca se llama al LLM ni se envía el texto a la nube. Si no decide, o si el intento tiene una negación, cuenta como fallido, con `via: local` y `revision: true`, sin degradar la ronda.

**Tiempos y planes (cerrado en la fase 4).**

- Los relojes de la ronda cuentan tiempo activo: la pausa detiene los 3,5 min y los 30 s.
- Los 30 s sin unmute cuentan desde que se abre el turno, es decir, después de anunciar el puesto. La muletilla cuenta 2 s desde el mute hasta que hay juicio (no hasta que el robot empieza a hablar, porque al hacer mute el robot ya dice la frase de “pensando”) y solo sale antes de la respuesta, nunca en cola detrás de ella.
- En pausa no sale ningún plan nuevo. Si un plan termina en pausa, el siguiente espera a que se reanude.
- Solo el `plan_done` del plan esperado avanza la ronda. Un `plan_done` viejo, de una repetición o una corrección, no la mueve.
- `say` se envía con `async: false`, para que `plan_done` llegue cuando el robot terminó de hablar.
- El barrido lo orquesta el nodo: un plan `look_at` por zona y luego `Detect`. La máquina de estados recibe el resultado unido.
- La sesión arranca con el comando `start` desde la consola. Al iniciar, el game\_manager envía go\_to\_posture(Stand); al terminar, también con end, envía Sit. El arranque automático es solo para pruebas.
- `modelos.provider: genai` falla de forma explícita si falta un modelo o una credencial, para que una sesión nunca use el mock sin darse cuenta.

**Planes.** El gestor arma cada plan con plantillas fijas. Por ejemplo, la Pista 1 genera `[set_leds(blanco), look_at(centro), say("Es de color rojo")]`, y Revelar con acierto genera `[say("¡Sí, era la taza!"), look_at(yaw, pitch), point_at(x, y, z, brazo), set_leds(verde)]`.

**Guion inteligente (respaldo y modo de desarrollo).** Es un módulo determinista sobre el catálogo, sin red. En el estudio solo da la pista 2 cuando el LLM falla; en modo guion genera todas las frases:

- **Reacción a un fallo:** si el objeto nombrado comparte color, forma o material con el elegido (se revisan en ese orden), usa la plantilla “La {intento} también es {atributo}, pero no es”, concordada en género; si no comparte nada, una frase fija por momento. Nunca menciona un atributo del elegido que no comparta con el intento, para no regalar pistas. Los atributos se comparan sin género (“redondo” coincide con “redonda”).
- **Pista 2:** entre los atributos de la ficha del elegido (forma, material, uso), elige el que descarta más objetos de los que la clase ya dijo; los empates se resuelven con el orden forma, material, uso. Los puestos sin registro no cuentan en lo que la clase ya dijo. La pista de uso se dice “Es para jugar.” o “Se come.”.
- **Acierto, timeout, ambiguo y demás momentos:** una frase fija por momento, de la sección `guion` de `config/frases.yaml`.

### Expresividad del robot

El robot debe parecer vivo en el salón sin contaminar el estudio. Dos reglas no se rompen: el cuerpo, los LEDs y los gestos son fijos en todas las sesiones, para que la percepción no cambie entre cursos por el comportamiento, y el robot no mira ni gesticula hacia el objeto antes de Revelar.

| Momento | Comportamiento |
| --- | --- |
| Espera (entre turnos y en Retiro) | Respiración con el servicio /nao/toggle\_breathing (solo en Stand). No se usa la vida autónoma completa: su modo interactivo gira la cabeza hacia las personas y podría mirar el objeto. Se apaga durante el barrido, `look_at` y `point_at` |
| Coro | Brazos al ritmo de “Veo, veo” y “Una cosita” |
| Anuncio del puesto | Gesto abierto hacia la clase; nunca señala a un estudiante |
| Escuchando (unmute a mute) | Inclina la cabeza; ojos en color de escucha |
| Pensando (juez) | LEDs de los ojos girando, armado como secuencia de /nao/set\_leds; disimula la latencia del juez |
| Reacción a un intento | Frase del LLM sobre ese intento, generada en la misma llamada del juez. Si se filtra o el LLM no responde, sale del banco de frases |
| Acierto | Animación de celebración y LEDs verdes |

Las reacciones del LLM pasan por un filtro de tono (lista de palabras prohibidas en config/filtros.yaml), que se revisa antes que los demás, y por un filtro de nombres y atributos: si mencionan un nombre, sinónimo, color, forma, material o letra de cualquier objeto del catálogo, o pasan de 12 palabras, se descartan. En ese caso, cuando el proveedor bloquea la respuesta con sus filtros de seguridad (se trata como filtro de tono, no como falla de red: la ronda no queda degradada y se registra motivo\_filtro: tono) y cuando el LLM no responde, la frase sale del banco `config/frases.yaml`, con varias frases por momento elegidas al azar con una semilla que queda en el registro. Cada reacción se registra con su fuente. En modo guion (solo desarrollo, sin red) no se usa el banco ni el LLM: las frases salen del guion inteligente (ver game\_manager).

### `vision_node` (adaptado de `context_node`)

Mantiene en memoria el último frame de `/nao/camera/front/image_raw`, igual que el `_on_image` de Peña, y lo codifica con la misma función `_bgr_to_data_url`. El cliente es el SDK google-genai (versión fija en veoveo/requirements-genai.txt), con las credenciales de las variables de entorno del SDK, no las del cliente de Murillo. Tiene los parámetros camera\_topic y frame\_max\_edad\_s (2 s) y envía el frame en JPEG.

- **Detección** (`target_id` vacío). Envía el frame y la lista de objetos del catálogo (id y descripción corta). Pide JSON con `{id, visible, box_2d}` por objeto. Es una pregunta de conjunto cerrado (“¿cuáles de estos ves?”), más confiable que una detección abierta. Guarda el frame de esa zona en memoria hasta que termina la ronda.
- **Descripción y pista 1** (`target_id` con valor). Sobre el frame de la zona donde se vio el objeto, pide `{rasgos, pista}`: hasta 5 rasgos visibles y una primera pista de máximo 8 palabras. Los rasgos quedan en memoria para generar la pista 2 sin volver a la cámara. Un filtro rechaza la pista si contiene un nombre, un sinónimo o la letra inicial de cualquier objeto del catálogo; en ese caso usa la ficha y lo registra.
- **Privacidad.** Los frames nunca se escriben a disco. Solo salen las detecciones y las pistas.

Las tres llamadas de detección del barrido se lanzan apenas llega cada frame, sin esperar a las otras dos zonas.

### `behavior_renderer` (de Peña, ampliado)

Se conserva la cola de acciones, `_ensure_posture` y la normalización. Se agregan tres acciones y la señal de fin:

| Acción | Implementación |
| --- | --- |
| `look_at {yaw, pitch, t}` | Nueva. Publica en `/nao/joint_trajectory` las articulaciones `HeadYaw` y `HeadPitch`, como en la guía de SinfonIA |
| `point_at {x, y, z, effector}` | Ya existe en Peña; usa el servicio de `naoqi_perception`. `effector` es `LArm` si el objeto está a la izquierda del robot (y > 0) y `RArm` si está a la derecha |
| `wait {s}` | Nueva. Pausa la cola, para las esperas del coro |
| Fin de plan | Nuevo. Al vaciar la cola publica `/veoveo/plan_done` |
| breathing {enabled} | Nueva. Servicio /nao/toggle\_breathing con joint\_group Body; solo con el robot en Stand |
| eyes\_spin {color, t} | Nueva. Secuencia de /nao/set\_leds sobre FaceLeds, porque no hay una interfaz de ojos girando |
| play\_animation {nombre} | Ya existe en Peña. Los nombres de las animaciones de celebración y del coro se verifican en Orion |

Para que `plan_done` sea fiable, `say` debe bloquear hasta terminar de hablar. Hay que confirmar si el servicio de voz de `naoqi_speech` bloquea o si solo encola, como hace el tópico `/nao/speech`.

### `mic_client` (host, adaptado de `speech_2_text_node`)

Es un proceso de Python en el Mac. Se conecta a `rosbridge` con `roslibpy` y carga el modelo de Whisper una sola vez al arrancar. En el modo web (el de por defecto) sirve por HTTPS, en el mismo puerto, la página del micrófono y su API, así el celular no necesita hablar con rosbridge; en los modos ceros y manual lee un micrófono físico con `sounddevice`.

1. Al llegar `/veoveo/turn`, abre el turno.
2. Detecta el unmute y el mute (en el modo web, la página del celular los avisa y envía el audio del intento), graba lo que hay entre ambos y lo transcribe con Whisper en el Mac, en español y con un initial\_prompt armado desde catalog.yaml (nombres, sinónimos y frases para rendirse, también de práctica y reserva) para sesgar el vocabulario. Si Whisper falla, publica texto vacío para no colgar el turno. El audio no sale del Mac.
3. Publica `/veoveo/asr` y cierra el turno.

**Detección del mute.** Tres modos, configurables (web es el de por defecto):

- **Web (por defecto).** El celular o la tableta abre la página que sirve el mic\_client por HTTPS (`make mic-cert` crea el certificado con mkcert si está instalado y, si no, uno autofirmado; la guía está en `docs/mic_web.md`). Un botón grande de “mantener presionado para hablar” publica `mic_event: unmute` al presionar y `mute` al soltar, y envía el audio del intento. La página muestra el puesto actual y el estado (“tu turno”, “escuchando”, “el robot está pensando”).

* **Por ceros digitales (respaldo con un micrófono físico):** el micrófono silenciado entrega ceros exactos y uno activo siempre trae ruido del salón. El unmute y el mute se deciden con rachas de 60 y 200 ms; --umbral-ceros ajusta el umbral (por defecto 0).
* **Manual (respaldo):** si el micrófono no entrega ceros, la consola del operador tiene los botones “Empieza a hablar” y “Terminó”, que publican en `/veoveo/mic_manual`.

Cada turno admite un solo intento, de máximo 15 s. Si el turno se cierra mientras el estudiante habla o mientras se transcribe, el mic\_client descarta todo y no publica nada.

### Consola web

Es una página estática con `roslibjs` contra `ws://<host>:9090`, igual que el Web Remote Controller de SinfonIA. Tiene dos vistas:

- **Tallerista:** Pausar/Reanudar, Repetir última frase, Saltar ronda y Terminar.
- **Operador:** estado completo con el objeto elegido, última transcripción editable, Corregir veredicto (solo el último), Vetar pista (se habilita con una pista de fuente: llm, también durante el coro) y la lista de puestos con su marca de “sin registro”.

### `event_logger` (nuevo)

Se suscribe a `/veoveo/events` y escribe una línea JSON por evento en `logs/<sesion>.jsonl`, con `flush` en cada línea para no perder datos si algo se cae.

El logger nunca descarta un evento: si viene incompleto o con un tipo desconocido, lo escribe con una advertencia, y lo que no es JSON va a `_invalidos.jsonl`. Abre el archivo en modo append, así que un reinicio no pisa datos. A los intentos de puestos sin registro les quita el texto aunque llegue. El directorio sale del parámetro `logs_dir` o de la variable `VEOVEO_LOGS_DIR`.

Los eventos no se guardan con historial (QoS volátil), así que el logger debe arrancar antes que la sesión. La consola muestra si el logger está vivo y no habilita `start` hasta que lo esté.

## Configuración

Todo lo que cambia entre sesiones vive en tres archivos YAML y en los prompts, no en el código.

### `catalog.yaml`: ficha de objetos

```yaml
objects:
  - id: taza
    nombre: taza
    sinonimos: [pocillo, mug, vaso]
    color: roja
    material: de cerámica
    letra: T
    descripcion_vision: "taza roja de cerámica con asa"
  - id: pelota
    nombre: pelota
    sinonimos: [balón, bola]
    color: roja
    forma: redonda
    letra: P
    descripcion_vision: "pelota roja pequeña"
  # ... 12 objetos en total (10 de juego, uno de reserva y uno de práctica); cada objeto lleva rol: juego | reserva | practica
comandos:
  rendirse: [nos rendimos, me rindo, ya no sé, díganos]
```

Los colores y formas se escriben ya concordados con el sustantivo (“roja”, “redonda”), para que la pista suene natural: “Es roja”.

Para el guion inteligente, cada objeto tiene sus atributos por separado: `color`, `forma`, `material` y `uso` (por ejemplo, “se come”, “para jugar”, “para cocinar”). Algunos atributos se repiten a propósito entre objetos (banano y manzana se comen; dado y pelota son para jugar), porque las plantillas de reacción y la regla de la pista 2 trabajan sobre lo que comparten y lo que no.

Al cargar, el catálogo se valida: iniciales únicas entre los 12 objetos, ningún nombre o sinónimo repetido, y ningún color igual a un nombre o sinónimo. Los colores se repiten a propósito: cada color lo comparten 2 o 3 objetos de juego, para que la pista del color no baste para adivinar y las pistas 2 y 3 tengan trabajo. Cada objeto debe tener al menos uno de forma, material o uso (los demás pueden ir vacíos). Si falla, la sesión no arranca. El artículo (el o la) se deduce del nombre; el campo opcional `articulo` lo corrige.

### `calibration.yaml`: zonas y objetos

```yaml
zonas:            # poses del barrido, iguales en todas las rondas (radianes)
  izquierda: {yaw: 0.6, pitch: 0.1}
  centro:    {yaw: 0.0, pitch: 0.1}
  derecha:   {yaw: -0.6, pitch: 0.1}
objetos:
  taza:
    zona: izquierda
    mirar: {yaw: 0.72, pitch: 0.15}        # para look_at al revelar
    punto: {x: 1.2, y: 0.9, z: -0.1}       # metros, marco del torso, para point_at
```

Los valores del ejemplo son ilustrativos. Los ángulos reales salen del montaje en el salón: se mueve la cabeza hasta centrar cada objeto y se leen `HeadYaw` y `HeadPitch` de `/nao/joint_states`. El punto 3D se mide con cinta desde el robot.

### `session.yaml`: protocolo

```yaml
sesion: S1
n_puestos: 25
rondas: 8                      # entero >= 1; si falta, 8. Se rechaza 0, 2.5, '8', true y null
sin_registro: [7, 18]
modo: llm                      # llm en el estudio; guion solo para desarrollo sin red
curso: C1                      # código del curso, sin nombres
limites:
  intentos_por_pista: 3
  pistas: 3
  ronda_s: 210
  espera_unmute_s: 30
  pausa_coro_s: 2
  muletilla_s: 2            # segundos desde el mute sin juicio antes de la muletilla
modelos:
  provider: mock            # mock (sin red) | genai (AI Studio en desarrollo, Vertex AI en sesión)
  vision: gemini-3.8-flash  # un modelo por interfaz (vision, pista1, pista2, juez); falla si falta uno
  pista2: gemini-3.5-flash-lite
  juez: gemini-3.5-flash-lite
  razonamiento:             # nivel de razonamiento por interfaz (vision, pista1, pista2, juez)
  stt: mlx-small            # <backend>-<modelo>: mlx-small en el Mac, faster-base fuera de Apple Silicon; se revisa con voces reales
juez:
  similitud_umbral: 0.8     # Levenshtein normalizado; valor inicial, se calibra en el piloto
  llm_timeout_s: 2          # vale para todas las llamadas al LLM (los reintentos caben dentro del plazo); sin respuesta, el veredicto local queda para revisión
robot:
  temperatura_alerta_c: 68  # alerta al operador (nivel de aviso del driver)
  temperatura_fuente: mock  # mock por defecto; el lector de /diagnostics está probado, falta verificarlo en Orion
  diagnostics_topic: /diagnostics
```

Un `session.yaml` con el campo `condicion` no carga. Junto a estos tres archivos: `config/frases.yaml` (sección `guion`, con una frase fija por momento; sección `banco`, con varias frases por momento para el respaldo cuando el LLM falla; y sección `muletillas`, con frases cortas de espera), `config/filtros.yaml` (palabras prohibidas del filtro de tono), `config/prompts/*.yaml` (cada prompt con una versión que se registra en cada llamada) y el parámetro `semilla_frases` del nodo `game_manager`, que queda registrado en el evento `preflight`.

### Prompts

**Detección** (`vision_node`):

> Eres el sistema de visión de un robot. En la imagen puede haber algunos de estos objetos: {lista de id y descripcion\_vision}. Para cada uno responde si es visible y, si lo es, su caja como box\_2d \[ymin, xmin, ymax, xmax\] normalizada a 0–1000. Responde solo JSON: \[{"id": …, "visible": true|false, "box\_2d": \[…\]}\]. No describas personas.

**Pista 1** (vision\_node):

> Mira el objeto dentro de la caja {box\_2d}. Responde solo JSON {"rasgos": \[hasta 5 rasgos visibles: color, forma, material, partes\], "pista": frase}. "pista" es la primera pista de un juego de Veo veo para estudiantes de colegio: máximo 8 palabras, sobre la apariencia del objeto, sin decir qué objeto es, su nombre ni su letra inicial. Concuerda en género con el objeto. No describas personas.

**Pista 2** (game\_manager, sin imagen):

> Juego de Veo veo con estudiantes de colegio. El objeto escondido es {id\_elegido} y tiene estos rasgos: {rasgos}. Primera pista dada: "{pista1}". La clase ya dijo, sin acertar: {intentos\_fallidos}. Escribe la segunda pista: máximo 10 palabras, que ayude a descartar lo que dijeron, sin decir el nombre del objeto, sus sinónimos ni su letra inicial. Responde solo JSON {"pista": frase}.

**Juez** (`game_manager`, en cada intento que no sea un comando):

> Eres el juez de un juego de Veo veo entre un robot y estudiantes de colegio de 13 a 17 años. Un estudiante dijo: "{texto}". El objeto escondido es {id\_elegido}. Objetos posibles: {id: nombre y sinónimos}. Decide qué objeto nombró, si nombró alguno. Responde solo JSON {"objeto": id o null, "ambiguo": true|false, "reaccion": frase}. "ambiguo" es true si nombra más de un objeto o duda entre varios. "reaccion" es lo que dirá el robot: máximo 12 palabras, en español, cálida y natural para adolescentes. Si acertó, celebra. Si no, anima a seguir sin dar pistas: no menciones nombres, colores, formas, materiales ni letras de ningún objeto. Nunca te burles ni comentes al estudiante.

Ninguno de los prompts recibe el nombre ni la voz del estudiante; solo el texto del intento y el número de puesto queda en el registro local. El prompt de detección se versiona como deteccion-v1 y el del juez como juez-v3.

## Registro de datos

Cada evento es una línea JSON con campos comunes: `ts` (marca de tiempo ISO con milisegundos), `sesion`, `curso`, `ronda`, modo (llm o guion; la ronda de práctica lleva `practica: true`), `estado` y `tipo`. Con estos eventos se calculan todas las variables de la Actividad 3 sin cálculos manuales.

| `tipo` | Campos propios | Variable que alimenta |
| --- | --- | --- |
| `barrido_zona` | `zona`, `detectados[]`, `ms_vision`, modelo, version\_prompt | Desempeño de la visión |
| `eleccion` | `objeto`, `zona`, `visibles[]` | Control del sorteo |
| `pista_generada` | `k`, `fuente` (`ficha`, `regla` o `llm`), `texto`, `intentos_previos`, `filtrada`, `ms`, `degradado`. Las de `llm` llevan además `modelo` y `version_prompt` (la pista 2 también `respuesta_cruda` y `error`); las de `regla`, `atributo` y `descartados`. | Pistas generadas filtradas y latencia de la pista 2 (PI1) |
| `pista_dicha` | `k`, `texto` | Pistas usadas; inicio del tiempo hasta adivinar |
| `pista_vetada` | `k`, `texto_original` | Pistas generadas vetadas |
| `turno` | `seat`, `turn_id`, `sin_registro` | Orden de la lista de rotación |
| `intento` | `seat`, `texto`, `t_unmute`, `t_mute`, `stt_ms` | Intentos hasta adivinar |
| `veredicto` | `resultado`, `metodo` (`exacto`, `similitud`, `llm`, `operador`, `comando`, `timeout`), `ms_juez`, via (local o llm), turn\_id, objeto | Intentos; fallos del juez |
| `transcripcion_corregida` | `antes`, `despues` | Errores de STT |
| `revelar` | `acierto`, `motivo` (`acierto`, `9_fallos`, `rendicion`, `tiempo`), `intentos`, `pistas`, `ms_desde_pista1` | PI3: intentos, pistas y tiempo |
| `latencia` | turn\_id, plan\_id, ms\_mute\_a\_respuesta, `ms_mute_a_voz`. La emite el game\_manager con un solo reloj, el del contenedor: desde que llega el mic\_event mute hasta que el renderer reporta que el robot empezó a hablar | RNF1 |
| `control` | `cmd`, `quien` | Intervenciones del tallerista |
| ronda\_saltada | objeto (campos exactos en docs/lp/fase-4.md) | Excluir la ronda del análisis |
| alerta | mensaje (campos exactos en docs/lp/fase-4.md) | Incidentes de la sesión: objeto no visto, calibración faltante |
| juez\_llm | modelo, version\_prompt, respuesta\_cruda, ms, ambiguo, veredicto\_determinista, acuerdo | Reproducibilidad; acuerdo entre el LLM y el juez determinista |
| reaccion | texto, fuente (llm, banco, guion o regla), filtrada; las de regla llevan además atributo y sin\_registro (texto: null si el puesto es sin registro) | Variedad y calidad de las reacciones del robot |
| fin\_sesion | (solo los campos comunes) | Duración de la sesión; cierre limpio del registro |
| preflight | provider, resultado (ok, fallo u omitido), semilla\_frases, juez\_llm {ok, detalle}, vision {ok, detalle}, pista2 {ok, detalle}; las comprobaciones son llamadas reales | Estado de la conexión al iniciar; contexto para interpretar rondas degradadas |
| temperatura | max\_c, articulacion, fuente, umbral\_c, error. Uno por ronda: temperatura máxima de las articulaciones de las piernas | Estado del robot durante la sesión; alerta al operador sobre el umbral |
| muletilla | turn\_id, ms, texto, indice, semilla. Se dice una sola vez por turno, a los 2 s desde el mute sin juicio | Latencia de mute a respuesta (RNF1): cuándo hizo falta cubrir la espera |

En los turnos de puestos marcados como sin registro, el evento `intento` se guarda sin `texto` y sin audio. Se conserva solo el resultado, para no romper la secuencia de la ronda.

Todo evento producido en modo degradado lleva `degradado: true`, y los veredictos que el operador debe revisar llevan `revision: true`. Además:

- `veredicto` admite el método `determinista` (respaldo cuando el LLM no responde) y el resultado `ambiguo`.
- `reaccion` lleva `momento` y, si la frase sale del banco, `semilla`, `indice` y `motivo_filtro`.
- `juez_llm` lleva `error` y `corrige_turno` (cuando se vuelve a juzgar una transcripción corregida por el operador).
- `eleccion` lleva `metodo`: `vision`, `calibracion`, `reserva` o `practica`.
- `barrido_zona` lleva `error`.

* `ClueLLM`, la interfaz que genera la pista 2, usa el mismo límite `juez.llm_timeout_s` que el juez.
* Si la pista 2 del LLM no responde, sale de la regla del guion (`fuente: regla`) y queda `degradado: true`. Si sale filtrada o vetada, también sale de la regla, pero sin `degradado`.
* `clues_json` lleva `modelo` y `version_prompt` en cada pista. Si la visión cae en el barrido, no se llama a ClueLLM y la pista 2 sale de la regla, con degradado: true.

## Riesgos, decisiones abiertas y plan

### Riesgos técnicos

| Riesgo | Efecto | Mitigación |
| --- | --- | --- |
| El modelo no detecta un objeto (luz, distancia, ángulo) | No se puede elegir ese objeto | Objetos grandes y de colores contrastantes; prueba de visión en el montaje; objeto de reserva. Si una zona no responde, se elige con la calibración y se registra |
| Latencia de Gemini en el barrido | La ronda tarda más en arrancar | Las llamadas van en paralelo y antes del coro, con tiempo límite por zona |
| `say` no bloquea | `plan_done` llega antes de que el robot termine de hablar y se pisan las frases | say ya se envía con async: false. Confirmar en Orion; si no bloquea, estimar la duración por palabras o escuchar el evento de fin de habla de NAOqi |
| La app web del micrófono no funciona en el salón (HTTPS, certificado o red del router) | No hay turnos automáticos | Probar la app con un celular real en el router del salón (falta); respaldo con un micrófono físico en modo ceros o los botones manuales de la consola del operador |
| La cámara capta estudiantes | Riesgo de privacidad | Zonas sin estudiantes; frames solo en memoria; el prompt de detección no describe personas |
| Red del colegio | Visión, juez y reacciones en modo degradado | Verificar la conexión antes de iniciar; datos móviles como respaldo; modo degradado (juez determinista, banco de frases, pistas del catálogo) con alerta al operador y rondas marcadas |
| Imagen `amd64` bajo Rosetta en el Mac | Nodos más lentos | Los nodos son livianos y el trabajo pesado está en la nube; medirlo en la fase 4 |
| Una pista generada es falsa o regala la respuesta | Confunde a la clase o acaba la ronda sin reto | Filtro de nombres, sinónimos y letra inicial; veto del operador; respaldo con la ficha o la regla del guion; registro de cada pista para analizarla después |
| Con Gemini real, el límite de 2 s para la pista 2 se queda corto | La pista 2 cae a la regla del guion y la ronda queda degradada | En AI Studio (nivel gratuito) la mediana fue de 3,4 a 3,6 s en la pista 2 y de 4,3 a 5,7 s en el juez, con p95 de hasta 9 s y sin errores 503 ni 504; con un plazo de 2 s la mayoría de las llamadas cayeron al respaldo, y gemini-3.8-flash permite 20 llamadas al día en ese nivel. Medir de nuevo en Vertex AI antes de fijar juez.llm\_timeout\_s; la ronda queda marcada degradado: true |
| El convertidor diag de naoqi\_bringup2\_SinfonIA está apagado (converters.diag.enabled: false) | No llega /diagnostics y el evento temperatura no tiene lectura real | La lectura va detrás de una interfaz, con el mock por defecto y el lector de /diagnostics probado; encender el convertidor y verificarlo en Orion (el paso está en CLAUDE.md). El umbral por defecto es 68 °C |

### Decisiones abiertas

- [ ] **STT:** decidido: Whisper local en el Mac, como en Peña. Por defecto, mlx-small en el Mac (mediana de 101 ms y 85 % de objetos reconocidos, con voz sintética) y faster-base en el portátil Ubuntu; faster-small (\~1 s) no cabe en RNF1. Es provisional: falta repetir la medición con voces reales. Hay que ajustar la propuesta a CREA, que decía STT en la nube.
- [ ] **Micrófono:** el celular o la tableta que rota entre los estudiantes (el micrófono pasa a ser la app web). Falta probarla con un celular real en el router del salón; el modo ceros y el manual quedan como respaldo con un micrófono físico.
- [ ] **Modelo de Gemini:** versión Flash disponible en el proyecto de Vertex AI del laboratorio y su costo por sesión. Mientras no haya acceso a Vertex, se desarrolla con el proveedor mock o con AI Studio, donde ya se midieron la latencia y la cuota (ver Riesgos); los modelos actuales están en session.yaml.
- [ ] **Equipo de la sesión:** el Mac con Docker o el portátil Ubuntu del laboratorio, que corre ROS 2 sin Docker.
- [ ] **Repositorio:** decidido: paquetes nuevos `veoveo` y `veoveo_interfaces` en `ros2_naoqi_ws/src/veoveo/`, con git propio. El `behavior_renderer` de Peña se copia con una nota de origen, porque hay que modificarlo; no se hace fork.

### Plan de implementación

Cada fase termina con una prueba en Orion antes de pasar a la siguiente. Sin acceso al robot ni a Vertex, primero se adelantan las fases que no los necesitan (juego sin micrófono, consola, micrófono y registro), con un renderer falso y el proveedor mock. De las fases 1 a 3 se deja el código escrito y probado contra mocks, y su prueba queda para la primera sesión en el laboratorio.

1. **Cabeza y brazo.** `look_at` por `/nao/joint_trajectory` y `point_at` desde ROS 2. Prueba: mover la cabeza a tres poses y señalar un punto medido con cinta.
2. **Visión.** `vision_node` con Gemini sobre frames reales de la cámara frontal. Prueba: detectar los 10 objetos en el laboratorio desde las tres poses y generar sus pistas.
3. **Renderer.** Acciones nuevas y `plan_done`. Prueba: un plan con coro, pista y revelar se ejecuta sin frases pisadas.
4. **Juego sin micrófono.** `game_manager` completo, con los intentos escritos a mano con `ros2 topic pub /veoveo/asr`. Prueba: ocho rondas de punta a punta.
5. **Micrófono y STT.** `mic_client` con el micrófono real. Prueba: medir la latencia de mute a voz y la tasa de error de transcripción.
6. **Consola.** `rosbridge` y las dos vistas. Prueba: pausar, corregir un veredicto y vetar una pista en plena ronda.
7. **Registro y piloto.** `event_logger` y una sesión completa con compañeros del laboratorio, que también sirve como el piloto que pide la propuesta a CREA.
