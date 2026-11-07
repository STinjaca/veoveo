PYTHON ?= python3
LP_TEX_PKGS = framed fancyvrb polyglossia fontspec unicode-math xcolor geometry hyperref bookmark

.PHONY: lp lp-check lp-deps test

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

## Tests de la lógica sin ROS
test:
	cd veoveo && $(PYTHON) -m pytest test -q
