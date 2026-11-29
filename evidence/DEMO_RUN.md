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
| A | `/api/v1/market-signal` | settled | 0.25 | 0x3ac62aee3927882ba8ce23dbd699c8e6f553d8ead6574d0e2b5fd81972779022 |
| A | `/api/v1/sentiment` | settled | 0.2 | 0x93124c46618c985806515c26dfeb31f1ce5612a98af9ab39d0f347da23a7d78c |
| A | `/api/v1/forecast` | settled | 0.35 | 0x7e5a182d0c40c3867cb8ee070c1e403b8415da81dce45078b88c7f61c8211209 |
| B | `/api/v1/sentiment` | settled | 0.2 | 0x669e34b0884958fde5ef46c53af8f097a79b293628cd35a2ab5d33239b1d8ab5 |
| B | `/api/v1/market-signal` | refused | - | amount above the per-charge cap (session 2) |
| A | `/api/v1/market-signal` | settled + replayed | - | first 200 / replay 200 |
| A | `/api/v1/forecast` | refused | - | window budget exhausted (session 1) |
| A | `/api/v1/sentiment` | refused | - | session revoked (inactive) (session 1) |

## Sessions

- session 1 (key `0x70997970C51812dc3A010C7d01b50e0d17dc79C8`): per-charge 0.5, window 1.25/1.5, lifetime 1.25/2, active=False
- session 2 (key `0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC`): per-charge 0.2, window 0.2/0.4, lifetime 0.2/0.4, active=True

## Charges recorded on chain

- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x9bbb6257977e39a3…` tx `0x3ac62aee3927882ba8ce23dbd699c8e6f553d8ead6574d0e2b5fd81972779022`
- session 1: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x6583cb92ef9b976f…` tx `0x93124c46618c985806515c26dfeb31f1ce5612a98af9ab39d0f347da23a7d78c`
- session 1: 0.35 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x76a055ecc85dac14…` tx `0x7e5a182d0c40c3867cb8ee070c1e403b8415da81dce45078b88c7f61c8211209`
- session 2: 0.2 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x1abe2c2e78ee27c7…` tx `0x669e34b0884958fde5ef46c53af8f097a79b293628cd35a2ab5d33239b1d8ab5`
- session 1: 0.25 tUSD8 -> `0x90F79bf6EB2c4f870365E785982E1f101E93b906` order `0x4cbfeb51f15bc4dc…` tx `0x2f3b72d0cc2d4751281a248ab74867524ce7bf965ca838479bbd63422ce98655`

## Transactions

- fund owner with real tUSD8 on the fork: `0x2f6fb1b1fb5eab4f0a4897afe472482b9d3805bc04ce4d0dd2c342c0eca56775`
- create Tab (CREATE2): `0x9dd18a6bdad68848b2d4fd8795f9d448c7ea0ef73e87c41526499f3403d01376`
- approve tUSD8: `0xa079246097084157ea0d1b357be4b59752d9e1b35c19578ec39279b5281213e4`
- deposit 3 tUSD8 into the tab: `0x8ed28c1cb6ea84ed179c2e74f0c681b41cb47886cb335be16fdae7125a4a281c`
- open root session for agent A: `0x1e1cf536ff462d95bfb2ff4c38a1e20ce1e6cdfc99a9fadfa195de30d703191a`
- agent A delegates a sub-session to agent B: `0x95e0730b48c1997cd46e87b4b3c1d140a688c341fec46ba4402c7362a0642314`
- charge: agent A -> /api/v1/market-signal: `0x3ac62aee3927882ba8ce23dbd699c8e6f553d8ead6574d0e2b5fd81972779022`
- charge: agent A -> /api/v1/sentiment: `0x93124c46618c985806515c26dfeb31f1ce5612a98af9ab39d0f347da23a7d78c`
- charge: agent A -> /api/v1/forecast: `0x7e5a182d0c40c3867cb8ee070c1e403b8415da81dce45078b88c7f61c8211209`
- charge: agent B -> /api/v1/sentiment: `0x669e34b0884958fde5ef46c53af8f097a79b293628cd35a2ab5d33239b1d8ab5`
- charge: replay test (first settlement): `0x2f3b72d0cc2d4751281a248ab74867524ce7bf965ca838479bbd63422ce98655`
- revoke root session: `0xc97585169df32be248c78653a0d8bedd1e86ad32c7786cd7cacf47547b20157d`
- withdraw unspent budget: `0x24bd24be01453618feeb96c8fc12ce88b282b1993e151b1d555d7d4e5266525d`
