# Fase 7a: el registro de eventos (`event_logger`)

## Qué resuelve

El `event_logger` guarda en disco cada evento que el juego publica en `/veoveo/events`, para que el análisis del estudio salga de los archivos sin cálculos manuales. Escribe un archivo JSONL (*JSON Lines*: un objeto JSON, *JavaScript Object Notation*, por línea) por sesión, en `logs/<sesion>.jsonl`.

Los requisitos funcionales (RF) y no funcionales (RNF) son los de `docs/diseno.md` § Requisitos.

| Requisito | Qué cubre esta fase |
|---|---|
| RF12 | Cada evento queda en disco con su marca de tiempo y los campos comunes |
| RNF4 | Los intentos de puestos sin registro se guardan sin texto, aunque el texto llegue por error |

El contrato (qué eventos hay, sus campos y dónde se escriben) está en `docs/diseno.md` § `event_logger` y § Registro de datos. Este capítulo cubre la implementación.

## Decisiones de implementación

| Decisión | Por qué |
|---|---|
| La lógica está en `core/event_log.py`, en Python puro; el nodo solo se suscribe y le pasa cada mensaje | Se prueba con `pytest` sin ROS 2 (*Robot Operating System 2*), como el resto del núcleo |
| El archivo se abre en modo *append* y queda abierto mientras dura el nodo | Si el nodo se reinicia en plena sesión, sigue escribiendo en el mismo archivo y no pisa lo anterior |
| `flush` y `fsync` en cada línea | El diseño pide `flush` por línea; `fsync` además protege ante un corte de energía del portátil. Una sesión son unos 200 eventos, así que el costo no importa |
| Nunca se descarta un evento: si le faltan campos comunes o el `tipo` no está en el diseño, se escribe igual y se registra una advertencia | Un error de otro nodo no debe costar datos del estudio; la advertencia queda en el log del nodo |
| Lo que no es un objeto JSON va a `_invalidos.jsonl`, con la hora de recepción | Se conserva para depurar sin mezclarlo con los eventos válidos |
| El nombre del archivo sale del campo `sesion`, limpiado a `[A-Za-z0-9_.-]` | Un `sesion` con `/` o `..` no puede escribir fuera del directorio de logs |
| En un `intento` con `sin_registro: true`, el logger quita el `texto` si llega | El `game_manager` ya lo omite; el logger lo garantiza otra vez, porque es lo último antes del disco |
| El directorio sale del parámetro `logs_dir`, o de `VEOVEO_LOGS_DIR`, o es `logs/` | En el contenedor aislado, el compose apunta `VEOVEO_LOGS_DIR` a `logs/` del repo (ignorado por git), así los archivos se ven desde el Mac |
| La suscripción usa QoS (*quality of service*) volátil, igual que el publicador | Con historial (*transient local*), un logger reiniciado recibiría eventos repetidos sin forma de descartarlos. A cambio, el logger debe arrancar antes que la sesión; el launch lo pone primero y la sesión se inicia con `start` |

## Recorrido por el código

Todo pasa por `write_raw`, que recibe el texto del mensaje tal como llega por el tópico:

<<<veoveo/veoveo/core/event_log.py#write-raw>>>

`write` revisa el evento, aplica la regla de los puestos sin registro y lo escribe. Las advertencias se devuelven para que el nodo las muestre, pero el evento se escribe siempre:

<<<veoveo/veoveo/core/event_log.py#write>>>

El nombre del archivo se limpia antes de usarlo como ruta:

<<<veoveo/veoveo/core/event_log.py#nombre-archivo>>>

Cada sesión tiene un archivo abierto en modo *append*:

<<<veoveo/veoveo/core/event_log.py#abrir-append>>>

Y cada línea se escribe, se vacía del buffer y se sincroniza a disco:

<<<veoveo/veoveo/core/event_log.py#escribir-linea>>>

El nodo es una sola función. Un error de disco (lleno, sin permisos) se reporta como error, sin tumbar el nodo:

<<<veoveo/veoveo/nodes/event_logger.py#logger-on-event>>>

## Cómo se prueba

`test_event_log.py` tiene 15 tests de `pytest`, sin ROS:

- Un evento de ejemplo por cada tipo de la tabla del diseño; un test comprueba que los ejemplos cubren exactamente esa tabla, así que si el diseño agrega un tipo, el test lo pide.
- Ida y vuelta sin cambios, UTF-8 legible, un archivo por sesión y reinicio que agrega sin pisar.
- El archivo se puede leer con el escritor todavía abierto (flush por línea).
- Puestos sin registro, eventos incompletos o de tipo desconocido, mensajes que no son JSON y nombres de sesión peligrosos (`../../etc/passwd`).

La **prueba de cierre** es `make cierre-fase7a` (`scripts/cierre_fase7a.py`). Juega la misma sesión que la prueba de la fase 4, con el `event_logger` escribiendo en un directorio nuevo, y verifica el archivo que dejó el logger:

- Cada línea es un objeto JSON y no hubo mensajes inválidos.
- Trae los mismos eventos, en el mismo orden, que recibió el arnés de la prueba: no se pierde ni se duplica nada (186 eventos).
- Pasan todas las verificaciones de la fase 4, ahora sobre el archivo del logger.
- Están todos los tipos de la tabla del diseño menos `latencia`, que todavía nadie emite.
- Flush: después de retirar cada objeto, con la sesión todavía en curso, la ronda ya está en el archivo:

<<<scripts/cierre_fase7a.py#flush-check>>>

Esta última comprobación se validó quitando el `flush` y el `fsync` a propósito: la prueba falla en 7 de las 9 rondas (las otras 2 pasan porque el buffer se llenó justo antes).

Para cubrir `transcripcion_corregida`, la ronda 8 de la prueba de la fase 4 ahora incluye una corrección de transcripción que no cambia el veredicto.

**Lo que no cubre:**

- `latencia`: nadie la emite todavía (ver Estado).
- Un reinicio real del nodo en plena sesión: se prueba en `test_event_log.py` (reinicio que agrega sin pisar), no en la prueba de cierre.
- Disco lleno o sin permisos: el nodo lo reporta, pero no hay test.

## Estado

**Funciona:** el registro completo de una sesión sin robot, con los 14 tipos que emite el juego hoy (los 13 del diseño menos `latencia`, más `fin_sesion`).

**Falta:**

- `latencia` (`ms_mute_a_voz`, RNF1): hay que decidir quién la emite. El `mic_client` conoce la hora del mute en el Mac y el renderer sabe cuándo empieza a hablar el robot en el contenedor; son relojes distintos.
- El análisis de la Actividad 3 a partir de los JSONL no es parte de esta fase.

**Riesgos abiertos:**

- Si el logger no está corriendo al iniciar la sesión, los primeros eventos se pierden. Hoy lo evita el orden del launch y el inicio con `start`; la consola (fase 6) podría mostrar si el logger está vivo antes de habilitar el botón.
- Los logs de sesiones reales tienen datos de participantes: viven en `logs/` (ignorado por git) y no deben salir de la máquina del laboratorio.
