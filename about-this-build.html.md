# About this build

This documentation was built on **2026-12-22 06:29 UTC** from commit a3c6e7c on branch main, for **crowsnest 0.0.425** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.425) is behind the latest release on PyPI (0.0.426): `pip install crowsnest` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | a3c6e7c82839a6ae58b23ec8103b0222e8da2f65 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 50989839639                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | a3c6e7c82839a6ae58b23ec8103b0222e8da2f65 (in the history of the built commit) |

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

Latest release: 0.0.426, newer than the documented version (0.0.425).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout a3c6e7c82839a6ae58b23ec8103b0222e8da2f65
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
