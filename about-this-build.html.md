# About this build

This documentation was built on **2026-12-22 02:37 UTC** from commit 6425b32 on branch main, for **crowsnest 0.0.401** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.401) is behind the latest release on PyPI (0.0.402): `pip install crowsnest` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 6425b320fe05b2434b7493b7acd9a3cf5d70f522 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 50955002812                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 6425b320fe05b2434b7493b7acd9a3cf5d70f522 (in the history of the built commit) |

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

Latest release: 0.0.402, newer than the documented version (0.0.401).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout 6425b320fe05b2434b7493b7acd9a3cf5d70f522
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
