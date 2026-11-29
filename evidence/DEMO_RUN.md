# Tab402 - demo run on a fork of QDay Aevum

- upstream chain: `https://rpc-test.qday.info` (Aevum Testnet, 44005) forked as `440050`
- tab contract: `0x14E0fb9015289777C29CA8564eA68308696E282a`
- tUSD8: `0x456569838f1d43009A91ebA4263147Afd7233483`
- owner: `0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266`  agent A: `0x70997970C51812dc3A010C7d01b50e0d17dc79C8` (session 1)  agent B: `0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC` (session 2, delegated)
- merchant: `0x90F79bf6EB2c4f870365E785982E1f101E93b906`
- deposit: 3 tUSD8, tab balance at the end: 0.75 tUSD8

## Agent purchases

| agent | resource | result | amount | reason / tx |
|---|---|---|---|---|
| A | `/api/v1/market-signal` | settled | 0.25 | 0x38d28747d4b5e16b1f8c61a80e178842079504b57bd1a485c631d5e08e80ec4b |
| A | `/api/v1/sentiment` | settled | 0.2 | 0xfe0cefc388b60a6286e670d8e20c193ac8d5a9a5eb74bf9c776297684225002c |
| A | `/api/v1/forecast` | settled | 0.35 | 0x5d6510665ee0dfa4b893a8c35485ecb7dfffb38e4bd197a0f0ee9bed7a414cf5 |
| B | `/api/v1/sentiment` | settled | 0.2 | 0x142ef61e7ed7e151debbc6af8d76e0d962d38f32e4ae0baa1d779777f8c00fd6 |
| B | `/api/v1/market-signal` | refused | - | amount above the per-charge cap |
| A | `/api/v1/market-signal` | refused | - | first 200 / replay 200 |
| A | `/api/v1/forecast` | refused | - | window budget exhausted |
| A | `/api/v1/sentiment` | refused | - | session revoked (inactive) |

## Sessions

- session 1 (key `0x70997970C51812dc3A010C7d01b50e0d17dc79C8`): per-charge 0.5, window 1.25/1.5, lifetime 1.25/2, active=False
- session 2 (key `0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC`): per-charge 0.2, window 0.2/0.4, lifetime 0.2/0.4, active=True

## Charges recorded on chain

- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x1e7bcf078e5a143a…` tx `0x38d28747d4b5e16b1f8c61a80e178842079504b57bd1a485c631d5e08e80ec4b`
- session 1: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x8e4ec10f368854dd…` tx `0xfe0cefc388b60a6286e670d8e20c193ac8d5a9a5eb74bf9c776297684225002c`
- session 1: 0.35 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0xa5923cebfdebc191…` tx `0x5d6510665ee0dfa4b893a8c35485ecb7dfffb38e4bd197a0f0ee9bed7a414cf5`
- session 2: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0xbca9622a84a5e921…` tx `0x142ef61e7ed7e151debbc6af8d76e0d962d38f32e4ae0baa1d779777f8c00fd6`
- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x4802a3bca8b8b5f5…` tx `0x112df1a52186a73fd564148838afa6a77347e240789fa71facbf40cfcaf6cb11`

## Transactions

- fund owner with real tUSD8 on the fork: `0x2f6fb1b1fb5eab4f0a4897afe472482b9d3805bc04ce4d0dd2c342c0eca56775`
- create Tab (CREATE2): `0x9dd18a6bdad68848b2d4fd8795f9d448c7ea0ef73e87c41526499f3403d01376`
- approve tUSD8: `0x7fd458b12a701ce8cf4354de27a703346f2a3f5112a9ac5a228cad1f2649ae16`
- deposit 3 tUSD8 into the tab: `0xcefd10bbf4281b9c6d9a1bf2b9bf79d869ceedc6dd07ffca35d94afba61132cf`
- open root session for agent A: `0x97a0993e7e2c40db0c5582a6d0e227f9b19fe1d940735c491cc7fbba6f98a23b`
- agent A delegates a sub-session to agent B: `0xceebcaf9cb0265606ab54a0601f79fd32343c423e354f4b2b171a99987ee9fbd`
- charge: agent A -> /api/v1/market-signal: `0x38d28747d4b5e16b1f8c61a80e178842079504b57bd1a485c631d5e08e80ec4b`
- charge: agent A -> /api/v1/sentiment: `0xfe0cefc388b60a6286e670d8e20c193ac8d5a9a5eb74bf9c776297684225002c`
- charge: agent A -> /api/v1/forecast: `0x5d6510665ee0dfa4b893a8c35485ecb7dfffb38e4bd197a0f0ee9bed7a414cf5`
- charge: agent B -> /api/v1/sentiment: `0x142ef61e7ed7e151debbc6af8d76e0d962d38f32e4ae0baa1d779777f8c00fd6`
- charge: replay test (first settlement): `0x112df1a52186a73fd564148838afa6a77347e240789fa71facbf40cfcaf6cb11`
- revoke root session: `0x9c2d60753faa197b527388b996f7db9d1e5a6c0574ce4a1dbd452e354e11c33b`
- withdraw unspent budget: `0x218d2966e07a2633efe6de9b04d97baac7702723e6f7f3a74e021b56c934fbeb`
