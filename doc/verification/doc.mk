# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

ifndef ocah_doc_verification_mk
ocah_doc_verification_mk := 1

OCAH_VERIFICATION_DIR ?= $(OCAH_DOC_DIR)/verification
OCAH_VERIFICATION_MODULES ?= $(OCAH_VERIFICATION_DIR)/modules
OCAH_VERIFICATION_BUILD ?= $(OCAH_VERIFICATION_DIR)/_build
OCAH_VERIFICATION_PLAYBOOK ?= $(OCAH_ROOT)/antora-verification-playbook.yml
# Web-only: the plans that the book links to are too large for one PDF.

# The pages include no register map, so staging does not regenerate any.
.PHONY: ocah-doc-verification-setup
ocah-doc-verification-setup:
	@python3 "$(OCAH_ROOT)/tools/doc/stage_verification_docs.py" --book-dir "$(OCAH_VERIFICATION_DIR)"

.PHONY: ocah-doc-verification-html
ocah-doc-verification-html: ocah-doc-verification-setup
	@command -v $(OCAH_ANTORA) >/dev/null 2>&1 || { echo "error: node/npx is required to build the Antora site."; echo "install Node.js, or run:"; echo "  ./scripts/docker-run.sh doc-html verification"; exit 1; }
	@echo "Building Design Verification Guide HTML documentation (Antora) with node $$(node --version 2>/dev/null)"
	@cd "$(OCAH_ROOT)" && $(OCAH_ANTORA) \
		$(if $(OCAH_DOC_SITE_URL),--url "$(OCAH_DOC_SITE_URL)") \
		$(OCAH_DOC_ANTORA_RELEASE_ARG) \
		--attribute basedir="$(OCAH_VERIFICATION_DIR)" "$(OCAH_VERIFICATION_PLAYBOOK)"
	@echo "Done: $(OCAH_VERIFICATION_BUILD)/html_antora/ocah-verification/latest/index.html"

.PHONY: ocah-doc-verification-serve
ocah-doc-verification-serve: ocah-doc-verification-html
	@echo "Serving Design Verification Guide at http://localhost:8000 (Ctrl+C to stop)"
	@cd "$(OCAH_VERIFICATION_BUILD)/html_antora" && python3 -m http.server 8000

.PHONY: ocah-doc-verification-clean
ocah-doc-verification-clean:
	@rm -rf "$(OCAH_VERIFICATION_MODULES)/ROOT/pages" "$(OCAH_VERIFICATION_MODULES)/ROOT/partials" \
		"$(OCAH_VERIFICATION_MODULES)/ROOT/assets" "$(OCAH_VERIFICATION_BUILD)"
	@echo "Cleaned Design Verification Guide documentation build artifacts."

OCAH_PHONY += \
  ocah-doc-verification-setup \
  ocah-doc-verification-html \
  ocah-doc-verification-serve \
  ocah-doc-verification-clean

endif
