# Atlas-Genesis 0.1

A small, honest first release: a LoRA adapter trained on a narrow synthetic
tool-calling corpus. It is not a frontier agent model and it is not trained
from scratch.

## Identity

| Field | Value |
| --- | --- |
| Model id | `atlas-genesis` |
| Release | `0.1` |
| Artifact | LoRA adapter, 2,637,824 trainable parameters |
| Adapter file | `adapters.safetensors`, 10,563,230 bytes |
| Adapter SHA-256 | `1934d67a7ce95d2be931b216d47238867b7e220fcfe61ce262b7e36e246d604f` |
| Base model | Qwen2.5-1.5B-Instruct, 4-bit quantized |
| Base license | Apache-2.0 |
| Adapter license | Apache-2.0 |
| Training code | `atlas-training/scripts/` (not part of this repository) |
| Release manifest | `atlas model manifest` output, signed by the Atlas publisher key |

The adapter is distributed separately from the base weights. Loading it
requires the base model; the Atlas manifest records the base model id,
revision and license, and the adapter's own hashes.

## What was actually done

* LoRA, rank 8, dropout 0.0, scale 20.0, applied to 8 transformer layers.
* 400 iterations, batch size 1, learning rate 1e-5, max sequence length 384.
* 187 training examples, 19 validation, 11 held-out test examples.
* The examples are synthetic: tool selection and JSON arguments, short plans,
  filesystem and terminal actions, Git operations, MCP tool calls, blockchain
  data interpretation, payment invoices, verification steps, error recovery,
  permission checks and accurate reporting of what a tool returned.
* No personal conversations, credentials, private keys, secrets or scraped
  private data were used. The generator is committed in the training
  workspace, and its output hashes are in `dataset-commitment.json`.

This is an adapter on top of a pretrained model. Calling it "trained from
scratch" would be false and Atlas does not claim it.

## Measured results

Cross-entropy on the 11 held-out examples:

| Run | Test loss | Perplexity |
| --- | --- | --- |
| Base Qwen2.5-1.5B-Instruct-4bit | 3.453 | 31.584 |
| + Atlas-Genesis 0.1 adapter | 3.310 | 27.376 |

Tool-call behaviour on the same held-out split (greedy decoding):

| Metric | Result |
| --- | --- |
| Valid JSON tool calls | 9 / 9 |
| Correct tool name | 9 / 9 (1.0) |
| Exact name and arguments | 7 / 9 (0.7778) |

The loss improvement is small. The tool-call numbers are measured on nine
examples and have wide error bars; they are evidence that the format was
learned, not evidence of general agent competence.

## Intended use

* A reference artifact for the Atlas provenance pipeline: hash it, sign a
  manifest, publish a commitment, inscribe the tiny model, verify later.
* A starting point for a larger, better-documented Atlas training run.

## Limitations

* 217 synthetic examples is far too little for broad tool use.
* The base model is 4-bit quantized; the adapter cannot recover precision
  lost in the base.
* No red-teaming, no safety fine-tuning, no multi-turn agent evaluation.
* It will sometimes produce the right tool with wrong arguments, and it does
  not reliably know when to stop.
* Nothing here demonstrates reasoning about real production systems.

## Reproducing the checks

```bash
# loss, adapter versus base
uv run mlx_lm.lora --model models/qwen2.5-1.5b-instruct-4bit \
  --data datasets/processed --batch-size 1 --test --test-batches 10 \
  --adapter-path adapters/genesis-0.1

uv run mlx_lm.lora --model models/qwen2.5-1.5b-instruct-4bit \
  --data datasets/processed --batch-size 1 --test --test-batches 10 \
  --adapter-path ""

# tool-call accuracy
uv run python scripts/eval_tools.py --adapter adapters/genesis-0.1
```

## Provenance

`dataset-commitment.json` and `evaluation-commitment.json` are shipped next to
the adapter. The signed manifest commits to every shipped file, the base model,
and those two commitments. The chain commitment contains only hashes and a
signature; no weights, prompts or private data go on-chain.
