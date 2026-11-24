# Bringup de SinfonIA

Cómo conectar Orion al proyecto `veoveo`. El bringup corre en el mismo proyecto compose que los nodos de veoveo: mismo dominio DDS (`VEOVEO_ROS_DOMAIN_ID`, 17 por defecto) y misma red (`veoveo_default`). Ya no se usa el contenedor `sinfonia_ros2` (dominio 0).

## Cómo está armado

- Las fuentes de SinfonIA son las del workspace compartido (`ros2_naoqi_ws/src/naoqi_*` y `audio_common`). Se montan **solo lectura** en `/workspace/sinfonia_src`; el repo de SinfonIA no se edita.
- Se compilan en volúmenes propios (`veoveo_sinfonia_build`, `veoveo_sinfonia_install` y `veoveo_sinfonia_log`). El `build/`, `install/` y `log/` del workspace compartido no se tocan.
- Todos los targets del Makefile cargan SinfonIA como underlay (`/workspace/sinfonia_ws/install`) antes de veoveo, si está compilado. Sin compilar, todo lo demás funciona igual.
- `SINFONIA_SRC` en `.env` cambia de dónde salen las fuentes (ruta relativa a `docker/`). Por defecto es `../..`, el `src/` que contiene este repo.

## Paso a paso

1. `.env` (copia de `.env.example`): poner `NAO_IP` con la IP de Orion. Nunca se commitea.
2. `make sinfonia-build`, una sola vez (unos 15 min la primera vez, por libqi y naoqi_driver en C++ bajo Rosetta). Es incremental. Si `cc1plus` muere por memoria, baja `SINFONIA_JOBS` (2 por defecto).
3. `make bringup` en una terminal. Hace lo mismo que `naoqi_full_bringup.launch.py` de SinfonIA: driver, nodos de manipulación, percepción y habla, y la secuencia de arranque (vida autónoma apagada y postura Stand). Ctrl-C lo apaga. Sin `NAO_IP` falla con un mensaje.
4. `make bringup-check` en otra terminal: ver abajo.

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


**Ojo con dos sesiones a la vez en la misma máquina.** Todo lo de veoveo comparte el dominio 17 y la red `veoveo_default`: si otra terminal publica tópicos `/nao/...` falsos, sus `/nao/joint_states` se mezclan con los de Orion o de la prueba. Para aislar una prueba, usa otro dominio: `VEOVEO_ROS_DOMAIN_ID=18 make …`.
