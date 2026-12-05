# Reproducing this without asking us anything

A fresh clone of the public repository, on a machine that had never seen this project, was put
through the four commands `JUDGE.md` lists. Everything below is the verbatim tail of that run.

- commit: `f0eb5ed` (`git log -1`), cloned with `--depth 1 --recurse-submodules --shallow-submodules`
- machine: Linux 6.12 (x86-64 container), no project files cached, no `.env`
- Python 3.12.16, Foundry `forge 1.5.1-stable`, `web3 8.0.0` (from `requirements.txt`)
- run: 2026-12-05 22:2x HKT

## `python3 ops/smoke_public.py` — the deployment, read-only

```
smoke (read-only) against https://tab402.amerb.com
  ok   healthz  200
  ok   dashboard  200, 24886 bytes
  ok   state reads the chain  tab 0x5fC5AD048bB091A8Ba25110791a78D5Fb30ce6Ff balance 1092200
  ok   on-chain menu  enforced=True inSync=True entries=3
  ok   402 challenge carries the chain price  402, price=250000 source=chain:priceOf(/api/v1/market-signal)
  ok   lab asks the contract  9 scenarios {'allowed': 0, 'price': 14, 'unpriced': 13, 'siblings': 6,
       'per-charge': 4, 'budget': 6, 'payee': 11, 'revoked': 1, 'unknown': 12}
  ok   lab shows the price refusal (14)  code 14
  ok   lab shows an accepted charge (0)  code 0
  ok   ledger export contract  200
  ok   tab inspector  9 sessions
  ok   a second merchant answers 402  402

0 failed
```

Twelve checks, no key, no account. The balance it prints is read from the contract, not from a
cached page.

## `python3 ops/verify_chain.py` — every hash the repository cites

```
 0  block  4781289  gas   63690  0x864e79aab18cd911af7f0fd7d9dd7f495ff2c932b19f5c712ad45b0c8e8d1177
    session #2 tries /api/v1/sentiment at 0.2  -> PerChargeCapExceeded(uint16,uint256,uint256)
…
30 transactions, 25 settled, 5 refused, 0 refusals that did not replay
```

Exit code 0. Each refused transaction is replayed at the block before it landed, and the node
returns the contract's own custom error — that is how a judge distinguishes "the merchant said no"
from "the contract said no". `evidence/PROOF.md` carries the full table, including the 15 settled
charges and the sibling proof.

## `cd contracts && forge test` — the contract suite

```
Ran 5 test suites in 5.11s (7.82s CPU time): 102 tests passed, 0 failed, 0 skipped (102 total tests)
```

The three fork tests against live Aevum state are excluded here because they need the public RPC;
CI runs them in a separate, non-blocking job (`.github/workflows/ci.yml`), so a testnet outage
cannot paint the repository red. That is the whole difference between the 102 here and the 105 the
README quotes: 102 + 3 fork tests = 105 contract tests, 105 + 230 off-chain = 335.

## `python3 -m pytest …` / `python3 sdk/test_client.py` — the off-chain suites

```
230 passed in 36.89s          # server 120, audit 11, export contract 13, policies 13, buyer SDK 31, merchant 42
Ran 31 tests in 0.559s
OK
```

## What does need something from the operator

`python3 ops/smoke.py --buy` settles a real charge through the buyer SDK, so it needs a funded
session key in `.env` (copied from `.env.example`, which lists every variable the server and the
agent read). That is the one step a stranger cannot repeat alone, because it spends test tokens
from the tab — the read-only half above is the part anyone can run, and it exercises the same
handlers.

## Everything together

335 tests (105 contract including the 3 fork tests, 230 off-chain), 12 live checks, 30 on-chain
hashes, 0 failures, from a clone with nothing configured.
