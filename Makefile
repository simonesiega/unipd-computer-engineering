.DEFAULT_GOAL := help

DOCKER := docker compose run --rm --no-deps texlive
BUILD := $(DOCKER) python3 latex/tools/build.py
PYTHON ?= python3

.PHONY: help course build rebuild changed check docs all clean

help:
	@echo "Daily repository commands:"
	@echo "  make build COURSE=1/analisi-matematica-1 (incremental)"
	@echo "  make rebuild COURSE=1/analisi-matematica-1 (from scratch)"
	@echo "  make changed (staged, unstaged, and untracked inputs)"
	@echo "  make all"
	@echo "  make check"
	@echo "  make docs (requires .github/requirements-docs.txt)"
	@echo "  make clean"
	@echo "  make course YEAR=1 COURSE='Corso di Esempio' SHORT='Esempio' \\"
	@echo "  PROFESSOR='Name' SEMESTER=1 \\"
	@echo "  AUTHOR='Ada Lovelace' DATE=2026-09-28 LANGUAGE=italian"

course:
	@test -n "$(YEAR)" || (echo "YEAR is required" >&2; exit 2)
	@test -n "$(COURSE)" || (echo "COURSE is required" >&2; exit 2)
	@test -n "$(SHORT)" || (echo "SHORT is required" >&2; exit 2)
	@test -n "$(PROFESSOR)" || (echo "PROFESSOR is required" >&2; exit 2)
	@test -n "$(SEMESTER)" || (echo "SEMESTER is required" >&2; exit 2)
	@test -n "$(AUTHOR)" || (echo "AUTHOR is required" >&2; exit 2)
	@test -n "$(DATE)" || (echo "DATE is required" >&2; exit 2)
	@test -n "$(LANGUAGE)" || (echo "LANGUAGE is required" >&2; exit 2)
	$(DOCKER) python3 latex/tools/create_course.py \
		--year "$(YEAR)" \
		--course "$(COURSE)" \
		--short-course "$(SHORT)" \
		--professor "$(PROFESSOR)" \
		$(if $(strip $(COURSE_CODE)),--course-code "$(COURSE_CODE)" )$(if $(strip $(CHANNEL)),--channel "$(CHANNEL)" )--semester "$(SEMESTER)" \
		--author "$(AUTHOR)" \
		--date "$(DATE)" \
		--language "$(LANGUAGE)"

build rebuild:
	@test -n "$(COURSE)" || (echo "COURSE is required, for example COURSE=1/analisi-matematica-1" >&2; exit 2)
	$(BUILD) $(if $(filter rebuild,$@),--rebuild )"$(COURSE)"

changed:
	mkdir -p .build
	git diff --no-renames --name-only -z --diff-filter=ACMRDT HEAD -- > .build/local-changes.nul
	git ls-files --others --exclude-standard -z >> .build/local-changes.nul
	$(BUILD) --changed-file-list .build/local-changes.nul --keep-going

check:
	pre-commit run --all-files --show-diff-on-failure

docs:
	$(PYTHON) latex/tools/build_docs.py

all:
	$(BUILD) --all --keep-going

clean:
	$(DOCKER) python3 -c "import shutil; shutil.rmtree('.build', ignore_errors=True)"
