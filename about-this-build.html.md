# About this build

This documentation was built on **2026-12-23 18:34 UTC** from commit b8bae05 on branch main, for **crowsnest 0.0.457** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.457) is behind the latest release on PyPI (0.0.458): `pip install crowsnest` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | b8bae05e215a905542580aefff81eae3469936d0 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 51406556814                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | b8bae05e215a905542580aefff81eae3469936d0 (in the history of the built commit) |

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

Latest release: 0.0.458, newer than the documented version (0.0.457).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout b8bae05e215a905542580aefff81eae3469936d0
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
