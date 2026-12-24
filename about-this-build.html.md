# About this build

This documentation was built on **2026-12-24 03:25 UTC** from commit 02bc2e1 on branch main, for **crowsnest 0.0.464** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.464) is behind the latest release on PyPI (0.0.465): `pip install crowsnest` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 02bc2e1c2360f8cc955458fe1b0a56bdb4b24688 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 51499209308                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 02bc2e1c2360f8cc955458fe1b0a56bdb4b24688 (in the history of the built commit) |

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

Latest release: 0.0.465, newer than the documented version (0.0.464).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout 02bc2e1c2360f8cc955458fe1b0a56bdb4b24688
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
