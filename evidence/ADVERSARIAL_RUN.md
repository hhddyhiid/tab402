# Tab402 - adversarial run on QDay Aevum testnet (chain 44005)

The polite refusals in the main run never reach the chain: the agent checks first and does not
sign. This run is the other half - a rogue key signs charges that break its mandate and the
merchant relays them into `SpendTab.charge`, so **every refusal below is a mined transaction
with status 0 and a named contract error**, not a server-side check the judge has to trust.

- explorer: https://explorer-test.qday.info
- tab: [`0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5`](https://explorer-test.qday.info/address/0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5) (the same deployment as the main run)
- owner: `0xA903d243889f868D39b8C57dE309355F95ee9F11`
- agent A (root session 3): `0x32926aBB5bbbbFeCFEdb2b49f7D9AC302378849D`
- agent B (child session 4, delegated by A): `0xE2C04086a2688bae81f9f528CD273632362130e9`
- merchant / relayer: `0x9fc008E16F826Db6dA94671925C4412231277720`
- deposit: 0.5 tUSD8

## Steps

| step | result |
|---|---|
| owner tUSD8 | 0.5 available for the adversarial run |
| approve tUSD8 to the tab | 0xa604eff29f4cc94de6a14fcd4b919fbacb429fa5a21bedbaa8b585d657723227 (gas 55580) |
| deposit tUSD8 into the tab | 0xbb8e9718aebaabcf1d481dd212215ab76da51f7fbdf1717136ab61e85f648b49 (gas 71256) |
| open a root session WITH a payee allowlist | 0xb8472571959f435fe7a6e34e1eeb2b447db3647acc7aab6cf38698e32c23e374 (gas 218983) |
| agent A delegates a narrower session to agent B | 0x295b4a0a8c95276c079ce5916394917a1278f791af0bacd3f8b258730dec5117 (gas 228934) |
| charge: agent B pays 0.10 | 0x2c26ccbcddcdce054b661f3cef6b24ede2c1d82e04b5ea26ab414d9340807b0e (gas 164268) |
| the child charge debited the parent too | root window 0.1/0.4, child 0.1/0.2 |
| rogue attempt: agent B signs 0.25 against a 0.10 per-charge cap | status 0, PerChargeCapExceeded(4, 250000, 100000) - tx 0xabd829c80f5ccebd3c692d30cf2c6d6293e003784e06b7b37936b7bdf163fea3 |
| rogue attempt: agent A signs a payment to an address that is not on the allowlist | status 0, PayeeNotAllowed(3, 0x000000000000000000000000000000000000dead) - tx 0x2b441d1266d42e77f5b7459068c4af30381b5be3b7c21c9b2f3c9fade3601552 |
| owner revokes the root session | 0x487843ba567562c83e55443522eea28ecbab45eb007bab11124fceaa6b5da353 (gas 30764) |
| rogue attempt: agent B keeps spending after the parent was revoked | status 0, SessionInactive(3) - tx 0x7543490972f98d80ba9311e458d64c244337546e21bc8a8ab88a76ee771d094d |
| status() names the ancestor that refused | live=False failing=3 reason=session revoked (inactive) |
| owner withdraws the unspent balance | 0x5b5b9173d640f054e9d0531cbb1b3b53ad9efc6d6cc34d46f199e12515b57648 (gas 65975) |

## Refusals proven on chain

| attempt | contract error | gas | transaction |
|---|---|---|---|
| agent B signs 0.25 against a 0.10 per-charge cap | `PerChargeCapExceeded(4, 250000, 100000)` | 51234 | [`0xabd829c80f5ccebd…`](https://explorer-test.qday.info/tx/0xabd829c80f5ccebd3c692d30cf2c6d6293e003784e06b7b37936b7bdf163fea3) |
| agent A signs a payment to an address that is not on the allowlist | `PayeeNotAllowed(3, 0x000000000000000000000000000000000000dead)` | 48815 | [`0x2b441d1266d42e77…`](https://explorer-test.qday.info/tx/0x2b441d1266d42e77f5b7459068c4af30381b5be3b7c21c9b2f3c9fade3601552) |
| agent B keeps spending after the parent was revoked | `SessionInactive(3)` | 60472 | [`0x7543490972f98d80…`](https://explorer-test.qday.info/tx/0x7543490972f98d80ba9311e458d64c244337546e21bc8a8ab88a76ee771d094d) |

## All transactions

- approve tUSD8 to the tab: [`0xa604eff29f4cc94de6a14fcd4b919fbacb429fa5a21bedbaa8b585d657723227`](https://explorer-test.qday.info/tx/0xa604eff29f4cc94de6a14fcd4b919fbacb429fa5a21bedbaa8b585d657723227) (status 1, gas 55580)
- deposit tUSD8 into the tab: [`0xbb8e9718aebaabcf1d481dd212215ab76da51f7fbdf1717136ab61e85f648b49`](https://explorer-test.qday.info/tx/0xbb8e9718aebaabcf1d481dd212215ab76da51f7fbdf1717136ab61e85f648b49) (status 1, gas 71256)
- open a root session WITH a payee allowlist: [`0xb8472571959f435fe7a6e34e1eeb2b447db3647acc7aab6cf38698e32c23e374`](https://explorer-test.qday.info/tx/0xb8472571959f435fe7a6e34e1eeb2b447db3647acc7aab6cf38698e32c23e374) (status 1, gas 218983)
- agent A delegates a narrower session to agent B: [`0x295b4a0a8c95276c079ce5916394917a1278f791af0bacd3f8b258730dec5117`](https://explorer-test.qday.info/tx/0x295b4a0a8c95276c079ce5916394917a1278f791af0bacd3f8b258730dec5117) (status 1, gas 228934)
- charge: agent B pays 0.10 through the child session: [`0x2c26ccbcddcdce054b661f3cef6b24ede2c1d82e04b5ea26ab414d9340807b0e`](https://explorer-test.qday.info/tx/0x2c26ccbcddcdce054b661f3cef6b24ede2c1d82e04b5ea26ab414d9340807b0e) (status 1, gas 164268)
- owner revokes the root session: [`0x487843ba567562c83e55443522eea28ecbab45eb007bab11124fceaa6b5da353`](https://explorer-test.qday.info/tx/0x487843ba567562c83e55443522eea28ecbab45eb007bab11124fceaa6b5da353) (status 1, gas 30764)
- owner withdraws the unspent balance: [`0x5b5b9173d640f054e9d0531cbb1b3b53ad9efc6d6cc34d46f199e12515b57648`](https://explorer-test.qday.info/tx/0x5b5b9173d640f054e9d0531cbb1b3b53ad9efc6d6cc34d46f199e12515b57648) (status 1, gas 65975)
