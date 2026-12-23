.PHONY: sandbox-image up down test lint

sandbox-image:            ## build the image every sandbox container uses
	docker build -t agentrun-sandbox:latest sandbox/

up: sandbox-image         ## start the full stack with 2 workers
	docker compose up --build --scale worker=2

down:
	docker compose down

test:
	pytest -v

lint:
	ruff check . && ruff format --check .
