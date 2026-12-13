# Recursive journey strategy optimization (offline example)

This standalone Python reference demonstrates a bounded policy search for a synthetic customer journey. It models channel eligibility, consent and remaining communication frequency before scoring a policy. The objective is simulated expected conversion less a cost penalty; it is not evidence of real campaign improvement.

## Run

From this directory, using Python 3.9 or later (standard library only):

```sh
python optimizer.py
python -m unittest -v
```

## Learning loop

The optimizer first tries each stage/channel transformation, then selects transformations by mean observed improvement with seeded exploration. It retains only training improvements and evaluates a separate seeded cohort once at the end. Reports include baseline, candidate, objective, contact counts, operator learning history and an explicit approval flag. A recommendation does not change any platform configuration.

## Scope and limitations

No data is fetched from AEP or AJO; no credentials or LLM are needed. Fixtures model hypothetical expected response and do not establish causal effects. A future read-only SDK adapter would require authorized data, schema validation, a defensible offline policy-evaluation method and fresh evaluation datasets. Persistent cross-run storage and actual platform integrations are outside this first example.
