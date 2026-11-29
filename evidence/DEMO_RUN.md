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
| A | `/api/v1/market-signal` | settled | 0.25 | 0x9f914a3f766b0f293f178a46eca84be70a9a7afc0e2b62a91167759f24e3f1cf |
| A | `/api/v1/sentiment` | settled | 0.2 | 0x25bf57cc2ad900e8c4c80c2de480935695f21a4f8ee2a2cd4e567fd0d496ec48 |
| A | `/api/v1/forecast` | settled | 0.35 | 0xcae6b900fc1822b9f66187564401466a59183b663c5c76c442688defcbcce08f |
| B | `/api/v1/sentiment` | settled | 0.2 | 0x0b0b84319263d64e96d63f4b5fffd3df3b213339a392dafd2a93f3b8b6e32d51 |
| B | `/api/v1/market-signal` | refused | - | amount above the per-charge cap |
| A | `/api/v1/market-signal` | refused | - | first 200 / replay 200 |
| A | `/api/v1/forecast` | refused | - | window budget exhausted |
| A | `/api/v1/sentiment` | refused | - | session revoked (inactive) |

## Sessions

- session 1 (key `0x70997970C51812dc3A010C7d01b50e0d17dc79C8`): per-charge 0.5, window 1.25/1.5, lifetime 1.25/2, active=False
- session 2 (key `0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC`): per-charge 0.2, window 0.2/0.4, lifetime 0.2/0.4, active=True

## Charges recorded on chain

- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x1b227260093c2524…` tx `0x9f914a3f766b0f293f178a46eca84be70a9a7afc0e2b62a91167759f24e3f1cf`
- session 1: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x5d92fb563bff94c6…` tx `0x25bf57cc2ad900e8c4c80c2de480935695f21a4f8ee2a2cd4e567fd0d496ec48`
- session 1: 0.35 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0xd6a8dc194a43a350…` tx `0xcae6b900fc1822b9f66187564401466a59183b663c5c76c442688defcbcce08f`
- session 2: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x3ca45dff9224584b…` tx `0x0b0b84319263d64e96d63f4b5fffd3df3b213339a392dafd2a93f3b8b6e32d51`
- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x1304745b10cf5179…` tx `0x4e00cc8fe2f9c52785816f974b085d8172bec67191756685c1010a50bb261ac3`

## Transactions

- fund owner with real tUSD8 on the fork: `0x2f6fb1b1fb5eab4f0a4897afe472482b9d3805bc04ce4d0dd2c342c0eca56775`
- create Tab (CREATE2): `0x9dd18a6bdad68848b2d4fd8795f9d448c7ea0ef73e87c41526499f3403d01376`
- approve tUSD8: `0x7fd458b12a701ce8cf4354de27a703346f2a3f5112a9ac5a228cad1f2649ae16`
- deposit 3 tUSD8 into the tab: `0xcefd10bbf4281b9c6d9a1bf2b9bf79d869ceedc6dd07ffca35d94afba61132cf`
- open root session for agent A: `0x3a505d3fdd28dc9c9c89e92a63b11ac033fd46b4793f1c6be5b50e32115d4818`
- agent A delegates a sub-session to agent B: `0x21c75a37f85bd5e8243c37f0ee17682f301038bec6c637fcd80acea8c992a26f`
- charge: agent A -> /api/v1/market-signal: `0x9f914a3f766b0f293f178a46eca84be70a9a7afc0e2b62a91167759f24e3f1cf`
- charge: agent A -> /api/v1/sentiment: `0x25bf57cc2ad900e8c4c80c2de480935695f21a4f8ee2a2cd4e567fd0d496ec48`
- charge: agent A -> /api/v1/forecast: `0xcae6b900fc1822b9f66187564401466a59183b663c5c76c442688defcbcce08f`
- charge: agent B -> /api/v1/sentiment: `0x0b0b84319263d64e96d63f4b5fffd3df3b213339a392dafd2a93f3b8b6e32d51`
- charge: replay test (first settlement): `0x4e00cc8fe2f9c52785816f974b085d8172bec67191756685c1010a50bb261ac3`
- revoke root session: `0x9c2d60753faa197b527388b996f7db9d1e5a6c0574ce4a1dbd452e354e11c33b`
- withdraw unspent budget: `0x218d2966e07a2633efe6de9b04d97baac7702723e6f7f3a74e021b56c934fbeb`
