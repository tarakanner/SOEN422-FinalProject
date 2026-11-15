PYTHON ?= python3
VENV := $(abspath .venv)
PORT ?= 5050

.PHONY: setup dev test
setup:
	$(PYTHON) -m venv "$(VENV)"
	"$(VENV)/bin/python" -m pip install -r web/requirements.txt

dev:
	@test -x "$(VENV)/bin/python" || (echo 'Run make setup first.'; exit 1)
	cd web && PORT=$(PORT) "$(VENV)/bin/python" -m server

test:
	cd web && "$(VENV)/bin/python" -m unittest discover -s tests -v
