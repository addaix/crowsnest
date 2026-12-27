# About this build

This documentation was built on **2026-12-27 16:58 UTC** from commit 1781a9a on branch main, for **crowsnest 0.0.511** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.511) is ahead of the latest release on PyPI (0.0.510): these docs describe unreleased code.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 1781a9a5a7ae130cb24d2b4fa12130e84abeafc3 |
| Branch              | main                                     |
| Tags at this commit | 0.0.511                                  |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 52140408065                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 8c48fad0c6b113a1dcb2e35e36ffc03cc3dc222d (in the history of the built commit) |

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

Latest release: 0.0.510, older than the documented version (0.0.511).

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout 1781a9a5a7ae130cb24d2b4fa12130e84abeafc3
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
