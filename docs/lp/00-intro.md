# Introducción

## Qué es

Veo veo es un juego para un salón de clase con el robot humanoide NAO V6 (Orion). El robot mira el salón, elige un objeto de un catálogo de diez y da hasta tres pistas. Los estudiantes adivinan por turnos, hablando por una app de micrófono en un celular que rota entre los puestos, y el robot juzga cada intento.

El sistema sirve a un estudio de factibilidad y descriptivo con un solo sistema, el del LLM, sin condición de comparación: si el juego aguanta un salón real, cómo lo percibe la clase y qué falla. Cada curso juega una ronda de práctica y 8 rondas.

La pista 1 la genera un LLM a partir de la imagen del objeto, la pista 2 la genera un LLM para descartar lo que la clase dijo sin acertar, y el robot reacciona a cada intento con la frase del juez. La pista 3 (la letra inicial) siempre sale de la ficha. El protocolo es **fijo y determinista**: una máquina de estados controla la ronda y no hay un agente LLM que decida qué hacer. La nube (Gemini Flash) interviene en puntos acotados: detectar y describir objetos durante el barrido, juzgar cada intento, generar la pista 2 y las reacciones.

Si la red o el LLM fallan, la ronda sigue con un respaldo determinista: la pista 1 de la ficha (el color), la pista 2 del guion inteligente (el atributo de la ficha que más descarta lo que la clase ya dijo), el juez determinista y frases de un banco. Esas rondas quedan marcadas `degradado: true` y se reportan como incidentes. Con `modo: guion`, solo para desarrollo sin red, el guion inteligente genera todas las frases, incluida la reacción a un fallo con lo que el objeto nombrado comparte con el escondido ("La manzana también es roja, pero no es").

## Cómo leer este documento

- **El código es la verdad.** Este documento no genera código: cita fragmentos del código real. Cada fragmento lleva la ruta y las líneas de donde sale, así que se puede abrir el archivo y seguir leyendo alrededor.
- En el código, un fragmento citable va entre un comentario de apertura `[lp:nombre]` y uno de cierre `[/lp]`. Si un fragmento citado desaparece, `make lp` falla en lugar de generar un documento desactualizado.
- Hay **un capítulo por fase**, que se escribe al cerrar la fase. Cada capítulo cuenta qué resuelve, en qué se aparta del diseño y por qué, recorre el código en el orden en que conviene leerlo, explica cómo se prueba y qué queda pendiente.
- El diseño de referencia está en `docs/diseno.md`. Cuando el código se aparta de él, el capítulo de la fase lo dice.

## Arquitectura

El sistema se monta sobre un stack que ya funciona en el laboratorio: Mac, Docker con ROS 2 (*Robot Operating System 2*) Jazzy, el bringup de SinfonIA (`naoqi_bringup2_SinfonIA`) y NAOqi en el robot, con los tópicos del robot bajo `/nao`. El micrófono y la consola corren en el Mac, fuera de Docker, y entran a ROS 2 por `rosbridge_server`.

| Componente | Dónde corre | Responsabilidad |
|---|---|---|
| `mic_client` | Mac | Sirve la app del micrófono por HTTPS, recibe el audio de cada intento (o lo graba de un micrófono físico, como respaldo), pasa la voz a texto (STT, *speech-to-text*) con Whisper local y publica el texto |
| Consola web | Mac (navegador) | Vistas del tallerista (pausar, repetir, saltar) y del operador (corregir) |
| `rosbridge_server` | Docker | Puente WebSocket entre el host y ROS 2 |
| `game_manager` | Docker | Máquina de estados, catálogo, turnos, modo, juez y temporizadores |
| `vision_node` | Docker | Detección de objetos del catálogo; descripción del objeto y pista 1 |
| `behavior_renderer` | Docker | Ejecuta planes JSON (*JavaScript Object Notation*) en el robot: habla, cabeza, brazo, LED |
| `event_logger` | Docker | Un archivo JSONL (*JSON Lines*) por sesión, con un evento por línea |

Todo lo propio vive bajo `/veoveo`. Los tópicos llevan JSON dentro de `std_msgs/String`; la única interfaz compilada es el servicio de visión, porque tiene petición y respuesta.

| Nombre | De | A | Para qué |
|---|---|---|---|
| `/veoveo/turn` | `game_manager` | `mic_client` | Abre un turno de escucha |
| `/veoveo/asr` | `mic_client` | `game_manager` | Texto del intento y tiempos |
| `/veoveo/detect` | `game_manager` | `vision_node` | Servicio `Detect`: detectar o generar pistas |
| `/veoveo/plan` | `game_manager` | `behavior_renderer` | Plan de acciones del robot |
| `/veoveo/plan_done` | `behavior_renderer` | `game_manager` | Fin del plan |
| `/veoveo/plan_progress` | `behavior_renderer` | `game_manager` | El robot empezó a hablar (para la latencia) |
| `/veoveo/mic_event` | `mic_client` | `game_manager` | Unmute y mute de cada intento |
| `/veoveo/control` | consola | `game_manager` | Comandos del tallerista y del operador |
| `/veoveo/state` | `game_manager` | consola | Estado de la ronda |
| `/veoveo/events` | todos | `event_logger` | Registro para el análisis |

El servicio `Detect` es el contrato entre el gestor y la visión. Con `target_id` vacío pide detecciones de una zona; con un objeto, pide sus pistas:

<<<veoveo_interfaces/srv/Detect.srv#detect>>>

## La ronda

El `game_manager` recorre siempre los mismos estados:

1. **Barrido:** el robot mira a la izquierda, al centro y a la derecha, y en cada pose pide detecciones.
2. **Elección:** une las detecciones, elige al azar un objeto visible no usado y prepara sus tres pistas.
3. **Coro:** "Veo, veo" y "Una cosita", con pausas para que responda la clase.
4. **Pista k**, **Espera intento** y **Juicio**, en ciclo: hasta tres pistas con hasta tres intentos cada una.
5. **Revelar:** el robot nombra el objeto, lo mira y lo señala.
6. **Retiro:** el objeto se marca como usado y se pasa a la siguiente ronda.

La ronda termina con un acierto, con "nos rendimos", con nueve fallos o a los 3,5 minutos. Toda la visión ocurre antes del coro, así que durante las pistas y los intentos el único trabajo en línea es transcribir y juzgar.

## Núcleo sin ROS y proveedores intercambiables

La lógica del juego vive en `veoveo/core/`, en Python puro, y se prueba con `pytest` sin ROS. Los nodos son wrappers delgados que traducen mensajes a llamadas al núcleo.

Lo que depende de la nube se esconde detrás de tres interfaces: `VisionProvider` (detección y pista 1), `JudgeLLM` (el juez) y `ClueLLM` (la pista 2). `config/session.yaml` elige la implementación con `modelos.provider`: `mock` funciona sin red ni credenciales, y `genai` usa Gemini con un modelo por interfaz (AI Studio en desarrollo, Vertex AI en sesión; `docs/lp/fase-2.md`).

La visión se pide por zona y devuelve una detección por objeto del catálogo. El frame es opaco para la interfaz y nunca se escribe a disco:

<<<veoveo/veoveo/core/vision.py#vision-provider>>>

El LLM del juez responde con el objeto nombrado (un id del catálogo o nada), si el intento es ambiguo y la frase que dirá el robot. Si falla o no responde a tiempo, decide un juez determinista:

<<<veoveo/veoveo/core/judge_llm.py#judge-llm>>>

## Reglas que no se rompen

- Ninguna llamada a visión durante las pistas y los intentos.
- Menos de 3 s desde que el estudiante silencia el micrófono hasta que el robot empieza a responder.
- Una falla de red no detiene la ronda: el juego sigue en modo degradado (juez determinista, frases del banco, elección por calibración y pistas de la ficha), y la ronda queda marcada.
- Los frames nunca se escriben a disco; el audio se guarda solo con consentimiento.
- El robot no camina: está de pie y solo mueve la cabeza y los brazos.
- Lo que cambia entre sesiones va en archivos YAML (*YAML Ain't Markup Language*) y prompts, no en el código.

## Mapa de fases

| Fase | Contenido | Necesita el robot |
|---|---|---|
| 1 | `look_at` y `point_at` | Sí |
| 2 | `vision_node` y proveedor `genai` (Gemini) | Sí (con mock antes) |
| 3 | `behavior_renderer`: `look_at`, `point_at`, `wait`, `breathing`, `eyes_spin`, gestos, `plan_done` y `plan_progress` | Sí (con mock antes) |
| 4 | `game_manager` | No |
| 4b | Juez con LLM, resiliencia y expresividad | No |
| 4c | Guion inteligente y pistas del LLM: modo por sesión, pistas, respaldo y latencia | No |
| 4d | Un solo sistema: modo llm o guion por sesión | No |
| 4e | Juez híbrido, puestos sin registro, filtro de tono, postura, temperatura y muletilla | No (temperatura real en Orion) |
| 5 | `mic_client` y Whisper | No (micrófono real al final) |
| 5b | App del micrófono en el celular, por HTTPS | No (celular real al final) |
| 6 | Consola y rosbridge | No |
| 7 | `event_logger` y piloto | El piloto, sí |

Sin acceso al robot ni a Vertex AI, primero se avanzan las fases que no los necesitan, con un renderer falso y el proveedor mock.

## Glosario

| Término | Significado |
|---|---|
| ADC (*Application Default Credentials*) | Mecanismo de Google Cloud para encontrar las credenciales de un programa sin ponerlas en el código: un archivo JSON indicado por `GOOGLE_APPLICATION_CREDENTIALS` o el que deja `gcloud auth application-default login` |
| AI Studio | Servicio de Google para usar Gemini con una API key. veoveo lo usa solo en desarrollo, con imágenes de prueba |
| *Append* | Modo de apertura de un archivo que escribe al final sin borrar lo que ya tenía |
| AudioWorklet | Código de audio que el navegador corre en un hilo propio. La app del micrófono lo usa para copiar el audio mientras el botón está presionado |
| CDN (*content delivery network*) | Red de servidores que entrega archivos estáticos como bibliotecas de JavaScript. La consola no la usa: roslibjs va en el repo |
| Ceros digitales | Lo que entrega un micrófono silenciado por hardware: muestras exactamente en cero. Un micrófono activo siempre tiene algo de ruido, así que los ceros marcan el mute sin umbral de voz |
| ClueLLM | Interfaz que genera la pista 2 con un LLM, solo con texto: rasgos del objeto, pista 1 e intentos fallidos |
| colcon | Herramienta que compila y prueba los paquetes de un workspace ROS 2 |
| Comparación local | La parte del juez que corre sin red: comandos, coincidencia exacta y similitud contra nombres y sinónimos del catálogo |
| Curso | Grupo de estudiantes que juega una sesión. Se registra con un código, nunca con nombres |
| DDS (*Data Distribution Service*) | Middleware de publicación y suscripción sobre el que corre ROS 2. Los nodos se descubren dentro del mismo `ROS_DOMAIN_ID` |
| Determinista (juez) | El juez sin LLM: comandos, coincidencia exacta y similitud de cadenas. Es la comparación local del juez híbrido y el respaldo del LLM |
| DOM (*Document Object Model*) | El árbol de elementos de una página web, que el JavaScript lee y modifica |
| Esquema JSON (*JSON Schema*) | Descripción de la forma que debe tener un JSON. Se le pasa a Gemini para que su respuesta tenga exactamente los campos pedidos |
| Efecto | Lo que la máquina de estados le pide al nodo que haga: publicar un plan, abrir un turno, registrar un evento |
| Fin de habla | Cómo sabe el renderer que el robot terminó una frase: el servicio `say` bloquea (`bloqueante`) o se espera la duración estimada (`duracion`) |
| Flash / Flash-Lite | Familias de modelos de Gemini pensadas para baja latencia; Flash-Lite es la más liviana |
| *Flush* / *fsync* | Vaciar el buffer del programa hacia el sistema operativo / forzar que el sistema operativo lo escriba en el disco |
| FSM (*finite state machine*) | Máquina de estados finitos. En el texto se dice "máquina de estados"; FSM queda para nombres de código (`fsm.py`, `SessionFSM`) |
| Gemini | Familia de modelos de Google. veoveo la usa para la visión, el juez y las pistas |
| Guion inteligente | Módulo determinista sobre el catálogo: pista 2 por regla (el respaldo en modo llm) y, en modo guion, plantilla de reacción con lo que comparten el objeto nombrado y el escondido |
| Juez híbrido | La comparación local decide si encuentra un solo candidato y no hay negaciones ("no", "ni", "tampoco"); si no, decide el LLM. El veredicto registra `via: local` o `via: llm` |
| HTTPS / TLS (*Transport Layer Security*) | HTTP cifrado. El navegador solo da el micrófono a páginas servidas por HTTPS; la app usa un certificado local |
| Hilo (*thread*) | Ejecución en paralelo dentro de un mismo proceso. El juez llama al LLM en un hilo para cumplir su plazo |
| HTTP (*Hypertext Transfer Protocol*) | Protocolo de la web. `make consola` sirve la consola por HTTP para abrirla desde otro dispositivo |
| *initial_prompt* | Texto que se le da a Whisper antes del audio para sesgar su vocabulario; en veoveo, los nombres y sinónimos del catálogo |
| JSON (*JavaScript Object Notation*) | Formato de texto para datos estructurados. Los tópicos de veoveo llevan JSON dentro de `std_msgs/String` |
| JSONL (*JSON Lines*) | Un objeto JSON por línea. Es el formato del registro de eventos |
| LED | Diodo emisor de luz; aquí, los ojos del robot |
| LLM (*large language model*) | Modelo de lenguaje grande. En veoveo es el juez de los intentos, restringido a los ids del catálogo, y genera las reacciones del robot |
| mkcert | Herramienta que crea una autoridad de certificación local y certificados firmados por ella. Si su CA se instala en el celular, la app abre sin advertencias |
| Mock | Implementación falsa de un proveedor, para trabajar sin cámara, sin red o sin robot |
| Modo | `modo` de `session.yaml`: `llm` es el sistema del estudio; `guion`, solo para desarrollo sin red, hace que el guion inteligente genere todas las frases |
| Modo degradado | Lo que pasa cuando la red falla: decide el juez determinista, las frases salen del banco, la pista 2 sale de la regla del guion y la visión se reemplaza por la calibración. Los eventos llevan `degradado: true` |
| NAOqi | Sistema del robot NAO que expone voz, motores, cámara y LED |
| NAOqi falso | Nodo de la prueba de cierre de la fase 3 que ofrece los servicios y tópicos de SinfonIA bajo `/nao` y registra cuándo llega cada llamada y cuándo suena cada frase |
| NAT (*network address translation*) | Traducción de direcciones de red. La red de Docker en el Mac pasa por NAT, que ya bloqueó el audio del driver del robot; por eso el micrófono corre en el host |
| Nodo, tópico, servicio | Proceso de ROS 2; canal de publicación y suscripción; llamada con petición y respuesta |
| Plan | Lista de acciones del robot (`say`, `look_at`, `point_at`, `set_leds`, `wait`, `breathing`, `eyes_spin`, `play_animation`, `go_to_posture`) que ejecuta el `behavior_renderer` |
| Playwright | Biblioteca que controla un navegador desde un programa. La prueba de cierre de la consola la usa con Chrome sin ventana |
| Preflight | Verificación de la conexión antes de iniciar la sesión. Avisa si algo falla, pero no bloquea |
| Puerto | Interfaz abstracta por la que el núcleo habla con algo externo; el `Robot` del renderer, que el nodo implementa con ROS 2 y los tests con un robot falso |
| QoS (*quality of service*) | Política de entrega de un tópico en ROS 2. `/veoveo/state` usa *transient local*: quien se suscribe tarde recibe el último estado |
| RF / RNF | Requisito funcional / requisito no funcional, numerados en `docs/diseno.md` § Requisitos |
| ROS 2 (*Robot Operating System 2*) | Marco de software para robots: nodos que se comunican por tópicos y servicios |
| rosapi | Nodo que viene con rosbridge y responde preguntas sobre el grafo de ROS 2, como quién está suscrito a un tópico |
| rosbridge | Puente WebSocket entre ROS 2 y programas fuera de ROS, como la consola web y el `mic_client` |
| roslibjs | Biblioteca de JavaScript que habla con rosbridge desde el navegador: suscribirse, publicar y llamar servicios |
| roslibpy | Biblioteca de Python que habla con rosbridge: la usa el `mic_client` para recibir turnos y publicar intentos |
| SSE (*Server-Sent Events*) | Conexión HTTP que el servidor mantiene abierta para mandar mensajes a la página. El `mic_client` la usa para avisar a la app de cada turno |
| SDK (*software development kit*) | Biblioteca oficial para usar un servicio desde un programa; aquí `google-genai` |
| Semilla | Número que fija una secuencia de elecciones al azar, para poder repetirla. Se registra en los eventos |
| STT (*speech-to-text*) | Paso de voz a texto. En veoveo lo hace Whisper, localmente en el Mac |
| *Thinking level* | Nivel de razonamiento interno de los modelos Gemini 3 (`minimal`, `low`, …). Más razonamiento suma latencia. En `session.yaml` es `modelos.razonamiento` |
| Tiempo activo | Tiempo de reloj menos las pausas. Con él se miden los 3,5 min de la ronda y los 30 s sin unmute |
| Unmute / mute | El inicio y el fin de un intento: presionar y soltar el botón de la app (o activar y silenciar un micrófono físico) |
| UTF-8 | Codificación de texto que admite tildes, eñes y signos como ¿ y ¡ |
| Vertex AI | Plataforma de Google Cloud para usar Gemini con el proyecto del laboratorio y credenciales ADC. Es el backend de las sesiones |
| WER (*word error rate*) | Tasa de error de palabra de una transcripción: sustituciones, inserciones y borrados sobre las palabras dichas |
| Whisper | Modelo de voz a texto de OpenAI. veoveo lo corre localmente con mlx-whisper (Apple Silicon) o faster-whisper (CPU) |
| YAML (*YAML Ain't Markup Language*) | Formato de configuración legible. Todo lo que cambia entre sesiones va en archivos YAML |
