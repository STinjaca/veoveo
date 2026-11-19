# Fase 5: el micrófono y la voz a texto (`mic_client`)

## Qué resuelve

El `mic_client` es el proceso del Mac que recibe los intentos. Cuando el `game_manager` abre un turno, sabe cuándo el estudiante empieza y termina de hablar, transcribe lo que dijo con Whisper en el Mac y publica el intento. En el estudio, el audio llega de la app del micrófono en un celular (`docs/lp/fase-5b.md`). Este capítulo cubre lo común (turnos, Whisper y rosbridge) y el respaldo con un micrófono físico conectado al Mac. No es un nodo de ROS 2 (*Robot Operating System 2*): corre fuera de Docker y entra por rosbridge con roslibpy, para que el audio no cruce el NAT (*network address translation*) de Docker y nunca salga del Mac.

Los requisitos no funcionales (RNF) son los de `docs/diseno.md` § Requisitos.

| Requisito | Qué cubre esta fase |
|---|---|
| RNF1 | La transcripción local y el aviso de mute antes de transcribir: el robot pasa a "pensando" mientras Whisper trabaja |
| RNF3 | La voz a texto no depende de la red |
| RNF4 | El audio solo vive en memoria; no se escribe a disco |

El contrato (tópicos y orden de los mensajes) está en `docs/diseno.md` § `mic_client` y § Interfaces, y los requisitos que impone el `game_manager` en `docs/lp/fase-4b.md` § Requisitos para el `mic_client`. Este capítulo cubre la implementación.

## Decisiones de implementación

| Decisión | Por qué |
|---|---|
| La lógica de turnos (`GestorTurnos`) es Python puro y devuelve efectos, como la máquina de estados del juego | Los requisitos del `game_manager` (orden de unmute, mute y asr, y el cierre de turnos) se prueban con `pytest` sin micrófono, sin Whisper y sin rosbridge |
| Detector de ceros digitales para el micrófono físico | Un micrófono de mano que, silenciado, entrega ceros exactos se distingue sin umbral de voz: activo siempre trae algo de ruido del salón. Las rachas mínimas (60 ms para abrir, 200 ms para cerrar) evitan que un bloque suelto abra o cierre un intento |
| Modo manual como respaldo: el operador marca inicio y fin desde la consola (`/veoveo/mic_manual`) | Es el respaldo que pide el diseño si el micrófono comprado no entrega ceros |
| Un intento por turno y un máximo de 15 s | Si alguien deja el micrófono activo, el intento se cierra solo y el turno no queda colgado |
| Si llega `{turn_id, cerrar: true}`, se descarta lo grabado; si Whisper ya está transcribiendo, el resultado se ignora | El `game_manager` cierra turnos al saltar, al vencer los 30 s o al corregir un veredicto. Un `asr` tardío no debe juzgarse |
| Whisper corre en un hilo propio, un intento a la vez; el audio y los turnos, en otro | La lectura del micrófono no se detiene mientras se transcribe. El modelo se carga una sola vez al arrancar |
| Tres backends: mlx-whisper (GPU de Apple Silicon), faster-whisper (CTranslate2 en CPU) y openai-whisper (el de Peña). `--backend auto` elige mlx en Apple Silicon y faster en lo demás | faster-whisper corre igual en el portátil Ubuntu del laboratorio (RNF6); en el Mac, mlx es varias veces más rápido con el mismo resultado |
| `modelos.stt: mlx-small` en `session.yaml`; fuera de Apple Silicon se usa faster-base. `--backend` y `--modelo` lo reemplazan | Con voz sintética, small reconoce más objetos; en CPU tarda cerca de 1 s, que sumado al juez se come el presupuesto de 3 s de RNF1. La elección es provisional hasta medir con voces reales |
| `initial_prompt` con los nombres y sinónimos de todo el catálogo y las frases para rendirse | Sesga a Whisper hacia el vocabulario del juego, como pide el diseño |
| El transporte (rosbridge) se inyecta | Los tests usan un transporte falso; el cliente real usa roslibpy |
| El texto transcrito no se imprime en el log salvo con `--verbose` | El terminal del Mac también es un lugar donde podría quedar lo que dijo un puesto sin registro |
| Entorno propio en `host/mic_client/.venv` con versiones fijas (`make mic-deps`) | El `mic_client` corre en el host, no en la imagen de ROS; sus dependencias (Whisper, sounddevice) no se mezclan con el Python del sistema |

La conversión del audio y la llamada a Whisper están adaptadas de la función `transcribe` de Peña; el detalle está en `CREDITS.md`.

## Recorrido por el código

### Turnos

`/veoveo/turn` abre un turno o cierra el que indica. Un turno nuevo reemplaza al anterior:

<<<host/mic_client/mic_client/turnos.py#mic-turno>>>

Con un turno abierto, el unmute empieza a grabar y avisa al `game_manager`; el mute avisa antes de transcribir y entrega el audio:

<<<host/mic_client/mic_client/turnos.py#mic-unmute-mute>>>

Cuando Whisper termina, se publica el intento, salvo que el turno se haya cerrado mientras tanto:

<<<host/mic_client/mic_client/turnos.py#mic-asr>>>

### Detección del mute

<<<host/mic_client/mic_client/detector.py#detector-ceros>>>

### Los hilos

El hilo de audio pasa cada bloque por el detector y por el gestor de turnos, bajo un lock que comparte con los mensajes de rosbridge:

<<<host/mic_client/mic_client/cliente.py#bucle-audio>>>

El hilo de Whisper toma un intento a la vez. Si Whisper falla, publica un texto vacío para que el turno no quede sin respuesta:

<<<host/mic_client/mic_client/cliente.py#bucle-whisper>>>

### Whisper

El audio se convierte de enteros de 16 bits a reales en [-1, 1], como hacía Peña:

<<<host/mic_client/mic_client/stt.py#a-float>>>

Con openai-whisper, la llamada queda como la de Peña, más el `initial_prompt`:

<<<host/mic_client/mic_client/stt.py#transcriptor-openai>>>

<<<host/mic_client/mic_client/stt.py#prompt-catalogo>>>

El backend y el modelo salen de `modelos.stt` en `session.yaml`, y se ajustan a la máquina: la misma configuración sirve en el Mac y en el portátil Ubuntu (RNF6):

<<<host/mic_client/mic_client/stt.py#stt-config>>>

<<<host/mic_client/mic_client/stt.py#elegir-backend>>>

### El respaldo manual en la consola

<<<host/console/logica.js#mic-manual>>>

## Cómo se prueba

| Prueba | Qué cubre |
|---|---|
| `host/mic_client/test/` (`make test-mic`, dentro de `make test`) | Orden de unmute, mute y asr; un intento por turno; cierre del turno mientras graba y mientras transcribe; turno nuevo que reemplaza al anterior; máximo de duración; detector de ceros (cortes cortos, ruido de fondo, umbral) y manual; conversión del audio; prompt con el catálogo real; el cliente completo con un transporte falso en los modos de ceros y manual |
| `host/console/test/` | Mensaje y botones del micrófono manual |
| `make medir-stt` (`scripts/medir_stt.py`) | Latencia, WER (*word error rate*, tasa de error de palabra) y objeto reconocido de cada backend y modelo |
| `make cierre-fase5-ceros` (`scripts/cierre_fase5_ceros.py`) | El `mic_client` real en modo ceros contra el juego (la prueba de cierre con la app está en `docs/lp/fase-5b.md`) |

La prueba del modo ceros lanza el juego con rosbridge en el contenedor y corre el `mic_client` de verdad en el Mac: detector de ceros, faster-whisper y rosbridge. Solo el micrófono es simulado. Silenciado entrega ceros, y "habla" frases inventadas sintetizadas con `say` de macOS, con ruido de fondo durante toda la frase:

<<<host/mic_client/mic_client/fuentes.py#fuente-simulada>>>

En la práctica, el estudiante simulado dice el objeto y debe acertar por voz. En la ronda 1 falla una vez, y en el turno siguiente empieza a hablar y el operador salta la ronda mientras graba. El `mic_client` no debe publicar ni el mute ni el asr de ese turno. Luego se verifica el JSONL (*JSON Lines*, un evento por línea):

<<<scripts/cierre_fase5_ceros.py#cierre5-ceros-verificar>>>

La prueba falla si el `mic_client` no respeta el cierre del turno.

La medición usa estas frases, dichas por dos voces sintéticas en español con ruido de fondo:

<<<scripts/medir_stt.py#frases-stt>>>

Con ellas, en el Mac de desarrollo, small reconoce el objeto en 85 a 88 de cada 100 frases y tiny en menos de 80. mlx tarda unos 100 ms por intento con small; faster-whisper en CPU, unos 260 ms con base y cerca de 1 s con small. Los fallos son sobre todo palabras cortas que la voz sintética pronuncia mal ("taza", "dado"); con estudiantes reales los números pueden ser otros, por eso la medición se repite en el salón.

No cubre: la latencia de mute a voz con el robot (RNF1), que necesita el renderer real; el micrófono comprado y su forma de silenciarse; ni la voz de estudiantes en un salón, más difícil que una voz sintética.

## Estado

**Funciona:** el `mic_client` completo con la app del celular (fase 5b) o con micrófono físico, real o simulado, en modo de ceros o manual, con faster-whisper, mlx-whisper u openai-whisper, contra el juego sin robot.

**Falta (en el salón, para el tag `fase-5`):**

- Para el respaldo: elegir el micrófono físico y confirmar si silenciado entrega ceros. Si no, usar `--modo manual`.
- Medir la latencia de mute a voz (RNF1) con el micrófono y el robot reales.
- Medir el WER con voces reales y elegir el modelo de Whisper.

**Riesgos abiertos:**

- Con voces reales, el modelo que hoy reconoce el objeto puede quedarse corto. El juez LLM y la similitud de cadenas compensan parte de los errores de transcripción.
- Si el micrófono no entrega ceros y el operador olvida marcar el fin, el intento se cierra a los 15 s.
- El modo manual depende de que el operador esté atento a cada turno.
