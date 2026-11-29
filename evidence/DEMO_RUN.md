# Tab402 - demo run on a fork of QDay Aevum

- upstream chain: `https://rpc-test.qday.info` (Aevum Testnet, 44005) forked as `440050`
- tab contract: `0x8b6CF6cFE70Ff0ea23647bEe358450750c284a58`
- tUSD8: `0x456569838f1d43009A91ebA4263147Afd7233483`
- owner: `0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266`  agent A: `0x70997970C51812dc3A010C7d01b50e0d17dc79C8` (session 1)  agent B: `0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC` (session 2, delegated)
- merchant: `0x90F79bf6EB2c4f870365E785982E1f101E93b906`
- deposit: 3 tUSD8, tab balance at the end: 0.75 tUSD8

## Agent purchases

| agent | resource | result | amount | reason / tx |
|---|---|---|---|---|
| A | `/api/v1/market-signal` | settled | 0.25 | 0x3f9911512cbeccd374db857eb29803e64f74ce401988f2ddf575c52bc4fb61fe |
| A | `/api/v1/sentiment` | settled | 0.2 | 0x617f458b3750d1a16d5e1ee8be726388cf5a33902e949d148e0dcfe8b55ac194 |
| A | `/api/v1/forecast` | settled | 0.35 | 0x6690acf7dab90b1fd9c10b1b2ad7f08c0220b548d3cfeba3400a726290d09f0b |
| B | `/api/v1/sentiment` | settled | 0.2 | 0x82c99d7c03dc9bbad4608d52cdff22b2dcac80d9eb724ae58166614d9d2ef2fe |
| B | `/api/v1/market-signal` | refused | - | amount above the per-charge cap (session 2) |
| A | `/api/v1/market-signal` | settled + replayed | - | first 200 / replay 200 |
| A | `/api/v1/forecast` | refused | - | window budget exhausted (session 1) |
| A | `/api/v1/sentiment` | refused | - | session revoked (inactive) (session 1) |

## Sessions

- session 1 (key `0x70997970C51812dc3A010C7d01b50e0d17dc79C8`): per-charge 0.5, window 1.25/1.5, lifetime 1.25/2, active=False
- session 2 (key `0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC`): per-charge 0.2, window 0.2/0.4, lifetime 0.2/0.4, active=True

## Charges recorded on chain

- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0xf4e5a49295d842ae…` tx `0x3f9911512cbeccd374db857eb29803e64f74ce401988f2ddf575c52bc4fb61fe`
- session 1: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x33d62b5354d74651…` tx `0x617f458b3750d1a16d5e1ee8be726388cf5a33902e949d148e0dcfe8b55ac194`
- session 1: 0.35 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x0b6d02f77321738a…` tx `0x6690acf7dab90b1fd9c10b1b2ad7f08c0220b548d3cfeba3400a726290d09f0b`
- session 2: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x45be631f14f12aba…` tx `0x82c99d7c03dc9bbad4608d52cdff22b2dcac80d9eb724ae58166614d9d2ef2fe`
- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x5b988d5da970bb10…` tx `0x740effffb36caadc29c18911e9a9fdea76cb0865ce55d1ebc921b58a61501e10`

## Transactions

- fund owner with real tUSD8 on the fork: `0x2f6fb1b1fb5eab4f0a4897afe472482b9d3805bc04ce4d0dd2c342c0eca56775`
- create Tab (CREATE2): `0x9dd18a6bdad68848b2d4fd8795f9d448c7ea0ef73e87c41526499f3403d01376`
- approve tUSD8: `0xa079246097084157ea0d1b357be4b59752d9e1b35c19578ec39279b5281213e4`
- deposit 3 tUSD8 into the tab: `0x8ed28c1cb6ea84ed179c2e74f0c681b41cb47886cb335be16fdae7125a4a281c`
- open root session for agent A: `0x0e2952bcb3f34c3907847a9bb9ea6e22337b6ca3937a1f02e2648ea2fd0027de`
- agent A delegates a sub-session to agent B: `0x28e740ec512c28698cae01b200a665e34bba63f27fe73753d8b3e463e20a5d07`
- charge: agent A -> /api/v1/market-signal: `0x3f9911512cbeccd374db857eb29803e64f74ce401988f2ddf575c52bc4fb61fe`
- charge: agent A -> /api/v1/sentiment: `0x617f458b3750d1a16d5e1ee8be726388cf5a33902e949d148e0dcfe8b55ac194`
- charge: agent A -> /api/v1/forecast: `0x6690acf7dab90b1fd9c10b1b2ad7f08c0220b548d3cfeba3400a726290d09f0b`
- charge: agent B -> /api/v1/sentiment: `0x82c99d7c03dc9bbad4608d52cdff22b2dcac80d9eb724ae58166614d9d2ef2fe`
- charge: replay test (first settlement): `0x740effffb36caadc29c18911e9a9fdea76cb0865ce55d1ebc921b58a61501e10`
- revoke root session: `0xc97585169df32be248c78653a0d8bedd1e86ad32c7786cd7cacf47547b20157d`
- withdraw unspent budget: `0x24bd24be01453618feeb96c8fc12ce88b282b1993e151b1d555d7d4e5266525d`
