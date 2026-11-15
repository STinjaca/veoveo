PYTHON ?= python3
LP_TEX_PKGS = framed fancyvrb polyglossia fontspec unicode-math xcolor geometry hyperref bookmark

# Entorno ROS 2 aislado: proyecto compose `veoveo`, volúmenes veoveo_*, dominio DDS propio.
ENV_FILE := $(wildcard .env)
COMPOSE = docker compose -f docker/compose.yaml -p veoveo $(if $(ENV_FILE),--env-file .env)
ROS_ENV = source /opt/ros/jazzy/setup.bash && if [ -f install/setup.bash ]; then source install/setup.bash; fi
RUN = $(COMPOSE) run --rm ros bash -lc
BRIDGE_PORT ?= 9090
CONSOLA_PORT ?= 8000
CIERRE6_PORT ?= 9097

.PHONY: test test-consola ros-build ros-test ros-shell ros-clean ros-bridge juego-consola consola consola-deps cierre-fase4 cierre-fase6 cierre-fase7a lp lp-check lp-deps

# Falla con un mensaje claro si el puerto $(1) del Mac ya está en uso.
define puerto_libre
	@if lsof -nP -iTCP:$(1) -sTCP:LISTEN >/dev/null 2>&1; then \
	  echo "El puerto $(1) está ocupado:"; lsof -nP -iTCP:$(1) -sTCP:LISTEN; \
	  echo "Libéralo o usa otro: make $@ $(2)=<puerto>"; exit 1; fi
endef

## Tests de la lógica sin ROS, en el host (rápido): pytest y la lógica de la consola
test: test-consola
	cd veoveo && $(PYTHON) -m pytest test -q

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

## Prueba de cierre: una sesión G y una L completas sin robot (deja logs/cierre-fase4-{G,L}.jsonl)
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
