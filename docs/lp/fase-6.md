# Fase 6: la consola web

## Qué resuelve

La consola es la página con la que el tallerista y el operador controlan la sesión desde el Mac o desde una tableta. No es un nodo de ROS 2 (*Robot Operating System 2*): corre en el navegador y entra a ROS 2 por rosbridge, un puente WebSocket, con la biblioteca roslibjs.

Los requisitos funcionales (RF) son los de `docs/diseno.md` § Requisitos.

| Requisito | Qué cubre esta fase |
|---|---|
| RF10 | Vista del tallerista: Pausar/Reanudar, Repetir, Saltar y Terminar |
| RF11 | Vista del operador: corregir la transcripción, corregir el veredicto, vetar una pista generada y marcar puestos sin registro |

Además, el operador inicia la sesión (`start`), confirma que retiró el objeto (`retirado`), ve las alertas y los veredictos marcados para revisión, y no puede iniciar mientras el `event_logger` no esté escuchando.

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

## Cómo se prueba

| Prueba | Qué cubre |
|---|---|
| `host/console/test/logica.test.js` (`make test-consola`, también dentro de `make test`) | Mensajes de control y su validación, qué se habilita en cada estado y sin conexión, que la vista del tallerista no tenga el objeto, puestos y pistas vetables del operador, y la memoria de alertas y revisiones |
| `test_fsm.py`, estado para la consola | Pistas y último juicio en el estado, la corrección del operador reflejada en el estado y el texto oculto de un puesto sin registro |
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

No cubre la apariencia en una tableta real ni el uso con dos dispositivos en la red del salón.

## Estado

**Funciona:** las dos vistas contra el juego sin robot, con todos los comandos de control, alertas, veredictos para revisión y el bloqueo de Iniciar sin logger.

**Falta:**

- La prueba de cierre en Orion: pausar, corregir un veredicto y vetar una pista en plena ronda con el robot real.
- Si el micrófono no entrega el mute por software, el respaldo es un botón de turno en la consola del operador. Depende del micrófono (fase 5).

**Riesgos abiertos:**

- La consola y rosbridge no tienen autenticación. Cualquiera en la red del salón que conozca la dirección puede mandar comandos. En el salón se usa la red del equipo o un punto de acceso propio.
- Si la página se recarga en plena sesión, las listas de alertas y de veredictos para revisión empiezan vacías. El estado de la ronda sí se recupera. Lo que se perdió de la lista sigue en el JSONL.
- Solo se puede corregir el último veredicto. Un veredicto para revisión anterior queda marcado en la lista como "ya no se puede corregir".
