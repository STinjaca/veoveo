PYTHON ?= python3
LP_TEX_PKGS = framed fancyvrb polyglossia fontspec unicode-math xcolor geometry hyperref bookmark

# Entorno ROS 2 aislado: proyecto compose `veoveo`, volúmenes veoveo_*, dominio DDS propio.
ENV_FILE := $(wildcard .env)
COMPOSE = docker compose -f docker/compose.yaml -p veoveo $(if $(ENV_FILE),--env-file .env)
# SinfonIA (make sinfonia-build) va como underlay, en sus propios volúmenes; si no está compilado, se omite.
SINFONIA_WS = /workspace/sinfonia_ws
ROS_ENV = source /opt/ros/jazzy/setup.bash \
  && if [ -f $(SINFONIA_WS)/install/setup.bash ]; then source $(SINFONIA_WS)/install/setup.bash; fi \
  && if [ -f install/setup.bash ]; then source install/setup.bash; fi
RUN = $(COMPOSE) run --rm ros bash -lc
BRIDGE_PORT ?= 9090
CONSOLA_PORT ?= 8000
CIERRE6_PORT ?= 9097
CIERRE5_PORT ?= 9098
MIC_PY = host/mic_client/.venv/bin/python
MIC_ARGS ?=
# Bringup de SinfonIA. DIAG=on enciende converters.diag.enabled (/diagnostics con la temperatura).
DIAG ?= off
# GUARDIAN=off: sin el guardián que relanza naoqi_driver cuando queda mudo tras un corte de red.
GUARDIAN ?= on
BRINGUP_ARGS ?=
SINFONIA_JOBS ?= 2

GENAI_REQ = veoveo/requirements-genai.txt
GENAI_VERSION = $(shell sed -n 's/^google-genai==//p' $(GENAI_REQ))

.PHONY: genai-deps probar-gemini test-gemini test test-consola test-mic mic-deps mic-cert mic medir-stt cierre-fase5 cierre-fase5-ceros ros-build ros-test ros-shell ros-clean ros-bridge juego-consola consola consola-deps cierre-fase3 cierre-reconexion cierre-fase4 cierre-fase6 cierre-fase7a sinfonia-build bringup bringup-check calibrar calibrar-mock validar-calibracion cierre-calibracion preflight lp lp-check lp-deps

# Falla con un mensaje claro si el puerto $(1) del Mac ya está en uso.
define puerto_libre
	@if lsof -nP -iTCP:$(1) -sTCP:LISTEN >/dev/null 2>&1; then \
	  echo "El puerto $(1) está ocupado:"; lsof -nP -iTCP:$(1) -sTCP:LISTEN; \
	  echo "Libéralo o usa otro: make $@ $(2)=<puerto>"; exit 1; fi
endef

## Tests de la lógica sin ROS, en el host (rápido): pytest, la consola y el mic_client
test: test-consola test-mic
	cd veoveo && $(PYTHON) -m pytest test -q

## SDK de Gemini (versión fija en $(GENAI_REQ)) en el volumen veoveo_pydeps del contenedor
genai-deps:
	@$(RUN) 'python3 -c "import google.genai as g, sys; sys.exit(g.__version__ != \"$(GENAI_VERSION)\")" 2>/dev/null \
	  && echo "google-genai $(GENAI_VERSION) ya está instalado" \
	  || python3 -m pip install -q --disable-pip-version-check --break-system-packages --upgrade \
	       --target /opt/veoveo-py -r src/veoveo/$(GENAI_REQ)'

## Una llamada real por interfaz a Gemini (necesita .env; ver docs/gcp.md). Opciones en ARGS, p. ej. ARGS="--repeticiones 5"
probar-gemini: genai-deps
	$(RUN) 'cd src/veoveo && python3 scripts/probar_gemini.py $(ARGS)'

## Pruebas reales contra Gemini (marcadas `gemini`; make test no las corre)
test-gemini: genai-deps
	$(RUN) 'cd src/veoveo/veoveo && python3 -m pytest test -q -m gemini --gemini'

## Tests del mic_client (sin micrófono, sin Whisper y sin rosbridge). Necesita `make mic-deps`.
test-mic:
	@if [ -x $(MIC_PY) ]; then cd host/mic_client && .venv/bin/python -m pytest test -q; \
	else echo "test-mic: falta el entorno del mic_client; créalo con 'make mic-deps'."; fi

## Entorno de Python del mic_client en host/mic_client/.venv (uv si está, si no venv)
mic-deps:
	@if command -v uv >/dev/null 2>&1; then \
	  uv venv -q --python 3.12 host/mic_client/.venv && uv pip install -q --python $(MIC_PY) -r host/mic_client/requirements.txt; \
	else \
	  python3 -m venv host/mic_client/.venv && $(MIC_PY) -m pip install -q -r host/mic_client/requirements.txt; fi

## Certificado local para la app del micrófono (HTTPS), en host/mic_client/.certs (ignorado). MIC_CERT_ARGS="--forzar" lo rehace
mic-cert:
	cd host/mic_client && .venv/bin/python -m mic_client.certificado $(MIC_CERT_ARGS)

## mic_client contra rosbridge en el puerto $(BRIDGE_PORT). Por defecto, modo web: imprime la URL de la app para el celular.
## Respaldo con micrófono físico: MIC_ARGS="--modo ceros" o MIC_ARGS="--modo manual"
mic: mic-cert
	cd host/mic_client && .venv/bin/python -m mic_client --ws ws://localhost:$(BRIDGE_PORT) $(MIC_ARGS)

## Latencia y errores de Whisper con frases inventadas sintetizadas (macOS); tabla en logs/stt/
medir-stt:
	$(MIC_PY) scripts/medir_stt.py $(MIC_ARGS)

## Prueba de cierre de la fase 5 sin robot: la app del micrófono en Chrome (HTTPS) y el mic_client real contra el juego
cierre-fase5: consola-deps
	$(call puerto_libre,$(CIERRE5_PORT),CIERRE5_PORT)
	$(RUN) '$(ROS_ENV) && colcon build'
	$(MIC_PY) scripts/cierre_fase5.py --port $(CIERRE5_PORT) --compose "$(COMPOSE)"

## Respaldo con micrófono físico: el mic_client en modo ceros (audio simulado) contra el juego
cierre-fase5-ceros:
	$(call puerto_libre,$(CIERRE5_PORT),CIERRE5_PORT)
	$(RUN) '$(ROS_ENV) && colcon build'
	$(MIC_PY) scripts/cierre_fase5_ceros.py --port $(CIERRE5_PORT) --compose "$(COMPOSE)"

## Tests de la lógica de la consola (Node, sin navegador ni ROS)
test-consola:
	@command -v node >/dev/null 2>&1 || { echo "Falta Node.js (>= 22) para los tests de la consola."; exit 1; }
	cd host/console && node --test test/*.test.js

## colcon build en el contenedor aislado (incremental: build/install en volúmenes veoveo_*)
ros-build:
	$(RUN) '$(ROS_ENV) && colcon build'

## colcon build + test en el contenedor aislado
ros-test:
	$(RUN) '$(ROS_ENV) && colcon build && source install/setup.bash && colcon test && colcon test-result --verbose'

## Shell en el contenedor aislado
ros-shell:
	$(COMPOSE) run --rm ros bash

## Borra solo los recursos del proyecto veoveo (contenedores, red y volúmenes veoveo_*)
ros-clean:
	$(COMPOSE) down --volumes --remove-orphans

## Compila SinfonIA (fuentes del workspace compartido, montadas solo lectura) en los volúmenes
## veoveo_sinfonia_*. Incremental; la primera vez tarda (~15 min: libqi y naoqi_driver en C++ bajo
## Rosetta). SINFONIA_JOBS limita la compilación en paralelo: con más, cc1plus se queda sin memoria.
sinfonia-build:
	$(RUN) 'source /opt/ros/jazzy/setup.bash \
	  && if [ ! -d /workspace/sinfonia_src/naoqi_bringup2_sinfonIA ]; then \
	       echo "No está naoqi_bringup2_sinfonIA en SINFONIA_SRC (montado en /workspace/sinfonia_src)."; \
	       echo "Fuera de ros2_naoqi_ws/src, define SINFONIA_SRC con la ruta absoluta (docs/bringup.md)."; exit 1; fi \
	  && cd $(SINFONIA_WS) \
	  && MAKEFLAGS=-j$(SINFONIA_JOBS) colcon build --parallel-workers 1 --event-handlers console_cohesion- status- \
	       --base-paths /workspace/sinfonia_src/naoqi_* /workspace/sinfonia_src/audio_common \
	       --packages-up-to naoqi_bringup2_sinfonIA'

## Bringup de SinfonIA contra Orion dentro del proyecto veoveo (dominio 17, red veoveo_default),
## por launch/bringup.launch.py: el de SinfonIA sin cambios más el guardián que relanza naoqi_driver
## si queda mudo tras un corte (GUARDIAN=off lo quita). NAO_IP sale de .env. DIAG=on enciende
## /diagnostics sin editar SinfonIA. Ctrl-C lo apaga.
bringup:
	$(COMPOSE) run --rm --name veoveo-bringup ros bash -lc '$(ROS_ENV) \
	  && if [ -z "$$NAO_IP" ]; then echo "Falta NAO_IP en .env (ver .env.example)."; exit 1; fi \
	  && if ! ros2 pkg prefix naoqi_bringup2_sinfonIA >/dev/null 2>&1; then echo "SinfonIA no está compilado: corre make sinfonia-build."; exit 1; fi \
	  && python3 src/veoveo/scripts/params_driver.py --diag $(DIAG) --out /tmp/naoqi_driver_veoveo.yaml \
	       --base "$$(ros2 pkg prefix naoqi_bringup2_sinfonIA)/share/naoqi_bringup2_sinfonIA/config/naoqi_driver_nao.yaml" \
	  && colcon build --packages-select veoveo_interfaces veoveo >/dev/null && source install/setup.bash \
	  && ros2 launch veoveo bringup.launch.py guardian:=$(if $(filter off,$(GUARDIAN)),false,true) \
	       nao_ip:=$$NAO_IP driver_params_file:=/tmp/naoqi_driver_veoveo.yaml $(BRINGUP_ARGS)'

## Desde OTRO contenedor del proyecto, como los nodos de veoveo: dominio, tópicos /nao/..., un
## mensaje de /nao/joint_states y, con DIAG=on en el bringup, la temperatura de /diagnostics.
bringup-check:
	$(RUN) '$(ROS_ENV) && python3 src/veoveo/scripts/verificar_bringup.py $(ARGS)'

## Antes de una sesión real: provider no mock, calibración del salón, variables de Gemini, logs/
## escribible y mic_client accesible. Sale con 1 y lista lo que falta. MIC_URL=https://<ip>:8443
MIC_URL ?= https://localhost:8443
preflight:
	python3 scripts/preflight.py --mic-url $(MIC_URL)

## Calibración en el montaje (con make bringup arriba): escribe veoveo/config/calibration.local.yaml
## (ignorado por git; el calibration.yaml del repo es solo el ejemplo)
## (respaldo en .bak). ARGS="--continuar", ARGS="--solo taza,clase" o ARGS="--soltar-cabeza".
calibrar:
	$(COMPOSE) run --rm ros bash -lc '$(ROS_ENV) && colcon build && source install/setup.bash \
	  && ros2 run veoveo calibrar --salida src/veoveo/veoveo/config/calibration.local.yaml $(ARGS)'

## La misma calibración sin robot, con una cabeza falsa (fake_joint_states), en logs/calibracion_mock.yaml.
## La cabeza se mueve con a/d/w/s o con `ros2 param set /fake_joint_states head_yaw 0.4`.
calibrar-mock:
	$(COMPOSE) run --rm ros bash -lc '$(ROS_ENV) && colcon build && source install/setup.bash \
	  && mkdir -p src/veoveo/logs && (ros2 run veoveo fake_joint_states >/dev/null 2>&1 &) \
	  && ros2 run veoveo calibrar --salida src/veoveo/logs/calibracion_mock.yaml $(ARGS)'

## Valida un calibration.yaml con el cargador del game_manager. CAL=<ruta relativa al repo>
CAL ?= veoveo/config/calibration.local.yaml
validar-calibracion:
	$(RUN) '$(ROS_ENV) && colcon build && source install/setup.bash \
	  && ros2 run veoveo calibrar --validar src/veoveo/$(CAL)'

## Prueba de la calibración sin robot: un operador simulado contra fake_joint_states (logs/)
cierre-calibracion:
	$(RUN) '$(ROS_ENV) && colcon build && source install/setup.bash && cd src/veoveo && python3 scripts/cierre_calibracion.py'

## Prueba de cierre de la fase 3 sin robot: el behavior_renderer real contra un NAOqi falso (say que bloquea y que encola)
cierre-fase3:
	$(RUN) '$(ROS_ENV) && colcon build && source install/setup.bash && cd src/veoveo && python3 scripts/cierre_fase3.py'

## Prueba de cierre de la resiliencia: el juego se pausa y se reanuda solo si el robot se cae, y el disyuntor del LLM sin red
cierre-reconexion:
	$(RUN) '$(ROS_ENV) && colcon build && source install/setup.bash && cd src/veoveo && python3 scripts/cierre_reconexion.py'

## Prueba de cierre de la fase 4: una sesión llm y una guion completas sin robot (deja los JSONL en logs/)
cierre-fase4:
	$(RUN) '$(ROS_ENV) && colcon build && source install/setup.bash && cd src/veoveo && python3 scripts/cierre_fase4.py --out-dir logs'

## Prueba de cierre de la fase 7a: la misma sesión, verificando el JSONL del event_logger
cierre-fase7a:
	$(RUN) '$(ROS_ENV) && colcon build && source install/setup.bash && cd src/veoveo && python3 scripts/cierre_fase7a.py'

## rosbridge solo, en el puerto $(BRIDGE_PORT), para un juego que corre en otro contenedor.
ros-bridge:
	$(call puerto_libre,$(BRIDGE_PORT),BRIDGE_PORT)
	$(COMPOSE) run --rm -p $(BRIDGE_PORT):9090 ros bash -lc '$(ROS_ENV) && ros2 launch rosbridge_server rosbridge_websocket_launch.xml'

## Juego sin robot + rosbridge en el mismo contenedor (puerto $(BRIDGE_PORT)). Abre la consola con `make consola`.
juego-consola:
	$(call puerto_libre,$(BRIDGE_PORT),BRIDGE_PORT)
	$(COMPOSE) run --rm -p $(BRIDGE_PORT):9090 ros bash -lc '$(ROS_ENV) && colcon build && source install/setup.bash && ros2 launch veoveo juego_sin_robot.launch.py bridge:=true $(ARGS)'

## Sirve la consola en http://<este Mac>:$(CONSOLA_PORT) (?vista=tallerista u ?vista=operador; &ws=ws://host:puerto si rosbridge no está en el 9090)
consola:
	$(call puerto_libre,$(CONSOLA_PORT),CONSOLA_PORT)
	@echo "Tallerista: http://localhost:$(CONSOLA_PORT)/?vista=tallerista&ws=ws://localhost:$(BRIDGE_PORT)"
	@echo "Operador:   http://localhost:$(CONSOLA_PORT)/?vista=operador&ws=ws://localhost:$(BRIDGE_PORT)"
	$(PYTHON) -m http.server $(CONSOLA_PORT) --directory host/console

## Dependencias de la prueba de cierre de la consola (playwright-core, con el Chrome instalado)
consola-deps:
	@command -v node >/dev/null 2>&1 || { echo "Falta Node.js (>= 22)."; exit 1; }
	cd host/console && npm ci --no-audit --no-fund

## Prueba de cierre de la fase 6: la consola en Chrome sin ventana contra el juego sin robot
cierre-fase6: consola-deps
	$(call puerto_libre,$(CIERRE6_PORT),CIERRE6_PORT)
	$(RUN) '$(ROS_ENV) && colcon build'
	node scripts/cierre_fase6.mjs --port $(CIERRE6_PORT) --compose "$(COMPOSE)"

## Genera docs/lp/build/veoveo-lp.pdf
lp: lp-deps
	$(PYTHON) docs/lp/build_lp.py

## Expande y valida los fragmentos sin llamar a pandoc
lp-check:
	$(PYTHON) docs/lp/build_lp.py --check

lp-deps:
	@command -v pandoc >/dev/null 2>&1 || { \
	  echo "Falta pandoc. Instálalo con:"; \
	  echo "  macOS:  brew install pandoc"; \
	  echo "  Ubuntu: sudo apt install pandoc"; \
	  exit 1; }
	@command -v xelatex >/dev/null 2>&1 || { \
	  echo "Falta xelatex. Instálalo con:"; \
	  echo "  macOS (TeX completo):  brew install --cask mactex-no-gui"; \
	  echo "  macOS (con BasicTeX):  sudo tlmgr update --self && sudo tlmgr install xetex"; \
	  echo "  Ubuntu:                sudo apt install texlive-xetex texlive-lang-spanish"; \
	  echo "Si acabas de instalarlo, abre una terminal nueva (PATH de /Library/TeX/texbin)."; \
	  exit 1; }
	@# Paquetes LaTeX que usa la plantilla de pandoc y que BasicTeX no trae.
	@missing=""; for p in $(LP_TEX_PKGS); do \
	  kpsewhich $$p.sty >/dev/null 2>&1 || missing="$$missing $$p"; done; \
	if [ -n "$$missing" ]; then \
	  echo "Faltan paquetes LaTeX:$$missing. Instálalos con:"; \
	  echo "  macOS (BasicTeX/MacTeX): sudo tlmgr install$$missing"; \
	  echo "  Ubuntu:                  sudo apt install texlive-latex-extra"; \
	  exit 1; fi
