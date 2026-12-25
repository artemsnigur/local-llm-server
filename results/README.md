# Results

Measured from 12 to 25 December 2026 on one PC: RTX 4060 Ti 8 GB, Ryzen 7 7700X, 64 GB DDR5-6000, Windows 11.

| File | Contents |
|---|---|
| `runs.csv` | The exam. One row per task and attempt: tests passed, seconds, tokens, and `finish` (`length` = cut off by the limit) |
| `answers/<run>/<task>.<attempt>.py` | The code from each answer, unchanged. Some files are incomplete because the answer was cut off |
| `speed.csv` | Short speed test, 350 tokens per answer: code, Russian, Ukrainian |
| `tuning-strata.csv` | 18 Strata configurations with Qwen4, 10 answers of 700 tokens each |
| `tuning-llama.csv` | 62 llama.cpp configurations with Qwen4: one text answer, one code answer, one prompt of 5,780 tokens |

Do not compare speeds between the files: prompts and answer lengths differ.

## Models

NemoChonk 95B is the official name of the Mistral 5 Nano preview.

| Name in the tables | File |
|---|---|
| `qwen4-heretic` | Swift-Qwen4-35B-A3B-Heretic-Balanced-v3-Multilingual-Fix.strata, sha256 `fde1a713281e13c1979e2cf74b21250ceb85bc636e397e609d86fb8ead7cee04` |
| `mistral-abiray` | NemoChonk-Nano-95B-A7B-Preview-Uncensored-GSQ-RCO-IQ3_XXS.gguf, sha256 `984210d68ac0537b1e1a7c1ef5efe07e54124b26650b60ffa9a6e624167b20b9` |
| `mistral-chips-ultra` | NemoChonk-Nano-95B-A7B-Preview-CHiPS-Abliterated-Strata, Ultra |
| `mistral-unbound` | Mistral-5-Nano-95B-A7B-Unbound-GGUF, MXFP4_MOE |
| `qwen4-small` | SC117 Qwen4-35B-A3B-abliterated-GSQ-RCO-GGUF, IQ3_S |

## Notes

- **Engine.** All exam runs used Strata 0.2.42 (engine 0.1.94). Contexts: Qwen4 256K, Mistral 64K. `qwen4-small` ran with two extra switches, `STRATA_NATIVE_DENSE_ARENA=1` and `STRATA_ROPE_TABLE_SKIP=1`.
- **Attempts** use seed 1 and 2. A seed does not make these engines fully repeatable.
- **24,000 tokens is a bad limit.** The rows with `max_tokens` 24000 measure the limit as much as the model. They are kept because that is the finding.
- **llama.cpp round 2** ran while a game was open (`game_running`), so it is slower than the others.
- `status` other than `ok` means that the configuration did not run.
- The exam also had a short check of what the models refuse. Its prompts and answers are not included.
