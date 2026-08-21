.DEFAULT_GOAL := help

DEV_COMPOSE := docker compose -f docker-compose-dev.yml
PROD_COMPOSE := docker compose -f docker-compose.yml
WORKER_ID ?= analyser
export NODE_ENV WORKER_ID

.PHONY: help install install-python install-node playwright \
	dev dev-vllm dev-infra dev-down dev-logs \
	prod prod-vllm prod-up prod-down prod-logs \
	vllm-up vllm-down vllm-logs vllm-prod-up vllm-prod-down vllm-prod-logs \
	frontend backend worker build lint typecheck config ps

help: ## Show the available commands
	$(info DeepSearchJobs commands)
	$(info )
	$(info   make install      Install Python and Node.js dependencies)
	$(info   make playwright   Install Playwright browsers)
	$(info   make dev          Run the complete development setup)
	$(info   make dev-vllm     Run development with the local vLLM server)
	$(info   make dev-infra    Start development infrastructure only)
	$(info   make dev-down     Stop development infrastructure)
	$(info   make dev-logs     Follow development container logs)
	$(info   make prod         Run the complete production setup)
	$(info   make prod-vllm    Run production with the local vLLM server)
	$(info   make prod-up      Start production containers only)
	$(info   make prod-down    Stop production containers)
	$(info   make prod-logs    Follow production container logs)
	$(info   make vllm-up      Start the optional development vLLM server)
	$(info   make vllm-down    Stop the development vLLM server)
	$(info   make vllm-logs    Follow development vLLM logs)
	$(info   make vllm-prod-up Start the optional production vLLM server)
	$(info   make frontend     Start the frontend development server)
	$(info   make backend      Start the backend development server)
	$(info   make worker       Start a worker (WORKER_ID=analyser by default))
	$(info   make build        Build the frontend and backend)
	$(info   make lint         Lint the frontend)
	$(info   make typecheck    Type-check the Python code)
	$(info   make config       Validate both Compose files)
	$(info   make ps           Show development and production containers)
	@:

install: install-python install-node ## Install all project dependencies

install-python: ## Install Python dependencies with Poetry
	poetry config virtualenvs.in-project true
	poetry install --no-interaction --no-ansi

install-node: ## Install Node.js dependencies from lockfiles
	npm ci
	npm --prefix frontend ci
	npm --prefix backend ci

playwright: ## Install Playwright and its system dependencies
	poetry run playwright install
	poetry run playwright install-deps

dev: ## Run the repository's complete development launcher
	bash ./launch_dev_mode.sh

dev-vllm: ## Run the complete development launcher with local vLLM
	$(MAKE) dev COMPOSE_PROFILES=local-llm

dev-infra: ## Start development infrastructure in the background
	$(DEV_COMPOSE) up -d --build

dev-down: ## Stop development infrastructure
	$(DEV_COMPOSE) down

dev-logs: ## Follow development container logs
	$(DEV_COMPOSE) logs -f

prod: ## Run the repository's complete production launcher
	bash ./launch_prod_mode.sh

prod-vllm: ## Run the complete production launcher with local vLLM
	$(MAKE) prod COMPOSE_PROFILES=local-llm

prod-up: ## Start production containers in the background
	$(PROD_COMPOSE) up -d --build

prod-down: ## Stop production containers
	$(PROD_COMPOSE) down

prod-logs: ## Follow production container logs
	$(PROD_COMPOSE) logs -f

vllm-up: ## Start the optional development vLLM server
	$(DEV_COMPOSE) --profile local-llm up -d vllm

vllm-down: ## Stop the development vLLM server
	$(DEV_COMPOSE) --profile local-llm stop vllm

vllm-logs: ## Follow development vLLM logs
	$(DEV_COMPOSE) --profile local-llm logs -f vllm

vllm-prod-up: ## Start the optional production vLLM server
	$(PROD_COMPOSE) --profile local-llm up -d vllm

vllm-prod-down: ## Stop the production vLLM server
	$(PROD_COMPOSE) --profile local-llm stop vllm

vllm-prod-logs: ## Follow production vLLM logs
	$(PROD_COMPOSE) --profile local-llm logs -f vllm

frontend: ## Start the frontend development server
	npm --prefix frontend run dev

backend: ## Start the backend development server
	npm --prefix backend run dev

worker: NODE_ENV := development
worker: ## Start a Python worker; override with WORKER_ID=<id>
	poetry run python -m worker.main

build: ## Build the frontend and backend
	npm --prefix frontend run build
	npm --prefix backend run build

lint: ## Lint the frontend
	npm --prefix frontend run lint

typecheck: ## Type-check the Python packages
	poetry run mypy worker

config: ## Validate development and production Compose files
	$(DEV_COMPOSE) config --quiet
	$(PROD_COMPOSE) config --quiet

ps: ## Show development and production container status
	$(info Development containers:)
	@$(DEV_COMPOSE) ps
	$(info )
	$(info Production containers:)
	@$(PROD_COMPOSE) ps
