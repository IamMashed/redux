# Local development on macOS (Apple Silicon). `make help` lists the targets.
PG_BIN  ?= /Applications/Postgres.app/Contents/Versions/14/bin
PG_PORT ?= 5433
PG_DATA := .dev/pgdata
PSQL    := $(PG_BIN)/psql -h 127.0.0.1 -p $(PG_PORT)
PY      := $(CURDIR)/.venv/bin
NODE    := fnm exec --using=16
SDK_CXX := -isystem $(shell xcrun --show-sdk-path)/usr/include/c++/v1

.PHONY: help setup backend frontend env db-start db-stop db-create db-reset api worker web mail build test lint psql

help:
	@echo "make setup      install everything and create the database (first time)"
	@echo "make api        Flask on http://127.0.0.1:5000  (admin / admin)"
	@echo "make web        Vue dev server with hot reload on http://127.0.0.1:8080/vue/"
	@echo "make worker     RQ worker, needed for mass CMA"
	@echo "make mail       debug mail server on port 1025 that prints messages"
	@echo "make build      compile the Vue app into appflask, served by 'make api'"
	@echo "make test       frontend unit tests"
	@echo "make lint       flake8 on appflask"
	@echo "make db-start | db-stop | db-reset | psql"

setup: backend frontend env db-create build

# SDK_CXX works around Command Line Tools installs whose C++ headers are incomplete.
backend:
	[ -d .venv ] || uv venv --python 3.9 .venv
	CFLAGS="$(SDK_CXX)" CPPFLAGS="-I/opt/homebrew/include" LDFLAGS="-L/opt/homebrew/lib" \
	uv pip install --python .venv/bin/python \
		--build-constraints appflask/build-constraints-macos.txt -r appflask/requirements-macos.txt

frontend:
	cd vueapp && CXXFLAGS="$(SDK_CXX)" CYPRESS_INSTALL_BINARY=0 \
		npm_config_python=$(PY)/python $(NODE) npm ci --no-audit --no-fund

env:
	[ -f appflask/.env ] || cp appflask/env.macos.example appflask/.env

$(PG_DATA):
	mkdir -p .dev
	$(PG_BIN)/initdb -D $(PG_DATA) -U postgres --auth=trust --encoding=UTF8 >/dev/null

db-start: $(PG_DATA)
	@$(PG_BIN)/pg_ctl -D $(PG_DATA) status >/dev/null || \
	 $(PG_BIN)/pg_ctl -D $(PG_DATA) -o "-p $(PG_PORT) -c listen_addresses=127.0.0.1" -l .dev/postgres.log -w start

db-stop:
	$(PG_BIN)/pg_ctl -D $(PG_DATA) stop

db-create: db-start
	@$(PSQL) -U postgres -tAc "select 1 from pg_roles where rolname='globalcma'" | grep -q 1 || \
	 $(PSQL) -U postgres -c "create role globalcma login superuser password 'globalcma'"
	@$(PSQL) -U postgres -tAc "select 1 from pg_database where datname='globalcma'" | grep -q 1 || \
	 ( $(PSQL) -U postgres -c "create database globalcma owner globalcma" && cd appflask && $(PY)/python -W ignore dev_db.py )

# Deletes the local development database and fills a new one.
db-reset: db-start
	$(PSQL) -U postgres -c "drop database if exists globalcma with (force)"
	$(MAKE) db-create

psql: db-start
	$(PSQL) -U globalcma globalcma

api: db-start
	cd appflask && FLASK_APP=app FLASK_ENV=development $(PY)/flask run --host 127.0.0.1 --port 5000

# OBJC_DISABLE_INITIALIZE_FORK_SAFETY: rq forks per job, which macOS otherwise aborts.
worker: db-start
	cd appflask && OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES $(PY)/rq worker globalcma-tasks

web:
	cd vueapp && $(NODE) npm run serve -- --host 127.0.0.1 --port 8080

mail:
	$(PY)/python -W ignore -m smtpd -n -c DebuggingServer 127.0.0.1:1025

build:
	cd vueapp && $(NODE) npm run build

test:
	cd vueapp && $(NODE) npm run test:unit

lint:
	cd appflask && $(PY)/flake8 .
