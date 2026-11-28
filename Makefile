.PHONY: up test health plan down
up:
	docker compose up -d --build --wait

test:
	docker compose exec -T app pytest -q

health:
	curl -fsS http://127.0.0.1:19748/healthz

plan:
	docker compose exec -T app python -m bargebill.cli plan --summary

down:
	docker compose down
