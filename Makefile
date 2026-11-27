PYTHON ?= python3
VENV := $(abspath .venv)
PORT ?= 5050
SERIAL_PORT ?=

.PHONY: setup dev test ttgo ttgo-setup ttgo-upload ttgo-monitor
setup:
	$(PYTHON) -m venv "$(VENV)"
	"$(VENV)/bin/python" -m pip install -r web/requirements.txt

dev:
	@test -x "$(VENV)/bin/python" || (echo 'Run make setup first.'; exit 1)
	cd web && PORT=$(PORT) "$(VENV)/bin/python" -m server

test:
	cd web && "$(VENV)/bin/python" -m unittest discover -s tests -v

# Turn on the hotspot first; credentials live in ignored firmware/.../secrets.h.
# With one USB board connected, the serial port is detected automatically.
ttgo:
	bash scripts/reporter.sh run "$(SERIAL_PORT)"

ttgo-setup:
	bash scripts/reporter.sh setup

ttgo-upload:
	bash scripts/reporter.sh upload "$(SERIAL_PORT)"

ttgo-monitor:
	bash scripts/reporter.sh monitor "$(SERIAL_PORT)"
