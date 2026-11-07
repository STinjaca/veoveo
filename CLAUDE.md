# Veo veo con NAO V6

Juego "Veo veo" para un salón de clase con el robot NAO V6 (Orion), en el grupo Imagine (Uniandes). Hay un estudio que compara dos condiciones por ronda: **Visión** (las pistas 1 y 2 las genera un modelo a partir de la cámara) y **Ficha** (las pistas salen del catálogo). Por eso el protocolo del juego es **fijo y determinista**: no hay un agente LLM libre.

El diseño completo está en `docs/diseno.md`, exportado del doc "Diseño del sistema: Veo veo con NAO V6". Si este archivo y el diseño se contradicen, manda el diseño. Avísame cuando encuentres una contradicción.

## Stack

- Mac (Apple Silicon) → Docker (imagen amd64 bajo Rosetta) → ROS 2 Jazzy → `naoqi_bringup2_SinfonIA` → NAOqi en Orion. Los tópicos del robot están bajo `/nao`.
- Python, paquetes `ament_python`.
- Nube: Gemini Flash en Vertex AI. Solo se usa para dos cosas: visión en el barrido y desempate del juez.
- STT: Whisper **local en el Mac**, fuera de Docker.
- Host ↔ ROS 2: `rosbridge_server` en Docker; `roslibpy` (mic_client) y `roslibjs` (consola) en el host.
- Código base que se reutiliza:
  - Peña (2025): `behavior_renderer`, `context_node` y la función `transcribe` de `speech_2_text_node`.
  - Murillo (2026): cliente de Vertex AI y Gemini con su configuración de credenciales.
- Rutas en esta máquina:
  - Raíz: `~/dev/proyectos/robotica-social`. Se monta en el contenedor como `/workspace` (`Dockerfile` y `docker-compose.yml` en la raíz).
  - Workspace ROS 2: `ros2_naoqi_ws/` (`/workspace/ros2_naoqi_ws` dentro de Docker). Ya trae `naoqi_bringup2_sinfonIA`, `naoqi_driver2`, `naoqi_speech`, `naoqi_perception`, `naoqi_manipulation`, `naoqi_interface`, `audio_common`, etc. (ver `sinfonia.repos`).
  - Este repo: `ros2_naoqi_ws/src/veoveo/`, con su propio git.
  - Repos de Peña y Murillo: `~/dev/proyectos/robotica-social/refs/` (TODO: clonar). Son solo referencia de lectura y tienen `COLCON_IGNORE`.
  - Bringup: `ros2 launch naoqi_bringup2_sinfonIA naoqi_full_bringup.launch.py` (TODO: confirmar los args de IP de Orion y el comando de compose).
  - No tocar: `double3_ros2_bringup2/` es del robot Double 3, otro proyecto. Tampoco `build/`, `install/` ni `log/`.

## Arquitectura

| Componente | Dónde | Origen | Responsabilidad |
|---|---|---|---|
| `mic_client` | Mac | `transcribe` de Peña | Graba entre unmute y mute, transcribe con Whisper y publica `/veoveo/asr` |
| Consola web | Mac (navegador) | Patrón Web Remote Controller de SinfonIA | Vista del tallerista y vista del operador |
| `rosbridge_server` | Docker | Stack SinfonIA | Puente WebSocket en el puerto 9090 |
| `game_manager` | Docker | **Nuevo** | Máquina de estados, catálogo, rotación, condiciones, juez y temporizadores |
| `vision_node` | Docker | `context_node` de Peña | Detección en conjunto cerrado y pistas de visión |
| `behavior_renderer` | Docker | Peña, ampliado | Ejecuta el plan JSON; agrega `look_at`, `wait` y `plan_done` |
| `event_logger` | Docker | **Nuevo** | Escribe JSONL por sesión en `logs/<sesion>.jsonl`, con flush por línea |

### Interfaces (todo bajo `/veoveo`)

Los tópicos llevan JSON dentro de `std_msgs/String`, igual que en Peña. La única interfaz propia es el servicio `veoveo_interfaces/Detect`.

| Nombre | Tipo | De → a | Contenido |
|---|---|---|---|
| `/veoveo/turn` | tópico | gm → mic | `{turn_id, seat, hints[]}` |
| `/veoveo/asr` | tópico | mic → gm | `{turn_id, seat, text, t_unmute, t_mute, stt_ms}` |
| `/veoveo/detect` | servicio `Detect` | gm → vision | req: `zone, catalog_ids[], target_id` (vacío = solo detectar); resp: `ok, detections_json, clues_json, error` |
| `/veoveo/plan` | tópico | gm → renderer | `{meta:{plan_id}, actions:[…]}` |
| `/veoveo/plan_done` | tópico | renderer → gm | `{plan_id, ok, ms}` |
| `/veoveo/control` | tópico | consola → gm | `{cmd, args}`: pause, resume, repeat, skip, end, fix_transcript, fix_verdict, veto_clue, no_record |
| `/veoveo/state` | tópico, QoS transient local | gm → consola | Estado, ronda, condición, k, intentos y puesto actual |
| `/veoveo/events` | tópico | todos → logger | Un evento por mensaje |

### Estados de la ronda (game_manager)

Barrido → Elección → Coro → Pista k → Espera intento → Juicio → (Espera intento | Pista k+1 | Revelar) → Retiro → (Barrido | Fin de sesión).

Reglas:
- Hay hasta 3 pistas y 3 intentos por pista.
- La ronda termina con acierto, con "nos rendimos", con 9 fallos o a los 3,5 min. El reloj arranca en la Pista 1 y se detiene en pausa.
- Si no hay unmute en 30 s, cuenta como intento fallido.

### Juez (módulo Python dentro de game_manager, no es un nodo)

1. Normaliza: minúsculas, sin tildes, sin muletillas.
2. Si dicen "nos rendimos" o una variante, pasa a Revelar.
3. Coincidencia exacta contra **todo** el catálogo (nombres y sinónimos). Si nombran otro objeto, es fallo sin llamar al LLM.
4. Similitud de cadenas (Levenshtein normalizado). El umbral va en la configuración y se calibra en el piloto.
5. Gemini Flash con temperatura 0, salida JSON `{"objeto": id|null}` restringida a los ids del catálogo.

## Reglas que no se rompen

- **Cero llamadas a visión durante pistas e intentos (RNF2).** Toda la visión ocurre en Barrido y Elección.
- Menos de 3 s desde el mute hasta que el robot empieza a hablar (RNF1). No agregar saltos de mensajería en la ruta crítica.
- Sin red, el juego sigue: pistas del catálogo y juez exacto + similitud. Whisper no depende de la red (RNF3).
- Los frames **nunca** se escriben a disco. Solo se guardan las detecciones. El audio se guarda solo con consentimiento. Los prompts no describen personas.
- El robot no camina: está en Stand y solo mueve cabeza y brazos.
- Debe funcionar en el Mac (Docker) y en el portátil Ubuntu del laboratorio sin cambiar código (RNF6). Nada de rutas absolutas ni supuestos de macOS dentro del contenedor.
- Todo lo que cambia entre sesiones va en `catalog.yaml`, `calibration.yaml`, `session.yaml` y los prompts. No va en el código.
- Las pistas generadas pasan por un filtro: si contienen un nombre o sinónimo del catálogo, se descartan, se usa la ficha y se registra.

## Convenciones de código

- **Separar la lógica de ROS.** `veoveo/core/` es Python puro (FSM, juez, catálogo, plantillas de planes) y se prueba con `pytest` sin ROS. Los nodos son wrappers delgados.
- La FSM recibe el tiempo inyectado (un reloj falso en los tests) para probar timeouts sin `sleep`.
- Cada evento se emite con los campos comunes `ts, sesion, ronda, condicion, estado, tipo`. Los tipos están en `docs/diseno.md` § Registro de datos.
- Credenciales de Vertex por variables de entorno o el mecanismo de Murillo. Nunca en el repo.
- El modelo de Gemini es un parámetro de configuración, no está hardcodeado.
- **Proveedores intercambiables.** `core/` define dos interfaces, `VisionProvider` (detect, clues) y `JudgeLLM` (resolve). `config/session.yaml` elige la implementación con `provider: mock | genai`:
  - `mock`: detecciones y pistas desde `config/mock_vision.yaml`; el juez LLM devuelve `null` (es el modo sin red, RNF3).
  - `genai`: SDK `google-genai`, con backend AI Studio (`GOOGLE_API_KEY`) en desarrollo o Vertex (`vertexai=True`, proyecto del lab) en sesión.
  - Mientras no haya acceso a Vertex, se desarrolla con `mock`. No se meten imágenes del salón ni de estudiantes en AI Studio.

## Estructura propuesta

Todo vive en `ros2_naoqi_ws/src/veoveo/`. colcon encuentra los dos paquetes ROS por su `package.xml`; `host/` y `docs/` no tienen `package.xml`, así que colcon los ignora.

```
ros2_naoqi_ws/src/veoveo/  # raíz del repo git, aquí va este CLAUDE.md
veoveo/                    # ament_python
  veoveo/core/             # fsm.py, judge.py, catalog.py, plans.py (sin ROS)
  veoveo/nodes/            # game_manager.py, vision_node.py, behavior_renderer.py, event_logger.py, fake_renderer.py
  config/                  # catalog.yaml, calibration.yaml, session.yaml, prompts/
  test/
veoveo_interfaces/         # ament_cmake, srv/Detect.srv
host/
  mic_client/              # roslibpy + sounddevice + whisper
  console/                 # HTML estático + roslibjs
docs/diseno.md
```

## Cómo trabajar sin el robot

- `fake_renderer`: se suscribe a `/veoveo/plan`, imprime las acciones y publica `plan_done` después de un tiempo estimado por número de palabras.
- Los intentos se mandan a mano: `ros2 topic pub --once /veoveo/asr std_msgs/String "{data: '{...}'}"`.
- `vision_node` en modo `mock`: lee detecciones desde un YAML para elegir objetos sin cámara ni nube.

## Decisiones

**Cerradas**
- STT: Whisper local en el Mac. El tamaño del modelo y la implementación para Apple Silicon se eligen al medir la latencia en la fase 5.
- Repo: paquete nuevo `veoveo` + `veoveo_interfaces` en el workspace que ya compila. El `behavior_renderer` de Peña se **copia** a `veoveo/nodes/` con una nota de origen (commit y ruta), porque hay que modificarlo. No es un fork del repo de Peña.
- Desarrollo en el Mac. La máquina de la sesión real se decide después; las dos deben funcionar (RNF6).

**Pendientes**
- Versión de Gemini Flash disponible en el proyecto de Vertex del laboratorio y su costo por sesión.
- Micrófono: modelo y si al silenciarlo entrega ceros digitales. El respaldo es un botón en la consola del operador.
- Si `say` de `naoqi_speech` bloquea o solo encola. Hay que confirmarlo en Orion porque de eso depende `plan_done`.
- Ajustar la propuesta a CREA, que decía STT en la nube.

## Plan y estado

Cada fase termina con una prueba. Las marcadas con 🤖 necesitan a Orion.

**Este fin de semana no hay robot ni Vertex.** Todo se desarrolla con `fake_renderer` y `provider: mock`. Para las fases 🤖 se deja el código escrito y probado contra mocks, con la prueba en el robot pendiente.

| # | Fase | Sin robot (ahora) | Prueba de cierre en Orion | Estado |
|---|---|---|---|---|
| 4 | `game_manager` + juez | FSM y juez con pytest; 8 rondas con `fake_renderer` y asr manual | — | **en curso** |
| 7a | `event_logger` | JSONL con todos los tipos de evento | — | pendiente |
| 6 | Consola + rosbridge | Vistas de tallerista y operador contra `fake_renderer` | Pausar, corregir veredicto y vetar pista en plena ronda | pendiente |
| 5 | `mic_client` + Whisper | Con cualquier micrófono: latencia STT y WER con frases de prueba | Latencia de mute a voz con el micrófono real | pendiente |
| 3 🤖 | Renderer: `look_at`, `wait`, `plan_done` | Código y tests con publishers mockeados | Coro + pista + revelar sin frases pisadas | pendiente |
| 2 🤖 | `vision_node` | `provider: mock`; prompts con AI Studio y fotos propias (opcional) | Detectar los 10 objetos desde las 3 poses | pendiente |
| 1 🤖 | `look_at` + `point_at` | — | 3 poses de cabeza y señalar un punto medido con cinta | pendiente |
| 7b 🤖 | Piloto | — | Sesión completa con compañeros del laboratorio | pendiente |

## Checklist para la primera sesión en el lab

1. ¿`say` de `naoqi_speech` bloquea hasta terminar de hablar o solo encola? Esto define `plan_done`.
2. `look_at` por `/nao/joint_trajectory`: ¿se mueven HeadYaw y HeadPitch con la duración `t` pedida?
3. `point_at` (naoqi_perception): ¿qué marco de referencia espera y qué effector usar según el signo de y?
4. Latencia real de la cámara frontal por rosbridge/DDS y tamaño del frame.
5. Acceso a Vertex: versión de Flash disponible y costo de una sesión.
6. Calibración: leer HeadYaw/HeadPitch de `/nao/joint_states` para las 3 zonas y llenar `calibration.yaml`.

Al cerrar cada pomodoro: commit y actualizar esta tabla y las decisiones.
