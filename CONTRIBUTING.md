# Contributing to FieldMate

FieldMate provides deterministic research guardrails for literature comparison,
defect detection, preregistration, and result verification. Contributions should
strengthen traceability and falsifiability, not make unsupported scientific
claims.

## Before you start

Read [README.md](README.md), the rule contracts under `fieldmate/contracts/`, and
the examples under `examples/`. Open an issue before adding a new defect family,
changing verdict semantics, or altering the preregistration schema.

Please preserve these boundaries:

- Core commands must remain usable without an LLM or network connection.
- Literature evidence must distinguish full-text observations from abstract-only
  uncertainty.
- Verification verdicts must remain deterministic and must not silently weaken
  preregistered criteria.
- Do not add private papers, copyrighted full text, API keys, or fabricated
  experimental records.
- Optional PDF, MCP, and LLM dependencies must remain optional.

## Development setup

Python 3.10+ is required. From the repository root:

```bash
python -m pip install -e '.[pdf,dev]'
python -m fieldmate doctor
python -m fieldmate evaluate
python -m pytest
ruff check .
```

New detection rules need positive and negative fixtures and an explanation of
the underlying physical, numerical, or methodological failure mode. New verdict
logic needs cases for supported, refuted, inconclusive, missing evidence, and
malformed input where applicable.

## Pull requests

Use a focused branch and this description structure:

1. **Summary** — problem and proposed change.
2. **Scope** — affected rules/contracts and explicit non-goals.
3. **Validation** — commands, corpus or fixture provenance, results, and skips.
4. **Limitations** — unsupported domains, evidence gaps, or unverified claims.
5. **AI assistance** — tools used and their role.

CI must pass. Changes to exit codes, output schemas, or preregistration semantics
require documentation and migration notes. Report security issues privately via
[SECURITY.md](SECURITY.md).
