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
| A | `/api/v1/market-signal` | settled | 0.25 | 0x748a5dafbe9b64e230443896a69b9819bb4c37a5af484e14daa02d732b42cf29 |
| A | `/api/v1/sentiment` | settled | 0.2 | 0xa41e72bd181f5ea7dac75f1578b5cdb9470f5c739d5f66218f9f800b7131642d |
| A | `/api/v1/forecast` | settled | 0.35 | 0x6b2dee265416c70dad3f91a396fc0e71ec31cea30df7cae49d26d28c0e313467 |
| B | `/api/v1/sentiment` | settled | 0.2 | 0xcf84fcb68da67b8a39ab92868560f174c62ad1fc998a9a09f854683b3cc2bb7b |
| B | `/api/v1/market-signal` | refused | - | amount above the per-charge cap (session 2) |
| A | `/api/v1/market-signal` | settled + replayed | - | first 200 / replay 200 |
| A | `/api/v1/forecast` | refused | - | window budget exhausted (session 1) |
| A | `/api/v1/sentiment` | refused | - | session revoked (inactive) (session 1) |

## Sessions

- session 1 (key `0x70997970C51812dc3A010C7d01b50e0d17dc79C8`): per-charge 0.5, window 1.25/1.5, lifetime 1.25/2, active=False
- session 2 (key `0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC`): per-charge 0.2, window 0.2/0.4, lifetime 0.2/0.4, active=True

## Charges recorded on chain

- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x313713d50be4f10f…` tx `0x748a5dafbe9b64e230443896a69b9819bb4c37a5af484e14daa02d732b42cf29`
- session 1: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x9858d18eb28049f4…` tx `0xa41e72bd181f5ea7dac75f1578b5cdb9470f5c739d5f66218f9f800b7131642d`
- session 1: 0.35 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0xf7137955963ff8d4…` tx `0x6b2dee265416c70dad3f91a396fc0e71ec31cea30df7cae49d26d28c0e313467`
- session 2: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x4e97436802dfa597…` tx `0xcf84fcb68da67b8a39ab92868560f174c62ad1fc998a9a09f854683b3cc2bb7b`
- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0xd382186983d2b0be…` tx `0xe861ba3e2abef6ebe18e05b34c48c89587d70413f78cc76106deaeb0bc8fd760`

## Transactions

- fund owner with real tUSD8 on the fork: `0x2f6fb1b1fb5eab4f0a4897afe472482b9d3805bc04ce4d0dd2c342c0eca56775`
- create Tab (CREATE2): `0x9dd18a6bdad68848b2d4fd8795f9d448c7ea0ef73e87c41526499f3403d01376`
- approve tUSD8: `0xa079246097084157ea0d1b357be4b59752d9e1b35c19578ec39279b5281213e4`
- deposit 3 tUSD8 into the tab: `0x8ed28c1cb6ea84ed179c2e74f0c681b41cb47886cb335be16fdae7125a4a281c`
- open root session for agent A: `0xa92a862335edbe06ab535019835392da2e45191d4cf061e1e27e1bc85da1a414`
- agent A delegates a sub-session to agent B: `0xdc50e954c97d137ddf7911c5454c53363c8c1a36c2b932269979142ea5953b5b`
- charge: agent A -> /api/v1/market-signal: `0x748a5dafbe9b64e230443896a69b9819bb4c37a5af484e14daa02d732b42cf29`
- charge: agent A -> /api/v1/sentiment: `0xa41e72bd181f5ea7dac75f1578b5cdb9470f5c739d5f66218f9f800b7131642d`
- charge: agent A -> /api/v1/forecast: `0x6b2dee265416c70dad3f91a396fc0e71ec31cea30df7cae49d26d28c0e313467`
- charge: agent B -> /api/v1/sentiment: `0xcf84fcb68da67b8a39ab92868560f174c62ad1fc998a9a09f854683b3cc2bb7b`
- charge: replay test (first settlement): `0xe861ba3e2abef6ebe18e05b34c48c89587d70413f78cc76106deaeb0bc8fd760`
- revoke root session: `0xc97585169df32be248c78653a0d8bedd1e86ad32c7786cd7cacf47547b20157d`
- withdraw unspent budget: `0x24bd24be01453618feeb96c8fc12ce88b282b1993e151b1d555d7d4e5266525d`
