# Créditos

Este proyecto reutiliza código de dos proyectos de grado de Ingeniería de Sistemas y Computación de la Universidad de los Andes. Los años de las citas son los de publicación del trabajo de grado en el repositorio institucional. Los dos repositorios de código se publican con la misma licencia académica:

> Este repositorio se publica con fines académicos.
> Si deseas reutilizar código o extender el sistema, por favor cita el proyecto y conserva los créditos correspondientes.

## Proyectos de origen

### Peña (2026): modelo afectivo para NAO V6

Peña Jaime, J. P. (2026). *Implementación de un modelo afectivo para el robot NAO V6 en interacciones sociales* [Trabajo de grado de pregrado, Universidad de los Andes]. https://hdl.handle.net/1992/78289

- Autor: **Juan Pablo Peña Jaime**
- Repo: https://github.com/juanppjaime/ArquitecturaEmocionalNAO
- Commit de referencia: `af42b33522d8eec01772cc737c2591c1560c061d`
- Qué se reutilizará: `behavior_renderer`, `context_node` y la función `transcribe` de `speech_2_text_node`.

### Murillo (2026): asistente personal con tool-calling

Murillo Cristancho, N. M. (2026). *Asistente Personal basado en robot NAO usando Interacción Humano-Robot* [Trabajo de grado de pregrado, Universidad de los Andes]. https://hdl.handle.net/1992/79467

- Autor: **Nicolas Migul Murillo Cristancho** (nombre tal como aparece en el README de su repo; la cita formal usa las iniciales N. M.)
- Repo: https://github.com/nicolas23589/PersonalAgentNAO
- Commit de referencia: `03af86b8c180804e9d2a911ca4c02344d8739ecb`
- Qué se reutiliza: la idea de usar Gemini por Vertex AI y el patrón de componente Python dentro de un nodo. No se copia código de Murillo: el cliente es el SDK `google-genai`, con las credenciales de sus variables de entorno.

## Relación entre los repos

`PersonalAgentNAO` (Murillo) es un fork de `ArquitecturaEmocionalNAO` (Peña), con trabajo significativamente distinto. El commit `af42b33` (el último de Peña) está en la historia de los dos repos.

- Commits de Peña: usuario de git `juanppjaime` (los mismos 7 commits en ambos repos).
- Commits de Murillo: usuarios de git `nicolas23589` y `nicolas.23589`, solo en `PersonalAgentNAO`.

Por eso el repo de donde se copia un archivo no dice quién lo escribió. El crédito de cada archivo se decide por su autoría real, revisada con `git log --follow` y `git blame` en la copia local del repo:

| Autoría real del archivo | Crédito |
|---|---|
| De Peña, sin cambios de Murillo | Peña |
| De Peña, modificado por Murillo | Peña y Murillo, indicando qué aportó cada uno |
| Nuevo de Murillo | Murillo |

## Dependencias (no se copian)

- SinfonIA: `naoqi_bringup2_SinfonIA` y los paquetes `naoqi_*` se usan como dependencias del workspace ROS 2.
- `rosbridge_server` y `rosapi` (RobotWebTools): dependencias del workspace ROS 2, ya instaladas en la imagen.
- `playwright-core` (Microsoft, Apache-2.0): dependencia de desarrollo de la prueba de cierre de la consola, instalada con `npm ci` en `host/console/node_modules/` (ignorado por git).

## Bibliotecas de terceros incluidas

| Archivo aquí | Biblioteca y autores | Licencia | Origen | Cambios hechos aquí |
|---|---|---|---|---|
| `host/console/vendor/roslib.min.js` | roslibjs 1.4.1, RobotWebTools (copyright de Worcester Polytechnic Institute, Robert Bosch LLC y Yujin Robot), https://github.com/RobotWebTools/roslibjs | BSD; texto completo en `host/console/vendor/LICENSE-roslib.txt` | Paquete npm `roslib@1.4.1`, archivo `build/roslib.min.js` (SHA-256 `3c510df2bc04be9d5b07efafb01eb5f473d8a5092d93292351a715ca60daf9d6`) | Ninguno en el código: solo se agregó una primera línea de comentario con el origen y la licencia. Se incluye en el repo para que la consola funcione sin internet en el salón |

## Archivos copiados o adaptados

Cada archivo copiado o adaptado se registra aquí y conserva en su cabecera los créditos originales, más el proyecto de origen, los autores, la URL del repo, el commit, la ruta original y qué se cambió.

| Archivo aquí | Autor(es) y aporte de cada uno | Repo | Commit | Ruta de origen | Cambios hechos aquí |
|---|---|---|---|---|---|
| `host/mic_client/mic_client/stt.py` (`a_float` y `TranscriptorOpenAI.transcribir`) | Peña: la función `transcribe` (int16 a float y llamada a Whisper en español). El archivo de Peña no tiene cambios de Murillo en el repo de Peña; Murillo lo modificó después solo en su fork, y aquí no se usa esa versión | https://github.com/juanppjaime/ArquitecturaEmocionalNAO | `bdcebb7` | `src/speech_2_text/speech_2_text/speech_2_text_node.py` | La conversión es una función aparte que comparten tres backends (openai-whisper, faster-whisper, mlx-whisper); se agrega el `initial_prompt` con el catálogo; el error se propaga para registrarlo en lugar de devolver "" |
| `veoveo/veoveo/core/renderer.py` y `veoveo/veoveo/nodes/behavior_renderer.py` | Peña: todo el archivo de origen (cola de acciones, `_preprocess_actions`, `_ensure_posture`, `_parse_color`, `_infer_posture_from_anim` y las acciones `say`, `set_leds`, `go_to_posture`, `point_at` y `play_animation`). Según `git log --follow` y `git blame`, el archivo es de autoría única de Peña; Murillo solo le agregó en su fork la suscripción a `/tts/say`, que aquí no se usa | https://github.com/juanppjaime/ArquitecturaEmocionalNAO | `af42b33` | `src/behavior_renderer/behavior_renderer/behavior_renderer_node.py` | Lógica separada de ROS (`core/renderer.py`, puerto `Robot`, reloj inyectado); planes en orden con `plan_done` por plan en lugar de vaciar la cola; `say` siempre sincrónico con una estrategia de fin de frase y aviso `habla_inicio`; normalización al empezar el plan; sin `move_to`, sin ojos morados ni `/interaction/state`; acciones nuevas `look_at`, `wait`, `breathing` y `eyes_spin`; `point_at` con el brazo del lado del objeto y `play_animation` con nombres lógicos de `config/renderer.yaml` |
