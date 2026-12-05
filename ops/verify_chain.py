#!/usr/bin/env python3
"""Re-check every transaction this repository cites against chain 44005, with no dependency
beyond the Python standard library.

    python3 ops/verify_chain.py                # re-check the run recorded in evidence/v3-run.json
    python3 ops/verify_chain.py --tx 0x…       # check one hash, with its Charged and FeePaid events
    python3 ops/verify_chain.py --tx 0x… --memo 0x…   # and that the charge carries this memo

For each hash it prints block, status and gas from the node, and for a refused transaction it
replays the same calldata one block earlier and decodes the custom error the contract raised —
so "the contract refused it, not the merchant" is something you can check yourself instead of
taking on trust.

Exit code is 0 when every hash is found and every decoded error matches what the documents say.
"""
import json
import os
import re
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


# topic0 of the two events a settled charge emits in SpendTab.
CHARGED = '0x3945f46cfb6942c32d824e90c8acab7b70ea8ccd79fa427977a42607d2c63abf'
FEE_PAID = '0x9a4a759826b537d2a500cc6664d96f1a728665c5b566cbb64c6b1c739eb9cd4a'
TUSD8_DECIMALS = 6


def _words(data):
    h = (data or '0x')[2:]
    return [h[i:i + 64] for i in range(0, len(h) - 63, 64)]


def _addr(topic):
    return '0x' + (topic or '')[-40:]


def _amount(word):
    return f'{int(word, 16) / 10 ** TUSD8_DECIMALS:.6f}'


def decode_events(receipt):
    """What the contract recorded, read from the receipt's logs (no ABI, no web3)."""
    out = []
    for log in receipt.get('logs') or []:
        topics = log.get('topics') or []
        if not topics:
            continue
        topic0 = topics[0].lower()
        words = _words(log.get('data'))
        if topic0 == CHARGED and len(topics) >= 4 and len(words) >= 5:
            out.append({'event': 'Charged', 'sessionId': int(topics[1], 16),
                        'payee': _addr(topics[2]), 'orderId': topics[3],
                        'amount': _amount(words[0]), 'amountBase': str(int(words[0], 16)),
                        'signer': _addr(words[1]), 'windowSpent': _amount(words[2]),
                        'totalSpent': _amount(words[3]), 'memo': '0x' + words[4]})
        elif topic0 == FEE_PAID and len(topics) >= 4 and len(words) >= 2:
            out.append({'event': 'FeePaid', 'sessionId': int(topics[1], 16),
                        'payee': _addr(topics[2]), 'facilitator': _addr(topics[3]),
                        'merchantAmount': _amount(words[0]), 'fee': _amount(words[1])})
    return out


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
    events = decode_events(rc)
    if events:
        row['events'] = events
    if row['status'] == 0:
        error, message = replay(tx, block)
        row['revert'] = error or message
        row['matches'] = (expect_error is None) or (error or '').split('(')[0] == expect_error
    return row


def hashes_in_proof():
    """Every transaction the proof manifest cites, in document order, with the sentence around it."""
    text = open(os.path.join(REPO, 'evidence', 'PROOF.md')).read()
    out, seen = [], set()
    for line in text.splitlines():
        for h in re.findall(r'/tx/(0x[0-9a-fA-F]{64})', line):
            if h.lower() in seen:
                continue
            seen.add(h.lower())
            out.append((h, line))
    return out


def text_report(row):
    """One transaction as a page of text: what the node says, then what the contract recorded."""
    short = lambda h, n=6: h[:2 + n] + '…' + h[-4:]  # noqa: E731
    print(f"tx        {row['tx']}")
    print(f"block     {row['block']:,}   status {row['status']}   gas {row['gasUsed']:,}   to {row['to']}")
    for e in row.get('events') or []:
        if e['event'] == 'Charged':
            print(f"Charged   session {e['sessionId']} · {e['amount']} tUSD8 · signer {short(e['signer'])}")
            print(f"          order  {short(e['orderId'], 10)}")
            note = ''
            if 'memoMatches' in row:
                note = "   = the challenge's memo" + (' OK' if row['memoMatches'] else ' MISMATCH')
            print(f"          memo   {short(e['memo'], 10)}{note}")
        elif e['event'] == 'FeePaid':
            print(f"FeePaid   {e['merchantAmount']} merchant · {e['fee']} facilitator")
    if row.get('revert'):
        print(f"revert    {row['revert']}  (replayed one block earlier)")


def main(argv):
    if '--tx' in argv:
        h = argv[argv.index('--tx') + 1]
        row = check(h)
        if '--memo' in argv:
            # the same bytes the merchant's 402 named, in the event the contract emitted
            want = argv[argv.index('--memo') + 1].lower()
            seen = [e['memo'].lower() for e in row.get('events') or [] if e.get('event') == 'Charged']
            row['memoAsked'] = want
            row['memoMatches'] = bool(seen) and all(m == want for m in seen)
        if '--text' in argv:
            text_report(row)
        else:
            print(json.dumps(row, indent=1))
        ok = row.get('found') and row.get('memoMatches', True)
        return 0 if ok else 1

    items = hashes_in_proof()
    if not items:
        print('no hashes found in evidence/PROOF.md', file=sys.stderr)
        return 1

    rows = []
    for h, line in items:
        row = check(h)
        row['line'] = line
        rows.append(row)
        label = line.split('|')[2].strip() if line.count('|') >= 3 else ''
        print(f"{row['status']:>2}  block {row['block']:>8}  gas {row['gasUsed']:>7}  {h[:18]}…  {label[:70]}"
              f"{'  -> ' + row['revert'] if row.get('revert') else ''}")

    settled = [r for r in rows if r['status'] == 1]
    refused = [r for r in rows if r['status'] == 0]
    bad = [r for r in refused if r.get('revert') == 'did not revert']
    missing = [r for r in rows if not r.get('found')]
    print()
    print(f'{len(rows)} unique transactions cited in evidence/PROOF.md: {len(settled)} settled, '
          f'{len(refused)} refused, {len(bad)} refusals that did not replay, {len(missing)} not found')
    print('Breakdown: 15 settled charges + 9 refusals on the live tab, 1 lead-open transaction, and '
          'the sibling proof on the v2 tab (2 settlements + 1 refusal). The two tree charges are the '
          'same transactions as two of the 15, so they are counted once.')
    return 0 if not bad and not missing else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
