# Fathom developer commands (CLAUDE.md, "How to run").
# Node and uv are pinned versions installed from official release archives into ~/.local
# (docs/decisions/0003, 0007). Override the paths if yours differ.
NODE24_BIN ?= $(HOME)/.local/node/v24.21.0/bin
UV_BIN ?= $(HOME)/.local/uv/0.12.23
UV := $(UV_BIN)/uv
NPM := cd web && PATH="$(NODE24_BIN):$$PATH" npm

.PHONY: up down ps logs migrate test test-web lint gate nightly nightly-plist nightly-install \
	first-paper-order paper-order-status

# Start Postgres, Redis, the API and the web app; return once all four are healthy.
# BUILDX_NO_DEFAULT_ATTESTATIONS=1: the default build-provenance attestation records the build
# time, so every build got a new image ID and Compose recreated api and web even when nothing
# had changed. Without it, an unchanged build keeps its ID and the containers keep running.
up:
	BUILDX_NO_DEFAULT_ATTESTATIONS=1 docker compose up -d --build --wait

# Stop and remove the containers. Never -v: deleting volumes deletes data (ask first).
down:
	docker compose down

ps:
	docker compose ps

logs:
	docker compose logs --tail=200

# Bring one database's tables up to the newest migration. Database and mode must be named, and the
# real database twice. rehearse runs everything and undoes it.
#   make migrate DB=fathom_test MODE=apply
#   make migrate DB=fathom CONFIRM=fathom MODE=rehearse
#   make migrate DB=fathom CONFIRM=fathom MODE=apply        (back up first)
migrate:
ifeq ($(and $(DB),$(filter rehearse apply,$(MODE))),)
	$(error usage: make migrate DB=<database> MODE=rehearse|apply [CONFIRM=fathom])
endif
	$(UV) run alembic -x database=$(DB) -x mode=$(MODE) $(if $(CONFIRM),-x confirm=$(CONFIRM)) upgrade head

test:
	$(UV) run pytest

test-web:
	$(NPM) run test

lint:
	$(UV) run ruff check
	$(UV) run ruff format --check
	$(NPM) run lint
	$(NPM) run typecheck

# FATHOM_GATE=1 turns on the check in tests/gates/conftest.py that fails the run if any
# gate test was deselected or skipped, or none ran.
gate:
	@test -n "$(PHASE)" || { echo "usage: make gate PHASE=<n>"; exit 2; }
	FATHOM_GATE=1 $(UV) run pytest tests/gates/test_phase$(PHASE)_gate.py -m gate -v -rA

# The nightly price job: new prices up to the last completed session, then splits and dividends.
# Downloads from Yahoo (free). Safe to run by hand, any number of times. Needs `make up`.
nightly:
	@date
	$(UV) run --frozen python -m data_pipeline.cli nightly

# Send one order to Alpaca's paper account and see how Alpaca answers. Only a person runs this. It
# asks for "yes" first. What it does is written in the script.
first-paper-order:
	@$(UV) run --frozen python scripts/first_paper_order.py

# Ask Alpaca how one paper order stands now, and store it if it changed. Only reads at Alpaca.
#   make paper-order-status ORDER=fathom-...
paper-order-status:
	@test -n "$(ORDER)" || { echo "usage: make paper-order-status ORDER=<our order number>"; exit 2; }
	@$(UV) run --frozen python scripts/paper_order_status.py "$(ORDER)"

NIGHTLY_LABEL := com.fathom.nightly-prices
NIGHTLY_AGENT := $(HOME)/Library/LaunchAgents/$(NIGHTLY_LABEL).plist
NIGHTLY_PLIST := sed -e 's|@REPO@|$(CURDIR)|g' -e 's|@HOME@|$(HOME)|g' ops/launchd/$(NIGHTLY_LABEL).plist

# Print the launchd job with this checkout's paths filled in. Changes nothing.
nightly-plist:
	@$(NIGHTLY_PLIST)

# Schedule it on this Mac: Monday to Friday at 23:30, and the morning after at 07:30, Tuesday to
# Saturday, for prices Yahoo corrected overnight. Both are the Mac's clock, meant to be New York
# time. Only a person runs this, or says so, from the main checkout: the job runs whatever code is
# checked out here at those times.
# Already scheduled? The last line then fails. Stop the old one first, when it isn't running:
# launchctl bootout gui/<your user id>/com.fathom.nightly-prices
nightly-install:
	@test -d .git || { echo "This is a worktree. Install from the main checkout."; exit 2; }
	$(NIGHTLY_PLIST) | plutil -lint -
	mkdir -p "$(HOME)/Library/Logs/fathom" "$(HOME)/Library/LaunchAgents"
	$(NIGHTLY_PLIST) > "$(NIGHTLY_AGENT)"
	launchctl bootstrap gui/$$(id -u) "$(NIGHTLY_AGENT)"
