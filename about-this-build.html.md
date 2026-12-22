# About this build

This documentation was built on **2026-12-22 02:58 UTC** from commit 293951e on branch main, for **crowsnest 0.0.405** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.405) is ahead of the latest release on PyPI (0.0.404): these docs describe unreleased code.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 293951e9183ba7d4359cf641207eb0176da00f58 |
| Branch              | main                                     |
| Tags at this commit | 0.0.405                                  |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 50958069204                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | a0e83a80f858ae40c0fd486727a256ca12501d40 (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.26  |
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

Latest release: 0.0.404, older than the documented version (0.0.405).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout 293951e9183ba7d4359cf641207eb0176da00f58
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
