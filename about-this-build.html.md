# About this build

This documentation was built on **2026-12-24 00:04 UTC** from commit b77b538 on branch main, for **crowsnest 0.0.463** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.463) is behind the latest release on PyPI (0.0.464): `pip install crowsnest` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | b77b5385b41940f0419378a7330089b0a8979cb5 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 51468455512                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | dc6c4c06d12959c526ff66fa8df976e8a3c1843e (in the history of the built commit) |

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

Latest release: 0.0.464, newer than the documented version (0.0.463).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout b77b5385b41940f0419378a7330089b0a8979cb5
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
