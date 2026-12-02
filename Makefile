PYTHON ?= python3
.PHONY: verify-release
verify-release:
	$(PYTHON) verify_release.py $(ARGS)
