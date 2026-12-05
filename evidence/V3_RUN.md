# Tab402 v3 — the on-chain menu, proved on chain 44005

Generated 2026-12-03T15:31:04Z by `ops/deploy_v3.py`. Every hash below is a mined QDay Aevum
transaction; every figure is read back from chain 44005.

| item | address |
|---|---|
| `SpendTabFactory` | `0xf912a44d8A765C4136B0bE2547FA6fB1f345A3f3` |
| `SpendTab` (v3) | `0x5fC5AD048bB091A8Ba25110791a78D5Fb30ce6Ff` |
| `PayeeRegistry` | `0xacB563f05BBC2caE4D237a9027eA75CEed96EF24` |
| merchant (publisher of the menu) | `0x9fc008E16F826Db6dA94671925C4412231277720` |
| facilitator (3%) | `0xdF84dAFd7a574472223Efd84C2D64B0c0be83e28` |
| agent A (the proof pair: root session #1, then the live #3) | `0x32926aBB5bbbbFeCFEdb2b49f7D9AC302378849D` |
| agent B (child session #2, then the live #4) | `0xE2C04086a2688bae81f9f528CD273632362130e9` |

## The menu, as the contract holds it

| resource | price (tUSD8) | active | set at |
|---|---:|---|---|
| `/api/v1/market-signal` | 0.25 | True | 1796311804 |
| `/api/v1/sentiment` | 0.2 | True | 1796311807 |
| `/api/v1/forecast` | 0.35 | True | 1796311809 |
| `/shop/quote` | 0.001 | True | 1796311811 |
| `/shop/signal` | 0.001 | True | 1796311813 |

Enforcement on the tab: **True**. A charge settles only when its `memo`
is one of these keys and its amount equals that price.

## Quotes (free `eth_call`, nothing signed)

| asked | code | published |
|---|---:|---:|
| market-signal at its published price | 0 | 0.25 |
| market-signal at published + 0.000001 | 14 | 0.25 |
| an unlisted resource at 0.100000 | 13 | – |

## Settled purchases

| session | resource | gross | tx |
|---|---|---:|---|
| #1 | `/api/v1/market-signal` | 0.25 | [0x0d21144555…](https://explorer-test.qday.info/tx/0x0d2114455550f10ff3a5c2130a351615a3f05f5ebfc007692f395b345d9db3ef) |
| #1 | `/api/v1/sentiment` | 0.2 | [0x989cdf521a…](https://explorer-test.qday.info/tx/0x989cdf521a7cce8d76db5a0d7d75ddb25d140fb3f3db706d6d769711efd3d7b2) |
| #1 | `/api/v1/forecast` | 0.35 | [0x5839c5e30e…](https://explorer-test.qday.info/tx/0x5839c5e30e95d626acc6d1d345cb7fb94a110e3c121953297e021a65cbd5cbc4) |
| #2 | `/api/v1/sentiment` | 0.2 | [0xd95596fe55…](https://explorer-test.qday.info/tx/0xd95596fe55e14ae7c43575dd20f05a53508ab47f369827199e3980446a350527) |
| #1 | `/shop/quote` | 0.001 | [0xf1f3dfb53c…](https://explorer-test.qday.info/tx/0xf1f3dfb53c83e2dda032bae5336a6c988c8f64242a5e5649ae776af315dad2eb) |

Four settlements moved **1.001 tUSD8** gross — 0.97097 to the merchant and 0.03003 to the facilitator.

## Refusals, mined (status 0)

| what was attempted | contract says | tx |
|---|---|---|
| pay 0.30 for a resource published at 0.25 | status 0 | [0x2ce2655a72…](https://explorer-test.qday.info/tx/0x2ce2655a725d1d3e7d2f7e77bb4ee34c0b0143b8282e989cd708a275bd97e3c1) |
| pay for a resource with no menu entry | status 0 | [0x3c9f4930d7…](https://explorer-test.qday.info/tx/0x3c9f4930d7708ec4034e7433db4167f4d926aca7fd59522caec8ea461e9e94ba) |
| the sub-agent offers 0.35 for a 0.25 resource | status 0 | [0xaeb38ec704…](https://explorer-test.qday.info/tx/0xaeb38ec704b18f70c318f621e2d121be8dedfada9a98212d2aac490720ab5191) |
| the sub-agent pays 0.20 after its cap was cut to 0.05 | status 0 | [0x07a6c9a0c8…](https://explorer-test.qday.info/tx/0x07a6c9a0c8af9405ca2bad2395bcc91f9bd552d254c9126a216baa60520b11f9) |
| the sub-agent pays 0.20 with its per-charge cap cut to 0.05 minutes earlier (the root had just been revoked too; the cap is checked at the child first) | status 0, `PerChargeCapExceeded(2, 200000, 50000)` | [0x864e79aab1…](https://explorer-test.qday.info/tx/0x864e79aab18cd911af7f0fd7d9dd7f495ff2c932b19f5c712ad45b0c8e8d1177) |

The transaction calldata carries the signature, so the refusal is the contract's own
`PriceMismatch` / `ResourceNotPriced` / `PerChargeCapExceeded` / `SessionInactive`, not a
merchant telling you no. `GET /api/verify?tx=…` decodes any of them.

## Balances

| | before | after |
|---|---:|---:|
| tab | 2.5942 | 1.5932 |
| merchant | 0.08 | 1.05097 |
| fee collector | 0.2358 | 0.26583 |

## After the proof: the tree the 12–14 Dec judging window uses

| what | ids | transaction |
|---|---|---|
| judging root (agent A, 30 days) | session #3 | `0x583d176505a94eda8a6a654d53c378e5703e0a1d2bad9d0f92e4ff6318857504` |
| judging sub-session (agent B, 28 days) | session #4 | `0x970c87e1e1e972a073a5f2cf4df05e4ad06be4f2d5d7de2816c0d4509eec67f1` |
| a short-lived pair, revoked to show the cascade | #5 → #6 | `0x4558898b…`, `0x583e9243…`, `0xf0843801…` (revoke) |
| a team lead with two workers, for the tree proof | #7 → 8, 9 | `0xe6d01723…` opens it; two settlements `0x7ef713b9…` (0.20) and `0xa1e521d8…` (0.25) |
| the parent names itself when the third buy exceeds its **window** budget | status 0, `WindowCapExceeded(7, 200000, …)` | [0x10667ea8e5…](https://explorer-test.qday.info/tx/0x10667ea8e53f57d7a2511068cc03173fb389504b08e37c4354b8d4e3605aef56) |
| an unregistered payee is refused | — | `0xb90c52e2df961acc9dc7886cf8e8cbd5effdb08a56e35def22ccd2b919740120` (status 0) |
| a session id that was never issued | — | `0x689ee09dded2a184b7ae6819ffe4154e791832ce32d3b4f40b5c1e69613b8fcc` (status 0) |
| a sub-agent under the revoked parent, with its whole budget intact | session #6 | `0xa36ce5be468268f57af49aa9004b158f8c8549058559e62eadc221b32a9cd2d0` (status 0, `SessionInactive(5)`) |

Every one of these was produced by `ops/deploy_v3.py` (`--run-only` re-runs the proof against
`secrets/testnet-state.json`), and the page's lab re-asks the same questions on every load.
