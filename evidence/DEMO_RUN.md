# Tab402 - demo run on a fork of QDay Aevum

- upstream chain: `https://rpc-test.qday.info` (Aevum Testnet, 44005) forked as `440050`
- tab contract: `0x71e7a08cC4bbD480574a3545cC98AAF458e70004`
- tUSD8: `0x456569838f1d43009A91ebA4263147Afd7233483`
- owner: `0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266`  agent A: `0x70997970C51812dc3A010C7d01b50e0d17dc79C8` (session 1)  agent B: `0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC` (session 2, delegated)
- merchant: `0x90F79bf6EB2c4f870365E785982E1f101E93b906`
- deposit: 3 tUSD8, tab balance at the end: 0.75 tUSD8

## Agent purchases

| agent | resource | result | amount | reason / tx |
|---|---|---|---|---|
| A | `/api/v1/market-signal` | settled | 0.25 | 0xbcf096c38f0ccfadf960b6779a62e758746d4ddd7dc3e02c0c27c45c46c21e04 |
| A | `/api/v1/sentiment` | settled | 0.2 | 0x0784132992f923e817fa72537c8bef7080b7897a0471f1a49fe9e0f4a3e40a6c |
| A | `/api/v1/forecast` | settled | 0.35 | 0xd494aa8cb348a08e38932defb5b7a4556326dc88c2e468e9fd5123c82b65120e |
| B | `/api/v1/sentiment` | settled | 0.2 | 0x813383d019a05a479f85c106b8cc92081c75290e410449236490dc6f52ebb9eb |
| B | `/api/v1/market-signal` | refused | - | amount above the per-charge cap |
| A | `/api/v1/market-signal` | refused | - | first 200 / replay 402 |
| A | `/api/v1/forecast` | refused | - | window budget exhausted |
| A | `/api/v1/sentiment` | refused | - | session revoked (inactive) |

## Sessions

- session 1 (key `0x70997970C51812dc3A010C7d01b50e0d17dc79C8`): per-charge 0.5, window 1.25/1.5, lifetime 1.25/2, active=False
- session 2 (key `0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC`): per-charge 0.2, window 0.2/0.4, lifetime 0.2/0.4, active=False

## Charges recorded on chain

- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x93f7bacb9b8ebbb8…` tx `0xbcf096c38f0ccfadf960b6779a62e758746d4ddd7dc3e02c0c27c45c46c21e04`
- session 1: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x69d3133cd3661dfd…` tx `0x0784132992f923e817fa72537c8bef7080b7897a0471f1a49fe9e0f4a3e40a6c`
- session 1: 0.35 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x7d70a17b80160a9c…` tx `0xd494aa8cb348a08e38932defb5b7a4556326dc88c2e468e9fd5123c82b65120e`
- session 2: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x96f7ad655c55e87c…` tx `0x813383d019a05a479f85c106b8cc92081c75290e410449236490dc6f52ebb9eb`
- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x24292b34dba697da…` tx `0x0ba42a15f8389b23244e082fc680bc8183346912277dd9ac71cc47ac3e244fad`

## Transactions

- fund owner with real tUSD8 on the fork: `0x2f6fb1b1fb5eab4f0a4897afe472482b9d3805bc04ce4d0dd2c342c0eca56775`
- create Tab (CREATE2): `0x9dd18a6bdad68848b2d4fd8795f9d448c7ea0ef73e87c41526499f3403d01376`
- approve tUSD8: `0x782fb6170a74a226e7ba9f6a098c10a07baf87c2dfc7dc475d7879c28d32d38a`
- deposit 3 tUSD8 into the tab: `0xa1c0c652bf9f2e61d8ca08d03aa8ab6911b13ea5b333e5b083a89646de19d29f`
- open root session for agent A: `0xc0651ed82e67b104174875ad27b67c1ea4adcda330db98e877b836a024facda4`
- agent A delegates a sub-session to agent B: `0xd89ab2e800c954a846d7542679e23a43b46fd833259ed2dbb92ce16bc95ea349`
- charge: agent A -> /api/v1/market-signal: `0xbcf096c38f0ccfadf960b6779a62e758746d4ddd7dc3e02c0c27c45c46c21e04`
- charge: agent A -> /api/v1/sentiment: `0x0784132992f923e817fa72537c8bef7080b7897a0471f1a49fe9e0f4a3e40a6c`
- charge: agent A -> /api/v1/forecast: `0xd494aa8cb348a08e38932defb5b7a4556326dc88c2e468e9fd5123c82b65120e`
- charge: agent B -> /api/v1/sentiment: `0x813383d019a05a479f85c106b8cc92081c75290e410449236490dc6f52ebb9eb`
- charge: replay test (first settlement): `0x0ba42a15f8389b23244e082fc680bc8183346912277dd9ac71cc47ac3e244fad`
- revoke root session: `0x44c477f542e2b3dafe46674807020e5ec59adac3cef2deec3f3e35a2f109cee4`
- withdraw unspent budget: `0x1bacb587a2c6cb7409515ecb4699fe75c331e6d826afb236d77076f208b8e1bf`
