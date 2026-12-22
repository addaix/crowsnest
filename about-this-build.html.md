# About this build

This documentation was built on **2026-12-22 16:05 UTC** from commit c9d30e1 on branch main, for **crowsnest 0.0.446** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.446) is behind the latest release on PyPI (0.0.447): `pip install crowsnest` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | c9d30e1c692dfe1828c691a28fb70a1f25df70b7 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 51103131392                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | c9d30e1c692dfe1828c691a28fb70a1f25df70b7 (in the history of the built commit) |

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

Latest release: 0.0.447, newer than the documented version (0.0.446).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout c9d30e1c692dfe1828c691a28fb70a1f25df70b7
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
