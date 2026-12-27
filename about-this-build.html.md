# About this build

This documentation was built on **2026-12-27 21:05 UTC** from commit a2194af on branch main, for **crowsnest 0.0.511** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.511) is behind the latest release on PyPI (0.0.512): `pip install crowsnest` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | a2194af641a6f223628330033af03ab909ba4d20 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 52170342658                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | a2194af641a6f223628330033af03ab909ba4d20 (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.33  |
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

Latest release: 0.0.512, newer than the documented version (0.0.511).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout a2194af641a6f223628330033af03ab909ba4d20
pip install "epythet==0.2.33"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
