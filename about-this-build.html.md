# About this build

This documentation was built on **2026-12-24 09:07 UTC** from commit a530c71 on branch main, for **crowsnest 0.0.471** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.471) is behind the latest release on PyPI (0.0.472): `pip install crowsnest` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | a530c7156e4363c26c2c09e8e8dffafc9c4016b1 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 51550812174                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | a530c7156e4363c26c2c09e8e8dffafc9c4016b1 (in the history of the built commit) |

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

Latest release: 0.0.472, newer than the documented version (0.0.471).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout a530c7156e4363c26c2c09e8e8dffafc9c4016b1
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
