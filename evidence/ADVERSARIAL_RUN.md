# Tab402 - adversarial run on QDay Aevum testnet (chain 44005)

The polite refusals in the main run never reach the chain: the agent checks first and does not
sign. This run is the other half - a rogue key signs charges that break its mandate and the
merchant relays them into `SpendTab.charge`, so **every refusal below is a mined transaction
with status 0 and a named contract error**, not a server-side check the judge has to trust.

- explorer: https://explorer-test.qday.info
- tab: [`0x64b6549d64De6B51CC75948932135f9C4203E4AD`](https://explorer-test.qday.info/address/0x64b6549d64De6B51CC75948932135f9C4203E4AD) (the same deployment as the main run)
- owner: `0xA903d243889f868D39b8C57dE309355F95ee9F11`
- agent A (root session 6): `0x32926aBB5bbbbFeCFEdb2b49f7D9AC302378849D`
- agent B (child session 7, delegated by A): `0xE2C04086a2688bae81f9f528CD273632362130e9`
- merchant / relayer: `0x9fc008E16F826Db6dA94671925C4412231277720`
- deposit: 0.3 tUSD8

## Steps

| step | result |
|---|---|
| owner tUSD8 | 0.3 available for the adversarial run |
| register a second legitimate payee in the registry | 0xb8033d417ca749e9ebc44e4e45de755a0955f6ff5a915ed5778db2e76c92af90 (gas 50194) |
| approve tUSD8 to the tab | 0xc63b217a654b1213f59315294d6737405f9ee38162ca2687beefda671bd2fe33 (gas 55580) |
| deposit tUSD8 into the tab | 0x6ebccb6528e25c215540a05cefbbf954bd0d281ed4bd559861b73baacccdb85b (gas 54333) |
| open a root session WITH a payee allowlist | 0x1cbd31782cefdac35434b48efc963c68d929733ab6fc4ea5702fb53beb7adcff (gas 219120) |
| agent A delegates a narrower session to agent B | 0xb5c8cfb10aca104fb940d71823b42525eee206a6d2b7d95cd8ff13bd8cad8e6b (gas 229071) |
| charge: agent B pays 0.10 | 0xa0858bdfa2d71548eb810fc52ecbf9c63ccf630d58b32b3a67876256566a3ee8 (gas 277441) |
| the child charge debited the parent too | root window 0.1/0.4, child 0.1/0.2 |
| rogue attempt: agent B signs 0.25 against a 0.10 per-charge cap | status 0, PerChargeCapExceeded(7, 250000, 100000) — tx 0x02aec10b5e64a93733a34c5db4a33b2d221ebb9b32c11f8aa58a2c17693603c2 |
| rogue attempt: agent A signs a payment to a registered agent that is not on the allowlist | status 0, PayeeNotAllowed(6, 0x000000000000000000000000000000000000beef) — tx 0x78204b177b7b5a8565c81c8e8d47fe144381b56c92df5c4d9c779975c2b0d1cc |
| rogue attempt: agent A signs a payment to an address the payee registry does not know | status 0, PayeeNotRegistered(0x000000000000000000000000000000000000dead) — tx 0xab8c8d162022bfab5724196dffeb0cb46ed2b1504806baedfe3cc3fbafba63c2 |
| owner revokes the root session | 0xf9c473bc5e064fea045c7b60ebe12ad24db378ae0ace0b3049d61de63665048f (gas 30940) |
| rogue attempt: agent B keeps spending after the parent was revoked | status 0, SessionInactive(6) — tx 0x73d2300f8f4f12aaa35317a26fa7a5898360e870b48513068cdff5dc4eacc838 |
| status() names the ancestor that refused | live=False failing=6 reason=session revoked (inactive) |
| owner withdraws the unspent balance of this run | 0x0edaa6fe27140b82aae069180fdd0ae95058ac8045a5f0615c8389b493162714 (gas 70863) |

## Refusals proven on chain

| attempt | contract error | gas | transaction |
|---|---|---|---|
| agent B signs 0.25 against a 0.10 per-charge cap | `PerChargeCapExceeded(7, 250000, 100000)` | 59034 | [`0x02aec10b5e64a937…`](https://explorer-test.qday.info/tx/0x02aec10b5e64a93733a34c5db4a33b2d221ebb9b32c11f8aa58a2c17693603c2) |
| agent A signs a payment to a registered agent that is not on the allowlist | `PayeeNotAllowed(6, 0x000000000000000000000000000000000000beef)` | 56612 | [`0x78204b177b7b5a85…`](https://explorer-test.qday.info/tx/0x78204b177b7b5a8565c81c8e8d47fe144381b56c92df5c4d9c779975c2b0d1cc) |
| agent A signs a payment to an address the payee registry does not know | `PayeeNotRegistered(0x000000000000000000000000000000000000dead)` | 49636 | [`0xab8c8d162022bfab…`](https://explorer-test.qday.info/tx/0xab8c8d162022bfab5724196dffeb0cb46ed2b1504806baedfe3cc3fbafba63c2) |
| agent B keeps spending after the parent was revoked | `SessionInactive(6)` | 68257 | [`0x73d2300f8f4f12aa…`](https://explorer-test.qday.info/tx/0x73d2300f8f4f12aaa35317a26fa7a5898360e870b48513068cdff5dc4eacc838) |

## All transactions

- register a second legitimate payee in the registry: [`0xb8033d417ca749e9ebc44e4e45de755a0955f6ff5a915ed5778db2e76c92af90`](https://explorer-test.qday.info/tx/0xb8033d417ca749e9ebc44e4e45de755a0955f6ff5a915ed5778db2e76c92af90) (status 1, gas 50194)
- approve tUSD8 to the tab: [`0xc63b217a654b1213f59315294d6737405f9ee38162ca2687beefda671bd2fe33`](https://explorer-test.qday.info/tx/0xc63b217a654b1213f59315294d6737405f9ee38162ca2687beefda671bd2fe33) (status 1, gas 55580)
- deposit tUSD8 into the tab: [`0x6ebccb6528e25c215540a05cefbbf954bd0d281ed4bd559861b73baacccdb85b`](https://explorer-test.qday.info/tx/0x6ebccb6528e25c215540a05cefbbf954bd0d281ed4bd559861b73baacccdb85b) (status 1, gas 54333)
- open a root session WITH a payee allowlist: [`0x1cbd31782cefdac35434b48efc963c68d929733ab6fc4ea5702fb53beb7adcff`](https://explorer-test.qday.info/tx/0x1cbd31782cefdac35434b48efc963c68d929733ab6fc4ea5702fb53beb7adcff) (status 1, gas 219120)
- agent A delegates a narrower session to agent B: [`0xb5c8cfb10aca104fb940d71823b42525eee206a6d2b7d95cd8ff13bd8cad8e6b`](https://explorer-test.qday.info/tx/0xb5c8cfb10aca104fb940d71823b42525eee206a6d2b7d95cd8ff13bd8cad8e6b) (status 1, gas 229071)
- charge: agent B pays 0.10 through the child session: [`0xa0858bdfa2d71548eb810fc52ecbf9c63ccf630d58b32b3a67876256566a3ee8`](https://explorer-test.qday.info/tx/0xa0858bdfa2d71548eb810fc52ecbf9c63ccf630d58b32b3a67876256566a3ee8) (status 1, gas 277441)
- owner revokes the root session: [`0xf9c473bc5e064fea045c7b60ebe12ad24db378ae0ace0b3049d61de63665048f`](https://explorer-test.qday.info/tx/0xf9c473bc5e064fea045c7b60ebe12ad24db378ae0ace0b3049d61de63665048f) (status 1, gas 30940)
- owner withdraws the unspent balance of this run: [`0x0edaa6fe27140b82aae069180fdd0ae95058ac8045a5f0615c8389b493162714`](https://explorer-test.qday.info/tx/0x0edaa6fe27140b82aae069180fdd0ae95058ac8045a5f0615c8389b493162714) (status 1, gas 70863)
