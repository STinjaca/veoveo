# Veo veo con NAO V6

Juego "Veo veo" para un salón de clase con el robot NAO V6 (Orion), en el grupo Imagine (Uniandes). Sirve a un **estudio de factibilidad y descriptivo con un solo sistema, el del LLM**, sin condición de comparación: el robot genera la pista 1 a partir de la imagen, la pista 2 a partir de los intentos fallidos y las reacciones con el juez. Se mide si el sistema aguanta un salón real, cómo lo percibe la clase y qué falla (`docs/diseno.md` § Estudio). Cuando el LLM o la visión fallan, el sistema cae a un respaldo determinista (pista 1 de la ficha, pista 2 por la regla del guion inteligente, reacciones del banco y juez determinista) y esas rondas quedan `degradado: true`: son incidentes de viabilidad, no una condición. El protocolo del juego es **fijo y determinista**: no hay un agente LLM libre.

> ⚠️ **ESTE REPO ES PÚBLICO.** Todo lo que se commitea lo puede leer cualquiera, y queda para siempre en el historial aunque después se borre. Antes de cada commit revisa `git diff --staged` contra la lista "Nunca al repo" de la sección Git. Si algo sensible llega a un commit, **no basta con borrarlo**: hay que avisar a Santiago, rotar la credencial y reescribir el historial.

**El diseño es la fuente de verdad** y vive en el doc "Diseño del sistema: Veo veo con NAO V6": https://claude.ai/artifact/7rDeWsHSoDf9xQ9Y1xkkFm. Si este archivo y el diseño se contradicen, manda el diseño. Avísame cuando encuentres una contradicción.

- Léelo al empezar cada tarea y otra vez antes de cada merge.
- No lo edites: repórtale a Santiago los cambios a llevar al diseño, y él los aplica.
- `docs/diseno.md` es una foto versionada del doc. Antes de cada merge se regenera desde el doc (exportación a Markdown) y se commitea aparte con `docs(diseno): …`.

## Stack

- Mac (Apple Silicon) → Docker (imagen amd64 bajo Rosetta) → ROS 2 Jazzy → `naoqi_bringup2_SinfonIA` → NAOqi en Orion. Los tópicos del robot están bajo `/nao`.
- Python, paquetes `ament_python`.
- Nube: Gemini (SDK `google-genai`, versión fija en `veoveo/requirements-genai.txt`), por AI Studio en desarrollo y por Vertex AI en sesión. Se usa para la visión en el barrido, la descripción del objeto y la pista 1 (en Elección), el juez de intentos, la pista 2 y las reacciones del robot, con un modelo por interfaz en `session.yaml`.
- STT: Whisper **local en el Mac**, fuera de Docker.
- Host ↔ ROS 2: `rosbridge_server` en Docker; `roslibpy` (mic_client) y `roslibjs` (consola) en el host.
- Código base que se reutiliza:
  - Peña (2026): `behavior_renderer`, `context_node` y la función `transcribe` de `speech_2_text_node`.
  - Murillo (2026): el uso de Gemini por Vertex AI y el patrón de componente Python dentro de un nodo. Su cliente no se reutiliza: el cliente es el SDK `google-genai`, con las credenciales de sus variables de entorno.
- Rutas en esta máquina:
  - Raíz: `~/dev/proyectos/robotica-social`. Se monta en el contenedor como `/workspace` (`Dockerfile` y `docker-compose.yml` en la raíz).
  - Workspace ROS 2: `ros2_naoqi_ws/` (`/workspace/ros2_naoqi_ws` dentro de Docker). Ya trae `naoqi_bringup2_sinfonIA`, `naoqi_driver2`, `naoqi_speech`, `naoqi_perception`, `naoqi_manipulation`, `naoqi_interface`, `audio_common`, etc. (ver `sinfonia.repos`).
  - Este repo: `ros2_naoqi_ws/src/veoveo/`, con su propio git.
  - Repos de Peña y Murillo, clonados en `~/dev/proyectos/robotica-social/refs/`. Son solo referencia de lectura y tienen `COLCON_IGNORE`:
    - Peña (2026): `refs/ArquitecturaEmocionalNAO`, https://github.com/juanppjaime/ArquitecturaEmocionalNAO
    - Murillo (2026): `refs/PersonalAgentNAO`, https://github.com/nicolas23589/PersonalAgentNAO. Es un fork del de Peña, con trabajo significativamente distinto.
  - Bringup: `make bringup` (`veoveo/launch/bringup.launch.py`: `naoqi_full_bringup.launch.py` sin cambios más el guardián que relanza `naoqi_driver` si queda mudo tras un corte, dentro del proyecto `veoveo`, con `NAO_IP` de `.env`; `DIAG=on` enciende `/diagnostics`; `GUARDIAN=off` lo quita). Se compila una vez con `make sinfonia-build` y se verifica con `make bringup-check`. Guía en `docs/bringup.md`.
  - No tocar: `double3_ros2_bringup2/` es del robot Double 3, otro proyecto. Tampoco `build/`, `install/` ni `log/`.

## Arquitectura

| Componente | Dónde | Origen | Responsabilidad |
|---|---|---|---|
| `mic_client` | Mac | `transcribe` de Peña | Sirve la app del micrófono (`host/console/mic.html`) por HTTPS; recibe el audio entre presionar y soltar (o lo graba de un micrófono físico, como respaldo), transcribe con Whisper y publica `/veoveo/asr` |
| Consola web | Mac (navegador) | Patrón Web Remote Controller de SinfonIA | Vista del tallerista y vista del operador |
| `rosbridge_server` | Docker | Stack SinfonIA | Puente WebSocket en el puerto 9090 |
| `game_manager` | Docker | **Nuevo** | Máquina de estados, catálogo, rotación, modo, juez y temporizadores |
| `vision_node` | Docker | `context_node` de Peña | Detección en conjunto cerrado; descripción del objeto y pista 1 |
| `behavior_renderer` | Docker | Peña, ampliado | Ejecuta el plan JSON; agrega `look_at`, `wait` y `plan_done` |
| `event_logger` | Docker | **Nuevo** | Escribe JSONL por sesión en `logs/<sesion>.jsonl`, con flush por línea |

### Interfaces (todo bajo `/veoveo`)

Los tópicos llevan JSON dentro de `std_msgs/String`, igual que en Peña. La única interfaz propia es el servicio `veoveo_interfaces/Detect`.

| Nombre | Tipo | De → a | Contenido |
|---|---|---|---|
| `/veoveo/turn` | tópico | gm → mic | `{turn_id, seat, hints[], sin_registro}`; en modo nombres también `nombre` (solo para mostrarlo en el celular; `seat` es el id del participante) |
| `/veoveo/asr` | tópico | mic → gm | `{turn_id, seat, text, t_unmute, t_mute, stt_ms}` |
| `/veoveo/detect` | servicio `Detect` | gm → vision | req: `zone, catalog_ids[], target_id` (vacío = solo detectar); resp: `ok, detections_json, clues_json, error` |
| `/veoveo/plan` | tópico | gm → renderer | `{meta:{plan_id}, actions:[…]}` |
| `/veoveo/plan_done` | tópico | renderer → gm | `{plan_id, ok, ms, says, say_fallidos, say_error}`; con say fallidos el gm alerta, pone `voz` en `/veoveo/state` y puede pausar (`robot.pausa_tras_planes_sin_voz`) |
| `/veoveo/control` | tópico | consola → gm | `{cmd, args}`: start (`args: {turnos: puestos\|nombres, participantes: [{nombre, pronunciacion?, sin_registro?}]}`; sin args, puestos), participantes (`{accion: agregar\|editar\|quitar, id?, nombre?, pronunciacion?, sin_registro?, ausente?}`, modo nombres), nueva_sesion (solo en Fin de sesión: vuelve a Inicio con id `<sesion>-<n>`, sin reiniciar el game_manager), pause, resume, repeat, skip, end, fix_transcript, fix_verdict, veto_clue, no_record; y de la cámara (no entran a la FSM): `mirar_zona` y `probar_deteccion`, con `args.zona` |
| `/veoveo/state` | tópico, QoS transient local | gm → consola | `sesion` (id actual), estado, ronda, modo, k, intentos y puesto actual; `camara` (`consola.camara`); `turnos` (`puestos` o `nombres`) y, en modo nombres, `nombre`, `vuelta` y `participantes[]` (`{id, nombre, pronunciacion, sin_registro, ausente, participo, actual}`); `precarga` solo en Inicio; `pausa_sistema` (`robot` o `sin_voz` si la pausa la puso el sistema), `robot_caido_s`, `robot_revisar` y `llm` (`{abierto, desde_s, error}` del disyuntor). Los nombres solo viajan aquí, en `/veoveo/control` y en `/veoveo/turn`: nunca en `/veoveo/events` |
| `/veoveo/events` | tópico | todos → logger | Un evento por mensaje |
| `/veoveo/barrido` | tópico, QoS transient local (3) | vision → consola del operador | `{zona, jpeg_b64, ancho, alto, detecciones:[{id, box_2d}], error, ts}`: miniatura de la última detección de cada zona |
| `/veoveo/camara_cmd` | tópico | consola del operador → vision | `{vista: true\|false}`; la consola lo renueva cada 15 s |
| `/veoveo/camara_vista` | tópico | vision → consola del operador | `{activa, jpeg_b64, ancho, alto, restante_s, motivo, ts}`: cámara en vivo a `consola.vista_fps`; se apaga sola (`motivo`: `sin_renovar`, `maximo`, `apagada`) |
| `/veoveo/camara_resp` | tópico | gm → consola del operador | `{cmd, zona, ok, motivo, ts, ms?, detectados?}`: resultado o rechazo de `mirar_zona` y `probar_deteccion` |
| `/veoveo/registro` | tópico, QoS transient local | logger → gm | `{ok, error, perdidos}` al arrancar y cuando cambia; el gm lo pone en `/veoveo/state` (`registro`) y alerta al operador |
| `/veoveo/robot` | tópico, QoS transient local | renderer → gm | `{ok, faltan[], detalle}` cuando cambia la salud de las interfaces de `/nao`, NAOqi deja de responder a la sonda `/nao/get_volume` (`faltan` incluye `NAOqi`) o `/nao/joint_states` deja de llegar (el driver quedó mudo; `faltan` incluye `/nao/joint_states`) (`renderer.yaml` › `salud`); el gm lo pone en `/veoveo/state` (`robot`), alerta al operador y, si falta algo de `robot.pausar_si_falta`, pausa la sesión y la reanuda sola cuando el robot vuelve |

### Estados de la ronda (game_manager)

Barrido → Elección → Coro → Pista k → Espera intento → Juicio → (Espera intento | Pista k+1 | Revelar) → Retiro → (Barrido | Fin de sesión).

Reglas:
- Hay hasta 3 pistas y 3 intentos por pista.
- La ronda termina con acierto, con "nos rendimos", con 9 fallos o a los 3,5 min. El reloj arranca en la Pista 1 y se detiene en pausa.
- Si no hay unmute en 30 s, cuenta como intento fallido.

### Juez (módulo Python dentro de game_manager, no es un nodo)

El juez es **híbrido**, con la comparación local como respaldo del LLM:

1. Normaliza: minúsculas, sin tildes, sin muletillas.
2. Si dicen "nos rendimos" o una variante, pasa a Revelar sin llamar al LLM.
3. Comparación local: coincidencia exacta contra **todo** el catálogo (nombres y sinónimos) y similitud de cadenas (Levenshtein normalizado, con el umbral en la configuración). Si hay **un solo** candidato y el intento no tiene negaciones ("no", "ni", "tampoco"), decide ella (`via: local`) y la reacción sale del banco.
4. Si no hay candidato, hay varios o hay una negación, decide Gemini (`via: llm`), con temperatura 0 y salida JSON `{objeto, ambiguo, reaccion}` restringida a los ids del catálogo. Si falla o no responde dentro de `juez.llm_timeout_s`, decide la comparación local: el veredicto queda degradado y para revisión del operador, y la reacción sale del banco de frases. Con una negación, el respaldo decide solo con el tramo afirmado ("no es X, es Y" → Y), para revisión; sin él, es fallo, nunca acierto. El prompt del juez (`juez-v5`) cuenta solo el objeto afirmado, y si después de descartar duda entre dos o más, es ambiguo.
5. Si el LLM marca el intento como ambiguo, se le pide al mismo puesto que repita.
6. Los puestos sin registro nunca llegan al LLM: si la comparación local no decide, el intento es fallo con `revision: true`; con una negación decide el tramo afirmado, también para revisión.
7. Las reacciones del LLM pasan además por el filtro de tono (`config/filtros.yaml` y los filtros de seguridad del proveedor); si se activa, la frase sale del banco con `motivo_filtro: tono`.

## Reglas que no se rompen

- **Cero llamadas a visión durante pistas e intentos (RNF2).** Toda la visión ocurre en Barrido y Elección.
- Menos de 3 s desde el mute hasta que el robot empieza a hablar (RNF1). No agregar saltos de mensajería en la ruta crítica.
- Sin red, el juego sigue (RNF3): pistas de la ficha o de la regla del guion, juez determinista (exacto + similitud) y reacciones del banco, con los eventos marcados `degradado`. Whisper no depende de la red.
- Los frames **nunca** se escriben a disco. Solo se guardan las detecciones. Las imágenes de la consola (`/veoveo/barrido`, `/veoveo/camara_vista`) van solo a la vista del operador, en memoria; el `event_logger` no se suscribe a ellas. El audio se guarda solo con consentimiento. Los prompts no describen personas.
- El robot no camina: está en Stand y solo mueve cabeza y brazos.
- Debe funcionar en el Mac (Docker) y en el portátil Ubuntu del laboratorio sin cambiar código (RNF6). Nada de rutas absolutas ni supuestos de macOS dentro del contenedor.
- Todo lo que cambia entre sesiones va en `catalog.yaml`, `calibration.yaml`, `session.yaml` y los prompts. No va en el código.
- Las pistas generadas pasan por un filtro: si contienen un nombre, un sinónimo o la letra inicial de un objeto del catálogo, se descartan, se usa la ficha o la regla (la ficha para la pista 1, la regla del guion para la pista 2) y se registra.

## Convenciones de código

- **Separar la lógica de ROS.** `veoveo/core/` es Python puro (FSM, juez, catálogo, plantillas de planes) y se prueba con `pytest` sin ROS. Los nodos son wrappers delgados.
- La FSM recibe el tiempo inyectado (un reloj falso en los tests) para probar timeouts sin `sleep`.
- Cada evento se emite con los campos comunes `ts, sesion, curso, ronda, modo, estado, tipo`. Los tipos están en `docs/diseno.md` § Registro de datos.
- Credenciales de Gemini solo por variables de entorno, en `.env` (ver `.env.example` y `docs/gcp.md`). Nunca en el repo, en logs ni en eventos: los errores pasan por `sanear`.
- Los modelos de Gemini son configuración, no código: `modelos.vision`, `modelos.pista1`, `modelos.pista2` y `modelos.juez`, más `modelos.razonamiento.<interfaz>` (thinking level).
- **Proveedores intercambiables.** `core/` define tres interfaces: `VisionProvider` (detect, clues), `JudgeLLM` (resolve) y `ClueLLM` (generar, la pista 2). `config/session.yaml` elige la implementación con `provider: mock | genai | openai`:
  - `mock`: detecciones y pistas desde `config/mock_vision.yaml`; el juez LLM decide con el juez determinista y reacciona con el banco, y ClueLLM arma la pista 2 con un rasgo que la pista 1 no usó. Todos aceptan fallas inyectadas (es el modo sin red, RNF3).
  - `genai` (`core/genai_provider.py`): SDK `google-genai`. El backend sale del entorno: AI Studio con `GOOGLE_API_KEY` en desarrollo, o Vertex AI con `GOOGLE_GENAI_USE_ENTERPRISE=true`, `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION` y ADC en sesión. Cada llamada pide JSON con esquema, temperatura 0 y el plazo `juez.llm_timeout_s`; los 503 y 504 se reintentan dentro de ese plazo, y un 429 pasa al modelo de `modelos.respaldo` (en cadena, sin repetir; la cuota de AI Studio es por modelo) antes de caer al respaldo determinista. Con `modelos.disyuntor.fallas` fallas de conexión seguidas, el disyuntor (`core/disyuntor.py`) deja de llamar al LLM y el respaldo decide sin esperar el plazo; cada `reintentar_s` una llamada mínima en segundo plano prueba la conexión y, si responde, el juego vuelve solo al LLM.
  - `openai` (`core/openai_compat.py`): cualquier backend OpenAI-compatible (Ollama, Docker Model Runner, LM Studio, vLLM) en `modelos.base_url` o `VEOVEO_LLM_BASE_URL`. Mismo puerto (`transporte.generar`), mismos prompts, plazos y reintentos que `genai`; no pide credenciales de Google. **Solo para desarrollo y pruebas locales**, no es un proveedor del estudio (issue #3, guía en `docs/llm_local.md`).
  - Los tests normales usan `mock` y nunca llaman a la red. Las pruebas reales llevan la marca `gemini` (`make test-gemini`). No se meten imágenes del salón ni de estudiantes en AI Studio.

## Estructura propuesta

Todo vive en `ros2_naoqi_ws/src/veoveo/`. colcon encuentra los dos paquetes ROS por su `package.xml`; `host/` y `docs/` no tienen `package.xml`, así que colcon los ignora.

```
ros2_naoqi_ws/src/veoveo/  # raíz del repo git, aquí va este CLAUDE.md
veoveo/                    # ament_python
  veoveo/core/             # fsm.py, judge.py, determinista.py, judge_llm.py, guion.py, clue_llm.py, catalog.py, plans.py, renderer.py, reacciones.py, frases.py, prompts.py, latencia.py, event_log.py, providers.py, genai_provider.py, participantes.py, temperatura.py, salud_robot.py, guardian_driver.py, calibracion.py, camara.py, disyuntor.py, text.py, vision.py (sin ROS)
  veoveo/nodes/            # game_manager.py, vision_node.py, behavior_renderer.py, event_logger.py, fake_renderer.py, calibrar.py, fake_joint_states.py, guardian_driver.py
  config/                  # catalog.yaml, calibration.yaml, session.yaml, renderer.yaml, frases.yaml, filtros.yaml, mock_vision.yaml, prompts/ (deteccion, pista1, pista2, juez)
  requirements-genai.txt   # google-genai con versión fija
  launch/                  # juego_sin_robot.launch.py, bringup.launch.py (make bringup)
  test/
veoveo_interfaces/         # ament_cmake, srv/Detect.srv
host/
  mic_client/              # roslibpy + Whisper (faster-whisper o mlx) + servidor HTTPS de la app (web.py); entorno en .venv (make mic-deps)
  console/                 # HTML estático + roslibjs (vendor/), logica.js probada con node --test; camara*.js: cámara del operador; mic.html: app del micrófono
docker/compose.yaml        # entorno de desarrollo aislado (proyecto compose `veoveo`)
scripts/                   # pruebas de cierre (cierre_fase3.py, cierre_reconexion.py, cierre_fase4.py, cierre_fase5.py + navegador_mic.mjs, cierre_fase5_ceros.py, cierre_fase6.mjs, cierre_fase7a.py, cierre_calibracion.py), medir_stt.py, probar_gemini.py, imagen_prueba.py (datos/objetos_prueba.png), params_driver.py y verificar_bringup.py (bringup)
docs/diseno.md
docs/gcp.md                # AI Studio, Vertex AI e instalación del SDK en el portátil Ubuntu
docs/mic_web.md            # app del micrófono: certificado, celular y respaldo
docs/bringup.md            # bringup de SinfonIA en el proyecto veoveo, diag, verificación y calibración
docs/lp/                   # literate programming: 00-intro.md, fase-<n>.md, build_lp.py
```

## Cómo trabajar sin el robot

- `fake_renderer`: se suscribe a `/veoveo/plan`, imprime las acciones y publica `plan_done` después de un tiempo estimado por número de palabras.
- `behavior_renderer` (el real): lógica en `core/renderer.py` detrás del puerto `Robot`; el nodo usa las interfaces de SinfonIA bajo `/nao` (`naoqi_utilities_msgs`, que llega compilado con SinfonIA como underlay: hace falta `make sinfonia-build` antes de `make ros-test` y de `make cierre-fase3`; sin él, los tests de `RobotRos` fallan en el contenedor, que define `VEOVEO_CONTENEDOR=1`, y en el host se saltan: `veoveo/test/requisitos.py`). Lo que se ajusta en Orion va en `config/renderer.yaml` (`fin_de_habla`, cabeza, `point_at`, ojos y rutas de los gestos). Prueba de cierre sin robot: `make cierre-fase3` (NAOqi falso con un `say` que bloquea y uno que encola).
- Los intentos se mandan a mano: `ros2 topic pub --once /veoveo/asr std_msgs/String "{data: '{...}'}"`.
- `vision_node` en modo `mock`: lee detecciones desde un YAML para elegir objetos sin cámara ni nube.
- Calibración sin robot: `fake_joint_states` publica una cabeza falsa en `/nao/joint_states` y obedece a `/nao/joint_trajectory`. `make calibrar-mock` calibra contra ella en `logs/calibracion_mock.yaml`, y `make cierre-calibracion` es la prueba automática con un operador simulado.
- Gemini real: `make genai-deps` instala el SDK en el volumen `veoveo_pydeps`; `make probar-gemini` hace una llamada por interfaz y reporta latencia, calidad y cuántos intentos dieron 429, 503, 504 o vencieron (`ARGS="--repeticiones 8 --pausa 4 --timeout 15"`); `make test-gemini` corre las pruebas reales. Solo el juez con casos y su resultado esperado: `ARGS="--juez-casos scripts/datos/juez_negaciones.yaml"` (deja la respuesta cruda de cada intento en `logs/gemini/`). Credenciales en `docs/gcp.md`.
- Todo junto: `ros2 launch veoveo juego_sin_robot.launch.py` (args `speed`, `seed`, `autostart`). La sesión se inicia con `{cmd: start}` en `/veoveo/control`; `autostart:=true` es solo para pruebas. Los avisos de unmute van a `/veoveo/mic_event` y la confirmación del retiro es `{cmd: retirado}` en `/veoveo/control`.
- Modo: `modo: llm` en `session.yaml` es el del estudio (con `provider: mock` corre sin red). `modo: guion` hace que el guion inteligente genere todas las frases, sin LLM; es solo para desarrollo y no forma parte del estudio.
- Resiliencia: `make cierre-reconexion` (`scripts/cierre_reconexion.py`) prueba que el juego se pausa y se reanuda solo cuando NAOqi deja de responder y vuelve, que con el LLM sin red el disyuntor se abre y el juez decide sin esperar el plazo, y que el guardián relanza un driver mudo solo cuando NAOqi responde. Con el bringup de Orion arriba, las pruebas de cierre van en otro dominio (`VEOVEO_ROS_DOMAIN_ID=18 make …`): en el mismo, el juego de prueba le manda planes al renderer real.
- Prueba de cierre de la fase 4, reproducible: `make cierre-fase4` (`scripts/cierre_fase4.py`), con una sesión en cada modo.
- Registro: `event_logger` escribe `logs/<sesion>.jsonl` (en el contenedor, `logs/` del repo). Prueba de cierre de la fase 7a: `make cierre-fase7a`.
- Micrófono: `make mic-deps` crea el entorno del `mic_client`, `make mic-cert` el certificado local y `make mic` lo conecta a rosbridge e imprime la dirección de la app para el celular (guía en `docs/mic_web.md`). Respaldo con micrófono físico: `MIC_ARGS="--modo ceros"` o `"--modo manual"` (el operador marca inicio y fin en la consola). `make medir-stt` mide Whisper con frases sintetizadas, `make cierre-fase5` prueba la app en Chrome contra el juego y `make cierre-fase5-ceros` el respaldo.
- Consola: `make juego-consola` (juego + rosbridge en un contenedor, `bridge:=true`) y `make consola` (sirve `host/console/` e imprime las direcciones de `?vista=tallerista` y `?vista=operador`). Prueba de cierre de la fase 6: `make cierre-fase6` (Node >= 22 y Chrome en el host; playwright-core se instala con `npm ci` en `host/console/`).

## Entorno de desarrollo aislado

En esta máquina corren otros proyectos ROS 2 (por ejemplo `double3_ros2`). El desarrollo de veoveo **nunca** toca sus contenedores, redes, volúmenes ni el `build/`, `install/` y `log/` del workspace compartido.

- `docker/compose.yaml` define un proyecto compose propio (`name: veoveo`) con la imagen `sinfonia-ros2:jazzy` ya construida (`pull_policy: never`). Todo lo que crea lleva el prefijo `veoveo`: contenedores `veoveo-ros-run-*`, red `veoveo_default` y volúmenes `veoveo_build`, `veoveo_install`, `veoveo_log`, `veoveo_pydeps` (el SDK de Gemini, en `PYTHONPATH`; la imagen compartida no se modifica) y `veoveo_sinfonia_build`, `veoveo_sinfonia_install` y `veoveo_sinfonia_log` (SinfonIA compilado para el bringup).
- Se monta este repo, en `/workspace/veoveo_ws/src/veoveo`. `build/`, `install/` y `log/` viven en los volúmenes nombrados, así que los builds son incrementales y no ensucian el workspace compartido.
- Las fuentes de SinfonIA (`src/` del workspace compartido, o `SINFONIA_SRC` de `.env`; en un worktree fuera de `src/` es obligatorio, con la ruta absoluta: `docs/bringup.md` § Worktrees fuera de `src/`) se montan **solo lectura** en `/workspace/sinfonia_src` y se compilan en los volúmenes `veoveo_sinfonia_*` con `make sinfonia-build`. Todos los targets las cargan como underlay si están compiladas. El repo de SinfonIA no se edita: `converters.diag.enabled` se cambia con `make bringup DIAG=on|off`, que pasa una copia de sus parámetros al launch.
- Red: bridge propia del proyecto, sin `network_mode`, igual que el compose de `robotica-social`, que tampoco lo define.
- Dominio DDS propio: `ROS_DOMAIN_ID=${VEOVEO_ROS_DOMAIN_ID:-17}`. `robotica-social` usa 0 y `double3_ros2` usa 42. Se cambia en `.env` (ver `.env.example`).
- Hora local: `TZ=America/Bogota` en el compose, así que los `ts` de los eventos salen con offset `-05:00`.
- Sin puertos publicados. rosbridge se publica solo con `make ros-bridge` o `make juego-consola` (9090 por defecto, `BRIDGE_PORT=…` para otro), que fallan con un mensaje claro si el puerto está ocupado. En este Mac, `double3_ros2` ocupa el 9090 y el 8080: usa otro puerto, no lo detengas. `make cierre-fase6` usa el 9097 (`CIERRE6_PORT`) y un contenedor propio, `veoveo-cierre-fase6`.
- Siempre por el Makefile, que usa `docker compose -p veoveo run --rm`:
  - `make test`: pytest y los tests de la consola (`node --test`) en el host (rápido, sin ROS).
  - `make ros-build`, `make ros-test`: colcon en el contenedor.
  - `make ros-shell`: shell en el contenedor.
  - `make ros-clean`: borra solo los recursos del proyecto `veoveo` (contenedores, red y volúmenes `veoveo_*`).
- El bringup de SinfonIA corre dentro de este proyecto (`make bringup`, contenedor `veoveo-bringup`): mismo dominio y misma red que los nodos de veoveo. Ya no se usa `sinfonia_ros2` (dominio 0) para veoveo. Dos sesiones de desarrollo a la vez en esta máquina comparten el dominio 17: para aislar una prueba, `VEOVEO_ROS_DOMAIN_ID=18 make …`.

## Decisiones

**Cerradas**
- STT: Whisper local en el Mac. `modelos.stt: mlx-small` en `session.yaml` (faster-base en el portátil Ubuntu, donde mlx no corre); provisional hasta medir con voces reales.
- Repo: paquete nuevo `veoveo` + `veoveo_interfaces` en el workspace que ya compila. El `behavior_renderer` de Peña se **copia** a `veoveo/nodes/` con una nota de origen (commit y ruta), porque hay que modificarlo. No es un fork del repo de Peña.
- Desarrollo en el Mac. La máquina de la sesión real se decide después; las dos deben funcionar (RNF6).

**Pendientes**
- Versión de Gemini Flash disponible en el proyecto de Vertex del laboratorio, su costo por sesión y su latencia. En AI Studio (nivel gratis), Flash-Lite midió de 3 a 6 s de mediana el 18 nov. y 1,2 s (p95 1,6 s) el 24 nov.: varía mucho con la carga del servicio. Medir otra vez en Vertex antes de fijar `juez.llm_timeout_s`.
- La visión y la pista 1 (`gemini-3.8-flash`) no se han podido medir: el 24 nov. dieron 429 (cuota diaria) y 503 (saturación) en el nivel gratis. Repetir `make probar-gemini` con facturación activa y, mejor, en Vertex (`docs/gcp.md`).
- Celular o tableta para la app del micrófono y su prueba en la red del router propio (fase 5b). El micrófono físico queda solo como respaldo.
- Si `say` de `naoqi_speech` bloquea o solo encola. Hay que confirmarlo en Orion porque de eso depende `plan_done`.
- Ajustar la propuesta a CREA, que decía STT en la nube.

## Git

- `main` siempre en verde: los tests de `pytest` pasan y colcon compila. Nunca se trabaja directo en `main`.
- **Una rama por fase:** `fase/<n>-<nombre>`, por ejemplo `fase/4-game-manager`, `fase/6-consola` o `fase/3-renderer`. Un arreglo fuera de fase va en `fix/<tema>`.
- **Commits:** al menos uno al cerrar cada pomodoro, y uno más cada vez que una unidad queda completa con sus tests en verde.
  - Formato: Conventional Commits en español, con el componente como scope. Por ejemplo `feat(juez): …`, `test(fsm): …`, `fix(catalogo): …`, `docs(lp): …`, `chore: …`.
  - Si el pomodoro termina en rojo, se commitea igual en la rama con el prefijo `wip:`, y ese `wip:` se arregla en el commit siguiente.
  - El trailer `Co-Authored-By` de Claude se deja.
- **Cierre de fase:** cuando la fase cumple su definición de terminado, se hace merge a `main` con `--no-ff` y tag `fase-<n>`. Las fases 🤖 cierran en dos pasos: `fase-<n>-mock` (código y tests contra mocks) y `fase-<n>` (prueba en Orion).
- No se versiona: `.DS_Store`, `logs/`, `__pycache__/`, `build/`, `install/`, `log/` ni `docs/lp/build/`.
- **Nunca al repo (es público):**
  - Credenciales de cualquier tipo: service accounts de GCP, `GOOGLE_API_KEY`, tokens, `.env`. Usa `.env.example` con valores vacíos.
  - Identificadores internos: ID del proyecto de Vertex del lab, IPs o hostnames de Orion y de la red del lab, usuarios y contraseñas del robot. Van en config local ignorada (`config/local.yaml`, `.env`).
  - La calibración real del salón: va en `veoveo/config/calibration.local.yaml`, ignorado. El `calibration.yaml` del repo es solo el ejemplo.
  - Listas de participantes del modo nombres: la precarga va en `veoveo/config/participantes.local.yaml`, ignorado (`participantes.example.yaml` es el formato). Los nombres nunca van a eventos, logs ni fixtures.
  - Datos de participantes: logs de sesión, transcripciones, audio, frames, listas de puestos con nombres. Esto aplica también a fixtures de tests: usa frases inventadas.
  - Documentos internos: la propuesta a CREA, consentimientos, PDFs del lab o de cursos.
  - Código de terceros, solo con atribución:
    - Peña y Murillo publican sus repos en GitHub con fines académicos y permiten reutilizar código si se cita el proyecto y se conservan los créditos. Eso cubre copiar su código aquí.
    - Todo archivo copiado o adaptado conserva en su cabecera los créditos originales y agrega: proyecto de origen, autor, URL del repo, commit y ruta original, y qué se cambió.
    - Cada origen también se registra en `CREDITS.md`.
    - Como el repo de Murillo es fork del de Peña, el crédito de cada archivo se decide por su **autoría real**, revisada con `git log --follow` y `git blame` en `refs/`, y no por el repo del que se copió:
      - Archivo de Peña sin cambios: crédito a Peña.
      - Archivo de Peña modificado por Murillo: crédito a los dos, indicando qué aportó cada uno.
      - Archivo nuevo de Murillo: crédito a Murillo.
      - La cabecera del archivo y `CREDITS.md` registran autor(es), repo, commit y ruta de origen.
    - SinfonIA (`naoqi_bringup2_SinfonIA` y paquetes `naoqi_*`) se usa como dependencia del workspace, no se copia.
    - Si aparece código de otro origen sin una licencia clara, para y pregúntale a Santiago.
- **Licencia de este repo:** la misma fórmula académica: fines académicos, reutilización citando el proyecto y conservando los créditos. Va en el README, en la sección Licencia.
- Pre-commit recomendado: `gitleaks` o `detect-secrets` como hook.

## Definición de terminado de una fase

1. La prueba de cierre de la fase pasa (o, para 🤖, su versión con mocks).
2. Tests en verde y colcon compila en el contenedor del juego.
3. Capítulo `docs/lp/fase-<n>.md` escrito o actualizado (ver Literate programming).
4. Tabla de Plan y estado de este archivo actualizada, y la lista de cambios a llevar al diseño reportada a Santiago.
5. Merge `--no-ff` a `main` y tag.

## Literate programming

Es la documentación que Santiago lee para entender a fondo cada fase. **El código fuente sigue siendo la verdad**: el documento no se "tangle" a código. El documento *trae* fragmentos del código real, para que nunca se desincronice.

- **Un capítulo por fase** en `docs/lp/fase-<n>.md`. Se escribe al cerrar la fase, no al final del proyecto. `docs/lp/00-intro.md` da la vista general y la arquitectura.
- **Fragmentos** del código:
  - En el código, se marcan con comentarios `# [lp:<nombre>]` … `# [/lp]`.
  - En el capítulo, se citan con una línea sola `<<<ruta/al/archivo.py#<nombre>>>`.
  - Nunca se pega código a mano en el capítulo.
- `docs/lp/build_lp.py`:
  - Expande los `<<<…>>>` en bloques de código con la ruta y las líneas reales.
  - Falla si un marcador no existe.
  - Concatena los capítulos y llama a `pandoc` (`--pdf-engine=xelatex`, índice y numeración) para generar `docs/lp/build/veoveo-lp.pdf`.
  - Se corre con `make lp`. El Mac ya tiene LaTeX, aunque no está verificado que incluya `xelatex`. `make lp` revisa al arrancar que estén `pandoc` y `xelatex`, y si falta alguno lo dice y da el comando para instalarlo.
- **Estructura de cada capítulo:**
  1. Qué resuelve: requisitos RF/RNF y estados del diseño que cubre.
  2. Decisiones de implementación, con el porqué. Lo que es contrato o comportamiento se referencia a la sección de `docs/diseno.md`, no se repite.
  3. Recorrido por el código en el orden en que conviene leerlo (no en el orden de los archivos): fragmentos con su explicación entre ellos.
  4. Cómo se prueba: qué cubre cada grupo de tests y qué no cubre.
  5. Estado: qué funciona, qué falta, qué queda para Orion (🤖) y qué riesgos quedan abiertos.
- Escrito para alguien que conoce ROS 2 y Python pero no este código. Tono directo, en español, sin relleno.
- **Siglas:** cada sigla se define la primera vez que aparece en cada capítulo, por ejemplo "máquina de estados finitos (FSM, *finite state machine*)". En el texto se dice "máquina de estados"; "FSM" queda para nombres de código (`fsm.py`, `SessionFSM`). Excepción: las siglas muy conocidas, como LLM, van abreviadas sin definir. Todas, incluidas las conocidas, van en el glosario al final de `docs/lp/00-intro.md`.
- **Estado actual, no bitácora.** Cada capítulo describe el código como está, con sus decisiones argumentadas. No narra iteraciones ("antes", "ahora", "en la fase X se cambió", "se movió") ni lleva conteos que envejecen (número de tests o de eventos). Cuando una fase cambia código que explica otro capítulo, ese capítulo se actualiza al estado actual, y lo que ahora pertenece a otra fase se mueve a su capítulo.
- **Diseño vs. capítulo:** el diseño guarda contratos y comportamiento (interfaces, eventos, reglas del juego, configuración); el capítulo LP guarda la implementación. Al cerrar una fase, reporta a Santiago la lista de cambios a llevar al diseño en vez de documentarlos como desviaciones.

## Plan y estado

Cada fase termina con una prueba. Las marcadas con 🤖 necesitan a Orion.

**Este fin de semana no hay robot ni Vertex.** Todo se desarrolla con `fake_renderer` y `provider: mock`. Para las fases 🤖 se deja el código escrito y probado contra mocks, con la prueba en el robot pendiente.

| # | Fase | Sin robot (ahora) | Prueba de cierre en Orion | Estado |
|---|---|---|---|---|
| 4 | `game_manager` + juez | FSM y juez con pytest; 8 rondas con `fake_renderer` y asr manual (`make cierre-fase4`) | — | **cerrada** (tag `fase-4`; capítulo `docs/lp/fase-4.md`) |
| 4b | Juez con LLM, resiliencia y expresividad | Juez con mock del LLM, fallas inyectadas, reglas de expresividad con pytest; cierres con ambigüedad, LLM caído y visión caída | — | **cerrada** (tag `fase-4b`; capítulo `docs/lp/fase-4b.md`) |
| 4c | Guion inteligente y pistas del LLM | Curso por sesión, catálogo con forma/material/uso y colores compartidos, guion inteligente (plantilla y pista 2 por regla), pistas del LLM (ClueLLM), prompts versionados, latencia y juicio sin bloquear | — | **cerrada** (tag `fase-4c`; capítulo `docs/lp/fase-4c.md`) |
| 4d | Un solo sistema | `modo: llm \| guion` en lugar de condiciones (guion solo para desarrollo sin red); campo común `modo` en los eventos; respaldo completo en modo llm con `degradado: true`; `modelos.stt` en `session.yaml`; cierre con una sesión llm y una guion | — | **cerrada** (tag `fase-4d`; capítulo `docs/lp/fase-4c.md`) |
| 4e | Juez híbrido y cambios aprobados | Juez local con un solo candidato, puestos sin registro solo locales, veto de la pista 1 en el coro, filtro de tono, postura Stand/Sit, temperatura por ronda (mock; `/diagnostics` por verificar) y muletilla a los 2 s | Temperatura real de las piernas desde `/diagnostics` | **cerrada sin robot** (tag `fase-4e`; capítulo `docs/lp/fase-4e.md`) |
| 7a | `event_logger` | JSONL con todos los tipos de evento (`make cierre-fase7a`) | — | **cerrada** (tag `fase-7a`; capítulo `docs/lp/fase-7a.md`; `latencia` la emite el `game_manager`, pendiente de la fase 5) |
| 6 | Consola + rosbridge | Vistas de tallerista y operador contra `fake_renderer` (`make cierre-fase6`) | Pausar, corregir veredicto y vetar pista en plena ronda | **cerrada sin robot** (tag `fase-6-mock`; capítulo `docs/lp/fase-6.md`; prueba en Orion pendiente para `fase-6`) |
| 5 | `mic_client` + Whisper | Latencia STT y WER con frases inventadas sintetizadas (`make medir-stt`); el `mic_client` real con audio simulado contra el juego (`make cierre-fase5`) | Latencia de mute a voz con el micrófono real | **cerrada sin robot** (tag `fase-5-mock`; capítulo `docs/lp/fase-5.md`; medición con el micrófono real pendiente para `fase-5`) |
| 5b | App del micrófono en el celular | App web por HTTPS con botón de mantener presionado; `mic_client --modo web`; certificado local; Chrome sin ventana con micrófono falso contra el juego (`make cierre-fase5`) | Celular real en la red del router | **cerrada sin robot** (tag `fase-5b`; capítulo `docs/lp/fase-5b.md`; prueba con un celular real pendiente) |
| 3 🤖 | Renderer: `look_at`, `wait`, `plan_done` | Núcleo con robot falso, `RobotRos` con publishers y servicios mock; `look_at`, `point_at`, `wait`, `breathing`, `eyes_spin`, gestos por nombre lógico, `plan_done`, `plan_progress` y fin de habla bloqueante o por duración (`make cierre-fase3`) | Coro + pista + revelar sin frases pisadas | **cerrada sin robot** (tag `fase-3-mock`; capítulo `docs/lp/fase-3.md`; prueba en Orion pendiente para `fase-3`) |
| 2 🤖 | `vision_node` + proveedor `genai` | Proveedor genai con un modelo por interfaz, plazo y reintentos, preflight real, cámara en el `vision_node`; `make probar-gemini` con AI Studio y la imagen de prueba | Detectar los 10 objetos desde las 3 poses | **cerrada sin robot** (tag `fase-2-mock`; capítulo `docs/lp/fase-2.md`; prueba en Orion y medición en Vertex pendientes) |
| 1 🤖 | `look_at` + `point_at` | Bringup de SinfonIA dentro del proyecto `veoveo` (`make sinfonia-build`, `make bringup`, `make bringup-check`, `DIAG=on`) y calibración con `make calibrar` contra una cabeza falsa (`make cierre-calibracion`) | 3 poses de cabeza y señalar un punto medido con cinta | código listo sin robot (rama `fix/bringup-sinfonia`, en `main`; guía `docs/bringup.md`; capítulo `docs/lp/fase-4.md` § calibración) |
| 7b 🤖 | Piloto | — | Sesión completa con compañeros del laboratorio | pendiente |

## Checklist para la primera sesión en el lab

Antes de cada sesión real con estudiantes: `make preflight` (provider distinto de `mock`, `calibrado: true` en la calibración del salón, variables de Gemini coherentes con el backend, `logs/` escribible y `mic_client` accesible; sale con 1 y lista lo que falta, sin imprimir valores del `.env`).

Antes de todo: `make sinfonia-build` (una vez), `NAO_IP` en `.env`, `make bringup` en una terminal y `make bringup-check` en otra (guía en `docs/bringup.md`). Los números de esta lista se citan en el código y en `config/renderer.yaml`: no renumerar.

1. ¿`say` de `naoqi_speech` bloquea hasta terminar de hablar o solo encola? Esto define `plan_done`: fijar `fin_de_habla` en `config/renderer.yaml` (`bloqueante` o `duracion`; con `duracion`, medir `habla.palabras_por_s`).
2. `look_at` por `/nao/joint_trajectory`: ¿se mueven HeadYaw y HeadPitch con la duración `t` pedida? naoqi_driver usa `velocities[0]` como fracción de velocidad; ajustar `cabeza.vel_max` en `renderer.yaml`.
3. `point_at` (naoqi_perception): el renderer usa el marco del torso y el brazo del lado del objeto (`LArm` si y > 0). Verificar que ese marco es el que espera `ALTracker.pointAt` y si la llamada bloquea; ajustar `point_at` en `renderer.yaml`.
4. Latencia real de la cámara frontal por rosbridge/DDS y tamaño del frame.
5. Acceso a Vertex: versión de Flash disponible y costo de una sesión.
6. Calibración: `make calibrar` con el bringup arriba. Escribe `veoveo/config/calibration.local.yaml`, ignorado por git (el `calibration.yaml` del repo es el ejemplo). Si hoy no están todos los objetos, lístalos en `objetos` de `session.yaml` (o `ARGS="--objetos …"`): se calibran solo esos y `make preflight` dice qué falta. Por cada zona y objeto, centrar la cabeza y pulsar Enter (guarda HeadYaw y HeadPitch de `/nao/joint_states`) y escribir el punto medido con cinta. `calibrado` pasa a `true` solo cuando está completo, y el archivo se valida con el cargador del `game_manager` (`make validar-calibracion`). Guía en `docs/bringup.md`.
7. Temperatura: `make bringup DIAG=on` (enciende `converters.diag.enabled` sin editar SinfonIA), verificar con `make bringup-check ARGS=--diag` que `/diagnostics` trae `naoqi_driver_joints:<Joint>` con `Temperature` y pasar a `robot.temperatura_fuente: diagnostics`.
8. `go_to_posture` Stand y Sit desde el renderer real.
9. Gestos de `renderer.yaml` › `animaciones`: que existan (sin el prefijo `animations/`), cuánto duran (`s`) y que ninguno señale. Grupos `FaceLed0`…`FaceLed7` para `eyes_spin`. Que bajar el brazo con Stand después de `point_at` se vea natural.

Al cerrar cada pomodoro: commit y actualizar esta tabla y las decisiones.
