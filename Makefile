.PHONY: hooks-install hooks-run lint format test app jupyter pilot-th pilot check-london run-london

hooks-install:
	uv run pre-commit install

hooks-run:
	uv run pre-commit run --all-files

lint:
	uv run ruff check .

format:
	uv run ruff format .

test:
	uv run pytest

app:
	uv run streamlit run app.py

jupyter:
	uv run jupyter lab

pilot-th:
	uv run python -m src.run_pipeline --boroughs E09000030

pilot:
	uv run python -m src.run_pipeline --boroughs E09000030 E09000031

check-london:
	uv run python -m src.run_pipeline --all-london

run-london:
	uv run python -m src.run_pipeline --all-london --export
