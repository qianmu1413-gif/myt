SHELL := /bin/bash

COMPOSE ?= docker compose

.PHONY: up down restart logs ps test-backend test-frontend build-frontend validate-register-slots supervise check

up:
	$(MAKE) build-frontend
	$(COMPOSE) up -d --build

down:
	$(COMPOSE) down

restart: down up

logs:
	$(COMPOSE) logs -f

ps:
	$(COMPOSE) ps

test-backend:
	python3 -m unittest discover -s backend/tests -p 'test_*.py'

test-frontend:
	cd mytxt-ui && $(NPM) run lint

build-frontend:
	cd mytxt-ui && $(NPM) run build

validate-register-slots:
	python3 tools/validate_register_slots.py

supervise:
	python3 feature_supervisor.py

check:
	$(MAKE) test-backend
	python3 -m compileall backend/app *.py
	$(MAKE) validate-register-slots
	$(MAKE) test-frontend
	$(MAKE) build-frontend
NPM ?= env PATH=/usr/local/bin:$$PATH npm
