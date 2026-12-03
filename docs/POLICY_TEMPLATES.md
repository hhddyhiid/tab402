# Session policy templates

A tab's safety is only as good as the numbers a person types into `openSession`. Most integrators
start from an example, so the examples should be the ones a careful reviewer would have written:
small per-charge caps, a window that a looping agent cannot exhaust, a lifetime that ends with the
job, and delegation only where the work actually needs it.

The five templates in `policies/` are ordinary JSON — read them, diff them, change them:

| Template | Per charge | Window | Lifetime | Expires | May delegate | For |
| --- | --- | --- | --- | --- | --- | --- |
| `research-agent` | 0.02 | 0.25 / hour | 2.00 | 7 days | yes | an agent reading paid data for a week |
| `research-child` | 0.01 | 0.06 / hour | 0.20 | 2 hours | no | the specialist that agent hires for one task |
| `ci-bot` | 0.005 | 0.10 / day | 0.50 | 30 days | no | a pipeline that pays only when it builds |
| `support-agent` | 0.01 | 0.05 / hour | 0.30 | 24 hours | no | a customer-facing assistant, one day at a time |
| `payroll-batch` | 0.50 | 2.00 / day | 5.00 | 3 days | no | a finance run settling supplier invoices |

All amounts are tUSD8.

## Use them

```bash
# what is shipped, one line each
python3 sdk/tab402_cli.py policy

# what openSession will actually receive, including the resolved expiry
python3 sdk/tab402_cli.py policy-show research-agent --key 0xAgentKey…

# and whether a child would fit under its parent, with the number that does not
python3 sdk/tab402_cli.py policy-show research-child --parent 17 --parent-doc research-agent
```

From Python:

```python
from sdk.tab402_policies import load, open_session_args

doc = load("research-agent")
key, parent, policy, allow = open_session_args(doc, agent_address)   # policy = the ABI tuple
tab.functions.openSession(key, parent, policy, allow).transact(...)
```

`policy-show` prints a plan and signs nothing. Opening a session is an owner (or parent-key)
transaction, and the console in the web app builds the same calldata.

## The one rule a template cannot break

A child session may never be broader than its parent: `perChargeCap ≤`, `windowCap ≤`,
`totalCap ≤`, and `expiresAt ≤`. The contract enforces this at `openSession`, and the template
module checks it before a transaction is built, naming the field that is too big
(`why_not_under`). A child also cannot delegate unless its parent allowed delegation, which is why
`research-child` says `"allowDelegate": false`.

Templates are data, not a policy engine: they do not weaken the contract's checks, they only make
the safe starting point the easy one.
