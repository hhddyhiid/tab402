"""Give the local fork's deployer address tUSD8 (fork only: acts as a real holder)."""
import sys, subprocess
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import tab402
w3 = tab402.connect("http://127.0.0.1:8555")
owner = "0xA903d243889f868D39b8C57dE309355F95ee9F11"
holder = "0x94ef5dB164e7BBf4149e298c5588C035Ea8E9C05"
w3.provider.make_request("anvil_setBalance", [owner, hex(10**19)])
w3.provider.make_request("anvil_impersonateAccount", [holder])
w3.provider.make_request("anvil_setBalance", [holder, hex(10**19)])
token = w3.eth.contract(address=tab402.Web3.to_checksum_address(tab402.TUSD8), abi=[
    {"name":"transfer","type":"function","stateMutability":"nonpayable","inputs":[{"name":"t","type":"address"},{"name":"a","type":"uint256"}],"outputs":[{"name":"","type":"bool"}]},
    {"name":"balanceOf","type":"function","stateMutability":"view","inputs":[{"name":"a","type":"address"}],"outputs":[{"name":"","type":"uint256"}]}])
tx = token.functions.transfer(owner, 5_000_000).build_transaction({"from": holder, "nonce": w3.eth.get_transaction_count(holder), "gas": 200000, "gasPrice": w3.eth.gas_price, "chainId": w3.eth.chain_id})
w3.eth.wait_for_transaction_receipt(w3.eth.send_transaction(tx))
w3.provider.make_request("anvil_stopImpersonatingAccount", [holder])
print("owner tUSD8", token.functions.balanceOf(owner).call(), "tQDAY", w3.eth.get_balance(owner))
