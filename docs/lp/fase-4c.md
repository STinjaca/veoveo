# Fase 4c: pistas del LLM, guion inteligente y modo de la sesión

## Qué resuelve

El estudio es de factibilidad, con un solo sistema: el del LLM. La pista 1 la genera un LLM a partir de la imagen del objeto, la pista 2 la genera otro LLM con los intentos fallidos y las reacciones salen del juez. La pista 3 (letra inicial) sale de la ficha.

Cuando el LLM o la visión fallan, el sistema no se detiene: cae a un respaldo determinista. La pista 1 sale de la ficha (el color), la pista 2 del **guion inteligente** (el atributo de la ficha que más descarta lo que la clase ya dijo), las reacciones del banco de frases y el veredicto del juez determinista. Todo lo que sale del respaldo por una falla lleva `degradado: true`: el estudio lo reporta como incidente de viabilidad, no como una condición.

El mismo guion inteligente sirve para desarrollar sin red ni Vertex AI: con `modo: guion` genera todas las frases, incluida la reacción a un fallo con lo que el objeto nombrado comparte con el escondido. Ese modo no forma parte del estudio.

Esta fase implementa las pistas, el respaldo y el modo, y lo que el estudio necesita medir: la latencia de la pista 2 y la de mute a voz. También saca el juicio y la pista 2 del callback del nodo, para que una llamada lenta no detenga el juego.

Los requisitos funcionales (RF) y no funcionales (RNF) son los de `docs/diseno.md` § Requisitos; las preguntas de investigación (PI) y los criterios de viabilidad, los de § Estudio.

| Requisito | Qué cubre esta fase |
|---|---|
| RF4, RF5 | Pista 1 de la descripción del objeto, pista 2 con los intentos fallidos y pista 3 de la ficha; si el LLM falla, ficha y regla del guion |
| RF9 | Práctica y 8 rondas en el modo de la sesión (`modo` en `session.yaml`); `guion` solo para desarrollo |
| RNF1 | Evento `latencia` en cada intento, con un solo reloj |
| RNF3 | Sin descripción del objeto, la pista 1 sale de la ficha; sin pista 2 del LLM, sale de la regla; las dos quedan degradadas y con alerta |
| PI1 | `pista_generada` registra el `ms` de la pista 2 y las pistas filtradas o vetadas; `degradado` marca las rondas que no corrieron completas con el LLM |

El contrato está en el diseño: estudio en § Estudio; modo en § `session.yaml`; guion inteligente en § `game_manager`; atributos y validación en § `catalog.yaml`; pistas en § `vision_node` y § Prompts; frases en § Expresividad del robot; eventos en § Registro de datos; `/veoveo/plan_progress` en § Interfaces.

## Decisiones de implementación

| Decisión | Por qué |
|---|---|
| `modo` y `curso` son de la sesión (`FsmConfig`), no de la ronda; la ronda solo sabe si es la práctica | El modo no cambia dentro de una sesión: la práctica se juega en el mismo modo. El evento lleva `practica: true` solo en la práctica, como pide el diseño |
| `modo` es `llm` por defecto; un `session.yaml` con la clave `condicion` no carga | Una configuración vieja no corre en silencio con otro comportamiento |
| `curso` se valida como un código corto (letras, números, `-` y `_`) | Un nombre con espacios no pasa: el registro nunca lleva nombres de cursos |
| El catálogo compara atributos con `lema`: normaliza y cambia la -a final por -o | "roja" y "rojo", o "redonda" y "redondo", son el mismo atributo en la regla de colores, la plantilla y la pista 2 |
| La plantilla usa el valor de la ficha del objeto **nombrado**, ya concordado con su nombre | La concordancia de género sale del catálogo, sin reglas gramaticales en el código |
| Si comparten varios atributos, la plantilla dice uno, en el orden color, forma, material | Una frase corta. El uso no entra en la plantilla, como fija el diseño |
| La pista 2 se arma al llegar a ella, no al elegir el objeto | Depende de lo que la clase dijo durante la pista 1 |
| "Ya dichos" son los objetos que el juez identificó en los fallos, sin los de puestos sin registro | La regla parte de la misma información que recibe ClueLLM |
| La pista 2 de uso se dice "Es para jugar." y, si el uso empieza con "se", tal cual ("Se come.") | Así el catálogo guarda el uso como se dice |
| En modo llm, la pista 2 caída, filtrada o vetada se reemplaza por la regla del guion | Es el mejor respaldo sin red. Solo la caída queda `degradado`: filtrar o vetar es el sistema funcionando |
| Sin descripción del objeto (visión caída) no se llama a ClueLLM: la pista 2 sale directo de la regla, `degradado` | ClueLLM necesita los rasgos de la imagen; sin ellos, la llamada no tiene con qué trabajar |
| La plantilla de un puesto sin registro se dice, pero el evento `reaccion` se guarda sin texto | La frase repite el objeto que dijo el estudiante |
| La pista 2 del LLM es un efecto (`GenerarPista2`) con un token, y la máquina de estados espera en Pista hasta `pista2_lista` | La llamada sale de la máquina de estados. Un resultado que llega tarde (salto, corrección) trae un token viejo y se ignora |
| ClueLLM usa el mismo tiempo límite que el juez (`juez.llm_timeout_s`) | El diseño no fija uno propio, y la pista 2 también está en la ruta en que la clase espera |
| `FiltroPistas` rechaza nombres, sinónimos y la letra inicial de cualquier objeto; los colores y las formas sí pasan | Una pista puede describir la apariencia, pero no dar la respuesta |
| Los prompts viven en `config/prompts/*.yaml` con versión; `juez_llm` y `pista_generada` registran modelo y versión | Una sesión se puede reproducir sin leer el código |
| La latencia se mide en dos tiempos desde el `mute`: `ms_mute_a_voz` (primera voz, normalmente "pensando") y `ms_mute_a_respuesta` (primer plan después del juicio) | El diseño pide la primera; la segunda dice cuánto espera la clase la respuesta real |
| El juicio y la pista 2 corren como una cola de trabajos en un callback group propio de un `MultiThreadedExecutor`, fuera del lock; toda entrada a la máquina de estados va bajo un lock reentrante | El tick, los `plan_done` y los comandos siguen corriendo mientras el LLM responde |
| La máquina de estados separa `asr_recibida` (emite `Juzgar`) de `juicio_listo`; `asr()` síncrono queda para tests | La máquina de estados sigue pura y con un solo hilo lógico |
| En pausa, `Juzgar` y `GenerarPista2` salen de inmediato; solo los planes esperan | El trabajo de fondo no depende de la pausa |

### Eventos propios de esta fase

| `tipo` | Campos propios |
|---|---|
| (todos) | `curso` y `modo` entre los campos comunes; `practica: true` en la ronda de práctica |
| `pista_generada` | `k`, `fuente` (`ficha`, `regla` o `llm`), `texto` (lo generado por el LLM aunque se haya filtrado), `intentos_previos`, `filtrada`, `ms`, `degradado`. Por regla: `atributo` y `descartados` (ids). Del LLM: `modelo`, `version_prompt` y, en la pista 2, `respuesta_cruda` y `error` |
| `reaccion` | `fuente`: `llm` o `banco` en modo llm; `guion` o `regla` en modo guion. Por regla: `atributo` y `sin_registro` (con `texto` null si es `true`) |
| `latencia` | `turn_id`, `plan_id`, `ms_mute_a_voz`, `ms_mute_a_respuesta` |

## Recorrido por el código

### La sesión

`session.yaml` define el modo, el curso y el número de rondas (`rondas: 8`, un entero mayor o igual a 1; si no, la configuración no carga). La sesión es la práctica más esas rondas, todas en el modo de la sesión:

<<<veoveo/veoveo/core/fsm.py#secuencia>>>

### Las pistas

Al elegir el objeto, en modo llm la máquina de estados pide la descripción al `vision_node`; en modo guion, o si la elección fue por calibración porque la visión cayó, prepara las pistas 1 y 3 de la ficha de inmediato. La pista 1 del LLM pasa por el filtro:

<<<veoveo/veoveo/core/fsm.py#preparar-pistas>>>

<<<veoveo/veoveo/core/reacciones.py#filtro-pistas>>>

Al agotar los intentos de la pista 1, si hay descripción del objeto se pide la pista 2 a ClueLLM; si no, sale de la regla (la decisión está en `_aplicar`, capítulo de la fase 4). La ronda espera la pista 2 del LLM; si no llega o el filtro la rechaza, se usa la regla:

<<<veoveo/veoveo/core/fsm.py#pista2>>>

La interfaz de ClueLLM es solo texto:

<<<veoveo/veoveo/core/clue_llm.py#clue-llm>>>

Y el generador la llama con tiempo límite; nunca lanza:

<<<veoveo/veoveo/core/clue_llm.py#generador-pista2>>>

### El guion inteligente

`core/guion.py` es Python puro y no toca la red. Su pista 2 cuenta, para cada atributo del escondido, cuántos de los objetos ya dichos descarta, y se queda con el que más descarta. Es el respaldo de la pista 2 en modo llm:

<<<veoveo/veoveo/core/fsm.py#pista2-regla>>>

<<<veoveo/veoveo/core/guion.py#guion-pista2>>>

Para comparar atributos entre objetos se ignora el género:

<<<veoveo/veoveo/core/text.py#lema>>>

En modo guion, la reacción a un fallo solo menciona lo que el objeto nombrado comparte con el escondido. Por eso nunca regala un atributo del escondido:

<<<veoveo/veoveo/core/guion.py#guion-fallo>>>

La máquina de estados elige la frase según el modo. En modo llm, la del juez filtrada o el banco; en modo guion, un fallo que comparte algo usa la plantilla y los demás momentos la frase fija:

<<<veoveo/veoveo/core/fsm.py#reaccion>>>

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
| `test_guion.py` | Plantilla concordada con el objeto nombrado; sin nada en común, frase fija; para todo par de objetos del kit, la frase nunca menciona un atributo del escondido que no comparta; pista 2 por descarte, empates en el orden forma, material, uso, objetos repetidos, y una ronda en modo guion de punta a punta; puesto sin registro |
| `test_catalog.py` | Colores compartidos por 2 o 3 objetos de juego, sin importar el género, sin contar reserva ni práctica |
| `test_fsm.py` | Modo y curso por sesión (`llm` por defecto, `condicion` rechazada), práctica marcada en los dos modos; pista 1 del LLM filtrada por nombre o letra; pista 2 del LLM con los intentos fallidos, caída, filtrada, vetada o tardía; en modo llm sin visión ni LLM, la ronda entera con el respaldo y `degradado: true`; juicio diferido, tardío y en pausa |
| `test_clue_llm.py` | Mock, fallas (también la pista con la letra inicial), tiempo límite del generador y filtro de pistas |
| `test_reacciones.py` | Guion fijo (una frase por momento) y que guion y banco pasen el filtro |
| `test_prompts.py` | Los tres prompts, con versión y el texto del diseño |
| `test_latencia.py` | Los dos tiempos; sin `mute` no hay latencia; la respuesta es el primer plan después del juicio |
| `test_expresividad.py` | Para las mismas rondas, los planes en modo llm y en modo guion son idénticos si se ignora el texto de `say`, y nunca miran ni señalan el objeto antes de Revelar. En modo guion sale la plantilla |

La **prueba de cierre** (`make cierre-fase4`; `make cierre-fase7a` sobre los archivos del logger) juega una sesión completa en cada modo. El guion de las dos sesiones está en el capítulo de la fase 4. Para esta fase verifica:

- Un solo modo y un curso por sesión, ningún evento con `condicion`, y `practica: true` solo en la ronda 0.
- En modo llm: pista 1 del LLM, también en la práctica; pista 1 filtrada; pista 2 del LLM con los intentos fallidos y su `ms`; ClueLLM caído y pista 2 filtrada, las dos con la regla; visión caída con la pista 1 de la ficha; veto de la pista 1; ninguna frase de guion ni de regla.
- En modo guion: pistas 1 y 3 de la ficha y 2 por regla; un fallo con la plantilla y otro con la frase fija; la pista 2 que nombra objetos coincide con la que calcula `GuionInteligente`.
- Una `latencia` y una frase de "pensando" por cada intento con `mute`.
- Que el estado siga publicándose mientras el juez lento espera. Con un juicio bloqueante a propósito no se publica ningún estado y la prueba falla.
- Que las reacciones de puestos sin registro no guarden texto.

La prueba pasa con distintas semillas, y falla si se altera el JSONL en una pista, una reacción, el curso, la práctica o una latencia. El arnés manda la transcripción cuando el robot ya empezó a "pensar", como el `mic_client` real, que transcribe después del `mute`.

**Lo que no cubre:**

- Gemini real: estos tests usan el mock de ClueLLM. La calidad de las pistas con Gemini y su latencia se miden con `make probar-gemini` (`docs/lp/fase-2.md`).
- La latencia real del robot: `fake_renderer` estima cuándo empieza a hablar.
- Un `asr` que llegue antes que su `mute`: la máquina de estados ignora ese `mute` (no hay frase de "pensando"); la latencia se mide igual.

## Estado

**Funciona:** sesiones completas en modo llm, con el proveedor mock y sin robot ni red: pistas y frases del LLM, respaldo con fallas inyectadas, latencia y juicio sin bloquear el nodo. El modo guion juega igual sin LLM, para desarrollo.

**Falta:**

- Medir `plan_progress` con el `behavior_renderer` en Orion (`docs/lp/fase-3.md` § Estado).

**Riesgos abiertos:**

- Con Gemini real, 2 s para la pista 2 pueden quedarse cortos y degradar muchas rondas (criterio de viabilidad: al menos 80 % sin modo degradado).
- La pista 1 y la pista 2 del LLM pueden ser falsas aunque pasen el filtro. El veto del operador es el respaldo, y cada veto cuenta contra el criterio de pistas vetadas o filtradas.
- En modo guion, la plantilla dice el objeto nombrado tal como está en el catálogo ("La pelota…") aunque el estudiante haya usado un sinónimo ("el balón"). Es una limitación aceptada de un modo que no entra al estudio.
