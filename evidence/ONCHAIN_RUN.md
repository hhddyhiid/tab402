# Tab402 - live run on QDay Aevum testnet (chain 44005)

- explorer: https://explorer-test.qday.info
- tab: [`0x64b6549d64De6B51CC75948932135f9C4203E4AD`](https://explorer-test.qday.info/address/0x64b6549d64De6B51CC75948932135f9C4203E4AD)
- factory: `0xecC6c2Bfcc589F8F8Dc2dcF1BDE90e796845f446`
- tUSD8: `0x456569838f1d43009A91ebA4263147Afd7233483`
- owner: `0xA903d243889f868D39b8C57dE309355F95ee9F11`  agent A: `0x32926aBB5bbbbFeCFEdb2b49f7D9AC302378849D` (session 1)  agent B: `0xE2C04086a2688bae81f9f528CD273632362130e9` (session 2, delegated)
- merchant: `0x9fc008E16F826Db6dA94671925C4412231277720`
- deposit: 3 tUSD8; tab balance at the end: 1.25 tUSD8
- token balance at the end: merchant 1.4625 tUSD8, owner 1.5 tUSD8

## Agent purchases

| agent | resource | result | amount | tx / reason |
|---|---|---|---|---|
| A | `/api/v1/market-signal` | settled | 0.25 | [0x26481b4d0035c295…](https://explorer-test.qday.info/tx/0x26481b4d0035c2958e80a7c3b53ad3b34e8bb64ec889eef467a53aa4f574473f) |
| A | `/api/v1/sentiment` | settled | 0.2 | [0xcd19bf051590e6cc…](https://explorer-test.qday.info/tx/0xcd19bf051590e6cca27941e3e03c4f82427dbddb2e60943f48b31ff1ab010f26) |
| A | `/api/v1/forecast` | settled | 0.35 | [0xd224267e7d807974…](https://explorer-test.qday.info/tx/0xd224267e7d80797482564c0846fff9efbf9227f29b12bfb510a251d7521947a9) |
| B | `/api/v1/sentiment` | settled | 0.2 | [0xb1d3b5fdd30edf4c…](https://explorer-test.qday.info/tx/0xb1d3b5fdd30edf4c0bdc384485e2d626207db2b36fc18d0c2b7a24cec40835af) |
| B | `/api/v1/market-signal` | refused | - | amount above the per-charge cap (session 3) |
| A | `/api/v1/market-signal` | settled | 0.25 | [0x7c3381b8f2633b37…](https://explorer-test.qday.info/tx/0x7c3381b8f2633b37e765475b1b634c7363a379e1fd06820cfcd1170645d01464) |
| A | `/api/v1/forecast` | refused | - | window budget exhausted (session 1) |
| A | `/api/v1/sentiment` | refused | - | session revoked (inactive) (session 1) |

## Sessions

- session 1 (`0x32926aBB5bbbbFeCFEdb2b49f7D9AC302378849D`): per-charge 0.5, window 1.25/1.5, lifetime 1.25/5, active=False
- session 3 (`0xE2C04086a2688bae81f9f528CD273632362130e9`): per-charge 0.2, window 0.2/0.6, lifetime 0.2/1.2, active=True

## Facilitator fee (v2)

- rate: 3% of every settled charge, paid to `0xdF84dAFd7a574472223Efd84C2D64B0c0be83e28` in the same transaction
- this run: gross 1.25 tUSD8, fee 0.0375 tUSD8, merchant net 1.2125 tUSD8
- fee collector balance: 0.0375 tUSD8 (equal to the fees charged)

## Payee identity gate (v2)

- registry: [`0xc662A004c9AaaE0cb6a0Aaea1f0e70f0201df65D`](https://explorer-test.qday.info/address/0xc662A004c9AaaE0cb6a0Aaea1f0e70f0201df65D)
- merchant registered: True; agent A's own address registered: False
- `preview` for an unregistered payee: code 11 (payee not registered)
- a correctly signed charge to that unregistered payee: refused by the contract (yes)
  - node answer: `('0xc3574cb200000000000000000000000032926abb5bbbbfecfedb2b49f7d9ac302378849d', '0xc3574cb200000000000000000000000032926abb5bbbbfecfedb2b49f7d9ac302378849d')`

## On-chain receipt per charge (v2 `receiptOf`)

| session | gross | fee | merchant net | receipt matches the event | tx |
|---|---|---|---|---|---|
| 1 | 0.25 | 0.0075 | 0.2425 | yes | [0x26481b4d0035c295…](https://explorer-test.qday.info/tx/0x26481b4d0035c2958e80a7c3b53ad3b34e8bb64ec889eef467a53aa4f574473f) |
| 1 | 0.2 | 0.006 | 0.194 | yes | [0xcd19bf051590e6cc…](https://explorer-test.qday.info/tx/0xcd19bf051590e6cca27941e3e03c4f82427dbddb2e60943f48b31ff1ab010f26) |
| 1 | 0.35 | 0.0105 | 0.3395 | yes | [0xd224267e7d807974…](https://explorer-test.qday.info/tx/0xd224267e7d80797482564c0846fff9efbf9227f29b12bfb510a251d7521947a9) |
| 3 | 0.2 | 0.006 | 0.194 | yes | [0xb1d3b5fdd30edf4c…](https://explorer-test.qday.info/tx/0xb1d3b5fdd30edf4c0bdc384485e2d626207db2b36fc18d0c2b7a24cec40835af) |
| 1 | 0.25 | 0.0075 | 0.2425 | yes | [0x7c3381b8f2633b37…](https://explorer-test.qday.info/tx/0x7c3381b8f2633b37e765475b1b634c7363a379e1fd06820cfcd1170645d01464) |

## On-chain receipts (Charged events)

- session 1: 0.25 tUSD8 -> `0x9fc008E16F826Db6dA94671925C4412231277720` order `0x3305c3a77ed2bde4f52d7897d32fdc43e078158cef7c66b8afd9819a83b0ee7e` [0x26481b4d0035c295…](https://explorer-test.qday.info/tx/0x26481b4d0035c2958e80a7c3b53ad3b34e8bb64ec889eef467a53aa4f574473f)
- session 1: 0.2 tUSD8 -> `0x9fc008E16F826Db6dA94671925C4412231277720` order `0x9ffe552442907458307e30039a6a600292c051be387da5776f58610027bb93c0` [0xcd19bf051590e6cc…](https://explorer-test.qday.info/tx/0xcd19bf051590e6cca27941e3e03c4f82427dbddb2e60943f48b31ff1ab010f26)
- session 1: 0.35 tUSD8 -> `0x9fc008E16F826Db6dA94671925C4412231277720` order `0xf4eb2db5a310a9c208360618df86996e628177a8cb201329f760cdad9fe1ece5` [0xd224267e7d807974…](https://explorer-test.qday.info/tx/0xd224267e7d80797482564c0846fff9efbf9227f29b12bfb510a251d7521947a9)
- session 3: 0.2 tUSD8 -> `0x9fc008E16F826Db6dA94671925C4412231277720` order `0xa1c952ce6cf90ea82eaae5bbd9d8b39ba9d02224bb227f9ef38ff55693de8ed5` [0xb1d3b5fdd30edf4c…](https://explorer-test.qday.info/tx/0xb1d3b5fdd30edf4c0bdc384485e2d626207db2b36fc18d0c2b7a24cec40835af)
- session 1: 0.25 tUSD8 -> `0x9fc008E16F826Db6dA94671925C4412231277720` order `0xfc875c7e082af920e7db46c1426644446824c6cc38e469c003d36a1b896f5d87` [0x7c3381b8f2633b37…](https://explorer-test.qday.info/tx/0x7c3381b8f2633b37e765475b1b634c7363a379e1fd06820cfcd1170645d01464)

## All transactions

- charge: agent A -> /api/v1/market-signal: [0x26481b4d0035c2958e80a7c3b53ad3b34e8bb64ec889eef467a53aa4f574473f](https://explorer-test.qday.info/tx/0x26481b4d0035c2958e80a7c3b53ad3b34e8bb64ec889eef467a53aa4f574473f)
- charge: agent A -> /api/v1/sentiment: [0xcd19bf051590e6cca27941e3e03c4f82427dbddb2e60943f48b31ff1ab010f26](https://explorer-test.qday.info/tx/0xcd19bf051590e6cca27941e3e03c4f82427dbddb2e60943f48b31ff1ab010f26)
- charge: agent A -> /api/v1/forecast: [0xd224267e7d80797482564c0846fff9efbf9227f29b12bfb510a251d7521947a9](https://explorer-test.qday.info/tx/0xd224267e7d80797482564c0846fff9efbf9227f29b12bfb510a251d7521947a9)
- charge: agent B -> /api/v1/sentiment: [0xb1d3b5fdd30edf4c0bdc384485e2d626207db2b36fc18d0c2b7a24cec40835af](https://explorer-test.qday.info/tx/0xb1d3b5fdd30edf4c0bdc384485e2d626207db2b36fc18d0c2b7a24cec40835af)
- charge: replay test (first settlement): [0x7c3381b8f2633b37e765475b1b634c7363a379e1fd06820cfcd1170645d01464](https://explorer-test.qday.info/tx/0x7c3381b8f2633b37e765475b1b634c7363a379e1fd06820cfcd1170645d01464)
- owner revokes the root session: [0xe73e0e4fd3646f12039f69da2d2892ff39b5e99312b7d8f968b71944aede5f0b](https://explorer-test.qday.info/tx/0xe73e0e4fd3646f12039f69da2d2892ff39b5e99312b7d8f968b71944aede5f0b)
- owner withdraws 0.5 tUSD8 of unspent budget: [0xd1959e0422c8ccade25b0262a261d3319e16d75acbc9538a5d64666becee493f](https://explorer-test.qday.info/tx/0xd1959e0422c8ccade25b0262a261d3319e16d75acbc9538a5d64666becee493f)
