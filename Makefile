COMPOSE      = docker compose
COMPOSE_OCI  = docker compose -f docker-compose.yml -f deploy/oci/docker-compose.oci.yml
PY           = backend/.venv/bin/python

.PHONY: help secrets env up up-oci down logs ps demo eval-llm pull-model backup test test-backend test-frontend dev-api dev-worker dev-ui

help:            ## list targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

secrets:         ## generate encryption key + JWT secret into ./secrets (never commit)
	@mkdir -p secrets && chmod 700 secrets
	@test -s secrets/fernet_keys || python3 -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())" > secrets/fernet_keys
	@test -s secrets/jwt_secret || python3 -c "import secrets;print(secrets.token_hex(32))" > secrets/jwt_secret
	@chmod 600 secrets/* && echo "secrets ready - back up secrets/fernet_keys in your password manager"

env:             ## create .env from the template
	@test -f .env || (cp .env.example .env && echo "created .env - edit POSTGRES_PASSWORD first")

up: secrets env  ## build and start everything (local)
	$(COMPOSE) up -d --build

up-oci: secrets env ## start with the Oracle Always Free resource profile
	$(COMPOSE_OCI) up -d --build

down:            ## stop
	$(COMPOSE) down

logs:            ## follow api + worker logs
	$(COMPOSE) logs -f --tail=100 api worker

ps:
	$(COMPOSE) ps

demo:            ## load ~6 months of synthetic transactions (demo@example.com / demo-password-123)
	$(COMPOSE) exec api entrypoint demo

pull-model:      ## pull another Ollama model, e.g. make pull-model MODEL=qwen3:4b-instruct-2507-q4_K_M
	$(COMPOSE) exec ollama ollama pull $(MODEL)

eval-llm:        ## compare local LLMs on accuracy + latency (models must be pulled first)
	$(COMPOSE) exec worker entrypoint eval-llm $(if $(MODELS),--models $(MODELS),)

backup:          ## encrypted DB dump (needs AGE_RECIPIENT; see deploy/oci/backup.sh)
	bash deploy/oci/backup.sh

test: test-backend test-frontend ## run all tests

test-backend:    ## pytest against a throw-away Postgres (pgserver) - no Docker needed
	cd backend && .venv/bin/python -m pytest -q

test-frontend:   ## type-check + production build
	cd frontend && npm run build

dev-api:         ## run the API from source (needs MAILLEDGER__* env, see README "Development")
	cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000

dev-worker:
	cd backend && .venv/bin/python -m app.worker.main

dev-ui:          ## Vite dev server on :5173, proxies /api to :8000
	cd frontend && npm run dev
