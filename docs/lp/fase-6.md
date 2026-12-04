# Fase 6: la consola web

## Qué resuelve

La consola es la página con la que el tallerista y el operador controlan la sesión desde el Mac o desde una tableta. No es un nodo de ROS 2 (*Robot Operating System 2*): corre en el navegador y entra a ROS 2 por rosbridge, un puente WebSocket, con la biblioteca roslibjs.

Los requisitos funcionales (RF) son los de `docs/diseno.md` § Requisitos.

| Requisito | Qué cubre esta fase |
|---|---|
| RF10 | Vista del tallerista: Pausar/Reanudar, Repetir, Saltar y Terminar |
| RF11 | Vista del operador: corregir la transcripción, corregir el veredicto, vetar una pista generada y marcar puestos sin registro |

Además, el operador inicia la sesión (`start`), confirma que retiró el objeto (`retirado`), ve las alertas y los veredictos marcados para revisión, y no puede iniciar mientras el `event_logger` no esté escuchando.

La vista del operador también muestra lo que ve Orion, para saber si los objetos están a su alcance y calibrar las poses antes de la sesión: la imagen del último barrido por zona con las cajas de lo detectado, la cámara en vivo a baja frecuencia mientras el operador la pide, botones para llevar la cabeza a cada zona o a la clase, y una prueba de detección en una zona. Las imágenes van solo a esa vista y nunca se guardan (RNF4).

El contrato está en `docs/diseno.md` § Consola web, § Interfaces (`/veoveo/control` y `/veoveo/state`) y § `event_logger`. Este capítulo cubre la implementación.

## Decisiones de implementación

| Decisión | Por qué |
|---|---|
| Página estática en `host/console/`, sin framework ni compilación: `index.html`, `consola.css`, `consola.js` y `logica.js` | Se abre con doble clic (`file://`) o servida por HTTP (*Hypertext Transfer Protocol*) con `make consola`. No hay nada que instalar en el equipo del salón |
| Una sola página con dos vistas, elegidas con `?vista=tallerista` u `?vista=operador`. La otra vista se quita del DOM (*Document Object Model*, el árbol de elementos de la página) al cargar | Cada vista va en su dispositivo. El tallerista nunca recibe en su página el objeto elegido ni las pistas por decir |
| La lógica (qué botón se habilita, qué ve cada vista, qué se recuerda de los eventos) está en `logica.js`, sin DOM ni ROS | Se prueba con `node --test` en milisegundos, igual que el núcleo de Python con `pytest` |
| roslibjs 1.4.1 va copiado en `host/console/vendor/`, con su licencia y registrado en `CREDITS.md` | La red del colegio puede fallar (RNF3, requisito no funcional 3). Con la biblioteca en el repo, la consola no depende de un CDN (*content delivery network*) |
| `/veoveo/state` lleva todo lo que la consola dibuja: puestos, sin registro, pistas preparadas y último juicio | El estado es *transient local*: al abrir o recargar la página llega el último estado completo. Los eventos son volátiles y se perderían |
| Las alertas y los veredictos para revisión salen de `/veoveo/events`, y la consola los guarda en memoria | Son historia de la sesión, no estado; si la página se recarga, empiezan vacíos y el JSONL los conserva |
| El botón Iniciar solo se habilita si rosapi muestra al `/event_logger` suscrito a `/veoveo/events` | El diseño pide no iniciar sin el logger. rosapi viene con rosbridge, así que no hace falta una interfaz nueva |
| Saltar, Terminar y marcar sin registro piden un segundo toque antes de 4 s | Ninguno se puede deshacer. El estado de "armado" vive fuera del DOM, porque la lista de puestos se vuelve a dibujar con cada estado |
| Cada comando lleva `args.quien` con la vista que lo mandó | El evento `control` registra quién intervino, que alimenta la hipótesis H3 (intervenciones del operador) |
| La sección de cámara vive en sus propios archivos (`camara.js`, `camara-logica.js`, `camara.css`) con su propia conexión a rosbridge | No depende del código de `consola.js`: solo se activa si la vista es la del operador y existe su sección, así que la página del tallerista no se suscribe a ningún tópico de imágenes |
| Miniaturas del barrido en `/veoveo/barrido`, publicadas por el `vision_node` después de cada `Detect` de zona, *transient local* con historial de 3 | El nodo ya tiene el frame en memoria. Cada actualización republica las zonas guardadas con la nueva al final, así el historial siempre tiene la última de cada zona y una consola que se conecta tarde las ve todas. Son miniaturas de 480 px a calidad 70: unos 20 a 40 kB por zona |
| Las cajas se dibujan en el navegador, como `div` con posiciones en porcentaje sobre la imagen | `box_2d` viene en 0–1000, así que la caja es `xmin / 10` % sin conocer el tamaño en píxeles. La misma imagen sirve para la miniatura y para la ampliada, y los ids se pueden leer y seleccionar |
| La vista en vivo se enciende con un tópico propio, `/veoveo/camara_cmd` (`{vista: true\|false}`), que escucha el `vision_node`, y no con `/veoveo/control` | La consola renueva el pedido cada 15 s. Por `/veoveo/control` cada renovación sería un evento `control` en el JSONL y pasaría por el `game_manager`, que no tiene nada que decidir. El `vision_node` ya está suscrito a la cámara |
| La vista en vivo se apaga sola si no se renueva en `consola.vista_renovar_s` (45 s) o al llegar a `consola.vista_max_s` (5 min) | Si se cierra la pestaña o se cae la red, el robot no se queda transmitiendo. El tope evita una vista olvidada abierta toda la sesión. La página también la apaga al cerrarse (`pagehide`) |
| `mirar_zona` y `probar_deteccion` van por `/veoveo/control`, pero el `game_manager` los atiende antes de la máquina de estados, con `core/camara.py`, y responde en `/veoveo/camara_resp` | Mover la cabeza es una intervención del operador y queda en el JSONL como `control` (con `zona`, `ok` y `motivo`). No cambia el estado del juego, así que no entra a la FSM. La respuesta, con el motivo de un rechazo, va a un tópico propio para no llenar las alertas de la sesión |
| Mover la cabeza solo antes de iniciar, en pausa o al terminar; probar la detección solo antes de iniciar, al terminar o en pausa durante el Retiro; nada en Barrido ni Elección | Con una ronda en juego, el robot mira a la clase y al puesto. Con una pista o un intento en juego no hay visión (RNF2), ni siquiera en pausa. En Barrido y Elección la cabeza y la cámara son de la visión, y el barrido no se detiene con la pausa |
| Si el operador movió la cabeza en pausa, al reanudar la cabeza vuelve a la clase antes que los planes retenidos | El renderer ejecuta los planes en orden. Sin esto, un turno abierto en la pausa seguiría con el robot mirando una zona |
| Una prueba de detección cada `consola.prueba_intervalo_s` (10 s), en el `game_manager` y también en la página | Cada prueba es una llamada a Gemini y el nivel gratis tiene cuota diaria. La página avisa del gasto y deshabilita los botones mientras corre la espera |
| `consola.camara: false` apaga todo: el `vision_node` no publica imágenes, el `game_manager` rechaza los comandos y la página oculta la sección (`/veoveo/state` lleva `camara`) | Si el comité o la institución no aprueba ver la cámara en la consola, o la consola se abre en un equipo compartido, el juego sigue igual |
| La tarjeta de participantes (modo nombres) también vive en sus propios archivos (`participantes.js` con la lógica, `participantes-ui.js` con el DOM y su conexión a rosbridge, `participantes.css`); `consola.js` solo le pide los `args` de `start` | El modo se elige antes de iniciar, y el botón Iniciar sigue siendo uno solo. El resto de la consola no sabe de listas: solo muestra "Ana" en lugar de "Puesto 3" con `quienTurno` |
| La lista se escribe en la página y viaja en `start`; no se guarda en el navegador (ni `localStorage`) | Los nombres solo viven en memoria. Para no escribirlos en cada sesión hay una precarga opcional en un archivo local ignorado por git (`config/participantes.local.yaml`), que el `game_manager` ofrece en `/veoveo/state` mientras la sesión no inicia |
| En vivo, la lista se redibuja solo si cambió y nadie está escribiendo en ella; nombre y pronunciación se mandan al salir del campo o con Enter | `/veoveo/state` llega al menos una vez por segundo: redibujar en cada mensaje borraría lo que el operador está escribiendo |
| El juego y rosbridge corren en el mismo contenedor (`bridge:=true` en el launch) | Así no depende del descubrimiento de DDS (*Data Distribution Service*) entre contenedores. `make ros-bridge` sigue disponible para un juego que corre en otro lado |

## Recorrido por el código

### El estado que publica el `game_manager`

La máquina de estados agrega al estado las pistas de la ronda y el último juicio. Solo se puede corregir el último veredicto, así que la consola no necesita más. Si el puesto es sin registro, el texto no sale ni siquiera al estado:

<<<veoveo/veoveo/core/fsm.py#snapshot-consola>>>

### Comandos

La consola manda los comandos de `/veoveo/control` que el diseño asigna a cada vista. `comando` arma el mensaje y rechaza lo que no corresponde, como un veto desde la vista del tallerista o una corrección de veredicto sin resultado:

<<<host/console/logica.js#comandos>>>

Qué se puede tocar depende del estado. Por ejemplo, Reanudar solo en pausa, Vetar solo con una pista del LLM, y Objeto retirado solo en Retiro:

<<<host/console/logica.js#habilitados>>>

### Las dos vistas

La vista del tallerista es para leer de lejos en el salón: una frase de qué hacer ahora ("Pide a la persona del puesto 3 que mantenga el botón y diga su intento"), de quién es el turno, qué pista va y cuántos intentos quedan. Se arma sin el objeto ni el texto de las pistas; un test la recorre en todos los estados con el objeto en el estado y comprueba que nunca aparece. La del operador le agrega el objeto, la pista actual con su fuente (ficha, regla o LLM), las pistas con su marca de vetable, el último juicio con cómo se decidió (local, LLM o degradado) y si queda en revisión, la latencia de mute a voz, los avisos del sistema y los puestos con sus intentos fallidos:

<<<host/console/logica.js#vistas>>>

De los eventos, la consola recuerda las alertas, los veredictos con `revision: true`, cómo se decidió cada veredicto (`via`, `degradado`), los fallos por puesto (con el `turno` de cada `turn_id`), la última `latencia`, el provider del `preflight`, la temperatura y las rondas degradadas. Con eso arma los avisos fijos del operador: logger caído, interfaces del robot que faltan (`robot.ok` falso, de `/veoveo/robot`), robot sin voz (`voz.ok` falso), provider mock, calibración de ejemplo, temperatura alta y modo degradado. Cuando llega la corrección del operador (`corrige_turno`), el veredicto queda marcado como revisado y el conteo de fallos se ajusta:

<<<host/console/logica.js#memoria>>>

### La página

`render` vuelve a dibujar todo con cada mensaje: campos, avisos de pausa, listas y botones habilitados:

<<<host/console/consola.js#render>>>

Un solo manejador de clics atiende todos los botones por su `data-cmd`, incluidos los que se crean en cada dibujo (vetar una pista, marcar un puesto):

<<<host/console/consola.js#click>>>

### La cámara de Orion

La configuración sale de la sección `consola` de `session.yaml`. Sin la sección, todo queda encendido con los valores por defecto:

<<<veoveo/veoveo/core/camara.py#camara-config>>>

Después de cada `Detect` de zona, el `vision_node` reduce el frame que ya tiene en memoria y lo publica con las detecciones visibles. Una caja fuera de rango se recorta, y una detección visible sin caja válida va con `box_2d: null` para que el operador la vea en la lista aunque no se dibuje. Sin frame (cámara caída, o proveedor mock sin robot) la imagen va vacía y la consola dibuja las cajas sobre un fondo neutro:

<<<veoveo/veoveo/core/camara.py#mensaje-barrido>>>

La vista en vivo es un contador con reloj inyectado. La consola la renueva; el nodo llama a `tick` con un timer a la frecuencia configurada y publica un cuadro, o el aviso de que se apagó y por qué:

<<<veoveo/veoveo/core/camara.py#vista-en-vivo>>>

En el nodo, las dos cosas se montan solo con `consola.camara: true`:

<<<veoveo/veoveo/nodes/vision_node.py#vision-camara>>>

La regla de cuándo se puede mover la cabeza o probar la detección está en Python y se repite en la página para deshabilitar los botones; la que decide es la del `game_manager`:

<<<veoveo/veoveo/core/camara.py#permiso-camara>>>

`ControlCamara` valida el pedido (configuración, zona, permiso, uno a la vez, pose en la calibración y límite de frecuencia), arma el plan y sigue el pedido hasta su `plan_done` y, en la prueba, hasta la respuesta del `Detect`. Si el renderer no confirma en `plan_timeout_s`, el pedido se suelta:

<<<veoveo/veoveo/core/camara.py#control-camara>>>

El `game_manager` lo conecta con ROS. El `Detect` de la prueba es el mismo del barrido, así que el `vision_node` publica la miniatura sola; la respuesta solo dice qué detectó y cuánto tardó:

<<<veoveo/veoveo/nodes/game_manager.py#gm-camara>>>

En la página, `cajaCss` pasa cada caja a porcentajes y `vistaZona` arma lo que se dibuja:

<<<host/console/camara-logica.js#cajas-js>>>

<<<host/console/camara.js#lienzo-js>>>

El interruptor de la vista en vivo se apaga si el `vision_node` avisa que la apagó por tope o por falta de renovación, para no seguir renovándola:

<<<host/console/camara-logica.js#interruptor-js>>>

### Participantes

Antes de iniciar, el operador elige si el robot llama por número de puesto o por nombre. Por nombre, escribe la lista (o la pega, un nombre por línea, o la toma de la precarga): una fila por participante, con pronunciación opcional y la marca de sin registro. Las reglas son las de `core/participantes.py`, repetidas en la página para avisar antes de mandar; la máquina de estados vuelve a validar y, si rechaza, alerta con el motivo:

<<<host/console/participantes.js#consola-participantes-validar>>>

Con la sesión en curso la tarjeta muestra la lista que trae `/veoveo/state`, con el id de cada participante (lo único que queda en el registro), quién tiene el turno y quién ya participó en la vuelta, y permite editarla con el comando `participantes`. En modo nombres la cuadrícula de puestos se oculta:

<<<host/console/participantes.js#consola-participantes-vista>>>

<<<host/console/participantes-ui.js#consola-participantes-render>>>

## Cómo se prueba

| Prueba | Qué cubre |
|---|---|
| `host/console/test/logica.test.js` (`make test-consola`, también dentro de `make test`) | Mensajes de control y su validación, qué se habilita en cada estado y sin conexión, que la vista del tallerista no tenga el objeto, puestos y pistas vetables del operador, y la memoria de alertas y revisiones |
| `test_fsm.py`, estado para la consola | Pistas y último juicio en el estado, la corrección del operador reflejada en el estado y el texto oculto de un puesto sin registro |
| `veoveo/test/test_camara.py` | Configuración, tamaño de la miniatura, cajas válidas y recortadas, mensajes del barrido y de la vista en vivo, la frecuencia de la vista en vivo y su apagado sin renovación y por tope (reloj falso), el límite de frecuencia de las pruebas, los permisos en cada estado con y sin pausa, y `ControlCamara`: planes solo de cabeza, rechazos con motivo, uno a la vez, vencimiento y volver a la clase al reanudar |
| `host/console/test/camara-logica.test.js` | Los mismos permisos en la página, el mensaje de cada comando, la espera entre pruebas, cajas a porcentajes, la última miniatura por zona, la renovación del interruptor y su apagado |
| `host/console/test/participantes.test.js` | Los `args` de `start` en cada modo y sus rechazos, las ediciones en caliente, el borrador (precarga, pegar, editar y quitar), la tarjeta en cada estado, y el nombre de quien tiene el turno en las dos vistas |
| `make cierre-fase6` (`scripts/cierre_fase6.mjs`) | La consola real en Chrome sin ventana contra el juego completo |

La prueba de cierre lanza el juego con rosbridge en el contenedor, con una sesión de prueba en modo llm (práctica y 3 rondas), y abre las dos vistas con playwright-core sobre el Chrome instalado. El script hace de tallerista y de operador con clics en los botones, y de clase por rosbridge, como lo hará el `mic_client`, con frases inventadas:

- Práctica con acierto; el operador confirma el retiro.
- Ronda 1:
  - El operador veta la pista 1.
  - El tallerista pausa, reanuda y repite.
  - El operador marca sin registro al puesto que tiene el turno, y ese puesto falla.
  - Otro fallo, y el operador corrige su transcripción.
  - Un tercer fallo trae la pista 2 del LLM, y el operador la veta.
  - Con el juez LLM caído (falla inyectada), un intento queda para revisión. La consola lo muestra con su alerta, y el operador lo corrige a acierto.
- Ronda 2: el tallerista la salta.
- Ronda 3: el tallerista termina la sesión.

Luego verifica el JSONL (*JSON Lines*, un evento por línea) del `event_logger`:

<<<scripts/cierre_fase6.mjs#cierre6-verificar>>>

Durante el juego también revisa que la vista del tallerista nunca muestre el nombre del objeto y que la del operador sí lo muestre. La prueba pasa con distintas semillas. Falla si se altera el JSONL (quitar un veto, cambiar quién pausó, agregar un turno durante la pausa, guardar el texto del puesto sin registro, quitar la corrección del operador o la ronda saltada) y si la vista del tallerista muestra el objeto.

No cubre la apariencia en una tableta real ni el uso con dos dispositivos en la red del salón. La tarjeta de participantes tampoco entra en la prueba de cierre: se revisó en Chrome sin ventana con un roslibjs falso (elegir nombres, precarga, pegar, iniciar, y en vivo marcar ausente, renombrar, agregar y quitar con confirmación). La sección de cámara no entra en la prueba de cierre: el `vision_node` y el `game_manager` solo se compilaron (`py_compile`), y la página se revisó en Chrome con un roslibjs falso que inyecta mensajes.

## Estado

**Funciona:** las dos vistas contra el juego sin robot, con todos los comandos de control, alertas, veredictos para revisión y el bloqueo de Iniciar sin logger.

**Falta:**

- La prueba de cierre en Orion: pausar, corregir un veredicto y vetar una pista en plena ronda con el robot real.
- Si el micrófono no entrega el mute por software, el respaldo es un botón de turno en la consola del operador. Depende del micrófono (fase 5).
- El modo nombres de punta a punta en el salón: la consola, el celular y la voz de Orion con una lista real.
- La cámara en la consola, en Orion: el tamaño real del frame, cuánto pesan las miniaturas por rosbridge, si la vista en vivo a 2 fps se ve fluida y si los botones llevan la cabeza a las poses de la calibración.

**Riesgos abiertos:**

- La consola y rosbridge no tienen autenticación. Cualquiera en la red del salón que conozca la dirección puede mandar comandos. En el salón se usa la red del equipo o un punto de acceso propio.
- Si la página se recarga en plena sesión, las listas de alertas y de veredictos para revisión empiezan vacías. El estado de la ronda sí se recupera. Lo que se perdió de la lista sigue en el JSONL.
- El `vision_node` atiende la cámara en un solo hilo: mientras una detección espera a Gemini, la vista en vivo se detiene unos segundos.
- Mientras la vista en vivo está encendida en plena ronda, la cámara puede mostrar a estudiantes. Las imágenes van solo a la vista del operador y no se guardan, pero es una decisión del protocolo de ética si se permite; `consola.camara: false` la apaga.
- Solo se puede corregir el último veredicto. Un veredicto para revisión anterior queda marcado en la lista como "ya no se puede corregir".
