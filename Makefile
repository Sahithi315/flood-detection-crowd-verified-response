.PHONY: install data flood overlay seed eval run test

PYTHON := .venv/Scripts/python
PIP := .venv/Scripts/pip

install:
	python -m venv .venv
	$(PIP) install --upgrade pip
	$(PIP) install -r requirements.txt
	cd frontend && npm install

data:
	$(PYTHON) -m gis.download_data

flood:
	$(PYTHON) -m gis.flood_detection

overlay:
	$(PYTHON) -m gis.overlay_exposure

seed:
	$(PYTHON) -m backend.seed_synthetic

eval:
	$(PYTHON) -m notebooks.evaluate_prioritization

validate:
	$(PYTHON) -m gis.validate

test:
	$(PYTHON) -m pytest -v

run-backend:
	$(PYTHON) -m uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload

run-frontend:
	cd frontend && npm run dev
