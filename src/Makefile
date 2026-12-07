.PHONY: build-RuztIQApiAuthorizerFunction build-FraudDetectionFunction

build-RuztIQApiAuthorizerFunction build-FraudDetectionFunction:
	mkdir -p "$(ARTIFACTS_DIR)/src"
	cp -R . "$(ARTIFACTS_DIR)/src/"
	rm -f "$(ARTIFACTS_DIR)/src/Makefile" "$(ARTIFACTS_DIR)/src/requirements.txt"
	find "$(ARTIFACTS_DIR)/src" -type d -name __pycache__ -prune -exec rm -rf {} +
	find "$(ARTIFACTS_DIR)/src" -type f -name '*.pyc' -exec rm -f {} +
	python3 -m pip install --no-compile -r requirements.txt -t "$(ARTIFACTS_DIR)"
