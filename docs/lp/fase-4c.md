# Fase 4c: LLM frente a guion

## Qué resuelve

El estudio compara dos condiciones, una por bloque de rondas:

- **Guion (G):** el robot da las tres pistas de la ficha y dice una frase fija por momento.
- **LLM (L):** la pista 1 la genera un LLM a partir de la imagen del objeto, la pista 2 la genera otro LLM para descartar lo que la clase dijo sin acertar, y las reacciones salen del juez.

El juez, el cuerpo, los LED y los gestos son iguales en las dos condiciones. Esta fase implementa esa diferencia y lo que el estudio necesita medir de ella: la latencia de la pista 2 y la latencia de mute a voz. También saca el juicio y la pista 2 del callback del nodo, para que una llamada lenta no detenga el juego.

Los requisitos funcionales (RF) y no funcionales (RNF) son los de `docs/diseno.md` § Requisitos; las condiciones y las hipótesis, los de § Estudio.

| Requisito | Qué cubre esta fase |
|---|---|
| RF5 | G: las tres pistas de la ficha. L: pista 1 de la descripción del objeto, pista 2 con los intentos fallidos, pista 3 de la ficha |
| RF9 | Práctica en guion y dos bloques de 4 rondas, en el orden de `session.yaml` |
| RNF1 | Evento `latencia` en cada intento, con un solo reloj |
| RNF3 | Si la descripción o la pista 2 fallan, salen de la ficha, degradadas y con alerta |
| H4 | `pista_generada` registra `ms` de la pista 2 y las pistas filtradas o vetadas |

El contrato está en el diseño: condiciones y bloques en § Estudio y § `session.yaml`; pistas en § `vision_node` y § Prompts; frases en § Expresividad del robot; eventos en § Registro de datos; `/veoveo/plan_progress` en § Interfaces.

## Decisiones de implementación

| Decisión | Por qué |
|---|---|
| Cada ronda tiene `condicion` (G, L o P), `bloque` (0 para la práctica) y `modo` (G o L); la práctica usa el modo de `practica` | La condición es lo que registra el estudio; el modo es cómo se comporta el robot. La práctica se registra como P pero se juega en guion |
| `FsmConfig.secuencia()` arma la sesión desde `bloques`, `rondas_por_bloque` y `practica` | Invertir el orden con el siguiente grupo es cambiar `bloques` en `session.yaml` |
| La pista 2 de L es un efecto (`GenerarPista2`) con un token, y la máquina de estados espera en Pista hasta `pista2_lista` | La llamada sale de la máquina de estados; un resultado que llega tarde (salto, corrección) trae un token viejo y se ignora |
| A ClueLLM le llegan los intentos fallidos de la ronda sin los de puestos sin registro | Esos intentos no se guardan; tampoco salen de la máquina |
| ClueLLM usa el mismo tiempo límite que el juez (`juez.llm_timeout_s`) | El diseño no fija uno propio; la pista 2 también está en la ruta en que la clase espera |
| Si la visión no describe el objeto, las tres pistas salen de la ficha, incluida la pista 2 | Sin rasgos del objeto, ClueLLM no tiene de qué hablar |
| `FiltroPistas` rechaza nombres, sinónimos y la letra inicial de cualquier objeto; los colores y formas sí pasan | Una pista puede describir la apariencia, pero no dar la respuesta |
| En G, la frase del juez se ignora y se dice la del guion; en L, coro, anuncio, pensando y timeout salen del banco | El juez es el mismo en G y L; lo que cambia es lo que el robot dice |
| Los prompts viven en `config/prompts/*.yaml` con versión; `juez_llm` y `pista_generada` registran modelo y versión | Una sesión es reproducible sin leer el código |
| La latencia se mide en dos tiempos desde el `mute`: `ms_mute_a_voz` (primera voz, normalmente "pensando") y `ms_mute_a_respuesta` (primer plan después del juicio) | El diseño pide la primera; la segunda dice cuánto espera la clase la respuesta real |
| El juicio y la pista 2 corren como una cola de trabajos en un callback group propio de un `MultiThreadedExecutor`, fuera del lock; toda entrada a la máquina de estados va bajo un lock reentrante | El tick, los `plan_done` y los comandos siguen corriendo mientras el LLM responde |
| La máquina de estados separa `asr_recibida` (emite `Juzgar`) de `juicio_listo`; `asr()` síncrono queda para tests | Mantiene la máquina de estados pura y de un solo hilo lógico |
| En pausa, `Juzgar` y `GenerarPista2` salen de inmediato; solo los planes esperan | El trabajo de fondo no depende de la pausa |

### Eventos propios de esta fase

| `tipo` | Campos propios |
|---|---|
| (todos) | `bloque` entre los campos comunes |
| `pista_generada` | `k`, `fuente` (`llm` o `ficha`), `texto` (lo generado, aunque se haya filtrado), `intentos_previos`, `filtrada`, `ms`, `degradado`; en las del LLM, `modelo`, `version_prompt` y, en la pista 2, `respuesta_cruda` y `error` |
| `reaccion` | `fuente` también puede ser `guion` |
| `latencia` | `turn_id`, `plan_id`, `ms_mute_a_voz`, `ms_mute_a_respuesta` |

## Recorrido por el código

### La sesión en bloques

<<<veoveo/veoveo/core/fsm.py#secuencia>>>

### Las pistas

Al elegir el objeto, G prepara las pistas de inmediato y L pide antes la descripción. Las pistas se arman así:

<<<veoveo/veoveo/core/fsm.py#preparar-pistas>>>

La pista 1 del LLM pasa por el filtro de pistas:

<<<veoveo/veoveo/core/reacciones.py#filtro-pistas>>>

En L, al agotar los intentos de la pista 1, se pide la pista 2 y la ronda espera su resultado:

<<<veoveo/veoveo/core/fsm.py#pista2>>>

La interfaz de ClueLLM es solo texto:

<<<veoveo/veoveo/core/clue_llm.py#clue-llm>>>

Y el generador la llama con tiempo límite; nunca lanza:

<<<veoveo/veoveo/core/clue_llm.py#generador-pista2>>>

### Las frases

<<<veoveo/veoveo/core/reacciones.py#reacciones-para>>>

### La latencia

<<<veoveo/veoveo/core/latencia.py#latencia>>>

### El juicio fuera del callback

La máquina de estados recibe la transcripción, pide `Juzgar` y aplica el veredicto cuando llega:

<<<veoveo/veoveo/core/fsm.py#asr>>>

El nodo corre ese trabajo en un callback group propio:

<<<veoveo/veoveo/nodes/game_manager.py#gm-hilos>>>

<<<veoveo/veoveo/nodes/game_manager.py#gm-trabajos>>>

## Cómo se prueba

`make test` corre los tests de `pytest` en el host. Los que cubren esta fase:

| Archivo | Qué cubre |
|---|---|
| `test_fsm.py` | Secuencia de bloques y campo `bloque`; pistas de G; pista 1 de L, filtrada por nombre o letra; pista 2 con los intentos fallidos (sin puestos sin registro), caída o tardía; frases de guion y de L; juicio diferido, tardío y en pausa |
| `test_clue_llm.py` | Mock, fallas, tiempo límite del generador y filtro de pistas |
| `test_reacciones.py` | Guion fijo (completo, una frase por momento) y que guion y banco pasen el filtro |
| `test_prompts.py` | Los tres prompts con versión y el texto del diseño |
| `test_latencia.py` | Los dos tiempos, sin `mute` no hay latencia, la respuesta es el primer plan después del juicio |
| `test_expresividad.py` | Para las mismas rondas, los planes de G y L son idénticos si se ignora el texto de `say`, y nunca miran ni señalan el objeto antes de Revelar |

El test de expresividad G/L falla si una acción depende de la condición: con un gesto que solo acompaña a las pistas del LLM, el test lo detecta.

La **prueba de cierre** (`make cierre-fase4`, y `make cierre-fase7a` sobre el archivo del logger) juega una sesión completa G → L:

<<<scripts/cierre_fase4.py#guion>>>

Además de lo de las fases anteriores, verifica:

- Condición y bloque de cada ronda; en G, pistas de ficha y frases de guion; en L, pistas y reacciones del LLM.
- La pista 1 filtrada y la pista 2 del LLM con los intentos fallidos y su `ms`.
- La pista 2 de la ficha con ClueLLM caído; la visión caída.
- Una `latencia` y una frase de "pensando" por cada intento con `mute`.
- Que el estado se siga publicando mientras el juez lento espera. Con un juicio bloqueante a propósito no se publica ningún estado y la prueba falla.

La prueba pasa con distintas semillas, y falla si se altera el JSONL en una pista, una reacción, un bloque o una latencia. El arnés manda la transcripción cuando el robot ya empezó a "pensar", como el `mic_client` real, que transcribe después del `mute`.

**Lo que no cubre:**

- Gemini real: la calidad de las pistas y su latencia se miden con el proveedor `genai` (fase 2).
- La latencia real del robot: `fake_renderer` estima cuándo empieza a hablar.
- Un `asr` que llegue antes que su `mute`: la máquina de estados ignora ese `mute` (no hay frase de "pensando"); la latencia se mide igual.

## Estado

**Funciona:** la sesión de estudio completa sin robot ni red: práctica, bloque de guion y bloque LLM con sus pistas, frases, fallas inyectadas y latencia, sin bloquear el nodo.

**Falta:**

- Proveedor `genai`: descripción y pista 1 en el `vision_node`, juez y ClueLLM con Gemini (fase 2).
- Renderer real con `plan_progress` (fase 3).

**Riesgos abiertos:**

- Con Gemini real, 2 s para la pista 2 pueden quedarse cortos y degradar el bloque L.
- La pista 1 y la pista 2 del LLM pueden ser falsas aunque pasen el filtro; el veto del operador es el respaldo (H4).
