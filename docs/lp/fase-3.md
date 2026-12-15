# Fase 3: el `behavior_renderer`

## Qué resuelve

El `behavior_renderer` es el nodo de ROS 2 (*Robot Operating System 2*) que convierte los planes del `game_manager` en movimientos y voz del NAO. Recibe cada plan por `/veoveo/plan`, ejecuta sus acciones en orden con las interfaces de SinfonIA bajo `/nao`, avisa en `/veoveo/plan_progress` cuándo empieza a hablar el robot y publica `/veoveo/plan_done` al terminar. Viene del renderer de Peña (2026), que se copió con sus créditos y se amplió con las acciones que pide el juego.

Los requisitos funcionales (RF) y no funcionales (RNF) son los de `docs/diseno.md` § Requisitos.

| Requisito | Qué cubre esta fase |
|---|---|
| RF3 | El coro con sus pausas: `wait` detiene la cola entre "Veo, veo" y "Una cosita" |
| RF8 | Al revelar, el robot gira la cabeza hacia el objeto (`look_at`) y lo señala con el brazo de su lado (`point_at`) |
| RNF1 | `habla_inicio` sale justo antes de la primera frase de cada plan, para medir `ms_mute_a_voz`; los ojos giran sin detener la cola, así que "pensando" no retrasa la respuesta |
| RNF5 | El robot no camina: `move_to` se rechaza; solo se mueven la cabeza y los brazos |
| RNF6 | Ninguna ruta absoluta: la configuración sale del paquete y las interfaces de `robot_ns` |

El contrato está en el diseño; aquí no se repite:

- Acciones y señal de fin: `docs/diseno.md` § `behavior_renderer`.
- `/veoveo/plan`, `/veoveo/plan_done` y `/veoveo/plan_progress`: § Interfaces.
- Qué hace el robot en cada momento (respiración, gestos, ojos): § Expresividad del robot.
- Los planes que llegan los arma `veoveo/veoveo/core/plans.py`, descrito en los capítulos de las fases 4 y 4b.

## Decisiones de implementación

| Decisión | Por qué |
|---|---|
| La lógica vive en `core/renderer.py`, en Python puro, y habla con el robot por un puerto (`Robot`); el nodo implementa el puerto con publishers y clientes de servicio (`RobotRos`) | Todo el comportamiento se prueba con `pytest` sin ROS ni robot, con un robot falso y un reloj falso que avanza al dormir |
| Los planes se ejecutan en orden, uno a la vez, y cada uno publica su `plan_done`. Peña vaciaba la cola cuando llegaba un plan con otro `plan_id` | El `game_manager` espera el `plan_done` de cada plan; uno descartado dejaría la ronda colgada. Los planes viejos ya los ignora la máquina de estados |
| Una acción que falla no detiene el plan, pero el plan termina con `ok: false` | Un LED (diodo emisor de luz) de los ojos que no prende no debe callar al robot. El `game_manager` avanza igual |
| La normalización de Peña corre cuando el plan empieza, no cuando llega | La postura que usa para decidir qué `go_to_posture` faltan es la del momento de ejecutar |
| `say` siempre va con `asynchronous: false`; el campo `async` del plan se ignora | Es lo que pide el diseño para que `plan_done` llegue cuando el robot calló |
| El fin de la frase está detrás de `FinDeHabla`, con dos estrategias: `bloqueante` (confía en que `say` vuelve al terminar) y `duracion` (espera palabras / `palabras_por_s` + `margen_s` desde que se pidió). Se elige con `fin_de_habla` en `renderer.yaml` o con el parámetro del nodo | No se sabe si `say` de naoqi_speech bloquea o solo encola. Su código llama `say` sin `_async` cuando `asynchronous` es false, lo que sugiere que bloquea, pero hay que confirmarlo en Orion. `duracion` es segura en los dos casos, a costa de esperar de más cuando la estimación sobra |
| `look_at` traduce la duración `t` a una fracción de velocidad y espera `t` | El `joint_trajectory` de naoqi_driver llama `setAngles` con `velocities[0]` como fracción de la velocidad máxima, ignora `time_from_start` y no bloquea |
| `point_at` elige el brazo por el signo de `y` aunque el plan traiga otro `effector`, y al terminar baja el brazo con un `go_to_posture(Stand)` forzado | Cruzar el brazo frente al cuerpo tapa la cara y puede chocar. Peña dejaba el brazo arriba hasta el siguiente gesto |
| Sin el `toggle_awareness` de Peña alrededor de `point_at` | El juego no enciende la vida autónoma (capítulo de la fase 4b): no hay nada que apagar |
| `breathing` se enciende solo si el renderer sabe que el robot está en Stand; apagarla se pide siempre | Sentado, naoqi_manipulation rechaza la respiración del cuerpo. Con la postura desconocida (antes del `Stand` inicial) se omite |
| `eyes_spin` corre en un hilo propio que recorre los segmentos `FaceLed0`…`FaceLed7`, sin detener la cola. Termina a los `t` segundos en el color pedido, o antes si llega otra acción de LEDs | No hay interfaz de giro en SinfonIA. Si el giro bloqueara, la frase de "pensando" y la respuesta saldrían `t` segundos tarde, justo lo que el giro debe disimular |
| `play_animation` recibe un nombre lógico (`coro`, `anuncio`, `acierto`) y `renderer.yaml` › `animaciones` da la ruta de NAOqi y cuánto espera la cola (`s`) | Los nombres reales se verifican en Orion y no deben estar en el código. naoqi_manipulation antepone `animations/` y lanza el gesto sin esperar; con `s: 0` el gesto acompaña la frase siguiente |
| La postura de un gesto se pide solo si cambia. Peña la forzaba antes de cada gesto | Un `go_to_posture` tarda y apaga la respiración; el robot ya está en Stand toda la sesión |
| Sin `move_to`, sin los ojos morados ni `/interaction/state` de Peña al vaciar la cola | El robot no camina; los ojos de fin de plan cambiarían la expresividad, que es fija |
| Un hilo ejecuta los planes y un `MultiThreadedExecutor` atiende las respuestas de los servicios; `RobotRos` espera cada respuesta sondeando el `Future` | El hilo de trabajo no puede hacer `spin` del nodo (Peña llamaba `spin_until_future_complete` desde su hilo mientras `main` también hacía `spin`) |
| Cada servicio se espera `servicio_espera_s` (1 s) y su respuesta hasta `servicio_timeout_s` (30 s) | Sin robot, el plan termina con `ok: false` en vez de colgarse |
| `naoqi_utilities_msgs` llega con SinfonIA como underlay (`make sinfonia-build`, volúmenes `veoveo_sinfonia_*`) | La imagen `sinfonia-ros2:jazzy` no trae las interfaces de SinfonIA. Compilarlo también en `veoveo_build` lo dejaría repetido, y colcon avisaría que tapa al del underlay |

### Interfaces de SinfonIA

Todas bajo `robot_ns` (`/nao` por defecto, el `namespace` del bringup):

| Acción del plan | Interfaz | Tipo | Nodo de SinfonIA |
|---|---|---|---|
| `say` | servicio `say` | `naoqi_utilities_msgs/srv/Say` | `naoqi_speech` (ALTextToSpeech) |
| `go_to_posture` | servicio `go_to_posture` | `naoqi_utilities_msgs/srv/GoToPosture` | `naoqi_manipulation` (ALRobotPosture; apaga la respiración) |
| `play_animation` | servicio `play_animation` | `naoqi_utilities_msgs/srv/PlayAnimation` | `naoqi_manipulation` (ALBehaviorManager.startBehavior, no bloquea) |
| `breathing {enabled}` | servicio `toggle_breathing` | `naoqi_utilities_msgs/srv/SetBreathing` (`joint_group: Body`) | `naoqi_manipulation` (ALMotion.setBreathEnabled; solo en Stand) |
| `point_at {x, y, z, effector}` | servicio `point_at` | `naoqi_utilities_msgs/srv/PointAt` (marco `TORSO` = 0) | `naoqi_perception` (ALTracker.pointAt) |
| `set_leds {color}`, `eyes_spin {color, t}` | tópico `set_leds` | `naoqi_utilities_msgs/msg/LedParameters` (0–255) | `naoqi_miscellaneous` (ALLeds.fadeRGB, no bloquea) |
| `look_at {yaw, pitch, t}` | tópico `joint_trajectory` | `trajectory_msgs/msg/JointTrajectory` | `naoqi_driver` (ALMotion.setAngles, no bloquea) |
| `wait {s}` | ninguna | — | El renderer pausa la cola |

## Recorrido por el código

### El puerto hacia el robot

El núcleo no sabe de ROS. Todo lo que necesita del robot está en esta clase abstracta:

<<<veoveo/veoveo/core/renderer.py#puerto-robot>>>

El nodo la implementa con las interfaces de SinfonIA. Recibe los publishers y clientes ya creados, así los tests le pasan mocks:

<<<veoveo/veoveo/nodes/behavior_renderer.py#robot-ros>>>

### Un plan de punta a punta

`ejecutar` recorre el plan normalizado, avisa `habla_inicio` antes de la primera frase y publica `plan_done` al final, con `ok` en falso si alguna acción falló:

<<<veoveo/veoveo/core/renderer.py#ejecutar-plan>>>

Un `say` fallido no detiene el plan, pero `plan_done` lo dice aparte: `says` (frases del plan), `say_fallidos` y `say_error` (el primer mensaje del servicio, recortado). Con NAOqi caído el servicio de voz responde `success: false` ("Socket is not connected") a cada frase; sin estos campos, el `game_manager` seguía la ronda con el robot mudo. La máquina de estados los recibe con cada `plan_done`, de cualquier plan, antes de avanzar: la primera falla alerta al operador, el estado lleva `voz {ok, racha, error}` y, con `robot.pausa_tras_planes_sin_voz` de `session.yaml` (0 = nunca), la sesión se pausa sola tras esa cantidad de planes seguidos sin voz. Como la pausa llega antes del `plan_done`, lo que ese plan desencadena queda retenido hasta reanudar:

<<<veoveo/veoveo/core/salud_robot.py#voz-robot>>>

<<<veoveo/veoveo/core/fsm.py#resultado-voz>>>

Un `say` fallido solo se ve cuando el robot intenta hablar. Para enterarse antes de que se caiga una pieza del bringup (NAOqi se reinicia y `naoqi_miscellaneous` muere, o el nodo de voz no vuelve), el nodo revisa cada `salud.periodo_s` de `renderer.yaml` que los servicios de `salud.servicios` estén listos (`service_is_ready`) y que los tópicos de `salud.suscriptores` tengan quien los escuche (`get_subscription_count`). Es una consulta al grafo local de ROS, en su propio timer: no llama al robot ni pasa por la cola de planes, así que no suma nada a la ruta del mute a la voz. La decisión vive en el núcleo: qué falta, cuándo publicar (solo al cambiar, con `salud.confirmar` revisiones malas seguidas para no avisar por el descubrimiento de DDS al arrancar) y el texto de la alerta. El nodo publica `/veoveo/robot {ok, faltan, detalle}` con QoS *transient local*; el `game_manager` lo pone en `/veoveo/state` (`robot`) y emite una `alerta` al caer, al cambiar lo que falta y al volver:

<<<veoveo/veoveo/core/salud_robot.py#salud-robot>>>

Que una interfaz esté en el grafo no dice que NAOqi responda. Tras un corte de red, el nodo de voz de SinfonIA sigue vivo y su servicio `say` sigue publicado, pero la sesión con el robot está muerta: cada `say` responde "Socket is not connected". `naoqi_speech` intenta reconectar solo si `session.isConnected()` da falso, y con una conexión TCP cortada sin cierre sigue diciendo que está conectada. Por eso, con `salud.sonda_naoqi`, en cada revisión el nodo le pregunta el volumen a NAOqi por `/nao/get_volume`: es una lectura sin efectos, en el mismo nodo y la misma sesión de NAOqi que `say`. La sonda manda una llamada a la vez y no la espera: en la revisión siguiente recoge la respuesta o, pasado `salud.sonda_timeout_s`, la da por perdida. `naoqi_speech` no avisa cuando la llamada a NAOqi falla, sino que devuelve el volumen en 0, así que un 0 cuenta como falla (aunque fuera el volumen real, el robot no se oiría). Si `get_volume` no está, la sonda no opina: el nodo de voz caído ya lo reporta el chequeo de interfaces. La falla entra en `faltan` como `NAOqi` y pasa por el mismo `MonitorSalud`, con la misma confirmación:

<<<veoveo/veoveo/core/salud_robot.py#sonda-naoqi>>>

<<<veoveo/veoveo/nodes/behavior_renderer.py#sonda-naoqi-nodo>>>

Los `say_fallidos` de `plan_done` siguen siendo el aviso definitivo. La sonda adelanta el aviso: se sabe entre rondas, antes de que el robot intente hablar. Con `periodo_s: 2`, `sonda_timeout_s: 2` y `confirmar: 2`, un corte se reporta en 4 a 6 s.

Que NAOqi responda tampoco dice que la cabeza obedezca. En Orion, con cortes de red de 30 s y de 2 min, la voz y los LEDs vuelven solos, pero `naoqi_driver` no: el proceso sigue vivo, no vuelve a registrar sus convertidores ("NOT going to re-register the converters"), deja de publicar `/nao/joint_states` y no atiende `/nao/joint_trajectory`. El nodo se suscribe a `joint_states` y, si lleva más de `salud.joint_states_max_s` sin llegar, `evaluar_interfaces` agrega `/nao/joint_states` a `faltan`. El remedio no es del renderer, sino del guardián del bringup (abajo).

#### Reconexión: el juego se pausa y sigue solo

Un corte de red no debe obligar a nadie a tocar la consola. El `game_manager` le pasa cada `/veoveo/robot` a la máquina de estados (`robot_salud`). Si falta algo de `robot.pausar_si_falta` de `session.yaml` (por defecto `NAOqi`, `/nao/say` y `/nao/joint_states`: sin los dos primeros el robot no habla y sin el tercero no mira las zonas, así que el barrido fotografiaría desde la pose equivocada), la sesión se pausa sola, con `control {cmd: pause, quien: sistema, motivo: robot}`. Lo que falte fuera de esa lista (LEDs, gestos) solo alerta. La pausa es la de siempre: el reloj de la ronda y el plazo de 30 s sin unmute se detienen, y los planes quedan retenidos. Cuando NAOqi vuelve y se mantiene `robot.reanudar_tras_s`, el `tick` reanuda la sesión. El robot dice la frase de regreso (el momento `regreso` de `frases.yaml`, registrado como `reaccion`) delante de la pista o el turno que se perdió, y después sale lo que quedó retenido. Si no vuelve en `robot.avisar_tras_s`, una sola alerta le pide al operador revisar la red y el bringup:

<<<veoveo/veoveo/core/fsm.py#reconexion>>>

El operador conserva el control. Si pausa durante una pausa del sistema, el juego ya no se reanuda solo. Si pulsa Reanudar con el robot caído, el juego no se reanuda, porque el robot no hablaría (es el bucle de Reanudar y volver a pausar que se vio en Orion el 4 de diciembre), y queda esperando para seguir solo cuando el robot vuelva. Una pausa por `say` fallidos (`sin_voz`) solo se reanuda sola si la sonda confirma la caída y la vuelta; sin eso, decide el operador. Una sesión que inicia con el robot caído arranca en pausa. En la consola, el tallerista lee "el robot se está reconectando" en lugar de "Toca Reanudar", y el operador ve qué falta y cuánto lleva. `robot.avisar_tras_s` es de 90 s porque un corte corto más el relanzamiento del driver ya suman unos 70 s.

#### El guardián del driver

Relanzar solo el proceso de `naoqi_driver`, con los mismos argumentos, arregla la cabeza en unos 35 s sin tocar los demás nodos de SinfonIA ni el juego (medido en Orion). El repo de SinfonIA no se edita, así que `make bringup` lanza `launch/bringup.launch.py`: incluye `naoqi_full_bringup.launch.py` tal cual y agrega el nodo `guardian_driver`, en el mismo contenedor que el driver. La decisión es pura y se prueba con reloj inyectado. Relanza cuando `joint_states` lleva `guardian.sin_datos_s` sin llegar **y** NAOqi responde a su propia sonda de `get_volume`; sin NAOqi, un driver nuevo tampoco conectaría, así que espera a que vuelva la red. Al arrancar y después de cada relanzamiento deja `guardian.gracia_s` para que el driver inicie antes de juzgarlo otra vez:

<<<veoveo/veoveo/core/guardian_driver.py#guardian-driver>>>

El nodo busca el driver en `/proc` por su ejecutable (`argv[0]`, o `argv[1]` si es un intérprete), no por cualquier argumento: un `bash -c` que menciona `naoqi_driver_node` no es el driver. Guarda su línea de comando, le manda SIGINT y, si no termina en `guardian.parar_s`, SIGKILL (un proceso detenido no atiende SIGINT), y lo vuelve a lanzar con el mismo entorno. Las revisiones no se solapan: relanzar bloquea varios segundos y, mientras, otra revisión vería el driver ya parado. El driver relanzado es hijo del guardián, que lo para al cerrarse. Con el driver mudo, el juego queda en pausa (`/nao/joint_states` está en `robot.pausar_si_falta`) y sigue solo cuando el driver vuelve a publicar.

La normalización es la de Peña: quita duplicados seguidos, agrega la postura que pide un gesto y colapsa cadenas de posturas. La única diferencia es que compara las posturas sin distinguir mayúsculas, como naoqi_manipulation:

<<<veoveo/veoveo/core/renderer.py#normalizar>>>

`_ensure_posture` es la de Peña, salvo que solo anota la postura si el servicio respondió bien:

<<<veoveo/veoveo/core/renderer.py#ensure-posture>>>

### Hablar y saber cuándo terminó

`say` le pasa la frase a la estrategia de fin de habla:

<<<veoveo/veoveo/core/renderer.py#accion-say>>>

Las dos estrategias mandan `asynchronous: false`. La de duración cuenta desde que pidió la frase, así que si el servicio resulta bloquear solo espera lo que falte de la estimación:

<<<veoveo/veoveo/core/renderer.py#fin-de-habla>>>

### Cabeza y brazo

`look_at` calcula la fracción de velocidad con la que el giro más largo de los dos tarda `t`, partiendo de la última pose pedida (las posturas la dejan al frente):

<<<veoveo/veoveo/core/renderer.py#accion-look-at>>>

`point_at` usa la misma regla de lado que `plans.py`:

<<<veoveo/veoveo/core/renderer.py#efector-por-lado>>>

<<<veoveo/veoveo/core/renderer.py#accion-point-at>>>

### Pausas, respiración y gestos

<<<veoveo/veoveo/core/renderer.py#accion-wait>>>

<<<veoveo/veoveo/core/renderer.py#accion-breathing>>>

<<<veoveo/veoveo/core/renderer.py#accion-play-animation>>>

### Ojos

Los colores se interpretan como en Peña: nombre en inglés o español, `#rrggbb`, lista o diccionario, en 0–1 o 0–255:

<<<veoveo/veoveo/core/renderer.py#parse-color>>>

El giro es una secuencia de cuadros, cada uno con un segmento encendido y el anterior atenuado, que corre en su propio hilo:

<<<veoveo/veoveo/core/renderer.py#giro-ojos>>>

<<<veoveo/veoveo/core/renderer.py#accion-eyes-spin>>>

## Cómo se prueba

`test_renderer.py` corre el núcleo contra un robot falso, sin ROS y sin dormir: el reloj falso avanza con cada espera y el `say` falso puede bloquear (avanza el reloj lo que dura la frase) o solo encolar (la frase suena cuando terminan las anteriores). Cubre:

- La cola: un `plan_done` por plan y en orden, planes inválidos, una acción que falla, `move_to` y acciones desconocidas.
- `say` sincrónico, `habla_inicio` una vez por plan y solo si hay frases, y las dos estrategias de fin de habla con los dos comportamientos de `say`. El caso que muestra por qué hace falta la estrategia es `bloqueante` con un `say` que solo encola: el plan termina antes de que el robot calle.

<<<veoveo/test/test_renderer.py#test-fin-de-habla>>>

- La normalización y las posturas de Peña, los colores, `look_at` (velocidad, límites y espera), `point_at` (brazo, sostener y bajar), `wait`, la respiración solo en Stand, los gestos por nombre lógico con la configuración real y el giro de ojos, con su hilo real en tiempos cortos.

`test_behavior_renderer_ros.py` prueba `RobotRos` con publishers y clientes de servicio mock: los campos de cada mensaje y petición, un servicio que no está, que no responde o que responde con error, y un plan completo sobre los mocks. Necesita ROS 2 y los mensajes de SinfonIA: en el host se salta, y en el contenedor (`make ros-test`) falla si faltan, con la indicación de correr `make sinfonia-build`. El contenedor se reconoce por `VEOVEO_CONTENEDOR=1`, que define `docker/compose.yaml`; la regla está en `veoveo/test/requisitos.py`, para que un SinfonIA sin compilar no deje el nodo sin probar en silencio.

La **prueba de cierre** es `make cierre-fase3` (`scripts/cierre_fase3.py`). Lanza el `behavior_renderer` real y, en el mismo proceso, un NAOqi falso con los servicios y tópicos de `/nao`, que registra cuándo llega cada llamada y cuándo suena cada frase:

<<<scripts/cierre_fase3.py#naoqi-falso>>>

Primero corre el escenario de salud. El NAOqi falso también ofrece `get_volume` y puede pasar por tres estados: vivo, roto (devuelve 0, como `naoqi_speech` con la sesión muerta) y colgado (no responde dentro del plazo). Con la salud revisada cada 0,5 s sobre una copia de la configuración, `/veoveo/robot` tiene que marcar `NAOqi` en `faltan` en los dos estados malos y volver a `ok` cada vez que NAOqi responde:

<<<scripts/cierre_fase3.py#cierre-salud-naoqi>>>

Después publica de una vez los planes de una ronda armados con `PlanBuilder` (Stand, coro, pista, turno, escuchando, pensando, revelar con acierto, revelar sin acierto y Sit) y verifica que no haya frases pisadas:

<<<scripts/cierre_fase3.py#sin-pisadas>>>

Además revisa `plan_done` en orden y con `ok`, `habla_inicio` junto a la primera frase de cada plan, los 2 s entre "Veo, veo" y "Una cosita", las poses de cabeza de la calibración, LArm para la taza y RArm para la pelota, la respiración solo en Stand, las rutas de los gestos y el giro de los ojos. Corre tres escenarios: `bloqueante` con un `say` que bloquea, `duracion` con un `say` que solo encola, y un control (`bloqueante` con un `say` que encola) en el que la prueba tiene que encontrar frases pisadas; si no las encuentra, la verificación no sirve y el cierre falla.

La reconexión del juego se prueba con `make cierre-reconexion` (`scripts/cierre_reconexion.py`), con el juego completo sin robot. Con un turno abierto, publica que NAOqi no responde. El juego debe pausarse solo, seguir en pausa mientras dure la caída y, cuando NAOqi vuelve, reanudarse solo después de `robot.reanudar_tras_s`, con la frase de regreso, sin que el operador intervenga. La misma prueba cubre el disyuntor del LLM (`docs/lp/fase-4b.md`): con `provider: openai` apuntando a un puerto cerrado, el disyuntor se abre en el preflight y el juez decide en milisegundos, no en el plazo:

<<<scripts/cierre_reconexion.py#cierre-reconexion>>>

El tercer escenario prueba el guardián con un driver falso: `fake_joint_states` publica `/nao/joint_states` y se congela con SIGSTOP. Con la sonda devolviendo 0 (NAOqi caído), el guardián no debe tocarlo; cuando NAOqi responde, debe pararlo y relanzarlo, y `joint_states` tiene que volver con un solo driver corriendo:

<<<scripts/cierre_reconexion.py#cierre-guardian>>>

`cierre-fase3` cubre la otra mitad: con el NAOqi falso respondiendo y su `joint_states` detenido, `/veoveo/robot` marca `/nao/joint_states` y vuelve a `ok` cuando se reanuda.

En Orion se probó lo mismo a mano: con cortes de red de 30 s y de 2 min (filtro de paquetes en el Mac, sin cerrar conexiones), la sonda marcó `NAOqi` a los 13 s, `get_volume` no respondía y después devolvió 0, la voz volvió sola y el driver quedó mudo. Con el driver real congelado con SIGSTOP, el guardián lo relanzó y la cabeza obedeció otra vez a los 47 s.

**Lo que no cubre:**

- El guardián contra un corte de red real de punta a punta: en Orion se probaron por separado el corte (driver mudo) y el relanzamiento del driver congelado.
- La voz trabada del 4 de diciembre: en los cortes probados la voz volvió sola. Si `naoqi_speech` no se recupera (por ejemplo, si NAOqi se reinicia o el robot cambia de IP), el juego queda en pausa y, a los `robot.avisar_tras_s`, se le pide al operador relanzar el bringup.
- NAOqi real: si `say` bloquea, si el giro de cabeza dura `t`, el marco de `point_at`, los nombres y duraciones de los gestos y los grupos `FaceLed0`…`FaceLed7`. Todo eso se verifica en Orion.
- Frases que se pisan por otra causa que no sea el renderer, como una muletilla del `game_manager` mal sincronizada: eso lo prueban los tests de la fase 4e.

## Estado

**Funciona:** el renderer completo contra mocks, con `look_at`, `point_at`, `wait`, `breathing`, `eyes_spin`, `play_animation`, `plan_done` y `plan_progress`, y la prueba de cierre sin robot.

**Queda para Orion** (CLAUDE.md § Checklist para la primera sesión en el lab):

- Si `say` bloquea o solo encola, y elegir `fin_de_habla`. Con `duracion`, ajustar `habla.palabras_por_s` a la voz real.
- Que `look_at` tarde `t` con la fracción calculada (`setAngles` usa un perfil suave, no lineal) y ajustar `cabeza.vel_max`.
- El marco de `point_at`, si `pointAt` bloquea y cuánto sostener el gesto; que bajar el brazo con Stand se vea natural.
- Que existan los gestos de `animaciones`, cuánto duran (`s`) y que ninguno señale con el brazo.
- Que existan los grupos `FaceLed0`…`FaceLed7` y que el giro se vea como giro.
- `go_to_posture` Stand y Sit desde el renderer real.
- Correr el bringup de SinfonIA dentro del proyecto `veoveo` (mismo dominio y red) y lanzar el `behavior_renderer` en lugar del `fake_renderer`.

**Riesgos abiertos:**

- `fake_renderer` estima los tiempos con otras reglas (no espera los gestos ni baja el brazo), así que las duraciones de los cierres sin robot no son las de Orion.
- Si `say` no bloquea y la voz real es más lenta que `palabras_por_s`, la estrategia `duracion` también pisa frases: hay que medir antes de elegirla.
- Un servicio de SinfonIA colgado detiene la cola hasta `servicio_timeout_s` (30 s).
