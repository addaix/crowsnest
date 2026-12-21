# About this build

This documentation was built on **2026-12-21 06:02 UTC** from commit f62a07e on branch main, for **crowsnest 0.0.395** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.395) is behind the latest release on PyPI (0.0.396): `pip install crowsnest` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | f62a07e40e99b5612f4d929d7f062114b0d74ae2 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 50739078277                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | f62a07e40e99b5612f4d929d7f062114b0d74ae2 (in the history of the built commit) |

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

Latest release: 0.0.396, newer than the documented version (0.0.395).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout f62a07e40e99b5612f4d929d7f062114b0d74ae2
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
