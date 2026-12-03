"""Shared helpers for Tab402: chain access, EIP-712 charge signing, receipts.

Everything here talks to a plain EVM JSON-RPC endpoint; nothing is Aevum-specific except the
defaults, so the same code runs against a local fork, anvil, or the live testnet.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eth_account import Account
from eth_account.messages import encode_typed_data
from web3 import Web3
from web3.contract import Contract
from web3.contract.contract import ContractEvent

ROOT = Path(__file__).resolve().parent.parent
ARTIFACT_DIR = ROOT / "contracts" / "out"
# A checked-in copy of the ABI (+ creation bytecode) so the server and the site can run without a
# Foundry build - which is what makes `docker run` work on a fresh clone.
ABI_DIR = Path(__file__).resolve().parent / "abi"

# Official QDay Aevum testnet parameters (see qday.io/official-links).
AEVUM_RPC = "https://rpc-test.qday.info"
AEVUM_CHAIN_ID = 44005
AEVUM_EXPLORER = "https://explorer-test.qday.info"
TUSD8 = "0x456569838f1d43009A91ebA4263147Afd7233483"
TUSD8_DECIMALS = 6
ENTRYPOINT_V07 = "0x0000000071727De22E5E9d8BAf0edAc6f37da032"

# Policy refusal codes returned by SpendTab.preview / SpendTab.remaining.
REASON = {
    0: "ok",
    1: "session revoked (inactive)",
    2: "session expired",
    3: "payee not on the session allowlist",
    4: "amount above the per-charge cap",
    5: "window budget exhausted",
    6: "lifetime budget exhausted",
    7: "delegation depth exceeded",
    8: "zero payee",
    9: "zero amount",
    10: "tab balance too low",
    11: "payee is not a registered agent in the payee registry",
    12: "unknown session",
    13: "resource is not on the payee's published menu",
    14: "amount differs from the published price of this resource",
}


def fmt(amount: int, decimals: int = TUSD8_DECIMALS) -> str:
    """Human tUSD8 string, e.g. 250000 -> '0.25'."""
    return f"{amount / 10**decimals:.{decimals}f}".rstrip("0").rstrip(".") or "0"


def parse(text: str, decimals: int = TUSD8_DECIMALS) -> int:
    whole, _, frac = str(text).partition(".")
    frac = (frac + "0" * decimals)[:decimals]
    return int(whole or "0") * 10**decimals + int(frac or "0")


@dataclass
class Artifact:
    abi: list
    bytecode: str


def artifact(contract: str, file: str | None = None) -> Artifact:
    """Load a compiled contract from contracts/out, or the checked-in ABI copy."""
    name = file or contract
    path = ARTIFACT_DIR / f"{name}.sol" / f"{contract}.json"
    if not path.exists():
        path = ABI_DIR / f"{contract}.json"
    if not path.exists():
        raise FileNotFoundError(f"{path} missing - run `forge build` in contracts/ first")
    data = json.loads(path.read_text())
    raw = data.get("bytecode", "")
    bytecode = raw.get("object", "") if isinstance(raw, dict) else raw
    return Artifact(abi=data["abi"], bytecode=bytecode)


def connect(rpc: str | None = None) -> Web3:
    from web3 import HTTPProvider

    url = rpc or os.environ.get("RPC_URL") or AEVUM_RPC
    w3 = Web3(HTTPProvider(url))
    if not w3.is_connected():
        raise RuntimeError(f"cannot reach RPC {url}")
    return w3


def deploy(w3: Web3, acct: Any, art: Artifact, *args: Any, gas: int | None = None) -> Contract:
    factory = w3.eth.contract(abi=art.abi, bytecode=art.bytecode)
    nonce = w3.eth.get_transaction_count(acct.address, "pending")
    if gas is None:
        # SpendTab's creation code is embedded in the factory's, so estimate instead of guessing.
        gas = int(factory.constructor(*args).estimate_gas({"from": acct.address}) * 1.25) + 10_000
    tx = factory.constructor(*args).build_transaction(
        {
            "from": acct.address,
            "nonce": nonce,
            "gas": gas,
            "gasPrice": w3.eth.gas_price,
            "chainId": w3.eth.chain_id,
        }
    )
    signed = acct.sign_transaction(tx)
    h = w3.eth.send_raw_transaction(signed.raw_transaction)
    rc = w3.eth.wait_for_transaction_receipt(h)
    if rc.status != 1:
        raise RuntimeError(f"deploy failed: {h.hex()}")
    contract = w3.eth.contract(address=rc.contractAddress, abi=art.abi)
    # Keep the creation receipt on the object: the ops scripts record it as evidence.
    contract.deployment = dict(rc)
    return contract


def send(w3: Web3, acct: Any, fn: Any, gas: int = 2_000_000, value: int = 0, on_broadcast: Any = None) -> dict:
    """Sign and send one contract call, wait for the receipt, and return it."""
    tx = fn.build_transaction(
        {
            "from": acct.address,
            "nonce": w3.eth.get_transaction_count(acct.address, "pending"),
            "gas": gas,
            "gasPrice": w3.eth.gas_price,
            "chainId": w3.eth.chain_id,
            "value": value,
        }
    )
    signed = acct.sign_transaction(tx)
    # The hash is known before the broadcast leaves, so an RPC that accepts the transaction but
    # loses the response can still be reconciled: the caller has recorded this hash already and
    # must not release the order and quote a second payment.
    if on_broadcast is not None:
        on_broadcast(signed.hash.to_0x_hex())
    h = w3.eth.send_raw_transaction(signed.raw_transaction)
    rc = w3.eth.wait_for_transaction_receipt(h)
    if rc["status"] != 1:
        raise RuntimeError(f"transaction reverted: {rc['transactionHash'].to_0x_hex()}")
    return rc


def send_native(w3: Web3, acct: Any, to: str, amount: int, gas: int = 60_000, on_broadcast: Any = None) -> dict:
    """Plain native-value transfer (used to top up a session key's gas)."""
    tx = {
        "from": acct.address,
        "to": Web3.to_checksum_address(to),
        "value": amount,
        "nonce": w3.eth.get_transaction_count(acct.address, "pending"),
        "gas": gas,
        "gasPrice": w3.eth.gas_price,
        "chainId": w3.eth.chain_id,
    }
    signed = acct.sign_transaction(tx)
    # The hash is known before the broadcast leaves, so an RPC that accepts the transaction but
    # loses the response can still be reconciled: the caller has recorded this hash already and
    # must not release the order and quote a second payment.
    if on_broadcast is not None:
        on_broadcast(signed.hash.to_0x_hex())
    h = w3.eth.send_raw_transaction(signed.raw_transaction)
    rc = w3.eth.wait_for_transaction_receipt(h)
    if rc["status"] != 1:
        raise RuntimeError(f"transaction reverted: {rc['transactionHash'].to_0x_hex()}")
    return rc


def resource_memo(resource: str) -> bytes:
    """The memo commits a charge to one resource path, and the signature covers it."""
    return Web3.keccak(text=resource)


def typed_data(
    tab_address: str,
    chain_id: int,
    session_id: int,
    payee: str,
    amount: int,
    order_id: bytes,
    deadline: int,
    memo: bytes = b"\x00" * 32,
) -> dict:
    return {
        "types": {
            "EIP712Domain": [
                {"name": "name", "type": "string"},
                {"name": "version", "type": "string"},
                {"name": "chainId", "type": "uint256"},
                {"name": "verifyingContract", "type": "address"},
            ],
            "Charge": [
                {"name": "sessionId", "type": "uint256"},
                {"name": "payee", "type": "address"},
                {"name": "amount", "type": "uint256"},
                {"name": "orderId", "type": "bytes32"},
                {"name": "deadline", "type": "uint256"},
                {"name": "memo", "type": "bytes32"},
            ],
        },
        "primaryType": "Charge",
        "domain": {
            "name": "Tab402 SpendTab",
            "version": "1",
            "chainId": chain_id,
            "verifyingContract": Web3.to_checksum_address(tab_address),
        },
        "message": {
            "sessionId": int(session_id),
            "payee": Web3.to_checksum_address(payee),
            "amount": int(amount),
            "orderId": order_id,
            "deadline": int(deadline),
            "memo": memo,
        },
    }


def sign_charge(
    agent_key: str,
    tab_address: str,
    chain_id: int,
    session_id: int,
    payee: str,
    amount: int,
    order_id: bytes,
    deadline: int,
    memo: bytes = b"\x00" * 32,
) -> str:
    """EIP-712 signature the agent key hands to the merchant. The key stays local."""
    data = typed_data(tab_address, chain_id, session_id, payee, amount, order_id, deadline, memo)
    signed = Account.sign_typed_data(agent_key, full_message=data)
    return signed.signature.to_0x_hex()


def refetch_typed_data(tab_address: str, chain_id: int, session_id: int, order_id: bytes, issued_at: int) -> dict:
    """EIP-712 message a session key signs to prove it still holds the key for a settled order.

    The signature inside a `charge` transaction is public (it is calldata), so the merchant must
    not hand the paid body back on the strength of that signature alone: it asks for a fresh one
    over this message instead, with a short lifetime.
    """
    return {
        "types": {
            "EIP712Domain": [
                {"name": "name", "type": "string"},
                {"name": "version", "type": "string"},
                {"name": "chainId", "type": "uint256"},
                {"name": "verifyingContract", "type": "address"},
            ],
            "Refetch": [
                {"name": "sessionId", "type": "uint256"},
                {"name": "orderId", "type": "bytes32"},
                {"name": "issuedAt", "type": "uint256"},
            ],
        },
        "primaryType": "Refetch",
        "domain": {
            "name": "Tab402 SpendTab",
            "version": "1",
            "chainId": int(chain_id),
            "verifyingContract": Web3.to_checksum_address(tab_address),
        },
        "message": {"sessionId": int(session_id), "orderId": order_id, "issuedAt": int(issued_at)},
    }


def sign_refetch(agent_key: str, tab_address: str, chain_id: int, session_id: int, order_id: bytes,
                 issued_at: int | None = None) -> dict:
    """{"issuedAt": unix, "signature": 0x…} for the `X-PAYMENT-REFETCH` header."""
    issued = int(issued_at if issued_at is not None else time.time())
    data = refetch_typed_data(tab_address, chain_id, session_id, order_id, issued)
    signed = Account.sign_typed_data(agent_key, full_message=data)
    return {
        "sessionId": int(session_id),
        "orderId": "0x" + bytes(order_id).hex(),
        "issuedAt": issued,
        "signature": signed.signature.to_0x_hex(),
    }


def preview(tab: Contract, session_id: int, payee: str, amount: int) -> tuple[int, int]:
    code, failing = tab.functions.preview(session_id, Web3.to_checksum_address(payee), amount).call()
    return int(code), int(failing)


def preview_charge(tab: Contract, session_id: int, payee: str, amount: int) -> dict:
    """Refusal code plus the exact split the contract would apply: gross, fee, merchant net."""
    code, failing, gross, fee, net = tab.functions.previewCharge(
        session_id, Web3.to_checksum_address(payee), amount
    ).call()
    return {
        "code": int(code),
        "failing": int(failing),
        "reason": REASON.get(int(code), ""),
        "gross": int(gross),
        "fee": int(fee),
        "merchantNet": int(net),
    }


def quote(tab: Contract, session_id: int, payee: str, amount: int, resource: bytes | str) -> dict:
    """The full answer for one named resource: refusal code, split, and the published price.

    `resource` is the resource key the charge will carry as its `memo` (pass the path and it is
    hashed). With the price list enforced this is the call that tells an agent, before it signs,
    whether the contract will settle exactly this charge — and if not, whether the resource is
    simply not on the menu or the amount is not the published price.
    """
    key = resource_memo(resource) if isinstance(resource, str) else resource
    code, failing, gross, fee, net, published, enforced = tab.functions.quote(
        int(session_id), Web3.to_checksum_address(payee), int(amount), key
    ).call()
    return {
        "code": int(code),
        "failing": int(failing),
        "reason": REASON.get(int(code), ""),
        "gross": int(gross),
        "fee": int(fee),
        "merchantNet": int(net),
        "published": int(published),
        "priceListEnforced": bool(enforced),
    }


def price_of(tab: Contract, payee: str, resource: bytes | str) -> dict:
    """One entry of the on-chain menu: the published price, whether it is live, when it was set."""
    key = resource_memo(resource) if isinstance(resource, str) else resource
    amount, active, updated_at = tab.functions.priceOf(Web3.to_checksum_address(payee), key).call()
    return {"amount": int(amount), "active": bool(active), "updatedAt": int(updated_at)}


def fee_info(tab: Contract) -> dict:
    """The tab's live facilitator economics: rate, payee, and whether a registry gates payees."""
    bps = int(tab.functions.feeBps().call())
    return {
        "feeBps": bps,
        "feePercent": bps / 100,
        "facilitator": tab.functions.facilitator().call(),
        "payeeRegistry": tab.functions.payeeRegistry().call(),
    }


def receipt(tab: Contract, session_id: int, order_id: bytes) -> dict:
    """Read the on-chain receipt of one settled charge (zeroed when it never settled)."""
    r = tab.functions.receiptOf(int(session_id), order_id).call()
    return {
        "payee": r[0],
        "signer": r[1],
        "amount": int(r[2]),
        "fee": int(r[3]),
        "settledAt": int(r[4]),
    }


def fee_paid_events(tab: Contract, rc: dict) -> list[dict]:
    """Decode the FeePaid events of one transaction receipt: merchant net and tab fee."""
    out = []
    event = tab.events.FeePaid()
    topic = event.topic if hasattr(event, "topic") else event.abi_element_identifier
    for log in rc.get("logs", []):
        topics = log.get("topics") or []
        if not topics:
            continue
        first = topics[0]
        first_hex = "0x" + bytes(first).hex() if isinstance(first, (bytes, bytearray)) else str(first).lower()
        if first_hex != str(topic).lower():
            continue
        if str(log.get("address", "")).lower() != tab.address.lower():
            continue
        ev = event.process_log(log)
        a = dict(ev["args"])
        out.append(
            {
                "sessionId": int(a["sessionId"]),
                "payee": a["payee"],
                "merchantAmount": int(a["merchantAmount"]),
                "facilitator": a["facilitator"],
                "fee": int(a["fee"]),
                "txHash": ev["transactionHash"].to_0x_hex(),
            }
        )
    return out


def remaining(tab: Contract, session_id: int) -> tuple[int, int, int]:
    window_left, total_left, per_charge_left = tab.functions.remaining(session_id).call()
    return int(window_left), int(total_left), int(per_charge_left)


def session(tab: Contract, session_id: int) -> dict:
    s = tab.functions.session(session_id).call()
    return {
        "id": session_id,
        "key": s[0],
        "parent": int(s[1]),
        "depth": int(s[2]),
        "expiresAt": int(s[3]),
        "epochLength": int(s[4]),
        "windowStart": int(s[5]),
        "perChargeCap": int(s[6]),
        "windowCap": int(s[7]),
        "totalCap": int(s[8]),
        "windowSpent": int(s[9]),
        "totalSpent": int(s[10]),
        "allowDelegate": s[11],
        "active": s[12],
        "label": s[13].hex(),
    }


def status(tab: Contract, session_id: int) -> dict:
    """Liveness of a session and of its whole delegation chain."""
    live, failing, code = tab.functions.status(int(session_id)).call()
    return {"live": bool(live), "failing": int(failing), "code": int(code), "reason": REASON.get(int(code), "")}


def charge(
    w3: Web3,
    relayer: Any,
    tab: Contract,
    session_id: int,
    payee: str,
    amount: int,
    order_id: bytes,
    deadline: int,
    memo: bytes,
    signature: str,
    gas: int = 400_000,
    on_broadcast: Any = None,
) -> dict:
    """The merchant (relayer) submits the agent's signature. The agent pays no gas."""
    fn = tab.functions.charge(session_id, Web3.to_checksum_address(payee), amount, order_id, deadline, memo, signature)
    return send(w3, relayer, fn, gas=gas, on_broadcast=on_broadcast)


def _event(tab: Contract, name: str) -> ContractEvent:
    return getattr(tab.events, name)


def charged_events(tab: Contract, from_block: int = 0, to_block: str = "latest") -> list[dict]:
    logs = _event(tab, "Charged").get_logs(from_block=from_block, to_block=to_block)
    out = []
    for log in logs:
        a = log["args"]
        out.append(
            {
                "sessionId": int(a["sessionId"]),
                "payee": a["payee"],
                "amount": int(a["amount"]),
                "orderId": "0x" + a["orderId"].hex(),
                "signer": a["signer"],
                "windowSpent": int(a["windowSpent"]),
                "totalSpent": int(a["totalSpent"]),
                "memo": "0x" + a["memo"].hex(),
                "txHash": log["transactionHash"].to_0x_hex(),
                "blockNumber": int(log["blockNumber"]),
            }
        )
    return out


def fee_paid_logs(tab: Contract, from_block: int = 0, to_block: str | int = "latest") -> list[dict]:
    """All FeePaid events of a tab: the fee-collector side of every settled charge."""
    out = []
    for log in tab.events.FeePaid().get_logs(from_block=from_block, to_block=to_block):
        a = log["args"]
        out.append(
            {
                "sessionId": int(a["sessionId"]),
                "payee": a["payee"],
                "merchantAmount": int(a["merchantAmount"]),
                "facilitator": a["facilitator"],
                "fee": int(a["fee"]),
                "txHash": log["transactionHash"].to_0x_hex(),
                "blockNumber": int(log["blockNumber"]),
            }
        )
    return out


def explorer_tx(h: str) -> str:
    return f"{AEVUM_EXPLORER}/tx/{h}"


def block_at_timestamp(w3: Any, when: int, from_block: int = 0, to_block: int | None = None,
                       cache: dict | None = None) -> int:
    """The highest block whose timestamp is <= `when`, by binary search over block headers.

    Public RPCs cap `eth_getLogs` at a few thousand blocks, so "find the `Charged` event of this
    order" cannot be one query over the whole chain. `receiptOf` gives the settlement's timestamp
    though, and ~20 header reads turn that into a block number: the log query is then a handful of
    blocks wide instead of the whole deployment history.
    """
    cache = cache if cache is not None else {}
    lo = max(0, int(from_block))
    hi = int(to_block if to_block is not None else w3.eth.block_number)

    def stamp(number: int) -> int:
        if number not in cache:
            cache[number] = int(w3.eth.get_block(number)["timestamp"])
        return cache[number]

    if stamp(hi) <= when:
        return hi
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if stamp(mid) <= when:
            lo = mid
        else:
            hi = mid - 1
    return lo


def explorer_address(a: str) -> str:
    return f"{AEVUM_EXPLORER}/address/{a}"
