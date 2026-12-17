.PHONY: help bootstrap up down restart logs health test backup restore shell clean

help:
	@echo "Targets:"
	@echo "  bootstrap  create layout + .env, build and start the stack"
	@echo "  up/down    start or stop containers"
	@echo "  logs       follow application logs"
	@echo "  health     container + HTTP health status"
	@echo "  test       run the Stage 1 smoke test"
	@echo "  backup     create a timestamped backup in backups/"
	@echo "  restore    restore a backup (ARGS=backups/file.tar.gz)"
	@echo "  shell      open a shell in the app container"

bootstrap:
	@bash scripts/bootstrap.sh

up:
	docker compose up -d

down:
	docker compose down

restart:
	docker compose restart ocr-app

logs:
	docker compose logs -f --tail=100 ocr-app

health:
	@docker inspect --format '{{.State.Status}} {{.State.Health.Status}}' ocrbench-app
	@curl -s http://localhost:$${APP_PORT:-8080}/healthz | python3 -m json.tool

test:
	@bash scripts/smoke_test.sh

backup:
	@bash scripts/backup.sh

restore:
	@bash scripts/restore.sh $(ARGS)

shell:
	docker compose exec ocr-app bash

clean:
	docker compose down -v
