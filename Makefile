# Tab402 - build, test, demo
PATH := $(HOME)/.foundry/bin:/workspace/bin:$(PATH)
export PATH

.PHONY: build test test-fork test-all test-py demo testnet serve clean

build:
	cd contracts && forge build

test:
	cd contracts && forge test --no-match-path 'test/fork/*'

test-fork:
	cd contracts && forge test --match-path 'test/fork/*'

## every suite: contracts (unit + fork) and the two off-chain suites
test-all: test test-fork test-py

## merchant server + SDK tests: no chain, no network beyond localhost (219 tests)
test-py:
	python3 tests/test_server.py
	python3 tests/test_audit.py
	python3 tests/test_export_contract.py
	python3 tests/test_policies.py
	python3 sdk/test_client.py
	python3 sdk/test_merchant.py

## Full end-to-end run on a local fork of Aevum (no faucet needed)
demo:
	python3 ops/demo.py

## Deploy to Aevum testnet (once) and run the flow with real tUSD8
testnet:
	python3 ops/testnet_run.py

## Merchant API + dashboard on http://127.0.0.1:8402 using .env.testnet
serve:
	env $$(grep -v '^#' .env.testnet | xargs) python3 server/app.py

clean:
	cd contracts && forge clean
	rm -rf evidence/demo-run.json evidence/testnet-run.json
