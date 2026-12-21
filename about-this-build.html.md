# About this build

This documentation was built on **2026-12-21 04:35 UTC** from commit 9c044ae on branch main, for **crowsnest 0.0.385** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.385) is ahead of the latest release on PyPI (0.0.384): these docs describe unreleased code.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 9c044aee5b5101e44ac72e29fc80f430b9583f6a |
| Branch              | main                                     |
| Tags at this commit | 0.0.385                                  |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 50728513891                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 3f102c660ab9e53523f4e7622c9796627e3b5a6d (in the history of the built commit) |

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

Latest release: 0.0.384, older than the documented version (0.0.385).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout 9c044aee5b5101e44ac72e29fc80f430b9583f6a
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
