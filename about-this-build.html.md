# About this build

This documentation was built on **2026-12-28 20:12 UTC** from commit 5704cbd on branch main, for **crowsnest 0.0.516** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.516) is behind the latest release on PyPI (0.0.517): `pip install crowsnest` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 5704cbdb3480668bb149b101a1b723480746f6fb |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 52374975260                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 5704cbdb3480668bb149b101a1b723480746f6fb (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.36  |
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

Latest release: 0.0.517, newer than the documented version (0.0.516).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout 5704cbdb3480668bb149b101a1b723480746f6fb
pip install "epythet==0.2.36"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
