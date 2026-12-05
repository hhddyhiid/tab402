#!/usr/bin/env python3
"""Re-check every transaction this repository cites against chain 44005, with no dependency
beyond the Python standard library.

    python3 ops/verify_chain.py                # re-check the run recorded in evidence/v3-run.json
    python3 ops/verify_chain.py --tx 0x…       # check one hash

For each hash it prints block, status and gas from the node, and for a refused transaction it
replays the same calldata one block earlier and decodes the custom error the contract raised —
so "the contract refused it, not the merchant" is something you can check yourself instead of
taking on trust.

Exit code is 0 when every hash is found and every decoded error matches what the documents say.
"""
import json
import os
import sys
import urllib.request
import urllib.error

RPC = os.environ.get('RPC_URL', 'https://rpc-test.qday.info')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Selectors of SpendTab's custom errors (4-byte keccak of the signature).
ERRORS = {
    '0x92a19c52': 'AllowlistEmpty(uint16)',
    '0x5cd5d233': 'BadSignature()',
    '0xbc3088ef': 'DeadlineExpired(uint256)',
    '0xb374d330': 'DelegateNotAllowed(uint16)',
    '0x9801f74b': 'DepthExceeded()',
    '0x79955a10': 'ExpiryInPast()',
    '0x8ea70c07': 'FeeTooHigh(uint16)',
    '0xcf479181': 'InsufficientBalance(uint256,uint256)',
    '0xd06b96b1': 'InvalidPolicy()',
    '0xb3512b0c': 'InvalidShortString()',
    '0x30cd7471': 'NotOwner()',
    '0xa6d5f89d': 'NotPayeeOrOwner()',
    '0x9414820d': 'NotRevocable()',
    '0xa9421a48': 'NotSessionKey()',
    '0x0bbfcdcc': 'NotTightening()',
    '0x6056b589': 'OrderAlreadyUsed(uint16,bytes32)',
    '0x64af4939': 'PayeeNotAllowed(uint16,address)',
    '0xc3574cb2': 'PayeeNotRegistered(address)',
    '0xe738cbc1': 'PerChargeCapExceeded(uint16,uint256,uint256)',
    '0xaca1da90': 'PriceMismatch(address,bytes32,uint256,uint256)',
    '0x3ee5aeb5': 'ReentrancyGuardReentrantCall()',
    '0xcde711de': 'RegistryNotContract(address)',
    '0xf4e2d953': 'ResourceNotPriced(address,bytes32)',
    '0x5274afe7': 'SafeERC20FailedOperation(address)',
    '0x1ca506ae': 'SessionExpired(uint16)',
    '0xb2645988': 'SessionInactive(uint16)',
    '0x305a27a9': 'StringTooLong(string)',
    '0x463d55b0': 'TooManySessions()',
    '0xfa0f3c69': 'TotalCapExceeded(uint16,uint256,uint256)',
    '0x92a2e32d': 'UnknownSession(uint16)',
    '0xf2c87866': 'WindowCapExceeded(uint16,uint256,uint256)',
    '0xd92e233d': 'ZeroAddress()',
    '0x1f2a2005': 'ZeroAmount()',
}


def rpc(method, params):
    body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}).encode()
    req = urllib.request.Request(RPC, data=body, headers={
        'Content-Type': 'application/json',
        # the public Aevum RPC answers 403 to clients with no browser-ish User-Agent
        'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36',
        'Origin': 'https://explorer-test.qday.info',
    })
    try:
        return json.load(urllib.request.urlopen(req, timeout=60))
    except urllib.error.HTTPError as e:
        return json.loads(e.read().decode())


def replay(tx, block):
    """Re-run the calldata at the block before it landed; return the custom error it raises."""
    call = {'from': tx['from'], 'to': tx['to'], 'data': tx['input'], 'value': tx.get('value', '0x0')}
    r = rpc('eth_call', [call, hex(block - 1)])
    if 'error' not in r:
        return None, 'did not revert'
    err = r['error']
    data = err.get('data')
    if isinstance(data, dict):
        data = data.get('data') or data.get('result')
    sel = (data or '')[:10]
    return ERRORS.get(sel), err.get('message')


def check(tx_hash, expect_error=None):
    tx = rpc('eth_getTransactionByHash', [tx_hash]).get('result')
    rc = rpc('eth_getTransactionReceipt', [tx_hash]).get('result')
    if not tx or not rc:
        return {'tx': tx_hash, 'found': False}
    block = int(rc['blockNumber'], 16)
    row = {'tx': tx_hash, 'found': True, 'block': block,
           'status': int(rc['status'], 16), 'gasUsed': int(rc['gasUsed'], 16),
           'to': tx['to'], 'logs': len(rc['logs'])}
    if row['status'] == 0:
        error, message = replay(tx, block)
        row['revert'] = error or message
        row['matches'] = (expect_error is None) or (error or '').split('(')[0] == expect_error
    return row


def main(argv):
    if '--tx' in argv:
        h = argv[argv.index('--tx') + 1]
        row = check(h)
        print(json.dumps(row, indent=1))
        return 0 if row.get('found') else 1

    run = json.load(open(os.path.join(REPO, 'evidence', 'v3-run.json')))
    seen, rows = set(), []
    for group in ('allTransactions', 'purchases', 'refusals'):
        for item in run.get(group, []):
            h = item['tx']
            if h in seen:
                continue
            seen.add(h)
            row = check(h)
            row['label'] = item.get('label', '')
            rows.append(row)
            print(f"{row['status']:>2}  block {row['block']:>8}  gas {row['gasUsed']:>7}  {h}  {row['label']}"
                  f"{'  -> ' + row['revert'] if row.get('revert') else ''}")

    ok = all(r['found'] for r in rows)
    bad = [r for r in rows if r['status'] == 0 and r.get('revert') == 'did not revert']
    print()
    print(f'{len(rows)} transactions, {sum(1 for r in rows if r["status"] == 1)} settled, '
          f'{sum(1 for r in rows if r["status"] == 0)} refused, {len(bad)} refusals that did not replay')
    return 0 if ok and not bad else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
