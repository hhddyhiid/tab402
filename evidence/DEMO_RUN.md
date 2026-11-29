_Note: this run was recorded before the report's replay label was fixed; the row marked
"refused" for the replay is the **passing** idempotency check (first 200 / replay 200, same receipt)._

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
| A | `/api/v1/market-signal` | settled | 0.25 | 0xb26c66c605cedc6d6614809bffd084321c6c0d1126e30e1e77a099ff9bb20858 |
| A | `/api/v1/sentiment` | settled | 0.2 | 0xad6fc436968deb5e983e3192f721f1bda9df385aaa055bc8fe8cf4d81e8239b1 |
| A | `/api/v1/forecast` | settled | 0.35 | 0x5ffa7d456ad0678cfe402a7d4814bd95177b3dac10bedd449b8b10d43148ca46 |
| B | `/api/v1/sentiment` | settled | 0.2 | 0x700aa4d34ba359e70d49731c243021bae6ae4c7b574caf80cac658c434b086da |
| B | `/api/v1/market-signal` | refused | - | amount above the per-charge cap |
| A | `/api/v1/market-signal` | refused | - | first 200 / replay 200 |
| A | `/api/v1/forecast` | refused | - | window budget exhausted |
| A | `/api/v1/sentiment` | refused | - | session revoked (inactive) |

## Sessions

- session 1 (key `0x70997970C51812dc3A010C7d01b50e0d17dc79C8`): per-charge 0.5, window 1.25/1.5, lifetime 1.25/2, active=False
- session 2 (key `0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC`): per-charge 0.2, window 0.2/0.4, lifetime 0.2/0.4, active=True

## Charges recorded on chain

- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x7674d4102a9d98af…` tx `0xb26c66c605cedc6d6614809bffd084321c6c0d1126e30e1e77a099ff9bb20858`
- session 1: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0xfa763f28f637f9f5…` tx `0xad6fc436968deb5e983e3192f721f1bda9df385aaa055bc8fe8cf4d81e8239b1`
- session 1: 0.35 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x5d5401b0ac39fef4…` tx `0x5ffa7d456ad0678cfe402a7d4814bd95177b3dac10bedd449b8b10d43148ca46`
- session 2: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x70a58d99ffdc1e8e…` tx `0x700aa4d34ba359e70d49731c243021bae6ae4c7b574caf80cac658c434b086da`
- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0xabba37b92c9645f5…` tx `0x79b36ad5de585b635fae3376dc1ba88b53b8fc3801339f374b35ae20c8b2818b`

## Transactions

- fund owner with real tUSD8 on the fork: `0x2f6fb1b1fb5eab4f0a4897afe472482b9d3805bc04ce4d0dd2c342c0eca56775`
- create Tab (CREATE2): `0x9dd18a6bdad68848b2d4fd8795f9d448c7ea0ef73e87c41526499f3403d01376`
- approve tUSD8: `0x7fd458b12a701ce8cf4354de27a703346f2a3f5112a9ac5a228cad1f2649ae16`
- deposit 3 tUSD8 into the tab: `0xcefd10bbf4281b9c6d9a1bf2b9bf79d869ceedc6dd07ffca35d94afba61132cf`
- open root session for agent A: `0x86424e85cfaa68a31c1b4d301c69234601c3ff645ff9a08dae3daafdf4932eea`
- agent A delegates a sub-session to agent B: `0x8e969889ef90efe02bfb7fb4e5e0ddb9369a8c7fb35c7134356384f5f2265e55`
- charge: agent A -> /api/v1/market-signal: `0xb26c66c605cedc6d6614809bffd084321c6c0d1126e30e1e77a099ff9bb20858`
- charge: agent A -> /api/v1/sentiment: `0xad6fc436968deb5e983e3192f721f1bda9df385aaa055bc8fe8cf4d81e8239b1`
- charge: agent A -> /api/v1/forecast: `0x5ffa7d456ad0678cfe402a7d4814bd95177b3dac10bedd449b8b10d43148ca46`
- charge: agent B -> /api/v1/sentiment: `0x700aa4d34ba359e70d49731c243021bae6ae4c7b574caf80cac658c434b086da`
- charge: replay test (first settlement): `0x79b36ad5de585b635fae3376dc1ba88b53b8fc3801339f374b35ae20c8b2818b`
- revoke root session: `0x9c2d60753faa197b527388b996f7db9d1e5a6c0574ce4a1dbd452e354e11c33b`
- withdraw unspent budget: `0x218d2966e07a2633efe6de9b04d97baac7702723e6f7f3a74e021b56c934fbeb`
