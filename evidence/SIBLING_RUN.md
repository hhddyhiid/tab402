# The sibling proof — two sub-sessions cannot jointly overdraw their parent

On QDay Aevum (chain 44005), against the same `SpendTab` the judges click. Two sibling
sub-sessions each stay inside their own caps; together they still cannot spend more than the
parent that hired them. The refusal is a **mined transaction with status 0**, raised by the
contract and naming the parent — not a server-side check.

- tab: [`0x64b6549d64De6B51CC75948932135f9C4203E4AD`](https://explorer-test.qday.info/address/0x64b6549d64De6B51CC75948932135f9C4203E4AD)
- parent session **#17** — lifetime budget **0.5 tUSD8**
- sibling A **#18** `0xE2C04086a2688bae81f9f528CD273632362130e9` — settles **0.25**
- sibling B **#19** `0xD4812DBB7E6fEB7D30036b46Fab4e82259AF7a12` — settles **0.2**, then asks for **0.1**
- merchant (relayer): `0x9fc008E16F826Db6dA94671925C4412231277720`

| step | transaction | status |
|---|---|---|
| sibling A settles 0.25 | [`0x930a5d8f4eb306fd…`](https://explorer-test.qday.info/tx/0x930a5d8f4eb306fdd817ea37d9c5170468bcdee4d9b54d15a4647ff5fb463cf8) | 1 |
| sibling B settles 0.2 | [`0x8a49a14abe509dac…`](https://explorer-test.qday.info/tx/0x8a49a14abe509dac097d331e0312f0fd09110727c128f02aef135880f84c8b18) | 1 |
| asks 0.1 → **TotalCapExceeded(17, 100000, 500000)** | [`0xdcd55236ff15a43d…`](https://explorer-test.qday.info/tx/0xdcd55236ff15a43de6cb0ce022c834c1274ab0b86ae188394c1b85bed2fd5c1b) | 0 |

## Why this is the tree claim, not a per-session one

After the two settlements the parent has spent 0.45 of its 0.5. Sibling A still has 0.25 of its own lifetime budget left and sibling B still has 0.3; B's per-charge cap is 0.5, so a 0.1 charge passes every check the contract makes about the sibling. It is refused at the parent, and `previewCharge` names **session #17** — the parent — before anything is signed.

- `previewCharge(#19, merchant, 0.1)` → code **6** (lifetime budget exhausted), failing session **#17**

## Numbers

- tab balance now: 2.25 tUSD8
- settled to the merchant by this proof: 0.45 tUSD8 (two mined charges, 0.25 + 0.2)
- what the siblings can still sign for as a pair: 0.05 tUSD8 (the parent's remainder)
- blocks 4720929 → 4720935 (the refusal is in block 4720934)

## Every step

| step | detail |
|---|---|
| chain | block 4720929, tab balance 2.25 tUSD8 |
| resume | parent #17, siblings #18/#19 were already opened and settled by the earlier attempt |
| sibling A settlement | 0x930a5d8f4eb306fdd817ea37d9c5170468bcdee4d9b54d15a4647ff5fb463cf8 |
| sibling B settlement | 0x8a49a14abe509dac097d331e0312f0fd09110727c128f02aef135880f84c8b18 |
| tree | parent #17, siblings #18 and #19, each with 0.5 of its own |
| refused: sibling B asks 0.1 more with 0.05 of its own budget left | status 0, TotalCapExceeded(17, 100000, 500000) — tx 0xdcd55236ff15a43de6cb0ce022c834c1274ab0b86ae188394c1b85bed2fd5c1b |

Raw record: `evidence/sibling-run.json`.
