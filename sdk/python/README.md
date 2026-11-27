# nexus-omega-sdk

Typed Python client for the NEXUS Ω API.

```python
from nexus_sdk import NexusClient

nx = NexusClient("http://localhost:8000", api_key="nxk_...")
btc = nx.find_series("BTCUSDT")
vol = nx.volatility(btc["id"], window=720)
print(vol.status, vol.value["annualised"]["yang_zhang"])  # "calculated", 0.52…
print(vol.provenance["data_snapshots"])  # SHA-256 of the input data
```

Every analytical call returns a `Result` with `status` (observed, calculated, estimated, hypothesis,
simulated, unknown), `value`, `provenance`, `uncertainty` and `warnings`. Long-running work
(ingestion, experiments, investigations, verification) returns a job; `wait=True` polls it.
