# About this build

This documentation was built on **2026-12-21 02:46 UTC** from commit efad1dc on branch main, for **crowsnest 0.0.374** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.374) is behind the latest release on PyPI (0.0.375): `pip install crowsnest` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | efad1dc98d247b66fc9edb7ac7079d6c220db9f1 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 50716043380                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | efad1dc98d247b66fc9edb7ac7079d6c220db9f1 (in the history of the built commit) |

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

Latest release: 0.0.375, newer than the documented version (0.0.374).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout efad1dc98d247b66fc9edb7ac7079d6c220db9f1
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
