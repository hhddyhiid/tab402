# Tab402 - live run on QDay Aevum testnet (chain 44005)

- explorer: https://explorer-test.qday.info
- tab: [`0x238b9Ec92292D89d4b3C9AC7768c24BeC87A4572`](https://explorer-test.qday.info/address/0x238b9Ec92292D89d4b3C9AC7768c24BeC87A4572)
- factory: `0x02ab78640b6203Bcd9d1b22974c13c38EbBe452e`
- tUSD8: `0x456569838f1d43009A91ebA4263147Afd7233483`
- owner: `0xA903d243889f868D39b8C57dE309355F95ee9F11`  agent A: `0x32926aBB5bbbbFeCFEdb2b49f7D9AC302378849D` (session 1)  agent B: `0xE2C04086a2688bae81f9f528CD273632362130e9` (session 2, delegated)
- merchant: `0x9fc008E16F826Db6dA94671925C4412231277720`
- deposit: 3 tUSD8; tab balance at the end: 0.75 tUSD8
- token balance at the end: merchant 1.25 tUSD8, owner 3 tUSD8

## Agent purchases

| agent | resource | result | amount | tx / reason |
|---|---|---|---|---|
| A | `/api/v1/market-signal` | settled | 0.25 | [0x0a6160c8fa6bf9c5…](https://explorer-test.qday.info/tx/0x0a6160c8fa6bf9c505a773a994e44ce013516af87be38e8ef65970d1e6bb2264) |
| A | `/api/v1/sentiment` | settled | 0.2 | [0x747487432575f6a2…](https://explorer-test.qday.info/tx/0x747487432575f6a2c738fcc95b43df5ac6d86d17623d7d66c3391b8885d6011b) |
| A | `/api/v1/forecast` | settled | 0.35 | [0x7ecb727da637e191…](https://explorer-test.qday.info/tx/0x7ecb727da637e19133a9b29b7cd1b40c21457cc87e05cf7860a01a20b62d1e61) |
| B | `/api/v1/sentiment` | settled | 0.2 | [0x583e1327e7dd4a43…](https://explorer-test.qday.info/tx/0x583e1327e7dd4a43d9eac8f84d21e964ec9ba01916e7d85f1f2ae020beb33ca9) |
| B | `/api/v1/market-signal` | refused | - | amount above the per-charge cap |
| A | `/api/v1/market-signal` | settled, replay blocked | - | replay HTTP 402 |
| A | `/api/v1/forecast` | refused | - | window budget exhausted |
| A | `/api/v1/sentiment` | refused | - | session revoked (inactive) |

## Sessions

- session 1 (`0x32926aBB5bbbbFeCFEdb2b49f7D9AC302378849D`): per-charge 0.5, window 1.25/1.5, lifetime 1.25/2, active=False
- session 2 (`0xE2C04086a2688bae81f9f528CD273632362130e9`): per-charge 0.2, window 0.2/0.4, lifetime 0.2/0.4, active=False

## On-chain receipts (Charged events)

- session 1: 0.25 tUSD8 -> `0x9fc008E16F826Db6dA94671925C4412231277720` order `0x78dd889121d3a8535aa2635a201efa3e5c17d3ef3456b61684ca937783e2c973` [0x0a6160c8fa6bf9c5…](https://explorer-test.qday.info/tx/0x0a6160c8fa6bf9c505a773a994e44ce013516af87be38e8ef65970d1e6bb2264)
- session 1: 0.2 tUSD8 -> `0x9fc008E16F826Db6dA94671925C4412231277720` order `0x9c6d1a39f276678b2a59a4af0d56391106a8b6a7c61f8a8c1acc5a5fb2488eba` [0x747487432575f6a2…](https://explorer-test.qday.info/tx/0x747487432575f6a2c738fcc95b43df5ac6d86d17623d7d66c3391b8885d6011b)
- session 1: 0.35 tUSD8 -> `0x9fc008E16F826Db6dA94671925C4412231277720` order `0xf1d4762eb04b2a21f0d5f642e23370ecfd8f7b05c374b840c4d8161cb102ced4` [0x7ecb727da637e191…](https://explorer-test.qday.info/tx/0x7ecb727da637e19133a9b29b7cd1b40c21457cc87e05cf7860a01a20b62d1e61)
- session 2: 0.2 tUSD8 -> `0x9fc008E16F826Db6dA94671925C4412231277720` order `0x3527e62760eb4e727438170e5ffc190f8cb8a4cb7d76f651ea474c58b9c9ef8c` [0x583e1327e7dd4a43…](https://explorer-test.qday.info/tx/0x583e1327e7dd4a43d9eac8f84d21e964ec9ba01916e7d85f1f2ae020beb33ca9)
- session 1: 0.25 tUSD8 -> `0x9fc008E16F826Db6dA94671925C4412231277720` order `0x86988c8cb9a6bcdd2e31442d6bf77bba777b67027b42343bd9099f9bd202fe24` [0x6291821f1d42635d…](https://explorer-test.qday.info/tx/0x6291821f1d42635dc6a2c4ee164533e1c349e5935a875136aa31209762913ef6)

## All transactions

- create the owner's Tab (CREATE2): [0x1c34ec01d2c0d4e334597238b6ae83d42dcbdcd65d5a685ac5b7866371352082](https://explorer-test.qday.info/tx/0x1c34ec01d2c0d4e334597238b6ae83d42dcbdcd65d5a685ac5b7866371352082)
- fund agent A with 0.05 tQDAY for session administration: [0x4b121f25de71009553fe07f54df070f3b62f79524eddb5c079836a5db920dad5](https://explorer-test.qday.info/tx/0x4b121f25de71009553fe07f54df070f3b62f79524eddb5c079836a5db920dad5)
- fund the merchant relayer with 0.05 tQDAY gas float: [0xd116b2b553a7b405f8a36164f5c24e90edc17d318424084c3a74fcf4022e8a1f](https://explorer-test.qday.info/tx/0xd116b2b553a7b405f8a36164f5c24e90edc17d318424084c3a74fcf4022e8a1f)
- approve tUSD8 to the tab: [0x9cdb7ed4eb7854de09718d4b7228e2c1e1a59f36d7e989d0c861141b1e893458](https://explorer-test.qday.info/tx/0x9cdb7ed4eb7854de09718d4b7228e2c1e1a59f36d7e989d0c861141b1e893458)
- deposit 3 tUSD8: [0x4ae6973a2b3919c3e4cd355831e033206da6009ccbfefb5a13135f9a3d2edf60](https://explorer-test.qday.info/tx/0x4ae6973a2b3919c3e4cd355831e033206da6009ccbfefb5a13135f9a3d2edf60)
- open root session for agent A: [0xf95ebc57e7c576293e76e22ffb118ab272dd71f775f41ce630c6650107d456c3](https://explorer-test.qday.info/tx/0xf95ebc57e7c576293e76e22ffb118ab272dd71f775f41ce630c6650107d456c3)
- agent A delegates a sub-session to agent B: [0x4f73f812132928d3d292999eb48355d00cca171ac5503374ae000f461f5d08f2](https://explorer-test.qday.info/tx/0x4f73f812132928d3d292999eb48355d00cca171ac5503374ae000f461f5d08f2)
- charge: agent A -> /api/v1/market-signal: [0x0a6160c8fa6bf9c505a773a994e44ce013516af87be38e8ef65970d1e6bb2264](https://explorer-test.qday.info/tx/0x0a6160c8fa6bf9c505a773a994e44ce013516af87be38e8ef65970d1e6bb2264)
- charge: agent A -> /api/v1/sentiment: [0x747487432575f6a2c738fcc95b43df5ac6d86d17623d7d66c3391b8885d6011b](https://explorer-test.qday.info/tx/0x747487432575f6a2c738fcc95b43df5ac6d86d17623d7d66c3391b8885d6011b)
- charge: agent A -> /api/v1/forecast: [0x7ecb727da637e19133a9b29b7cd1b40c21457cc87e05cf7860a01a20b62d1e61](https://explorer-test.qday.info/tx/0x7ecb727da637e19133a9b29b7cd1b40c21457cc87e05cf7860a01a20b62d1e61)
- charge: agent B -> /api/v1/sentiment: [0x583e1327e7dd4a43d9eac8f84d21e964ec9ba01916e7d85f1f2ae020beb33ca9](https://explorer-test.qday.info/tx/0x583e1327e7dd4a43d9eac8f84d21e964ec9ba01916e7d85f1f2ae020beb33ca9)
- charge: replay test (first settlement): [0x6291821f1d42635dc6a2c4ee164533e1c349e5935a875136aa31209762913ef6](https://explorer-test.qday.info/tx/0x6291821f1d42635dc6a2c4ee164533e1c349e5935a875136aa31209762913ef6)
- owner revokes the root session: [0xb22af1e3761b4bc546d5a6a5d5b507d4243695f20252a0694fcf248ffa4a6490](https://explorer-test.qday.info/tx/0xb22af1e3761b4bc546d5a6a5d5b507d4243695f20252a0694fcf248ffa4a6490)
- owner withdraws 1 tUSD8 of unspent budget: [0x52c6fac0e9053b869fe008581cd5b9c395cbde4317d50403dea2fba52e0f8571](https://explorer-test.qday.info/tx/0x52c6fac0e9053b869fe008581cd5b9c395cbde4317d50403dea2fba52e0f8571)
