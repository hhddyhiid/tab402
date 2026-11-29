#!/usr/bin/env python3
"""Recompute the deployed tab address from the source in this repository.

The Aevum explorer cannot verify contracts yet, so this is the strongest independent check a
reader can make: the address the factory registered must equal

    keccak256(0xff ++ factory ++ salt ++ keccak256(creationCode ++ abi.encode(token, owner)))

with `salt = keccak256("tab402.spendtab.v1" ++ owner)`. Build the contracts first
(`cd contracts && forge build`).

    python3 ops/verify_create2.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eth_abi import encode as abi_encode  # noqa: E402
from eth_utils import keccak  # noqa: E402
from lib import tab402  # noqa: E402

FACTORY = "0x5dD71BbaFeB36CF99D221303D8509C75735081aC"
OWNER = "0xA903d243889f868D39b8C57dE309355F95ee9F11"
EXPECTED_TAB = "0xEcdc7Ccb888E2737a5a2853fa8ddab44B27179a5"


def create2(factory: str, salt: bytes, init_code_hash: bytes) -> str:
    payload = b"\xff" + bytes.fromhex(factory[2:]) + salt + init_code_hash
    return "0x" + keccak(payload)[12:].hex()


def main() -> int:
    build = ROOT / "contracts" / "out" / "SpendTab.sol" / "SpendTab.json"
    if not build.exists():
        print("build the contracts first: cd contracts && forge build")
        return 1
    artifact = json.loads(build.read_text())
    creation = bytes.fromhex(artifact["bytecode"]["object"].removeprefix("0x"))
    token = tab402.Web3.to_checksum_address(tab402.TUSD8)
    owner = tab402.Web3.to_checksum_address(OWNER)
    init_code = creation + abi_encode(["address", "address"], [token, owner])
    salt = keccak(b"tab402.spendtab.v1" + bytes.fromhex(OWNER[2:]))
    computed = create2(FACTORY, salt, keccak(init_code))
    print("creation code hash:", "0x" + keccak(init_code).hex())
    print("computed tab:      ", computed)
    print("deployed tab:      ", EXPECTED_TAB)
    ok = computed.lower() == EXPECTED_TAB.lower()
    print("MATCH" if ok else "MISMATCH — the deployed bytecode does not come from this source")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
