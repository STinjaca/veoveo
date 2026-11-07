PYTHON ?= python3
LP_TEX_PKGS = framed fancyvrb polyglossia fontspec unicode-math xcolor geometry hyperref bookmark

# Entorno ROS 2 aislado: proyecto compose `veoveo`, volúmenes veoveo_*, dominio DDS propio.
ENV_FILE := $(wildcard .env)
COMPOSE = docker compose -f docker/compose.yaml -p veoveo $(if $(ENV_FILE),--env-file .env)
ROS_ENV = source /opt/ros/jazzy/setup.bash && if [ -f install/setup.bash ]; then source install/setup.bash; fi
RUN = $(COMPOSE) run --rm ros bash -lc
BRIDGE_PORT ?= 9090

.PHONY: test ros-build ros-test ros-shell ros-clean ros-bridge cierre-fase4 cierre-fase7a lp lp-check lp-deps

## Tests de la lógica sin ROS, en el host (rápido)
test:
	cd veoveo && $(PYTHON) -m pytest test -q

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

## Prueba de cierre de la fase 4: sesión completa sin robot (deja logs/cierre-fase4.jsonl)
cierre-fase4:
	$(RUN) '$(ROS_ENV) && colcon build && source install/setup.bash && cd src/veoveo && python3 scripts/cierre_fase4.py --out logs/cierre-fase4.jsonl'

## Prueba de cierre de la fase 7a: la misma sesión, verificando el JSONL del event_logger
cierre-fase7a:
	$(RUN) '$(ROS_ENV) && colcon build && source install/setup.bash && cd src/veoveo && python3 scripts/cierre_fase7a.py'

## rosbridge en el puerto $(BRIDGE_PORT) (para la consola). Falla si el puerto está ocupado.
ros-bridge:
	@if lsof -nP -iTCP:$(BRIDGE_PORT) -sTCP:LISTEN >/dev/null 2>&1; then \
	  echo "El puerto $(BRIDGE_PORT) está ocupado:"; lsof -nP -iTCP:$(BRIDGE_PORT) -sTCP:LISTEN; \
	  echo "Libéralo o usa otro: make ros-bridge BRIDGE_PORT=9095"; exit 1; fi
	$(COMPOSE) run --rm -p $(BRIDGE_PORT):9090 ros bash -lc '$(ROS_ENV) && ros2 launch rosbridge_server rosbridge_websocket_launch.xml'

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
