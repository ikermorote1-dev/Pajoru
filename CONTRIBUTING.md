# Contributing

Thank you for helping. NEXUS Ω is research software, and contributions are judged first on whether their numbers can be trusted.

## Ground rules

1. **Every value states its epistemic status.** New analytics return a `Result` (status, value, provenance, uncertainty, warnings) and register a `MethodCard` with assumptions, limitations and references. A method that uses the full sample is registered as non-causal, and its card says so.
2. **No look-ahead.** Anything usable in replay or backtests reads data through the point-in-time view. New signals must pass the truncation-invariance audit (`nexus.quant.signals.leakage_audit`).
3. **Never fabricate.** Do not add historical events without a public primary source. Do not present synthetic data as real. Do not present a simulated outcome as a forecast. Do not claim a test passed without running it.
4. **Real and synthetic data are never mixed** in one analysis.
5. **Accounts are read-only.** No feature may request exchange keys, private keys or account passwords.

## Development setup

See [README.md](README.md#local-development-python-313-node-22) and [TESTING.md](TESTING.md). The minimum before opening a pull request:

```bash
cd backend && ruff check src tests && ruff format --check src tests && mypy && pytest tests ../sdk/python/tests
cd frontend && npm run lint && npm run typecheck && npm test && npm run build
```

## Pull requests

- One topic per pull request, with tests. For statistical code, test against a closed form, a simulated process with known parameters, or calibration under the null. State why the tolerance is what it is.
- API changes: additive changes are welcome. A change that removes an operation or adds a required input fails the contract test. Regenerate the snapshot only for an intentional, documented change (`python -m nexus.tools.openapi_contract > tests/contract/openapi_contract.json`).
- Record architectural choices as an ADR in [DECISIONS.md](DECISIONS.md), and user-visible changes in [CHANGELOG.md](CHANGELOG.md).
- UI: follow the design tokens in `frontend/src/app/globals.css`. Status is always shown with text, not colour alone. Charts use the validated palette.

## Reporting security issues

Privately, as described in [SECURITY.md](SECURITY.md).
