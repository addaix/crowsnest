# About this build

This documentation was built on **2026-12-24 07:39 UTC** from commit 743bd39 on branch main, for **crowsnest 0.0.467** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.467) is behind the latest release on PyPI (0.0.468): `pip install crowsnest` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 743bd3949cff80aa11b2d2f4b42534f9e48ff214 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 51536740680                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 743bd3949cff80aa11b2d2f4b42534f9e48ff214 (in the history of the built commit) |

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

Latest release: 0.0.468, newer than the documented version (0.0.467).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout 743bd3949cff80aa11b2d2f4b42534f9e48ff214
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
