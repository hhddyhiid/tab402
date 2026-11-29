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
| A | `/api/v1/market-signal` | settled | 0.25 | 0x02407f4e3e43f6096d98a5498c1cbf8a6210651ca9fbf671d39cc4d504857b33 |
| A | `/api/v1/sentiment` | settled | 0.2 | 0x7afeb55836037b34955a12a033a1fb940efb41a1ccdb2b397b77f183a2728ab2 |
| A | `/api/v1/forecast` | settled | 0.35 | 0x092279c87b82078a35545b3a49d748031f3c03bab16180f60b358dd22e64dea8 |
| B | `/api/v1/sentiment` | settled | 0.2 | 0xe57b8fb6d3d211e7b0bfeb2e6f8460668c6ca589d044fe142d530ae22a6b5be6 |
| B | `/api/v1/market-signal` | refused | - | amount above the per-charge cap |
| A | `/api/v1/market-signal` | refused | - | first 200 / replay 200 |
| A | `/api/v1/forecast` | refused | - | window budget exhausted |
| A | `/api/v1/sentiment` | refused | - | session revoked (inactive) |

## Sessions

- session 1 (key `0x70997970C51812dc3A010C7d01b50e0d17dc79C8`): per-charge 0.5, window 1.25/1.5, lifetime 1.25/2, active=False
- session 2 (key `0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC`): per-charge 0.2, window 0.2/0.4, lifetime 0.2/0.4, active=True

## Charges recorded on chain

- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0xf2d491eb95409dbb…` tx `0x02407f4e3e43f6096d98a5498c1cbf8a6210651ca9fbf671d39cc4d504857b33`
- session 1: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x3a35110ebd2f6417…` tx `0x7afeb55836037b34955a12a033a1fb940efb41a1ccdb2b397b77f183a2728ab2`
- session 1: 0.35 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0xaf0e1bbb5154181c…` tx `0x092279c87b82078a35545b3a49d748031f3c03bab16180f60b358dd22e64dea8`
- session 2: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x3badadb86be25bfc…` tx `0xe57b8fb6d3d211e7b0bfeb2e6f8460668c6ca589d044fe142d530ae22a6b5be6`
- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x2ea7df848ccb49df…` tx `0xe729f914d295799a306515403cea84b8f24e092d0949b65af76a8f0ec5e99b2d`

## Transactions

- fund owner with real tUSD8 on the fork: `0x2f6fb1b1fb5eab4f0a4897afe472482b9d3805bc04ce4d0dd2c342c0eca56775`
- create Tab (CREATE2): `0x9dd18a6bdad68848b2d4fd8795f9d448c7ea0ef73e87c41526499f3403d01376`
- approve tUSD8: `0x7fd458b12a701ce8cf4354de27a703346f2a3f5112a9ac5a228cad1f2649ae16`
- deposit 3 tUSD8 into the tab: `0xcefd10bbf4281b9c6d9a1bf2b9bf79d869ceedc6dd07ffca35d94afba61132cf`
- open root session for agent A: `0x9f54616fa7e379a97133937f232478419e603b89c5be05bc60d106eac39bd8a7`
- agent A delegates a sub-session to agent B: `0x9c9ccb35f73a8c5520e6973b41ef0c8a132907874d57a0143fb2a291c256047f`
- charge: agent A -> /api/v1/market-signal: `0x02407f4e3e43f6096d98a5498c1cbf8a6210651ca9fbf671d39cc4d504857b33`
- charge: agent A -> /api/v1/sentiment: `0x7afeb55836037b34955a12a033a1fb940efb41a1ccdb2b397b77f183a2728ab2`
- charge: agent A -> /api/v1/forecast: `0x092279c87b82078a35545b3a49d748031f3c03bab16180f60b358dd22e64dea8`
- charge: agent B -> /api/v1/sentiment: `0xe57b8fb6d3d211e7b0bfeb2e6f8460668c6ca589d044fe142d530ae22a6b5be6`
- charge: replay test (first settlement): `0xe729f914d295799a306515403cea84b8f24e092d0949b65af76a8f0ec5e99b2d`
- revoke root session: `0x9c2d60753faa197b527388b996f7db9d1e5a6c0574ce4a1dbd452e354e11c33b`
- withdraw unspent budget: `0x218d2966e07a2633efe6de9b04d97baac7702723e6f7f3a74e021b56c934fbeb`
