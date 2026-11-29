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
| A | `/api/v1/market-signal` | settled | 0.25 | 0xf58178cd19a4b9036767da4d518d8daf80a39a053bd3cbb39a12a0f381887fd7 |
| A | `/api/v1/sentiment` | settled | 0.2 | 0xf455f2fd0f101d6ee73c92697ec0dd52064b11ba5bf7b27ba0a11f8efacc19ac |
| A | `/api/v1/forecast` | settled | 0.35 | 0x1e6779c912bd52243cbe2ebe66eb31404e372c1190172df207a59b1b9ac528f8 |
| B | `/api/v1/sentiment` | settled | 0.2 | 0xf0815512f6f09571d67d37614f12c66ecc1eeb8249eb0ad75c6fda914cd4502d |
| B | `/api/v1/market-signal` | refused | - | amount above the per-charge cap |
| A | `/api/v1/market-signal` | refused | - | first 200 / replay 402 |
| A | `/api/v1/forecast` | refused | - | window budget exhausted |
| A | `/api/v1/sentiment` | refused | - | session revoked (inactive) |

## Sessions

- session 1 (key `0x70997970C51812dc3A010C7d01b50e0d17dc79C8`): per-charge 0.5, window 1.25/1.5, lifetime 1.25/2, active=False
- session 2 (key `0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC`): per-charge 0.2, window 0.2/0.4, lifetime 0.2/0.4, active=False

## Charges recorded on chain

- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0xe78ad8d428a09bff…` tx `0xf58178cd19a4b9036767da4d518d8daf80a39a053bd3cbb39a12a0f381887fd7`
- session 1: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x9e1f6029077e1782…` tx `0xf455f2fd0f101d6ee73c92697ec0dd52064b11ba5bf7b27ba0a11f8efacc19ac`
- session 1: 0.35 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0xe90cbda754122ac1…` tx `0x1e6779c912bd52243cbe2ebe66eb31404e372c1190172df207a59b1b9ac528f8`
- session 2: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x509821bab8b15dfa…` tx `0xf0815512f6f09571d67d37614f12c66ecc1eeb8249eb0ad75c6fda914cd4502d`
- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x5cc3ce985fbf6075…` tx `0x97ad4669fc733faa92497011cc44b3bd026f87c9cef922c42b0f5c69f9e9e1ce`

## Transactions

- fund owner with real tUSD8 on the fork: `0x2f6fb1b1fb5eab4f0a4897afe472482b9d3805bc04ce4d0dd2c342c0eca56775`
- create Tab (CREATE2): `0x9dd18a6bdad68848b2d4fd8795f9d448c7ea0ef73e87c41526499f3403d01376`
- approve tUSD8: `0x782fb6170a74a226e7ba9f6a098c10a07baf87c2dfc7dc475d7879c28d32d38a`
- deposit 3 tUSD8 into the tab: `0xa1c0c652bf9f2e61d8ca08d03aa8ab6911b13ea5b333e5b083a89646de19d29f`
- open root session for agent A: `0xc3550399e1571a11e5aa855bad5f547bd4569b44628c224bcc2e9c38c5dc19b6`
- agent A delegates a sub-session to agent B: `0xbb938c04e210b79b6d30198f80163daebb188cf47e49cfdaf66313860a3d5311`
- charge: agent A -> /api/v1/market-signal: `0xf58178cd19a4b9036767da4d518d8daf80a39a053bd3cbb39a12a0f381887fd7`
- charge: agent A -> /api/v1/sentiment: `0xf455f2fd0f101d6ee73c92697ec0dd52064b11ba5bf7b27ba0a11f8efacc19ac`
- charge: agent A -> /api/v1/forecast: `0x1e6779c912bd52243cbe2ebe66eb31404e372c1190172df207a59b1b9ac528f8`
- charge: agent B -> /api/v1/sentiment: `0xf0815512f6f09571d67d37614f12c66ecc1eeb8249eb0ad75c6fda914cd4502d`
- charge: replay test (first settlement): `0x97ad4669fc733faa92497011cc44b3bd026f87c9cef922c42b0f5c69f9e9e1ce`
- revoke root session: `0x44c477f542e2b3dafe46674807020e5ec59adac3cef2deec3f3e35a2f109cee4`
- withdraw unspent budget: `0x1bacb587a2c6cb7409515ecb4699fe75c331e6d826afb236d77076f208b8e1bf`
