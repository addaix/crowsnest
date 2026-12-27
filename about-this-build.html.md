# About this build

This documentation was built on **2026-12-27 15:36 UTC** from commit 2e95f18 on branch main, for **crowsnest 0.0.508** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.508) is behind the latest release on PyPI (0.0.509): `pip install crowsnest` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 2e95f18c5bc3a2f37e3768a25d1b99b9b1280f1d |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 52130219897                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 2e95f18c5bc3a2f37e3768a25d1b99b9b1280f1d (in the history of the built commit) |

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

Latest release: 0.0.509, newer than the documented version (0.0.508).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout 2e95f18c5bc3a2f37e3768a25d1b99b9b1280f1d
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
