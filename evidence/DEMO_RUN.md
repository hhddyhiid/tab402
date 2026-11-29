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
| A | `/api/v1/market-signal` | settled | 0.25 | 0x2c26bd3d850798a2c0bb51dc3c36c92fc929f603ef1f2df494d9ddebf1151933 |
| A | `/api/v1/sentiment` | settled | 0.2 | 0xe1dd201cde31fa7dc82fbc461e0b10e373b9bf3a31db593bb59d819a8a9084d8 |
| A | `/api/v1/forecast` | settled | 0.35 | 0x759bc792187be18d73214b7c7d3d37e5c30b9d2beb97b19716a38ab7689cf8dd |
| B | `/api/v1/sentiment` | settled | 0.2 | 0x0b9eaffef807ce502ff1d152da61ee1920e2d94af9ad7d4b645d0ce4f215fb67 |
| B | `/api/v1/market-signal` | refused | - | amount above the per-charge cap |
| A | `/api/v1/market-signal` | refused | - | first 200 / replay 200 |
| A | `/api/v1/forecast` | refused | - | window budget exhausted |
| A | `/api/v1/sentiment` | refused | - | session revoked (inactive) |

## Sessions

- session 1 (key `0x70997970C51812dc3A010C7d01b50e0d17dc79C8`): per-charge 0.5, window 1.25/1.5, lifetime 1.25/2, active=False
- session 2 (key `0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC`): per-charge 0.2, window 0.2/0.4, lifetime 0.2/0.4, active=True

## Charges recorded on chain

- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x4c8d832fb5e05309…` tx `0x2c26bd3d850798a2c0bb51dc3c36c92fc929f603ef1f2df494d9ddebf1151933`
- session 1: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x42078647865564a8…` tx `0xe1dd201cde31fa7dc82fbc461e0b10e373b9bf3a31db593bb59d819a8a9084d8`
- session 1: 0.35 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x9c173154d51b3289…` tx `0x759bc792187be18d73214b7c7d3d37e5c30b9d2beb97b19716a38ab7689cf8dd`
- session 2: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0xb342502525d8f501…` tx `0x0b9eaffef807ce502ff1d152da61ee1920e2d94af9ad7d4b645d0ce4f215fb67`
- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0xf09b7a2b9810575c…` tx `0xb99d045eec135e9aaf14d0a2fc779d22890aab19ba11adddc1e105cfe41046c3`

## Transactions

- fund owner with real tUSD8 on the fork: `0x2f6fb1b1fb5eab4f0a4897afe472482b9d3805bc04ce4d0dd2c342c0eca56775`
- create Tab (CREATE2): `0x9dd18a6bdad68848b2d4fd8795f9d448c7ea0ef73e87c41526499f3403d01376`
- approve tUSD8: `0x7fd458b12a701ce8cf4354de27a703346f2a3f5112a9ac5a228cad1f2649ae16`
- deposit 3 tUSD8 into the tab: `0xcefd10bbf4281b9c6d9a1bf2b9bf79d869ceedc6dd07ffca35d94afba61132cf`
- open root session for agent A: `0xe74669a8d0d153c099418afb259ac24341520a8873c65f668666c772b558cf87`
- agent A delegates a sub-session to agent B: `0x054d8799d608ec1db9e0dae266bd9bf67145d2db04d3161d655b89a6947ff0ff`
- charge: agent A -> /api/v1/market-signal: `0x2c26bd3d850798a2c0bb51dc3c36c92fc929f603ef1f2df494d9ddebf1151933`
- charge: agent A -> /api/v1/sentiment: `0xe1dd201cde31fa7dc82fbc461e0b10e373b9bf3a31db593bb59d819a8a9084d8`
- charge: agent A -> /api/v1/forecast: `0x759bc792187be18d73214b7c7d3d37e5c30b9d2beb97b19716a38ab7689cf8dd`
- charge: agent B -> /api/v1/sentiment: `0x0b9eaffef807ce502ff1d152da61ee1920e2d94af9ad7d4b645d0ce4f215fb67`
- charge: replay test (first settlement): `0xb99d045eec135e9aaf14d0a2fc779d22890aab19ba11adddc1e105cfe41046c3`
- revoke root session: `0x9c2d60753faa197b527388b996f7db9d1e5a6c0574ce4a1dbd452e354e11c33b`
- withdraw unspent budget: `0x218d2966e07a2633efe6de9b04d97baac7702723e6f7f3a74e021b56c934fbeb`
