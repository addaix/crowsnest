# About this build

This documentation was built on **2026-12-16 10:10 UTC** from commit 2523c7d on branch main, for **crowsnest 0.0.356** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.356) is behind the latest release on PyPI (0.0.357): `pip install crowsnest` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 2523c7d8258146462de1cd3a4e20d3cc4e4309d3 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 49771179939                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | fa6e77c11926c8280edaae514d4ae0e7bacc1ba1 (in the history of the built commit) |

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

Latest release: 0.0.357, newer than the documented version (0.0.356).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout 2523c7d8258146462de1cd3a4e20d3cc4e4309d3
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
