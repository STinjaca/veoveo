# Bringup de SinfonIA y calibración

Cómo conectar Orion al proyecto `veoveo` y calibrar el montaje del salón. El bringup corre en el mismo proyecto compose que los nodos de veoveo: mismo dominio DDS (`VEOVEO_ROS_DOMAIN_ID`, 17 por defecto) y misma red (`veoveo_default`). Ya no se usa el contenedor `sinfonia_ros2` (dominio 0).

## Cómo está armado

- Las fuentes de SinfonIA son las del workspace compartido (`ros2_naoqi_ws/src/naoqi_*` y `audio_common`). Se montan **solo lectura** en `/workspace/sinfonia_src`; el repo de SinfonIA no se edita.
- Se compilan en volúmenes propios (`veoveo_sinfonia_build`, `veoveo_sinfonia_install` y `veoveo_sinfonia_log`). El `build/`, `install/` y `log/` del workspace compartido no se tocan.
- Todos los targets del Makefile cargan SinfonIA como underlay (`/workspace/sinfonia_ws/install`) antes de veoveo, si está compilado. Sin compilar, el juego y sus pruebas funcionan igual, salvo el `behavior_renderer` real: sus tests (`RobotRos`) fallan en el contenedor y `make cierre-fase3` no corre.
- `SINFONIA_SRC` cambia de dónde salen las fuentes. Por defecto es `../..`, relativo a `docker/`: el `src/` que contiene este repo. Sirve tal cual solo si el repo está en `ros2_naoqi_ws/src/veoveo`.

### Worktrees fuera de `src/`

Un worktree de git del repo **no** va dentro de `ros2_naoqi_ws/src/`: colcon encontraría dos veces los paquetes `veoveo` y `veoveo_interfaces`, y el build del workspace compartido fallaría. Fuera de `src/`, el `../..` por defecto ya no apunta a SinfonIA, así que hay que darle la ruta absoluta:

```bash
git worktree add ../../../veoveo-<tema> -b fix/<tema>     # desde ros2_naoqi_ws/src/veoveo
cd ../../../veoveo-<tema>
export SINFONIA_SRC=$HOME/dev/proyectos/robotica-social/ros2_naoqi_ws/src
make ros-test
```

También se puede poner en el `.env` de ese worktree (`.env` no se copia entre worktrees). `make sinfonia-build` revisa que en esa ruta esté `naoqi_bringup2_sinfonIA` y, si no, falla diciendo qué poner. Todos los worktrees comparten los volúmenes `veoveo_*` y el dominio 17: no corras pruebas en dos a la vez.

## Paso a paso

1. `.env` (copia de `.env.example`): poner `NAO_IP` con la IP de Orion. Nunca se commitea.
2. `make sinfonia-build`, una sola vez (unos 15 min la primera vez, por libqi y naoqi_driver en C++ bajo Rosetta). Es incremental. Si `cc1plus` muere por memoria, baja `SINFONIA_JOBS` (2 por defecto).
3. `make bringup` en una terminal. Lanza `veoveo/launch/bringup.launch.py`, que incluye `naoqi_full_bringup.launch.py` de SinfonIA sin cambios (driver, nodos de manipulación, percepción y habla, y la secuencia de arranque: vida autónoma apagada y postura Stand) y agrega el guardián del driver (abajo). Compila veoveo antes de lanzar. Ctrl-C lo apaga. Sin `NAO_IP` falla con un mensaje.
4. `make bringup-check` en otra terminal: ver abajo.

### Guardián del driver (cortes de red)

Medido en Orion: tras un corte de red, la voz y los LEDs vuelven solos, pero `naoqi_driver` queda vivo y mudo. Deja de publicar `/nao/joint_states` y la cabeza no obedece. El nodo `guardian_driver` lo detecta (sin `joint_states` durante `guardian.sin_datos_s` y con NAOqi respondiendo a `get_volume`) y relanza solo ese proceso con los mismos argumentos. La cabeza vuelve en unos 35 s, sin tocar el resto del bringup ni el juego, que mientras tanto queda en pausa y sigue solo. Se configura en `renderer.yaml` › `guardian`. `make bringup GUARDIAN=off` lanza el bringup sin guardián.

Para probarlo sin cortar la red: congelar el driver con `kill -STOP <pid>` dentro de `veoveo-bringup` (el pid se busca por el ejecutable `naoqi_driver_node`). A los `sin_datos_s` el log del bringup dice `driver mudo (...): lo relanzo`, y unos 35 s después `joint_states` vuelve. Ojo: las pruebas de cierre corren en el dominio de `.env`, el mismo del robot. Con el bringup arriba, córrelas con `VEOVEO_ROS_DOMAIN_ID=18 make …`, o el juego de prueba le manda planes al renderer real.

### Temperatura: `converters.diag.enabled`

El convertidor `diag` de naoqi_driver viene apagado en SinfonIA. `make bringup DIAG=on` lo enciende sin tocar su repo: `scripts/params_driver.py` copia `naoqi_driver_nao.yaml` de SinfonIA en `/tmp` del contenedor, cambia solo esa clave y se la pasa al launch con `driver_params_file:=`. `DIAG=off` (por defecto) deja el valor de SinfonIA. Si SinfonIA renombra la clave, el script falla en vez de agregarla.

Paso 7 del checklist del laboratorio:

1. `make bringup DIAG=on`.
2. `make bringup-check ARGS=--diag`: debe imprimir la temperatura máxima de las piernas, leída con el mismo `LectorDiagnostics` del `game_manager`.
3. `robot.temperatura_fuente: diagnostics` en `session.yaml`.

## Verificar que veoveo ve los tópicos `/nao/...`

`make bringup-check` corre `scripts/verificar_bringup.py` en un contenedor **aparte**, con el mismo entorno que los nodos de veoveo, y revisa en orden:

1. El dominio (`ROS_DOMAIN_ID=17`, o el de `.env`).
2. Que aparezcan `/nao/joint_states` y `/nao/joint_trajectory` (y avisa si faltan la cámara frontal o `/nao/speech`).
3. Que llegue un `JointState` con `HeadYaw` y `HeadPitch`.
4. Con `ARGS=--diag`, que llegue `/diagnostics` con la temperatura de las piernas.

Sale con 0 si todo pasa. `ARGS="--timeout 30"` da más tiempo por paso. A mano, desde `make ros-shell`:

```bash
echo $ROS_DOMAIN_ID                      # 17
ros2 topic list | grep '^/nao/'
ros2 topic echo --once /nao/joint_states
ros2 topic hz /nao/camera/front/image_raw
```

Si no aparece nada:

- Revisar que las dos terminales usen el mismo `VEOVEO_ROS_DOMAIN_ID` (el de `.env`).
- `docker network inspect veoveo_default`: deben estar `veoveo-bringup` y el contenedor que verifica.
- Si los tópicos salen sin `/nao/`, el bringup corrió sin namespace (`BRINGUP_ARGS="namespace:=nao"`).

Sin robot, la misma verificación se prueba con la cabeza falsa: `ros2 run veoveo fake_joint_states` en un contenedor y `make bringup-check` en otro. Esta prueba confirmó el descubrimiento DDS entre dos contenedores de la red `veoveo_default`.

**Ojo con dos sesiones a la vez en la misma máquina.** Todo lo de veoveo comparte el dominio 17 y la red `veoveo_default`: si otra terminal publica `/nao/joint_states` falsos (otra cabeza falsa o un renderer de prueba), se mezclan con los de Orion o de la prueba. Para aislar una prueba, usa otro dominio: `VEOVEO_ROS_DOMAIN_ID=18 make …`.

## Calibración (`make calibrar`)

Escribe `veoveo/config/calibration.local.yaml` (deja el anterior en `calibration.local.yaml.bak`). Ese archivo está en `.gitignore`: las poses y medidas del salón no van al repo, que es público. El `calibration.yaml` del repo es solo el ejemplo, con `calibrado: false`.

El `game_manager` busca la calibración en este orden: el parámetro `calibration_file`, la variable `VEOVEO_CALIBRATION` (ruta vista desde el contenedor), `calibration.local.yaml` junto a la configuración instalada y, si no hay ninguna, el ejemplo del repo. En ese último caso lo avisa al operador al iniciar la sesión.

Con el bringup arriba:

```bash
make calibrar                           # todo, desde cero
make calibrar ARGS=--continuar          # retoma un archivo a medias
make calibrar ARGS="--solo taza,clase"  # repite pasos sueltos (o los crea, si el archivo no existe)
make calibrar ARGS="--objetos taza,pelota,manzana"  # solo los objetos que hay hoy
make calibrar ARGS=--soltar-cabeza      # quita la rigidez de la cabeza para moverla a mano
make validar-calibracion                # valida con el cargador del game_manager
```

Orden: por cada zona del barrido (izquierda, centro, derecha), su pose y luego la de cada objeto de esa zona; al final, la pose para hablarle a la clase. La zona de cada objeto sale del `calibration.yaml` de ejemplo instalado. Si un objeto no tiene zona, el script la pregunta.

En cada pose, el operador centra la cabeza y pulsa Enter. La cabeza se mueve a mano (con `--soltar-cabeza`) o con `a`/`d` (girar) y `w`/`s` (subir o bajar), 0,05 rad por empujón (`--paso`), que van por `/nao/joint_trajectory`. `o` omite el paso y `q` sale guardando lo hecho. Al guardar, se toma la primera lectura de `/nao/joint_states` que llega **después** del Enter. En cada objeto se escribe además su punto, medido con cinta: `x y z` en metros, marco del torso (x adelante, y a la izquierda del robot, z arriba).

**Objetos de hoy.** Si hoy no están los 12 objetos, lístalos en `objetos` de `veoveo/config/session.yaml` (o pásalos con `--objetos`). `calibrar` recorre solo esos, y la calibración se da por completa con ellos. `make preflight` dice qué falta por calibrar de los de hoy y qué objetos no se usan hoy. Con la lista vacía cuentan todos. La elección del objeto también se limita a esa lista: lo que la visión vea de otros objetos no cuenta, el respaldo por calibración y la reserva solo valen si están hoy (si la reserva no está, se elige uno de los de hoy sin verlo y se alerta), y si el objeto de práctica no está, no hay ronda de práctica.

El archivo se guarda después de cada paso. `calibrado` queda en `false` hasta que la calibración está completa: las tres zonas, la clase y, para cada objeto de hoy (o de todo el catálogo), zona, pose y punto, con los ángulos dentro de los límites de la cabeza y los puntos a menos de 5 m. Al final, `calibrar` valida el archivo con `cargar_calibracion`, la función con la que lo carga el `game_manager`, y sale con 0 solo si queda listo para una sesión. `--continuar` y `--solo` solo aceptan archivos escritos por `calibrar`: nunca terminan de "calibrar" los valores de ejemplo. Si el archivo no existe, `--solo` lo crea vacío y calibra solo esos pasos.

Sin robot:

- `make calibrar-mock`: lo mismo con `fake_joint_states`, escribiendo en `logs/calibracion_mock.yaml`. La cabeza falsa obedece a `a`/`d`/`w`/`s` y a `ros2 param set /fake_joint_states head_yaw 0.4`.
- `make cierre-calibracion`: un operador simulado hace una calibración completa, repite la clase con `--solo`, sale a mitad, la termina con `--continuar`, calibra dos objetos de hoy con `--objetos` y `--solo` sin archivo previo, y comprueba cada pose y cada punto contra la cabeza falsa. Escribe en `logs/`.
