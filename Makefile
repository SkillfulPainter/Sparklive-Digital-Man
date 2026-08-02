PYTHON_VENV=app/venv
PYTHON=$(PYTHON_VENV)/bin/python
PIP=$(PYTHON_VENV)/bin/pip
NPM=npm

.PHONY: venv backend-install frontend-install frontend-build test run

venv:
	@test -x $(PYTHON) || python3 -m venv $(PYTHON_VENV)

backend-install: venv
	$(PIP) install -r backend/requirements.txt

frontend-install:
	cd frontend && $(NPM) install

frontend-build:
	cd frontend && $(NPM) run build

test: venv
	$(PYTHON) -m unittest discover -s backend -p 'test_*.py' -v

run: venv
	$(PYTHON) -m uvicorn backend.main:app --host 0.0.0.0 --port 8000
