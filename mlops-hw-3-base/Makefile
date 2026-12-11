.DEFAULT_GOAL := up
CONFIG ?= baseline
CONCURRENCY ?= 4
export CONFIG
DC = docker compose
RUN = $(DC) exec -T app python
.PHONY: up health seed test eval load down clean mock chat
.env:
	python3 -c "import secrets,os; os.umask(0o077); print(''.join(k+'='+secrets.token_hex(24)+chr(10) for k in 'DB_PASS INTERNAL ALICE ANTON OLGA BORIS'.split()),file=open('.env','x'))"
up: .env
	$(DC) up -d --build --wait
health:
	$(RUN) health.py
seed:
	$(RUN) core.py
test:
	python3 tools/validate_data.py
	python3 tests.py
eval: test
	$(DC) exec -T -e CONFIG=$(CONFIG) app python bench.py eval
load:
	$(DC) exec -T -e CONFIG=$(CONFIG) app python bench.py load $(CONCURRENCY)
mock: test
	python3 bench.py dev --mock
	python3 bench.py eval --mock
	python3 bench.py faults --mock
chat:
	$(DC) exec -T -e USER_ID=$(or $(USER_ID),alice) -e SESSION=$(or $(SESSION),s1) -e KEY=$(or $(KEY),$(shell python3 -c 'import uuid; print(uuid.uuid4().hex)')) app python client.py $(ARGS)
down:
	$(DC) down
clean:
	$(DC) down -v
