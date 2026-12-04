# Fase 5b: la app del micrófono en el celular

## Qué resuelve

El micrófono de mano dependía de un modelo que, silenciado, entregara ceros digitales, o de un operador atento a marcar cada intento. La fase 5b lo reemplaza por una app web que corre en un celular o una tableta que rota entre los estudiantes:

- un botón grande de "mantener presionado para hablar";
- un estado grande con color (Conectando, Listo, Te escucho, Procesando, Hablando el robot o Error, con la causa en una frase), el puesto o turno actual y la última frase transcrita;
- una barra de nivel para saber que el micrófono capta, y un botón que cambia de texto según el estado y, cuando no se puede usar, dice por qué;
- el audio del intento va al `mic_client` del Mac, que sigue transcribiendo con Whisper y publicando `/veoveo/asr` como antes.

Los modos de ceros y manual quedan como respaldo con un micrófono físico (`docs/lp/fase-5.md`).

Los requisitos funcionales (RF) y no funcionales (RNF) son los de `docs/diseno.md` § Requisitos.

| Requisito | Qué cubre esta fase |
|---|---|
| RF6 | Turnos por puesto: la app muestra el puesto y solo deja hablar en el turno abierto |
| RNF1 | El mute se publica al soltar el botón, antes de recibir el audio |
| RNF4 | El audio vive en memoria del celular y del Mac; no sale de la red del router ni se escribe a disco |

El contrato está en el diseño: § Cambios aprobados pendientes de integrar, punto 6, e interfaces `/veoveo/mic_event`, `/veoveo/turn` y `/veoveo/asr` en § Interfaces. La guía para usarla en el salón está en `docs/mic_web.md`.

## Decisiones de implementación

| Decisión | Por qué |
|---|---|
| El `mic_client` sirve la página y su API por HTTPS, desde el mismo origen | `getUserMedia` exige un contexto seguro. Si la página hablara directo con rosbridge, haría falta otro certificado para rosbridge: una página HTTPS no puede abrir un WebSocket sin TLS |
| La página vive en `host/console/` (`mic.html`), junto a la consola | Es lo que pide el diseño, y el servidor de la app sirve también la consola por HTTPS |
| Servidor con la librería estándar (`http.server` y `ssl`), un hilo por conexión, y el *handshake* TLS en ese hilo | Sin dependencias nuevas. Un cliente que no habla TLS no bloquea al resto |
| El estado llega a la página por Server-Sent Events (SSE), no por consultas periódicas | La página cambia apenas abre un turno, con una sola conexión |
| Presionar publica el unmute; soltar publica el mute **antes** de leer el audio | El reloj de latencia del `game_manager` arranca en el mute: subir el audio no debe sumarle tiempo |
| La página graba desde que se presiona, sin esperar la respuesta de `/api/presionar` | No se pierde el comienzo de la frase. Si el servidor dice que no (no hay turno), el audio se descarta |
| AudioWorklet copia los bloques y responde "fin" después del último | `ScriptProcessorNode` está obsoleto. El "fin" ordenado garantiza que la página tenga todo el audio antes de mandarlo |
| La página remuestrea a 16 kHz por interpolación lineal y manda int16 | Es lo que espera Whisper y reduce el envío a un tercio. Para voz alcanza: el filtro antialias del navegador ya actuó |
| Se reutiliza `GestorTurnos` del `mic_client` | Los requisitos del `game_manager` (un intento por turno, nada de un turno cerrado) se cumplen igual que con el micrófono físico |
| Un audio ilegible o vacío publica un asr vacío | El turno no queda colgado esperando una transcripción |
| "Procesando" solo mientras el juego espera o juzga ese intento | Si la ronda terminó, la página vuelve a "Espera tu turno" |
| "Hablando el robot" sale del estado del juego (`/veoveo/state`, que el `mic_client` ya escucha) y no de un tópico nuevo | El `mic_client` agrega `juego` y `ultima` a su propia API (`/api/estado`); los tópicos no cambian |
| La barra de nivel lee el micrófono con un `AnalyserNode` todo el tiempo, grabe o no | Así se ve que capta antes de presionar; se dibuja a unos 15 cuadros por segundo para no gastar batería |
| La última frase de un puesto sin registro no se muestra | El puesto no deja registro; la pantalla tampoco debe mostrar lo que dijo |
| El certificado se crea con mkcert si está; si no, autofirmado con openssl | Con la CA de mkcert instalada en el celular no hay advertencias; sin ella, la app funciona igual tras aceptar la advertencia |
| `--modo web` es el modo por defecto del `mic_client` | Es el flujo del estudio; ceros y manual se piden explícitamente |

## Recorrido por el código

### La página

Lo que la página muestra depende del estado que manda el `mic_client` y de tres cosas de la propia página: si el micrófono está activo, si hubo un error (permiso, sin micrófono o página no segura) y si la conexión con el Mac está viva:

<<<host/console/mic-logica.js#mic-vista>>>

Presionar empieza a grabar y avisa al Mac; soltar cierra la grabación, convierte el audio y lo manda:

<<<host/console/mic.js#mic-presionar>>>

<<<host/console/mic-logica.js#mic-remuestrear>>>

### El `mic_client` en modo web

El estado para la página sale del turno abierto y del último `/veoveo/state`:

<<<host/mic_client/mic_client/cliente.py#mic-web-estado>>>

Presionar y soltar pasan por el mismo `GestorTurnos` que el micrófono físico:

<<<host/mic_client/mic_client/cliente.py#mic-web-presionar>>>

### El servidor HTTPS

<<<host/mic_client/mic_client/web.py#mic-web-api>>>

<<<host/mic_client/mic_client/web.py#mic-web-sse>>>

### Modo nombres

Si la sesión es por nombres, el celular dice a quién le toca: `/veoveo/turn` trae `nombre` y el `mic_client` lo guarda en memoria (los últimos turnos, para la frase transcrita), y de `/veoveo/state` toma quién sigue apenas el juego lo elige, antes de abrir el turno. Son `_turno_web` y `_siguiente_web`, al final del fragmento de `estado_web` de arriba. La página muestra "Ana: tu turno" o "Sigue Ana: pásale el celular". El `asr` que vuelve al juego no lleva el nombre, y el log del `mic_client` solo escribe el `turn_id`. En modo puestos todo sigue igual: sin `nombre` ni `siguiente`, la página dice "Puesto 3".

## Cómo se prueba

| Prueba | Qué cubre |
|---|---|
| `host/console/test/mic-logica.test.js` | Unión de bloques, remuestreo desde 48 y 44,1 kHz, conversión a int16 y qué muestra la página en cada estado, también en modo nombres |
| `host/mic_client/test/test_web.py` | Presionar y soltar publican unmute, mute y asr; el mute sale antes de leer el audio; sin turno o de otro turno no graba; un intento por turno; turno cerrado mientras graba; audio ilegible; estado para la página (con el nombre del turno y quién sigue en modo nombres) y SSE. El servidor HTTPS de punta a punta con un certificado temporal: archivos, API, eventos y que no sirve nada fuera de `host/console/` |
| `make cierre-fase5` (`scripts/cierre_fase5.py`) | La app real contra el juego |
| `make cierre-fase5-ceros` (`scripts/cierre_fase5_ceros.py`) | El respaldo con micrófono físico en modo ceros |

La prueba de cierre lanza el juego con rosbridge y corre en el Mac el `mic_client` en modo web, con faster-whisper y un certificado creado para la prueba. Abre `mic.html` en Chrome sin ventana, por HTTPS, con `scripts/navegador_mic.mjs`. Lo único falso es el micrófono: `getUserMedia` devuelve un nodo de Web Audio que reproduce frases inventadas sintetizadas con `say`.

<<<scripts/navegador_mic.mjs#mic-falso>>>

El estudiante simulado espera su puesto en la pantalla, mantiene presionado el botón mientras habla y lo suelta:

<<<scripts/cierre_fase5.py#cierre5-estudiante>>>

En la ronda 1, el operador salta la ronda mientras el botón sigue abajo, y la prueba verifica que no salgan ni el mute ni el asr de ese turno. Después revisa el JSONL y lo que mostró la página:

<<<scripts/cierre_fase5.py#cierre5-verificar>>>

**Lo que no cubre:** un celular real en la red del router (Safari en iOS, Chrome en Android), la CA de mkcert instalada en el celular, el micrófono del celular en el ruido de un salón y la latencia de subir el audio por wifi.

## Estado

**Funciona:** la app completa contra el juego sin robot, en Chrome, por HTTPS, con Whisper real.

**Falta, en el salón:**
- Probar con los celulares o tabletas que se van a usar y la red del router propio.
- Medir el WER (*word error rate*) con el micrófono del celular a la distancia en que hablan los estudiantes.

**Riesgos abiertos:**
- Cualquier dispositivo en la red del router puede abrir la app y hablar en el turno abierto. La red es propia y cerrada; si hiciera falta, se puede agregar un código por sesión.
- Si se cambia de red, la IP del Mac cambia y hay que rehacer el certificado (`make mic-cert MIC_CERT_ARGS="--forzar"`).
- Un celular con la pantalla bloqueada pierde la conexión: hay que desactivar el bloqueo automático.
