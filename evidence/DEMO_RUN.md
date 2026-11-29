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
| A | `/api/v1/market-signal` | settled | 0.25 | 0xfbd3b8e00966f7d07d3d8de969373e142c3bb2ac85f544630bb2a3a8f83c1c2a |
| A | `/api/v1/sentiment` | settled | 0.2 | 0x2f7a74ca70e0d43453045fb3aef299641667250c1331397646e9c8117d50283c |
| A | `/api/v1/forecast` | settled | 0.35 | 0x061f8f430c006d93a9d3f22665547ba98745432630340321ec53843acd354eb1 |
| B | `/api/v1/sentiment` | settled | 0.2 | 0x98ceea7a0fd59265ceb61ba13118623743e7ff2dffb569c79c8ca0d471493513 |
| B | `/api/v1/market-signal` | refused | - | amount above the per-charge cap (session 2) |
| A | `/api/v1/market-signal` | settled + replayed | - | first 200 / replay 200 |
| A | `/api/v1/forecast` | refused | - | window budget exhausted (session 1) |
| A | `/api/v1/sentiment` | refused | - | session revoked (inactive) (session 1) |

## Sessions

- session 1 (key `0x70997970C51812dc3A010C7d01b50e0d17dc79C8`): per-charge 0.5, window 1.25/1.5, lifetime 1.25/2, active=False
- session 2 (key `0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC`): per-charge 0.2, window 0.2/0.4, lifetime 0.2/0.4, active=True

## Charges recorded on chain

- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x899c9d94359e5f0d…` tx `0xfbd3b8e00966f7d07d3d8de969373e142c3bb2ac85f544630bb2a3a8f83c1c2a`
- session 1: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x06ecff8ccd6b945e…` tx `0x2f7a74ca70e0d43453045fb3aef299641667250c1331397646e9c8117d50283c`
- session 1: 0.35 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x27113190de27a11c…` tx `0x061f8f430c006d93a9d3f22665547ba98745432630340321ec53843acd354eb1`
- session 2: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x9c766a88d0c09794…` tx `0x98ceea7a0fd59265ceb61ba13118623743e7ff2dffb569c79c8ca0d471493513`
- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x82cf99d8b3ec236d…` tx `0xefe848748b15cb35750177c9a5fb8b97031ce5a44ed9b2427081955946ad6b5e`

## Transactions

- fund owner with real tUSD8 on the fork: `0x2f6fb1b1fb5eab4f0a4897afe472482b9d3805bc04ce4d0dd2c342c0eca56775`
- create Tab (CREATE2): `0x9dd18a6bdad68848b2d4fd8795f9d448c7ea0ef73e87c41526499f3403d01376`
- approve tUSD8: `0xa079246097084157ea0d1b357be4b59752d9e1b35c19578ec39279b5281213e4`
- deposit 3 tUSD8 into the tab: `0x8ed28c1cb6ea84ed179c2e74f0c681b41cb47886cb335be16fdae7125a4a281c`
- open root session for agent A: `0x8894d5fdd5b3cad675973f99a2457b589fb7fd3071d190c444f509bea094dd49`
- agent A delegates a sub-session to agent B: `0x507c1448a6773efe4f09e78c6f93ffaaa3a633937c7ff50239e80af52e86c1e4`
- charge: agent A -> /api/v1/market-signal: `0xfbd3b8e00966f7d07d3d8de969373e142c3bb2ac85f544630bb2a3a8f83c1c2a`
- charge: agent A -> /api/v1/sentiment: `0x2f7a74ca70e0d43453045fb3aef299641667250c1331397646e9c8117d50283c`
- charge: agent A -> /api/v1/forecast: `0x061f8f430c006d93a9d3f22665547ba98745432630340321ec53843acd354eb1`
- charge: agent B -> /api/v1/sentiment: `0x98ceea7a0fd59265ceb61ba13118623743e7ff2dffb569c79c8ca0d471493513`
- charge: replay test (first settlement): `0xefe848748b15cb35750177c9a5fb8b97031ce5a44ed9b2427081955946ad6b5e`
- revoke root session: `0xc97585169df32be248c78653a0d8bedd1e86ad32c7786cd7cacf47547b20157d`
- withdraw unspent budget: `0x24bd24be01453618feeb96c8fc12ce88b282b1993e151b1d555d7d4e5266525d`
