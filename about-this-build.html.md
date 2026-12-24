# About this build

This documentation was built on **2026-12-24 17:25 UTC** from commit 6df430d on branch main, for **crowsnest 0.0.480** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.480) is behind the latest release on PyPI (0.0.481): `pip install crowsnest` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 6df430d9ff8a38d090ec35a6d270c62d9dc32f89 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 51632993213                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 6df430d9ff8a38d090ec35a6d270c62d9dc32f89 (in the history of the built commit) |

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

Latest release: 0.0.481, newer than the documented version (0.0.480).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout 6df430d9ff8a38d090ec35a6d270c62d9dc32f89
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
