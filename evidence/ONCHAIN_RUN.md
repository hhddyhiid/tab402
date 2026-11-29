# Tab402 - live run on QDay Aevum testnet (chain 44005)

> **Read with the README.** This is the main happy-path run. Its root session was opened **without**
> a payee allowlist and every refusal in it was caught by the agent's local guard before signing.
> `evidence/ADVERSARIAL_RUN.md` is the companion run that fixes both points: an allowlisted root and
> three refusals made by the contract itself. `ops/testnet_run.py` now opens the root with the
> merchant on the allowlist, so a fresh run differs from this recording in that one field.

- explorer: https://explorer-test.qday.info
- tab: [`0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5`](https://explorer-test.qday.info/address/0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5)
- factory: `0x5dD71BbaFeB36CF99D221303D8509C75735081aC`
- tUSD8: `0x456569838f1d43009A91ebA4263147Afd7233483`
- owner: `0xA903d243889f868D39b8C57dE309355F95ee9F11`  agent A: `0x32926aBB5bbbbFeCFEdb2b49f7D9AC302378849D` (session 1)  agent B: `0xE2C04086a2688bae81f9f528CD273632362130e9` (session 2, delegated)
- merchant: `0x9fc008E16F826Db6dA94671925C4412231277720`
- deposit: 1.75 tUSD8; tab balance at the end: 0 tUSD8
- token balance at the end: merchant 3.75 tUSD8, owner 0.5 tUSD8

## Agent purchases

| agent | resource | result | amount | tx / reason |
|---|---|---|---|---|
| A | `/api/v1/market-signal` | settled | 0.25 | [0xa44c630f9c0657e6…](https://explorer-test.qday.info/tx/0xa44c630f9c0657e664e6754a65955ae673ee1dcd7550cb87793dfb9986402518) |
| A | `/api/v1/sentiment` | settled | 0.2 | [0x40026165fb423bbd…](https://explorer-test.qday.info/tx/0x40026165fb423bbd8e79de06450d5a469f79d102d69074b54eac5d24e2564662) |
| A | `/api/v1/forecast` | settled | 0.35 | [0xd397cb7ec8e156c9…](https://explorer-test.qday.info/tx/0xd397cb7ec8e156c92b15d2fec7a3cee1611a3568ae2cefb868c63e2ce09d175b) |
| B | `/api/v1/sentiment` | settled | 0.2 | [0xeae66da7b0230d52…](https://explorer-test.qday.info/tx/0xeae66da7b0230d529613c6ff341119ebc10070034c96c397d2ab59a259079b9b) |
| B | `/api/v1/market-signal` | refused | - | amount above the per-charge cap |
| A | `/api/v1/market-signal` | settled (replay) | 0.25 | the retry returned the same receipt, no second charge |
| A | `/api/v1/forecast` | refused | - | window budget exhausted |
| A | `/api/v1/sentiment` | refused | - | session revoked (inactive) |

## Sessions

- session 1 (`0x32926aBB5bbbbFeCFEdb2b49f7D9AC302378849D`): per-charge 0.5, window 1.25/1.5, lifetime 1.25/2, active=False
- session 2 (`0xE2C04086a2688bae81f9f528CD273632362130e9`): per-charge 0.2, window 0.2/0.4, lifetime 0.2/0.4, active=True

## On-chain receipts (Charged events)

- session 1: 0.25 tUSD8 -> `0x9fc008E16F826Db6dA94671925C4412231277720` order `0x8efcdb8f8e7ded2a41cbd236edab6f0fcc0e4eabd99883c82f78a2e08d9fe98c` [0xa44c630f9c0657e6…](https://explorer-test.qday.info/tx/0xa44c630f9c0657e664e6754a65955ae673ee1dcd7550cb87793dfb9986402518)
- session 1: 0.2 tUSD8 -> `0x9fc008E16F826Db6dA94671925C4412231277720` order `0x02e9a5530d0c5212c08769c7fe2bcc35392140a772bc8d3badabe4eba4152bf3` [0x40026165fb423bbd…](https://explorer-test.qday.info/tx/0x40026165fb423bbd8e79de06450d5a469f79d102d69074b54eac5d24e2564662)
- session 1: 0.35 tUSD8 -> `0x9fc008E16F826Db6dA94671925C4412231277720` order `0xa1de0eacbcc0b63c39f90c445348c6cd1a64ccf7f30fe3b30ba4def510fcf66e` [0xd397cb7ec8e156c9…](https://explorer-test.qday.info/tx/0xd397cb7ec8e156c92b15d2fec7a3cee1611a3568ae2cefb868c63e2ce09d175b)
- session 2: 0.2 tUSD8 -> `0x9fc008E16F826Db6dA94671925C4412231277720` order `0xf2d1dfb26de0099f6f7397e460f0b7046eb36aede01bbf7e0e560d33f1803a58` [0xeae66da7b0230d52…](https://explorer-test.qday.info/tx/0xeae66da7b0230d529613c6ff341119ebc10070034c96c397d2ab59a259079b9b)
- session 1: 0.25 tUSD8 -> `0x9fc008E16F826Db6dA94671925C4412231277720` order `0x228cd246002f225939b6d4281684c0e16ddc34b75f44610a286378009971b1d7` [0x0d66dbb336edd5cc…](https://explorer-test.qday.info/tx/0x0d66dbb336edd5cc6cc9436ef0afd32b8649d5562f84dfe31c018dbd98c6e3df)

## All transactions

- create the owner's Tab (CREATE2): [0x60118210d1a08c86b507e6a85402a3fd729c59a9bcc75eb5e62a6d61ba70531b](https://explorer-test.qday.info/tx/0x60118210d1a08c86b507e6a85402a3fd729c59a9bcc75eb5e62a6d61ba70531b)
- fund agent A with 0.05 tQDAY for session administration: [0x1e9c628217692c6236534abc0fa0659dc91ba8e982fff80fae6793c5d6e8ada5](https://explorer-test.qday.info/tx/0x1e9c628217692c6236534abc0fa0659dc91ba8e982fff80fae6793c5d6e8ada5)
- fund the merchant relayer with 0.05 tQDAY gas float: [0xcdeef3e368b87705d46cdbcc780daefb500c1e062f867c5647f219a22a833f3f](https://explorer-test.qday.info/tx/0xcdeef3e368b87705d46cdbcc780daefb500c1e062f867c5647f219a22a833f3f)
- approve tUSD8 to the tab: [0x6f588263e9d0d75c39ee020d9746d4cf3599c0e5417c3992785acc09b9fd5839](https://explorer-test.qday.info/tx/0x6f588263e9d0d75c39ee020d9746d4cf3599c0e5417c3992785acc09b9fd5839)
- deposit 1.75 tUSD8: [0xc49e0982645b34adbdb3d3a663c14e68a844b6f3a43652a553743a9d894fa668](https://explorer-test.qday.info/tx/0xc49e0982645b34adbdb3d3a663c14e68a844b6f3a43652a553743a9d894fa668)
- open root session for agent A: [0x3590cd8af5b57cb86a07f258dca19013cfcfd93ba57e3d442db86662ad33e277](https://explorer-test.qday.info/tx/0x3590cd8af5b57cb86a07f258dca19013cfcfd93ba57e3d442db86662ad33e277)
- agent A delegates a sub-session to agent B: [0xe667236748017f096bea3c58d1bd227b6b070fa8b4e10ed0969073cd39ccafbe](https://explorer-test.qday.info/tx/0xe667236748017f096bea3c58d1bd227b6b070fa8b4e10ed0969073cd39ccafbe)
- charge: agent A -> /api/v1/market-signal: [0xa44c630f9c0657e664e6754a65955ae673ee1dcd7550cb87793dfb9986402518](https://explorer-test.qday.info/tx/0xa44c630f9c0657e664e6754a65955ae673ee1dcd7550cb87793dfb9986402518)
- charge: agent A -> /api/v1/sentiment: [0x40026165fb423bbd8e79de06450d5a469f79d102d69074b54eac5d24e2564662](https://explorer-test.qday.info/tx/0x40026165fb423bbd8e79de06450d5a469f79d102d69074b54eac5d24e2564662)
- charge: agent A -> /api/v1/forecast: [0xd397cb7ec8e156c92b15d2fec7a3cee1611a3568ae2cefb868c63e2ce09d175b](https://explorer-test.qday.info/tx/0xd397cb7ec8e156c92b15d2fec7a3cee1611a3568ae2cefb868c63e2ce09d175b)
- charge: agent B -> /api/v1/sentiment: [0xeae66da7b0230d529613c6ff341119ebc10070034c96c397d2ab59a259079b9b](https://explorer-test.qday.info/tx/0xeae66da7b0230d529613c6ff341119ebc10070034c96c397d2ab59a259079b9b)
- charge: replay test (first settlement): [0x0d66dbb336edd5cc6cc9436ef0afd32b8649d5562f84dfe31c018dbd98c6e3df](https://explorer-test.qday.info/tx/0x0d66dbb336edd5cc6cc9436ef0afd32b8649d5562f84dfe31c018dbd98c6e3df)
- owner revokes the root session: [0xed59dd335ef7b419d0c1f5402deab3ce6b0a64e2bb1829bd2263e9d55c93540d](https://explorer-test.qday.info/tx/0xed59dd335ef7b419d0c1f5402deab3ce6b0a64e2bb1829bd2263e9d55c93540d)
- owner withdraws 0.5 tUSD8 of unspent budget: [0x3fa01dfc3bec40e92bc6f7ba666e1091696e5bfa08cfe546b3efad2a33c97816](https://explorer-test.qday.info/tx/0x3fa01dfc3bec40e92bc6f7ba666e1091696e5bfa08cfe546b3efad2a33c97816)
