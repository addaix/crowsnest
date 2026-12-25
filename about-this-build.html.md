# About this build

This documentation was built on **2026-12-25 17:43 UTC** from commit eb2455b on branch main, for **crowsnest 0.0.494** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.494) is ahead of the latest release on PyPI (0.0.493): these docs describe unreleased code.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | eb2455b0a6e44854bb115bb720230f4b8c7bc1d7 |
| Branch              | main                                     |
| Tags at this commit | 0.0.494                                  |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 51822865113                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 6fa81bc9ad64743bd0e5d5f3aaf9b964781f6040 (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.32  |
| Sphinx   | 9.1.1   |
| docutils | 0.22.4  |
| Python   | 3.12.16 |

## Configuration as resolved

|               |                             |
|---------------|-----------------------------|
| theme         | auto (Sphinx theme shibuya) |
| accent        | #91390a                     |
| api_generator | autosummary                 |
| ignore        | tests/, scrap/, examples/   |
| agent_outputs | true                        |
| aggregates    | md                          |
| ai_artifacts  | true                        |

## Package on PyPI

Latest release: 0.0.493, older than the documented version (0.0.494).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout eb2455b0a6e44854bb115bb720230f4b8c7bc1d7
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
