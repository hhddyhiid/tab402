# Proof manifest — every claim in this repository, read back from chain 44005

Compiled 2026-12-05T14:32:19Z from chain 44005 (`eth_getLogs` + `eth_getTransactionReceipt` over `https://rpc-test.qday.info`) and the public Aevum explorer, at block **4,947,875**. Every hash below is a mined transaction; every status, gas figure and error name was read from the node, not copied from our own notes. Re-check it yourself with `python3 ops/verify_chain.py`.

If you read one thing, read this: **a refusal is a transaction that was mined and then reverted inside the contract**, and you can replay its calldata one block earlier to see the contract raise the error by name. That is how "the merchant said no" is told apart from "the contract said no".

## Addresses

| contract | address |
|---|---|
| `SpendTab` v3 (the live tab) | [`0x5fC5AD048bB091A8Ba25110791a78D5Fb30ce6Ff`](https://explorer-test.qday.info/address/0x5fC5AD048bB091A8Ba25110791a78D5Fb30ce6Ff) |
| `SpendTab` v2 (2 Dec, kept as history) | [`0x64b6549d64De6B51CC75948932135f9C4203E4AD`](https://explorer-test.qday.info/address/0x64b6549d64De6B51CC75948932135f9C4203E4AD) |
| `SpendTabFactory` | `0xf912a44d8A765C4136B0bE2547FA6fB1f345A3f3` |
| `PayeeRegistry` | `0xacB563f05BBC2caE4D237a9027eA75CEed96EF24` |
| merchant (publisher of the menu) | `0x9fc008E16F826Db6dA94671925C4412231277720` |
| facilitator (3%) | `0xdF84dAFd7a574472223Efd84C2D64B0c0be83e28` |

## One command re-checks all of it

```bash
python3 ops/verify_chain.py          # stdlib only: no web3, no key, no trust
python3 ops/verify_chain.py --tx 0x… # one hash, with its decoded revert
```

It prints block, status and gas for every transaction this repository cites, and for each refused one it replays the same calldata at the block before and decodes the custom error. Exit code 0 means every hash was found and every refusal replayed.

## Settled charges on the live tab — 15 of them, 3.002 tUSD8 gross, 0.0901 tUSD8 facilitator fee

| block | gross tUSD8 | fee tUSD8 | transaction | what it was |
|---:|---:|---:|---|---|
| 4,781,267 | 0.250 | 0.007500 | [`0x0d2114455550f10f…`](https://explorer-test.qday.info/tx/0x0d2114455550f10ff3a5c2130a351615a3f05f5ebfc007692f395b345d9db3ef) | session #1 buys /api/v1/market-signal at 0.25 |
| 4,781,269 | 0.200 | 0.006000 | [`0x989cdf521a7cce8d…`](https://explorer-test.qday.info/tx/0x989cdf521a7cce8d76db5a0d7d75ddb25d140fb3f3db706d6d769711efd3d7b2) | session #1 buys /api/v1/sentiment at 0.2 |
| 4,781,271 | 0.350 | 0.010500 | [`0x5839c5e30e95d626…`](https://explorer-test.qday.info/tx/0x5839c5e30e95d626acc6d1d345cb7fb94a110e3c121953297e021a65cbd5cbc4) | session #1 buys /api/v1/forecast at 0.35 |
| 4,781,273 | 0.200 | 0.006000 | [`0xd95596fe55e14ae7…`](https://explorer-test.qday.info/tx/0xd95596fe55e14ae7c43575dd20f05a53508ab47f369827199e3980446a350527) | session #2 buys /api/v1/sentiment at 0.2 |
| 4,781,275 | 0.001 | 0.000030 | [`0xf1f3dfb53c83e2dd…`](https://explorer-test.qday.info/tx/0xf1f3dfb53c83e2dda032bae5336a6c988c8f64242a5e5649ae776af315dad2eb) | session #1 buys /shop/quote at 0.001 |
| 4,781,721 | 0.200 | 0.006000 | [`0x7ef713b950bbf712…`](https://explorer-test.qday.info/tx/0x7ef713b950bbf712f9e06027dcbc7ef6217d3e5734aeb131966d8d08379da3e5) | session #8 buys /api/v1/sentiment at 0.2 |
| 4,781,723 | 0.250 | 0.007500 | [`0xa1e521d801aa25af…`](https://explorer-test.qday.info/tx/0xa1e521d801aa25af9c2b83eefe463da249d5da13d33a697d6cda047507301113) | session #9 buys /api/v1/market-signal at 0.25 |
| 4,781,922 | 0.250 | 0.007500 | [`0x8b6a5e8a28e95e96…`](https://explorer-test.qday.info/tx/0x8b6a5e8a28e95e968ef37817de0138f56bb15377ce7ae36165bceeef97403623) | session #3 buys /api/v1/market-signal at 0.25 |
| 4,781,932 | 0.250 | 0.007500 | [`0x892688af9a9430e8…`](https://explorer-test.qday.info/tx/0x892688af9a9430e85cd33e097e6bcc8ca13f991188e9cbddb6953ab6740ae4f4) | session #3 buys /api/v1/market-signal at 0.25 |
| 4,781,943 | 0.250 | 0.007500 | [`0x11e3c1ec4af54856…`](https://explorer-test.qday.info/tx/0x11e3c1ec4af54856757816276d7220de65de021aabfe820dab02a1a0e736b1d9) | session #3 buys /api/v1/market-signal at 0.25 |
| 4,782,145 | 0.001 | 0.000030 | [`0x20677928b322b120…`](https://explorer-test.qday.info/tx/0x20677928b322b1202cb6ff0b1c3eb89fa2c70e4f00136b2804949b1c72952702) | session #3 buys /shop/signal at 0.001 |
| 4,782,606 | 0.200 | 0.006000 | [`0x2bbf757b4731d382…`](https://explorer-test.qday.info/tx/0x2bbf757b4731d382614ba6ba1c641bffda425360dcdf918a5389ac44bc476676) | session #4 buys /api/v1/sentiment at 0.2 |
| 4,782,668 | 0.200 | 0.006000 | [`0x287eaf9c5799e278…`](https://explorer-test.qday.info/tx/0x287eaf9c5799e278db43ebc6eeea820d9e2f9cdcf94218bd9c34740cdf72ca44) | session #4 buys /api/v1/sentiment at 0.2 |
| 4,785,638 | 0.200 | 0.006000 | [`0x32efd0045246fb12…`](https://explorer-test.qday.info/tx/0x32efd0045246fb12be31f4332c64abc1b53f0c96ba7943cdccf2c3c02733749b) | session #3 buys /api/v1/sentiment at 0.2 |
| 4,785,707 | 0.200 | 0.006000 | [`0x88e71a9da7183656…`](https://explorer-test.qday.info/tx/0x88e71a9da7183656abfa35507946d7ba0b1266b4013226e86cc7e153be60e695) | session #3 buys /api/v1/sentiment at 0.2 |

Each of these emits `Charged` and `FeePaid`; the fee column is read from the `FeePaid` event of the same transaction, so merchant net + fee = gross holds per charge, not just in aggregate.

> **After this snapshot** the demo was recorded, which settled three more 0.001 tUSD8 charges on
> session #3 — blocks 4,950,182, 4,950,906 and 4,951,060 (`0xac3168…3202`, `0xcf1e63…8b71`,
> `0x04f9f6…00a2`). Each emits `Charged` with memo `0xcd56…8893`, the same bytes as
> `keccak256("/shop/quote")`; the take itself is `0x04f9f6…00a2`, and
> `python3 ops/verify_chain.py --tx 0x04f9f6… --memo 0xcd56… --text` prints it.
> `GET /api/export` on the live tab is the running total; the tables above stay the block-4,947,875
> snapshot they say they are.

## Refusals on the live tab — 9 mined `status 0` transactions, replayed to the error

| block | transaction | what was attempted | the contract raised |
|---:|---|---|---|
| 4,781,277 | [`0x2ce2655a725d1d3e…`](https://explorer-test.qday.info/tx/0x2ce2655a725d1d3e7d2f7e77bb4ee34c0b0143b8282e989cd708a275bd97e3c1) | session #1 tries /api/v1/market-signal at 0.3 | `PriceMismatch(0x9fc008e16f826db6da94671925c4412231277720, 0x0f86e177ae…, 300000, 250000)` |
| 4,781,279 | [`0x3c9f4930d7708ec4…`](https://explorer-test.qday.info/tx/0x3c9f4930d7708ec4034e7433db4167f4d926aca7fd59522caec8ea461e9e94ba) | session #1 tries /api/v1/not-on-the-menu at 0.1 | `ResourceNotPriced(0x9fc008e16f826db6da94671925c4412231277720, 0x3197a4d489…)` |
| 4,781,281 | [`0xaeb38ec704b18f70…`](https://explorer-test.qday.info/tx/0xaeb38ec704b18f70c318f621e2d121be8dedfada9a98212d2aac490720ab5191) | session #2 tries /api/v1/market-signal at 0.35 | `PriceMismatch(0x9fc008e16f826db6da94671925c4412231277720, 0x0f86e177ae…, 350000, 250000)` |
| 4,781,285 | [`0x07a6c9a0c8af9405…`](https://explorer-test.qday.info/tx/0x07a6c9a0c8af9405ca2bad2395bcc91f9bd552d254c9126a216baa60520b11f9) | session #2 tries /api/v1/sentiment at 0.2 | `PerChargeCapExceeded(2, 200000, 50000)` |
| 4,781,289 | [`0x864e79aab18cd911…`](https://explorer-test.qday.info/tx/0x864e79aab18cd911af7f0fd7d9dd7f495ff2c932b19f5c712ad45b0c8e8d1177) | session #2 tries /api/v1/sentiment at 0.2 (this one after the root was revoked — the 0.05 per-charge cap fires before the ancestor flag) | `PerChargeCapExceeded(2, 200000, 50000)` |
| 4,781,725 | [`0x10667ea8e53f57d7…`](https://explorer-test.qday.info/tx/0x10667ea8e53f57d7a2511068cc03173fb389504b08e37c4354b8d4e3605aef56) | the third buy under lead #7 exceeds the parent's window cap | `WindowCapExceeded(7, 200000, 500000)` |
| 4,781,727 | [`0xb90c52e2df961acc…`](https://explorer-test.qday.info/tx/0xb90c52e2df961acc9dc7886cf8e8cbd5effdb08a56e35def22ccd2b919740120) | an unregistered payee is refused | `PayeeNotRegistered(0x000000000000000000000000000000000000dead)` |
| 4,781,729 | [`0x689ee09dded2a184…`](https://explorer-test.qday.info/tx/0x689ee09dded2a184b7ae6819ffe4154e791832ce32d3b4f40b5c1e69613b8fcc) | a session id that was never issued is refused | `UnknownSession(65535)` |
| 4,785,209 | [`0xa36ce5be468268f5…`](https://explorer-test.qday.info/tx/0xa36ce5be468268f57af49aa9004b158f8c8549058559e62eadc221b32a9cd2d0) | a child of a revoked parent, with its whole budget intact, is refused on the parent | `SessionInactive(5)` |

## How these tables add up

15 settled charges and 9 refusals on the live tab, plus the sibling proof on the second tab (2 settlements and 1 refusal) and the transaction that opened the team lead. The two worker charges appear twice — once in the charge table and once in the tree table — because they are the same transactions; `ops/verify_chain.py` counts each hash once and prints the same breakdown.

## The sibling proof — two sub-sessions cannot jointly overdraw their parent

A second tab (`0x64b6…E4AD`) carries the pair proof. It is the **2 Dec v2 deployment** — different bytecode from the live v3 tab, kept on chain as history — whose ancestor logic is the mechanism v3 inherits. Parent #17 has a 0.5 lifetime budget; the two siblings together settle 0.45, and the next 0.1 is refused **at the parent**, although the asking sibling still has 0.3 of its own budget and a 0.5 per-charge cap. The same property on the **live v3 tab** is the tree proof further down (lead #7 and its two workers).

| block | transaction | step | status | decoded |
|---:|---|---|---:|---|
| 4,720,827 | [`0x930a5d8f4eb306fd…`](https://explorer-test.qday.info/tx/0x930a5d8f4eb306fdd817ea37d9c5170468bcdee4d9b54d15a4647ff5fb463cf8) | sibling A settles 0.25 | 1 | — |
| 4,720,830 | [`0x8a49a14abe509dac…`](https://explorer-test.qday.info/tx/0x8a49a14abe509dac097d331e0312f0fd09110727c128f02aef135880f84c8b18) | sibling B settles 0.2 | 1 | — |
| 4,720,934 | [`0xdcd55236ff15a43d…`](https://explorer-test.qday.info/tx/0xdcd55236ff15a43de6cb0ce022c834c1274ab0b86ae188394c1b85bed2fd5c1b) | sibling B asks 0.1 more — refused on the parent | 0 | `TotalCapExceeded(17, 100000, 500000)` |

## The tree proof on the live tab — a lead with two workers

| block | transaction | step | status | decoded |
|---:|---|---|---:|---|
| 4,781,712 | [`0xe6d01723a5944948…`](https://explorer-test.qday.info/tx/0xe6d01723a59449481e68bdb21df4c27831d4238e0a7852c403114376f1465fe6) | lead #7 opened with two workers | 1 | — |
| 4,781,721 | [`0x7ef713b950bbf712…`](https://explorer-test.qday.info/tx/0x7ef713b950bbf712f9e06027dcbc7ef6217d3e5734aeb131966d8d08379da3e5) | worker #8 buys 0.20 | 1 | — |
| 4,781,723 | [`0xa1e521d801aa25af…`](https://explorer-test.qday.info/tx/0xa1e521d801aa25af9c2b83eefe463da249d5da13d33a697d6cda047507301113) | worker #9 buys 0.25 | 1 | — |

## Check one thing by hand

Every snippet below needs only `curl` (and `cast`, if you want the pretty version).

```bash
# 1. the receipt: status, block, gas, and the logs it emitted
curl -s https://rpc-test.qday.info -H 'content-type: application/json' -H 'user-agent: Mozilla/5.0' \
  -d '{"jsonrpc":"2.0","id":1,"method":"eth_getTransactionReceipt","params":["0x864e79aab18cd911af7f0fd7d9dd7f495ff2c932b19f5c712ad45b0c8e8d1177"]}'

# 2. the same calldata one block earlier: the node returns the revert data, and its first four bytes
#    are the selector of SpendTab's own error (0xe738cbc1 = PerChargeCapExceeded(uint16,uint256,uint256))
#    — take "from", "to" and "data" from eth_getTransactionByHash and call eth_call at blockNumber-1

# 3. the contract's own preflight, with no signature and no state change
cast call 0x5fC5AD048bB091A8Ba25110791a78D5Fb30ce6Ff "previewCharge(uint16,address,uint128)(uint8,uint16,uint256,uint256,uint256)" 19 0x9fc008E16F826Db6dA94671925C4412231277720 100000 --rpc-url https://rpc-test.qday.info
cast call 0x5fC5AD048bB091A8Ba25110791a78D5Fb30ce6Ff "priceOf(address,bytes32)((uint128,bool,uint64))" 0x9fc008E16F826Db6dA94671925C4412231277720 $(cast keccak "/api/v1/market-signal") --rpc-url https://rpc-test.qday.info
```

## What this manifest does not prove

- Everything is a **testnet**. No real money moves; the tab is funded by its operator with faucet tUSD8.
- The contract verifies *who* was paid, *how much* and *for which resource key*. It cannot see whether the merchant delivered good data — that is what the receipt plus the merchant's own logs are for.
- The payee registry on this deployment is the operator-curated `PayeeRegistry`, not a permissionless ERC-8004 registry. `ERC8004IdentityAdapter` ships and is tested, but the live tab points at the curated one.

