# About this build

This documentation was built on **2026-12-22 19:25 UTC** from commit a9510d6 on branch main, for **crowsnest 0.0.449** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.449) is behind the latest release on PyPI (0.0.450): `pip install crowsnest` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | a9510d609dca6bf15d137a96ca6fc2f3cd2f5fb1 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 51147285979                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | a9510d609dca6bf15d137a96ca6fc2f3cd2f5fb1 (in the history of the built commit) |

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

Latest release: 0.0.450, newer than the documented version (0.0.449).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout a9510d609dca6bf15d137a96ca6fc2f3cd2f5fb1
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
