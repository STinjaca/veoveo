# Veo veo con NAO V6

Juego "Veo veo" para un salón de clase con el robot humanoide NAO V6 (Orion), desarrollado en el grupo Imagine de la Universidad de los Andes.

El robot mira el salón, elige un objeto y da hasta tres pistas. Los estudiantes adivinan por turnos, hablando por una app de micrófono en un celular que rota entre los puestos. Un LLM genera la pista 1 a partir de la imagen del objeto y la pista 2 a partir de lo que la clase dijo sin acertar, juzga cada intento y el robot reacciona con frases generadas. El sistema sirve a un **estudio de factibilidad y descriptivo con un solo sistema**: si el juego aguanta un salón real, cómo lo percibe la clase y qué falla, sin condición de comparación.

El protocolo del juego es **fijo y determinista**: una máquina de estados controla la ronda y no hay un agente LLM libre. La nube (Gemini Flash) se usa para la visión durante el barrido, para juzgar los intentos y para las pistas y las reacciones. Si la red falla, el juego sigue con un respaldo determinista (pistas de la ficha o de la regla del guion inteligente, juez determinista y frases de un banco) y esas rondas quedan marcadas como degradadas. La voz a texto corre con Whisper local.

`session.yaml` tiene `modo: llm` (el del estudio) o `modo: guion`, solo para desarrollo sin red: el guion inteligente genera todas las frases.

El diseño completo está en [`docs/diseno.md`](docs/diseno.md).

## Estructura

```
veoveo/                 # paquete ROS 2 (ament_python)
  veoveo/core/          # lógica sin ROS: juez, catálogo, proveedores (se prueba con pytest)
  veoveo/nodes/         # nodos ROS 2 (wrappers delgados)
  config/               # session.yaml, mock_vision.yaml, local.example.yaml
  test/
veoveo_interfaces/      # paquete ROS 2 (ament_cmake): srv/Detect.srv
host/console/           # consola web del tallerista y del operador (HTML + roslibjs)
host/mic_client/        # Whisper local + servidor HTTPS de la app del micrófono, por rosbridge (roslibpy)
scripts/                # pruebas de cierre de cada fase
docs/
  diseno.md             # diseño del sistema
  lp/                   # documentación literate programming (make lp)
```

## Estado

En desarrollo. Las sesiones completas en modo llm corren sin robot ni red con proveedores mock, y su registro queda en JSONL; el modo guion es solo para desarrollo. El proveedor Gemini (`modelos.provider: genai`) funciona con AI Studio, y la consola web del tallerista y del operador y el `mic_client` (la app del micrófono en el celular y Whisper local) funcionan contra el juego. Faltan el renderer real, la medición en Vertex AI y las pruebas con el robot y con un celular real en el salón. El plan por fases está en `CLAUDE.md`.

## Tests

La lógica de `veoveo/core/` es Python puro y se prueba sin ROS; la de la consola, con Node.js (>= 22):

```bash
python3 -m pip install pytest pyyaml
make test        # pytest y node --test
```

Con ROS 2 (Jazzy), en un entorno Docker aislado (necesita la imagen `sinfonia-ros2:jazzy`, construida con el Dockerfile del workspace):

```bash
make test        # pytest y tests de la consola en el host
make ros-build   # colcon build en el contenedor
make ros-test    # colcon build + test en el contenedor
make ros-shell   # shell en el contenedor
make ros-clean   # borra solo contenedores, red y volúmenes veoveo_*
make cierre-fase4  # sesión completa sin robot (9 rondas) y verificación de eventos
make cierre-fase7a # la misma sesión, verificando el JSONL del event_logger
make cierre-fase6  # la consola en Chrome sin ventana contra el juego (necesita Node y Chrome)
make cierre-fase5  # la app del micrófono en Chrome (HTTPS) contra el juego (necesita make mic-deps)
make cierre-fase5-ceros  # el respaldo con micrófono físico (modo ceros)
make probar-gemini # una llamada real por interfaz a Gemini: latencia, 429/503/504 y calidad (necesita .env)
make preflight     # antes de una sesión real: provider, calibración, variables de Gemini, logs/ y mic_client
make test-gemini   # pruebas reales contra Gemini (make test no las corre)
```

El `mic_client` tiene su propio entorno de Python: `make mic-deps` lo crea en `host/mic_client/.venv`. Con el juego y rosbridge corriendo (`make juego-consola`), `make mic` crea el certificado local si falta, arranca el `mic_client` e imprime la dirección de la app para abrirla en el celular (`docs/mic_web.md`); `make medir-stt` compara los modelos de Whisper.

Para jugar con la consola: `make juego-consola` (juego sin robot + rosbridge, puerto `BRIDGE_PORT`, 9090 por defecto) y, en otra terminal, `make consola`, que sirve la página e imprime las direcciones de las dos vistas. También se puede abrir `host/console/index.html?vista=operador&ws=ws://localhost:9090` directamente en el navegador.

Para jugar a mano sin robot: `make ros-shell` y, dentro, `ros2 launch veoveo juego_sin_robot.launch.py` (event_logger, game_manager, vision_node mock y fake_renderer; los eventos quedan en `logs/<sesion>.jsonl`), y se inicia la sesión con `ros2 topic pub --once /veoveo/control std_msgs/msg/String "{data: '{\"cmd\": \"start\"}'}"`.

El entorno usa un proyecto compose propio (`docker/compose.yaml`, `name: veoveo`), volúmenes `veoveo_build`, `veoveo_install` y `veoveo_log`, un `ROS_DOMAIN_ID` propio (17 por defecto) y ningún puerto publicado salvo el de rosbridge cuando se pide. Nunca toca contenedores, volúmenes ni el `build/`, `install/` y `log/` de otros proyectos. rosbridge se publica con `make ros-bridge` (solo el puente) o `make juego-consola` (juego y puente); si el 9090 está ocupado, usa `BRIDGE_PORT=<puerto>`.

## Configuración y secretos

El repo es público: no se commitean credenciales, IPs del robot ni datos de participantes.

- `.env.example` → copiar a `.env` (key de AI Studio o proyecto y credenciales de Vertex AI; paso a paso en `docs/gcp.md`).
- `veoveo/config/local.example.yaml` → copiar a `veoveo/config/local.yaml` (IP del robot y rosbridge).

Los dos archivos reales están en `.gitignore`. Sin red ni credenciales, `modelos.provider: mock` en `session.yaml` hace que el juego funcione sin nube.

## Documentación

`make lp` genera `docs/lp/build/veoveo-lp.pdf` (necesita `pandoc` y `xelatex`). El documento cita fragmentos del código real, marcados con `# [lp:nombre]` … `# [/lp]`.

## Créditos

Este proyecto reutiliza y adapta código de dos trabajos de grado anteriores (detalle por archivo en [`CREDITS.md`](CREDITS.md)):

- Peña Jaime, J. P. (2026). *Implementación de un modelo afectivo para el robot NAO V6 en interacciones sociales* [Trabajo de grado de pregrado, Universidad de los Andes]. https://hdl.handle.net/1992/78289 · Código: https://github.com/juanppjaime/ArquitecturaEmocionalNAO
- Murillo Cristancho, N. M. (2026). *Asistente Personal basado en robot NAO usando Interacción Humano-Robot* [Trabajo de grado de pregrado, Universidad de los Andes]. https://hdl.handle.net/1992/79467 · Código: https://github.com/nicolas23589/PersonalAgentNAO (fork del repositorio de Peña)

## Licencia

Este repositorio se publica con fines académicos. Si deseas reutilizar código o extender el sistema, por favor cita el proyecto y conserva los créditos correspondientes, incluidos los de los proyectos de origen listados en `CREDITS.md`.
