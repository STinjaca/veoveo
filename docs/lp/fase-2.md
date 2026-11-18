# Fase 2: proveedor genai y cámara del vision_node

## Qué resuelve

Hasta aquí, todo lo que el diseño pide a la nube corría contra mocks. Esta fase conecta las tres interfaces con Gemini real por el SDK oficial `google-genai`: la detección y la pista 1 (`VisionProvider`), el juez (`JudgeLLM`) y la pista 2 (`ClueLLM`). También le da cámara al `vision_node`: guarda el último frame en memoria y lo manda a la detección como JPEG.

Los requisitos funcionales (RF) y no funcionales (RNF) son los de `docs/diseno.md` § Requisitos.

| Requisito | Qué cubre esta fase |
|---|---|
| RF2 | Detección en conjunto cerrado con Gemini sobre el frame de cada zona |
| RF4, RF5 | Pista 1 desde la imagen y pista 2 con los intentos fallidos, generadas por Gemini |
| RNF1 | Cada llamada tiene el plazo `juez.llm_timeout_s`, reintentos incluidos |
| RNF3 | Una llamada que falla o vence cae al respaldo determinista ya implementado, con `degradado: true`; el preflight hace una llamada real por servicio y avisa |
| RNF4 | Los frames se quedan en memoria; la key no llega a logs, eventos ni excepciones |
| RNF6 | El backend (AI Studio o Vertex AI) sale del entorno: el mismo código en el Mac, en Docker y en el portátil Ubuntu |

El contrato está en el diseño: prompts en § Prompts, configuración en § `session.yaml`, cámara y detección en § `vision_node`, juez en § `game_manager` › Juez de intentos, eventos en § Registro de datos y resiliencia en RNF3. Cómo conseguir las credenciales y cómo instalar el SDK está en `docs/gcp.md`.

## Decisiones de implementación

| Decisión | Por qué |
|---|---|
| Un modelo por interfaz en `session.yaml` (`vision`, `pista1`, `pista2`, `juez`) y, opcional, un `razonamiento` por interfaz | La detección y la pista 1 necesitan imagen; el juez y la pista 2 son solo texto y conviene un modelo más liviano. `gemini-3.8-flash` no acepta `thinking_level: minimal`, y Flash-Lite sí |
| Con `genai`, falta un modelo o una credencial → error al crear el proveedor | Una sesión nunca debe caer en el mock ni en un modelo por defecto sin que nadie lo note |
| El backend sale solo de las variables de entorno que lee el SDK | Cambiar de AI Studio a Vertex AI no toca código ni `session.yaml` (RNF6) |
| El SDK se importa al crear el primer cliente, no al importar el módulo | `make test`, colcon y el proveedor mock no lo necesitan |
| Una sola clase, `TransporteGenai`, toca el SDK; los tests la reemplazan por un transporte falso | Los tests cubren los esquemas, los reintentos y el saneo sin red |
| El plazo de cada llamada lo impone el cliente con un hilo, no el timeout HTTP | El SDK manda el timeout como cabecera `X-Server-Timeout`, y la API rechaza con 400 cualquier plazo menor a 10 s. La petición lleva 10 s y el cliente deja de esperarla cuando vence `juez.llm_timeout_s` |
| Los 503 y 504 se reintentan, pero todos los intentos caben en el plazo de la llamada | Son saturación pasajera del servicio. Si ya no queda tiempo para otro intento, la llamada falla y entra el respaldo con `degradado: true`. El 429 (cuota) y los 4xx no se reintentan: repetirlos no sirve |
| Los reintentos del SDK están apagados | El SDK no conoce el plazo del juego |
| Todo error pasa por `sanear` antes de salir del módulo, y se relanza con `from None` | La key no puede llegar a un evento, un log ni una traza: ni en el mensaje ni en la excepción original |
| Esquemas JSON con `enum` de los ids del catálogo | Gemini no puede responder un objeto que no existe. El juez igual revisa el id, por si acaso |
| La detección ignora ids fuera del catálogo y cajas mal formadas | Un objeto visible con caja inválida queda visible y sin caja; la pista 1 usa la imagen completa |
| El `vision_node` guarda el último `sensor_msgs/Image` sin decodificar y lo pasa a JPEG solo al detectar | Decodificar cada frame que llega gastaría CPU sin necesidad |
| Un frame de más de `frame_max_edad_s` (2 s) no se usa | Sería de otra pose de la cabeza. Sin frame, la detección de esa zona falla y entra el respaldo de la calibración |
| El JPEG de cada zona se guarda para la pista 1 y las cajas de una zona se borran en cada detección | La pista 1 mira el mismo frame que la detección; una caja de la ronda anterior no se reutiliza |
| El preflight llama en paralelo a los tres servicios | La verificación tarda lo que la llamada más lenta, no la suma |
| `barrido_zona` registra el modelo y la versión del prompt de la detección | Cada llamada a Gemini queda reproducible, como las del juez y las pistas |
| El SDK se instala en un volumen propio (`veoveo_pydeps`) con la versión fija de `veoveo/requirements-genai.txt` | La imagen `sinfonia-ros2:jazzy` es compartida y no se modifica |

## Recorrido por el código

### Configuración: un modelo por interfaz

`session.yaml` trae un modelo por interfaz y su nivel de razonamiento. La fábrica los valida:

<<<veoveo/veoveo/core/providers.py#modelos>>>

Con `provider: genai`, la fábrica arma un solo cliente y lo comparte entre las tres interfaces:

<<<veoveo/veoveo/core/providers.py#make-providers>>>

### Backend y credenciales

El backend se decide con la misma regla que el SDK. Si falta algo, el error dice qué variable falta, nunca su valor:

<<<veoveo/veoveo/core/genai_provider.py#backend>>>

### La única clase que toca el SDK

`TransporteGenai` arma la petición: JSON con esquema, temperatura del prompt, nivel de razonamiento y la imagen como parte binaria. El timeout HTTP nunca baja de 10 s, por la restricción de la API:

<<<veoveo/veoveo/core/genai_provider.py#transporte>>>

### Plazo y reintentos

`ClienteGemini.json` es la ruta de todas las llamadas. Cada intento corre en un hilo y se espera solo lo que queda del plazo. Un 503 o 504 se reintenta si queda tiempo; si no, la llamada falla con un mensaje saneado y el llamador usa el respaldo:

<<<veoveo/veoveo/core/genai_provider.py#reintentos>>>

El juez (`Judge`) y la pista 2 (`GeneradorPista2`) ya tenían su propio plazo y su respaldo: cuando `ClienteGemini` falla, decide el juez determinista o la regla del guion, con `degradado: true` (`docs/lp/fase-4b.md` y `docs/lp/fase-4c.md`).

### Esquemas de salida

<<<veoveo/veoveo/core/genai_provider.py#esquemas>>>

### Cámara y frame en memoria

El nodo guarda el último mensaje de la cámara. Al detectar una zona, lo convierte a JPEG en memoria. Ese frame se guarda para la pista 1 de la zona y nunca se escribe a disco:

<<<veoveo/veoveo/nodes/vision_node.py#frame-jpeg>>>

### Preflight

Antes de iniciar, el `game_manager` hace una llamada real mínima con el modelo de cada servicio. La visión además exige el servicio `/veoveo/detect`:

<<<veoveo/veoveo/nodes/game_manager.py#preflight>>>

## Cómo se prueba

- `test_genai_provider.py` (sin red, con transporte y reloj falsos):
  - El backend sale del entorno, y si falta algo el error nombra la variable.
  - La key no aparece en ningún error ni en la causa de la excepción.
  - Los 503 y 504 se reintentan con el tiempo que queda, y nunca pasan del plazo. Un intento lento se corta en el plazo, con reloj real.
  - Los esquemas, la temperatura 0 y el razonamiento de cada interfaz.
  - La detección filtra ids y cajas, y sin frame no llama a la red.
  - El juez y la pista 2 registran modelo, versión del prompt, ms y error, y caen al respaldo.
  - La fábrica exige un modelo por interfaz y rechaza niveles de razonamiento desconocidos.
- `test_gemini_real.py` (marca `gemini`): una llamada real por interfaz y el preflight. Solo corre con `make test-gemini`; `make test` y colcon la saltan.
- `make probar-gemini`: la medición. Para cada interfaz cuenta las llamadas ok, los 429 (cuota), los 503 y 504 (saturación) y los vencimientos del plazo. Reporta la mediana y el p95 de las llamadas ok y la latencia del intento que respondió. También revisa la calidad: los objetos detectados en la imagen de prueba, las pistas que pasan el filtro y su límite de palabras, y los veredictos y reacciones del juez con frases inventadas. La imagen (`scripts/datos/objetos_prueba.png`) es un dibujo hecho por `scripts/imagen_prueba.py`, sin personas.

<<<scripts/probar_gemini.py#frases-juez>>>

- Las pruebas de cierre 4, 5, 6 y 7a corren con `provider: mock` y cubren que el preflight y el barrido sigan funcionando sin red.

**Lo que no cubre:** la cámara real de Orion (el formato del `sensor_msgs/Image` y su latencia por DDS), los prompts con fotos reales de los objetos del kit y la latencia en Vertex AI.

## Estado

**Funciona:**
- El proveedor `genai` completo detrás de las tres interfaces, con AI Studio.
- El juez y la pista 2 con `gemini-3.5-flash-lite` dan respuestas correctas en `make probar-gemini`. La única reacción mala nombraba el objeto, y el filtro la reemplazó por el banco.
- La detección y la pista 1 funcionan sobre la imagen de prueba. Con Flash-Lite encontraron los cinco objetos dibujados, con cajas correctas.

**Riesgos abiertos:**
- **Latencia en AI Studio.** Con el nivel gratis, el juez y la pista 2 con Flash-Lite tardan entre 3 y 6 s de mediana, y el p95 llega a 9 s. Con `juez.llm_timeout_s: 2`, casi todas las llamadas caen al respaldo. No es saturación: en esa medición no hubo ningún 503 ni 504. Hay que medir otra vez en Vertex AI antes de fijar el plazo.
- **Cuota del nivel gratis.** `gemini-3.8-flash` permite 20 llamadas por día y por modelo. Eso no alcanza para la visión de una sesión, que hace unas cuatro llamadas por ronda. Su calidad no se pudo medir en esta fase.
- **Cámara.** El tópico `/nao/camera/front/image_raw` y su codificación se confirman en Orion (prueba de cierre 🤖: detectar los 10 objetos desde las 3 poses).
