# About this build

This documentation was built on **2026-12-22 05:39 UTC** from commit 09836e4 on branch main, for **crowsnest 0.0.420** (from pyproject.toml).

#### NOTE
Nothing suggests a mismatch: the tree was clean at the commit above, and the documented version is the one on PyPI.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 09836e4d09674b38c419240b5399db2798c635dc |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 50982021113                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 09836e4d09674b38c419240b5399db2798c635dc (in the history of the built commit) |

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

Latest release: 0.0.420, the same as the documented version.

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout 09836e4d09674b38c419240b5399db2798c635dc
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
