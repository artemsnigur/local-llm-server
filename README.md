# Local LLM server

Turns a shared home PC into a private model server that gets out of the way when someone wants to play. With it: the measurements behind every choice of model, engine and setting.

The PC is ordinary: RTX 4060 Ti with **8 GB**, Ryzen 7 7700X, 64 GB DDR5-6000, Windows 11. Its models are 25 and 37 GB. They fit because both are mixture-of-experts models: the experts stay in RAM, and the graphics card holds the rest and a small cache of the experts in use. They run in [Strata](https://github.com/Niko1221/Strata), an open-source engine for large models on home computers. I also measured llama.cpp.

| | `model qwen` | `model mistral` |
|---|---|---|
| Model | Qwen4-35B-A3B | Mistral 5 Nano 95B-A7B (preview) |
| For | everyday work, pictures | hard code |
| Speed | 72–77 tokens/s | 47–48 tokens/s |
| Hidden tests passed, two attempts | 59 and 58 of 71 | **71 and 71 of 71** |
| Time for the 5 coding tasks | 16–19 min | 51–55 min |
| Context | 256K | 128K |

```mermaid
flowchart LR
  subgraph PC[Windows PC]
    H[input helper<br>idle seconds] --> C
    G[games, video] --> C[controller]
    C -->|start, stop| S[Strata server<br>Qwen4 or Mistral]
  end
  subgraph Mac
    L[llm, model] -->|SSH| C
    A[coding agent] -->|OpenAI-compatible API| S
  end
```

## Sharing the PC

The controller checks every 15 seconds and follows these rules:

- Nobody has touched the PC for **10 minutes**, no game, no film: load the model.
- A game from the list starts: stop at once, also in the middle of an answer. The memory was free again **17–19 s** after the start of a test game.
- Only the mouse or keyboard is used: finish the current answer first, for at most 15 minutes.
- `on` and `off` override all of this. An optional night shutdown waits until the PC has been quiet for 20 minutes.

A Windows service cannot see the keyboard or mouse, so a small helper in the user's session writes down the seconds since the last input. It does not record keys.

## What I learned from the measurements

### The output limit changed the result more than the model did

![Hidden tests passed per model with an output limit of 24,000 and 48,000 tokens](docs/images/coding.svg)

At first both models looked weak, and every model failed the SQL task completely. The cause was my limit of 24,000 tokens. It counts thinking and answer together, and Strata stops the thinking at about 75% of it, so long answers were cut off in the middle of the code. With 48,000 tokens Qwen4 went from 30 and 41 to 59 and 58, and Mistral from 53 and 52 to 71 and 71.

### Models tried

All are community builds. RAM is what was left free on the 64 GB PC.

| Build | File | Tokens/s | Coding, of 71 | Free RAM | |
|---|---|---|---|---|---|
| Qwen4 Swift Heretic Balanced-v3 | 24.9 GB | 72–77 | 59, 58 | 8–30 GB | **daily** |
| Mistral 5 Nano, Abiray IQ3_XXS | 37.2 GB | 47–48 | 71, 71 | 25 GB | **hard code** |
| Mistral 5 Nano, CHiPS-Ultra | 50.7 GB | 41 | 40, 39 (limit 24,000) | 10–14 GB | larger, slower, not better |
| Qwen4, SC117 IQ3_S | 16.6 GB | 105–118 | 28, 22 | 38 GB | fast, but fails too much |
| Mistral 5 Nano, Unbound MXFP4 | 53.4 GB | 19 | not tested | under 10 GB | too slow |

The three finalists of the first round (Qwen4 Heretic, Abiray, CHiPS-Ultra) also passed 6 of 6 tool-call checks and 8 of 8 checks in Russian and Ukrainian.

### Engines and settings, Qwen4

Each block has its own prompts, so compare numbers only within a block. Drafting (speculative decoding) means that a small helper guesses the next tokens and the model only checks them. MTP and DFlash2 are two such helpers.

| llama.cpp, tokens/s for text and code | |
|---|---|
| Experts in RAM, no drafting, 32K context | 36, 38 |
| + drafting (MTP), 128K | 43, 48 |
| + expert cache on the GPU | 23, 23 (slower) |
| + most of the expert work left on the CPU (`--moe-cache-cpu-share 0.9`) | 54, 54 |
| + smaller file (SMX4_L instead of Q5_K_M) | **62, 64** |

| Strata, average of 10 answers | tokens/s |
|---|---|
| Launcher 0.1.85, engine 0.1.84, MTP | 67 |
| Version 0.1.93 with the picture part on the CPU: twice as many experts fit in the GPU cache | 77 |
| + DFlash2 drafting instead of MTP | **90** |
| + smaller "Compact" file | 95, lower quality, not used |

- On the same Mistral file Strata reached 48 tokens/s and llama.cpp 32. I tuned llama.cpp less for this model, so its best may be higher.
- No gain from: other CUDA builds, more or fewer threads, longer drafts, locking the model in memory, a smaller memory reserve on the GPU.
- Two Strata switches that others recommend gave the small Qwen4 file about 7% and the large one nothing.
- The graphics card stayed at or below 60 °C. While answering it drew 87 to 105 W on average, depending on the settings; about 25 W with a loaded model and 7 W without.

The speed and coding numbers are in [results/](results/README.md): 105 checks from the exam, 103 speed runs, and the code that the models wrote.

## Use

**On the PC** you need [Strata](https://github.com/Niko1221/Strata), a model file, and an SSH server whose default shell is PowerShell. Copy the `windows` folder to `C:\llm-server`, then as administrator:

```powershell
copy config.example.cmd config.cmd     # paths to Strata and the models
copy games.example.txt games.txt       # programs that stop the model
.\install.ps1 -WhatIf                  # shows the scheduled tasks
.\install.ps1
```

**On the Mac** copy `mac/config.example.sh` to `~/.config/llm-server.sh`, fill it in, and put `mac/llm` and `mac/model` in your `PATH`:

```bash
llm auto              # follow the rules above (also: on, off, status, log, wait)
llm night on 01:00    # shut the PC down when it is quiet after 01:00
model mistral         # switch the model: 64–74 s
```

**The exam** works with any OpenAI-compatible server on a local port. For a server on another computer, open an SSH tunnel first.

```bash
cd bench
python3.11 exam.py my-model 8080 code tools lang long
python3.11 speed.py my-model 8080
```

The five tasks are an expression parser, a cron calculator, a minimal diff, a small SQL engine and an asyncio pool. The model never sees the 71 tests. Its code runs in a macOS sandbox without network, file writing or access to `/Users`.

To run a coding agent with this server, see [local-llm-sandbox](https://github.com/artemsnigur/local-llm-sandbox).

## Tests

```bash
windows\tests\test_decide.ps1   # 17 checks of the controller's rules, on Windows
mac/tests/test_commands.sh      # 9 checks of llm and model with stand-ins for the PC
python3.11 bench/regrade.py     # macOS: grades the reference solutions and all 60 saved answers again
```

## Limits

- **Five tasks and two attempts per model are few.** The large differences are clear, small ones are not. Mistral reached the maximum, so this exam cannot show how much better it is.
- Everything was measured on one PC. Another graphics card or slower RAM gives other numbers.
- The timings above come from the version that runs on my PC. The scripts here are a cleaned copy with paths moved to a config file. I tested them on Windows PowerShell 5.1 with a stand-in for Strata, not yet with a real model.
- **The scheduled tasks run as SYSTEM.** By default every user of the PC can change files in a new folder on `C:\`, and whoever can edit these scripts gets full control of the PC. Use it only with people you trust, or remove their write access to everything except the `state` folder.
- The server has no password. The default is `ACCESS=local`; with `lan`, everyone in the home network can use the model.
- The exam's sandbox uses `sandbox-exec`, so grading works only on macOS.

## Licence

[MIT](LICENSE). The models and engines have their own licences and are not included.
